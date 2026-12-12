"""Exercise the receipt ordering and accounting rules without Krita or Qt."""
from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType
import unittest


package = ModuleType("bridge_history_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "krita_agent_bridge")]
sys.modules[package.__name__] = package
history = import_module(package.__name__ + ".history")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.edits = history.EditHistory()
        self.calls = []

    def record(self, doc, size=1, **options):
        def undo(document, layer):
            self.calls.append(("undo", document, layer))

        def redo(document, layer):
            self.calls.append(("redo", document, layer))

        return self.edits.record(doc, "layer", undo, size, redo=redo, **options)["edit"]

    def step(self, doc, key, redo=False):
        return self.edits.step(doc, key, lambda action, anchor, locked: action(doc, anchor), redoing=redo)

    def reject(self, code, doc, key, redo=False):
        before = self.calls.copy()
        with self.assertRaises(history.BridgeError) as error:
            self.step(doc, key, redo)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.calls, before)

    def test_order_and_distinct_anchors(self):
        first = self.record("A", anchor="parent", redo_anchor="restored")
        second = self.record("A")
        self.reject("edit_unavailable", "B", second)
        self.reject("edit_order", "A", first)
        self.assertTrue(self.step("A", second)["undone"])
        self.step("A", first)
        self.reject("edit_order", "A", second, redo=True)
        self.assertTrue(self.step("A", first, redo=True)["redone"])
        self.assertEqual(self.calls, [("undo", "A", "layer"), ("undo", "A", "parent"),
                                      ("redo", "A", "restored")])

    def test_failed_action_does_not_advance_order(self):
        def conflict(action, anchor, allow_locked):
            raise history.BridgeError("edit_conflict", "manual edit")

        key = self.record("A")
        for redo in (False, True):
            with self.assertRaises(history.BridgeError):
                self.edits.step("A", key, conflict, redoing=redo)
            self.step("A", key, redo=redo)
        self.assertFalse(self.edits.undone)
        self.assertEqual(self.edits.bytes_used, 1)

    def test_new_branch_discards_only_its_own_redos(self):
        first, second, other = self.record("A", 2), self.record("A", 3), self.record("B", 5)
        self.step("A", second)
        self.step("B", other)
        self.step("A", first)
        self.record("A", 7)
        self.reject("edit_unavailable", "A", second, redo=True)
        self.reject("edit_unavailable", "A", first, redo=True)
        self.assertEqual(self.edits.bytes_used, 12)
        self.step("B", other, redo=True)

    def test_shared_budget_preserves_redo_prerequisites(self):
        size = history.HISTORY_BYTES_LIMIT // 3
        first = self.record("A", size)
        other = self.record("B", size)
        second = self.record("A", size)
        self.step("A", second)
        self.step("A", first)
        newest = self.record("C", size)
        self.assertEqual(list(self.edits.entries), [first, other, newest])
        self.assertEqual(self.edits.bytes_used, 3 * size)
        self.step("A", first, redo=True)
        self.reject("edit_unavailable", "A", second, redo=True)
        oversized = self.record("B", history.HISTORY_BYTES_LIMIT + 1)
        self.assertEqual(list(self.edits.entries), [oversized])
        self.step("B", oversized)

    def test_document_limits_and_close(self):
        other = self.record("B", 10)
        keys = [self.record("A") for _ in range(history.HISTORY_PER_DOCUMENT + 1)]
        self.assertNotIn(keys[0], self.edits.entries)
        self.assertEqual(self.edits.bytes_used, history.HISTORY_PER_DOCUMENT + 10)
        self.step("B", other)
        self.step("A", keys[-1])
        self.edits.prune({"B"})
        self.assertEqual(self.edits.undone, {"B": [other]})
        self.assertEqual(self.edits.bytes_used, 10)
        self.edits.clear()
        self.assertFalse(self.edits.entries)
        self.assertFalse(self.edits.undone)
        self.assertEqual(self.edits.bytes_used, 0)


if __name__ == "__main__":
    unittest.main()
