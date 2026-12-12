"""Reversible structural operations on native Krita nodes, on the UI thread."""
from hashlib import sha256

from .canvas import (HISTORY_BYTES_LIMIT, attributes, attach, checked_bytes, children, get_node, mutation_done,
                     name_arg, node_id, position, restore_edges, restore_position,
                     subtree_edges, writable)
from .canvas_regions import _selection_rect
from .catalog import MAX_PIXELS
from .client import BridgeError
from .documents import document_id
from .native_history import native_edit


def walk(node):
    yield node
    for child in node.childNodes():
        yield from walk(child)


def check_clone_users(doc, nodes):
    ids = {node_id(child) for node in nodes for child in walk(node)}
    for user in walk(doc.rootNode()):
        if user.type() == "clonelayer":
            if node_id(user) in ids or not hasattr(user, "sourceNode") or node_id(user.sourceNode()) in ids:
                raise ValueError("A clone layer depends on the target; its source cannot be detached")


def _coverage_state(source, rect, remaining):
    """Hash single-channel coverage in strips without allocating a canvas-sized copy."""
    x, y, width, height = rect.getRect()
    size = width * height
    if size > remaining:
        raise ValueError("Layer tree exceeds the reversible history budget")
    digest = sha256()
    if not rect.isEmpty():
        strip = max(1, 1_048_576 // width)
        for offset in range(0, height, strip):
            rows = min(strip, height - offset)
            data = source.pixelData(x, y + offset, width, rows)
            if len(data) != width * rows:
                raise ValueError("Could not read the entire editable mask")
            digest.update(data)
    return (rect.getRect(), digest.digest()), size


def subtree_state(doc, node):
    """Fingerprint all editable data in the types whose copies can be undone."""
    records = []
    size = 0
    for child in walk(node):
        kind = child.type()
        if child.animated() or kind not in ("paintlayer", "grouplayer", "transparencymask",
                                            "filllayer", "filterlayer", "filtermask"):
            raise ValueError("The tree contains an unsupported or animated node")
        rect = child.bounds()
        pixels = None
        config = None
        if kind == "paintlayer":
            raw = checked_bytes(child, rect)
            pixels = sha256(raw).digest()
            size += len(raw)
            del raw
        elif kind == "transparencymask":
            selection = child.selection()
            rect = _selection_rect(selection)
            pixels, count = _coverage_state(selection, rect, HISTORY_BYTES_LIMIT - size)
            size += count
        elif kind in ("filllayer", "filterlayer", "filtermask"):
            # These nodes expose paintable coverage via pixelData, independently
            # of the generator/filter configuration. A filter mask's bounds can
            # be limited to the parent's current painted content.
            coverage = doc.bounds().united(rect)
            if kind == "filtermask":
                coverage = coverage.united(child.parentNode().bounds())
            pixels, count = _coverage_state(child, coverage, HISTORY_BYTES_LIMIT - size)
            size += count
            if kind == "filllayer":
                config = (child.generatorName(), sorted(child.filterConfig().properties().items()))
            else:
                filt = child.filter()
                if filt:
                    config = (filt.name(), sorted(filt.configuration().properties().items()))
        style = child.layerStyleToAsl().encode("utf-8")
        size += len(style)
        if config is not None:
            size += len(repr(config).encode("utf-8"))
        if size > HISTORY_BYTES_LIMIT:
            raise ValueError("Layer tree exceeds the reversible history budget")
        pass_through = child.passThroughMode() if hasattr(child, "passThroughMode") else None
        channels = tuple(ch.visible() for ch in child.channels()) if kind == "paintlayer" else ()
        records.append((node_id(child), kind, attributes(child), rect.getRect(),
                        pixels, sha256(style).digest(), pass_through, channels, config))
    return tuple(records), size


def detach(node):
    if not node.remove() or node.parentNode():
        raise ValueError("Krita could not detach the requested layer")


def layer_order(parent, doc):
    # Changing the document selection can replace its hidden global selection
    # mask with a fresh UUID. It is separate from the editable layer stack.
    return [node_id(n) for n in parent.childNodes()
            if parent != doc.rootNode() or n.type() != "selectionmask"]


def duplicate_layer(canvas, doc, source, params):
    parent = source.parentNode()
    writable(doc, parent)
    if source.type() not in ("paintlayer", "grouplayer"):
        raise ValueError("Duplicate a paint layer or a group, including its supported masks")
    label = name_arg(params["name"]) if "name" in params else None
    subtree_state(doc, source)
    duplicate = source.duplicate()
    if not duplicate:
        raise ValueError("Krita could not duplicate the layer")
    if label is not None:
        duplicate.setName(label)
    native = native_edit(doc, lambda: attach(parent, duplicate, source), optional=True)
    try:
        mutation_done(doc)
        return canvas.record_created(doc, duplicate, native, allow_locked=duplicate.locked())
    except Exception:
        detach(duplicate)
        mutation_done(doc)
        raise


def delete_layer(canvas, doc, target, params):
    writable(doc, target)
    if target.type() not in ("paintlayer", "grouplayer", "transparencymask", "filllayer",
                             "filterlayer", "filtermask"):
        raise ValueError("This node type cannot be reversibly removed")
    check_clone_users(doc, [target])
    if any(child.locked() for child in walk(target)):
        raise BridgeError("layer_locked", "The target contains a locked node")
    original, size = subtree_state(doc, target)
    parent = target.parentNode()
    edges = subtree_edges(target)
    old_pos = position(target)
    target_id = node_id(target)
    expected = [item for item in layer_order(parent, doc) if item != target_id]
    if parent == doc.rootNode() and not any(
            node_id(n) != target_id and not n.type().endswith("mask") for n in parent.childNodes()):
        raise ValueError("Keep at least one layer in the document")
    siblings = parent.childNodes()
    if not old_pos[1] and len(siblings) > 1:
        writable(doc, siblings[1])
        check_clone_users(doc, [siblings[1]])
    try:
        native = native_edit(doc, lambda: detach(target), optional=True)
        mutation_done(doc)
    except Exception:
        if not target.parentNode():
            restore_position(doc, target, old_pos)
            restore_edges(edges)
            mutation_done(doc)
        raise

    def undo(document, destination):
        if layer_order(destination, document) != expected or target.parentNode():
            raise BridgeError("edit_conflict", "The layer tree changed after deletion")
        if any(child.parentNode() for _, child, _ in edges):
            raise BridgeError("edit_conflict", "A removed descendant was reattached after deletion")
        if native:
            try:
                native[0](document, destination)
                return
            except ValueError:
                pass
        try:
            restore_position(document, target, old_pos)
            restore_edges(edges)
        except Exception:
            if target.parentNode():
                detach(target)
            raise

    def redo(document, current):
        writable(document, current)
        if position(current) != old_pos or subtree_state(document, current)[0] != original:
            raise BridgeError("edit_conflict", "The layer changed after undo")
        check_clone_users(document, [current])
        if native:
            try:
                native[1](document, current)
                return
            except ValueError:
                pass
        detach(current)

    return canvas._record(doc, target, undo, size, anchor=parent, redo=redo, redo_anchor=target)


def merge_down(canvas, doc, upper, params):
    lower = get_node(doc, params["expected_lower"])
    parent = upper.parentNode()
    before = children(parent)
    index = before.index(node_id(upper))
    if index == 0 or before[index - 1] != node_id(lower):
        raise ValueError("expected_lower must be the immediately adjacent sibling below the upper layer")
    size = 0
    input_stamps = []
    for node in (lower, upper):
        writable(doc, node)
        if (node.type() != "paintlayer" or node.animated() or node.childNodes()
                or not node.visible() or node.inheritAlpha() or node.layerStyleToAsl()
                or node.blendingMode() != "normal" or node.opacity() != 255):
            raise ValueError("Merge two adjacent visible static paint layers with normal blending, 100% layer opacity, and no masks or styles")
        stamp, count = subtree_state(doc, node)
        input_stamps.append(stamp)
        size += count
    if size > HISTORY_BYTES_LIMIT:
        raise ValueError("Layer pair exceeds the reversible history budget")
    # The merged layer must be readable for conflict detection before touching either input.
    combined = upper.bounds().united(lower.bounds())
    if combined.width() * combined.height() > MAX_PIXELS:
        raise ValueError("Merged bounds exceed the reversible history budget")
    check_clone_users(doc, (upper, lower))

    # Krita 5.3.4 can return None despite a successful merge. Identify its
    # result in the final tree, with both original Node wrappers held alive.
    native = native_edit(doc, upper.mergeDown, optional=True)
    doc.waitForDone()
    after = children(parent)
    new_ids = [key for key in after if key not in before]
    result = get_node(doc, new_ids[0]) if len(new_ids) == 1 else None

    def restore_inputs(merged):
        # Insert ABOVE the merged layer. Removing it last also restores a pair
        # at the bottom of a stack without relocating an unrelated sibling.
        inserted = []
        try:
            attach(parent, lower, merged)
            inserted.append(lower)
            attach(parent, upper, lower)
            inserted.append(upper)
            detach(merged)
        except Exception:
            for original in reversed(inserted):
                if original.parentNode():
                    detach(original)
            raise

    try:
        if not result or after != before[:index - 1] + new_ids + before[index + 1:]:
            raise ValueError("Krita did not produce the expected adjacent-layer merge")
        mutation_done(doc)
        stamp, result_size = subtree_state(doc, result)
        expected_order = layer_order(parent, doc)
    except Exception:
        if result and not lower.parentNode() and not upper.parentNode():
            restore_inputs(result)
            mutation_done(doc)
        raise

    def undo(document, merged):
        if (layer_order(parent, document) != expected_order or lower.parentNode()
                or upper.parentNode() or subtree_state(document, merged)[0] != stamp):
            raise BridgeError("edit_conflict", "The merged layer or its position changed after the merge")
        check_clone_users(document, [merged])
        if native:
            try:
                native[0](document, merged)
                return
            except ValueError:
                pass
        restore_inputs(merged)

    def redo(document, current):
        if (children(parent) != before or any(node.locked() for node in (upper, lower))
                or [subtree_state(document, node)[0] for node in (lower, upper)] != input_stamps):
            raise BridgeError("edit_conflict", "The restored layers changed after undo")
        writable(document, current)
        check_clone_users(document, (lower, upper))
        if native:
            try:
                native[1](document, current)
                return
            except ValueError:
                pass
        attach(parent, result, upper)
        detach(upper)
        detach(lower)

    result_edit = canvas._record(doc, result, undo, size + result_size,
                                 redo=redo, redo_anchor=parent)
    result_edit["merged_layers"] = [node_id(lower), node_id(upper)]
    return result_edit


def move_paint_layer(canvas, doc, node, dx, dy):
    writable(doc, node)
    if dx == dy == 0:
        return {"document": document_id(doc), "layer": node_id(node), "changed": False}
    origin = node.position()
    x, y = origin.x() + dx, origin.y() + dy
    rect = node.bounds()
    coordinates = (x, y, rect.left() + dx, rect.right() + dx, rect.top() + dy, rect.bottom() + dy)
    if not all(-2147483648 <= v <= 2147483647 for v in coordinates):
        raise ValueError("Destination is outside the supported coordinate range")
    original = subtree_state(doc, node)[0]
    try:
        node.move(x, y)
        mutation_done(doc)
        if (node.position().x(), node.position().y()) != (x, y):
            raise ValueError("Krita could not translate this layer")
        stamp, _ = subtree_state(doc, node)
    except Exception:
        node.move(origin.x(), origin.y())
        mutation_done(doc)
        raise

    def undo(document, current):
        if subtree_state(document, current)[0] != stamp:
            raise BridgeError("edit_conflict", "The translated layer changed after the edit")
        current.move(origin.x(), origin.y())

    def redo(document, current):
        writable(document, current)
        if subtree_state(document, current)[0] != original:
            raise BridgeError("edit_conflict", "The layer changed after undo")
        current.move(x, y)

    return canvas._record(doc, node, undo, redo=redo)
