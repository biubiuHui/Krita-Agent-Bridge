"""1:1 PNG interchange, masked paint-layer patches and document selections."""

import hashlib
import zlib
from pathlib import Path
from weakref import WeakValueDictionary

from krita import Krita, Selection
from PyQt5.QtCore import QByteArray, QRect, QRectF, Qt
from PyQt5.QtGui import QColorSpace, QImage, QImageReader, QPainter, QPainterPath

from . import canvas_io
from .catalog import MAX_PIXELS
from .client import BridgeError
from .documents import document_id
from .pixel_math import _blend


REGION_METHODS = frozenset(("get_selection", "set_selection", "read_region", "write_region"))
RAW_FORMAT = ("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc")
_installed_selections = WeakValueDictionary()


class _SelectionRevision:
    def __init__(self, selection):
        self.selection = selection


def current_selection_revision(doc):
    revision = _installed_selections.get(document_id(doc))
    return revision if revision and revision.selection == doc.selection() else None


def install_selection(doc, snapshot, revision):
    doc.setSelection(snapshot.duplicate() if snapshot is not None else None)
    doc.waitForDone()
    key = document_id(doc)
    if revision:
        revision.selection = doc.selection()
        _installed_selections[key] = revision
    else:
        _installed_selections.pop(key, None)


def _area(rect):
    count = rect.width() * rect.height()
    if count > MAX_PIXELS:
        raise ValueError("The region exceeds the 20-megapixel limit")
    return count


def _compatible(node):
    if (node.type() != "paintlayer" or node.animated() or
            (node.colorModel(), node.colorDepth(), node.colorProfile()) != RAW_FORMAT):
        raise ValueError("Raw regions require a static RGBA/U8 paint layer in standard sRGB")


def _read(node, rect):
    _compatible(node)
    count = _area(rect)
    raw = bytes(node.pixelData(*rect.getRect()))
    if len(raw) != count * 4:
        raise ValueError("Could not read all pixels in the target rectangle")
    return raw


def raw_fingerprint(doc, node, rect, data=None):
    key = (document_id(doc), node.uniqueId().toString(), doc.bounds().getRect(),
           node.position().x(), node.position().y(), rect.getRect(), RAW_FORMAT)
    digest = hashlib.sha256(repr(key).encode("utf-8"))
    digest.update(_read(node, rect) if data is None else data)
    return digest.hexdigest()


def _swap_rb(pixels):
    result = bytearray(pixels)
    result[0::4], result[2::4] = pixels[2::4], pixels[0::4]
    return bytes(result)


def _image_bytes(image, row_size):
    data = image.constBits().asstring(image.sizeInBytes())
    stride = image.bytesPerLine()
    if stride == row_size:
        return data
    return b"".join(data[offset:offset + row_size] for offset in range(0, len(data), stride))


def _save(image, params):
    path = canvas_io.fresh_path(params, ".png", optional=True)
    with canvas_io.output_file(path) as temporary:
        if not image.save(str(temporary), "PNG"):
            raise OSError("Could not save the region PNG")
    return str(path)


def _load(path, rect, mask=False):
    path = Path(path)
    if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".png":
        raise ValueError("Expected an absolute path to a PNG file")
    reader = QImageReader(str(path), b"PNG")
    if reader.size() != rect.size():
        raise ValueError("PNG dimensions must equal the rectangle width and height")
    image = reader.read()
    if image.isNull() or image.size() != rect.size():
        raise ValueError("Could not decode the region PNG")
    if mask:
        if not image.isGrayscale():
            raise ValueError("A mask PNG must contain opaque grayscale coverage (white edits, black protects)")
        if image.hasAlphaChannel():
            rgba = _image_bytes(image.convertToFormat(QImage.Format_RGBA8888), rect.width() * 4)
            if rgba[3::4].count(255) != _area(rect):
                raise ValueError("A mask PNG must use opaque gray pixels; transparency is ambiguous")
        return _image_bytes(image.convertToFormat(QImage.Format_Grayscale8), rect.width())
    space = image.colorSpace()
    if space.isValid() and space != QColorSpace(QColorSpace.SRgb):
        image = image.convertedToColorSpace(QColorSpace(QColorSpace.SRgb))
        if image.isNull():
            raise ValueError("The PNG could not be converted to standard sRGB")
    return _swap_rb(_image_bytes(image.convertToFormat(QImage.Format_RGBA8888), rect.width() * 4))


def _selection_rect(selection):
    if selection is None:
        return QRect()
    return QRect(selection.x(), selection.y(), selection.width(), selection.height())


def _selection_bytes(selection, rect):
    count = _area(rect)
    data = bytes(selection.pixelData(*rect.getRect())) if count else b""
    if len(data) != count:
        raise ValueError("Could not read the entire selection mask")
    return data


def _selection_state(selection):
    if selection is None:
        return None
    rect = _selection_rect(selection)
    return rect.getRect(), hashlib.sha256(_selection_bytes(selection, rect)).digest()


def _get_selection(doc, params):
    selection = doc.selection()
    rect = _selection_rect(selection)
    info = {"bounds": list(rect.getRect()) if not rect.isEmpty() else None}
    include = params.get("include_mask", False)
    if type(include) is not bool:
        raise ValueError("include_mask must be a boolean")
    if (include or "path" in params) and not rect.isEmpty():
        values = _selection_bytes(selection, rect)
        image = QImage(values, rect.width(), rect.height(), rect.width(), QImage.Format_Grayscale8)
        info["path"] = _save(image, params)
    return info


def _set_selection(canvas, doc, params):
    from .canvas import get_node
    from .canvas_paint import point
    kind = params["type"]
    previous = doc.selection()
    selection = Selection()
    if kind in ("rect", "file"):
        if "rect" not in params or (kind == "rect" and "path" in params):
            raise ValueError("Pass rect for a rectangle selection, and rect and path for a file mask")
        rect = canvas_io.crop_rect(doc, params)
        _area(rect)
        if kind == "rect":
            selection.select(*rect.getRect(), 255)
        else:
            data = _load(params["path"], rect, mask=True)
            selection.setPixelData(QByteArray(data), *rect.getRect())
    elif kind == "clear":
        if set(params) - {"document", "type"}:
            raise ValueError("clear takes no geometry or options")
        selection = None
    elif kind == "all":
        _area(doc.bounds())
        selection.select(*doc.bounds().getRect(), 255)
    elif kind == "layer_alpha":
        target = get_node(doc, params["layer"])
        rect = target.bounds().intersected(doc.bounds())
        if not rect.isEmpty():
            selection.setPixelData(_read(target, rect)[3::4], *rect.getRect())
    elif kind in ("ellipse", "polygon"):
        path = QPainterPath()
        if kind == "ellipse":
            path.addEllipse(QRectF(canvas_io.crop_rect(doc, params)))
        else:
            pts = params["points"]
            if not isinstance(pts, list) or not 3 <= len(pts) <= 8192:
                raise ValueError("The selection needs 3 to 8192 points")
            points = [point(doc, item, False)[0] for item in pts]
            path.moveTo(points[0])
            for xy in points[1:]:
                path.lineTo(xy)
            path.closeSubpath()
        rect = path.boundingRect().toAlignedRect().intersected(doc.bounds())
        if not rect.isEmpty():
            _area(rect)
            img = QImage(rect.size(), QImage.Format_RGB32)
            img.fill(Qt.black)
            painter = QPainter(img)
            try:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.translate(-rect.x(), -rect.y())
                painter.fillPath(path, Qt.white)
            finally:
                painter.end()
            selection.setPixelData(_image_bytes(img.convertToFormat(QImage.Format_Grayscale8), rect.width()),
                                   *rect.getRect())
    elif kind == "modify":
        operation = params["operation"]
        if operation not in ("invert", "grow", "shrink", "feather"):
            raise ValueError("Unsupported selection operation")
        if previous is None:
            raise ValueError("There is no active selection")
        if operation == "invert":
            if "radius_px" in params:
                raise ValueError("Selection inversion does not take a radius")
            _area(doc.bounds())
            coverage = _selection_bytes(previous, doc.bounds())
            selection.setPixelData(bytes(255 - value for value in coverage), *doc.bounds().getRect())
        else:
            radius = params["radius_px"]
            if type(radius) is not int or not 0 <= radius <= 400:
                raise ValueError("radius_px must be 0..400 pixels")
            selection = previous.duplicate()
            if radius:
                if operation == "feather":
                    selection.feather(radius)
                elif operation == "grow":
                    selection.grow(radius, radius)
                else:
                    selection.shrink(radius, radius, False)
    else:
        raise ValueError("Unsupported selection source")
    combine = params.get("combine", "replace")
    if combine not in ("replace", "add", "subtract", "intersect"):
        raise ValueError("Unsupported selection combination")
    if combine != "replace":
        if kind in ("clear", "modify"):
            raise ValueError("Combine requires a selection source")
        base = previous.duplicate() if previous is not None else Selection()
        getattr(base, combine)(selection)
        selection = base
    return edit_selection(canvas, doc, selection=selection)


def edit_selection(canvas, doc, perform=None, *, selection=None):
    from .canvas import mutation_done
    # Duplicate the native selection, including editable vector geometry.
    # Krita assigns each new selection mask its own paint-device parent.
    previous = doc.selection()
    old_size = _area(_selection_rect(previous))
    old_state = _selection_state(previous)
    key = document_id(doc)
    # Do not replace an identical mask. Krita would assign a new native
    # identity, breaking both an existing undo receipt and the redo branch.
    if perform is None and old_state == _selection_state(selection):
        return {"document": key, **_get_selection(doc, {}), "changed": False}
    modified = doc.modified()
    snapshot = previous.duplicate() if previous is not None else None
    prior_revision = current_selection_revision(doc)

    def restore(document):
        install_selection(document, snapshot, prior_revision)

    try:
        if perform is None:
            doc.setSelection(selection)
        else:
            perform()
        mutation_done(doc)
        installed = doc.selection()
        expected = _selection_state(installed)
        if expected == old_state:
            if installed != previous:
                restore(doc)
            doc.setModified(modified)
            return {"document": key, **_get_selection(doc, {}), "changed": False}
        after = installed.duplicate() if installed is not None else None
        revision = _SelectionRevision(installed)
        _installed_selections[key] = revision

        def undo(document, unused_node):
            current = document.selection()
            if current != revision.selection or _selection_state(current) != expected:
                raise BridgeError("edit_conflict", "The selection changed after the edit")
            restore(document)

        def redo(document, unused_node):
            current = document.selection()
            if _selection_state(current) != old_state or (prior_revision and current != prior_revision.selection):
                raise BridgeError("edit_conflict", "The selection changed after undo")
            install_selection(document, after, revision)

        result = canvas._record(doc, doc.rootNode(), undo,
                                old_size + _area(_selection_rect(after)), redo=redo)
        return {**result, "bounds": _get_selection(doc, {})["bounds"]}
    except Exception:
        restore(doc)
        doc.refreshProjection()
        doc.waitForDone()
        doc.setModified(modified)
        raise


def _write(node, rect, data):
    if not node.setPixelData(QByteArray(data), *rect.getRect()):
        raise ValueError("Krita could not write the layer pixels")


def _alpha_locked(doc, node):
    if node.alphaLocked():
        return True
    app = Krita.instance()
    window = app.activeWindow()
    view = window.activeView() if window else None
    if view and view.document() == doc:
        return view.globalAlphaLock()
    return any(v.globalAlphaLock() for w in app.windows() for v in w.views() if v.document() == doc)


def write_pixels(canvas, doc, node, rect, incoming, coverage, alpha="preserve", expected=None):
    """Apply straight BGRA pixels with a separate 0..255 edit mask."""
    from .canvas import mutation_done, writable

    writable(doc, node)
    count = _area(rect)
    if len(incoming) != count * 4 or (coverage is not None and len(coverage) != count):
        raise ValueError("Input pixels and coverage must match the region dimensions")
    if alpha not in ("preserve", "replace"):
        raise ValueError("alpha must be preserve or replace")
    old = _read(node, rect)
    if expected is not None and expected != raw_fingerprint(doc, node, rect, old):
        raise BridgeError("pixel_conflict", "Target pixels, rectangle or layer changed since read_region")
    updated = _blend(old, incoming, coverage, alpha)
    if updated == old:
        return {"document": document_id(doc), "layer": node.uniqueId().toString(),
                "changed": False, "rect": list(rect.getRect()),
                "fingerprint": raw_fingerprint(doc, node, rect, old)}
    alpha_changed = old[3::4] != updated[3::4]
    if alpha_changed and _alpha_locked(doc, node):
        raise BridgeError("alpha_locked", "Alpha is locked; use alpha=preserve or unlock the target")
    before = zlib.compress(old, 1)
    after = hashlib.sha256(updated).digest()
    bounds = doc.bounds()
    position = node.position()
    modified = doc.modified()
    try:
        _write(node, rect, updated)
        mutation_done(doc)
        if _read(node, rect) != updated:
            raise ValueError("Krita returned different pixels after writing the region")

        def undo(document, target):
            if (document.bounds() != bounds or target.position() != position or
                    hashlib.sha256(_read(target, rect)).digest() != after):
                raise BridgeError("edit_conflict", "The edited region or its position changed")
            if alpha_changed and _alpha_locked(document, target):
                raise ValueError("Unlock alpha before undoing the alpha change")
            _write(target, rect, zlib.decompress(before))

        captured = zlib.compress(updated, 1)
        original = hashlib.sha256(old).digest()

        def redo(document, target):
            writable(document, target)
            if (document.bounds() != bounds or target.position() != position
                    or hashlib.sha256(_read(target, rect)).digest() != original):
                raise BridgeError("edit_conflict", "The region changed after undo")
            if alpha_changed and _alpha_locked(document, target):
                raise ValueError("Unlock alpha before redoing the alpha change")
            _write(target, rect, zlib.decompress(captured))

        return {**canvas._record(doc, node, undo, len(before) + len(captured), redo=redo), "rect": list(rect.getRect()),
                "fingerprint": raw_fingerprint(doc, node, rect, updated)}
    except Exception:
        _write(node, rect, old)
        mutation_done(doc)
        doc.setModified(modified)
        raise


def _coverage(doc, node, rect, mask):
    if mask is None:
        selection = doc.selection()
        return _selection_bytes(selection, rect) if selection is not None else None
    if not isinstance(mask, dict):
        raise ValueError("mask must be an object with a type")
    kind = mask.get("type")
    if set(mask) != ({"type", "path"} if kind == "file" else {"type"}):
        raise ValueError("Unexpected or missing mask fields")
    if kind == "all":
        return None
    if kind == "selection":
        selection = doc.selection()
        if selection is None:
            raise ValueError("There is no active selection")
        return _selection_bytes(selection, rect)
    if kind == "layer_alpha":
        return _read(node, rect)[3::4]
    if kind == "file":
        return _load(mask["path"], rect, mask=True)
    raise ValueError("mask.type must be all, selection, layer_alpha or file")


def region_call(canvas, doc, method, params):
    from .canvas import get_node

    if method == "get_selection":
        return _get_selection(doc, params)
    if method == "set_selection":
        return _set_selection(canvas, doc, params)
    source = params.get("source", "projection" if "layer" not in params else "pixels")
    allowed = ("pixels", "mask") if method == "write_region" else ("pixels", "projection", "mask")
    if source not in allowed:
        raise ValueError(f"{method} source must be one of {', '.join(allowed)}")
    rect = canvas_io.crop_rect(doc, params)
    _area(rect)
    node = get_node(doc, params["layer"]) if "layer" in params else None
    if source == "mask":
        from .native_layers import mask_region
        return mask_region(canvas, doc, node, method, rect, params)
    if method == "read_region":
        result = {"rect": list(rect.getRect()), "source": source}
        if source == "pixels" and node:
            raw = _read(node, rect)
            rgba = _swap_rb(raw)
            image = QImage(rgba, rect.width(), rect.height(), rect.width() * 4, QImage.Format_RGBA8888)
            image.setColorSpace(QColorSpace(QColorSpace.SRgb))
            result["fingerprint"] = raw_fingerprint(doc, node, rect, raw)
        elif source == "projection":
            image = canvas_io.png_image(doc, node, rect)
        else:
            raise ValueError("source must be projection, or pixels with a target layer")
        result["path"] = _save(image, params)
        return result
    if method != "write_region" or node is None:
        raise ValueError("write_region requires a target layer")
    _compatible(node)
    incoming = _load(params["path"], rect)
    coverage = _coverage(doc, node, rect, params.get("mask"))
    return write_pixels(canvas, doc, node, rect, incoming, coverage,
                        params.get("alpha", "replace"), params.get("expected"))
