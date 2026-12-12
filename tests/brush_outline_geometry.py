"""Contour geometry tests independent of Krita. Run with Python and Pillow."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill/krita-agent-bridge/scripts"))
from brush_outline import MAX_POINTS, batches, check_layers, contours, execute


class ContourTests(unittest.TestCase):
    def test_interpolated_edge(self):
        alpha = Image.frombytes("L", (3, 3), bytes([0, 64, 0, 0, 255, 0, 0, 255, 0]))
        paths, clipped = contours(alpha, (8, 4), (25, 16))
        self.assertFalse(clipped)
        self.assertEqual(len(paths), 1)
        path = paths[0]
        self.assertEqual(path[0], path[-1])
        expected_y = 4.5 + (127.5 - 64) / (255 - 64)
        self.assertAlmostEqual(min(y for _, y in path), expected_y, places=3)

    def test_diagonally_touching_islands(self):
        image = Image.frombytes("L", (2, 2), bytes([255, 0, 0, 255]))
        paths, _ = contours(image, (4, 4), (16, 16))
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertEqual(path[0], path[-1])

    def test_canvas_boundary(self):
        paths, clipped = contours(Image.new("L", (3, 3), 255), (0, 0), (3, 3))
        self.assertTrue(clipped)
        for point in paths[0]:
            self.assertTrue(all(0 <= c <= 2 for c in point))

    def test_batches_keep_paths_intact(self):
        small = [[0, 0]] * 1500
        large = [[0, 0]] * (MAX_POINTS - 500)
        self.assertEqual(batches([small, large, small]), [[small], [large], [small]])
        with self.assertRaisesRegex(ValueError, "One contour"):
            batches([large + small])


class OutlineEditTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(source="source", parent="group", source_visible=True, replace="old",
                         name="Outline", visible=True, above="old", id=str(uuid4()), document="doc",
                         paths=[[[[2, 2], [3, 3], [2, 2]]]], rect=[0, 0, 5, 5], fingerprint="alpha",
                         brush="Fixture", size=2, opacity=1, color="#123456", session=str(uuid4()),
                         outline_count=1, clipped_to_canvas=False)
        self.rows = {key: dict(layer=key, name=name, type="paintlayer", parent="group", locked=False,
                               animated=False, visible=True, bounds=self.plan["rect"])
                     for key, name in (("source", "Source"), ("old", "Outline"))}

    def test_masked_source_duplicate_name_and_changed_parent(self):
        source_child = dict(layer="mask", parent="source")
        with self.assertRaisesRegex(ValueError, "child masks"):
            check_layers(self.plan, dict(self.rows, mask=source_child))
        with self.assertRaisesRegex(ValueError, "already exists"):
            check_layers(dict(self.plan, replace=None), self.rows, before_create=True)
        self.rows["source"]["parent"] = "another group"
        with self.assertRaisesRegex(ValueError, "moved"):
            check_layers(self.plan, self.rows, before_create=True)

    def test_rollback_if_old_outline_changes_during_drawing(self):
        for field, value in (("visible", False), ("parent", "another group"), ("name", "Renamed")):
            with self.subTest(field=field), TemporaryDirectory() as tmp:
                rows = {key: dict(row) for key, row in self.rows.items()}
                undone = []
                def call(session, method, params, request_id=None):
                    if method == "list_layers":
                        return dict(layers=list(rows.values()))
                    if method == "read_region":
                        return dict(fingerprint="alpha")
                    if method == "get_selection":
                        return dict(bounds=None)
                    if method == "create_layer":
                        self.assertEqual(params["parent"], "group")
                        rows["new"] = dict(rows["old"], layer="new")
                        return dict(layer="new", edit="added")
                    if method == "draw_strokes":
                        rows["old"][field] = value
                        return dict(layer="new", edit="painted")
                    if method == "undo_edit":
                        undone.append(params["edit"])
                        return {}
                    self.fail(f"Unexpected write: {method}")
                with patch("brush_outline.rpc", side_effect=call), patch("client.data_home", return_value=Path(tmp)):
                    result = execute(dict(self.plan), Path(tmp) / "recovery.json")
                self.assertFalse(result["ok"])
                self.assertEqual(result["edits"], [])
                self.assertEqual(undone, ["painted", "added"])
                self.assertEqual(rows["old"][field], value)

    def test_noop_brush_batch_has_no_undo_receipt(self):
        with TemporaryDirectory() as tmp:
            rows = dict(self.rows)
            def call(session, method, params, request_id=None):
                if method == "list_layers":
                    return dict(layers=list(rows.values()))
                if method == "read_region":
                    return dict(fingerprint="alpha")
                if method == "get_selection":
                    return dict(bounds=None)
                if method == "create_layer":
                    rows["new"] = dict(rows["old"], layer="new")
                    return dict(layer="new", edit="added")
                if method == "draw_strokes":
                    return dict(layer="new", changed=False)
                if method == "update_layer":
                    return dict(layer="old", edit="hidden")
                self.fail(method)
            with patch("brush_outline.rpc", side_effect=call), patch("client.data_home", return_value=Path(tmp)):
                result = execute(dict(self.plan), Path(tmp) / "recovery.json")
            self.assertEqual(result["edits"], ["added", "hidden"])


if __name__ == "__main__":
    unittest.main()
