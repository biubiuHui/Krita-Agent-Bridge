"""Use the packaged outline helper against a disposable native test view."""
import json
from pathlib import Path
import subprocess
import sys


def check_brush_outline(call, cli, session, options, work):
    from PIL import Image, ImageDraw

    doc = call("create_document", dict(name="Brush contour fixture", width=40, height=40))["document"]
    source = call("create_layer", dict(document=doc, name="Silhouette"))["layer"]
    image = Image.new("RGBA", (40, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((5, 5, 27, 27), fill=(60, 130, 90, 255))
    draw.rectangle((12, 12, 20, 20), fill=(0, 0, 0, 0))
    draw.rectangle((32, 31, 36, 35), fill=(60, 130, 90, 255))
    png = str(work / "outline-input.png")
    image.save(png)
    area = dict(document=doc, rect=[0, 0, 40, 40])
    call("write_region", dict(**area, layer=source, path=png))
    original = call("read_region", dict(**area, layer=source))["fingerprint"]
    brushes = call("list_resources", {"type": "brush", "search": "Basic-1"})["resources"]
    brush = next(item["id"] for item in brushes if item["name"] == "b) Basic-1")
    command = [sys.executable, str(Path(cli).with_name("brush_outline.py")), "--session", session,
               "--document", doc, "--source", source, "--brush", brush,
               "--size", "2", "--color", "#3872af"]

    def helper(*arguments, success=True):
        ran = subprocess.run(command + list(arguments), capture_output=True, text=True, timeout=60, **options)
        assert (ran.returncode == 0) == success, ran.stdout + ran.stderr
        return json.loads(ran.stdout)

    first = helper("--new-layer", "Outline")
    assert first["outline_count"] == 3 and not first["clipped_to_canvas"]
    with Image.open(call("read_region", dict(**area, layer=first["layer"]))["path"]) as result:
        assert result.getpixel((5, 15))[3] > 0     # whole object
        assert result.getpixel((12, 16))[3] > 0    # central hole
        assert result.getpixel((32, 33))[3] > 0    # disconnected island
        assert result.getpixel((16, 16))[3] == 0 and result.getpixel((8, 16))[3] == 0
    assert not helper("--new-layer", "Outline", success=False)["ok"]
    second = helper("--replace-layer", first["layer"])

    def layers():
        return {n["layer"]: n for n in call("list_layers", {"document": doc})["layers"]}

    assert not layers()[first["layer"]]["visible"] and layers()[second["layer"]]["visible"]
    assert original == call("read_region", dict(**area, layer=source))["fingerprint"]
    for edit in reversed(second["edits"]):
        call("undo_edit", dict(document=doc, edit=edit))
    assert layers()[first["layer"]]["visible"] and second["layer"] not in layers()
    print("PASS: packaged brush contour, holes, islands, duplicate protection, replacement and undo")
