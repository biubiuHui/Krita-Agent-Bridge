"""Exercise native editing through the bridge in a real temporary Krita view."""
from pathlib import Path


def check_editing(bridge, work):
    from PyQt5.QtCore import QMimeData
    from PyQt5.QtWidgets import QApplication

    clipboard = QApplication.clipboard()
    source = clipboard.mimeData()
    saved = QMimeData()
    if source is not None:
        for fmt in source.formats():
            saved.setData(fmt, source.data(fmt))
    try:
        check_operations(bridge, work)
    finally:
        if clipboard.ownsClipboard():
            clipboard.setMimeData(saved)


def check_operations(bridge, work):
    from PyQt5.QtCore import QCoreApplication
    from PyQt5.QtGui import QImage
    from krita import Krita
    from krita_agent_bridge.documents import resolve_document

    dispatch = bridge.dispatch
    info = dispatch("create_document", {"name": "Native editing", "width": 64, "height": 48, "resolution": 144})
    doc = resolve_document(info, True)
    did = info["document"]
    base = doc.rootNode().childNodes()[0]
    base_id = base.uniqueId().toString()
    base.setVisible(False)
    Krita.instance().activeWindow().qwindow().activateWindow()
    QCoreApplication.sendPostedEvents()
    QCoreApplication.processEvents()

    def call(method, **params):
        return dispatch(method, {"document": did, **params})

    def resolve(identifier):
        from PyQt5.QtCore import QUuid
        return doc.nodeByUniqueID(QUuid(identifier))

    def undo_redo(receipt):
        assert call("undo_edit", edit=receipt["edit"])["undone"]
        assert call("redo_edit", edit=receipt["edit"])["redone"]

    line = call("create_layer", name="Line", above=base_id)["layer"]
    flats = call("create_layer", name="Flats", above=base_id)["layer"]
    line_node, flats_node = resolve(line), resolve(flats)
    src = bytes((96, 64, 32, 255)) * 32 + bytes((180, 215, 245, 255)) * 32
    line_node.setPixelData(src * 48, 0, 0, 64, 48)
    doc.refreshProjection()
    doc.waitForDone()
    print("Checking the native tools", flush=True)
    brushes = dispatch("list_resources", {"type": "brush", "search": "Basic-1"})["resources"]
    brush = next(item for item in brushes if item["name"] == "b) Basic-1")
    assert call("set_paint_state", brush=brush["id"])["brush"] == brush
    assert call("get_paint_state")["brush"] == brush
    gradients = dispatch("list_resources", {"type": "gradient"})["resources"]
    assert gradients
    fg = call("set_paint_state", foreground="#FF00FF")["foreground"]
    assert fg["hex"] == "#ff00ff", fg
    sample = call("apply_tool", tool="sample_color", layer=line, point=[12, 17],
                  options={"reference": "current_layer"})
    assert sample["color"]["hex"] == "#204060", sample
    assert call("get_paint_state")["foreground"]["hex"] == "#ff00ff"
    empty_sample = call("apply_tool", tool="sample_color", layer=flats, point=[12, 17],
                        options={"reference": "current_layer", "radius_px": 3})
    assert empty_sample["color"] is None, empty_sample
    merged_sample = call("apply_tool", tool="sample_color", layer=flats, point=[48, 17],
                         options={"set_foreground": True})
    assert merged_sample["color"]["hex"] == "#f5d7b4"
    view = Krita.instance().activeWindow().activeView()
    surface = view.canvas()
    before_zoom = surface.zoomLevel()
    before_center = surface.preferredCenter()
    surface.setMirror(True)
    surface.setRotation(18)
    surface.setZoomLevel(2)
    surface.setPreferredCenter(before_center)
    QCoreApplication.processEvents()
    rotated = call("apply_tool", tool="sample_color", layer=line, point=[12, 17],
                   options={"reference": "current_layer"})
    assert rotated["color"]["hex"] == "#204060", rotated
    surface.setMirror(False)
    surface.setRotation(0)
    surface.setZoomLevel(before_zoom)
    surface.setPreferredCenter(before_center)
    fill = call("apply_tool", tool="fill", layer=flats, point=[12, 17],
                options={"reference": "all_visible", "color": "#00FF00"})
    assert bytes(flats_node.pixelData(12, 17, 1, 1)) == bytes((0, 255, 0, 255)), fill
    assert bytes(flats_node.pixelData(48, 17, 1, 1))[-1] == 0
    assert bytes(line_node.pixelData(0, 0, 64, 48)) == src * 48
    undo_redo(fill)
    wand = call("apply_tool", tool="contiguous_select", layer=line, point=[12, 17])
    assert call("get_selection")["bounds"] == [0, 0, 32, 48], wand
    wand_add = call("apply_tool", tool="contiguous_select", layer=line, point=[48, 17],
                    options={"combine": "add"})
    assert call("get_selection")["bounds"] == [0, 0, 64, 48], wand_add
    undo_redo(wand_add)
    call("set_selection", type="layer_alpha", layer=flats)
    assert call("get_selection")["bounds"] == [0, 0, 32, 48]
    call("set_selection", type="modify", operation="invert")
    assert call("get_selection")["bounds"] == [32, 0, 32, 48]
    call("set_selection", type="clear")

    print("Checking editable masks and gradients", flush=True)
    default = next(item["id"] for item in gradients if item["filename"] == "Foreground to Transparent.svg")
    assert call("set_paint_state", gradient=default)["gradient"]["id"] == default
    mask = call("create_layer", name="Fade", type="transparencymask", parent=flats)["layer"]
    mask_node = resolve(mask)
    assert call("get_layer", layer=mask)["parent"] == flats
    black = call("create_layer", name="Black", type="transparencymask", parent=flats, initial="black")
    assert not any(bytes(resolve(black["layer"]).selection().pixelData(0, 0, 64, 48)))
    call("undo_edit", edit=black["edit"])
    call("set_selection", type="rect", rect=[4, 3, 5, 6])
    from_selection = call("create_layer", name="Selection mask", type="transparencymask", parent=flats,
                          initial="selection")
    picked_mask = resolve(from_selection["layer"]).selection()
    assert bytes(picked_mask.pixelData(3, 3, 2, 1)) == bytes((0, 255))
    call("undo_edit", edit=from_selection["edit"])
    call("set_selection", type="clear")
    original = bytes(flats_node.pixelData(0, 0, 64, 48))
    grad = call("apply_tool", tool="gradient", layer=mask, start=[8, 17], end=[52, 17],
                options={"foreground": "#000000", "background": "#FFFFFF"})
    assert grad["changed"]
    assert bytes(flats_node.pixelData(0, 0, 64, 48)) == original
    undo_redo(grad)
    path = str(work / "coverage.png")
    call("read_region", layer=mask, source="mask", rect=[0, 0, 64, 48], path=path)
    assert len({QImage(path).pixelColor(x, 17).red() for x in (12, 24, 48)}) == 3
    patch = str(work / "gray.png")
    img = QImage(3, 3, QImage.Format_Grayscale8)
    img.fill(127)
    assert img.save(patch)
    writable = call("write_region", layer=mask, source="mask", rect=[0, 0, 3, 3], path=patch,
                    mask={"type": "all"})
    undo_redo(writable)
    assert bytes(mask_node.selection().pixelData(0, 0, 1, 1)) == b"\x7f"
    brush = brush["id"]
    undo_redo(call("draw_strokes", layer=mask, color="#FFFFFF", brush=brush, size=2,
                   strokes=[[[5, 5], [10, 5]]]))
    undo_redo(call("draw_strokes", layer=flats, color="#FF0000", brush=brush, size=2,
                   strokes=[[[5, 8], [10, 8]]]))
    other_brush = dispatch("list_resources", {"type": "brush", "search": "b) Basic-5 Size"})["resources"][0]["id"]
    assert other_brush != brush
    call("set_paint_state", brush=other_brush, size=19, opacity=.65)
    call("set_paint_state", brush=brush, size=11, opacity=.83)
    temporary = call("draw_strokes", layer=flats, color="#112233", brush=other_brush, size=4, opacity=.19,
                     strokes=[[[52, 22], [57, 22]]])
    state = call("get_paint_state")
    assert (state["brush"]["id"], state["size"], state["opacity"]) == (brush, 11, .83), state
    other = call("set_paint_state", brush=other_brush)
    assert (other["size"], other["opacity"]) == (19, .65), other
    call("set_paint_state", brush=brush)
    call("undo_edit", edit=temporary["edit"])
    shape = call("fill_shape", layer=flats, shape="rectangle", color="#0099ff", rect=[52, 31, 5, 5])
    assert bytes(flats_node.pixelData(54, 33, 1, 1)) == bytes((255, 153, 0, 255))
    call("undo_edit", edit=shape["edit"])
    before = bytes(mask_node.selection().pixelData(0, 0, 64, 48))
    flip = call("transform_layer", layer=flats, operation="flip_horizontal", pivot=[32, 24],
                resample="nearest")
    assert flip["changed"]
    after = bytes(mask_node.selection().pixelData(0, 0, 64, 48))
    assert after[17 * 64 + 51] == before[17 * 64 + 12], (after[17 * 64 + 51], before[17 * 64 + 12])
    undo_redo(flip)
    call("undo_edit", edit=flip["edit"])
    filled = call("create_layer", name="Gradient", type="filllayer", generator="gradient",
                  config={"start": [0, 0], "end": [63, 0],
                          "stops": [{"position": 0, "color": "#000000"},
                                    {"position": 1, "color": "#FFFFFF"}]})["layer"]
    fill_info = call("get_layer", layer=filled)
    assert fill_info["generator"] == "gradient" and fill_info["config"]["stops"][1]["color"] == "#ffffff", fill_info
    assert fill_info["preset_name"] == "Agent Bridge" and "preset_name" not in fill_info["config"]
    gradient_bytes = fill_info["native_config"]["gradient"]
    unchanged = call("update_layer", layer=filled, config=fill_info["config"])
    assert not unchanged["changed"] and "edit" not in unchanged
    sample_image = doc.projection(0, 0, 64, 48)
    assert sample_image.pixelColor(4, 18).red() + 80 < sample_image.pixelColor(56, 18).red()
    reversed_config = {**fill_info["config"], "reverse": True}
    undo_redo(call("update_layer", layer=filled, config=reversed_config))
    reversed_gradient = call("get_layer", layer=filled)
    assert reversed_gradient["config"] == reversed_config
    assert reversed_gradient["native_config"]["gradient"] == gradient_bytes
    call("update_layer", layer=filled, visible=False)

    print("Checking selection editing and adjustments", flush=True)
    call("set_selection", type="ellipse", rect=[5, 5, 15, 15])
    call("set_selection", type="modify", operation="feather", radius_px=2)
    saved_selection = bytes(doc.selection().pixelData(0, 0, 64, 48))
    assert any(0 < x < 255 for x in saved_selection)
    selection_fill = call("apply_tool", layer=flats, tool="fill",
                          options={"mode": "selection", "color": "#AB0000"})
    undo_redo(selection_fill)
    extra = call("edit_selection_content", layer=line, operation="copy_to_new_layer",
                 name="Selection copy")["layer"]
    undo_redo(call("transform_layer", layer=extra, operation="translate", dx=2, dy=3))
    call("edit_selection_content", layer=line, operation="copy")
    clipped = call("edit_selection_content", layer=line, operation="paste", point=[38, 18],
                   destination="current_layer", clip_to_selection=True)
    assert not clipped["changed"] and "edit" not in clipped, clipped
    pasted = call("edit_selection_content", layer=line, operation="paste", point=[20, 20])
    assert pasted["bounds"][:2] == [20, 20], pasted
    undo_redo(pasted)
    partial = call("transform_layer", layer=line, scope="selection_pixels",
                   operation="rotate", angle_deg=25)
    undo_redo(partial)
    assert call("get_selection")["bounds"] == partial["bounds"] is not None
    cut = call("edit_selection_content", layer=line, operation="cut")
    undo_redo(cut)
    call("undo_edit", edit=cut["edit"])
    cleared = call("edit_selection_content", layer=line, operation="clear")
    undo_redo(cleared)
    call("set_selection", type="clear")
    for adjustment, config in (("hsv", {"hue_deg": 80}), ("levels", {"input_white": .65}),
                               ("curves", {"channels": {"red": [[0, 0], [1, .5]]}})):
        update = call("apply_adjustment", layer=line, adjustment=adjustment, config=config)
        assert update["changed"], (adjustment, update)
        undo_redo(update)
    adjustment_layer = call("create_layer", type="filterlayer", name="Saturation", adjustment="hsv",
                            config={"saturation": -.5})["layer"]
    adjustment_mask = call("create_layer", type="filtermask", parent=line, name="Levels", adjustment="levels",
                           config={"input_white": .6})["layer"]
    assert call("get_layer", layer=adjustment_layer)["config"]["saturation"] == -.5
    assert abs(call("get_layer", layer=adjustment_mask)["config"]["input_white"] - .6) < .01
    filter_edit = call("update_layer", layer=adjustment_mask, config={"input_white": .8})
    undo_redo(filter_edit)
    assert abs(call("get_layer", layer=adjustment_mask)["config"]["input_white"] - .8) < .01
    undo_redo(call("delete_layer", layer=adjustment_mask))

    print("Checking native document geometry and saving", flush=True)
    fx = call("update_layer_style", layer=flats, stroke={"width": 2, "color": "#765432"})
    created = call("create_layer", name="Mixed history")
    stroke = call("draw_strokes", layer=created["layer"], color="#884400",
                  brush=brush, size=3, strokes=[[[8, 8], [20, 8]]])
    for item in (stroke, created, fx):
        call("undo_edit", edit=item["edit"])
    assert not flats_node.layerStyleToAsl()
    for item in (fx, created, stroke):
        call("redo_edit", edit=item["edit"])
    assert flats_node.layerStyleToAsl() and resolve(created["layer"]).bounds().width() > 0
    padded = call("resize_document", mode="canvas", rect=[-2, -2, 68, 52])
    assert (doc.width(), doc.height()) == (68, 52), padded
    undo_redo(padded)
    cropped = call("resize_document", mode="crop", rect=[1, 1, 66, 50])
    undo_redo(cropped)
    scaled = call("resize_document", mode="resample", width=71, height=53, resample="nearest")
    assert call("get_document")["dpi"] == [144, 144]
    undo_redo(scaled)
    assert call("get_document")["dpi"] == [144, 144]
    for receipt in (scaled, cropped, padded):
        call("undo_edit", edit=receipt["edit"])
    for receipt in (padded, cropped, scaled):
        call("redo_edit", edit=receipt["edit"])
    temporary_layer = call("create_layer", name="After resize")
    call("undo_edit", edit=temporary_layer["edit"])
    call("undo_edit", edit=scaled["edit"])
    call("redo_edit", edit=scaled["edit"])
    call("redo_edit", edit=temporary_layer["edit"])
    path = str(work / "native-editing.kra")
    saved = call("save_document", path=path)
    assert Path(path).is_file() and not saved["modified"] and saved["file_revision"]
    call("update_layer", layer=filled, visible=True)
    call("save_document", expected_path=path, expected_file_revision=saved["file_revision"])
    assert not call("get_document")["modified"]
    copy = str(work / "native-editing-copy.kra")
    call("save_copy", path=copy)
    reopened = dispatch("open_document", {"path": copy, "show": False})["document"]
    for layer in (filled, mask, adjustment_layer):
        assert dispatch("get_layer", {"document": reopened, "layer": layer})["layer"] == layer
    print("PASS: native editing tools, clipboard, transforms, filtering, history and saves", flush=True)

    check_curves(dispatch, work)
    check_soft_transform(dispatch, work)
    check_fractional_dpi(dispatch, work)
    check_geometry_recovery(dispatch)
    check_local_paint(dispatch)


def check_local_paint(dispatch):
    """A tiny edit on a canvas over 20 MP must stay local and reversible."""
    from krita_agent_bridge.documents import resolve_document
    from PyQt5.QtCore import QUuid

    info = dispatch("create_document", {"name": "Large canvas", "width": 6000, "height": 4000})
    doc = resolve_document(info)
    def call(method, **params):
        return dispatch(method, {"document": info["document"], **params})

    layer = call("create_layer", name="Local edits")["layer"]
    node = doc.nodeByUniqueID(QUuid(layer))
    sample = (-4, -4, 32, 32)
    before = bytes(node.pixelData(*sample))
    for shape in (dict(shape="rectangle", rect=[2, 3, 8, 8]),
                  dict(shape="ellipse", rect=[0, 0, 11.5, 9.5]),
                  dict(shape="polygon", points=[[3, 4], [20, 12], [8, 13]])):
        result = call("fill_shape", layer=layer, color="#114477", **shape)
        after = bytes(node.pixelData(*sample))
        # Krita can update hidden RGB one pixel beyond its visible alpha
        # bounds. Compare the receipt with all changed channels.
        changed = [i // 4 for i, (a, b) in enumerate(zip(before, after)) if a != b]
        assert changed
        xs = [index % sample[2] + sample[0] for index in changed]
        ys = [index // sample[2] + sample[1] for index in changed]
        assert result["bounds"] == [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1], result
        assert call("undo_edit", edit=result["edit"])["undone"]
        assert bytes(node.pixelData(*sample)) == before
        assert call("redo_edit", edit=result["edit"])["redone"]
        assert bytes(node.pixelData(*sample)) == after
        call("undo_edit", edit=result["edit"])
    rect = [5, 5, 3, 3]
    call("set_selection", type="rect", rect=rect)
    result = call("apply_tool", layer=layer, tool="fill", options={"mode": "selection", "color": "#00ff00"})
    assert result["bounds"] == rect, result
    call("undo_edit", edit=result["edit"])
    assert bytes(node.pixelData(*sample)) == before
    print("PASS: localized solid fills on a 24 MP canvas", flush=True)


def check_curves(dispatch, work):
    from krita_agent_bridge.documents import resolve_document

    info = dispatch("create_document", {"name": "Editable curves", "width": 16, "height": 16, "show": False})
    doc = resolve_document(info)

    def call(method, **params):
        return dispatch(method, {"document": info["document"], **params})

    base = doc.rootNode().childNodes()[0]
    source = bytes((25, 70, 140, 255))
    assert base.setPixelData(source * 256, 0, 0, 16, 16)
    doc.refreshProjection()
    doc.waitForDone()
    base_id = base.uniqueId().toString()

    def channels(document):
        pixel = document.projection(8, 8, 1, 1).pixelColor(0, 0)
        return pixel.red(), pixel.green()

    half = [[0, 0], [1, .5]]
    quarter = [[0, 0], [1, .25]]
    assert channels(doc) == (140, 70)
    mask = call("create_layer", type="filtermask", parent=base_id, name="Red curve", adjustment="curves",
                config={"channels": {"red": half}})["layer"]
    assert channels(doc) == (70, 70)
    original = call("get_layer", layer=mask)["config"]
    assert original["channels"]["red"] == half
    assert not call("update_layer", layer=mask, config=original)["changed"]
    edit = call("update_layer", layer=mask, config={"channels": {"red": quarter, "green": half}})["edit"]
    assert channels(doc) == (35, 35)
    assert call("get_layer", layer=mask)["config"]["channels"]["red"] == quarter
    assert call("undo_edit", edit=edit)["undone"] and channels(doc) == (70, 70)
    assert call("get_layer", layer=mask)["config"] == original
    assert call("redo_edit", edit=edit)["redone"] and channels(doc) == (35, 35)
    assert bytes(base.pixelData(8, 8, 1, 1)) == source

    layer = call("create_layer", type="filterlayer", name="Green curve", adjustment="curves",
                 config={"channels": {"green": half}})["layer"]
    assert channels(doc) == (35, 17)
    layer_edit = call("update_layer", layer=layer, config={"channels": {"green": quarter}})["edit"]
    assert call("undo_edit", edit=layer_edit)["undone"] and channels(doc) == (35, 17)
    assert call("redo_edit", edit=layer_edit)["redone"]
    result = channels(doc)
    assert result[0] == 35 and result[1] in (8, 9), result
    configs = [call("get_layer", layer=identifier)["config"] for identifier in (mask, layer)]
    assert configs[0]["channels"]["red"] == quarter and configs[0]["channels"]["green"] == half
    assert configs[1]["channels"]["green"] == quarter

    path = str(work / "editable-curves.kra")
    call("save_copy", path=path)
    reopened = dispatch("open_document", {"path": path, "show": False})
    restored = resolve_document(reopened)
    restored.waitForDone()
    assert channels(restored) == result
    for identifier, config in zip((mask, layer), configs):
        assert dispatch("get_layer", {"document": reopened["document"], "layer": identifier})["config"] == config
    restored_mask = {"document": reopened["document"], "layer": mask}
    dispatch("update_layer", {**restored_mask, "config": {"channels": {"green": quarter}}})
    patched = dispatch("get_layer", restored_mask)["config"]["channels"]
    assert patched == {**configs[0]["channels"], "green": quarter}
    assert channels(restored)[0] == result[0] and channels(restored)[1] < result[1]
    print("PASS: editable curves affect the projection and survive undo, redo and KRA reopening", flush=True)


def check_soft_transform(dispatch, work):
    from PyQt5.QtGui import QColor, QImage
    from krita_agent_bridge.client import BridgeError
    from krita_agent_bridge.documents import resolve_document

    info = dispatch("create_document", {"name": "Soft selection overlap", "width": 16, "height": 16})
    doc = resolve_document(info)
    layer = doc.activeNode()
    layer_id = info["active_layer"]

    def call(method, **params):
        return dispatch(method, {"document": info["document"], **params})

    def pixels():
        return bytes(layer.pixelData(0, 0, 16, 16))

    def selected():
        return bytes(doc.selection().pixelData(0, 0, 16, 16))

    assert layer.setPixelData(bytes((40, 80, 120, 255)) * 6, 4, 5, 6, 1)
    gray = QImage(4, 1, QImage.Format_Grayscale8)
    for index, value in enumerate((64, 128, 192, 255)):
        gray.setPixelColor(index, 0, QColor(value, value, value))
    path = str(work / "soft-transform-mask.png")
    assert gray.save(path)
    call("set_selection", type="file", rect=[4, 5, 4, 1], path=path)
    doc.waitForDone()
    original, original_selection = pixels(), selected()
    doc.setModified(False)
    fields = dict(layer=layer_id, scope="selection_pixels", resample="nearest")
    for transform in ({"operation": "translate", "dx": 0, "dy": 0},
                      {"operation": "rotate", "angle_deg": 360},
                      {"operation": "scale", "scale_x": 1}):
        result = call("transform_layer", **fields, **transform)
        assert not result["changed"] and "edit" not in result, result
        assert (pixels(), selected(), doc.modified()) == (original, original_selection, False)
    for dx in (70, 9, -5):
        try:
            call("transform_layer", **fields, operation="translate", dx=dx, dy=0)
        except BridgeError as exc:
            assert exc.code == "selection_out_of_bounds", exc
        else:
            raise AssertionError(f"Accepted a move that clips the selection, dx={dx}")
        assert (pixels(), selected(), doc.modified()) == (original, original_selection, False)
    moved = call("transform_layer", **fields, operation="translate", dx=1, dy=0)
    assert moved["changed"] and moved["bounds"] == [5, 5, 4, 1], moved
    after, after_selection = pixels(), selected()
    assert list(bytes(layer.pixelData(4, 5, 6, 1))[3::4]) == [191, 159, 159, 192, 255, 255]
    assert bytes(doc.selection().pixelData(4, 5, 6, 1)) == bytes((0, 64, 128, 192, 255, 0))
    call("undo_edit", edit=moved["edit"])
    assert (pixels(), selected()) == (original, original_selection)
    call("redo_edit", edit=moved["edit"])
    assert (pixels(), selected()) == (after, after_selection)
    print("PASS: soft selection identity and overlapping move stay reversible", flush=True)


def check_fractional_dpi(dispatch, work):
    from krita_agent_bridge.documents import resolve_document

    info = dispatch("create_document", {"name": "Fractional DPI", "width": 24, "height": 18, "resolution": 143.5})
    doc = resolve_document(info)
    doc.setYRes(95.25)

    def call(method, **params):
        return dispatch(method, {"document": info["document"], **params})

    dpi = [143.5, 95.25]
    assert call("get_document")["dpi"] == dpi
    scaled = call("resize_document", mode="resample", width=29, height=21)
    assert (doc.width(), doc.height(), call("get_document")["dpi"]) == (29, 21, dpi)
    call("undo_edit", edit=scaled["edit"])
    assert (doc.width(), doc.height(), call("get_document")["dpi"]) == (24, 18, dpi)
    call("redo_edit", edit=scaled["edit"])
    assert (doc.width(), doc.height(), call("get_document")["dpi"]) == (29, 21, dpi)
    path = str(work / "fractional-dpi.kra")
    call("save_copy", path=path)
    restored = dispatch("open_document", {"path": path, "show": False})
    assert restored["dpi"] == dpi, restored
    print("PASS: resampling keeps both DPI axes through undo, redo and KRA reopening", flush=True)


def check_geometry_recovery(dispatch):
    """Lose the thumbnail after a geometry command, then lose the entire range."""
    from krita_agent_bridge import native_history
    from krita_agent_bridge.client import BridgeError
    from krita_agent_bridge.documents import resolve_document
    from krita_agent_bridge.native_tools import drain

    info = dispatch("create_document", {"name": "Geometry rollback", "width": 24, "height": 18})
    doc = resolve_document(info)
    base = doc.activeNode()
    pixel = bytes((99, 80, 32, 255))
    assert base.setPixelData(pixel, 22, 16, 1, 1)
    doc.refreshProjection()
    doc.waitForDone()

    def call(method, **params):
        return dispatch(method, {"document": info["document"], **params})

    prior = call("create_layer", name="Existing layer")
    layers = call("list_layers")
    drain()
    doc.setModified(False)
    entry = native_history._entry

    def inject_failure(error, **params):
        def missing(view):
            row, image = entry(view)
            if doc.width() == 24:
                return row, image
            return (row if error == "geometry_reverted" else 0), None

        native_history._entry = missing
        try:
            call("resize_document", **params)
        except BridgeError as exc:
            assert exc.code == error, exc
            if error == "geometry_uncertain":
                assert "12x9" in str(exc), exc
        else:
            raise AssertionError("Unexpected geometry receipt without a thumbnail")
        finally:
            native_history._entry = entry

    for params in (dict(mode="crop", rect=[0, 0, 12, 9]), dict(mode="resample", width=12, height=9)):
        inject_failure("geometry_reverted", **params)
        drain()
        observed = (doc.width(), doc.height(), doc.modified())
        assert observed == (24, 18, False), (params, observed)
        assert call("get_document")["dpi"] == info["dpi"]
        assert call("list_layers") == layers
        assert bytes(base.pixelData(22, 16, 1, 1)) == pixel
    assert call("undo_edit", edit=prior["edit"])["undone"]
    # With an unverifiable history range, do not issue any blind undo.
    inject_failure("geometry_uncertain", mode="crop", rect=[0, 0, 12, 9])
    assert (doc.width(), doc.height()) == (12, 9)
    print("PASS: a missing thumbnail reverts only an identifiable resize", flush=True)
