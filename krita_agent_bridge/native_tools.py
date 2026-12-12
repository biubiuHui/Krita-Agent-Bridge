"""Adapter for the Krita 5.3 canvas tools and their option widgets."""
from contextlib import ExitStack, contextmanager

from krita import Krita
from PyQt5.QtCore import QCoreApplication, QEvent, QEventLoop, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QAbstractButton, QApplication, QDockWidget, QMdiArea, QTreeWidget, QWidget

from .canvas import node_id, writable
from .canvas_paint import number, point
from .canvas_regions import edit_selection, _selection_rect
from .catalog import DETAILS
from .documents import document_id
from .paint_state import active_view, color_info, current_gradient, native_color, resource


TOOLS = {"sample_color": "KritaSelected/KisToolColorSampler", "fill": "KritaFill/KisToolFill",
         "gradient": "KritaFill/KisToolGradient", "contiguous_select": "KisToolSelectContiguous"}


def drain():
    QCoreApplication.sendPostedEvents(None, QEvent.MetaCall)
    QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)


def boolean(options, key, default=False):
    value = options.get(key, default)
    if type(value) is not bool:
        raise ValueError(f"{key} must be boolean")
    return value


def integer(options, key, low, high, default):
    value = options.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{key} must be an integer in {low}..{high}")
    return value


def choice(options, key, choices, default):
    value = options.get(key, default)
    if value not in choices:
        raise ValueError(f"Invalid {key}")
    return value


class ToolOptions:
    def __init__(self, dock, stack):
        self.dock = dock
        self.stack = stack

    def change(self, widget, property_name, value):
        if widget is None or widget.metaObject().indexOfProperty(property_name) < 0:
            raise ValueError("This Krita tool option is unavailable")
        old = widget.property(property_name)
        if old == value:
            return
        self.stack.callback(widget.setProperty, property_name, old)
        if not widget.setProperty(property_name, value) or widget.property(property_name) != value:
            raise ValueError("Krita rejected a tool option")

    def named(self, name, property_name, value):
        self.change(self.dock.findChild(QWidget, name), property_name, value)

    def group(self, groups, index, selected):
        buttons = groups[index]
        old = next((b for b in buttons if b.isChecked()), None)
        if old is None:
            raise ValueError("Unexpected Krita option button state")
        if old != buttons[selected]:
            self.stack.callback(old.click)
            buttons[selected].click()
            if not buttons[selected].isChecked():
                raise ValueError("Krita rejected a tool option")

    def layout(self, lengths, slider_ranges, check_count):
        strips = [w for w in self.dock.findChildren(QWidget)
                  if w.metaObject().className() == "KisOptionButtonStrip"]
        groups = [w.findChildren(QAbstractButton, options=Qt.FindDirectChildrenOnly) for w in strips]
        sliders = [w for w in self.dock.findChildren(QWidget)
                   if w.metaObject().className() == "KisSliderSpinBox"]
        checks = [w for w in self.dock.findChildren(QAbstractButton)
                  if w.metaObject().className() == "QCheckBox"]
        limits = [(w.property("minimum"), w.property("maximum")) for w in sliders]
        if [len(g) for g in groups] != lengths or limits != slider_ranges or len(checks) != check_count:
            raise ValueError("Unsupported Krita tool options layout")
        return groups, sliders, checks


def configure(dock, stack, view, tool, options):
    settings = ToolOptions(dock, stack)
    reference = choice(options, "reference", ("current_layer", "all_visible"),
                       "all_visible" if tool == "sample_color" else "current_layer")
    all_visible = reference == "all_visible"
    if tool == "sample_color":
        settings.named("cbPalette", "checked", False)
        settings.named("cbUpdateCurrentColor", "checked", True)
        settings.named("cmbSources", "currentIndex", 0 if all_visible else 1)
        settings.named("blend", "value", 100)
        settings.named("radius", "value", integer(options, "radius_px", 1, 100, 1))
    elif tool == "gradient":
        shape = choice(options, "shape", ("linear", "radial"), "linear")
        settings.named("shape_combo", "currentIndex", 0 if shape == "linear" else 2)
        settings.named("repeat_combo", "currentIndex", 0)
        settings.named("threshold_slider", "value", 0.0)
        settings.named("reverse_check", "checked", boolean(options, "reverse"))
        settings.named("dither_check", "checked", False)
        if options.get("gradient", "current") != "current":
            view.setCurrentGradient(resource("gradient", options["gradient"]))
        if "foreground" in options:
            view.setForeGroundColor(native_color(view, options["foreground"]))
        if "background" in options:
            view.setBackGroundColor(native_color(view, options["background"]))
    else:
        tolerance = max(1, round(number(options.get("threshold", .08), 0, 1, "threshold") * 100))
        if tool == "fill":
            groups, sliders, checks = settings.layout(
                [3, 3, 3, 2, 3], [(0, 100), (1, 100), (0, 100), (0, 32), (-400, 400), (0, 400)], 4)
            settings.group(groups, 0, 0 if options.get("mode") == "selection" else 1)
            settings.group(groups, 1, 0)
            settings.group(groups, 2, int(all_visible))
            settings.group(groups, 3, 0)
            settings.group(groups, 4, 0)
            settings.change(checks[0], "checked", False)  # custom blending
            settings.change(checks[2], "checked", True)   # selection as fill boundary
            settings.change(checks[3], "checked", boolean(options, "antialias", True))
            grow = integer(options, "grow_px", -400, 400, 0)
            for prop, val in zip(sliders[1:], (tolerance, 100, 0, grow, 0)):
                settings.change(prop, "value", val)
            view.setForeGroundColor(native_color(view, options.get("color", "foreground")))
        else:
            groups, sliders, checks = settings.layout(
                [2, 5, 3, 2], [(-400, 400), (0, 400), (1, 100), (0, 100), (0, 32)], 3)
            actions = ("replace", "intersect", "add", "subtract")
            combine = choice(options, "combine", actions, "replace")
            for i, selected in enumerate((0, actions.index(combine), int(all_visible), 0)):
                settings.group(groups, i, selected)
            settings.change(checks[0], "checked", True)
            settings.change(checks[2], "checked", False)
            for prop, val in zip(sliders, (0, 0, tolerance, 100, 0)):
                settings.change(prop, "value", val)


def click_path(canvas, positions):
    def send(kind, pos, button, buttons):
        global_pos = QPointF(canvas.mapToGlobal(pos.toPoint()))
        event = QMouseEvent(kind, pos, global_pos, button, buttons, Qt.NoModifier)
        QApplication.sendEvent(canvas, event)

    QApplication.sendEvent(canvas, QEvent(QEvent.Enter))
    send(QEvent.MouseMove, positions[0], Qt.NoButton, Qt.NoButton)
    send(QEvent.MouseButtonPress, positions[0], Qt.LeftButton, Qt.LeftButton)
    try:
        for pos in positions[1:]:
            send(QEvent.MouseMove, pos, Qt.NoButton, Qt.LeftButton)
            drain()
    finally:
        send(QEvent.MouseButtonRelease, positions[-1], Qt.LeftButton, Qt.NoButton)
    drain()


@contextmanager
def tool_context(doc, node, tool, positions, options):
    view = active_view(doc)
    if QApplication.mouseButtons() != Qt.NoButton:
        raise ValueError("Finish the active Krita gesture before applying another tool")
    window = view.window().qwindow()
    buttons = [w for w in window.findChildren(QAbstractButton)
               if w.metaObject().className() == "KoToolBoxButton"]
    old_button = next((b for b in buttons if b.isChecked()), None)
    button = next((b for b in buttons if b.objectName() == TOOLS[tool]), None)
    dock = window.findChild(QDockWidget, "sharedtooldocker")
    mdi = window.findChild(QMdiArea)
    # activeSubWindow() may be null when another application has focus.
    # Keep discovery scoped to Krita's current tab even in that case.
    current_window = mdi.currentSubWindow() if mdi else None
    canvases = [w for w in (current_window or window).findChildren(QWidget) if w.isVisible()
                and w.metaObject().className() in ("KisOpenGLCanvas2", "KisQPainterCanvas")]
    if not old_button or not button or not dock or len(canvases) != 1:
        raise ValueError("Could not identify the active Krita canvas and tool options "
                         f"(current tool={bool(old_button)}, target={bool(button)}, "
                         f"options={bool(dock)}, visible canvases={len(canvases)})")
    canvas = canvases[0]
    canvas.setFocus()
    surface = view.canvas()

    def mapped():
        inverse, ok = view.flakeToImageTransform().inverted()
        if not ok:
            raise ValueError("The canvas coordinate transform is singular")
        return [view.flakeToCanvasTransform().map(inverse.map(p)) for p in positions]

    def activate(target):
        action = Krita.instance().action(target.objectName())
        if action and action.isEnabled():
            action.trigger()
        elif target.isEnabled():
            target.click()
        drain()
        if not target.isChecked():
            raise ValueError("Krita could not activate the requested tool")

    with ExitStack() as restore:
        active = doc.activeNode()
        restore.callback(activate, old_button)
        if active:
            restore.callback(doc.setActiveNode, active)
        doc.setActiveNode(node)
        drain()
        if doc.activeNode() != node:
            raise ValueError("Krita could not activate the requested layer")
        activate(button)
        for setter, getter in (
            (view.setForeGroundColor, view.foregroundColor), (view.setBackGroundColor, view.backgroundColor),
            (view.setEraserMode, view.eraserMode),
            (view.setCurrentBlendingMode, view.currentBlendingMode), (view.setPaintingOpacity, view.paintingOpacity),
        ):
            restore.callback(setter, getter())
        if tool == "gradient":
            old_gradient = current_gradient(view)
            if old_gradient is None:
                raise ValueError("Select a gradient preset using set_paint_state first")
            if options.get("gradient", "current") != "current":
                restore.callback(view.setCurrentGradient, resource("gradient", old_gradient["id"]))
        if tool in ("fill", "gradient"):
            view.setEraserMode(False)
            view.setCurrentBlendingMode("normal")
            view.setPaintingOpacity(1)
        configure(dock, restore, view, tool, options)
        local = mapped()
        if not all(canvas.rect().contains(p.toPoint()) for p in local):
            zoom, center = surface.zoomLevel(), surface.preferredCenter()
            restore.callback(surface.setPreferredCenter, center)
            restore.callback(surface.setZoomLevel, zoom)
            xs, ys = [p.x() for p in local], [p.y() for p in local]
            width, height = max(xs) - min(xs), max(ys) - min(ys)
            ratio = min(1, (canvas.width() - 16) / max(1, width),
                        (canvas.height() - 16) / max(1, height))
            if ratio <= 0:
                raise ValueError("The active canvas viewport is too small")
            surface.setZoomLevel(zoom * ratio)
            surface.setPreferredCenter((positions[0] + positions[-1]) * .5)
            drain()
            local = mapped()
        if not all(canvas.rect().contains(p.toPoint()) for p in local):
            raise ValueError("The whole gesture must fit inside the visible canvas")
        channels = dock.findChild(QTreeWidget, "listViewChannels") if tool == "sample_color" else None
        if tool == "sample_color" and channels is None:
            raise ValueError("Krita did not expose the sampler result")
        if channels is not None:
            old_rows = [channels.topLevelItem(i).clone() for i in range(channels.topLevelItemCount())]

            def restore_rows():
                channels.clear()
                channels.addTopLevelItems(old_rows)

            restore.callback(restore_rows)
            channels.clear()
        yield view, canvas, local, channels


def apply_tool(bridge, doc, node, params):
    tool, options = params["tool"], params.get("options", {})
    variants = DETAILS["apply_tool"]["variants"]
    if tool not in TOOLS or not isinstance(options, dict) or options.keys() - variants[tool]["options"].keys():
        raise ValueError("Unknown tool or tool option")
    view = active_view(doc)
    fill_rect = None
    if tool == "gradient":
        points = [point(doc, params[key], False)[0] for key in ("start", "end")]
        if points[0] == points[1]:
            raise ValueError("The gradient must have distinct endpoints")
    else:
        location = params.get("point")
        if tool == "fill" and choice(options, "mode", ("contiguous", "selection"), "contiguous") == "selection":
            if "point" in params:
                raise ValueError("Fill selection uses the current selection without a point")
            selected_rect = _selection_rect(doc.selection())
            bounds = selected_rect.intersected(doc.bounds())
            if bounds.isEmpty():
                raise ValueError("Fill selection requires an active selection")
            location = [bounds.center().x(), bounds.center().y()]
            if doc.bounds().contains(selected_rect) and not view.canvas().wrapAroundMode():
                fill_rect = selected_rect
        points = [point(doc, location, False)[0]]
    points = [xy + QPointF(.5, .5) for xy in points]
    if tool in ("fill", "gradient"):
        writable(doc, node)

    def perform():
        with tool_context(doc, node, tool, points, options) as (active, canvas, local, channels):
            click_path(canvas, local)
            doc.waitForDone()
            drain()
            doc.waitForDone()
            if channels is not None and channels.topLevelItemCount():
                return active.foregroundColor()

    if tool == "sample_color":
        keep = boolean(options, "set_foreground")
        selected = perform()
        if keep and selected is not None:
            view.setForeGroundColor(selected)
        return {"document": document_id(doc), "layer": node_id(node), "color": color_info(view, selected)}
    if tool == "contiguous_select":
        return edit_selection(bridge, doc, perform)
    return bridge._paint(doc, node, perform, fill_rect)
