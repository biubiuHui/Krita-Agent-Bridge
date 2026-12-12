"""Bind a native layer-style write to its own Krita Undo History entry."""
from xml.etree import ElementTree as ET

from krita import Krita
from PyQt5.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, Qt, pyqtSlot
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QAbstractItemView

from .client import BridgeError
from .documents import document_id


def _history(document):
    # libkis has no document.undo() or clearLayerStyle(). The built-in Undo
    # History docker drives the selected document's real stack, even if hidden.
    window = Krita.instance().activeWindow()
    if window and window.activeView() and window.activeView().document() == document:
        for view in window.qwindow().findChildren(QAbstractItemView):
            if view.metaObject().className() == "KisUndoView":
                model = view.model()
                if model is not None and model.metaObject().className() == "KisUndoModel" and not model.signalsBlocked():
                    QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
                    if view.currentIndex().isValid():
                        return view
    raise BridgeError("active_view_required", "Activate the target document in a Krita window with Undo History available")


def _entry(view):
    index = view.currentIndex()
    image = index.data(Qt.DecorationRole)
    return index.row(), image if isinstance(image, QImage) and not image.isNull() else None


def _key(image):
    return image.cacheKey() if image is not None else None


def _canonical(xml):
    return ET.canonicalize(xml, strip_text=True) if xml else ""


class _HistoryBoundary(QObject):
    def __init__(self, stack, row):
        super().__init__()
        self.row = self.last = row
        self.valid = True
        self.limit = stack.property("undoLimit")
        stack.indexChanged.connect(self.moved)

    @pyqtSlot(int)
    def moved(self, index):
        # After crossing the entry or pruning a full stack, a different
        # branch can reuse both its position and its cached thumbnail.
        if index < self.row or (index == self.last and index in (self.row, self.limit)):
            self.valid = False
        self.last = index


def set_style(document, node, xml):
    """Apply a native FX edit and return a guarded, document-scoped undo."""
    document.waitForDone()
    history = _history(document)
    model = history.model()
    target_document = document_id(document)
    target_node = node.uniqueId()
    initial_row, initial_image = _entry(history)
    previous = _canonical(node.layerStyleToAsl())
    stack = None

    def identify_stack():
        # The model rebuilds on signals from the very KUndo2QStack that owns
        # this document. Capture the sender during this specific API call.
        nonlocal stack
        sender = model.sender()
        if sender is not None and sender.metaObject().className() == "KUndo2QStack":
            stack = sender

    model.modelAboutToBeReset.connect(identify_stack)
    try:
        if not node.setLayerStyleFromAsl(xml):
            raise ValueError("Krita rejected the layer style")
        document.waitForDone()
        QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
    finally:
        model.modelAboutToBeReset.disconnect(identify_stack)
    row, image = _entry(history)

    # KisUndoModel stores a QImage per native command pointer. Retaining its
    # implicitly shared image identifies this entry across other edits. Row
    # numbers and translated undo labels alone cannot identify a command.
    if stack is None or image is None or _key(image) == _key(initial_image) or row != model.rowCount() - 1:
        # A full native stack discards its oldest entry, so its index can
        # stay unchanged even though the setter just appended a command.
        at_limit = stack is not None and row == initial_row and row == stack.property("undoLimit")
        if stack is not None and (row == initial_row + 1 or at_limit) and row == model.rowCount() - 1:
            QMetaObject.invokeMethod(stack, "undo", Qt.DirectConnection)
            document.waitForDone()
            if _canonical(node.layerStyleToAsl()) == previous:
                raise ValueError("Krita did not supply a unique native style history entry; edit reverted")
        raise RuntimeError("Could not verify the native style history entry; inspect the layer and Undo History")

    boundary = _HistoryBoundary(stack, row)
    applied = _canonical(node.layerStyleToAsl())
    explicitly_undone = False

    def is_current(doc):
        try:
            QCoreApplication.sendPostedEvents(boundary, QEvent.MetaCall)
            if not boundary.valid or document_id(doc) != target_document:
                return False
            view = _history(doc)
            current_row, current_image = _entry(view)
            return view == history and current_row == row and _key(current_image) == _key(image)
        except (ValueError, RuntimeError):
            return False

    def revert(doc, current):
        nonlocal explicitly_undone
        doc.waitForDone()
        if current.uniqueId() != target_node or not is_current(doc):
            raise ValueError("Activate the target document and return to this FX edit in Undo History before undoing it")
        QMetaObject.invokeMethod(stack, "undo", Qt.DirectConnection)
        doc.waitForDone()
        QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
        if _canonical(current.layerStyleToAsl()) != previous:
            raise RuntimeError("Krita did not restore the original native style")
        explicitly_undone = True

    def redo(doc, current):
        nonlocal boundary, explicitly_undone
        if (not explicitly_undone or current.uniqueId() != target_node
                or document_id(doc) != target_document or _history(doc) != history):
            raise ValueError("The native FX redo is unavailable")
        pending = model.index(row, 0).data(Qt.DecorationRole)
        if (history.currentIndex().row() != row - 1 or not isinstance(pending, QImage)
                or _key(pending) != _key(image)):
            raise ValueError("Krita history changed since the FX undo")
        QMetaObject.invokeMethod(stack, "redo", Qt.DirectConnection)
        doc.waitForDone()
        QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
        if _canonical(current.layerStyleToAsl()) != applied:
            raise RuntimeError("Krita did not restore the requested native style")
        boundary = _HistoryBoundary(stack, row)
        explicitly_undone = False

    revert.is_current = is_current
    revert.redo = redo
    return revert
