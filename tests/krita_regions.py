"""Run in kritarunner against a disposable sRGB RGBA/U8 document."""

from pathlib import Path
from tempfile import TemporaryDirectory

from krita import Krita
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QImage


def _reject(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError("Expected the operation to reject an incompatible state")


def check_erase(canvas, doc, view):
    """Exercise the native brush in a runner with a real, active view."""
    from importlib import import_module
    package_name = canvas.__class__.__module__.rsplit(".", 1)[0]
    paint = import_module(package_name + ".canvas_paint")
    node = doc.createNode("Eraser round trip", "paintlayer")
    assert doc.rootNode().addChildNode(node, None)
    w, h = 32, 32
    pixels = bytes((15, 25, 35, 255)) * (w * h)
    assert node.setPixelData(pixels, 0, 0, w, h)
    doc.refreshProjection()
    doc.waitForDone()
    previous = (view.eraserMode(), view.currentBlendingMode(), view.currentBrushPreset().name(),
                view.brushSize(), view.paintingOpacity(), doc.activeNode().uniqueId().toString())
    presets = Krita.instance().resources("preset")
    brush = next(name for name in presets if name.startswith("b) Basic-5 Size"))
    params = dict(brush=brush, mode="erase", strokes=[[[5, 16], [26, 16]]],
                  size=8, color="#c2a210")
    receipt = canvas._paint(doc, node, lambda: paint.draw_strokes(doc, node, params))
    assert bytes(node.pixelData(16, 16, 1, 1))[3] < 128
    current = (view.eraserMode(), view.currentBlendingMode(), view.currentBrushPreset().name(),
               view.brushSize(), view.paintingOpacity(), doc.activeNode().uniqueId().toString())
    assert current == previous
    canvas._undo(doc, receipt["edit"])
    assert bytes(node.pixelData(0, 0, w, h)) == pixels


def check_regions(canvas, doc, directory):
    from importlib import import_module
    package_name = canvas.__class__.__module__.rsplit(".", 1)[0]
    regions = import_module(package_name + ".canvas_regions")
    directory = Path(directory)
    node = doc.createNode("Region round trip", "paintlayer")
    assert doc.rootNode().addChildNode(node, None)
    rect = QRect(2, 3, 5, 1)
    layer = node.uniqueId().toString()
    params = {"layer": layer, "rect": list(rect.getRect())}
    old = bytes((25, 65, 155, 97)) * 5
    new = bytes((240, 128, 22, 0)) * 5
    coverage = bytes((0, 64, 128, 192, 255))
    assert node.setPixelData(old, *rect.getRect())
    doc.refreshProjection()
    doc.waitForDone()

    def region(method, **overrides):
        return regions.region_call(canvas, doc, method, overrides)

    def pixels():
        return bytes(node.pixelData(*rect.getRect()))

    work = region("read_region", **params, path=str(directory / "original.png"))
    assert regions._load(work["path"], rect) == old
    region("read_region", rect=params["rect"], source="projection", path=str(directory / "projection.png"))
    patch = QImage(regions._swap_rb(new), 5, 1, 20, QImage.Format_RGBA8888).copy()
    assert patch.save(str(directory / "patch.png"))
    mask = QImage(coverage, 5, 1, 5, QImage.Format_Grayscale8).copy()
    assert mask.save(str(directory / "mask.png"))
    assert region("get_selection")["bounds"] is None
    first = region("set_selection", type="rect", rect=[0, 0, 2, 2])
    polygon = region("set_selection", type="polygon", points=[[4, 4], [8, 4], [8, 8], [4, 8]])
    assert region("get_selection")["bounds"] == [4, 4, 4, 4]
    canvas._undo(doc, polygon["edit"])
    placed = region("set_selection", type="file", rect=params["rect"], path=str(directory / "mask.png"))
    selection = region("get_selection", include_mask=True, path=str(directory / "selection.png"))
    assert selection["bounds"] == [3, 3, 4, 1]
    assert regions._load(selection["path"], QRect(*selection["bounds"]), mask=True) == coverage[1:]
    data = dict(params, path=str(directory / "patch.png"), expected=work["fingerprint"])
    modified = doc.modified()
    for source in ("projection", "pixel", None, "mask"):
        _reject(lambda: region("write_region", **data, source=source))
        assert pixels() == old and doc.modified() == modified, source
    edited = region("write_region", **data, source="pixels", alpha="preserve")
    after = pixels()
    assert after[0:4] == old[0:4] and after[-4:] == new[-4:-1] + old[-1:]
    assert after[8:12] == bytes((133, 97, 88, 97))
    _reject(lambda: region("write_region", **data))
    assert node.setPixelData(bytes((9, 8, 7, 6)), 4, 3, 1, 1)
    _reject(lambda: canvas._undo(doc, edited["edit"]))
    assert node.setPixelData(after, *rect.getRect())
    canvas._undo(doc, edited["edit"])
    assert pixels() == old
    replaced = region("write_region", **data, alpha="replace")
    after = pixels()
    assert after[8:12] == old[8:11] + bytes((48,)) and after[-4:] == new[-4:]
    canvas._undo(doc, replaced["edit"])
    node.setAlphaLocked(True)
    _reject(lambda: region("write_region", **data, alpha="replace"))
    assert pixels() == old
    node.setAlphaLocked(False)
    clear = region("set_selection", type="clear")
    assert region("get_selection")["bounds"] is None
    canvas._undo(doc, clear["edit"])
    assert bytes(doc.selection().pixelData(*rect.getRect())) == coverage
    canvas._undo(doc, placed["edit"])
    assert region("get_selection")["bounds"] == [0, 0, 2, 2]
    canvas._undo(doc, first["edit"])
    assert region("get_selection")["bounds"] is None
    check_history(canvas, doc, node, work, params)


def check_history(canvas, doc, node, snapshot, params):
    from krita_agent_bridge.canvas import HISTORY_PER_DOCUMENT
    from krita_agent_bridge.documents import document_id, prune_closed

    key = document_id(doc)
    layer = params["layer"]
    def call(method, **fields):
        return canvas.call(method, dict(document=key, **fields))

    name = node.name()
    renamed = call("update_layer", layer=layer, name="Temporary name")
    call("undo_edit", edit=renamed["edit"])
    doc.setModified(False)
    unchanged = [
        call("update_layer", layer=layer, name=name),
        call("set_selection", type="clear"),
        call("write_region", **params, path=snapshot["path"], expected=snapshot["fingerprint"]),
    ]
    assert all(not r["changed"] and "edit" not in r for r in unchanged), unchanged
    assert not doc.modified()
    assert call("redo_edit", edit=renamed["edit"])["redone"]
    assert node.name() == "Temporary name"
    first = call("set_selection", type="rect", rect=[1, 1, 3, 3])
    repeat = call("set_selection", type="rect", rect=[1, 1, 3, 3])
    assert not repeat["changed"] and "edit" not in repeat

    other = Krita.instance().createDocument(8, 8, "Other document", "RGBA", "U8", "", 72.0)
    other_id = document_id(other)
    other_layer = other.rootNode().childNodes()[0].uniqueId().toString()
    try:
        for index in range(HISTORY_PER_DOCUMENT + 1):
            receipt = canvas.call("update_layer", dict(document=other_id, layer=other_layer, name=f"V{index}"))
            if index == 0:
                oldest = receipt["edit"]
        _reject(lambda: canvas._undo(other, oldest))
        assert oldest not in canvas._history
        assert call("undo_edit", edit=first["edit"])["undone"]
        assert call("undo_edit", edit=renamed["edit"])["undone"]
        assert node.name() == name
    finally:
        other.close()
        canvas.prune_history(prune_closed())
    assert all(item[0]["document"] != other_id for item in canvas._history.values())
    assert canvas._history_bytes == sum(entry[2] for entry in canvas._history.values())


def run(args):
    """Use PYTHONPATH=<repository>/tests; kritarunner -s krita_regions -f run."""
    import importlib
    import sys
    import types

    app = Krita.instance()
    assert "kritarunner" in app.getAppDataLocation().lower()
    source = Path(__file__).resolve().parents[1] / "krita_agent_bridge"
    package = types.ModuleType("bridge_region_test")
    package.__path__ = [str(source)]
    sys.modules[package.__name__] = package
    canvas = importlib.import_module(package.__name__ + ".canvas").Canvas()
    doc = app.createDocument(32, 32, "Region test", "RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc", 72.0)
    assert doc is not None
    with TemporaryDirectory() as directory:
        check_regions(canvas, doc, directory)
    print("Verified Krita region and selection edits, conflicts, and undo.", flush=True)
