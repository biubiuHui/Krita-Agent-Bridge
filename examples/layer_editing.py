"""Duplicate a fish, move the copy and undo and redo its color adjustment."""
from _bridge import run


def draw(art):
    art.create("Reef twins", 760, 360)
    art.layer("Water")
    art.rect("#102D46", 0, 0, 760, 360)
    for x in (50, 390):
        art.ellipse("#1F5062", x, 20, 320, 320)
        art.ellipse("#326773", x + 214, 67, 26, 26)
        art.ellipse("#62939A", x + 249, 46, 12, 12)

    original = art.layer("Coral fish")
    art.polygon("#F8704F", [(162, 182), (87, 123), (99, 181), (87, 242)])
    art.polygon("#F8704F", [(166, 158), (163, 80), (233, 117), (256, 169)])
    art.ellipse("#FFAF4F", 128, 121, 201, 124)
    art.polygon("#F8704F", [(198, 183), (160, 211), (197, 213), (226, 193)])
    art.ellipse("#FFF2CC", 265, 150, 31, 31)
    art.ellipse("#122B45", 277, 157, 16, 16)

    twin = art.edit("duplicate_layer", layer=original, name="Lagoon fish")["layer"]
    art.edit("transform_layer", layer=twin, operation="translate", dx=340, dy=0)
    change = art.edit("apply_adjustment", layer=twin, adjustment="hsv", config={"hue_deg": 140})
    if not change["changed"]:
        raise RuntimeError("The color adjustment did not change the copy")
    # Both operations refer to the very same edit on this new document.
    art.edit("undo_edit", edit=change["edit"])
    art.edit("redo_edit", edit=change["edit"])


if __name__ == "__main__":
    run(draw, __doc__)
