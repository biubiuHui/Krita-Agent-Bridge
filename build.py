"""Build the Krita importer, standalone Skill and optional source release."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from runpy import run_path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
PLUGIN = ROOT / "krita_agent_bridge"
SKILL = ROOT / "skill" / "krita-agent-bridge"
VERSION = run_path(str(PLUGIN / "version.py"))["VERSION"]

# Review new files explicitly. A partial checkout must never become an installer.
PLUGIN_FILES = """
    __init__.py canvas.py canvas_io.py canvas_paint.py canvas_regions.py catalog.py
    client.py diffusion.py documents.py editing.py extension.py history.py layer_ops.py
    layer_style.py manual.html native_history.py native_layers.py native_tools.py
    paint_history.py paint_state.py pixel_math.py storage.py style_undo.py version.py
""".split()
SKILL_FILES = """
    SKILL.md references/ai-diffusion.md references/native-editing.md references/outlines.md
    scripts/brush_outline.py scripts/client.py
""".split()
SOURCE_FILES = """
    .flake8 .gitattributes .gitignore .github/workflows/test.yml .github/workflows/release.yml
    .github/ISSUE_TEMPLATE/bug_report.yml .github/ISSUE_TEMPLATE/feature_request.yml
    .github/PULL_REQUEST_TEMPLATE.md
    README.md README.zh-CN.md CHANGELOG.md CONTRIBUTING.md SECURITY.md
    build.py requirements-dev.txt scripts/generate_api.py
    docs/api-reference.md docs/architecture.md docs/images/demo.png docs/installation.md
    docs/native-editing-design.md docs/quickstart.md docs/troubleshooting.md
    examples/README.md examples/_bridge.py examples/brush_outline.py examples/hello_krita.py
    examples/layer_editing.py
    tests/brush_outline_geometry.py tests/brush_outline_native.py tests/gui_smoke.py
    tests/krita_editing.py tests/krita_regions.py tests/krita_structure.py tests/krita_style_history.py
    tests/krita_styles.py tests/native_smoke.py tests/style_panel.py tests/test_blend.py
    tests/test_build.py tests/test_catalog.py tests/test_client.py tests/test_history.py
    tests/test_storage.py
""".split()

Entries = dict[str, bytes]


def content(path: Path) -> bytes:
    if not path.is_file() or path.is_symlink() or path.resolve() != path:
        raise SystemExit(f"Missing or linked release file: {path.relative_to(ROOT)}")
    data = path.read_bytes()
    if not data:
        raise SystemExit(f"Empty release file: {path.relative_to(ROOT)}")
    if path.suffix == ".png":
        return data
    if path.suffix == ".py":
        compile(data, str(path), "exec")
    return data.replace(b"\r\n", b"\n")


def check_manifest(folder: Path, names: list[str]) -> None:
    for path in folder.rglob("*"):
        if path.suffix in {".py", ".html", ".md", ".yaml", ".yml"} and path.relative_to(folder).as_posix() not in names:
            raise SystemExit(f"Review and add to the build manifest: {path.relative_to(ROOT)}")


def archive(entries: Entries) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as out:
        for name, data in sorted(entries.items()):
            entry = ZipInfo(name)  # Fixed timestamp and Unix modes on every platform.
            entry.create_system = 3
            entry.external_attr = (0o40755 if name.endswith("/") else 0o100644) << 16
            out.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return buffer.getvalue()


def publish(path: Path, data: bytes, check: bool) -> None:
    if path.is_file() and path.read_bytes() == data:
        return
    if check:
        raise SystemExit(f"Out of date: {path.relative_to(ROOT)}. Rebuild the requested packages.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        staged = Path(pending.name)
        try:
            pending.write(data)
        except BaseException:
            pending.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def packages_for_release(release: bool) -> dict[str, bytes]:
    check_manifest(PLUGIN, PLUGIN_FILES)
    check_manifest(SKILL, SKILL_FILES)
    license_text = content(ROOT / "LICENSE")
    desktop = "krita_agent_bridge.desktop"
    plugin = {f"krita_agent_bridge/{name}": content(PLUGIN / name) for name in PLUGIN_FILES}
    plugin[desktop] = content(ROOT / desktop)
    skill = {f"krita-agent-bridge/{name}": content(SKILL / name) for name in SKILL_FILES if name != "scripts/client.py"}
    skill["krita-agent-bridge/scripts/client.py"] = plugin["krita_agent_bridge/client.py"]
    # The importer needs an explicit directory alongside the desktop file.
    packages = {
        f"Krita-Agent-Bridge-{VERSION}.zip": archive(
            {**plugin, "krita_agent_bridge/": b"", "krita_agent_bridge/LICENSE": license_text}),
        f"krita-agent-bridge-skill-{VERSION}.zip": archive({**skill, "krita-agent-bridge/LICENSE": license_text}),
    }
    if release:
        for folder in ("docs", "examples", "scripts", "tests", ".github"):
            check_manifest(ROOT / folder, [name.removeprefix(folder + "/") for name in SOURCE_FILES
                                           if name.startswith(folder + "/")])
        source = {name: content(ROOT / name) for name in SOURCE_FILES}
        source["LICENSE"] = license_text
        source.update(plugin)
        source.update((f"skill/{name}", data) for name, data in skill.items())
        # Keep the README download links functional even without Git or a remote.
        source.update((f"dist/{name}", data) for name, data in packages.items())
        packages[f"krita-agent-bridge-source-{VERSION}.zip"] = archive(
            {f"krita-agent-bridge-{VERSION}/{name}": data for name, data in source.items()})
        hashes = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(packages.items()))
        packages[f"SHA256SUMS-{VERSION}.txt"] = hashes.encode("ascii")
    return packages


def build(check: bool = False, release: bool = False) -> None:
    packages = packages_for_release(release)
    copy = SKILL / "scripts" / "client.py"
    client = content(PLUGIN / "client.py")
    if copy.is_symlink() or copy.resolve() != copy:
        raise SystemExit("Refusing a linked Skill client")
    if not copy.exists() or copy.read_bytes().replace(b"\r\n", b"\n") != client:
        publish(copy, client, check)
    for name, data in packages.items():
        publish(ROOT / "dist" / name, data, check)
        print(f"dist/{name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check all requested outputs without writing")
    parser.add_argument("--release", action="store_true", help="include project source, examples and SHA-256 sums")
    args = parser.parse_args()
    build(check=args.check, release=args.release)
