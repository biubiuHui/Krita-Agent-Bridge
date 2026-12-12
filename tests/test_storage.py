"""Exercise preview ownership and retry preservation without Krita or Qt."""
from importlib import import_module
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import ModuleType
import unittest
from unittest.mock import patch
from uuid import uuid4


package = ModuleType("bridge_storage_test")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "krita_agent_bridge")]
sys.modules[package.__name__] = package
storage = import_module(package.__name__ + ".storage")
client = import_module(package.__name__ + ".client")


class StorageTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        env = patch.dict(os.environ, KRITA_AGENT_BRIDGE_HOME=work.name)
        env.start()
        self.addCleanup(env.stop)
        self.sessions = Path(work.name) / "sessions"
        self.session = self.open_session()
        self.addCleanup(storage.mark_closed, self.session)

    def open_session(self):
        folder = self.sessions / str(uuid4())
        (folder / "receipts").mkdir(parents=True)
        (folder / "inbox").mkdir()
        (folder / "live").touch()
        storage.start_session(folder)
        return folder

    def close_session(self):
        (self.session / "live").unlink()
        storage.mark_closed(self.session)

    def clean(self, days=31):
        for _ in storage.cleanup_steps(self.sessions, time.time() + days * 86400):
            pass

    def preview(self):
        image = storage.preview_path()
        image.write_bytes(b"automatic preview")
        storage.note_output(image)
        return image

    def receipt(self, **kwargs):
        key = str(uuid4())
        path = self.session / "receipts" / (key + ".json")
        response = dict(id=key, session=self.session.name, ok=True, result={"data": "x" * 800})
        response.update(kwargs)
        client.atomic_json(path, {"digest": client.fingerprint("create_layer", {}), "response": response})
        return path

    def test_only_owned_unmodified_previews_expire(self):
        owned = self.preview()
        changed = self.preview()
        changed.write_bytes(b"replaced by user")
        explicit = owned.with_name(uuid4().hex + ".png")
        explicit.write_bytes(b"user output")
        storage.note_output(explicit)
        legacy = self.sessions.parent / (uuid4().hex + ".png")
        legacy.write_bytes(b"legacy preview")
        self.close_session()
        self.clean(6)
        self.assertTrue(owned.exists())
        self.clean(8)
        self.assertFalse(owned.exists())
        self.assertFalse(owned.with_suffix(".owned").exists())
        self.assertEqual(changed.read_bytes(), b"replaced by user")
        self.assertEqual(explicit.read_bytes(), b"user output")
        self.assertTrue(legacy.exists())

    def test_live_crashed_and_unrecognized_sessions_are_preserved(self):
        image, receipt = self.preview(), self.receipt()
        prior = receipt.read_bytes()
        self.clean()
        (self.session / "live").unlink()
        self.clean()
        (self.session / "closed").write_text("foreign marker", encoding="ascii")
        self.clean()
        (self.session / "closed").unlink()
        storage.mark_closed(self.session)
        (self.session / "live").touch()
        self.clean()
        self.assertTrue(image.exists())
        self.assertEqual(receipt.read_bytes(), prior)

    def test_retry_cannot_replay_in_another_session(self):
        path = self.receipt()
        old = path.read_bytes()
        self.close_session()
        live = self.open_session()
        self.addCleanup(storage.mark_closed, live)
        self.clean(29)
        self.assertEqual(path.read_bytes(), old)
        self.clean()
        expired = path.read_bytes()
        self.assertLess(len(expired), len(old))
        for session in (None, self.session.name):
            reply = client.call("create_layer", {}, path.stem, .1, session)
            self.assertEqual(reply["error"]["code"], "receipt_expired")
            self.assertEqual(reply["session"], self.session.name)
        with self.assertRaises(client.BridgeError) as err:
            client.call("create_layer", {"name": "new"}, path.stem, .1)
        self.assertEqual(err.exception.code, "id_conflict")
        self.assertFalse(list((live / "inbox").iterdir()))
        self.clean(90)
        self.assertEqual(path.read_bytes(), expired)

    def test_preserve_pending_errors_malformed_receipts_and_inbox(self):
        pending = self.receipt()
        client.atomic_json(pending, {"digest": "0" * 64})
        malformed = self.receipt()
        malformed.write_bytes(b"{" * 600)
        inbox = self.session / "inbox" / (str(uuid4()) + ".json")
        inbox.write_bytes(b"do not touch")
        files = [pending, malformed, inbox, self.receipt(session=str(uuid4())),
                 self.receipt(ok=False, error={"code": "geometry_uncertain"}),
                 self.receipt(result={"state": "running", "data": "x" * 800}),
                 self.receipt(result={})]
        saved = [p.read_bytes() for p in files]
        self.close_session()
        self.clean()
        self.assertEqual([p.read_bytes() for p in files], saved)

    def test_idle_tick_is_incremental(self):
        receipts = [self.receipt() for _ in range(8)]
        self.close_session()
        steps = storage.cleanup_steps(self.sessions, time.time() + 31 * 86400)
        left = len(receipts)
        for _ in steps:
            count = sum(json.loads(path.read_text())["response"]["ok"] for path in receipts)
            self.assertIn(left - count, (0, 1))
            left = count
        self.assertEqual(left, 0)


if __name__ == "__main__":
    unittest.main()
