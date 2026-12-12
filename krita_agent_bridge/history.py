"""Per-document edit order and shared snapshot accounting, independent of Qt."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Collection, NamedTuple, TypedDict
from uuid import uuid4

from .client import BridgeError

if TYPE_CHECKING:
    from krita import Document, Node


HISTORY_PER_DOCUMENT = 32
HISTORY_BYTES_LIMIT = 128_000_000
EditAction = Callable[["Document", "Node"], None]


class Receipt(TypedDict):
    document: str
    layer: str
    edit: str
    changed: bool


class Entry(NamedTuple):
    receipt: Receipt
    undo: EditAction
    size: int
    anchor: str
    allow_locked: bool
    redo: EditAction | None
    redo_anchor: str


class EditHistory:
    """Keep insertion order across documents and a separate redo stack for each."""

    def __init__(self) -> None:
        self.entries: dict[str, Entry] = {}
        self.undone: dict[str, list[str]] = {}
        self.bytes_used = 0

    def clear(self) -> None:
        self.entries.clear()
        self.undone.clear()
        self.bytes_used = 0

    def _drop(self, key: str) -> None:
        entry = self.entries.pop(key)
        self.bytes_used -= entry.size
        document = entry.receipt["document"]
        pending = self.undone.get(document)
        if pending and key in pending:
            pending.remove(key)
            if not pending:
                del self.undone[document]

    def prune(self, live_documents: Collection[str]) -> None:
        # Releasing the callbacks also releases detached native nodes.
        for key, entry in list(self.entries.items()):
            if entry.receipt["document"] not in live_documents:
                self._drop(key)

    def record(self, document: str, layer: str, undo: EditAction, size: int = 0, *,
               anchor: str | None = None, allow_locked: bool = False,
               redo: EditAction | None = None, redo_anchor: str | None = None) -> Receipt:
        for obsolete in self.undone.pop(document, []):
            self._drop(obsolete)
        key = uuid4().hex
        receipt: Receipt = {"document": document, "layer": layer, "edit": key, "changed": True}
        self.entries[key] = Entry(receipt, undo, size, anchor or layer, allow_locked,
                                  redo, redo_anchor or anchor or layer)
        self.bytes_used += size
        if len(self.entries) > HISTORY_PER_DOCUMENT:
            own = [k for k, entry in self.entries.items() if entry.receipt["document"] == document]
            if len(own) > HISTORY_PER_DOCUMENT:
                self._drop(own[0])
        # Keep at least the newest receipt, even for an unusually large edit.
        while len(self.entries) > 1 and self.bytes_used > HISTORY_BYTES_LIMIT:
            oldest = next(iter(self.entries))
            pending = self.undone.get(self.entries[oldest].receipt["document"], [])
            # An undone oldest entry is the prerequisite for the entire redo
            # branch. Trim its far end instead, keeping the next redo usable.
            self._drop(pending[0] if oldest in pending else oldest)
        return receipt.copy()

    def step(self, document: str, key: str, run: Callable[[EditAction, str, bool], None],
             *, redoing: bool = False) -> dict[str, object]:
        """Check order before touching the canvas. Move the cursor only on success."""
        entry = self.entries.get(key)
        if entry is None or entry.receipt["document"] != document:
            raise BridgeError("edit_unavailable", "Unknown or expired edit in this document")
        pending = self.undone.get(document, [])
        if redoing:
            if not pending or pending[-1] != key or entry.redo is None:
                raise BridgeError("edit_order", "This edit is not the next available redo")
            run(entry.redo, entry.redo_anchor, False)
            pending.pop()
            if not pending:
                del self.undone[document]
        else:
            latest = next((k for k in reversed(self.entries)
                           if self.entries[k].receipt["document"] == document and k not in pending), None)
            if key != latest:
                raise BridgeError("edit_order", "Undo the most recent bridge edit on this document first")
            run(entry.undo, entry.anchor, entry.allow_locked)
            self.undone.setdefault(document, []).append(key)
        return {**entry.receipt, ("redone" if redoing else "undone"): True}
