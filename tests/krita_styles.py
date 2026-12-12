"""Native FX round trip in the isolated test window, including the first undo."""
from xml.etree import ElementTree as ET


def check_styles(bridge, work):
    from krita import Krita
    from PyQt5.QtCore import QRect
    from PyQt5.QtGui import QImage
    from PyQt5.QtWidgets import QApplication
    from krita_agent_bridge.canvas import node_id
    from krita_agent_bridge.documents import resolve_document
    from krita_agent_bridge.diffusion import _context_pixels, _protect_foreground

    app = Krita.instance()
    create = bridge.dispatch("create_document", dict(name="FX fixture", width=32, height=32))
    doc = resolve_document(create)
    QApplication.processEvents()
    doc.rootNode().childNodes()[0].setVisible(False)
    obj = doc.createNode("Object", "paintlayer")
    assert doc.rootNode().addChildNode(obj, None)
    doc.setActiveNode(obj)
    assert obj.setPixelData(bytes((50, 82, 154, 255)) * 64, 12, 12, 8, 8)
    doc.refreshProjection()
    doc.waitForDone()
    base = dict(document=create["document"], layer=node_id(obj))
    def fx(method, **fields):
        return bridge.dispatch(method, dict(base, **fields))

    original = bytes(obj.pixelData(0, 0, 32, 32))
    blank = fx("get_layer_style")
    assert not blank["has_style"] and blank["stroke"] is None
    patch = dict(color="#187df8", width=3, position="outside", opacity=.75, blend_mode="normal")
    first = fx("update_layer_style", expected=blank["fingerprint"], stroke=patch)
    assert first["enabled"] and first["stroke"] == dict(patch, enabled=True, fill="solid"), first
    assert bytes(obj.pixelData(0, 0, 32, 32)) == original
    unchanged = fx("update_layer_style", expected=first["fingerprint"], stroke={"width": 3})
    assert not unchanged["changed"] and "edit" not in unchanged
    try:
        fx("update_layer_style", expected=blank["fingerprint"], stroke={"width": 2})
    except ValueError:
        pass
    else:
        raise AssertionError("A stale style fingerprint allowed a write")

    def output(method, name, layer=True, **params):
        path = str(work / name)
        fields = dict(document=base["document"], path=path, **params)
        if layer:
            fields.update(layer=base["layer"])
        bridge.dispatch(method, fields)
        return QImage(path)

    composite = output("export_png", "fx-canvas.png", layer=False)
    single = output("export_png", "fx-object.png")
    crop = output("read_region", "fx-projection.png", source="projection", rect=[9, 14, 4, 2])
    raw = output("read_region", "fx-pixels.png", source="pixels", rect=[9, 14, 4, 2])
    sample = composite.pixelColor(11, 14).getRgb()
    assert sample == single.pixelColor(11, 14).getRgb() == crop.pixelColor(2, 0).getRgb()
    assert sample[2] > 235 and 185 <= sample[3] <= 196, sample
    assert raw.pixelColor(2, 0).alpha() == 0 and single.pixelColor(4, 4).alpha() == 0
    bg = doc.rootNode().childNodes()[0]
    coverage, count = _protect_foreground(doc, bg, QRect(4, 14, 9, 1), bytes([255]) * 9)
    assert count > 0 and coverage[0] == 255 and coverage[7] == 0
    context = _context_pixels(doc, obj, QRect(11, 14, 1, 1))
    assert bytes(context) == bytes((sample[2], sample[1], sample[0], sample[3]))
    assert obj.setPixelData(bytes((50, 82, 154, 255)) * 12, 20, 14, 4, 3)
    doc.refreshProjection()
    doc.waitForDone()
    assert doc.projection(24, 15, 1, 1).pixelColor(0, 0).blue() > 235
    assert obj.setPixelData(bytes(48), 20, 14, 4, 3)
    doc.refreshProjection()
    doc.waitForDone()

    path = str(work / "fx-native.kra")
    bridge.dispatch("save_copy", dict(document=base["document"], path=path))
    copy = bridge.dispatch("open_document", dict(path=path, show=False))
    reopened = bridge.dispatch("get_layer_style", dict(document=copy["document"], layer=base["layer"]))
    assert reopened["stroke"] == first["stroke"] and reopened["fingerprint"] != first["fingerprint"]
    resolve_document(copy).close()
    second = fx("update_layer_style", stroke=dict(width=2, position="center"))
    def undo(receipt):
        bridge.dispatch("undo_edit", dict(document=base["document"], edit=receipt["edit"]))
    undo(second)
    assert fx("get_layer_style")["stroke"] == first["stroke"]
    undo(first)
    assert not obj.layerStyleToAsl() and fx("get_layer_style") == blank

    shadow = """<asl><node type="Descriptor" classId="null" name="">
      <node type="UnitFloat" unit="#Prc" key="Scl " value="100"/>
      <node type="Boolean" key="masterFXSwitch" value="1"/>
      <node type="Descriptor" classId="DrSh" key="DrSh" name="">
        <node type="Boolean" key="enab" value="1"/>
        <node type="UnitFloat" unit="#Pxl" key="Dstn" value="5"/>
      </node></node><node type="Descriptor" classId="Styl" name="">
      <node type="Descriptor" classId="documentMode" key="documentMode" name=""/></node></asl>"""
    assert obj.setLayerStyleFromAsl(shadow)
    doc.waitForDone()
    def shadow_data():
        descriptor = ET.fromstring(obj.layerStyleToAsl()).find(".//node[@key='DrSh']")
        assert descriptor is not None
        return ET.canonicalize(ET.tostring(descriptor, encoding="unicode"), strip_text=True)

    saved_shadow = shadow_data()
    fx("update_layer_style", stroke=patch)
    off = fx("update_layer_style", stroke={"enabled": False})
    assert "DrSh" in off["other_effects"] and not off["stroke"]["enabled"] and off["enabled"]
    hidden = fx("update_layer_style", stroke={"width": 4}, expected=off["fingerprint"])
    assert hidden["fingerprint"] != off["fingerprint"] and not hidden["stroke"]["enabled"]
    assert not fx("update_layer_style", stroke={"width": 4})["changed"]
    undo(hidden)
    assert fx("get_layer_style")["fingerprint"] == off["fingerprint"]
    on = fx("update_layer_style", stroke={"enabled": True})
    assert on["stroke"] == first["stroke"]
    master_off = fx("update_layer_style", enabled=False)
    assert not master_off["enabled"] and master_off["stroke"]["enabled"]
    assert shadow_data() == saved_shadow and bytes(obj.pixelData(0, 0, 32, 32)) == original
    assert app.activeDocument() == doc
    from style_panel import check_style_panel
    fx("update_layer_style", enabled=True)
    assert check_style_panel(doc, expected_width=3) == 4
    assert fx("get_layer_style")["stroke"]["width"] == 4
