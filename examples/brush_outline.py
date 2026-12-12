"""Draw a mushroom sticker, then trace its alpha with the Skill's native brush helper."""
import json
import subprocess
import sys

from _bridge import run


def draw(art):
    try:
        import PIL  # noqa: F401  Check the outline helper's dependency before opening a canvas.
    except ImportError as exc:
        raise RuntimeError("This example needs Pillow. Install it with python -m pip install Pillow") from exc
    helper = art.client.with_name("brush_outline.py")
    if not helper.is_file():
        raise RuntimeError(f"Cannot find the Skill outline script next to client.py: {helper}")
    resources = art.request("list_resources", type="brush", search="Basic-1")["resources"]
    brush = next((r["id"] for r in resources if r["name"] == "b) Basic-1"), None)
    if not brush:
        raise RuntimeError("Enable Krita's b) Basic-1 preset to draw the outline")

    art.create("Forest sticker", 480, 456)
    source = art.layer("Mushroom")
    ivory, ink = "#FFF2CC", "#312840"
    art.ellipse(ivory, 151, 164, 178, 235)
    art.ellipse("#C84645", 48, 55, 384, 216)
    art.ellipse("#F7694D", 63, 55, 354, 183)
    for x, y, size in [(112, 136, 37), (190, 93, 54), (295, 139, 46), (226, 187, 27)]:
        art.ellipse(ivory, x, y, size, size)
    for x in (194, 272):
        art.ellipse(ink, x, 292, 14, 21)
    for x in (175, 276):
        art.ellipse("#F5A18D", x, 317, 29, 16)
    art.polygon(ink, [(225, 318), (240, 324), (255, 318), (249, 330), (240, 333), (231, 330)])

    # Only analysis of the silhouette uses Pillow. The Skill asks Krita to paint the path.
    command = [sys.executable, str(helper), "--session", art.session, "--document", art.document,
               "--source", source, "--new-layer", "Ink", "--brush", brush, "--size", "10", "--color", ink]
    process = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if process.returncode:
        raise RuntimeError(process.stdout + process.stderr)
    if not json.loads(process.stdout)["ok"]:
        raise RuntimeError(process.stdout)


if __name__ == "__main__":
    run(draw, __doc__)
