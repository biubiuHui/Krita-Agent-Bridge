"""Color and resource controls shared by drawing and native canvas tools."""
import re

from krita import Krita, ManagedColor
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QAbstractItemView, QWidget

from .client import BridgeError


RESOURCE_TYPES = {"brush": "preset", "gradient": "gradient"}
FIELDS = {
    "foreground": ("foregroundColor", "setForeGroundColor"),
    "background": ("backgroundColor", "setBackGroundColor"),
    "brush": ("currentBrushPreset", "setCurrentBrushPreset"),
    "size": ("brushSize", "setBrushSize"),
    "opacity": ("paintingOpacity", "setPaintingOpacity"),
    "eraser": ("eraserMode", "setEraserMode"),
    "gradient": (None, "setCurrentGradient"),
}


def active_view(doc):
    window = Krita.instance().activeWindow()
    view = window.activeView() if window else None
    if not view or view.document() != doc:
        raise BridgeError("active_view_required", "Activate the target document in a Krita window")
    return view


def resources(kind):
    if kind not in RESOURCE_TYPES:
        raise ValueError("Resource type must be brush or gradient")
    return Krita.instance().resources(RESOURCE_TYPES[kind])


def resource(kind, identifier):
    item = resources(kind).get(identifier) if isinstance(identifier, str) else None
    if item is None:
        raise ValueError(f"Unknown {kind} resource ID; use list_resources")
    return item


def resource_info(identifier, item):
    return {"id": identifier, "name": item.name(), "filename": item.filename()}


def resource_by_filename(kind, filename, name):
    matches = [(key, item) for key, item in resources(kind).items() if item.filename() == filename]
    if len(matches) > 1:
        matches = [(key, item) for key, item in matches if item.name() == name]
    return resource_info(*matches[0]) if len(matches) == 1 else None


def list_resources(params):
    kind, query = params["type"], params.get("search", "").casefold()
    return {"type": kind, "resources": [
        resource_info(key, item)
        for key, item in sorted(resources(kind).items())
        if any(query in value.casefold() for value in (key, item.name(), item.filename()))
    ]}


def current_gradient(view):
    # Libkis 5.3.4 wraps a null active gradient without checking it, which
    # can crash when the resource library has not selected a gradient yet.
    # The toolbar chooser follows the same resource provider.
    popup = view.window().qwindow().findChild(QWidget, "gradient_chooser_popup")
    listing = popup.findChild(QAbstractItemView, "ResourceItemview") if popup else None
    if not listing:
        return None
    index = listing.currentIndex()
    # KisAbstractResourceModel roles place Name and Filename at +2 and +3.
    name, filename = index.data(Qt.UserRole + 2), index.data(Qt.UserRole + 3)
    if isinstance(name, str) and isinstance(filename, str) and filename:
        return resource_by_filename("gradient", filename, name)
    return None


def color_info(view, color):
    if color is None:
        return None
    display = color.colorForCanvas(view.canvas())
    return {"hex": display.name(), "alpha": display.alphaF(), "model": color.colorModel(),
            "depth": color.colorDepth(), "profile": color.colorProfile(),
            "components": list(color.components())}


def native_color(view, value):
    if isinstance(value, str):
        if value == "foreground":
            return view.foregroundColor()
        if value == "background":
            return view.backgroundColor()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return ManagedColor.fromQColor(QColor(value), view.canvas())
    elif isinstance(value, dict):
        from .canvas_paint import number
        app = Krita.instance()
        model, depth, profile = (value.get(k) for k in ("model", "depth", "profile"))
        if (model in app.colorModels() and depth in app.colorDepths(model)
                and profile in app.profiles(model, depth)):
            color = ManagedColor(model, depth, profile)
            values = value.get("components")
            if isinstance(values, list) and len(values) == len(color.components()):
                color.setComponents([number(x, -65504, 65504, "component") for x in values])
                return color
    raise ValueError("Color must be #RRGGBB, foreground, background or a sampled color")


def paint_state(doc, method, params):
    from .canvas_paint import number
    view = active_view(doc)
    if method == "set_paint_state":
        values = {}
        for key, value in params.items():
            if key == "document":
                continue
            if key in ("foreground", "background"):
                value = native_color(view, value)
            elif key in RESOURCE_TYPES:
                value = resource(key, value)
            elif key in ("size", "opacity"):
                value = number(value, .01 if key == "size" else 0,
                               1000 if key == "size" else 1, key)
            elif type(value) is not bool:
                raise ValueError("eraser must be boolean")
            values[key] = value
        # Brush selection can change size and opacity, so set the brush first.
        for key in ("brush", *(k for k in FIELDS if k != "brush")):
            if key in values:
                getattr(view, FIELDS[key][1])(values[key])
    result = {"document": params["document"]}
    for key, (getter, _) in FIELDS.items():
        if key == "gradient":
            result[key] = current_gradient(view)
            continue
        value = getattr(view, getter)()
        if key == "brush" and value is not None:
            value = resource_by_filename(key, value.filename(), value.name())
        elif key in ("foreground", "background"):
            value = color_info(view, value)
        result[key] = value
    return result
