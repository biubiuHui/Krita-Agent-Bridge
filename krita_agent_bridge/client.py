"""Command line client for Krita Agent Bridge. Uses only Python's standard library."""
import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path


PROTOCOL = 1
MAX_BYTES = 4 * 1024 * 1024
HEARTBEAT_TTL = 45


class BridgeError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def data_home():
    override = os.getenv("KRITA_AGENT_BRIDGE_HOME")
    if override:
        return Path(override).expanduser().resolve()
    base = os.getenv("LOCALAPPDATA") if os.name == "nt" else os.getenv("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "KritaAgentBridge"


def atomic_json(path, value):
    fd, tmp = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, allow_nan=False)
        for attempt in range(8):
            try:
                os.replace(tmp, path)
                break
            except PermissionError as exc:
                # A Windows reader can briefly hold a handle without FILE_SHARE_DELETE.
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 7:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        Path(tmp).unlink(missing_ok=True)


def uuid_text(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise BridgeError("invalid_id", "Expected a UUID.")


def fingerprint(method, params):
    data = json.dumps([method, params], sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def alive(folder):
    try:
        return time.time() - (folder / "live").stat().st_mtime < HEARTBEAT_TTL
    except FileNotFoundError:
        return False


def select_session(session, request_id):
    root = data_home() / "sessions"
    if session is not None:
        return root / uuid_text(session)
    folders = list(root.iterdir()) if root.is_dir() else []
    previous = [p for p in folders if (p / "receipts" / (request_id + ".json")).is_file()
                or (p / "inbox" / (request_id + ".json")).is_file()]
    choices = previous or [p for p in folders if alive(p)]
    if len(choices) == 1:
        return choices[0]
    if choices:
        raise BridgeError("choose_session", "Pass --session with one of: " + ", ".join(p.name for p in choices))
    raise BridgeError("offline", "Open Krita with Krita Agent Bridge enabled, then try again.")


def parse_receipt(path, digest):
    if not path.is_file():
        return None
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if receipt["digest"] != digest:
        raise BridgeError("id_conflict", "This request ID already belongs to different arguments.")
    return receipt.get("response")


def call(method, params, request_id, timeout, session=None):
    request_id = uuid_text(request_id)
    if not isinstance(params, dict):
        raise BridgeError("invalid_params", "Parameters must be a JSON object.")
    if not math.isfinite(timeout) or timeout <= 0:
        raise BridgeError("invalid_timeout", "Timeout must be positive and finite.")
    digest = fingerprint(method, params)
    folder = select_session(session, request_id)
    receipt = folder / "receipts" / (request_id + ".json")
    response = parse_receipt(receipt, digest)
    if response is not None:
        return response
    if not alive(folder):
        raise BridgeError("offline", "This Krita session has stopped responding. Inspect the document before retrying an edit.")

    # Publish without replacing an existing request with the same UUID.
    request = {"protocol": PROTOCOL, "id": request_id, "method": method, "params": params,
               "expires": time.time() + timeout}
    payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise BridgeError("request_too_large", "Split this request into smaller batches.")
    target = folder / "inbox" / (request_id + ".json")
    fd, temp = tempfile.mkstemp(prefix=".request-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        try:
            if os.name == "nt":
                os.rename(temp, target)
            else:
                os.link(temp, target)
        except FileExistsError:
            pass
    finally:
        Path(temp).unlink(missing_ok=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = parse_receipt(receipt, digest)
        if response is not None:
            return response
        time.sleep(0.08)
    raise BridgeError("timeout", "Retry the identical request with --id " + request_id +
                      " --session " + folder.name + " to check its outcome.")


def read_params(source):
    raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise BridgeError("request_too_large", "JSON input is larger than 4 MiB.")
    return raw.decode("utf-8-sig")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", help="Use describe to list operations.")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--file", help="UTF-8 JSON parameter file, or - for stdin")
    inputs.add_argument("--json", help="JSON parameter object")
    parser.add_argument("--id", help="UUID for an idempotent retry")
    parser.add_argument("--session", help="UUID of a specific running Krita instance")
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args()
    request_id = str(uuid.uuid4()) if args.id is None else args.id
    try:
        request_id = uuid_text(request_id)
        if args.file == "-":
            raw = read_params(sys.stdin.buffer)
        elif args.file is not None:
            with Path(args.file).open("rb") as source:
                raw = read_params(source)
        else:
            raw = args.json if args.json is not None else "{}"
        response = call(args.method, json.loads(raw), request_id, args.timeout, args.session)
    except (BridgeError, ValueError, OSError, TypeError) as exc:
        response = {"ok": False, "id": request_id,
                    "error": {"code": getattr(exc, "code", "client_error"), "message": str(exc)}}
    # JSON ASCII escapes round-trip through legacy Windows pipes and consoles.
    print(json.dumps(response, ensure_ascii=True, allow_nan=False))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
