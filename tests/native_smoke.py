"""Exercise both release ZIPs using a separate kritarunner and a temporary mailbox."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import traceback
from uuid import uuid4
from zipfile import ZipFile


V1_METHODS = set("""
    activate_document ai_status apply_adjustment apply_result apply_tool cancel_job compare create_document
    create_layer delete_layer describe draw_strokes duplicate_layer edit_selection_content export_png fill_shape
    get_document get_layer get_layer_style get_paint_state get_selection job_status list_documents list_layers
    list_resources merge_down open_document preview read_region redo_edit refine resize_document save_copy
    save_document set_active_layer set_paint_state set_selection status transform_layer undo_edit update_layer
    update_layer_style write_region
""".split())


def check_catalog(bridge):
    from krita_agent_bridge.catalog import validate
    from krita_agent_bridge.documents import METHODS

    catalog = bridge.dispatch("describe", {})
    dispatched = {"status", "describe"} | METHODS | bridge.canvas.methods | bridge.diffusion.methods
    assert V1_METHODS <= dispatched, V1_METHODS - dispatched
    assert set(catalog["operations"]) == dispatched
    assert set(catalog["groups"]["ai_diffusion"]) == bridge.diffusion.methods
    for method in catalog["operations"]:
        entry = bridge.dispatch("describe", {"method": method})
        validate(method, entry["example"])


def check_ai_candidate(bridge, doc):
    from types import SimpleNamespace
    from PyQt5.QtCore import QRect
    from PyQt5.QtGui import QColor, QImage
    from krita_agent_bridge.documents import document_id
    from krita_agent_bridge.diffusion import Job, _hash
    from krita_agent_bridge.canvas import node_id

    node = doc.rootNode().childNodes()[0]
    area = QRect(0, 0, 4, 1)
    coords = area.getRect()
    before = bytes([0, 0, 0, 63]) * 4
    assert node.setPixelData(before, *coords)
    doc.refreshProjection()
    doc.waitForDone()
    projection = _hash(node.projectionPixelData(*coords))
    job = Job(document_id(doc), node_id(node), node_id(node.parentNode()), (doc.width(), doc.height()),
              doc.colorProfile(), area, bytes([0, 1, 128, 255]), "layer", area, projection, projection,
              1, 42, "test-fixture", 0, _hash(before))
    ai = bridge.diffusion
    ai.jobs[job.key] = job
    image = QImage(4, 1, QImage.Format_RGBA8888)
    image.fill(QColor(64, 128, 192))
    ai._candidate(job, SimpleNamespace(width=4, height=1, to_krita_format=lambda: SimpleNamespace(_qimage=image)))
    assert job.state == "ready"
    decoded = QImage(job.candidates[0]["path"])
    assert decoded.pixelColor(1, 0).getRgb() == (64, 128, 192, 1), decoded.pixelColor(1, 0).getRgb()
    params = dict(document=job.document, job=job.key, candidate=0)
    result = bridge.dispatch("apply_result", dict(params, target="layer"))
    after = bytes(node.pixelData(*coords))
    assert after[3::4] == before[3::4] and after[:4] == before[:4]
    assert after[-4:] == bytes([192, 128, 64, 63]) and after[8:12] == bytes([96, 64, 32, 63])
    bridge.dispatch("undo_edit", dict(document=job.document, edit=result["edit"]))
    assert bytes(node.pixelData(*coords)) == before
    overlay = bridge.dispatch("apply_result", params)
    assert overlay["layer"] != node_id(node)
    bridge.dispatch("undo_edit", dict(document=job.document, edit=overlay["edit"]))
    assert len(doc.rootNode().childNodes()) == 1


def serve(args):
    """Entry point in the isolated native process."""
    work = Path(os.environ["KAB_TEST_DIR"])
    try:
        import faulthandler
        faulthandler.enable()
        print("Starting native bridge checks", flush=True)
        sys.path.insert(0, str(work / "pykrita"))
        from krita import Krita
        from PyQt5.QtWidgets import QApplication
        app = Krita.instance()
        assert "kritarunner" in app.getAppDataLocation().lower()
        import krita_agent_bridge
        print("Loaded test extension", flush=True)
        assert Path(krita_agent_bridge.__file__).resolve().parent.parent == work / "pykrita"
        from krita_regions import check_regions
        from krita_structure import check_structure
        bridge = krita_agent_bridge.extension
        bridge.setup()
        check_catalog(bridge)
        for check in ("layers", "regions", "candidate"):
            print("Checking", check, flush=True)
            doc = app.createDocument(32, 32, check, "RGBA", "U8", "", 72.0)
            if check == "layers":
                check_structure(bridge.canvas, doc)
            elif check == "regions":
                check_regions(bridge.canvas, doc, work)
            else:
                check_ai_candidate(bridge, doc)
            doc.close()
            print("Closed", check, flush=True)
        if os.environ.get("KAB_TEST_GUI") == "1":
            # The Windows runner omits the desktop executable's Qt resources.
            # Loading its matching library provides the UI assets required by addView.
            if os.name == "nt":
                import ctypes
                from PyQt5.QtCore import QCoreApplication
                # Retain the resource library until all test windows have closed.
                resources = ctypes.CDLL(str(Path(QCoreApplication.applicationDirPath()) / "krita.dll"))  # noqa: F841
            QApplication.setQuitOnLastWindowClosed(False)
            window = app.openWindow()
            # Keep a real main window through the modal Fx dialog's nested event
            # loop. A view without a shown top-level window can quit the runner
            # when the dialog closes.
            window.qwindow().show()
            QApplication.processEvents()
            assert window and app.activeWindow()
            from krita_styles import check_styles
            from krita_style_history import check_style_history
            from krita_editing import check_editing
            check_styles(bridge, work)
            check_style_history(bridge)
            check_editing(bridge, work)
            print("Checked native FX, preservation, KRA/PNG and first-style undo", flush=True)
        (work / "ready").write_text(bridge.session)
        # Keep enough diagnostic information to locate a native stall on timeout.
        faulthandler.dump_traceback_later(25, repeat=True)
        deadline = time.monotonic() + (360 if os.environ.get("KAB_TEST_GUI") == "1" else 150)
        while not (work / "stop").is_file():
            if time.monotonic() >= deadline:
                raise TimeoutError("Test client failed to finish")
            bridge.tick()
            if os.environ.get("KAB_TEST_GUI") == "1":
                QApplication.processEvents()
            time.sleep(.015)
        faulthandler.cancel_dump_traceback_later()
        print("Closing test session", flush=True)
        bridge.shutdown()
        # All documents in this guarded runner are our temporary fixtures.
        for document in app.documents():
            document.setModified(False)
        for window in app.windows():
            window.close()
        print("Closed test windows", flush=True)
        QApplication.processEvents()
        for document in app.documents():
            document.close()
        QApplication.processEvents()
        (work / "done").touch()
    except BaseException:
        (work / "error").write_text(traceback.format_exc(), encoding="utf-8")


def check_examples(root, call, cli, session, options, work):
    """Use the extracted Skill, a pinned session and relative output paths."""
    from PIL import Image

    def documents():
        return {item["document"] for item in call("list_documents")["documents"]}

    previous = documents()
    for name, size in (("hello_krita", (1000, 600)), ("layer_editing", (760, 360)), ("brush_outline", (480, 456))):
        path = work / (name + ".png")
        cmd = [sys.executable, str(root / "examples" / (name + ".py")), "--client", str(cli),
               "--session", session, "--output", path.name]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, **options)
        if result.returncode:
            tail = (work / "log").read_bytes()[-2500:].decode(errors="replace")
            raise AssertionError(f"{name}: {result.stdout}{result.stderr}\nKrita log:\n{tail}")
        info = json.loads(result.stdout)
        assert info["ok"] and info["session"] == session and Path(info["path"]) == path
        assert info["document"] not in previous
        previous.add(info["document"])
        assert documents() == previous
        layers = call("list_layers", {"document": info["document"]})["layers"]
        with Image.open(path) as image:
            assert image.format == "PNG" and image.size == size
            rgba = image.convert("RGBA")
            if name == "hello_krita":
                assert any(n["type"] == "filllayer" for n in layers)
                sun = rgba.getpixel((350, 185))
                water = rgba.getpixel((500, 515))
                assert sun[0] > 220 and sun[1] > 210 and water[2] > water[0], (sun, water)
                assert rgba.getpixel((592, 432))[0] > 220  # sail
            elif name == "layer_editing":
                assert {"Coral fish", "Lagoon fish"} <= {n["name"] for n in layers}
                first, second = (rgba.getpixel((x, 187)) for x in (245, 585))
                assert first[0] > first[2] and second[0] < second[2], (first, second)
            else:
                assert {"Mushroom", "Ink"} <= {n["name"] for n in layers}
                assert rgba.getpixel((20, 20))[3] == 0 and rgba.getpixel((240, 110))[3] == 255
                edge = (rgba.getpixel((x, y)) for x in range(236, 245) for y in range(48, 62))
                assert any(r < 100 and a > 200 for r, _, _, a in edge)
        print(f"PASS: {name}.py created one layered document and a verified {size[0]}x{size[1]} PNG")


def install_plugin(package, work, importer_path):
    if importer_path is None:
        with ZipFile(package) as archive:
            archive.extractall(work / "pykrita")
        return
    from runpy import run_path
    from unittest.mock import patch

    # The standalone importer expects Krita's translation function at import time.
    with patch("builtins.i18n", lambda text: text, create=True):
        importer_type = run_path(str(importer_path))["PluginImporter"]
    importer = importer_type(str(package), str(work), lambda plugin: False)
    with importer.archive:
        installed = importer.import_all()
        assert [p["name"] for p in installed] == ["krita_agent_bridge"], installed
        for name in importer.archive.namelist():
            if not name.endswith("/"):
                assert (work / "pykrita" / name).read_bytes() == importer.archive.read(name), name
    print("PASS: Krita's plugin importer installed the complete package into temporary resources")


def run(runner, gui=False, demo_output=None, importer_path=None):
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    import build
    build.build(check=True)
    with TemporaryDirectory(prefix="krita-bridge-qa-") as folder:
        work = Path(folder)
        for name in ("native_smoke.py", "krita_regions.py", "krita_structure.py", "krita_styles.py",
                     "style_panel.py", "krita_style_history.py", "krita_editing.py"):
            shutil.copyfile(root / "tests" / name, work / name)
        install_plugin(root / "dist" / f"Krita-Agent-Bridge-{build.VERSION}.zip", work, importer_path)
        with ZipFile(root / "dist" / f"krita-agent-bridge-skill-{build.VERSION}.zip") as archive:
            archive.extractall(work / "skill")
        env = dict(os.environ, KAB_TEST_DIR=str(work), KAB_TEST_GUI=str(int(gui)), KRITA_AGENT_BRIDGE_HOME=str(work / "state"),
                   PYTHONPATH=str(work))
        options = dict(cwd=work, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0
            options["startupinfo"] = startup
        with (work / "log").open("wb") as log:
            proc = subprocess.Popen([runner, "-s", "native_smoke", "-f", "serve"], stdout=log, stderr=log, **options)
            try:
                deadline = time.monotonic() + 60
                while not (work / "ready").is_file():
                    if (work / "error").is_file() or proc.poll() is not None or time.monotonic() >= deadline:
                        error = work / "error"
                        raise RuntimeError(error.read_text(encoding="utf-8") if error.exists() else
                                           f"kritarunner exit={proc.poll()}\n" +
                                           (work / "log").read_bytes()[-2000:].decode(errors="replace"))
                    time.sleep(.1)
                session = (work / "ready").read_text()
                cli = work / "skill" / "krita-agent-bridge" / "scripts" / "client.py"

                def call(method, params=None, request_id=None, fail=False):
                    cmd = [sys.executable, str(cli), method, "--session", session, "--timeout", "6",
                           "--id", request_id or str(uuid4()), "--file", "-"]
                    output = subprocess.run(cmd, input=json.dumps(params or {}).encode(), capture_output=True, timeout=15, **options)
                    data = json.loads(output.stdout)
                    assert data["ok"] == (not fail), data
                    return data["error" if fail else "result"]

                status = call("status")
                assert status["version"] == build.VERSION and "styles" in status["ai"]
                assert status["history"] == {"per_document": 32, "shared_bytes": 128_000_000}
                summary = call("status", {"include_styles": False})
                assert summary["session"] == session and "styles" not in summary["ai"]
                assert call("status", {"include_styles": 0}, fail=True)["code"] == "invalid_params"
                catalog = call("describe")
                for key in ("groups", "categories"):
                    listed = [method for group in catalog[key].values() for method in group]
                    assert sorted(listed) == sorted(catalog["operations"])
                for removed in ("list_brushes", "translate_layer", "get_style_profile", "save_style_profile"):
                    assert removed not in catalog["operations"]
                    call(removed, fail=True)
                create = dict(name="Temporary drawing", width=16, height=12, show=False)
                key = str(uuid4())
                doc = call("create_document", create, key)["document"]
                call("set_selection", {"document": doc, "type": "lasso", "points": [[1, 1], [3, 1], [1, 3]]},
                     fail=True)
                assert doc == call("create_document", create, key)["document"]
                assert call("get_document", {"document": doc})["width"] == 16
                before = call("get_document", {"document": doc})
                tree = call("list_layers", {"document": doc})
                paint = next(n["layer"] for n in tree["layers"] if n["type"] == "paintlayer")
                layer_parameters = call("describe", {"method": "create_layer"})["details"]["variant_parameters"]
                assert layer_parameters["choices"]["transparencymask"] == "parent, initial?"
                for method, params in (
                    ("create_layer", {"type": "transparencymask", "parent": paint, "name": "Invalid",
                                      "adjustment": "levels", "generator": "gradient", "config": {"unexpected": 1}}),
                    ("create_layer", {"type": "transparencymask", "name": "Missing parent"}),
                    ("create_layer", {"type": "filterlayer", "name": "Missing adjustment"}),
                    ("set_selection", {"type": "ellipse", "rect": [1, 1, 4, 4], "path": "ignored"}),
                    ("set_selection", {"type": "modify", "operation": "feather"}),
                    ("update_layer", {"layer": paint, "config": {}, "visible": False}),
                    ("apply_tool", {"tool": "fill", "layer": paint}),
                    ("read_region", {"source": "mask", "rect": [0, 0, 1, 1]}),
                    ("write_region", {"source": "mask", "layer": paint, "rect": [0, 0, 1, 1],
                                      "alpha": "preserve", "path": str(work / "unused.png")}),
                    ("fill_shape", {"layer": paint, "color": "#336699", "shape": "rectangle",
                                    "rect": [1, 1, 4, 4], "brush": "ignored", "size": 4}),
                    ("transform_layer", {"layer": paint, "operation": "translate", "dx": 1, "dy": 1, "angle_deg": 5}),
                ):
                    assert call(method, {"document": doc, **params}, fail=True)["code"] == "invalid_params"
                assert call("list_layers", {"document": doc}) == tree
                assert call("get_document", {"document": doc}) == before
                layer = call("create_layer", dict(document=doc, name="Ink"))["layer"]
                preview = Path(call("preview", dict(document=doc))["path"])
                assert preview.parent == work / "state" / "sessions" / session / "previews"
                assert preview.is_file() and preview.with_suffix(".owned").is_file()
                stroke = call("update_layer", dict(document=doc, layer=layer, name="Line"))
                noop = call("update_layer", dict(document=doc, layer=layer, name="Line"))
                assert noop["changed"] is False and "edit" not in noop
                path = str(work / "editable.kra")
                call("save_copy", dict(document=doc, path=path))
                assert call("save_copy", dict(document=doc, path=path), fail=True)["code"] == "file_exists"
                reopened = call("open_document", dict(path=path, show=False))["document"]
                assert reopened != doc
                assert call("open_document", dict(path=path, show=False))["document"] == reopened
                assert {doc, reopened} <= {item["document"] for item in call("list_documents")["documents"]}
                assert call("undo_edit", dict(document=reopened, edit=stroke["edit"]), fail=True)["code"] == "edit_unavailable"
                call("undo_edit", dict(document=doc, edit=stroke["edit"]))
                assert any(n["name"] == "Ink" for n in call("list_layers", {"document": doc})["layers"])
                assert any(n["name"] == "Line" for n in call("list_layers", {"document": reopened})["layers"])
                call("export_png", dict(document=reopened, path=str(work / "output.png")))
                assert (work / "output.png").read_bytes().startswith(b"\x89PNG")
                assert not (work / "output.owned").exists()
                if gui:
                    assert call("activate_document", dict(document=reopened))["active"]
                    assert call("open_document", dict(path=path))["active"]
                    smoke = subprocess.run([sys.executable, str(root / "tests" / "gui_smoke.py"), "--session", session],
                                           capture_output=True, text=True, timeout=65, **options)
                    assert smoke.returncode == 0, smoke.stdout + smoke.stderr
                    print("PASS: GUI activation, original brush drawing, erase and undo")
                    from brush_outline_native import check_brush_outline
                    check_brush_outline(call, cli, session, options, work)
                    print("PASS: native FX settings, editable KRA, rendered PNG, first-style undo and brush outlines")
                    check_examples(root, call, cli, session, options, work)
                (work / "stop").touch()
                exit_code = proc.wait(timeout=35)
                assert (work / "done").is_file(), (work / "log").read_bytes()[-1800:].decode(errors="replace")
                assert (work / "state" / "sessions" / session / "closed").is_file()
                if exit_code:
                    raise RuntimeError(f"kritarunner exited with {exit_code} after completing tests")
            finally:
                if proc.poll() is None:
                    (work / "stop").touch()
                    try:
                        proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
        if demo_output is not None:
            demo_output.parent.mkdir(parents=True, exist_ok=True)
            with demo_output.open("xb") as out:
                out.write((work / "hello_krita.png").read_bytes())
            print(f"Verified example saved to {demo_output}")
    print("PASS: native layers, masked pixels, selections, AI candidate application, packaged client, document isolation and file round trip")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner", default=shutil.which("kritarunner.com") or shutil.which("kritarunner"),
                        help="path to Krita's kritarunner executable")
    parser.add_argument("--gui", action="store_true", help="also exercise a native test window (requires Pillow)")
    parser.add_argument("--importer", type=Path, help="test using plugin_importer.py from a trusted Krita installation")
    parser.add_argument("--demo-output", type=Path, help="with --gui, save the verified hello_krita PNG to a new path")
    args = parser.parse_args()
    if not args.runner:
        parser.error("pass --runner with the path to kritarunner")
    if args.demo_output is not None:
        path = args.demo_output.expanduser().absolute()
        if not args.gui or path.suffix.lower() != ".png" or path.exists() or path.is_symlink():
            parser.error("--demo-output requires --gui and a new .png path")
        args.demo_output = path
    run(args.runner, args.gui, args.demo_output, args.importer)
