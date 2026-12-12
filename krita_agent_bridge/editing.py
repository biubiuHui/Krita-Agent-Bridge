"""Selection content, affine edits, native adjustments and document geometry."""
import math
from xml.etree import ElementTree as ET
import zlib

from krita import Krita, Selection
from PyQt5.QtCore import QPointF, QRect, QRectF
from PyQt5.QtGui import QImage, QPainter, QTransform
from PyQt5.QtWidgets import QApplication

from .canvas import HISTORY_BYTES_LIMIT, mutation_done, node_id, writable, position
from .canvas_paint import number
from .canvas_regions import (_SelectionRevision, _alpha_locked, _area, _blend, _compatible, _image_bytes, _read,
                             _selection_bytes, _selection_rect, _selection_state, _write, current_selection_revision,
                             install_selection, write_pixels)
from .client import BridgeError
from .documents import document_id
from .layer_ops import move_paint_layer, walk
from .native_layers import adjustment_filter


def selected(doc):
    selection = doc.selection()
    bounds = _selection_rect(selection).intersected(doc.bounds())
    if bounds.isEmpty():
        raise ValueError("There is no active selection within the canvas")
    return selection, bounds


def rgba_image(raw, rect):
    return QImage(raw, rect.width(), rect.height(), rect.width() * 4, QImage.Format_ARGB32).copy()


_copy_positions = {}


def edit_selection_content(canvas, doc, node, params):
    _compatible(node)
    op = params["operation"]
    if op == "paste":
        return paste(canvas, doc, node, params)
    if op not in ("copy", "cut", "clear", "copy_to_new_layer"):
        raise ValueError("Unknown selection content operation")
    selection, rect = selected(doc)
    raw = _read(node, rect)
    coverage = _selection_bytes(selection, rect)
    if op in ("cut", "clear"):
        writable(doc, node)
        if _alpha_locked(doc, node):
            raise ValueError("Unlock alpha before cutting or clearing")
    if op in ("copy", "cut"):
        if not any(a and w for a, w in zip(raw[3::4], coverage)):
            raise ValueError("The selected portion of this layer is transparent")
        selection.copy(node)
        mime = QApplication.clipboard().mimeData()
        _copy_positions.clear()
        _copy_positions["mime"] = mime
        _copy_positions["point"] = (rect.x(), rect.y())
    if op == "copy":
        return {"document": document_id(doc), "layer": node_id(node), "bounds": list(rect.getRect())}
    if op == "copy_to_new_layer":
        pixels = _blend(bytes(len(raw)), raw, coverage, "replace")
        result = canvas.add_image(doc, node, params.get("name", node.name() + " copy"), rect.getRect(), pixels)
    else:
        if not any(alpha and weight for alpha, weight in zip(raw[3::4], coverage)):
            return {"document": document_id(doc), "layer": node_id(node), "changed": False}
        result = write_pixels(canvas, doc, node, rect, bytes(len(raw)), coverage, "replace")
    return {**result, "bounds": list(rect.getRect())}


def clear_clipboard_state():
    _copy_positions.clear()


def paste(canvas, doc, node, params):
    destination = params.get("destination", "new_layer")
    clip = params.get("clip_to_selection", False)
    if destination not in ("new_layer", "current_layer") or type(clip) is not bool:
        raise ValueError("Invalid paste destination or clipping option")
    if destination == "current_layer":
        if "name" in params:
            raise ValueError("Paste uses a name only when creating a new layer")
        writable(doc, node)
    coords = params.get("point")
    if coords is not None and (not isinstance(coords, list) or len(coords) != 2
                               or any(type(p) is not int for p in coords)):
        raise ValueError("Paste point must be two integer coordinates")
    mime = QApplication.clipboard().mimeData()
    if mime is None:
        raise ValueError("The clipboard has no image")
    if coords is None and mime == _copy_positions.get("mime"):
        coords = _copy_positions["point"]
    app = Krita.instance()
    scratch = app.createDocument(doc.width(), doc.height(), "Clipboard staging", "RGBA", "U8",
                                 doc.colorProfile(), doc.resolution())
    if not scratch:
        raise ValueError("Krita could not prepare the clipboard")
    try:
        target = scratch.createNode("Clipboard pixels", "paintlayer")
        if not scratch.rootNode().addChildNode(target, None):
            raise ValueError("Krita could not attach the clipboard surface")
        full = Selection()
        full.select(*doc.bounds().getRect(), 255)
        full.paste(target, *(coords or (0, 0)))
        scratch.refreshProjection()
        scratch.waitForDone()
        rect = target.bounds().intersected(doc.bounds())
        if rect.isEmpty():
            raise ValueError("The clipboard has no pasteable pixels inside the canvas")
        image = rgba_image(_read(target, rect), rect)
        if coords is None:
            # Krita places clips without a position within the canvas. Center
            # external clips so their position is independent of current zoom.
            rect.moveCenter(doc.bounds().center())
        raw = _image_bytes(image, rect.width() * 4)
    finally:
        scratch.close()
    coverage = _selection_bytes(selected(doc)[0], rect) if clip else None
    if destination == "new_layer":
        if coverage is not None:
            raw = _blend(bytes(len(raw)), raw, coverage, "replace")
        result = canvas.add_image(doc, node, params.get("name", "Pasted"), rect.getRect(), raw)
    else:
        old = _read(node, rect)
        image = rgba_image(old, rect)
        painter = QPainter(image)
        try:
            painter.drawImage(0, 0, rgba_image(raw, rect))
        finally:
            painter.end()
        result = write_pixels(canvas, doc, node, rect, _image_bytes(image, rect.width() * 4),
                              coverage, "replace")
    return {**result, "bounds": list(rect.getRect())}


def apply_adjustment(canvas, doc, node, params):
    writable(doc, node)
    _compatible(node)
    scope = params.get("scope", "layer")
    if scope not in ("layer", "selection"):
        raise ValueError("scope must be layer or selection")
    bounds = node.bounds()
    selection = None
    if scope == "selection":
        selection, region = selected(doc)
        bounds = bounds.intersected(region)
    filt = adjustment_filter(params["adjustment"], params.get("config", {}))
    if bounds.isEmpty():
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}
    original = _read(node, bounds)
    # A scratch paint layer lets the real filter run independently of the
    # user's current selection. Apply the explicit soft coverage exactly once.
    app = Krita.instance()
    scratch = app.createDocument(bounds.width(), bounds.height(), "Adjustment staging", "RGBA", "U8",
                                 node.colorProfile(), doc.resolution())
    if not scratch:
        raise ValueError("Krita could not prepare the adjustment")
    try:
        layer = scratch.rootNode().childNodes()[0]
        _write(layer, scratch.bounds(), original)
        filt.apply(layer, *scratch.bounds().getRect())
        scratch.waitForDone()
        result = _read(layer, scratch.bounds())
    finally:
        scratch.close()
    if original == result:
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}
    coverage = _selection_bytes(selection, bounds) if selection is not None else None
    return write_pixels(canvas, doc, node, bounds, result, coverage, "preserve")


def transform_matrix(params, bounds):
    transform = QTransform()
    operation = params["operation"]
    if operation == "translate":
        return transform.translate(number(params["dx"], -1_000_000, 1_000_000, "dx"),
                                   number(params["dy"], -1_000_000, 1_000_000, "dy"))
    center = params.get("pivot", [bounds.x() + bounds.width() / 2, bounds.y() + bounds.height() / 2])
    if not isinstance(center, list) or len(center) != 2:
        raise ValueError("pivot must be a canvas point")
    x, y = (number(v, -1_000_000, 1_000_000, "pivot") for v in center)
    transform.translate(x, y)
    if operation == "scale":
        transform.scale(number(params["scale_x"], 0.001, 1000, "scale_x"),
                        number(params.get("scale_y", params["scale_x"]), 0.001, 1000, "scale_y"))
    elif operation == "rotate":
        transform.rotate(number(params["angle_deg"], -3600, 3600, "angle_deg"))
    elif operation in ("flip_horizontal", "flip_vertical"):
        transform.scale(-1 if operation == "flip_horizontal" else 1, -1 if operation == "flip_vertical" else 1)
    else:
        raise ValueError("Unknown transform operation")
    return transform.translate(-x, -y)


def transformed(image, source, matrix, dest, smooth):
    """Render with a native free transform on a disposable paint device."""
    _area(dest)
    app = Krita.instance()
    scratch = app.createDocument(dest.width(), dest.height(), "Transform staging", "RGBA", "U8",
                                 "sRGB-elle-V2-srgbtrc.icc", 72.0)
    if not scratch:
        raise ValueError("Krita could not allocate the transform surface")
    try:
        root = scratch.rootNode()
        root.childNodes()[0].setVisible(False)
        layer = scratch.createNode("Transform source", "paintlayer")
        if not root.addChildNode(layer, None):
            raise ValueError("Krita could not attach the transform source")
        local = source.translated(-dest.x(), -dest.y())
        _write(layer, local, _image_bytes(image, source.width() * 4))
        temp_mask = scratch.createTransformMask("Free transform")
        if not layer.addChildNode(temp_mask, None):
            raise ValueError("Krita could not attach the temporary transform")
        args = ET.fromstring(temp_mask.toXML())
        fields = args.find("./data/free_transform")
        if fields is None:
            raise ValueError("Krita's native free transform configuration is unavailable")
        origin = QPointF(dest.topLeft())
        shifted = matrix.map(origin) - origin
        fields.find("transformedCenter").set("x", str(shifted.x()))
        fields.find("transformedCenter").set("y", str(shifted.y()))
        if abs(matrix.m12()) + abs(matrix.m21()) < 1e-10:
            values = {"scaleX": matrix.m11(), "scaleY": matrix.m22()}
        else:
            values = {"aZ": math.atan2(matrix.m12(), matrix.m11())}
        for key, value in values.items():
            fields.find(key).set("value", str(value))
        fields.find("filterId").set("value", "Bilinear" if smooth else "NearestNeighbor")
        if not temp_mask.fromXML(ET.tostring(args, encoding="unicode")):
            raise ValueError("Krita rejected the native free transform")
        scratch.waitForDone()
        native = temp_mask.finalAffineTransform()
        for p in (QPointF(0, 0), QPointF(10, 0), QPointF(0, 10)):
            expected = matrix.map(origin + p) - origin
            error = expected - native.map(p)
            if abs(error.x()) + abs(error.y()) > 1e-5:
                raise ValueError("Krita did not adopt the requested transform matrix")
        scratch.refreshProjection()
        scratch.waitForDone()
        raw = bytes(layer.projectionPixelData(*scratch.bounds().getRect()))
        if len(raw) != _area(dest) * 4:
            raise ValueError("Krita did not render the transformed region")
        return rgba_image(raw, dest)
    finally:
        scratch.close()


def mask_image(raw, rect):
    data = bytearray(rect.width() * rect.height() * 4)
    data[3::4] = raw
    return rgba_image(bytes(data), rect)


def apply_affine_to_layer(canvas, doc, node, matrix, smooth):
    records = []
    budget = 0
    for child in walk(node):
        writable(doc, child)
        kind = child.type()
        if child.animated() or kind not in ("paintlayer", "grouplayer", "transparencymask"):
            raise ValueError("This transform supports static paint layers, groups and transparency masks")
        if kind == "grouplayer":
            continue
        if kind == "paintlayer":
            _compatible(child)
            if _alpha_locked(doc, child):
                raise ValueError("Unlock transparency before moving layer pixels")
            rect = child.bounds()
        else:
            rect = _selection_rect(child.selection())
        if rect.isEmpty():
            continue
        target_rect = matrix.mapRect(QRectF(rect)).toAlignedRect()
        combined = rect.united(target_rect)
        _area(combined)
        budget += _area(combined) * (8 if kind == "paintlayer" else 2)
        if budget > HISTORY_BYTES_LIMIT:
            raise ValueError("Transform exceeds the reversible edit budget")
        if kind == "paintlayer":
            before = _read(child, combined)
            image = rgba_image(_read(child, rect), rect)
        else:
            before = _selection_bytes(child.selection(), combined)
            image = mask_image(_selection_bytes(child.selection(), rect), rect)
        after = _image_bytes(transformed(image, rect, matrix, combined, smooth), combined.width() * 4)
        if kind == "transparencymask":
            after = after[3::4]
        if before != after:
            records.append((node_id(child), kind, position(child), combined,
                            zlib.compress(before, 1), zlib.compress(after, 1)))

    def swap(document, current, undo, check=True):
        from .canvas import get_node
        targets = []
        for key, kind, place, rect, before, after in records:
            target = get_node(document, key)
            writable(document, target)
            previous, following = map(zlib.decompress, (after, before) if undo else (before, after))
            if check:
                actual = (_read(target, rect) if kind == "paintlayer"
                          else _selection_bytes(target.selection(), rect))
                if position(target) != place or actual != previous:
                    raise ValueError("A transformed layer or mask changed after the edit")
            targets.append((target, kind, rect, previous, following))

        def assign(target, kind, rect, value):
            if kind == "paintlayer":
                _write(target, rect, value)
            else:
                mask = target.selection().duplicate()
                mask.setPixelData(value, *rect.getRect())
                target.setSelection(mask)

        done = []
        try:
            for target, kind, rect, previous, following in targets:
                done.append((target, kind, rect, previous))
                assign(target, kind, rect, following)
        except Exception:
            for target, kind, rect, previous in reversed(done):
                assign(target, kind, rect, previous)
            raise

    if not records:
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}
    swap(doc, node, False)
    mutation_done(doc)
    size = sum(len(a) + len(b) for _, _, _, _, a, b in records)
    return canvas._record(doc, node, lambda d, n: swap(d, n, True), size,
                          redo=lambda d, n: swap(d, n, False))


def transform_layer(canvas, doc, node, params):
    scope = params.get("scope", "layer")
    resample = params.get("resample", "smooth")
    if scope not in ("layer", "selection_pixels") or resample not in ("nearest", "smooth"):
        raise ValueError("Unknown transform scope or resampling mode")
    smooth = resample == "smooth"
    if scope == "layer":
        bounds = node.bounds()
        matrix = transform_matrix(params, bounds)
        dx, dy = matrix.dx(), matrix.dy()
        if (params["operation"] == "translate" and dx.is_integer() and dy.is_integer()
                and node.type() == "paintlayer"
                and not node.animated() and not node.childNodes()):
            result = move_paint_layer(canvas, doc, node, int(dx), int(dy))
        else:
            result = apply_affine_to_layer(canvas, doc, node, matrix, smooth)
        return {**result,
                "before_bounds": list(bounds.getRect()), "bounds": list(node.bounds().getRect())}
    writable(doc, node)
    if _alpha_locked(doc, node):
        raise ValueError("Unlock alpha before moving selected pixels")
    selection, rect = selected(doc)
    matrix = transform_matrix(params, rect)
    if matrix.isIdentity():
        bounds = list(rect.getRect())
        return {"document": document_id(doc), "layer": node_id(node), "changed": False,
                "before_bounds": bounds, "bounds": bounds}
    # Do not crop a transformed selection to the canvas and then clear its
    # source. A rotated selection can have transparent corners beyond its
    # actual extent, so render the whole mask before checking its coverage.
    bounds = doc.bounds()
    moved = matrix.mapRect(QRectF(rect)).toAlignedRect()
    if rect != _selection_rect(selection) or not bounds.intersects(moved):
        raise BridgeError("selection_out_of_bounds", "Keep the source and transformed selection inside the canvas")
    area = rect.united(moved)
    _area(area)
    coverage = _selection_bytes(selection, rect)
    mask = transformed(mask_image(coverage, rect), rect, matrix, area, smooth)
    next_selection = Selection()
    next_selection.setPixelData(_image_bytes(mask, area.width() * 4)[3::4], *area.getRect())
    del mask
    actual = _selection_rect(next_selection)
    if actual.isEmpty():
        raise ValueError("The transform would remove all selected pixels")
    if not bounds.contains(actual):
        raise BridgeError("selection_out_of_bounds", "The transform would clip selected pixels at the canvas edge")
    area = area.intersected(bounds)
    source = _read(node, rect)
    old = _read(node, area)
    source_img = rgba_image(_blend(bytes(len(source)), source, coverage, "replace"), rect)
    cut = _blend(old, bytes(len(old)), _selection_bytes(selection, area), "replace")
    result = rgba_image(cut, area)
    painter = QPainter(result)
    try:
        painter.drawImage(0, 0, transformed(source_img, rect, matrix, area, smooth))
    finally:
        painter.end()
    output = _image_bytes(result, area.width() * 4)
    before = selection.duplicate()
    before_revision = current_selection_revision(doc)
    after_revision = _SelectionRevision(None)
    old_state, new_state = _selection_state(before), _selection_state(next_selection)
    if old == output and old_state == new_state:
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}

    def change(document, current, expected_pixels, expected_sel, pixels, new_sel, revision):
        writable(document, current)
        if (_read(current, area) != expected_pixels or _selection_state(document.selection()) != expected_sel
                or _alpha_locked(document, current)):
            raise ValueError("The selected area or its layer changed since the edit")
        rollback = document.selection().duplicate()
        rollback_revision = current_selection_revision(document)
        try:
            _write(current, area, pixels)
            install_selection(document, new_sel, revision)
        except Exception:
            _write(current, area, expected_pixels)
            install_selection(document, rollback, rollback_revision)
            raise

    change(doc, node, old, old_state, output, next_selection, after_revision)
    mutation_done(doc)
    previous, following = zlib.compress(old, 1), zlib.compress(output, 1)
    return {**canvas._record(doc, node,
                            lambda d, n: change(d, n, zlib.decompress(following), new_state,
                                                zlib.decompress(previous), before, before_revision),
                            len(previous) + len(following) + _area(area) * 2,
                            redo=lambda d, n: change(d, n, zlib.decompress(previous), old_state,
                                                     zlib.decompress(following), next_selection, after_revision)),
            "before_bounds": list(rect.getRect()), "bounds": list(actual.getRect())}


def resize_document(canvas, doc, params):
    from .native_history import NativeEditReverted, native_edit
    mode = params["mode"]
    bounds = doc.bounds()
    dpi = (doc.xRes(), doc.yRes())
    fractional_dpi = False
    if mode == "resample":
        w, h = params["width"], params["height"]
        resample = params.get("resample", "smooth")
        if resample not in ("nearest", "smooth"):
            raise ValueError("Unknown resampling mode")
        name = "NearestNeighbor" if resample == "nearest" else "Bicubic"
        if name not in Krita.instance().filterStrategies():
            raise ValueError("The requested native resampling strategy is missing")
        # Libkis receives whole DPI in scaleImage. Its resolution setters
        # accept fractional DPI and only change the resolution at this size.
        rounded_dpi = tuple(max(1, round(value)) for value in dpi)
        fractional_dpi = rounded_dpi != dpi

        def action():
            doc.scaleImage(w, h, *rounded_dpi, name)
            if rounded_dpi[0] != dpi[0]:
                doc.setXRes(dpi[0])
            if rounded_dpi[1] != dpi[1]:
                doc.setYRes(dpi[1])

        offset = [0, 0]
    elif mode in ("canvas", "crop"):
        rect = params["rect"]
        if not isinstance(rect, list) or len(rect) != 4 or any(type(n) is not int for n in rect):
            raise ValueError("rect must be integer [x,y,w,h]")
        x, y, w, h = rect
        if not all(-1_000_000 <= n <= 1_000_000 for n in (x, y)):
            raise ValueError("The new canvas origin is outside the supported range")
        if mode == "crop" and not bounds.contains(QRect(*rect)):
            raise ValueError("The crop must be inside the current canvas")
        offset = [-x, -y]
        resize = doc.crop if mode == "crop" else doc.resizeImage
        action = lambda: resize(x, y, w, h)
    else:
        raise ValueError("mode must be canvas, crop or resample")
    if any(type(n) is not int or not 1 <= n <= 1_000_000 for n in (w, h)):
        raise ValueError("The new dimensions must be positive integers")
    if (w, h) == (bounds.width(), bounds.height()) and offset == [0, 0]:
        return {"document": document_id(doc), "changed": False, "width": w, "height": h}

    def matches(width, height):
        return (doc.width(), doc.height()) == (width, height) and all(
            math.isclose(current, prior, rel_tol=1e-12)
            for current, prior in zip((doc.xRes(), doc.yRes()), dpi))

    def hierarchy():
        return [(node_id(n), node_id(n.parentNode())) for n in walk(doc.rootNode())]

    def perform():
        nonlocal started
        started = True
        action()

    root, layers, modified = doc.rootNode(), hierarchy(), doc.modified()
    started, undo = False, None
    try:
        undo, redo = native_edit(doc, perform, allow_multiple=fractional_dpi)
        if not matches(w, h):
            raise ValueError("Krita did not set the requested size while retaining the original DPI")
        return {**canvas._record(doc, root, undo, redo=redo),
                "width": w, "height": h, "offset": offset}
    except Exception as exc:
        if not started:
            raise
        reverted = isinstance(exc, NativeEditReverted)
        if undo is not None:
            try:
                undo(doc, root)
                reverted = True
            except Exception as rollback_error:
                exc = rollback_error
        if reverted:
            # Geometry changes post a queued modification notification after
            # the undo stack moves. Deliver it before restoring the clean flag.
            from .native_tools import drain
            drain()
            doc.waitForDone()
        if reverted and matches(bounds.width(), bounds.height()) and hierarchy() == layers:
            doc.setModified(modified)
            raise BridgeError("geometry_reverted", f"{exc}. The resize was reverted.") from exc
        raise BridgeError("geometry_uncertain",
                          f"{exc}. Could not verify rollback. Current dimensions {doc.width()}x{doc.height()}, "
                          f"DPI {doc.xRes()}x{doc.yRes()}. Inspect the document and Undo History before retrying.") from exc
