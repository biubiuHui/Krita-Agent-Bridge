"""Reversible, bounded pixel snapshots for native paint-layer gestures."""
from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Callable
import zlib

from PyQt5.QtCore import QRect
from PyQt5.QtGui import QRegion

from . import canvas_io
from .canvas import checked_bytes, mutation_done, node_id, writable
from .client import BridgeError
from .documents import document_id
from .native_history import native_edit
from .pixel_math import changed_pixels

if TYPE_CHECKING:
    from krita import Document, Node

    from .canvas import Canvas


def paint_edit(canvas: Canvas, doc: Document, node: Node, perform: Callable[[], object],
               rect: QRect | None = None) -> dict[str, object]:
    """Capture a known tool footprint, or all paintable pixels for unbounded brushes."""
    if node.type() != "paintlayer" or node.animated():
        raise ValueError("Use a static paint layer or a transparency mask")
    frame = doc.currentTime()
    modified = doc.modified()
    canvas_bounds = doc.bounds()
    position_before = node.position()
    snapshot = rect if rect is not None else canvas_bounds.united(node.bounds())
    old_raw = checked_bytes(node, snapshot)
    pixel_size = len(old_raw) // (snapshot.width() * snapshot.height())

    def affected() -> QRect:
        return snapshot if rect is not None else snapshot.united(node.bounds())

    def restore(current: Node, original: QRect, painted: QRect, data: bytes) -> None:
        outside = QRegion(painted).subtracted(QRegion(original))
        for margin in outside.rects():
            zeros = bytes(margin.width() * margin.height() * pixel_size)
            if not current.setPixelData(zeros, *canvas_io.dims(margin)):
                raise ValueError("Could not clear the painted margin")
        if not current.setPixelData(data, *canvas_io.dims(original)):
            raise ValueError("Could not restore the original pixels")

    try:
        native = native_edit(doc, perform, optional=True, allow_multiple=True)
        doc.waitForDone()
        after_rect = affected()
        painted_bytes = checked_bytes(node, after_rect)
        old_rect, before = snapshot, old_raw
        if after_rect == snapshot:
            patch = changed_pixels(old_raw, painted_bytes, snapshot.width(), pixel_size)
            if patch is None:
                doc.setModified(modified)
                return {"document": document_id(doc), "layer": node_id(node), "changed": False}
            relative, before, painted_bytes = patch
            old_rect = after_rect = QRect(*relative).translated(snapshot.topLeft())
        before_stamp = hashlib.sha256(before).digest()
        compressed = zlib.compress(before, 1)
        expected = hashlib.sha256(painted_bytes).digest()
        after = zlib.compress(painted_bytes, 1)
        mutation_done(doc)
    except Exception:
        doc.waitForDone()
        restore(node, snapshot, affected(), old_raw)
        doc.refreshProjection()
        doc.waitForDone()
        doc.setModified(modified)
        raise
    layer_format = (node.colorModel(), node.colorDepth(), node.colorProfile())

    def check_context(document: Document, current: Node) -> None:
        if (document.currentTime() != frame or current.animated() or document.bounds() != canvas_bounds
                or current.position() != position_before
                or (current.colorModel(), current.colorDepth(), current.colorProfile()) != layer_format):
            raise BridgeError("edit_conflict", "Layer position, canvas, colorspace or frame changed")

    def undo(document: Document, current: Node) -> None:
        check_context(document, current)
        if hashlib.sha256(checked_bytes(current, after_rect)).digest() != expected:
            raise BridgeError("edit_conflict", "Layer pixels changed after this edit")
        if native:
            try:
                native[0](document, current)
                return
            except ValueError:
                pass
        restore(current, old_rect, after_rect, zlib.decompress(compressed))

    def redo(document: Document, current: Node) -> None:
        writable(document, current)
        check_context(document, current)
        outside = QRegion(after_rect).subtracted(QRegion(old_rect))
        if (hashlib.sha256(checked_bytes(current, old_rect)).digest() != before_stamp
                or any(any(checked_bytes(current, region)) for region in outside.rects())):
            raise BridgeError("edit_conflict", "Layer changed after undo")
        if native:
            try:
                native[1](document, current)
                return
            except ValueError:
                pass
        if not current.setPixelData(zlib.decompress(after), *canvas_io.dims(after_rect)):
            raise ValueError("Could not restore the painted pixels")

    receipt = canvas._record(doc, node, undo, len(compressed) + len(after), redo=redo)
    return {**receipt, "bounds": list(after_rect.getRect())}
