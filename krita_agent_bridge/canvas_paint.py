"""Native Krita paint operations. Restore the user's brush and active layer."""

import math
from contextlib import contextmanager

from PyQt5.QtCore import QPoint, QPointF, QRectF
from PyQt5.QtGui import QPainterPath, QPolygonF

from .paint_state import active_view, native_color, resource


def number(value, low, high, name):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or not low <= value <= high):
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def brush_settings(view):
    return (view.brushSize(), view.paintingOpacity(), view.eraserMode(),
            view.currentBlendingMode(), view.disablePressure())


def restore_brush_settings(view, settings):
    size, opacity, eraser, blending, disable_pressure = settings
    view.setEraserMode(eraser)
    view.setCurrentBlendingMode(blending)
    view.setBrushSize(size)
    view.setPaintingOpacity(opacity)
    view.setDisablePressure(disable_pressure)


@contextmanager
def paint_context(doc, node, params):
    view = active_view(doc)
    brush = resource("brush", params["brush"]) if "brush" in params else None
    color = native_color(view, params["color"])
    size = number(params["size"], .01, 1000, "size") if brush is not None else None
    opacity = number(params.get("opacity", 1), 0, 1, "opacity")
    mode = params.get("mode", "paint")
    if mode not in ("paint", "erase"):
        raise ValueError("mode must be paint or erase")
    if mode == "erase" and (node.alphaLocked() or view.globalAlphaLock()):
        raise ValueError("Alpha is locked; unlock it before erasing")
    active = doc.activeNode()
    old_brush = view.currentBrushPreset()
    old_settings = brush_settings(view)
    old_foreground = view.foregroundColor()
    old_alpha_lock = view.globalAlphaLock()
    requested_settings = None
    try:
        doc.setActiveNode(node)
        if brush is not None:
            view.setCurrentBrushPreset(brush)
            requested_settings = brush_settings(view)
            view.setBrushSize(size)
        view.setEraserMode(mode == "erase")
        view.setCurrentBlendingMode("erase" if mode == "erase" else "normal")
        view.setPaintingOpacity(opacity)
        view.setDisablePressure(False)
        view.setForeGroundColor(color)
        if node.paintAbility() != "PAINT":
            raise ValueError("The selected preset cannot paint on this layer")
        yield
    finally:
        doc.waitForDone()
        if requested_settings is not None:
            # Krita stores size and opacity in the active preset when switching.
            restore_brush_settings(view, requested_settings)
            if old_brush is not None:
                view.setCurrentBrushPreset(old_brush)
        restore_brush_settings(view, old_settings)
        view.setForeGroundColor(old_foreground)
        view.setGlobalAlphaLock(old_alpha_lock)
        if active:
            doc.setActiveNode(active)


def point(doc, coords, allow_pressure):
    if not isinstance(coords, list) or len(coords) not in ((2, 3) if allow_pressure else (2,)):
        raise ValueError("Each point requires x, y and optionally pressure for a stroke")
    x = number(coords[0], 0, doc.width() - 1, "x")
    y = number(coords[1], 0, doc.height() - 1, "y")
    pressure = number(coords[2], 0, 1, "pressure") if len(coords) == 3 else 1
    return QPointF(x, y), pressure


def draw_strokes(doc, node, params):
    if "brush" not in params or "size" not in params:
        raise ValueError("draw_strokes requires brush and size")
    strokes = params.get("strokes")
    if not isinstance(strokes, list) or not strokes:
        raise ValueError("strokes must be a non-empty list")
    parsed = []
    count = 0
    for stroke in strokes:
        if not isinstance(stroke, list) or not stroke:
            raise ValueError("Each stroke must contain at least one point")
        count += len(stroke)
        if count > 8192:
            raise ValueError("One batch can contain up to 8192 points")
        parsed.append([point(doc, p, True) for p in stroke])
    with paint_context(doc, node, params):
        for stroke in parsed:
            if len(stroke) > 2 and all(pressure == 1 for _, pressure in stroke):
                path = QPainterPath(stroke[0][0])
                for position, _ in stroke[1:]:
                    path.lineTo(position)
                node.paintPath(path, "ForegroundColor", "None")
            else:
                if len(stroke) == 1:
                    stroke = stroke * 2
                for (a, pressure_a), (b, pressure_b) in zip(stroke, stroke[1:]):
                    # Krita 5.3's Python wrapper takes QPoint for this overload.
                    node.paintLine(QPoint(round(a.x()), round(a.y())),
                                   QPoint(round(b.x()), round(b.y())),
                                   pressure_a, pressure_b, "ForegroundColor")


def prepare_shape(doc, node, params):
    """Validate once and bound a solid fill, which has no brush stroke."""
    shape = params["shape"]
    if shape == "polygon":
        points = params["points"]
        if not isinstance(points, list) or not 3 <= len(points) <= 8192:
            raise ValueError("A polygon requires 3 to 8192 points")
        geometry = [point(doc, p, False)[0] for p in points]
        bounds = QPolygonF(geometry).boundingRect()
        paint = node.paintPolygon
    elif shape in ("rectangle", "ellipse"):
        rect = params["rect"]
        if not isinstance(rect, list) or len(rect) != 4:
            raise ValueError("rect must be [x,y,width,height]")
        x = number(rect[0], 0, doc.width() - 1, "x")
        y = number(rect[1], 0, doc.height() - 1, "y")
        w = number(rect[2], .01, doc.width() - x, "width")
        h = number(rect[3], .01, doc.height() - y, "height")
        geometry = QRectF(x, y, w, h)
        bounds = geometry
        paint = node.paintRectangle if shape == "rectangle" else node.paintEllipse
    else:
        raise ValueError("shape must be rectangle, ellipse or polygon")

    def fill():
        with paint_context(doc, node, params):
            paint(geometry, "None", "ForegroundColor")

    # Include antialiasing and transparent RGB around a rasterized edge.
    # A wrapped view can affect non-adjacent pixels on the opposite edge.
    rect = bounds.toAlignedRect().adjusted(-4, -4, 4, 4)
    return fill, None if active_view(doc).canvas().wrapAroundMode() else rect
