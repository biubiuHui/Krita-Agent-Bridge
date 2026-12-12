"""File protocol and CLI tests with isolated mailboxes and no real polling delays."""
from contextlib import ExitStack, redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4


spec = spec_from_file_location("bridge_test_client", Path(__file__).resolve().parents[1]
                               / "krita_agent_bridge" / "client.py")
client = module_from_spec(spec)
spec.loader.exec_module(client)


class ClientTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(TemporaryDirectory())).resolve()
        stack.enter_context(patch.dict(os.environ, KRITA_AGENT_BRIDGE_HOME=str(self.home)))
        self.now = 1_750_000_000.0
        self.on_poll = None
        clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now, sleep=self.advance)
        stack.enter_context(patch.object(client, "time", clock))
        self.key = str(uuid4())
        self.filename = self.key + ".json"
        self.params = {"document": "D", "name": "线稿"}

    def advance(self, seconds):
        self.now += seconds
        if self.on_poll:
            self.on_poll()

    def session(self, age=0):
        folder = self.home / "sessions" / str(uuid4())
        (folder / "inbox").mkdir(parents=True)
        (folder / "receipts").mkdir()
        live = folder / "live"
        live.touch()
        os.utime(live, (self.now - age, self.now - age))
        return folder

    def reject(self, code, function, *args, **kwargs):
        with self.assertRaises(client.BridgeError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)
        return str(raised.exception)

    def cli(self, *args, stdin=b""):
        output = StringIO()
        with TextIOWrapper(BytesIO(stdin), encoding="utf-8") as stream, redirect_stdout(output), \
                patch.object(sys, "stdin", stream), patch.object(sys, "argv", ["client.py", *args]):
            status = client.main()
        self.assertTrue(output.getvalue().isascii())
        reply = json.loads(output.getvalue())
        self.assertEqual(status, 0 if reply["ok"] else 1)
        return reply

    def test_discovery_ignores_stale_heartbeats_and_requires_a_choice(self):
        self.reject("offline", client.select_session, None, self.key)
        stale = self.session(client.HEARTBEAT_TTL)
        fresh = self.session()
        self.assertEqual(client.select_session(None, self.key), fresh)
        second = self.session()
        message = self.reject("choose_session", client.select_session, None, self.key)
        self.assertIn(fresh.name, message)
        self.assertIn(second.name, message)
        self.assertNotIn(stale.name, message)
        self.assertEqual(client.select_session(second.name.upper(), self.key), second)
        (fresh / "inbox" / self.filename).touch()
        self.assertEqual(client.select_session(None, self.key), fresh)
        self.reject("offline", client.call, "status", {}, self.key, .1, stale.name)
        self.assertFalse(list((stale / "inbox").iterdir()))

    def test_timeout_then_retry_preserves_original_request_and_expiry(self):
        owner = self.session()
        started = self.now
        receipt = owner / "receipts" / self.filename
        digest = client.fingerprint("create_layer", self.params)

        def claim_original():
            client.atomic_json(receipt, {"digest": digest})
            self.on_poll = None

        self.on_poll = claim_original
        message = self.reject("timeout", client.call, "create_layer", self.params, self.key, .2)
        self.assertIn("--id " + self.key, message)
        self.assertIn("--session " + owner.name, message)
        inbox = owner / "inbox" / self.filename
        original = inbox.read_bytes()
        self.assertEqual(json.loads(original), dict(id=self.key, method="create_layer", params=self.params,
                                                    protocol=client.PROTOCOL, expires=started + .2))
        self.assertEqual(list(inbox.parent.iterdir()), [inbox])
        other = self.session()
        response = dict(id=self.key, session=owner.name, ok=True, result={"edit": "once"})

        def finish_original():
            self.assertEqual(inbox.read_bytes(), original)
            self.assertEqual(json.loads(receipt.read_bytes()), {"digest": digest})
            client.atomic_json(receipt, {"digest": digest, "response": response})
            inbox.unlink()

        self.on_poll = finish_original
        reordered = {"name": "线稿", "document": "D"}
        self.assertEqual(client.call("create_layer", reordered, self.key, 1), response)
        self.on_poll = None
        (owner / "live").unlink()
        self.assertEqual(client.call("create_layer", self.params, self.key.upper(), 1), response)
        for folder in (owner, other):
            self.assertFalse(list((folder / "inbox").iterdir()))

    def test_incomplete_receipt_never_redirects_to_another_instance(self):
        owner, other = self.session(), self.session()
        pending = {"digest": client.fingerprint("create_layer", self.params)}
        client.atomic_json(owner / "receipts" / self.filename, pending)
        (owner / "live").unlink()
        self.reject("offline", client.call, "create_layer", self.params, self.key, 1)
        self.reject("id_conflict", client.call, "create_layer", {"name": "changed"}, self.key, 1)
        self.assertFalse(list((other / "inbox").iterdir()))
        client.atomic_json(other / "receipts" / self.filename, pending)
        self.reject("choose_session", client.call, "create_layer", self.params, self.key, 1)

    def test_cli_replays_success_and_error_with_utf8_inputs(self):
        folder = self.session()
        path = self.home / "图层.json"
        text = json.dumps(self.params, ensure_ascii=False)
        path.write_text(text, encoding="utf-8-sig")
        receipt = folder / "receipts" / self.filename
        args = ("create_layer", "--id", "{" + self.key.upper() + "}", "--session", folder.name)
        digest = client.fingerprint("create_layer", self.params)
        for result in (dict(ok=True, result=self.params),
                       dict(ok=False, error={"code": "layer_locked", "message": "已锁定"})):
            response = dict(id=self.key, session=folder.name, **result)
            client.atomic_json(receipt, {"digest": digest, "response": response})
            for source in (("--json", text), ("--file", str(path)), ("--file", "-")):
                with self.subTest(source=source, success=result["ok"]):
                    self.assertEqual(self.cli(*args, *source, stdin=path.read_bytes()), response)
        self.reject("id_conflict", client.call, "delete_layer", self.params, self.key, 1)
        self.assertFalse(list((folder / "inbox").iterdir()))

    def test_invalid_inputs_never_publish(self):
        folder = self.session()
        for value in ("../bad-id", "", "not-a-uuid"):
            self.reject("invalid_id", client.call, "status", {}, value, .1)
            for flag in ("--id", "--session"):
                self.assertEqual(self.cli("status", flag, value)["error"]["code"], "invalid_id")
        for timeout in (0, -1, float("nan"), float("inf")):
            self.reject("invalid_timeout", client.call, "status", {}, self.key, timeout)
        self.assertEqual(self.cli("status", "--json", "[]")["error"]["code"], "invalid_params")
        self.assertEqual(self.cli("status", "--file", "-", stdin=b"{")["error"]["code"], "client_error")
        self.assertFalse(list((folder / "inbox").iterdir()))

    def test_size_limits_apply_before_decoding_and_after_enveloping(self):
        folder = self.session()
        with patch.object(client, "MAX_BYTES", 256):
            path = self.home / "large.json"
            # Truncating a valid JSON object followed by whitespace must never run it.
            path.write_bytes(b"{}" + b" " * 255)
            for source in (str(path), "-"):
                reply = self.cli("status", "--file", source, stdin=path.read_bytes())
                self.assertEqual(reply["error"]["code"], "request_too_large")
            reply = self.cli("status", "--file", "-", stdin=b" " * 256 + b"\xe6")
            self.assertEqual(reply["error"]["code"], "request_too_large")
            self.reject("request_too_large", client.call, "create_layer", {"name": "画" * 64}, self.key, .1)
        self.assertFalse(list((folder / "inbox").iterdir()))

    def test_failed_atomic_write_preserves_previous_receipt(self):
        path = self.session() / "receipts" / self.filename
        previous = {"digest": client.fingerprint("status", {})}
        client.atomic_json(path, previous)
        with self.assertRaises(ValueError):
            client.atomic_json(path, {"digest": previous["digest"], "response": float("nan")})
        self.assertEqual(json.loads(path.read_bytes()), previous)
        self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
