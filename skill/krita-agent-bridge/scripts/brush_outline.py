"""Trace one paint layer's alpha contour with an installed native Krita brush."""
import argparse
import json
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import UUID, uuid4, uuid5

import client


MAX_POINTS = 8192  # draw_strokes holds each continuous path in one request.


def simplify(loop, tolerance=.18):
    """Simplify a closed polyline with a subpixel geometric error bound."""
    def arc(points):
        keep = {0, len(points) - 1}
        stack = [(0, len(points) - 1)]
        while stack:
            left, right = stack.pop()
            x, y = points[left]
            end_x, end_y = points[right]
            dx, dy = end_x - x, end_y - y
            length = dx * dx + dy * dy
            worst, split = tolerance ** 2, None
            for index in range(left + 1, right):
                px, py = points[index][0] - x, points[index][1] - y
                t = min(1., max(0., (px * dx + py * dy) / length)) if length else 0.
                error = (px - t * dx) ** 2 + (py - t * dy) ** 2
                if error > worst:
                    worst, split = error, index
            if split is not None:
                keep.add(split)
                stack.extend(((left, split), (split, right)))
        return [points[i] for i in sorted(keep)]

    x, y = loop[0]
    far = max(range(1, len(loop) - 1), key=lambda i: (loop[i][0] - x)**2 + (loop[i][1] - y)**2)
    simple = arc(loop[:far + 1])[:-1] + arc(loop[far:])
    return simple if len(simple) >= 4 else loop


def contours(alpha, origin, canvas_size, threshold=128):
    """March between alpha samples at pixel centers. Retain islands and holes."""
    from PIL import ImageOps
    if not 1 <= threshold <= 255:
        raise ValueError("threshold must be between 1 and 255")
    # Half-integer levels avoid ambiguous crossings exactly at a pixel center.
    level = threshold - .5
    pad = ImageOps.expand(alpha, border=1, fill=0)
    data = pad.tobytes()
    stride = pad.width
    links = {}
    for row in range(pad.height - 1):
        top = data[row * stride:(row + 1) * stride]
        bottom = data[(row + 1) * stride:(row + 2) * stride]
        y = origin[1] + row - .5
        for col in range(stride - 1):
            a, b, c, d = top[col], top[col + 1], bottom[col + 1], bottom[col]
            if (a >= threshold) == (b >= threshold) == (c >= threshold) == (d >= threshold):
                continue
            x = origin[0] + col - .5
            edges = []
            if (a >= threshold) != (b >= threshold):
                edges.append((x + (level-a)/(b-a), y))
            if (b >= threshold) != (c >= threshold):
                edges.append((x + 1, y + (level-b)/(c-b)))
            if (d >= threshold) != (c >= threshold):
                edges.append((x + (level-d)/(c-d), y + 1))
            if (a >= threshold) != (d >= threshold):
                edges.append((x, y + (level-a)/(d-a)))
            if len(edges) == 4:
                # Bilinear saddle. At equality keep diagonally touching opaque
                # pixels disconnected so a one-pixel gap stays a gap.
                determinant = (a-level)*(c-level) - (b-level)*(d-level)
                if determinant < 0 or (determinant == 0 and a >= threshold):
                    edges = edges[1:] + edges[:1]
            for first, second in zip(edges[::2], edges[1::2]):
                links.setdefault(first, []).append(second)
                links.setdefault(second, []).append(first)
        if len(links) > 1_000_000:
            raise ValueError("Contour exceeds one million crossings; isolate a smaller object or clean its alpha")

    result, clipped = [], False
    while links:
        first = point = next(iter(links))
        previous = None
        loop = []
        while point in links:
            loop.append(point)
            a, b = links.pop(point)
            previous, point = point, b if a == previous else a
        if point != first:
            raise ValueError("Could not trace a closed contour")
        loop.append(first)
        path = []
        for x, y in simplify(loop):
            # The bridge accepts brush centers through the last pixel address.
            px = max(0., min(x, canvas_size[0] - 1.))
            py = max(0., min(y, canvas_size[1] - 1.))
            clipped |= px != x or py != y
            path.append([round(px, 4), round(py, 4)])
        result.append(path)
    return result, clipped


def batches(strokes):
    result, batch, count = [], [], 0
    for stroke in strokes:
        if len(stroke) > MAX_POINTS:
            raise ValueError("One contour exceeds Krita's 8192-point request. Isolate a simpler silhouette.")
        if count + len(stroke) > MAX_POINTS:
            result.append(batch)
            batch, count = [], 0
        batch.append(stroke)
        count += len(stroke)
    if batch:
        result.append(batch)
    if not result:
        raise ValueError("No pixels reach the selected alpha threshold")
    if len(result) > 29:
        raise ValueError("Too many separate paths to fit the bridge's undo history")
    return result


class Rejected(ValueError):
    """The bridge has returned a definitive refusal."""


def rpc(session, method, params, request_id=None):
    response = client.call(method, params, request_id or str(uuid4()), 60, session)
    if not response["ok"]:
        raise Rejected(response["error"]["message"])
    return response["result"]


def check_layers(plan, rows, before_create=False):
    source = rows.get(plan["source"])
    if not source or source["parent"] != plan["parent"] or source["visible"] != plan["source_visible"]:
        raise Rejected("Source layer disappeared, moved, or changed visibility since tracing")
    if any(item["parent"] == source["layer"] for item in rows.values()):
        raise Rejected("Source has child masks; use a separate paint layer with the intended silhouette applied")
    if plan["replace"]:
        old = rows.get(plan["replace"])
        if (not old or old["layer"] == source["layer"] or old["parent"] != plan["parent"]
                or old["animated"] or old["type"] != "paintlayer" or old["locked"]
                or any(item["parent"] == old["layer"] for item in rows.values())):
            raise Rejected("Replacement requires a separate unlocked static outline layer in the source group")
        if old["name"] != plan["name"] or old["visible"] != plan["visible"]:
            raise Rejected("The previous outline was renamed or changed visibility since tracing")
    elif before_create and any(item["parent"] == plan["parent"] and item["name"] == plan["name"]
                               for item in rows.values()):
        raise Rejected("That name already exists in the group. Choose a new name or pass --replace-layer with its outline UUID.")


def plan_outline(args):
    from PIL import Image
    session, doc = args.session, args.document
    def read(method, **fields):
        return rpc(session, method, dict(document=doc, **fields))

    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", args.color):
        raise ValueError("color must be #RRGGBB")
    if not 0.01 <= args.size <= 1000 or not 0 < args.opacity <= 1:
        raise ValueError("size must be 0.01..1000 and opacity must be greater than 0 and at most 1")
    brushes = rpc(session, "list_resources", {"type": "brush", "search": args.brush})["resources"]
    if not any(item["id"] == args.brush for item in brushes):
        raise ValueError("Unknown brush resource ID; use list_resources")
    info = read("get_document")
    if not info.get("active"):
        raise ValueError("Activate the source document before using its native brush")
    if read("get_selection").get("bounds"):
        raise ValueError("A selection would clip the outline. Deselect it before tracing the complete layer.")
    rows = {item["layer"]: item for item in read("list_layers")["layers"]}
    source = rows.get(args.source)
    if source is None:
        raise ValueError("Source layer is missing from this document")
    anchor = rows.get(args.replace_layer) if args.replace_layer else source
    if anchor is None:
        raise ValueError("The previous outline is missing from this document")
    target = dict(source=args.source, parent=source["parent"], source_visible=source["visible"],
                  above=anchor["layer"], name=anchor["name"] if args.replace_layer else args.new_layer,
                  visible=anchor["visible"], replace=args.replace_layer)
    check_layers(target, rows, before_create=True)
    rect = source["bounds"]
    x, y, w, h = rect
    dimensions = (info["width"], info["height"])
    if not w or not h:
        raise ValueError("Source layer is empty")
    if x < 0 or y < 0 or x + w > dimensions[0] or y + h > dimensions[1]:
        raise ValueError("Source extends off canvas; the bridge cannot read its complete outline")
    with TemporaryDirectory(prefix="krita-outline-alpha-") as tmp:
        snapshot = read("read_region", layer=args.source, source="pixels", rect=rect,
                        path=str(Path(tmp) / "source.png"))
        with Image.open(snapshot["path"]) as image:
            loops, clipped = contours(image.getchannel("A"), (x, y), dimensions, args.threshold)
    return dict(kind="brush-outline-v1", id=str(uuid4()), session=session, document=doc, **target, rect=rect,
                fingerprint=snapshot["fingerprint"], paths=batches(loops),
                brush=args.brush, size=args.size, color=args.color, opacity=args.opacity,
                outline_count=len(loops), clipped_to_canvas=clipped)


def execute(plan, journal):
    doc, session = plan["document"], plan["session"]
    run_id = UUID(plan["id"])
    edits = []
    validated = False
    mailbox = client.data_home() / "sessions" / client.uuid_text(session)
    def layer_rows():
        return {row["layer"]: row for row in rpc(session, "list_layers", {"document": doc})["layers"]}

    def validate_source():
        rows = layer_rows()
        check_layers(plan, rows)
        if rows[plan["source"]]["bounds"] != plan["rect"]:
            raise Rejected("Source extent changed since tracing")
        with TemporaryDirectory(prefix="krita-outline-check-") as tmp:
            current = rpc(session, "read_region", dict(document=doc, layer=plan["source"], source="pixels",
                          rect=plan["rect"], path=str(Path(tmp) / "check.png")))
        if current["fingerprint"] != plan["fingerprint"]:
            raise Rejected("Source changed since tracing; start a fresh outline")
        if rpc(session, "get_selection", {"document": doc}).get("bounds"):
            raise Rejected("A selection would clip the traced paths")

    def write(step, method, **fields):
        nonlocal validated
        key = str(uuid5(run_id, step))
        filename = key + ".json"
        # Retrieve completed/pending receipts first. This also recovers edit
        # IDs for rollback if the source changed during an interruption.
        if not any((mailbox / part / filename).is_file() for part in ("inbox", "receipts")):
            if not validated:
                validate_source()
                validated = True
            # A replay may already have hidden the old layer. Inspect state only
            # before issuing a new mutation, not when collecting its receipt.
            if step in ("create", "hide-old", "hide-new"):
                rows = layer_rows()
                check_layers(plan, rows, before_create=step == "create")
                if step != "create" and (layer not in rows or rows[layer]["parent"] != plan["parent"]
                                          or not rows[layer]["visible"]):
                    raise Rejected("The newly painted outline moved or changed visibility")
        result = rpc(session, method, dict(document=doc, **fields), key)
        if result.get("changed") is not False:
            edits.append(result["edit"])
        return result["layer"]

    def rollback():
        remaining = list(plan["rollback_edits"])
        for edit in reversed(plan["rollback_edits"]):
            try:
                rpc(session, "undo_edit", dict(document=doc, edit=edit), str(uuid5(run_id, "undo-" + edit)))
                remaining.pop()
            except (ValueError, OSError, client.BridgeError) as undo_error:
                return dict(ok=False, error=plan["failure"], rollback_error=str(undo_error),
                            edits=remaining, journal=str(journal))
        journal.unlink(missing_ok=True)
        return dict(ok=False, error=plan["failure"], edits=[])

    if "rollback_edits" in plan:
        return rollback()
    try:
        layer = write("create", "create_layer", name=plan["name"], parent=plan["parent"], above=plan["above"])
        for index, paths in enumerate(plan["paths"]):
            write(f"draw-{index}", "draw_strokes", layer=layer, brush=plan["brush"],
                  size=plan["size"], color=plan["color"], opacity=plan["opacity"], strokes=paths)
        nodes = rpc(session, "list_layers", {"document": doc})["layers"]
        drawn = next((item for item in nodes if item["layer"] == layer), None)
        if not drawn or not all(drawn["bounds"][2:]):
            raise Rejected("The brush produced no visible pixels on the new outline layer")
        if not plan["visible"]:
            write("hide-new", "update_layer", layer=layer, visible=False)
        if plan["replace"] and plan["visible"]:
            write("hide-old", "update_layer", layer=plan["replace"], visible=False)
    except Rejected as error:
        plan.update(failure=str(error), rollback_edits=edits)
        client.atomic_json(journal, plan)
        return rollback()
    except (ValueError, OSError, client.BridgeError) as error:
        # A timeout can occur after the edit is applied. Replay the original
        # frozen paths with identical request IDs, never a second set of strokes.
        return dict(ok=False, error=str(error), edits=edits, journal=str(journal))
    journal.unlink(missing_ok=True)
    return dict(ok=True, document=doc, layer=layer, source=plan["source"], edits=edits,
                outline_count=plan["outline_count"], clipped_to_canvas=plan["clipped_to_canvas"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", type=Path, help="finish a saved request in its original Krita session")
    parser.add_argument("--session", help="bridge session UUID")
    parser.add_argument("--document", help="active document ID")
    parser.add_argument("--source", help="source static sRGB RGBA/U8 paint layer UUID")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--new-layer", help="create a named outline layer above the source")
    target.add_argument("--replace-layer", help="create a new outline above this sibling UUID and hide the old one")
    parser.add_argument("--brush", help="brush resource ID from list_resources; uses full pressure")
    parser.add_argument("--size", type=float, help="native brush size in canvas pixels")
    parser.add_argument("--color", help="brush foreground color #RRGGBB")
    parser.add_argument("--opacity", type=float, default=1.)
    parser.add_argument("--threshold", type=int, default=128, help="minimum included alpha (1..255)")
    args = parser.parse_args()
    try:
        if args.resume:
            journal = args.resume.resolve()
            plan = json.loads(journal.read_text(encoding="utf-8"))
            if not isinstance(plan, dict) or plan.get("kind") != "brush-outline-v1":
                raise ValueError("Expected a recovery journal produced by brush_outline.py")
        else:
            if not all((args.session, args.document, args.source, args.brush, args.size, args.color,
                        args.new_layer or args.replace_layer)):
                parser.error("provide session, document, source, destination, brush, size and color")
            plan = plan_outline(args)
            with NamedTemporaryFile(mode="w", encoding="utf-8", prefix="krita-outline-", suffix=".json", delete=False) as stream:
                json.dump(plan, stream, ensure_ascii=False, separators=(",", ":"))
                journal = Path(stream.name)
            print(f"Recovery journal: {journal}", file=sys.stderr, flush=True)
        result = execute(plan, journal)
    except (client.BridgeError, OSError, ValueError, KeyError, ImportError) as error:
        result = dict(ok=False, error=str(error))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
