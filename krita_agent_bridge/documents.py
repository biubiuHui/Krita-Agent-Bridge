"""Open-document identities and explicit view activation in the current session."""
import math
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from krita import Krita

from .client import BridgeError


METHODS = {"list_documents", "open_document", "create_document", "activate_document", "save_document"}
_documents = {}


def clear_session():
    _documents.clear()


def document_id(doc):
    # Layer UUIDs can survive a KRA save/reopen. An edit receipt must belong
    # to one open instance, even when two versions contain the same layers.
    for key, existing in _documents.items():
        if existing == doc:
            return key
    key = "{" + str(uuid4()) + "}"
    _documents[key] = doc
    return key


def prune_closed(docs=None):
    if docs is None:
        docs = Krita.instance().documents()
    for key, existing in list(_documents.items()):
        if existing not in docs:
            del _documents[key]
    return _documents.keys()


def opened():
    docs = Krita.instance().documents()
    prune_closed(docs)
    # Window.addView transfers ownership on the particular libkis Document
    # wrapper passed to it. Use the original create/open wrapper when a
    # hidden document gets its first view, even on a later client request.
    return [_documents[document_id(doc)] for doc in docs]


def resolve_document(params, require_id=False):
    docs = opened()
    key = params.get("document")
    if key is None and not require_id:
        doc = Krita.instance().activeDocument()
        if doc:
            return doc
        raise ValueError("No active document; use list_documents or create_document")
    if not isinstance(key, str) or not key:
        raise ValueError("Supply a document ID from this session")
    for doc in docs:
        if document_id(doc) == key:
            return doc
    raise BridgeError("document_unavailable", "The document is no longer open in this session; use list_documents")


def info(doc):
    node = doc.activeNode()
    return dict(document=document_id(doc), root_layer=doc.rootNode().uniqueId().toString(),
                active_layer=node.uniqueId().toString() if node else None,
                name=doc.name(), path=doc.fileName(), width=doc.width(), height=doc.height(),
                dpi=[doc.xRes(), doc.yRes()],
                color_model=doc.colorModel(), color_depth=doc.colorDepth(),
                profile=doc.colorProfile(), modified=doc.modified(), frame=doc.currentTime(),
                active=doc == Krita.instance().activeDocument())


def file_revision(filename):
    if not filename:
        return None
    try:
        stat = Path(filename).stat()
    except FileNotFoundError:
        return None
    return sha256(repr((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                        stat.st_ctime_ns)).encode()).hexdigest()


def save_document(doc, params):
    from .canvas_io import save_copy
    current = doc.fileName()
    expected = params.get("expected_path")
    if expected is not None and (not current or Path(expected).resolve() != Path(current).resolve()):
        raise BridgeError("path_conflict", "The document path changed since it was read")
    if "expected_file_revision" in params and params["expected_file_revision"] != file_revision(current):
        raise BridgeError("file_conflict", "The file changed on disk since it was read")
    doc.waitForDone()
    if not current:
        if "path" not in params:
            raise ValueError("Supply a new absolute KRA path to save an untitled document")
        copy = save_copy(doc, {"path": params["path"]})
        doc.setFileName(copy["path"])
        doc.setModified(False)
    else:
        if "path" in params:
            raise ValueError("Use save_copy to write a named document to a different path")
        if Path(current).suffix.casefold() not in (".kra", ".ora"):
            raise ValueError("Save a layered KRA copy for this file format")
        if Path(current).suffix.casefold() == ".ora" and any(
                node.type() not in ("paintlayer", "grouplayer") or node.layerStyleToAsl()
                for node in _tree(doc.rootNode())):
            raise ValueError("This document has Krita-specific layers; save a layered KRA copy")
        old = doc.batchmode()
        try:
            doc.setBatchmode(True)
            if not doc.save():
                raise OSError("Krita could not save the current file")
        finally:
            doc.setBatchmode(old)
    result = info(doc)
    return {**result, "file_revision": file_revision(result["path"])}


def _tree(node):
    for child in node.childNodes():
        yield child
        yield from _tree(child)


def show(doc):
    app = Krita.instance()
    window = app.activeWindow()
    if not window:
        raise ValueError("A Krita window is required to show this document")
    for owner in [window] + [w for w in app.windows() if w != window]:
        for view in owner.views():
            if view.document() == doc:
                owner.showView(view)
                if owner != window:
                    owner.activate()
                return
    view = window.addView(doc)
    if not view:
        raise ValueError("Krita could not create a view for this document")
    window.showView(view)


def call(method, params):
    app = Krita.instance()
    docs = opened()
    if method == "list_documents":
        return {"documents": [info(doc) for doc in docs]}
    if method == "save_document":
        return save_document(resolve_document(params, True), params)
    if method == "activate_document":
        doc = resolve_document(params, True)
        show(doc)
        return info(doc)
    display = params.get("show", True)
    if type(display) is not bool:
        raise ValueError("show must be a boolean")
    if display and not app.activeWindow():
        raise ValueError("A Krita window is required to show a document; use show=false for headless work")
    if method == "open_document":
        path = Path(params["path"])
        if not path.is_absolute() or not path.is_file():
            raise ValueError("path must be an existing absolute local file")
        path = path.resolve()
        matches = [doc for doc in docs if doc.fileName() and Path(doc.fileName()).resolve() == path]
        if len(matches) > 1:
            raise ValueError("Several documents use that path; choose an ID from list_documents")
        if matches:
            if display:
                show(matches[0])
            return info(matches[0])
        prev = app.batchmode()
        try:
            app.setBatchmode(True)
            doc = app.openDocument(str(path))
        finally:
            app.setBatchmode(prev)
    elif method == "create_document":
        width, height = params["width"], params["height"]
        if any(type(n) is not int or not 0 < n <= 2147483647 for n in (width, height)):
            raise ValueError("width and height must be positive integers in pixels")
        name = params.get("name", "Untitled")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string")
        resolution = params.get("resolution", 72.0)
        if type(resolution) not in (int, float) or not math.isfinite(resolution) or resolution <= 0:
            raise ValueError("resolution must be positive and finite")
        model, depth = params.get("color_model", "RGBA"), params.get("color_depth", "U8")
        profile = params.get("profile", "")
        if model not in app.colorModels() or depth not in app.colorDepths(model):
            raise ValueError("Unsupported color model or depth for this Krita installation")
        if profile and profile not in app.profiles(model, depth):
            raise ValueError("Unknown color profile for this model and depth")
        doc = app.createDocument(width, height, name, model, depth, profile, resolution)
    else:
        raise ValueError("Unknown document method")
    if not doc:
        raise ValueError("Krita could not open or create the document")
    try:
        doc.waitForDone()
        if display:
            show(doc)
        return info(doc)
    except Exception:
        if not any(v.document() == doc for w in app.windows() for v in w.views()):
            doc.close()
        raise
