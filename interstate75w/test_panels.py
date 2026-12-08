"""
2x2 64x64 (128x128) HUB75 Panel Calibration Script for Pimoroni Interstate 75 W (RP2350).

Run this directly from Thonny BEFORE uploading main.py to verify:
  - All 4 panels light up cleanly
  - Quadrant positions match: 1=Top-Left (Red), 2=Top-Right (Green),
    3=Bottom-Left (Blue), 4=Bottom-Right (Gold)
  - Colors are accurate (Red/Green/Blue aren't swapped)
  - Arrows point UP on all four panels

If colors are swapped or rows look scrambled, edit PANEL_TYPE / STB_INVERT / COLOR_ORDER
in config.py (or directly below) and re-run this test.
"""

import time
import interstate75
from interstate75 import Interstate75, DISPLAY_INTERSTATE75_128X128

# Optional: pull hardware tweaks from config.py if already present on the board
PANEL_TYPE = None
STB_INVERT = None
COLOR_ORDER = None
try:
    import config

    PANEL_TYPE = getattr(config, "PANEL_TYPE", None)
    STB_INVERT = getattr(config, "STB_INVERT", None)
    COLOR_ORDER = getattr(config, "COLOR_ORDER", None)
except ImportError:
    pass


def build_i75():
    kwargs = {"display": DISPLAY_INTERSTATE75_128X128}
    if PANEL_TYPE:
        val = getattr(Interstate75, "PANEL_" + PANEL_TYPE, getattr(interstate75, "PANEL_" + PANEL_TYPE, None))
        if val is not None:
            kwargs["panel_type"] = val
    if STB_INVERT is not None:
        kwargs["stb_invert"] = STB_INVERT
    if COLOR_ORDER:
        val = getattr(
            Interstate75,
            "COLOR_ORDER_" + COLOR_ORDER,
            getattr(interstate75, "COLOR_ORDER_" + COLOR_ORDER, None),
        )
        if val is not None:
            kwargs["color_order"] = val
    return Interstate75(**kwargs)


i75 = build_i75()
display = i75.display
display.set_font("bitmap8")
w, h = display.get_bounds()
print("Initialized display:", w, "x", h)

BLACK = display.create_pen(0, 0, 0)
WHITE = display.create_pen(180, 180, 180)
RED = display.create_pen(160, 20, 20)
GREEN = display.create_pen(20, 150, 30)
BLUE = display.create_pen(20, 50, 170)
GOLD = display.create_pen(160, 120, 15)


def draw_quadrant(x0, y0, fill_pen, label):
    # Colored background box with 2px dark margin
    display.set_pen(fill_pen)
    display.rectangle(x0 + 2, y0 + 2, 60, 60)

    # White border on outer edge of this 64x64 panel
    display.set_pen(WHITE)
    display.line(x0, y0, x0 + 63, y0)
    display.line(x0, y0 + 63, x0 + 63, y0 + 63)
    display.line(x0, y0, x0, y0 + 63)
    display.line(x0 + 63, y0, x0 + 63, y0 + 63)

    # Upward arrow in upper half so upside-down panels are obvious
    cx = x0 + 32
    display.line(cx, y0 + 10, cx, y0 + 26)
    display.line(cx - 1, y0 + 11, cx - 1, y0 + 26)
    display.line(cx + 1, y0 + 11, cx + 1, y0 + 26)
    display.line(cx, y0 + 10, cx - 7, y0 + 17)
    display.line(cx, y0 + 10, cx + 7, y0 + 17)

    # Label in lower half
    display.text(label, x0 + 12, y0 + 36, scale=2)


display.set_pen(BLACK)
display.clear()

draw_quadrant(0, 0, RED, "1 TL")
draw_quadrant(64, 0, GREEN, "2 TR")
draw_quadrant(0, 64, BLUE, "3 BL")
draw_quadrant(64, 64, GOLD, "4 BR")

i75.update()
print("Calibration pattern displayed!")
print("Check: 1=Red(TL), 2=Green(TR), 3=Blue(BL), 4=Gold(BR), all arrows pointing UP.")

while True:
    time.sleep(1)
