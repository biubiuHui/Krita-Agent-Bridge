"""Incremental maintenance of files owned by cleanly closed bridge sessions."""
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

from .client import MAX_BYTES, atomic_json


PREVIEW_TTL = 7 * 86400
RECEIPT_TTL = 30 * 86400
_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
_session = None
_pending = None


def start_session(folder):
    global _session, _pending
    _session, _pending = folder, None
    return cleanup_steps(folder.parent)


def preview_path():
    """Reserve an automatic output name for the current serial request."""
    global _pending
    if _session is None:
        raise ValueError("An active bridge session is required for automatic previews")
    directory = _session / "previews"
    directory.mkdir(mode=0o700, exist_ok=True)
    _pending = directory / (uuid4().hex + ".png")
    return _pending


def _identity(path):
    info = _regular(path)
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def note_output(path):
    global _pending
    # A caller-supplied path, even one with the same name, is never registered.
    if path is not _pending:
        return
    _pending = None
    try:
        identity = _identity(path)
        with path.with_suffix(".owned").open("x", encoding="ascii") as marker:
            marker.write(identity)
    except OSError:
        pass  # If ownership is uncertain, preserve the output.


def mark_closed(folder):
    global _session, _pending
    if folder == _session:
        _session, _pending = None, None
    try:
        with (folder / "closed").open("x", encoding="ascii") as marker:
            marker.write("KritaAgentBridge/1 " + folder.name)
    except OSError:
        pass  # Without a valid marker this session will never be cleaned.


def _regular(path, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Not an ordinary bridge file or directory")
    return info


def _entries(directory):
    try:
        _regular(directory, directory=True)
        with os.scandir(directory) as entries:
            for entry in entries:
                yield Path(entry.path)
    except OSError:
        return


def _expire_preview(marker, cutoff):
    if not re.fullmatch(r"[a-f0-9]{32}\.owned", marker.name):
        return
    image = marker.with_suffix(".png")
    if _regular(marker).st_size > 256 or _regular(image).st_mtime >= cutoff:
        return
    if marker.read_text(encoding="ascii") == _identity(image):
        image.unlink()
        marker.unlink()


def _compact_receipt(path, session, cutoff):
    if path.suffix != ".json" or not _UUID.fullmatch(path.stem):
        return
    info = _regular(path)
    # Keep small receipts intact. Bound both the input size and work per tick.
    if info.st_mtime >= cutoff or not 512 <= info.st_size <= MAX_BYTES:
        return
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(receipt, dict) or receipt.keys() != {"digest", "response"}:
        return
    digest, response = receipt["digest"], receipt["response"]
    if (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or not isinstance(response, dict) or response.keys() != {"id", "session", "ok", "result"}
            or response["id"] != path.stem or response["session"] != session
            or response["ok"] is not True or not isinstance(response["result"], dict)
            or response["result"].get("state") in ("queued", "running")):
        return
    # Keep the digest and request ID at the original path. A retry, including
    # one without --session, must never submit this operation to a new session.
    expired = {"id": path.stem, "session": session, "ok": False,
               "error": {"code": "receipt_expired",
                         "message": "Request succeeded. Its stored result expired. Inspect the document before editing."}}
    atomic_json(path, {"digest": digest, "response": expired})


def cleanup_steps(sessions, now=None):
    """Advance once per idle tick. Never scan older unmarked mailboxes or inboxes."""
    now = time.time() if now is None else now
    for folder in _entries(sessions):
        yield
        if not _UUID.fullmatch(folder.name):
            continue
        try:
            _regular(folder, directory=True)
            if os.path.lexists(folder / "live"):
                continue
            marker = folder / "closed"
            info = _regular(marker)
            if (info.st_size > 128 or info.st_mtime >= now - PREVIEW_TTL
                    or marker.read_text(encoding="ascii") != "KritaAgentBridge/1 " + folder.name):
                continue
        except (OSError, UnicodeError):
            continue
        for path in _entries(folder / "previews"):
            try:
                _expire_preview(path, now - PREVIEW_TTL)
            except (OSError, UnicodeError):
                pass
            yield
        if info.st_mtime < now - RECEIPT_TTL:
            for path in _entries(folder / "receipts"):
                try:
                    _compact_receipt(path, folder.name, now - RECEIPT_TTL)
                except (OSError, ValueError, RecursionError):
                    pass
                yield
