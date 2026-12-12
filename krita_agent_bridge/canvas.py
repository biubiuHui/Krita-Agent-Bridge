"""Document-scoped canvas API for Krita 5.3. All calls run on the UI thread."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Collection

from PyQt5.QtCore import QByteArray, QRect, QUuid

from . import canvas_io, canvas_paint
from .canvas_regions import REGION_METHODS, region_call
from .catalog import BLEND_MODES, MAX_PIXELS, REQUIRES_DOCUMENT
from .client import BridgeError
from .documents import document_id, info as document_info, resolve_document as get_document
from .history import EditAction, EditHistory, Entry, Receipt
from .history import HISTORY_BYTES_LIMIT, HISTORY_PER_DOCUMENT  # noqa: F401 - public compatibility exports

if TYPE_CHECKING:
    from krita import Document, Node


def node_id(node):
    return node.uniqueId().toString() if node else None


def get_node(doc, identifier):
    if not isinstance(identifier, str) or QUuid(identifier).isNull():
        raise ValueError("Expected a layer ID from list_layers")
    if identifier in (node_id(doc.rootNode()), document_id(doc)):
        return doc.rootNode()
    node = doc.nodeByUniqueID(QUuid(identifier))
    if node is None:
        raise BridgeError("layer_unavailable", "The layer is no longer in this document")
    return node


def name_arg(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        raise ValueError("Use a non-empty layer name of at most 255 characters")
    return value


def children(node):
    return [node_id(child) for child in node.childNodes()]


def layer_info(node, parent, index):
    return {"layer": node_id(node), "parent": node_id(parent), "index": index,
            "name": node.name(), "type": node.type(), "locked": node.locked(),
            "visible": node.visible(), "opacity": node.opacity(),
            "blending_mode": node.blendingMode(), "alpha_locked": node.alphaLocked(),
            "inherit_alpha": node.inheritAlpha(), "animated": node.animated(),
            "pass_through": node.passThroughMode() if hasattr(node, "passThroughMode") else None,
            "color_model": node.colorModel(), "color_depth": node.colorDepth(),
            "profile": node.colorProfile(), "position": [node.position().x(), node.position().y()],
            "bounds": canvas_io.dims(node.bounds())}


def writable(doc, node):
    current = node
    while current and current != doc.rootNode():
        if current.locked():
            raise BridgeError("layer_locked", "The target or its enclosing group is locked")
        current = current.parentNode()


def destination(doc, params, default_parent):
    above = get_node(doc, params["above"]) if "above" in params else None
    parent = (get_node(doc, params["parent"]) if "parent" in params
              else above.parentNode() if above else default_parent)
    if not parent or parent.type() != "grouplayer":
        raise ValueError("parent must be a group or the document root")
    writable(doc, parent)
    if above and (above.parentNode() != parent or above.type().endswith("mask")):
        raise ValueError("above must be a sibling layer inside the destination group")
    return parent, above


def position(node):
    parent = node.parentNode()
    siblings = children(parent)
    index = siblings.index(node_id(node))
    return node_id(parent), siblings[index - 1] if index else None


def attach(parent, node, above):
    if not parent.addChildNode(node, above) or node.parentNode() != parent:
        raise ValueError("Krita could not insert the layer")


def subtree_edges(node):
    # KisImageLayerRemoveCommand detaches *every* descendant, including
    # transparency masks. Retain native wrappers, sibling order and UUIDs.
    edges = []
    def visit(parent):
        previous = None
        for child in parent.childNodes():
            edges.append((parent, child, previous))
            visit(child)
            previous = child
    visit(node)
    return edges


def restore_edges(edges):
    for parent, child, previous in edges:
        current_parent = child.parentNode()
        if current_parent is None:
            attach(parent, child, previous)
        elif current_parent != parent:
            raise ValueError("A retained descendant has an unexpected parent")


def restore_position(doc, node, old_position):
    parent_id, below_id = old_position
    parent = get_node(doc, parent_id)
    below = get_node(doc, below_id) if below_id else None
    if below and below.parentNode() != parent:
        raise ValueError("Original sibling is no longer in its group")
    if not below:
        others = [n for n in parent.childNodes() if n != node]
        if others:
            # Adding with a null anchor always appends at the top. Restoring
            # the bottom position requires briefly detaching its neighbour.
            from .layer_ops import check_clone_users
            writable(doc, others[0])
            check_clone_users(doc, [others[0]])
    moving_edges = subtree_edges(node)
    if node.parentNode():
        if not node.remove():
            raise ValueError("Could not detach the layer to restore its position")
    # addChildNode(..., None) appends at the top. To insert at the bottom,
    # place just above the lowest sibling and move that one back above us.
    siblings = parent.childNodes()
    if below or not siblings:
        attach(parent, node, below)
    else:
        lowest = siblings[0]
        lowest_edges = subtree_edges(lowest)
        attach(parent, node, lowest)
        if not lowest.remove():
            raise ValueError("Could not restore the original layer order")
        attach(parent, lowest, node)
        restore_edges(lowest_edges)
    restore_edges(moving_edges)


def mutation_done(doc):
    doc.refreshProjection()
    doc.waitForDone()
    doc.setModified(True)


def checked_bytes(node: Node, rect: QRect) -> bytes:
    area = rect.width() * rect.height()
    if area > MAX_PIXELS:
        raise ValueError("Layer exceeds the 20-megapixel limit for reversible paint operations")
    if rect.isEmpty():
        return b""
    raw = bytes(node.pixelData(*canvas_io.dims(rect)))
    if not raw or len(raw) % area:
        raise ValueError("Krita could not read the layer's pixels")
    return raw


def attributes(node):
    return (node.name(), node.visible(), node.opacity(), node.locked(), node.blendingMode(),
            node.inheritAlpha(), node.alphaLocked(), node.animated(), node.colorLabel(),
            node.colorModel(), node.colorDepth(), node.colorProfile(), tuple(children(node)),
            node.position().x(), node.position().y())


class Canvas:
    methods = REGION_METHODS.union(("get_document", "list_layers", "preview",
                         "draw_strokes", "fill_shape", "create_layer",
                         "update_layer", "undo_edit", "compare", "save_copy", "export_png",
                         "set_active_layer", "duplicate_layer", "delete_layer", "merge_down",
                         "get_layer_style", "update_layer_style",
                         "list_resources", "get_paint_state", "set_paint_state", "get_layer",
                         "apply_tool", "edit_selection_content", "transform_layer",
                         "resize_document", "apply_adjustment", "redo_edit"))

    def __init__(self) -> None:
        self._edits = EditHistory()

    # Retain the inspection interface used by native diagnostics.
    @property
    def _history(self) -> dict[str, Entry]:
        return self._edits.entries

    @property
    def _history_bytes(self) -> int:
        return self._edits.bytes_used

    @property
    def _undone(self) -> dict[str, list[str]]:
        return self._edits.undone

    def clear_history(self) -> None:
        self._edits.clear()

    def prune_history(self, live_documents: Collection[str]) -> None:
        self._edits.prune(live_documents)

    def _record(self, doc: Document, node: Node, undo: EditAction, size: int = 0, *,
                anchor: Node | None = None, allow_locked: bool = False,
                redo: EditAction | None = None, redo_anchor: Node | None = None) -> Receipt:
        return self._edits.record(document_id(doc), node_id(node), undo, size,
                                  anchor=node_id(anchor), allow_locked=allow_locked,
                                  redo=redo, redo_anchor=node_id(redo_anchor))

    def record_created(self, doc, node, native=None, *, allow_locked=False):
        from .layer_ops import check_clone_users, subtree_state
        # createNode may return a base-class wrapper even for a group.
        node = get_node(doc, node_id(node))
        fingerprint, size = subtree_state(doc, node)
        expected = (position(node), fingerprint)

        def undo(current_doc, current):
            if (position(current), subtree_state(current_doc, current)[0]) != expected:
                raise BridgeError("edit_conflict", "Layer changed after creation; its current work is preserved")
            check_clone_users(current_doc, [current])
            if native:
                try:
                    native[0](current_doc, current)
                    return
                except ValueError:
                    pass
            if not current.remove():
                raise ValueError("Could not remove the created layer")

        from .layer_ops import layer_order
        parent = node.parentNode()
        edges = subtree_edges(node)
        order = [key for key in layer_order(parent, doc) if key != node_id(node)]

        def redo(current_doc, current_parent):
            writable(current_doc, current_parent)
            if layer_order(current_parent, current_doc) != order or node.parentNode():
                raise BridgeError("edit_conflict", "The layer tree changed after undo")
            if native:
                try:
                    native[1](current_doc, current_parent)
                    return
                except ValueError:
                    pass
            restore_position(current_doc, node, expected[0])
            restore_edges(edges)

        return self._record(doc, node, undo, size, allow_locked=allow_locked, redo=redo, redo_anchor=parent)

    def _insert_new(self, doc, node, parent, above):
        from .native_history import native_edit
        native = native_edit(doc, lambda: attach(parent, node, above), optional=True)
        try:
            mutation_done(doc)
            return self.record_created(doc, node, native)
        except Exception:
            node.remove()
            mutation_done(doc)
            raise

    def add_image(self, doc, above_node, name, rect_tuple, packed_bgra):
        rect = canvas_io.crop_rect(doc, {"rect": list(rect_tuple)})
        if len(packed_bgra) != rect.width() * rect.height() * 4:
            raise ValueError("AI result does not match its output rectangle")
        parent, above = destination(doc, {"above": node_id(above_node)}, doc.rootNode())
        node = doc.createNode(name_arg(name), "paintlayer")
        # The generated bytes are straight alpha, in standard sRGB.
        profile = "sRGB-elle-V2-srgbtrc.icc"
        if (node.colorModel(), node.colorDepth(), node.colorProfile()) != ("RGBA", "U8", profile):
            if not node.setColorSpace("RGBA", "U8", profile):
                raise ValueError("Could not prepare the result layer in sRGB")
        if not node.setPixelData(QByteArray(packed_bgra), *canvas_io.dims(rect)):
            raise ValueError("Could not write the generated result")
        return self._insert_new(doc, node, parent, above)

    def call(self, method, params):
        if method not in self.methods:
            raise ValueError("Unknown canvas operation")
        if method == "list_resources":
            from .paint_state import list_resources
            return list_resources(params)
        doc = get_document(params, require_id=method in REQUIRES_DOCUMENT)
        doc.waitForDone()
        if method == "get_document":
            from .documents import file_revision
            result = document_info(doc)
            if params.get("include_file_revision"):
                result["file_revision"] = file_revision(doc.fileName())
            return result
        if method in ("get_paint_state", "set_paint_state"):
            from .paint_state import paint_state
            return paint_state(doc, method, params)
        if method == "resize_document":
            from .editing import resize_document
            return resize_document(self, doc, params)
        if method in ("get_layer_style", "update_layer_style"):
            from .layer_style import style_call
            return style_call(self, doc, method, params)
        if method == "list_layers":
            layers = []
            def visit(parent):
                for index, child in enumerate(parent.childNodes()):
                    layers.append(layer_info(child, parent, index))
                    visit(child)
            visit(doc.rootNode())
            return {"document": document_id(doc), "layers": layers}
        if method in REGION_METHODS:
            return region_call(self, doc, method, params)
        if method in ("preview", "export_png", "compare"):
            layer = get_node(doc, params["layer"]) if "layer" in params else None
            return canvas_io.preview_png(doc, layer, params, compare=method == "compare",
                                         optional=method != "export_png")
        if method == "save_copy":
            return canvas_io.save_copy(doc, params)
        if method == "create_layer":
            return self._create(doc, params)
        if method in ("undo_edit", "redo_edit"):
            return self._undo(doc, params["edit"], redoing=method == "redo_edit")
        node = get_node(doc, params["layer"])
        if method == "get_layer":
            from .native_layers import get_layer
            return get_layer(doc, node)
        if node == doc.rootNode():
            raise ValueError("Cannot edit the document root")
        if method == "apply_tool":
            from .native_tools import apply_tool
            return apply_tool(self, doc, node, params)
        if method in ("edit_selection_content", "transform_layer", "apply_adjustment"):
            from . import editing
            return getattr(editing, method)(self, doc, node, params)
        if method == "set_active_layer":
            doc.setActiveNode(node)
            if node_id(doc.activeNode()) != node_id(node):
                raise ValueError("Krita could not select the layer in this view")
            return {"document": document_id(doc), "layer": node_id(node)}
        if method in ("duplicate_layer", "delete_layer", "merge_down"):
            from . import layer_ops
            return getattr(layer_ops, method)(self, doc, node, params)
        if method == "update_layer":
            if "config" in params:
                from .native_layers import update_config
                return update_config(self, doc, node, params)
            return self._update(doc, node, params)
        writable(doc, node)
        if method == "fill_shape":
            perform, rect = canvas_paint.prepare_shape(doc, node, params)
            return self._paint(doc, node, perform, rect)
        if method == "draw_strokes":
            return self._paint(doc, node, lambda: canvas_paint.draw_strokes(doc, node, params))
        raise ValueError("Unknown drawing method")

    def _create(self, doc, params):
        kind = params.get("type", "paintlayer")
        if kind not in ("paintlayer", "grouplayer"):
            from .native_layers import create_layer
            return create_layer(self, doc, params)
        if {"initial", "generator", "adjustment", "config"} & params.keys():
            raise ValueError("Generator and mask fields require a matching layer type")
        parent, above = destination(doc, params, doc.rootNode())
        node = doc.createNode(name_arg(params["name"]), kind)
        if node is None:
            raise ValueError("Krita could not create the layer")
        return self._insert_new(doc, node, parent, above)

    def _undo(self, doc: Document, key: str, redoing: bool = False) -> dict[str, object]:
        def run(action: EditAction, anchor: str, allow_locked: bool) -> None:
            node = get_node(doc, anchor)
            # Redo validates its own destination, which may be the parent.
            if not redoing:
                writable(doc, node.parentNode() if allow_locked else node)
            action(doc, node)

        result = self._edits.step(document_id(doc), key, run, redoing=redoing)
        mutation_done(doc)
        return result

    def _update(self, doc, node, params):
        from .layer_ops import check_clone_users
        # Explicit lock changes may unlock the target; ancestor locks still apply.
        writable(doc, node.parentNode() if "locked" in params else node)
        properties = {
            "name": ("name", "setName"), "visible": ("visible", "setVisible"),
            "opacity": ("opacity", "setOpacity"), "locked": ("locked", "setLocked"),
            "blending_mode": ("blendingMode", "setBlendingMode"),
            "inherit_alpha": ("inheritAlpha", "setInheritAlpha"),
            "alpha_locked": ("alphaLocked", "setAlphaLocked"),
            "pass_through": ("passThroughMode", "setPassThroughMode"),
        }
        changes = {key: params[key] for key in properties if key in params}
        moved = "parent" in params or "above" in params
        if not changes and not moved:
            raise ValueError("Provide a layer property or destination")
        if "name" in changes:
            name_arg(changes["name"])
        for key in ("locked", "visible", "alpha_locked", "inherit_alpha", "pass_through"):
            if key in changes and type(changes[key]) is not bool:
                raise ValueError(key + " must be boolean")
        if "opacity" in changes and (type(changes["opacity"]) is not int or not 0 <= changes["opacity"] <= 255):
            raise ValueError("opacity must be an integer from 0 to 255")
        if "alpha_locked" in changes and node.type() != "paintlayer":
            raise ValueError("alpha_locked applies to paint layers")
        if "pass_through" in changes and not hasattr(node, "setPassThroughMode"):
            raise ValueError("pass_through applies to groups")
        if node.type().endswith("mask") and ("blending_mode" in changes or "inherit_alpha" in changes):
            raise ValueError("Blending mode and alpha inheritance apply to layers")
        if "blending_mode" in changes and changes["blending_mode"] not in (node.blendingMode(), *BLEND_MODES):
            raise ValueError("Unsupported blending_mode; see describe update_layer")
        old_position = position(node)
        if moved:
            if node.type() not in ("paintlayer", "grouplayer"):
                raise ValueError("Reparenting supports paint and group layers")
            parent, above = destination(doc, params, node.parentNode())
            if above == node:
                raise ValueError("A layer cannot be positioned above itself")
            ancestor = parent
            while ancestor:
                if ancestor == node:
                    raise ValueError("A group cannot contain itself")
                ancestor = ancestor.parentNode()
            moved = (parent != node.parentNode() or
                     (old_position[1] != node_id(above) if above else parent.childNodes()[-1] != node))

        def values(target):
            return {key: getattr(target, properties[key][0])() for key in changes}

        original = values(node)
        if not moved and original == changes:
            return {"document": document_id(doc), "layer": node_id(node), "changed": False}
        if node.locked() and params.get("locked") is not False:
            raise BridgeError("layer_locked", "Unlock the target before editing it")
        if moved:
            check_clone_users(doc, [node])
            moving_edges = subtree_edges(node)
            if old_position[1] is None and node.parentNode().childNodes()[1:]:
                neighbour = node.parentNode().childNodes()[1]
                writable(doc, neighbour)
                check_clone_users(doc, [neighbour])

        def assign(target, requested):
            for key, value in requested.items():
                getattr(target, properties[key][1])(value)

        move_history = None

        def revert(document, target):
            if moved:
                writable(document, get_node(document, old_position[0]))
                restored = False
                if move_history:
                    try:
                        move_history[0](document, target)
                        restored = True
                    except ValueError:
                        pass
                if not restored and position(target) != old_position:
                    restore_position(document, target, old_position)
            assign(target, original)

        try:
            if moved:
                from .native_history import native_edit

                def move_layer():
                    if not node.remove():
                        raise ValueError("Could not detach the layer")
                    attach(parent, node, above)
                    restore_edges(moving_edges)

                move_history = native_edit(doc, move_layer, optional=True, allow_multiple=True)
            assign(node, changes)
            mutation_done(doc)
            if values(node) != changes:
                raise ValueError("Krita did not apply one of the requested properties")
        except Exception:
            if moved and not node.parentNode():
                restore_position(doc, node, old_position)
            if moved:
                restore_edges(moving_edges)
            revert(doc, node)
            mutation_done(doc)
            raise
        expected_position = position(node)

        def undo(document, target):
            if (moved and position(target) != expected_position) or values(target) != changes:
                raise BridgeError("edit_conflict", "The edited layer properties changed after this edit")
            if moved:
                check_clone_users(document, [target])
            revert(document, target)

        def redo(document, target):
            writable(document, target.parentNode() if "locked" in changes else target)
            if values(target) != original or (moved and position(target) != old_position):
                raise BridgeError("edit_conflict", "The layer changed after undo")
            if moved:
                writable(document, get_node(document, expected_position[0]))
                check_clone_users(document, [target])
                restored = False
                if move_history:
                    try:
                        move_history[1](document, target)
                        restored = True
                    except ValueError:
                        pass
                if not restored:
                    restore_position(document, target, expected_position)
            assign(target, changes)

        return self._record(doc, node, undo, allow_locked=changes.get("locked") is True, redo=redo)

    def _paint(self, doc: Document, node: Node, perform: Callable[[], object],
               rect: QRect | None = None) -> dict[str, object]:
        if node.type() == "transparencymask":
            from .native_layers import edit_mask
            return edit_mask(self, doc, node, perform)
        from .paint_history import paint_edit
        return paint_edit(self, doc, node, perform, rect)
