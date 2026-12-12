"""Check the public field contract without loading Krita or Qt."""
import json
from pathlib import Path
from runpy import run_path
import unittest


catalog = run_path(str(Path(__file__).resolve().parents[1] / "krita_agent_bridge" / "catalog.py"))
describe = catalog["describe"]
validate = catalog["validate"]


class CatalogTests(unittest.TestCase):
    def test_discovery(self):
        directory = describe({})
        self.assertEqual(set(directory["groups"]), {"core", "ai_diffusion"})
        for key in ("groups", "categories"):
            members = [name for group in directory[key].values() for name in group]
            self.assertCountEqual(members, directory["operations"])
        for method in directory["operations"]:
            with self.subTest(method=method):
                entry = json.loads(json.dumps(describe({"method": method}), allow_nan=False))
                self.assertEqual(entry["method"], method)
                validate(method, entry["example"])
                with self.assertRaises(ValueError):
                    validate(method, {**entry["example"], "unknown_field": 1})

    def test_status(self):
        self.assertTrue(describe({"method": "status"})["details"]["include_styles"]["default"])
        for value in (False, True):
            validate("status", {"include_styles": value})
        for value in (0, 1, None, "false"):
            with self.assertRaises(ValueError):
                validate("status", {"include_styles": value})

    def test_conditions(self):
        # Each valid request is paired with one field that must be added or
        # removed to make it invalid. Document and layer IDs are placeholders.
        target = dict(document="D", layer="L")
        patch = dict(document="D", rect=[0, 0, 2, 2])
        cases = [
            ("apply_tool", dict(target, tool="fill", point=[1, 1]), "point", None),
            ("apply_tool", dict(target, tool="fill", options={"mode": "selection"}), "point", [0, 0]),
            ("set_selection", dict(document="D", type="modify", operation="invert"), "radius_px", 0),
            ("update_layer", dict(target, config={}), "visible", False),
            ("read_region", dict(patch, source="mask", layer="L"), "layer", None),
            ("read_region", dict(patch, source="pixels", layer="L"), "layer", None),
            ("write_region", dict(patch, source="mask", layer="L", path="mask.png"), "alpha", "preserve"),
            ("edit_selection_content", dict(target, operation="paste", destination="current_layer"), "name", "Copy"),
            ("apply_result", dict(document="D", job="J", target="layer"), "name", "Copy"),
        ]
        for operation in ("grow", "shrink", "feather"):
            params = dict(document="D", type="modify", operation=operation, radius_px=0)
            cases.append(("set_selection", params, "radius_px", None))
        for method, params, key, value in cases:
            with self.subTest(method=method, params=params):
                self.assertIn("conditions", describe({"method": method})["details"])
                validate(method, params)
                invalid = dict(params)
                if value is None:
                    invalid.pop(key)
                else:
                    invalid[key] = value
                with self.assertRaisesRegex(ValueError, key):
                    validate(method, invalid)
        validate("read_region", patch)
        validate("read_region", dict(patch, source="projection"))
        validate("update_layer", dict(target, visible=False, name="Revised"))


if __name__ == "__main__":
    unittest.main()
