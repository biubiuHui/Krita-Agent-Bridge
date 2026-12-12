"""Exercise distribution checks without touching the current dist directory."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import re
from runpy import run_path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
BUILD = run_path(str(ROOT / "build.py"))
VERSION = BUILD["VERSION"]
SOURCE_ZIP = f"krita-agent-bridge-source-{VERSION}.zip"
PLUGIN_ZIP = f"Krita-Agent-Bridge-{VERSION}.zip"
SKILL_ZIP = f"krita-agent-bridge-skill-{VERSION}.zip"


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outputs = BUILD["packages_for_release"](release=True)

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        with ZipFile(BytesIO(self.outputs[SOURCE_ZIP])) as source:
            source.extractall(work.name)
        self.root = Path(work.name) / f"krita-agent-bridge-{VERSION}"
        self.build = run_path(str(self.root / "build.py"))["build"]
        self.client = self.root / "skill/krita-agent-bridge/scripts/client.py"
        self.dist = self.root / "dist"

    def test_source_bundle_rebuilds_without_git(self):
        with redirect_stdout(StringIO()):
            self.build(release=True)
            self.build(check=True, release=True)
        self.assertFalse((self.root / ".git").exists())
        self.assertFalse(list(self.root.rglob("__pycache__")))
        self.assertEqual({p.name: p.read_bytes() for p in self.dist.iterdir()}, self.outputs)
        sums = self.outputs[f"SHA256SUMS-{VERSION}.txt"].decode().splitlines()
        self.assertCountEqual(sums, [f"{sha256(self.outputs[name]).hexdigest()}  {name}"
                                     for name in (PLUGIN_ZIP, SKILL_ZIP, SOURCE_ZIP)])

    def test_installers_and_canonical_client(self):
        # Different zlib versions can emit different bytes. Compare uncompressed entries.
        self.assertEqual(BUILD["content"](BUILD["SKILL"] / "scripts/client.py"),
                         BUILD["content"](BUILD["PLUGIN"] / "client.py"))
        for name, prefix in ((PLUGIN_ZIP, "krita_agent_bridge"), (SKILL_ZIP, "krita-agent-bridge")):
            with ZipFile(ROOT / "dist" / name) as actual, ZipFile(BytesIO(self.outputs[name])) as expected:
                self.assertEqual(actual.namelist(), expected.namelist())
                self.assertEqual(actual.read(prefix + "/LICENSE"), BUILD["content"](ROOT / "LICENSE"))
                if name == PLUGIN_ZIP:
                    self.assertTrue(actual.getinfo("krita_agent_bridge/").is_dir())
                    self.assertIn("krita_agent_bridge.desktop", actual.namelist())
                for path in expected.namelist():
                    self.assertEqual(actual.read(path), expected.read(path), path)

    def test_missing_or_unreviewed_modules_fail_before_writing(self):
        self.client.write_text("# stale", encoding="utf-8")
        for module in ("history.py", "paint_history.py", "pixel_math.py", "storage.py"):
            path = self.root / "krita_agent_bridge" / module
            original = path.read_bytes()
            path.unlink()
            with self.subTest(module=module), self.assertRaisesRegex(SystemExit, module):
                self.build()
            path.write_bytes(original)
        (self.root / "krita_agent_bridge/local_debug.py").write_text("pass", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "local_debug"):
            self.build()
        self.assertEqual(self.client.read_text(), "# stale")

    def test_check_does_not_repair_or_replace(self):
        self.client.write_text("# stale", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "client.py"):
            self.build(check=True)
        self.assertEqual(self.client.read_text(), "# stale")
        with redirect_stdout(StringIO()):
            self.build()
        self.assertEqual(self.client.read_bytes(), (self.root / "krita_agent_bridge/client.py").read_bytes())
        plugin = self.dist / PLUGIN_ZIP
        plugin.write_bytes(b"corrupt")
        with self.assertRaisesRegex(SystemExit, "Out of date"):
            self.build(check=True)
        self.assertEqual(plugin.read_bytes(), b"corrupt")

    def test_release_requires_tests_and_documentation(self):
        for name in ("tests/test_history.py", "docs/images/demo.png", "LICENSE"):
            path = self.root / name
            original = path.read_bytes()
            path.unlink()
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, path.name):
                self.build(release=True)
            path.write_bytes(original)

    def test_reference_and_local_links(self):
        generate = run_path(str(self.root / "scripts/generate_api.py"))["generate"]
        self.assertEqual((self.root / "docs/api-reference.md").read_text(encoding="utf-8"), generate())
        for path in self.root.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                relative = target.split("#")[0]
                if relative and "://" not in relative:
                    link = (path.parent / relative).resolve()
                    self.assertTrue(link.is_relative_to(self.root.resolve()) and link.exists(), (path, target))


if __name__ == "__main__":
    unittest.main()
