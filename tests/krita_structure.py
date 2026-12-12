"""Native layer-tree round trips on a disposable Krita document."""


def check_structure(canvas, doc):
    from importlib import import_module
    from PyQt5.QtCore import QUuid
    package = canvas.__class__.__module__.rsplit(".", 1)[0]
    document_id = import_module(package + ".documents").document_id
    key = document_id(doc)

    def call(method, **fields):
        return canvas.call(method, dict(document=key, **fields))

    def uid(node):
        return node.uniqueId().toString()

    def undo(record):
        return call("undo_edit", edit=record["edit"])

    def reject(method, **fields):
        try:
            call(method, **fields)
        except ValueError as exc:
            return getattr(exc, "code", None)
        raise AssertionError("Unexpected success for " + method)

    root = doc.rootNode()
    bottom = root.childNodes()[0]
    n = call("create_layer", name="Line")
    upper = doc.nodeByUniqueID(QUuid(n["layer"]))
    assert bottom.setPixelData(bytes([0, 0, 90, 255]), 0, 0, 1, 1)
    assert upper.setPixelData(bytes([1, 2, 3, 255]), 1, 1, 1, 1)
    doc.refreshProjection()
    doc.waitForDone()
    fields = {layer["layer"]: layer for layer in call("list_layers")["layers"]}
    assert fields[uid(upper)]["blending_mode"] == "normal"
    assert fields[uid(upper)]["animated"] is False
    assert fields[uid(upper)]["color_depth"] == "U8"

    alpha = call("update_layer", layer=uid(upper), alpha_locked=True)
    origin = upper.position()
    translated = call("transform_layer", operation="translate", layer=uid(upper), dx=2.0, dy=3)
    assert translated["before_bounds"] == [1, 1, 1, 1] and translated["bounds"] == [3, 4, 1, 1]
    assert translated["changed"] and upper.alphaLocked()
    assert (upper.position().x(), upper.position().y()) == (origin.x() + 2, origin.y() + 3)
    assert bytes(upper.pixelData(3, 4, 1, 1)) == bytes([1, 2, 3, 255])
    undo(translated)
    assert bytes(upper.pixelData(1, 1, 1, 1)) == bytes([1, 2, 3, 255])
    assert call("redo_edit", edit=translated["edit"])["redone"]
    assert bytes(upper.pixelData(3, 4, 1, 1)) == bytes([1, 2, 3, 255])
    assert not call("transform_layer", operation="translate", layer=uid(upper), dx=0, dy=0)["changed"]
    undo(translated)
    undo(alpha)

    edit = call("update_layer", layer=uid(upper), alpha_locked=True, blending_mode="multiply", locked=True)
    assert upper.locked() and upper.alphaLocked() and upper.blendingMode() == "multiply"
    reject("transform_layer", operation="translate", layer=uid(upper), dx=1, dy=1)
    undo(edit)
    assert not upper.locked() and not upper.alphaLocked() and upper.blendingMode() == "normal"

    group = call("create_layer", name="Collection", type="grouplayer")
    group_change = call("update_layer", layer=group["layer"], pass_through=True)
    assert next(i for i in call("list_layers")["layers"] if i["layer"] == group["layer"])["pass_through"]
    undo(group_change)
    undo(group)

    # Native mergeDown may return a null wrapper even when it created a layer.
    name_edit = call("update_layer", layer=uid(upper), name="Ink")
    old_bytes = [bytes(node.pixelData(0, 0, 32, 32)) for node in (bottom, upper)]
    merge = call("merge_down", layer=uid(upper), expected_lower=uid(bottom))
    assert [uid(i) for i in root.childNodes()] == [merge["layer"]]
    merged = root.childNodes()[0]
    assert bytes(merged.pixelData(0, 0, 1, 1)) == bytes([0, 0, 90, 255])
    assert bytes(merged.pixelData(1, 1, 1, 1)) == bytes([1, 2, 3, 255])
    merged.setName("A user edit")
    reject("undo_edit", edit=merge["edit"])
    merged.setName(bottom.name())
    undo(merge)
    assert [uid(i) for i in root.childNodes()] == [uid(bottom), uid(upper)]
    assert [bytes(node.pixelData(0, 0, 32, 32)) for node in (bottom, upper)] == old_bytes
    undo(name_edit)
    assert upper.name() == "Line"

    removal = call("delete_layer", layer=uid(bottom))
    assert [uid(i) for i in root.childNodes()] == [uid(upper)]
    undo(removal)
    assert [uid(i) for i in root.childNodes()] == [uid(bottom), uid(upper)]
    decoy = call("create_layer", name="Hidden", above=uid(bottom))
    hidden = call("update_layer", layer=decoy["layer"], visible=False)
    reject("merge_down", layer=uid(upper), expected_lower=uid(bottom))
    undo(hidden)
    undo(decoy)

    mask = doc.createNode("Mask", "transparencymask")
    assert upper.addChildNode(mask, None)
    from krita import Selection
    initial_mask = Selection()
    initial_mask.select(0, 0, 3, 3, 200)
    upper.childNodes()[0].setSelection(initial_mask)
    doc.refreshProjection()
    doc.waitForDone()
    copied = call("duplicate_layer", layer=uid(upper), name="Copy")
    copy = root.childNodes()[-1]
    assert copy.name() == "Copy" and len(copy.childNodes()) == 1
    assert uid(copy.childNodes()[0]) != uid(mask)
    copy.childNodes()[0].setName("Modified mask")
    reject("undo_edit", edit=copied["edit"])
    copy.childNodes()[0].setName("Mask")
    original_selection = copy.childNodes()[0].selection().duplicate()
    mask_pixels = Selection()
    mask_pixels.select(0, 0, 3, 3, 100)
    copy.childNodes()[0].setSelection(mask_pixels)
    reject("undo_edit", edit=copied["edit"])
    copy.childNodes()[0].setSelection(original_selection)
    undo(copied)
    assert [uid(i) for i in root.childNodes()] == [uid(bottom), uid(upper)]
    reject("merge_down", layer=uid(upper), expected_lower=uid(bottom))

    collection = call("create_layer", name="Nested", type="grouplayer")
    move = call("update_layer", layer=uid(upper), parent=collection["layer"])
    removal = call("delete_layer", layer=collection["layer"])
    undo(removal)
    restored = doc.nodeByUniqueID(QUuid(collection["layer"]))
    assert [uid(n) for n in restored.childNodes()] == [uid(upper)]
    assert uid(restored.childNodes()[0].childNodes()[0]) == uid(mask)
    undo(move)
    undo(collection)

    upper.setLocked(True)
    locked_copy = call("duplicate_layer", layer=uid(upper))
    undo(locked_copy)
    assert upper.locked() and not doc.nodeByUniqueID(QUuid(locked_copy["layer"]))
    upper.setLocked(False)
    check_editable_coverage(doc, call, reject)

    # Deleting a clone source could convert or break other layers.
    clone = doc.createCloneLayer("Linked", bottom)
    assert root.addChildNode(clone, None)
    reject("delete_layer", layer=uid(bottom))
    assert [uid(i) for i in root.childNodes()] == [uid(bottom), uid(upper), uid(clone)]


def check_editable_coverage(doc, call, reject):
    """Manual mask painting must block destructive structural undo and redo."""
    from PyQt5.QtCore import QUuid

    def resolve(receipt):
        return doc.nodeByUniqueID(QUuid(receipt["layer"]))

    # A mark outside the parent's painted bounds must be protected too.
    pixel = (12, 13, 1, 1)

    def paint(node, value):
        assert node.setPixelData(value, *pixel)
        doc.refreshProjection()
        doc.waitForDone()
        assert bytes(node.pixelData(*pixel)) == value

    group = call("create_layer", type="grouplayer", name="Editable coverage")
    paint_layer = call("create_layer", parent=group["layer"], name="Tiny source")
    assert resolve(paint_layer).setPixelData(bytes([0, 0, 255, 255]), 1, 1, 1, 1)
    doc.refreshProjection()
    doc.waitForDone()
    for kind, fields in (
        ("filtermask", dict(parent=paint_layer["layer"], adjustment="hsv")),
        ("filterlayer", dict(parent=group["layer"], adjustment="levels")),
        ("filllayer", dict(parent=group["layer"], generator="gradient",
                           config={"stops": [{"position": 0, "color": "#000000"},
                                             {"position": 1, "color": "#FFFFFF"}]})),
    ):
        created = call("create_layer", type=kind, name=kind, **fields)
        layer = resolve(created)
        original = bytes(layer.pixelData(*pixel))
        assert original == b"\xff", kind
        paint(layer, b"\x40")
        assert reject("undo_edit", edit=created["edit"]) == "edit_conflict"
        assert bytes(resolve(created).pixelData(*pixel)) == b"\x40"
        paint(layer, original)
        call("undo_edit", edit=created["edit"])
        assert not resolve(created)
        call("redo_edit", edit=created["edit"])
        removed = call("delete_layer", layer=created["layer"])
        call("undo_edit", edit=removed["edit"])
        paint(resolve(created), b"\x80")
        assert reject("redo_edit", edit=removed["edit"]) == "edit_conflict"
        assert bytes(resolve(created).pixelData(*pixel)) == b"\x80"

    copied = call("duplicate_layer", layer=group["layer"])
    nested = next(n for n in resolve(copied).childNodes() if n.type() == "paintlayer")
    mask = nested.childNodes()[0]
    original = bytes(mask.pixelData(*pixel))
    paint(mask, b"\x20")
    assert reject("undo_edit", edit=copied["edit"]) == "edit_conflict"
    paint(mask, original)
    call("undo_edit", edit=copied["edit"])
    call("delete_layer", layer=group["layer"])
