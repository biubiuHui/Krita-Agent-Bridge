"""Editable Krita masks, generators and adjustment nodes."""
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from krita import InfoObject, KisCubicCurve, Krita, Selection
from PyQt5.QtCore import QCoreApplication
from PyQt5.QtGui import QColor, QImage

from .canvas import destination, layer_info, mutation_done, name_arg, node_id, writable, get_node
from .canvas_paint import number
from .client import BridgeError
from .canvas_regions import _area, _load, _save, _selection_bytes, _selection_rect, _selection_state, _coverage
from .documents import document_id
from .paint_state import resource


ADJUSTMENTS = {"hsv": "hsvadjustment", "levels": "levels", "curves": "perchannel"}
LEVEL_KEYS = ("input_black", "input_white", "gamma", "output_black", "output_white")
CURVE_CHANNELS = ("composite", "red", "green", "blue")
IDENTITY = "0,0;1,1;"
GRADIENT_SHAPES = ("linear", "radial")


def configuration(values):
    result = InfoObject()
    result.setProperties(values)
    return result


def check_fields(config, fields):
    if not isinstance(config, dict) or config.keys() - set(fields):
        raise ValueError("Unrecognized native layer configuration field")


def adjustment_filter(kind, config, existing=None):
    app = Krita.instance()
    if kind not in ADJUSTMENTS or ADJUSTMENTS[kind] not in app.filters():
        raise ValueError("The requested native adjustment is unavailable")
    filt = app.filter(ADJUSTMENTS[kind])
    values = existing.configuration().properties() if existing else {}
    if kind == "hsv":
        keys = {"hue_deg": ("h", 180, 1), "saturation": ("s", 1, 100), "value": ("v", 1, 100)}
        check_fields(config, keys)
        if existing and (int(values.get("type", 1)) != 0 or str(values.get("colorize")).lower() == "true"):
            raise ValueError("The current layer uses a different color adjustment model")
        values.update(type=0, colorize=False, compatibilityMode=False)
        for name, (key, limit, scale) in keys.items():
            values[key] = round(number(config.get(name, float(values.get(key, 0)) / scale),
                                       -limit, limit, name) * scale)
    elif kind == "levels":
        check_fields(config, LEVEL_KEYS)
        if existing and values.get("mode", "lightness") != "lightness":
            raise ValueError("The current levels adjustment uses separate channels")
        defaults = list(map(float, values.get("lightness", "0;1;1;0;1").split(";")))
        levels = [number(config.get(key, default), 0.01 if key == "gamma" else 0,
                         100 if key == "gamma" else 1, key) for key, default in zip(LEVEL_KEYS, defaults)]
        if levels[0] >= levels[1]:
            raise ValueError("Input black must be below input white")
        # Keep the compatibility properties in sync. The constructor for
        # filter nodes may restore them along with the modern lightness curve.
        values.update(blackvalue=round(levels[0] * 255), whitevalue=round(levels[1] * 255),
                      gammavalue=levels[2], outblackvalue=round(levels[3] * 255),
                      outwhitevalue=round(levels[4] * 255))
        values.update(mode="lightness", lightness=";".join(map(str, levels)))
    else:
        check_fields(config, ("channels",))
        channels = config.get("channels", {})
        check_fields(channels, CURVE_CHANNELS)
        if existing and int(values.get("nTransfers", 0)) != 8:
            raise ValueError("This curve uses a different native channel layout")
        values["nTransfers"] = 8
        for i in range(8):
            values.setdefault(f"curve{i}", IDENTITY)
        for name, points in channels.items():
            values[f"curve{CURVE_CHANNELS.index(name)}"] = curve_string(points)
    set_filter_properties(filt, values)
    return filt


def curve_string(points):
    if not isinstance(points, list) or not 2 <= len(points) <= 64:
        raise ValueError("A curve requires 2..64 control points")
    checked = []
    for pair in points:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Curve control points are [input, output]")
        checked.append(tuple(number(n, 0, 1, "curve component") for n in pair))
    if any(a[0] >= b[0] for a, b in zip(checked, checked[1:])):
        raise ValueError("Curve input positions must increase")
    return "".join(f"{x},{y};" for x, y in checked)


def set_filter_properties(filt, values):
    # Filter::apply requires the filter's own typed native configuration.
    # Replacing it with an independent InfoObject would also transfer a pointer
    # whose lifetime the public binding does not manage.
    config = filt.configuration()
    if "nTransfers" in values:
        config.setProperty("nTransfers", values["nTransfers"])
    for key, value in values.items():
        if key not in ("nTransfers", "lightness"):
            config.setProperty(key, value)
    if "lightness" in values:
        config.setProperty("lightness", values["lightness"])


def install_curves(node, values):
    # Libkis rebuilds configurations passed to createFilterMask/Layer or
    # setFilter in key order, so curveN is ignored before nTransfers exists.
    # The installed filter exposes its typed configuration in place.
    filt = node.filter()
    set_filter_properties(filt, values)
    actual = filt.configuration().properties()
    keys = ("nTransfers", *(f"curve{i}" for i in range(values["nTransfers"])))
    if any(actual.get(key) != values[key] for key in keys):
        raise ValueError("Krita did not retain the requested curves")


def adjustment_info(node):
    filt = node.filter()
    if not filt:
        return None
    kind = next((key for key, value in ADJUSTMENTS.items() if value == filt.name()), None)
    props = filt.configuration().properties()
    if kind == "hsv" and int(props.get("type", 1)) == 0:
        config = {"hue_deg": int(props["h"]), "saturation": int(props["s"]) / 100,
                  "value": int(props["v"]) / 100}
    elif kind == "levels" and props.get("mode") == "lightness":
        config = dict(zip(LEVEL_KEYS, map(float, props["lightness"].split(";"))))
    elif kind == "curves" and int(props.get("nTransfers", 0)) == 8:
        config = {"channels": {
            name: [[p.x(), p.y()] for p in KisCubicCurve(props[f"curve{i}"]).points()]
            for i, name in enumerate(CURVE_CHANNELS)}}
    else:
        config = None
    return {"adjustment": kind or filt.name(), "config": config, "native_config": props}


def gradient_color(color):
    if not isinstance(color, str) or len(color) != 7 or not color.startswith("#") or not QColor(color).isValid():
        raise ValueError("Gradient stop colors must be #RRGGBB")
    r, g, b, _ = QColor(color).getRgbF()
    return ET.Element("RGB", r=str(r), g=str(g), b=str(b), space="sRGB-elle-V2-srgbtrc.icc")


def stop_gradient(stops, name="Agent Bridge"):
    if not isinstance(stops, list) or not 2 <= len(stops) <= 128:
        raise ValueError("A gradient needs 2..128 color stops")
    root = ET.Element("gradient", type="stop", name=name)
    last = -1
    for value in stops:
        check_fields(value, ("position", "color", "opacity", "stop_type"))
        offset = number(value["position"], 0, 1, "stop position")
        alpha = number(value.get("opacity", 1), 0, 1, "stop opacity")
        stop_type = value.get("stop_type", 0)
        if type(stop_type) is not int or stop_type not in (0, 1, 2) or offset < last:
            raise ValueError("Invalid stop type or stops are out of order")
        last = offset
        stop = ET.SubElement(root, "stop", offset=str(offset), alpha=str(alpha),
                             bitdepth="U8", stoptype=str(stop_type))
        stop.append(gradient_color(value["color"]))
    return root


def preset_gradient(identifier):
    picked = resource("gradient", identifier)
    filename = Path(picked.filename()).name
    app = Krita.instance()
    directories = [Path(app.getAppDataLocation()), Path(QCoreApplication.applicationDirPath()).parent / "share/krita"]
    contents = None
    for directory in directories:
        path = directory / "gradients" / filename
        if path.is_file():
            contents = path.read_bytes()
            break
        for bundle in (directory / "bundles").glob("*.bundle"):
            try:
                with ZipFile(bundle) as archive:
                    entry = next((name for name in archive.namelist()
                                  if name.startswith("gradients/") and Path(name).name == filename), None)
                    if entry and archive.getinfo(entry).file_size <= 1_000_000:
                        contents = archive.read(entry)
                        break
            except BadZipFile:
                continue
        if contents is not None:
            break
    if contents is None:
        # These factory presets are virtual resources, without a source file.
        stem = Path(filename).stem.casefold().replace("-", " ").replace("_", " ")
        if "foreground" in stem and ("background" in stem or "transparent" in stem):
            if "background" in stem:
                pair = [{"color": "#000000", "stop_type": 1}, {"color": "#FFFFFF", "stop_type": 2}]
            else:
                pair = [{"color": "#000000", "stop_type": 1}, {"color": "#000000", "opacity": 0}]
            return stop_gradient([dict(item, position=i) for i, item in enumerate(pair)], picked.name())
        raise ValueError(f"Cannot read the installed gradient {filename}; use explicit stops")
    if filename.lower().endswith(".ggr"):
        root = ET.Element("gradient", type="segment", name=picked.name())
        for line in contents.decode("utf-8-sig").splitlines():
            pieces = line.split()
            if len(pieces) not in (13, 15):
                continue
            start, mid, end = map(float, pieces[:3])
            segment = ET.SubElement(root, "segment", {
                "start-offset": str(start), "middle-offset": str(mid), "end-offset": str(end),
                "interpolation": pieces[11], "color-interpolation": pieces[12],
            })
            for name, components, native_type in (("start", pieces[3:7], pieces[13:14]),
                                                  ("end", pieces[7:11], pieces[14:15])):
                r, g, b, alpha = map(float, components)
                segment.set(name + "-alpha", str(alpha))
                segment.set(name + "-bitdepth", "U8")
                segment.set(name + "-type", native_type[0] if native_type else "0")
                ET.SubElement(ET.SubElement(segment, name), "RGB", r=str(r), g=str(g), b=str(b),
                              space="sRGB-elle-V2-srgbtrc.icc")
        if len(root):
            return root
    elif filename.lower().endswith(".svg"):
        stops = []
        for stop in ET.fromstring(contents).iter():
            if stop.tag.rsplit("}", 1)[-1] != "stop":
                continue
            fields = dict(stop.attrib)
            for part in stop.get("style", "").split(";"):
                if ":" in part:
                    key, value = part.split(":", 1)
                    fields[key.strip()] = value.strip()
            offset = fields.get("offset", "0")
            color = QColor(fields.get("stop-color", "#000000"))
            if not color.isValid():
                raise ValueError("Unsupported SVG gradient color")
            stops.append({"position": float(offset.rstrip("%")) / (100 if offset.endswith("%") else 1),
                          "color": color.name(), "opacity": float(fields.get("stop-opacity", 1))})
        if stops:
            return stop_gradient(stops, picked.name())
    raise ValueError("This installed gradient format cannot be embedded as a fill layer")


def gradient_config(doc, requested, before=None):
    check_fields(requested, ("shape", "start", "end", "reverse", "stops", "preset"))
    result = dict(before or {})
    previous, _ = gradient_settings(result)
    shape = requested.get("shape", "linear")
    reverse = requested.get("reverse", False)
    if shape not in GRADIENT_SHAPES or type(reverse) is not bool:
        raise ValueError("Use a linear or radial gradient and a boolean reverse flag")
    if not before or ("shape" in requested and shape != previous.get("shape")):
        result["shape"] = shape
    if not before or ("reverse" in requested and reverse != previous["reverse"]):
        result["reverse"] = reverse
    for name, default in (("start", [0, 0]), ("end", [doc.width(), 0])):
        if name not in requested and before:
            continue
        coords = requested.get(name, default)
        if not isinstance(coords, list) or len(coords) != 2:
            raise ValueError("Gradient endpoints are canvas points")
        coords = [number(value, -1_000_000, 1_000_000, name) for value in coords]
        if coords == previous.get(name):
            continue
        for axis, coordinate in zip("xy", coords):
            key = f"{name}_position_{axis}"
            result[key] = coordinate
            result[key + "_units"] = "pixels"
            if name == "end":
                result[key + "_positioning"] = "absolute"
        if name == "end":
            result["end_position_coordinate_system"] = "cartesian"
    if "preset" in requested and "stops" in requested:
        raise ValueError("Specify either a gradient preset or explicit stops")
    if all(result.get(f"{end}_position_{axis}_units") == "pixels"
           for end in ("start", "end") for axis in "xy") and all(
            result.get(f"start_position_{axis}") == result.get(f"end_position_{axis}") for axis in "xy"):
        raise ValueError("The gradient must have distinct endpoints")
    if "stops" in requested:
        root = stop_gradient(requested["stops"])
        if gradient_stops(root) != previous.get("stops"):
            result["gradient"] = ET.tostring(root, encoding="unicode")
    elif "preset" in requested:
        result["gradient"] = ET.tostring(preset_gradient(requested["preset"]), encoding="unicode")
    return result


def gradient_stops(root):
    if root.get("type") != "stop" or len(root) < 2 or any(not len(stop) or stop[0].tag != "RGB" for stop in root):
        return None
    return [{"position": float(stop.get("offset")), "opacity": float(stop.get("alpha")),
             "stop_type": int(stop.get("stoptype", "0")),
             "color": "#" + "".join(f"{round(float(stop[0].get(c, 0)) * 255):02x}" for c in "rgb")}
            for stop in root]


def gradient_settings(values):
    result = {"reverse": str(values.get("reverse")).lower() in ("true", "1")}
    if values.get("shape") in GRADIENT_SHAPES:
        result["shape"] = values["shape"]
    for name in ("start", "end"):
        keys = [f"{name}_position_{axis}" for axis in "xy"]
        if all(values.get(k + "_units") == "pixels" for k in keys):
            result[name] = [float(values[k]) for k in keys]
    preset_name = None
    if values.get("gradient"):
        root = ET.fromstring(values["gradient"])
        preset_name = root.get("name")
        stops = gradient_stops(root)
        if stops is not None:
            result["stops"] = stops
    return result, preset_name


def gradient_info(node):
    values = node.filterConfig().properties()
    config, preset_name = gradient_settings(values)
    return {"generator": node.generatorName(), "config": config, "preset_name": preset_name,
            "native_config": values}


def get_layer(doc, node):
    parent = node.parentNode()
    info = layer_info(node, parent, parent.childNodes().index(node)) if parent else {
        "layer": node_id(node), "type": node.type(), "parent": None, "name": node.name(),
    }
    if node.type() == "filllayer":
        info.update(gradient_info(node) if node.generatorName() == "gradient" else {"generator": node.generatorName()})
    elif node.type() in ("filterlayer", "filtermask"):
        info.update(adjustment_info(node) or {})
    return {"document": document_id(doc), **info}


def initial_selection(doc, initial):
    if initial == "selection":
        current = doc.selection()
        if not current or _selection_rect(current).isEmpty():
            raise ValueError("There is no active selection")
        _area(_selection_rect(current))
        return current.duplicate()
    if initial not in ("black", "white"):
        raise ValueError("initial must be white, black or selection")
    selection = Selection()
    if initial == "white":
        selection.select(*doc.bounds().getRect(), 255)
    return selection


def create_layer(canvas, doc, params):
    name, kind = name_arg(params["name"]), params["type"]
    if kind in ("transparencymask", "filtermask"):
        parent = get_node(doc, params["parent"])
        writable(doc, parent)
        if parent == doc.rootNode() or parent.type() not in ("paintlayer", "grouplayer", "filllayer"):
            raise ValueError("Choose a paint, fill or group parent for the mask")
        above = get_node(doc, params["above"]) if "above" in params else None
        if above and (above.parentNode() != parent or not above.type().endswith("mask")):
            raise ValueError("above must identify a mask of the same parent")
    else:
        parent, above = destination(doc, params, doc.rootNode())
    selection = initial_selection(doc, params.get("initial", "white"))
    if kind == "transparencymask":
        node = doc.createTransparencyMask(name)
        node.setSelection(selection)
    elif kind == "filllayer" and params.get("generator", "gradient") == "gradient":
        node = doc.createFillLayer(name, "gradient", configuration(gradient_config(doc, params.get("config", {}))),
                                   selection)
    elif kind in ("filterlayer", "filtermask"):
        filt = adjustment_filter(params["adjustment"], params.get("config", {}))
        node = (doc.createFilterLayer(name, filt, selection) if kind == "filterlayer"
                else doc.createFilterMask(name, filt, selection))
        if node is not None and params["adjustment"] == "curves":
            install_curves(node, filt.configuration().properties())
    else:
        raise ValueError("Unsupported native layer type or generator")
    if node is None:
        raise ValueError("Krita could not create the layer")
    return canvas._insert_new(doc, node, parent, above)


def update_config(canvas, doc, node, params):
    if params.keys() - {"document", "layer", "config"}:
        raise ValueError("Update native configuration separately from layer attributes")
    writable(doc, node)
    if node.type() == "filllayer" and node.generatorName() == "gradient":
        before = node.filterConfig().properties()
        after = gradient_config(doc, params["config"], before)

        def get(current):
            return current.filterConfig().properties()

        def assign(document, current, values):
            if not current.setGenerator("gradient", configuration(values)):
                raise ValueError("Krita rejected the gradient settings")
    elif node.type() in ("filterlayer", "filtermask"):
        current_filter = node.filter()
        kind = next((k for k, v in ADJUSTMENTS.items() if v == current_filter.name()), None)
        before = current_filter.configuration().properties()
        replacement = adjustment_filter(kind, params["config"], current_filter)
        after = replacement.configuration().properties()

        def get(current):
            return current.filter().configuration().properties()

        def assign(document, current, values):
            if kind == "curves":
                document.lock()
                try:
                    install_curves(current, values)
                finally:
                    document.unlock()
            else:
                filt = Krita.instance().filter(ADJUSTMENTS[kind])
                set_filter_properties(filt, values)
                current.setFilter(filt)
    else:
        raise ValueError("The node has no supported editable configuration")
    if before == after:
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}
    try:
        assign(doc, node, after)
        mutation_done(doc)
        expected = get(node)
    except Exception:
        assign(doc, node, before)
        mutation_done(doc)
        raise

    def swap(document, current, previous, following):
        writable(document, current)
        if get(current) != previous:
            raise BridgeError("edit_conflict", "Node settings changed since this edit")
        assign(document, current, following)

    return canvas._record(doc, node, lambda d, n: swap(d, n, expected, before),
                          len(repr(before)) + len(repr(expected)),
                          redo=lambda d, n: swap(d, n, before, expected))


def edit_mask(canvas, doc, node, perform):
    from .native_history import native_edit

    writable(doc, node)
    original = node.selection().duplicate()
    before = _selection_state(original)
    modified = doc.modified()
    try:
        native = native_edit(doc, perform, optional=True)
        mutation_done(doc)
        changed = node.selection().duplicate()
        after = _selection_state(changed)
        if before == after:
            doc.setModified(modified)
            return {"document": document_id(doc), "layer": node_id(node), "changed": False}
        cost = _area(_selection_rect(original)) + _area(_selection_rect(changed))
    except Exception:
        node.setSelection(original.duplicate())
        doc.refreshProjection()
        doc.waitForDone()
        doc.setModified(modified)
        raise

    def swap(document, current, expected, selection, undoing):
        writable(document, current)
        if _selection_state(current.selection()) != expected:
            raise BridgeError("edit_conflict", "The transparency mask changed since the edit")
        if native:
            try:
                native[0 if undoing else 1](document, current)
                return
            except ValueError:
                pass
        current.setSelection(selection.duplicate())

    receipt = canvas._record(doc, node, lambda d, n: swap(d, n, after, original, True), cost,
                             redo=lambda d, n: swap(d, n, before, changed, False))
    return {**receipt, "bounds": list(_selection_rect(changed).getRect())}


def mask_region(canvas, doc, node, method, rect, params):
    if not node or node.type() != "transparencymask":
        raise ValueError("source=mask requires a transparency mask")

    def read_values():
        return _selection_bytes(node.selection(), rect)

    def fingerprint(values):
        target = (document_id(doc), node_id(node), doc.bounds().getRect(), rect.getRect())
        return sha256(repr(target).encode() + values).hexdigest()

    old = read_values()
    fields = {"rect": list(rect.getRect()), "source": "mask"}
    if method == "read_region":
        image = QImage(old, rect.width(), rect.height(), rect.width(), QImage.Format_Grayscale8)
        return {**fields, "path": _save(image, params), "fingerprint": fingerprint(old)}
    if "expected" in params and params["expected"] != fingerprint(old):
        raise BridgeError("pixel_conflict", "Mask pixels changed since read_region")
    if "alpha" in params:
        raise ValueError("A transparency mask uses coverage rather than RGBA alpha")
    writable(doc, node)
    incoming = _load(params["path"], rect, mask=True)
    weights = _coverage(doc, node, rect, params.get("mask"))
    values = (bytes((a * (255 - w) + b * w + 127) // 255 for a, b, w in zip(old, incoming, weights))
              if weights is not None else incoming)

    if values == old:
        return {**fields, "document": document_id(doc), "layer": node_id(node),
                "changed": False, "fingerprint": fingerprint(old)}

    def apply():
        selected = node.selection().duplicate()
        selected.setPixelData(values, *rect.getRect())
        node.setSelection(selected)

    return {**edit_mask(canvas, doc, node, apply), **fields, "fingerprint": fingerprint(read_values())}
