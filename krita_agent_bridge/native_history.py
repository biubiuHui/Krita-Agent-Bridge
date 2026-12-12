"""Bind document geometry edits to the real Krita document undo stack."""
from PyQt5.QtCore import QCoreApplication, QEvent, QMetaObject, Qt

from .documents import document_id
from .style_undo import _entry, _history, _key


class NativeEditReverted(RuntimeError):
    """A command was rolled back immediately. The caller must verify its data."""


def _command_count(model, stack, prior_row, prior, row, allow_multiple):
    if stack is None or row <= 0 or row != model.rowCount() - 1:
        return 0
    start = prior_row
    if row == stack.property("undoLimit") and prior_row > 0:
        # A full stack may prune one or several commands. Never guess which
        # command preceded the edit when binding a range for rollback.
        candidates = []
        for index in range(row):
            image = model.index(index, 0).data(Qt.DecorationRole)
            if hasattr(image, "cacheKey") and _key(image) == _key(prior):
                candidates.append(index)
        if len(candidates) != 1:
            return 0
        start = candidates[0]
    count = row - start
    return count if count == 1 or (allow_multiple and count > 1) else 0


def native_edit(doc, perform, optional=False, allow_multiple=False):
    doc.waitForDone()
    try:
        view = _history(doc)
    except ValueError:
        if not optional:
            raise
        perform()
        return None
    model = view.model()
    prior_row, prior = _entry(view)
    owner = document_id(doc)
    stacks = []

    def sender():
        candidate = model.sender()
        if (candidate is not None and candidate.metaObject().className() == "KUndo2QStack"
                and candidate not in stacks):
            stacks.append(candidate)

    model.modelAboutToBeReset.connect(sender)
    failure = None
    try:
        try:
            perform()
        except Exception as exc:
            if optional:
                raise
            failure = exc
        doc.waitForDone()
        QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
    finally:
        model.modelAboutToBeReset.disconnect(sender)
    row, changed = _entry(view)
    stack = stacks[0] if len(stacks) == 1 else None
    count = _command_count(model, stack, prior_row, prior, row, allow_multiple)
    if not count or failure or changed is None or _key(changed) == _key(prior):
        if optional:
            return None
        # A missing thumbnail prevents a durable receipt. While still inside
        # the call, the unique emitting stack and an exact new range at its
        # tip can identify our edit. Never invoke a global undo action.
        if not count or document_id(doc) != owner:
            raise RuntimeError("Could not identify the native history range") from failure
        if prior is not None:
            previous = model.index(row - count, 0).data(Qt.DecorationRole)
            if not hasattr(previous, "cacheKey") or _key(previous) != _key(prior):
                raise RuntimeError("The preceding history command changed") from failure
        for expected in range(row, row - count, -1):
            if (_history(doc) != view or view.model() != model or model.rowCount() != row + 1
                    or view.currentIndex().row() != expected):
                raise RuntimeError("The active history changed during rollback") from failure
            QMetaObject.invokeMethod(stack, "undo", Qt.DirectConnection)
            doc.waitForDone()
            QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
        if view.currentIndex().row() != row - count:
            raise RuntimeError("The native undo did not return to the preceding command") from failure
        raise NativeEditReverted("Krita could not complete and identify the native edit") from failure
    state = {"undone": False}

    def switch(current_doc, undo):
        active = _history(current_doc)
        if document_id(current_doc) != owner or active != view or state["undone"] == undo:
            raise ValueError("The geometry edit is unavailable in this document")
        current_row, image = _entry(active)
        if undo:
            match = current_row == row and _key(image) == _key(changed)
        else:
            candidate = model.index(row, 0).data(Qt.DecorationRole)
            match = current_row == row - count and hasattr(candidate, "cacheKey") and _key(candidate) == _key(changed)
        if not match:
            raise ValueError("Krita history changed after the geometry edit")
        for _ in range(count):
            QMetaObject.invokeMethod(stack, "undo" if undo else "redo", Qt.DirectConnection)
            current_doc.waitForDone()
        QCoreApplication.sendPostedEvents(model, QEvent.MetaCall)
        state["undone"] = undo

    return (lambda d, n: switch(d, True), lambda d, n: switch(d, False))
