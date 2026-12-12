"""Edit native Krita layer styles through the libkis PSD XML representation."""
import hashlib
import math
import re
from collections import OrderedDict
from copy import deepcopy
from xml.etree import ElementTree as ET

from .canvas import get_node, mutation_done, node_id, writable
from .client import BridgeError
from .documents import document_id


POSITIONS = {"inside": "InsF", "center": "CtrF", "outside": "OutF"}
BLENDS = {"normal": "Nrml", "multiply": "Mltp", "screen": "Scrn", "overlay": "Ovrl",
          "darken": "Drkn", "lighten": "Lghn", "difference": "Dfrn",
          "subtract": "Sbtr", "linear_dodge": "linearDodge"}
FILLS = {"solid": "SClr", "gradient": "GrFl", "pattern": "Ptrn"}
STROKE_FIELDS = {"enabled", "color", "width", "position", "opacity", "blend_mode"}
_RGB = ("Rd  ", "Grn ", "Bl  ")
_BLANK = """<asl><node type="Descriptor" classId="null" name="">
<node type="UnitFloat" key="Scl " unit="#Prc" value="100"/>
<node type="Boolean" key="masterFXSwitch" value="1"/></node>
<node type="Descriptor" classId="Styl" name=""><node type="Descriptor" classId="documentMode"
 key="documentMode" name=""/></node></asl>"""

# libkis omits disabled stroke descriptors when reading. Retain recent solid
# stroke settings for a bridge disable/enable pair in the same open document.
_disabled = OrderedDict()


def clear_session():
    _disabled.clear()


def _child(parent, key):
    return parent.find(f"node[@key='{key}']")


def _field(parent, key):
    field = _child(parent, key)
    if field is None:
        raise ValueError(f"Krita style has no {key!r} field")
    return field


def _value(parent, key):
    return _field(parent, key).attrib["value"]


def _decode(choices, value):
    return next((name for name, code in choices.items() if code == value), value)


def _bool(value, name):
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")
    return "1" if value else "0"


def _on(node):
    return node.get("value") in ("1", "true")


def _effects(root):
    container = root.find("node[@classId='null']")
    if root.tag != "asl" or container is None:
        raise ValueError("Unexpected Krita layer style representation")
    return container


def _canonical(root):
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


def _fingerprint(key, root):
    text = _canonical(root) if root is not None else ""
    return hashlib.sha256(("\0".join((*key, text))).encode("utf-8")).hexdigest()


def _stroke_info(stroke):
    fill = _decode(FILLS, _value(stroke, "PntT"))
    color = _child(stroke, "Clr ")
    hex_color = None
    if fill == "solid" and color is not None and color.get("classId") == "RGBC":
        hex_color = "#" + "".join(f"{round(float(_value(color, channel))):02x}" for channel in _RGB)
    return dict(enabled=_on(_field(stroke, "enab")), fill=fill, color=hex_color,
                width=int(float(_value(stroke, "Sz  "))), opacity=float(_value(stroke, "Opct")) / 100,
                position=_decode(POSITIONS, _value(stroke, "Styl")),
                blend_mode=_decode(BLENDS, _value(stroke, "Md  ")))


def _public_stamp(stamp, remembered):
    if remembered is not None:
        return hashlib.sha256((stamp + _canonical(remembered)).encode("utf-8")).hexdigest()
    return stamp


def _describe(key, root, stamp, remembered):
    result = dict(document=key[0], layer=key[1], has_style=root is not None,
                  enabled=False, stroke=None, other_effects=[], fingerprint=_public_stamp(stamp, remembered))
    if root is None:
        return result
    effects = _effects(root)
    stroke = _child(effects, "FrFX")
    if stroke is None:
        stroke = remembered
    result.update(enabled=_on(_field(effects, "masterFXSwitch")),
                  stroke=_stroke_info(stroke) if stroke is not None else None,
                  other_effects=[item.get("key") for item in effects
                                 if item.get("type") == "Descriptor" and item.get("key") != "FrFX"])
    return result


def _rgb(parent, color):
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("stroke.color must be #RRGGBB")
    current = _child(parent, "Clr ")
    if current is not None:
        parent.remove(current)
    target = ET.SubElement(parent, "node", key="Clr ", type="Descriptor", classId="RGBC", name="")
    for i, channel in enumerate(_RGB):
        offset = 1 + 2 * i
        value = int(color[offset:offset + 2], 16)
        ET.SubElement(target, "node", key=channel, type="Double", value=str(value))


def _new_stroke():
    stroke = ET.Element("node", key="FrFX", type="Descriptor", classId="FrFX", name="")
    ET.SubElement(stroke, "node", key="enab", type="Boolean", value="1")
    ET.SubElement(stroke, "node", key="Styl", type="Enum", typeId="FStl", value="OutF")
    ET.SubElement(stroke, "node", key="PntT", type="Enum", typeId="FrFl", value="SClr")
    ET.SubElement(stroke, "node", key="Md  ", type="Enum", typeId="BlnM", value="Nrml")
    ET.SubElement(stroke, "node", key="Opct", type="UnitFloat", unit="#Prc", value="100")
    ET.SubElement(stroke, "node", key="Sz  ", type="UnitFloat", unit="#Pxl", value="1")
    _rgb(stroke, "#000000")
    return stroke


def _patch(stroke, patch):
    if _value(stroke, "PntT") != FILLS["solid"]:
        raise ValueError("Only solid-color strokes support parameter editing")
    if "width" in patch:
        width = patch["width"]
        if type(width) is not int or not 0 <= width <= 250:
            raise ValueError("stroke.width must be an integer from 0 to 250 px")
        _field(stroke, "Sz  ").set("value", str(width))
    if "opacity" in patch:
        opacity = patch["opacity"]
        if type(opacity) not in (int, float) or not math.isfinite(opacity) or not 0 <= opacity <= 1:
            raise ValueError("stroke.opacity must be a number between 0 and 1")
        _field(stroke, "Opct").set("value", str(math.floor(opacity * 100 + .5)))
    for name, key, choices in (("position", "Styl", POSITIONS), ("blend_mode", "Md  ", BLENDS)):
        if name in patch:
            if not isinstance(patch[name], str) or patch[name] not in choices:
                raise ValueError(f"stroke.{name} must be one of {', '.join(choices)}")
            _field(stroke, key).set("value", choices[patch[name]])
    if "color" in patch:
        _rgb(stroke, patch["color"])
    if "enabled" in patch:
        _field(stroke, "enab").set("value", _bool(patch["enabled"], "stroke.enabled"))


def _published(root):
    # Normalize the exact native PSD XML fields affected by libkis encoding:
    # unchecked effects are omitted, RGB components round-trip as float32.
    root = deepcopy(root)
    effects = _effects(root)
    stroke = _child(effects, "FrFX")
    if stroke is not None and not _on(_field(stroke, "enab")):
        effects.remove(stroke)
    elif stroke is not None:
        color = _child(stroke, "Clr ")
        if color is not None and color.get("classId") == "RGBC":
            for channel in _RGB:
                field = _field(color, channel)
                field.set("value", f"{float(field.get('value')):.4f}")
    return _canonical(root)


def _remember(key, stamp, stroke, is_current):
    _disabled.pop(key, None)
    if stroke is not None:
        _disabled[key] = (stamp, deepcopy(stroke), is_current)
        if len(_disabled) > 128:
            _disabled.popitem(last=False)


def style_call(canvas, doc, method, params):
    node = get_node(doc, params["layer"])
    if node == doc.rootNode() or node.type().endswith("mask"):
        raise ValueError("Choose a layer below the document root; masks have no layer style")
    doc.waitForDone()
    key = (document_id(doc), node_id(node))
    original = node.layerStyleToAsl()
    root = ET.fromstring(original) if original else None
    before = _fingerprint(key, root)
    saved_stamp, remembered, previous_ticket = _disabled.get(key, (None, None, None))
    # A manual edit to a disabled effect can publish identical XML. Only use
    # our cached parameters when native Undo History identifies that exact edit.
    if saved_stamp != before or (previous_ticket and not previous_ticket(doc)):
        remembered = None
    info = _describe(key, root, before, remembered)
    if method == "get_layer_style":
        return info
    if method != "update_layer_style":
        raise ValueError("Unknown layer style method")
    writable(doc, node)
    if "expected" in params and params["expected"] != info["fingerprint"]:
        raise BridgeError("style_conflict", "The layer style changed; read get_layer_style again")
    if "enabled" not in params and "stroke" not in params:
        raise ValueError("Specify enabled or at least one stroke field")
    patch = params.get("stroke", {})
    if "stroke" in params and (not isinstance(patch, dict) or not patch or set(patch) - STROKE_FIELDS):
        raise ValueError("stroke must contain one or more supported stroke fields")
    if "enabled" in params:
        _bool(params["enabled"], "enabled")
    if root is None and not patch and not params["enabled"]:
        return {**info, "changed": False}
    if not info["stroke"] and patch == {"enabled": False} and "enabled" not in params:
        return {**info, "changed": False}

    edited = deepcopy(root) if root is not None else ET.fromstring(_BLANK)
    effects = _effects(edited)
    if "enabled" in params:
        _field(effects, "masterFXSwitch").set("value", _bool(params["enabled"], "enabled"))
    stroke = _child(effects, "FrFX")
    if stroke is None and (patch or remembered is not None):
        stroke = deepcopy(remembered) if remembered is not None else _new_stroke()
        effects.append(stroke)
    if patch:
        _patch(stroke, patch)
    disabled_stroke = stroke if stroke is not None and not _on(_field(stroke, "enab")) else None
    if root is not None and _published(root) == _published(edited) and (
            (disabled_stroke is None and remembered is None) or
            (disabled_stroke is not None and remembered is not None and
             _canonical(disabled_stroke) == _canonical(remembered))):
        return {**info, "changed": False}
    # XML interchange of embedded patterns registers resources and relies on
    # native CDATA. Refuse before mutating a layer with such a style.
    if edited.find(".//node[@type='KisPatternData']") is not None:
        raise ValueError("This style contains an embedded pattern; it can be inspected but cannot be patched losslessly")
    from .style_undo import set_style
    edited_xml = ET.tostring(edited, encoding="unicode")
    revert = set_style(doc, node, edited_xml)
    try:
        mutation_done(doc)
        actual = ET.fromstring(node.layerStyleToAsl())
        if _published(edited) != _published(actual):
            raise ValueError("Krita altered unrelated effect settings or rejected a field; restoring the original style")
        after = _fingerprint(key, actual)
        updated = _describe(key, actual, after, disabled_stroke)

        def undo(document, current):
            current_xml = current.layerStyleToAsl()
            if not current_xml or _fingerprint(key, ET.fromstring(current_xml)) != after:
                raise BridgeError("edit_conflict", "Layer style changed after this edit; preserving the current settings")
            cached_stamp, cached, ticket = _disabled.get(key, (None, None, None))
            if cached_stamp != after or (ticket and not ticket(document)):
                cached = None
            if _public_stamp(after, cached) != updated["fingerprint"]:
                raise BridgeError("edit_conflict", "Disabled stroke settings changed after this edit")
            revert(document, current)
            _remember(key, before, remembered, previous_ticket)

        def redo(document, current):
            writable(document, current)
            xml = current.layerStyleToAsl()
            if _fingerprint(key, ET.fromstring(xml) if xml else None) != before:
                raise BridgeError("edit_conflict", "Layer style changed after undo")
            revert.redo(document, current)
            _remember(key, after, disabled_stroke, revert.is_current)

        receipt = canvas._record(doc, node, undo, len(original.encode("utf-8")) + len(edited_xml.encode("utf-8")),
                                 redo=redo)
    except Exception:
        revert(doc, node)
        mutation_done(doc)
        raise
    _remember(key, after, disabled_stroke, revert.is_current)
    return {**receipt, **updated}
