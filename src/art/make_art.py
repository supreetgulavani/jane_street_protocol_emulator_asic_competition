"""Chip art for REFLEX: the word REFLEX in stencil letters on Metal4.

Writes reflex_art.gds (the drawing) and reflex_art.lef (an abstract with
no pins: a Metal4 obstruction over each half of the letters). The macro
sits in the empty strip right of the frame buffer SRAM (MACROS in
src/config.json). A pair of power stripes (VPWR at x 1671.5, VGND to
1679.22) runs down the middle of that strip, so every letter is split
into a left and a right half with the pair in the gap, as in a stencil.

The letters are 8 x 9 pixels of 8 um. Every pair of pixels that touch
only at a corner is refused below, since two Metal4 shapes meeting at a
corner are a spacing error (M4.b).

Run with the tt-venv Python (it has gdstk):

    ~/tt-venv/bin/python src/art/make_art.py

Author: Supreet Gulavani
"""

import os

import gdstk

HERE = os.path.dirname(os.path.abspath(__file__))

# Macro size and the placement it is drawn for (config.json MACROS):
# x 1634.40 to 1715.52, y 170.10 to 699.30 in the tile.
WIDTH, HEIGHT = 81.12, 529.20
STRIPES = (37.10, 44.82)       # the power stripe pair, in macro coordinates
OBS = ((0.0, 36.40), (45.60, WIDTH))   # Metal4 obstructions, clear of the pair

PX = 8.0                       # pixel size, um
X_LEFT, X_RIGHT = 2.10, 47.36  # first pixel of the left and right halves
GAP = 2                        # pixels between letters

METAL4 = (50, 0)
PR_BOUNDARY = (189, 4)

# 8 columns: 0-3 the left half, 4-7 the right half
GLYPHS = {
    "R": ["######..",
          "##...##.",
          "##....##",
          "##...##.",
          "######..",
          "##..##..",
          "##...##.",
          "##....##",
          "##....##"],
    "E": ["########",
          "##......",
          "##......",
          "##......",
          "######..",
          "##......",
          "##......",
          "##......",
          "########"],
    "F": ["########",
          "##......",
          "##......",
          "##......",
          "######..",
          "##......",
          "##......",
          "##......",
          "##......"],
    "L": ["##......",
          "##......",
          "##......",
          "##......",
          "##......",
          "##......",
          "##......",
          "##......",
          "########"],
    "X": ["##....##",
          "##....##",
          ".##..##.",
          "..####..",
          "...##...",
          "..####..",
          ".##..##.",
          "##....##",
          "##....##"],
}
WORD = "REFLEX"


def check_corners(g, name):
    """Refuse two pixels that meet only at a corner (inside one half)."""
    for r in range(len(g) - 1):
        for c in range(8):
            for dc in (-1, 1):
                c2 = c + dc
                if not 0 <= c2 < 8 or (c < 4) != (c2 < 4):
                    continue
                if g[r][c] == "#" and g[r + 1][c2] == "#" \
                        and g[r][c2] != "#" and g[r + 1][c] != "#":
                    raise SystemExit(f"{name}: pixels ({r},{c}) and ({r + 1},{c2}) "
                                     "touch only at a corner")


def pixel_x(c):
    return (X_LEFT + c * PX) if c < 4 else (X_RIGHT + (c - 4) * PX)


def main():
    rows = len(GLYPHS["R"])
    total = len(WORD) * rows + (len(WORD) - 1) * GAP
    y_top = HEIGHT - (HEIGHT - total * PX) / 2

    lib = gdstk.Library(unit=1e-6, precision=1e-9)   # Magic needs 1 nm database units
    cell = lib.new_cell("reflex_art")
    cell.add(gdstk.rectangle((0, 0), (WIDTH, HEIGHT),
                             layer=PR_BOUNDARY[0], datatype=PR_BOUNDARY[1]))
    for k, ch in enumerate(WORD):
        g = GLYPHS[ch]
        check_corners(g, ch)
        for r, line in enumerate(g):
            y1 = y_top - (k * (rows + GAP) + r) * PX
            # one rectangle per run of pixels within a half
            c = 0
            while c < 8:
                if line[c] != "#":
                    c += 1
                    continue
                c0 = c
                while c + 1 < 8 and line[c + 1] == "#" and (c + 1 < 4) == (c0 < 4):
                    c += 1
                x0, x1 = pixel_x(c0), pixel_x(c) + PX
                assert x1 <= OBS[0][1] or x0 >= OBS[1][0], "art over the stripes"
                cell.add(gdstk.rectangle((round(x0, 3), round(y1 - PX, 3)),
                                         (round(x1, 3), round(y1, 3)),
                                         layer=METAL4[0], datatype=METAL4[1]))
                c += 1
    lib.write_gds(os.path.join(HERE, "reflex_art.gds"))

    lef = [
        "VERSION 5.7 ;",
        "  NOWIREEXTENSIONATPIN ON ;",
        '  DIVIDERCHAR "/" ;',
        '  BUSBITCHARS "[]" ;',
        "MACRO reflex_art",
        "  CLASS BLOCK ;",
        "  FOREIGN reflex_art ;",
        "  ORIGIN 0.000 0.000 ;",
        f"  SIZE {WIDTH:.3f} BY {HEIGHT:.3f} ;",
        "  OBS",
        "      LAYER Metal4 ;",
    ]
    lef += [f"        RECT {x0:.3f} 0.000 {x1:.3f} {HEIGHT:.3f} ;" for x0, x1 in OBS]
    lef += ["  END", "END reflex_art", "END LIBRARY"]
    with open(os.path.join(HERE, "reflex_art.lef"), "w") as f:
        f.write("\n".join(lef) + "\n")
    print(f"reflex_art: {WIDTH} x {HEIGHT} um, letters {total * PX:.0f} um tall")


if __name__ == "__main__":
    main()
