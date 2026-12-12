"""Draw Sunset Passage, a layered mountain lake poster, with native Krita shapes."""
from _bridge import run


def pine(x, base, height):
    """Walk down the right edge of the tree, then mirror it to make the left edge."""
    edge = []
    for tier in range(1, 8):
        y = base - height + height * tier / 7
        width = height * (tier + 1) / 43
        edge.extend([(x + width, y), (x + width * .39, y - height * .036)])
    return [(x, base - height), *edge, *((2 * x - px, py) for px, py in reversed(edge))]


def draw(art):
    art.create("Sunset Passage", 1000, 600)
    # The close stops at the horizon keep sky and water in one editable gradient.
    colors = [(0, "#C7506B"), (.22, "#FA805B"), (.45, "#FFBC68"), (.60, "#FFE8A5"),
              (.601, "#F99064"), (.69, "#6597A1"), (.82, "#247288"), (1, "#123B58")]
    art.layer("Sky and water", type="filllayer", generator="gradient",
              config={"start": [0, 0], "end": [0, 600],
                      "stops": [dict(position=t, color=c) for t, c in colors]})

    art.layer("Evening light")
    art.ellipse("#FFE9A6", 185, 50, 340, 340, .18)
    art.ellipse("#FFF2BC", 223, 88, 264, 264)
    art.polygon("#FFBC79", [(20, 158), (135, 149), (165, 143), (212, 147), (303, 158)])
    art.polygon("#FFE4A2", [(405, 202), (523, 191), (551, 194), (587, 202)])
    for x, y, w in [(479, 95, 38), (518, 117, 26), (558, 75, 18)]:
        art.polygon("#493558", [(x-w, y), (x-8, y+4), (x, y+9), (x+6, y+3),
                                (x+w, y-6), (x+10, y+7), (x, y+16), (x-11, y+8)])

    art.layer("Alpenglow")
    art.polygon("#E27460", [(0, 234), (143, 192), (211, 243), (249, 224), (338, 309),
                            (399, 271), (429, 282), (554, 206), (660, 302), (999, 305), (999, 360), (0, 360)])
    art.polygon("#AD4B5A", [(265, 360), (480, 279), (532, 233), (562, 242), (616, 187),
                            (643, 198), (740, 83), (828, 185), (865, 171), (999, 270), (999, 360)])
    art.polygon("#673F62", [(740, 83), (828, 185), (865, 171), (999, 270), (999, 360),
                            (483, 360), (672, 254), (646, 247), (723, 180), (702, 185)])
    art.polygon("#FFDA92", [(642, 199), (740, 83), (780, 130), (747, 114), (725, 163),
                            (721, 140), (689, 184), (698, 154)])
    art.polygon("#EE8866", [(476, 281), (532, 233), (562, 242), (616, 187), (590, 234),
                            (553, 269), (561, 252), (512, 272), (532, 248)])
    art.polygon("#704462", [(0, 186), (93, 242), (146, 251), (193, 291), (246, 295),
                            (377, 360), (0, 360)])

    art.layer("Headlands")
    art.polygon("#374364", [(999, 200), (887, 238), (823, 286), (743, 277), (676, 320),
                            (610, 327), (513, 363), (999, 363)])
    art.polygon("#213D58", [(0, 273), (153, 303), (169, 329), (248, 334), (314, 366), (0, 366)])
    art.polygon("#193650", [(999, 287), (895, 308), (831, 347), (781, 357), (703, 382), (999, 382)])

    # Tapered glints under the sun, progressively wider apart in the foreground.
    art.layer("Reflections")
    for x, y, w in [(309, 363, 174), (272, 369, 116), (339, 376, 117), (254, 386, 108),
                    (378, 391, 42), (317, 401, 95), (289, 415, 57), (335, 427, 85), (312, 444, 27),
                    (355, 459, 45), (331, 486, 31), (383, 511, 14)]:
        art.polygon("#FFDC91", [(x, y), (x + w, y), (x + w * .87, y + 4), (x + w * .23, y + 4)])
    for x, y, w in [(126, 411, 79), (477, 393, 98), (685, 423, 142), (434, 475, 85), (678, 508, 66)]:
        art.rect("#89B4B0", x, y, w, 2)

    art.layer("Last ferry")
    art.polygon("#16415B", [(514, 483), (674, 483), (645, 490), (592, 494)])
    art.polygon("#132B48", [(521, 462), (680, 462), (656, 479), (545, 479)])
    art.rect("#182C49", 610, 305, 4, 158)
    art.polygon("#FFF3C8", [(603, 313), (603, 452), (526, 452), (559, 410)])
    art.polygon("#FFC67C", [(620, 341), (624, 452), (670, 452), (656, 407)])
    art.polygon("#E84D43", [(613, 305), (613, 321), (568, 311)])

    art.layer("Near shore")
    ink = "#102641"
    art.polygon(ink, [(0, 402), (135, 453), (167, 503), (292, 542), (327, 568),
                      (485, 599), (0, 599)])
    art.polygon(ink, [(999, 414), (893, 466), (866, 507), (789, 523), (726, 565),
                      (612, 599), (999, 599)])
    for tree in [(80, 469, 360), (159, 507, 228), (207, 532, 116), (279, 559, 76),
                 (939, 453, 201), (882, 506, 141), (830, 526, 88)]:
        art.polygon(ink, pine(*tree))

    # An unprinted paper margin frames the artwork.
    for rect in [(0, 0, 1000, 14), (0, 586, 1000, 14), (0, 0, 14, 600), (986, 0, 14, 600)]:
        art.rect("#FFF0D1", *rect)


if __name__ == "__main__":
    run(draw, __doc__)
