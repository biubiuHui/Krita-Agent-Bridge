"""FX receipts cannot undo a hand edit or a different active document."""
import time


def check_style_history(bridge):
    from krita import Krita
    from PyQt5.QtWidgets import QApplication
    from krita_agent_bridge.canvas import node_id
    from krita_agent_bridge.documents import resolve_document

    app = Krita.instance()
    assert "kritarunner" in app.getAppDataLocation().lower()

    def refused(method, fields):
        try:
            bridge.dispatch(method, fields)
        except ValueError:
            return
        raise AssertionError(f"{method} accepted a stale or inactive target")

    def hand_undo(target, affected):
        assert app.activeDocument() == target
        action = app.action("edit_undo")
        assert action and action.isEnabled()
        action.trigger()
        # The UI action schedules work on the canvas event loop. waitForDone
        # alone can run before the undo is enqueued, especially after a tab change.
        deadline = time.monotonic() + 5
        while affected.layerStyleToAsl():
            QApplication.processEvents()
            target.waitForDone()
            if time.monotonic() >= deadline:
                raise AssertionError("The native Undo action did not clear the fixture's style")
            time.sleep(.01)
        QApplication.processEvents()

    request = dict(name="Duplicate document title", width=32, height=32)
    first = bridge.dispatch("create_document", request)
    doc = resolve_document(first)
    obj = doc.rootNode().childNodes()[0]
    other = doc.createNode("Hand edited layer", "paintlayer")
    assert doc.rootNode().addChildNode(other, None)
    QApplication.processEvents()
    fields = dict(document=first["document"], layer=node_id(obj))
    edit = bridge.dispatch("update_layer_style", dict(fields, stroke={"width": 3}))
    undo = dict(document=first["document"], edit=edit["edit"])
    xml = obj.layerStyleToAsl()

    second = bridge.dispatch("create_document", dict(request, show=False))
    second_doc = resolve_document(second)
    second_obj = second_doc.rootNode().childNodes()[0]
    refused("update_layer_style", dict(document=second["document"], layer=node_id(second_obj), stroke={"width": 3}))
    assert not second_obj.layerStyleToAsl()
    bridge.dispatch("activate_document", dict(document=second["document"]))
    QApplication.processEvents()
    refused("undo_edit", undo)
    assert obj.layerStyleToAsl() and not second_obj.layerStyleToAsl()
    bridge.dispatch("activate_document", dict(document=first["document"]))
    QApplication.processEvents()

    # The intervening manual command uses the exact same localized undo label.
    assert other.setLayerStyleFromAsl(xml)
    doc.waitForDone()
    refused("undo_edit", undo)
    assert obj.layerStyleToAsl() and other.layerStyleToAsl()
    hand_undo(doc, other)
    assert obj.layerStyleToAsl() and not other.layerStyleToAsl()
    hand_undo(doc, obj)
    assert not obj.layerStyleToAsl()

    # A discarded redo branch can have the same row, title, XML and pixels.
    assert obj.setLayerStyleFromAsl(xml)
    doc.waitForDone()
    assert bridge.dispatch("get_layer_style", fields)["fingerprint"] == edit["fingerprint"]
    refused("undo_edit", undo)
    assert obj.layerStyleToAsl()
