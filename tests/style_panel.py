"""Edit an existing solid stroke using Krita's native dialog in the GUI smoke fixture."""
from xml.etree import ElementTree as ET


def check_style_panel(doc, expected_width=3):
    from krita import Krita
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication, QDialogButtonBox, QListWidget, QStackedWidget, QWidget

    app = Krita.instance()
    assert "kritarunner" in app.getAppDataLocation().lower()
    assert app.activeDocument() == doc
    obj = doc.activeNode()
    new_width = expected_width + 1 if expected_width < 250 else 249
    outcome = []
    timer = QTimer()

    def edit_dialog():
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            return
        timer.stop()
        try:
            assert dialog and dialog.metaObject().className() == "KisDlgLayerStyle"
            pages = dialog.findChild(QStackedWidget, "stylesStack")
            selector = dialog.findChild(QListWidget, "lstStyleSelector")
            stroke = pages.findChild(QWidget, "WdgStroke")
            selector.setCurrentRow(pages.indexOf(stroke))
            assert pages.currentWidget() == stroke and stroke.isVisible()
            size = stroke.findChild(QWidget, "intSize")
            assert size.isEnabled() and size.property("value") == expected_width
            assert size.setProperty("value", new_width)
            assert size.property("value") == new_width
            buttons = dialog.findChild(QDialogButtonBox)
            accept = next(b for b in buttons.buttons() if buttons.buttonRole(b) == QDialogButtonBox.AcceptRole)
            accept.click()
            outcome.append(None)
        except BaseException as exc:
            outcome.append(exc)
            if dialog:
                dialog.reject()

    QApplication.processEvents()
    action = app.action("layer_style")
    assert action and action.isEnabled()
    timer.timeout.connect(edit_dialog)
    timer.start(40)
    action.trigger()
    timer.stop()
    assert outcome, "Krita did not open the layer style dialog"
    if outcome[0]:
        raise outcome[0]
    doc.waitForDone()
    style = ET.fromstring(obj.layerStyleToAsl())
    stroke = style.find(".//node[@key='FrFX']")
    assert stroke.find("node[@key='PntT']").get("value") == "SClr"
    assert float(stroke.find("node[@key='Sz  ']").get("value")) == new_width
    return new_width
