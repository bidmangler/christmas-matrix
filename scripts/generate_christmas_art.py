#!/usr/bin/env python3
"""
Christmas 128x128 Pixel Art Generator for Pimoroni Interstate 75 W (2x2 64x64 HUB75).

Supports three generation modes:
  1. Gemini API (when GEMINI_API_KEY is set)
  2. OpenAI API (when OPENAI_API_KEY is set)
  3. Built-in procedural 128x128 pixel-art engine (zero dependencies, automatic fallback)

Outputs into the target site directory (default: ./site):
  - latest.png        : 128x128 full-brightness RGB PNG for web preview
  - matrix.png        : 128x128 LED-matrix-tuned RGB PNG (brightness/gamma adjusted)
  - meta.json         : metadata & rolling history (checked by the i75w before downloading)
  - history/<id>.png  : rolling archive of the last 24 generated frames
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import io
import json
import math
import os
import random
import struct
import sys
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from typing import Callable, Optional

WIDTH = 128
HEIGHT = 128
MAX_HISTORY = 24

# Bayer 4x4 threshold matrix normalized 0..15 for crisp pixel-art dithering
BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def clamp(v: float, lo: int = 0, hi: int = 255) -> int:
    if v < lo:
        return lo
    if v > hi:
        return hi
    return int(round(v))


def lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        clamp(c1[0] + (c2[0] - c1[0]) * t),
        clamp(c1[1] + (c2[1] - c1[1]) * t),
        clamp(c1[2] + (c2[2] - c1[2]) * t),
    )


class PixelCanvas:
    """Lightweight 128x128 RGB pixel-art canvas with zero external dependencies."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT, bg: tuple[int, int, int] = (0, 0, 0)):
        self.width = width
        self.height = height
        self.buf = bytearray(width * height * 3)
        if bg != (0, 0, 0):
            self.fill(bg)

    def fill(self, color: tuple[int, int, int]) -> None:
        r, g, b = color
        row = bytes((r, g, b)) * self.width
        for y in range(self.height):
            start = y * self.width * 3
            self.buf[start : start + self.width * 3] = row

    def set_px(self, x: int, y: int, color: tuple[int, int, int]) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            i = (y * self.width + x) * 3
            self.buf[i] = color[0]
            self.buf[i + 1] = color[1]
            self.buf[i + 2] = color[2]

    def get_px(self, x: int, y: int) -> tuple[int, int, int]:
        if 0 <= x < self.width and 0 <= y < self.height:
            i = (y * self.width + x) * 3
            return (self.buf[i], self.buf[i + 1], self.buf[i + 2])
        return (0, 0, 0)

    def blend_px(self, x: int, y: int, color: tuple[int, int, int], alpha: float) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            alpha = max(0.0, min(1.0, alpha))
            i = (y * self.width + x) * 3
            inv = 1.0 - alpha
            self.buf[i] = clamp(self.buf[i] * inv + color[0] * alpha)
            self.buf[i + 1] = clamp(self.buf[i + 1] * inv + color[1] * alpha)
            self.buf[i + 2] = clamp(self.buf[i + 2] * inv + color[2] * alpha)

    def add_glow(self, cx: int, cy: int, radius: int, color: tuple[int, int, int], strength: float = 0.6) -> None:
        r2 = radius * radius
        for y in range(max(0, cy - radius), min(self.height, cy + radius + 1)):
            dy2 = (y - cy) * (y - cy)
            for x in range(max(0, cx - radius), min(self.width, cx + radius + 1)):
                d2 = (x - cx) * (x - cx) + dy2
                if d2 <= r2:
                    t = 1.0 - math.sqrt(d2) / max(1, radius)
                    a = (t * t) * strength
                    i = (y * self.width + x) * 3
                    self.buf[i] = clamp(self.buf[i] + color[0] * a)
                    self.buf[i + 1] = clamp(self.buf[i + 1] + color[1] * a)
                    self.buf[i + 2] = clamp(self.buf[i + 2] + color[2] * a)

    def rect(self, x: int, y: int, w: int, h: int, color: tuple[int, int, int]) -> None:
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width, x + w)
        y1 = min(self.height, y + h)
        for py in range(y0, y1):
            for px in range(x0, x1):
                self.set_px(px, py, color)

    def rect_outline(self, x: int, y: int, w: int, h: int, color: tuple[int, int, int]) -> None:
        self.hline(x, x + w - 1, y, color)
        self.hline(x, x + w - 1, y + h - 1, color)
        self.vline(x, y, y + h - 1, color)
        self.vline(x + w - 1, y, y + h - 1, color)

    def hline(self, x0: int, x1: int, y: int, color: tuple[int, int, int]) -> None:
        if x0 > x1:
            x0, x1 = x1, x0
        for x in range(x0, x1 + 1):
            self.set_px(x, y, color)

    def vline(self, x: int, y0: int, y1: int, color: tuple[int, int, int]) -> None:
        if y0 > y1:
            y0, y1 = y1, y0
        for y in range(y0, y1 + 1):
            self.set_px(x, y, color)

    def line(self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]) -> None:
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.set_px(x0, y0, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx: int, cy: int, r: int, color: tuple[int, int, int]) -> None:
        r2 = r * r
        for y in range(cy - r, cy + r + 1):
            dy2 = (y - cy) * (y - cy)
            for x in range(cx - r, cx + r + 1):
                if (x - cx) * (x - cx) + dy2 <= r2:
                    self.set_px(x, y, color)

    def ellipse(self, cx: int, cy: int, rx: int, ry: int, color: tuple[int, int, int]) -> None:
        if rx <= 0 or ry <= 0:
            return
        for y in range(cy - ry, cy + ry + 1):
            ny = (y - cy) / ry
            for x in range(cx - rx, cx + rx + 1):
                nx = (x - cx) / rx
                if nx * nx + ny * ny <= 1.0:
                    self.set_px(x, y, color)

    def triangle(self, x0: int, y0: int, x1: int, y1: int, x2: int, y2: int, color: tuple[int, int, int]) -> None:
        min_x = max(0, min(x0, x1, x2))
        max_x = min(self.width - 1, max(x0, x1, x2))
        min_y = max(0, min(y0, y1, y2))
        max_y = min(self.height - 1, max(y0, y1, y2))

        def edge(ax: int, ay: int, bx: int, by: int, cx: int, cy: int) -> int:
            return (cx - ax) * (by - ay) - (cy - ay) * (bx - ax)

        area = edge(x0, y0, x1, y1, x2, y2)
        if area == 0:
            return
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                w0 = edge(x1, y1, x2, y2, x, y)
                w1 = edge(x2, y2, x0, y0, x, y)
                w2 = edge(x0, y0, x1, y1, x, y)
                if area > 0:
                    if w0 >= 0 and w1 >= 0 and w2 >= 0:
                        self.set_px(x, y, color)
                else:
                    if w0 <= 0 and w1 <= 0 and w2 <= 0:
                        self.set_px(x, y, color)

    def sky_gradient(
        self,
        top: tuple[int, int, int],
        bottom: tuple[int, int, int],
        y_end: Optional[int] = None,
        dither: bool = True,
    ) -> None:
        y_end = self.height if y_end is None else min(self.height, y_end)
        steps = 12
        for y in range(y_end):
            t = y / max(1, y_end - 1)
            for x in range(self.width):
                if dither:
                    threshold = (BAYER_4X4[y & 3][x & 3] / 16.0 - 0.5) / steps
                    td = max(0.0, min(1.0, t + threshold))
                    td = round(td * steps) / steps
                else:
                    td = t
                self.set_px(x, y, lerp_color(top, bottom, td))

    def copy_scaled_for_matrix(self, brightness: float = 0.65, gamma: float = 1.15) -> "PixelCanvas":
        """Create an LED-matrix-optimized copy with brightness scaling and gentle gamma."""
        out = PixelCanvas(self.width, self.height)
        brightness = max(0.1, min(1.0, brightness))
        lut = [clamp(((i / 255.0) ** gamma) * 255.0 * brightness) for i in range(256)]
        for i in range(len(self.buf)):
            out.buf[i] = lut[self.buf[i]]
        return out

    def to_png_bytes(self) -> bytes:
        """Encode as standard 8-bit non-interlaced RGB PNG (100% pngdec-compatible)."""
        raw = bytearray()
        stride = self.width * 3
        for y in range(self.height):
            raw.append(0)  # filter type 0 (None)
            start = y * stride
            raw.extend(self.buf[start : start + stride])

        def chunk(chunk_type: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        idat = zlib.compress(bytes(raw), level=9)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat)
            + chunk(b"IEND", b"")
        )


# ---------------------------------------------------------------------------
# Reusable pixel-art drawing helpers
# ---------------------------------------------------------------------------

SKY_PALETTES = [
    ((6, 10, 34), (24, 42, 92)),     # Midnight royal blue
    ((10, 8, 30), (44, 24, 72)),     # Starry plum dusk
    ((4, 18, 28), (16, 56, 74)),     # Arctic teal night
    ((8, 12, 26), (32, 48, 84)),     # Crisp winter indigo
    ((16, 10, 26), (68, 34, 64)),    # Christmas eve twilight
]


def draw_stars(c: PixelCanvas, rng: random.Random, max_y: int = 86, count: int = 45) -> None:
    star_colors = [(255, 255, 240), (220, 235, 255), (255, 238, 180), (185, 215, 255)]
    for _ in range(count):
        x = rng.randint(2, WIDTH - 3)
        y = rng.randint(2, max_y)
        col = rng.choice(star_colors)
        size = rng.choices([1, 2, 3], weights=[72, 20, 8])[0]
        if size == 1:
            c.set_px(x, y, col)
        elif size == 2:
            c.set_px(x, y, col)
            dim = lerp_color(col, (20, 30, 60), 0.55)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                c.set_px(x + dx, y + dy, dim)
        else:
            c.set_px(x, y, (255, 255, 255))
            mid = lerp_color(col, (255, 245, 200), 0.3)
            dim = lerp_color(col, (20, 30, 60), 0.6)
            for d in (-1, 1):
                c.set_px(x + d, y, mid)
                c.set_px(x, y + d, mid)
            for d in (-2, 2):
                c.set_px(x + d, y, dim)
                c.set_px(x, y + d, dim)


def draw_aurora(c: PixelCanvas, rng: random.Random) -> None:
    base_y = rng.randint(14, 32)
    phase = rng.uniform(0, math.tau)
    col_a = rng.choice([(40, 235, 160), (50, 210, 235), (120, 245, 130)])
    col_b = rng.choice([(130, 80, 235), (60, 140, 255), (210, 80, 190)])
    for x in range(WIDTH):
        wave = int(math.sin(x * 0.055 + phase) * 8 + math.cos(x * 0.025 - phase) * 4)
        ribbon_h = int(14 + 6 * math.sin(x * 0.04 + 1.2))
        for dy in range(ribbon_h):
            y = base_y + wave + dy
            t = dy / max(1, ribbon_h - 1)
            col = lerp_color(col_a, col_b, t)
            strength = math.sin(t * math.pi) * 0.32
            c.blend_px(x, y, col, strength)


def draw_moon(c: PixelCanvas, cx: int, cy: int, r: int, crescent: bool = False) -> None:
    c.add_glow(cx, cy, r * 2 + 6, (180, 195, 230), 0.28)
    moon_light = (255, 248, 210)
    moon_mid = (232, 224, 182)
    moon_crater = (205, 198, 160)
    r2 = r * r
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            dx = x - cx
            dy = y - cy
            if dx * dx + dy * dy <= r2:
                if crescent and (dx - r * 0.45) ** 2 + (dy + r * 0.15) ** 2 <= (r * 0.85) ** 2:
                    continue
                shade = moon_light if dx - dy < r * 0.35 else moon_mid
                c.set_px(x, y, shade)
    if not crescent and r >= 8:
        for ox, oy, cr in ((-r // 3, -r // 4, max(1, r // 5)), (r // 4, r // 5, max(1, r // 4)), (-r // 6, r // 3, 1)):
            c.circle(cx + ox, cy + oy, cr, moon_crater)


def draw_snow_hills(c: PixelCanvas, base_y: int, rng: random.Random) -> None:
    phase1 = rng.uniform(0, math.tau)
    phase2 = rng.uniform(0, math.tau)
    # Back hill
    for x in range(WIDTH):
        hy = int(base_y - 6 + math.sin(x * 0.045 + phase1) * 5)
        for y in range(hy, HEIGHT):
            t = (y - hy) / max(1, HEIGHT - hy)
            col = lerp_color((182, 206, 232), (140, 168, 204), min(1.0, t * 1.4))
            c.set_px(x, y, col)
    # Front hill
    for x in range(WIDTH):
        hy = int(base_y + math.sin(x * 0.05 + phase2) * 4 + math.cos(x * 0.02) * 2)
        for y in range(hy, HEIGHT):
            if y == hy:
                c.set_px(x, y, (248, 252, 255))
            elif y <= hy + 2:
                c.set_px(x, y, (230, 240, 252))
            else:
                t = (y - hy) / max(1, HEIGHT - hy)
                col = lerp_color((224, 236, 248), (176, 200, 228), t)
                c.set_px(x, y, col)


def draw_pine_tree(
    c: PixelCanvas,
    cx: int,
    base_y: int,
    height: int,
    snowy: bool = True,
    dark_tone: bool = False,
) -> None:
    trunk_w = max(2, height // 8)
    trunk_h = max(3, height // 6)
    c.rect(cx - trunk_w // 2, base_y - trunk_h, trunk_w, trunk_h, (82, 48, 28))
    c.rect(cx - trunk_w // 2, base_y - trunk_h, max(1, trunk_w // 2), trunk_h, (60, 34, 18))

    tiers = 4 if height >= 28 else 3
    top_y = base_y - height
    foliage_h = height - trunk_h + 2
    g_dark = (14, 54, 34) if dark_tone else (18, 74, 42)
    g_mid = (24, 82, 48) if dark_tone else (32, 114, 58)
    g_lit = (42, 110, 62) if dark_tone else (58, 152, 74)

    for tier in range(tiers):
        t0 = tier / tiers
        t1 = (tier + 1.15) / tiers
        ty_top = int(top_y + foliage_h * t0 * 0.72)
        ty_bot = int(top_y + foliage_h * min(1.0, t1))
        half_w = int((height * 0.34) * (0.42 + 0.62 * (tier + 1) / tiers))
        for y in range(ty_top, ty_bot + 1):
            frac = (y - ty_top) / max(1, ty_bot - ty_top)
            hw = int(half_w * frac)
            for x in range(cx - hw, cx + hw + 1):
                if x < cx - hw // 3:
                    col = g_dark
                elif x > cx + hw // 3:
                    col = g_lit
                else:
                    col = g_mid
                if snowy and (y >= ty_bot - 1 or (frac < 0.28 and abs(x - cx) <= max(1, hw))):
                    if (x + y) % 3 != 0 or y == ty_bot:
                        col = (232, 242, 252) if x >= cx else (196, 214, 236)
                c.set_px(x, y, col)


def draw_snowfall(c: PixelCanvas, rng: random.Random, count: int = 65) -> None:
    for _ in range(count):
        x = rng.randint(1, WIDTH - 2)
        y = rng.randint(1, HEIGHT - 2)
        kind = rng.choices([1, 2, 3], weights=[70, 22, 8])[0]
        if kind == 1:
            c.blend_px(x, y, (245, 250, 255), 0.85)
        elif kind == 2:
            c.set_px(x, y, (255, 255, 255))
            c.blend_px(x + 1, y, (220, 235, 255), 0.6)
            c.blend_px(x, y + 1, (220, 235, 255), 0.6)
        else:
            c.set_px(x, y, (255, 255, 255))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                c.blend_px(x + dx, y + dy, (225, 240, 255), 0.75)


def draw_pixel_star(c: PixelCanvas, cx: int, cy: int, size: int = 5) -> None:
    c.add_glow(cx, cy, size * 3, (255, 220, 90), 0.45)
    gold = (255, 215, 50)
    bright = (255, 250, 180)
    for d in range(-size, size + 1):
        c.set_px(cx + d, cy, gold)
        c.set_px(cx, cy + d, gold)
    for d in range(-(size // 2), (size // 2) + 1):
        c.set_px(cx + d, cy + d, gold)
        c.set_px(cx + d, cy - d, gold)
    c.rect(cx - 1, cy - 1, 3, 3, bright)


def draw_present(
    c: PixelCanvas,
    x: int,
    y: int,
    w: int,
    h: int,
    box_col: tuple[int, int, int],
    ribbon_col: tuple[int, int, int],
) -> None:
    shadow = lerp_color(box_col, (0, 0, 0), 0.35)
    highlight = lerp_color(box_col, (255, 255, 255), 0.25)
    c.rect(x, y, w, h, box_col)
    c.rect(x, y, 2, h, highlight)
    c.rect(x + w - 2, y, 2, h, shadow)
    c.rect(x - 1, y, w + 2, 3, highlight)
    # Ribbon
    mx = x + w // 2
    my = y + h // 2
    c.rect(mx - 1, y, 2, h, ribbon_col)
    c.rect(x, my, w, 2, ribbon_col)
    # Bow
    c.set_px(mx - 2, y - 1, ribbon_col)
    c.set_px(mx - 1, y - 2, ribbon_col)
    c.set_px(mx + 1, y - 1, ribbon_col)
    c.set_px(mx, y - 2, ribbon_col)
    c.set_px(mx + 2, y - 1, ribbon_col)


# ---------------------------------------------------------------------------
# 10 Handcrafted Procedural 128x128 Christmas Pixel-Art Scenes
# ---------------------------------------------------------------------------

def scene_christmas_tree(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = rng.choice(SKY_PALETTES)
    c.sky_gradient(sky_top, sky_bot, 96)
    if rng.random() < 0.45:
        draw_aurora(c, rng)
    draw_stars(c, rng, 82, 50)
    if rng.random() < 0.7:
        draw_moon(c, rng.choice([20, 106]), rng.randint(16, 26), rng.randint(6, 9), crescent=rng.random() < 0.5)
    draw_snow_hills(c, 96, rng)

    # Background pine silhouettes
    for bx, bh in ((14, 28), (28, 22), (100, 24), (114, 30)):
        draw_pine_tree(c, bx, 96, bh, snowy=True, dark_tone=True)

    # Hero Christmas tree
    cx = 64
    base_y = 104
    c.rect(cx - 5, base_y - 12, 10, 13, (96, 54, 28))
    c.rect(cx - 5, base_y - 12, 3, 13, (68, 36, 18))

    tiers = [
        (24, 44, 15),
        (36, 60, 24),
        (50, 78, 32),
        (66, 94, 40),
    ]
    for ty0, ty1, max_hw in tiers:
        for y in range(ty0, ty1 + 1):
            frac = (y - ty0) / max(1, ty1 - ty0)
            hw = int(max_hw * frac)
            for x in range(cx - hw, cx + hw + 1):
                edge = abs(x - cx) / max(1, hw)
                if x < cx - hw // 3:
                    col = (16, 76, 38)
                elif x > cx + hw // 3:
                    col = (48, 146, 68)
                else:
                    col = (28, 112, 52)
                if y == ty1 and (x % 3 != 0):
                    col = lerp_color(col, (220, 240, 255), 0.35)
                elif edge > 0.85 and rng.random() < 0.25:
                    col = (20, 86, 44)
                c.set_px(x, y, col)

    # Garland swoops
    garland_col = rng.choice([(255, 210, 70), (240, 245, 255), (255, 110, 140)])
    for gy, ghw in ((42, 12), (56, 20), (72, 27), (86, 33)):
        for x in range(cx - ghw, cx + ghw + 1):
            t = (x - (cx - ghw)) / max(1, 2 * ghw)
            sag = int(math.sin(t * math.pi) * 5)
            c.set_px(x, gy + sag, garland_col)
            if x % 4 == 0:
                c.set_px(x, gy + sag + 1, lerp_color(garland_col, (255, 255, 255), 0.5))

    # Colorful glowing ornaments
    orn_colors = [(245, 42, 58), (255, 210, 45), (50, 195, 255), (235, 70, 210), (255, 130, 35)]
    ornaments = [
        (60, 36), (68, 39), (54, 48), (64, 51), (74, 49),
        (48, 62), (58, 65), (70, 63), (80, 66),
        (42, 76), (54, 79), (65, 76), (76, 80), (86, 77),
        (36, 89), (49, 91), (62, 88), (75, 91), (89, 89),
    ]
    for ox, oy in ornaments:
        ox += rng.randint(-1, 1)
        col = rng.choice(orn_colors)
        c.add_glow(ox, oy, 5, col, 0.32)
        c.circle(ox, oy, 2, col)
        c.set_px(ox - 1, oy - 1, (255, 255, 255))

    # Star topper
    draw_pixel_star(c, cx, 20, size=6)

    # Wrapped presents under the tree
    present_specs = [
        (32, 100, 16, 13, (220, 40, 52), (255, 220, 65)),
        (50, 103, 14, 11, (45, 135, 235), (255, 245, 245)),
        (68, 101, 17, 13, (46, 178, 88), (240, 55, 70)),
        (87, 104, 13, 10, (176, 66, 218), (255, 215, 70)),
    ]
    rng.shuffle(present_specs)
    for px, py, pw, ph, bc, rc in present_specs:
        draw_present(c, px, py, pw, ph, bc, rc)

    draw_snowfall(c, rng, 55)
    return "Starlit Christmas Tree"


def scene_cozy_cabin(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = rng.choice(SKY_PALETTES)
    c.sky_gradient(sky_top, sky_bot, 92)
    if rng.random() < 0.55:
        draw_aurora(c, rng)
    draw_stars(c, rng, 78, 52)
    draw_moon(c, rng.choice([22, 104]), 20, 8, crescent=rng.random() < 0.4)
    draw_snow_hills(c, 92, rng)

    # Forest behind cabin
    for tx, th in ((12, 34), (25, 28), (102, 30), (116, 36)):
        draw_pine_tree(c, tx, 94, th, snowy=True, dark_tone=True)

    # Cabin body
    cx, cy, cw, ch = 36, 62, 56, 36
    # Stone chimney + curling smoke
    c.rect(76, 38, 10, 24, (124, 128, 138))
    for sy in range(40, 60, 4):
        c.hline(76, 85, sy, (90, 94, 104))
    c.rect(75, 36, 12, 3, (238, 245, 255))  # snow on chimney
    for i, (sx, sy, sr) in enumerate(((81, 31, 3), (84, 24, 4), (89, 17, 5), (96, 10, 5))):
        for py in range(sy - sr, sy + sr + 1):
            for px in range(sx - sr, sx + sr + 1):
                if (px - sx) ** 2 + (py - sy) ** 2 <= sr * sr:
                    c.blend_px(px, py, (210, 222, 238), 0.42 - i * 0.08)

    # Log cabin walls
    for y in range(cy, cy + ch):
        log_phase = y % 4
        if log_phase == 0:
            col = (84, 44, 22)
        elif log_phase == 1:
            col = (134, 76, 38)
        elif log_phase == 2:
            col = (118, 64, 32)
        else:
            col = (98, 52, 26)
        c.hline(cx, cx + cw - 1, y, col)
    # Corner log notches
    for y in range(cy + 1, cy + ch, 4):
        c.rect(cx - 2, y, 3, 2, (148, 86, 44))
        c.rect(cx + cw - 1, y, 3, 2, (90, 48, 24))

    # Steep roof + snowy eaves
    c.triangle(cx - 7, cy + 2, cx + cw // 2, cy - 22, cx + cw + 7, cy + 2, (132, 32, 38))
    c.triangle(cx - 7, cy - 1, cx + cw // 2, cy - 24, cx + cw + 7, cy - 1, (242, 248, 255))
    c.triangle(cx - 5, cy + 1, cx + cw // 2, cy - 18, cx + cw + 5, cy + 1, (146, 36, 42))
    # Roof icicles & fairy lights along eaves
    bulb_colors = [(255, 70, 70), (255, 220, 60), (60, 230, 120), (70, 190, 255)]
    for i, lx in enumerate(range(cx - 4, cx + cw + 5, 5)):
        bc = bulb_colors[i % len(bulb_colors)]
        c.add_glow(lx, cy + 3, 4, bc, 0.35)
        c.set_px(lx, cy + 3, bc)

    # Warm glowing windows
    for wx in (cx + 7, cx + cw - 19):
        wy = cy + 12
        c.add_glow(wx + 6, wy + 6, 18, (255, 185, 65), 0.42)
        c.rect(wx - 1, wy - 1, 14, 14, (74, 38, 18))
        c.rect(wx, wy, 12, 12, (255, 206, 86))
        c.rect(wx + 1, wy + 1, 10, 5, (255, 232, 138))
        c.vline(wx + 6, wy, wy + 11, (74, 38, 18))
        c.hline(wx, wx + 11, wy + 6, (74, 38, 18))
        c.rect(wx - 1, wy + 12, 14, 2, (236, 246, 255))  # snowy sill

    # Red front door + mini holly wreath
    dx, dy = cx + cw // 2 - 6, cy + ch - 20
    c.rect(dx - 1, dy - 1, 14, 21, (74, 38, 18))
    c.rect(dx, dy, 12, 20, (186, 32, 42))
    c.rect(dx + 1, dy + 1, 10, 18, (212, 44, 52))
    c.circle(dx + 6, dy + 7, 3, (34, 142, 58))
    c.circle(dx + 6, dy + 7, 1, (212, 44, 52))
    c.set_px(dx + 6, dy + 4, (255, 45, 55))
    c.set_px(dx + 9, dy + 12, (255, 215, 70))  # doorknob

    # Snow path + warm lantern post
    for y in range(cy + ch, HEIGHT):
        t = (y - (cy + ch)) / max(1, HEIGHT - (cy + ch))
        pw = int(6 + t * 14)
        for x in range(64 - pw, 64 + pw):
            if (x + y) % 2 == 0:
                c.blend_px(x, y, (255, 205, 110), 0.25 * (1 - t * 0.5))

    # Lantern post
    lx, ly = 24, 78
    c.rect(lx, ly, 2, 24, (42, 46, 56))
    c.rect(lx - 2, ly - 5, 6, 6, (50, 54, 66))
    c.add_glow(lx + 1, ly - 2, 14, (255, 195, 75), 0.55)
    c.rect(lx - 1, ly - 4, 4, 4, (255, 232, 130))

    draw_snowfall(c, rng, 65)
    return "Cozy Snowy Cabin"


def scene_santas_sleigh(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((5, 9, 32), (26, 46, 98))
    c.sky_gradient(sky_top, sky_bot, 108)
    draw_stars(c, rng, 96, 60)

    # Huge luminous full moon
    draw_moon(c, 64, 44, 24, crescent=False)

    # Santa's sleigh + 3 reindeer flying across moon
    sy = 46
    # Sleigh (left side of moon)
    sleigh_red = (214, 28, 42)
    sleigh_dark = (145, 18, 28)
    gold = (255, 210, 62)
    # Runners
    c.hline(26, 54, sy + 10, gold)
    c.set_px(55, sy + 9, gold)
    c.set_px(56, sy + 8, gold)
    c.set_px(25, sy + 9, gold)
    c.vline(33, sy + 6, sy + 9, gold)
    c.vline(47, sy + 6, sy + 9, gold)
    # Sleigh body
    c.rect(28, sy + 1, 24, 6, sleigh_red)
    c.rect(26, sy - 3, 6, 8, sleigh_red)
    c.rect(28, sy + 5, 24, 2, sleigh_dark)
    c.hline(28, 52, sy + 1, gold)
    # Gift sack
    c.ellipse(34, sy - 3, 5, 4, (168, 106, 52))
    c.rect(31, sy - 6, 3, 3, (50, 180, 90))
    c.rect(35, sy - 7, 3, 3, (60, 150, 245))
    # Santa
    c.rect(41, sy - 5, 7, 6, sleigh_red)
    c.circle(45, sy - 8, 3, (255, 214, 186))  # face
    c.rect(43, sy - 7, 5, 3, (250, 250, 255))  # beard
    c.triangle(42, sy - 10, 45, sy - 14, 48, sy - 10, sleigh_red)  # hat
    c.hline(42, 48, sy - 10, (255, 255, 255))
    c.set_px(41, sy - 12, (255, 255, 255))  # pom-pom

    # Reins
    c.line(51, sy - 1, 96, sy - 8, gold)

    # 3 Reindeer in flight
    deer_col = (128, 72, 36)
    deer_dark = (88, 46, 22)
    antler = (182, 134, 82)
    for idx, (rx, ry) in enumerate(((64, sy + 1), (80, sy - 4), (96, sy - 9))):
        # Body
        c.rect(rx, ry, 10, 4, deer_col)
        c.rect(rx + 8, ry - 4, 3, 5, deer_col)  # neck
        c.rect(rx + 9, ry - 6, 5, 3, deer_col)  # head
        # Antlers
        c.vline(rx + 10, ry - 9, ry - 7, antler)
        c.set_px(rx + 9, ry - 9, antler)
        c.set_px(rx + 11, ry - 10, antler)
        # Galloping legs
        c.line(rx + 1, ry + 4, rx - 2, ry + 7, deer_dark)
        c.line(rx + 3, ry + 4, rx + 2, ry + 7, deer_dark)
        c.line(rx + 8, ry + 4, rx + 11, ry + 7, deer_dark)
        c.line(rx + 9, ry + 4, rx + 13, ry + 6, deer_dark)
        # Rudolph's glowing red nose on the lead reindeer!
        if idx == 2:
            c.add_glow(rx + 14, ry - 5, 7, (255, 40, 40), 0.75)
            c.set_px(rx + 14, ry - 5, (255, 65, 65))
            c.set_px(rx + 15, ry - 5, (255, 160, 160))

    # Sparkle trail behind sleigh
    for i in range(18):
        tx = 22 - i
        ty = sy + 4 + int(math.sin(i * 0.6) * 4) + rng.randint(-2, 2)
        if tx >= 2:
            c.set_px(tx, ty, rng.choice([(255, 240, 140), (255, 255, 255), (150, 225, 255)]))

    # Snowy village skyline silhouettes at bottom
    houses = [
        (0, 96, 22, 32, (28, 36, 62)),
        (20, 102, 24, 26, (34, 42, 70)),
        (42, 92, 26, 36, (24, 32, 56)),
        (66, 100, 22, 28, (36, 44, 72)),
        (86, 94, 24, 34, (26, 34, 60)),
        (108, 100, 20, 28, (32, 40, 68)),
    ]
    for hx, hy, hw, hh, hcol in houses:
        c.rect(hx, hy, hw, hh, hcol)
        c.triangle(hx - 2, hy, hx + hw // 2, hy - 11, hx + hw + 2, hy, hcol)
        c.line(hx - 2, hy, hx + hw // 2, hy - 11, (230, 242, 255))
        c.line(hx + hw // 2, hy - 11, hx + hw + 2, hy, (230, 242, 255))
        c.line(hx - 1, hy - 1, hx + hw // 2, hy - 12, (245, 250, 255))
        c.line(hx + hw // 2, hy - 12, hx + hw + 1, hy - 1, (245, 250, 255))
        # Warm lit windows
        for wx in range(hx + 4, hx + hw - 6, 7):
            for wy in range(hy + 5, min(HEIGHT - 5, hy + hh - 6), 9):
                if rng.random() < 0.72:
                    c.add_glow(wx + 2, wy + 2, 5, (255, 195, 70), 0.35)
                    c.rect(wx, wy, 4, 5, (255, 215, 95))

    draw_snowfall(c, rng, 45)
    return "Santa's Moonlit Sleigh"


def scene_snowman(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = rng.choice(SKY_PALETTES)
    c.sky_gradient(sky_top, sky_bot, 92)
    draw_stars(c, rng, 82, 48)
    draw_moon(c, rng.choice([20, 108]), 18, 7, crescent=True)
    draw_snow_hills(c, 92, rng)

    for tx, th in ((15, 36), (30, 24), (102, 26), (114, 38)):
        draw_pine_tree(c, tx, 95, th, snowy=True)

    # Shaded Snowman
    cx = 64
    for cy, r in ((94, 20), (67, 15), (45, 11)):
        for y in range(cy - r, cy + r + 1):
            for x in range(cx - r, cx + r + 1):
                dx = x - cx
                dy = y - cy
                if dx * dx + dy * dy <= r * r:
                    if dx > r * 0.35 or dy > r * 0.45:
                        col = (182, 206, 232)
                    elif dx > 0:
                        col = (224, 236, 248)
                    else:
                        col = (248, 252, 255)
                    c.set_px(x, y, col)

    # Stick arms
    c.line(49, 64, 33, 54, (96, 58, 30))
    c.line(37, 56, 35, 50, (96, 58, 30))
    c.line(36, 56, 30, 56, (96, 58, 30))
    c.line(79, 64, 95, 52, (96, 58, 30))
    c.line(91, 55, 93, 49, (96, 58, 30))
    c.line(92, 55, 98, 54, (96, 58, 30))

    # Festive scarf
    scarf_a = rng.choice([(224, 38, 48), (36, 158, 84), (48, 128, 236)])
    scarf_b = (255, 224, 82) if scarf_a[0] > 180 else (245, 248, 255)
    for x in range(52, 77):
        col = scarf_a if ((x // 3) % 2 == 0) else scarf_b
        c.rect(x, 54, 1, 5, col)
    for y in range(59, 76):
        col = scarf_a if ((y // 3) % 2 == 0) else scarf_b
        c.rect(68, y, 5, 1, col)

    # Coal buttons
    for by in (66, 74, 84):
        c.circle(cx, by, 2, (28, 32, 40))

    # Eyes, smile, carrot nose
    c.circle(cx - 4, 42, 1, (22, 26, 34))
    c.circle(cx + 4, 42, 1, (22, 26, 34))
    for sx, sy in ((-4, 48), (-2, 49), (0, 50), (2, 49), (4, 48)):
        c.set_px(cx + sx, sy, (28, 32, 40))
    # Carrot nose
    for i in range(9):
        h = max(1, 3 - i // 3)
        c.rect(cx + i, 44, 1, h, (255, 126, 28) if i < 6 else (228, 92, 16))

    # Top hat with red band & holly
    c.rect(cx - 14, 33, 28, 3, (32, 34, 44))
    c.rect(cx - 9, 17, 18, 16, (32, 34, 44))
    c.rect(cx - 7, 18, 3, 14, (64, 68, 84))  # highlight
    c.rect(cx - 9, 29, 18, 4, (216, 34, 46))
    c.set_px(cx + 5, 28, (46, 172, 72))
    c.set_px(cx + 7, 29, (46, 172, 72))
    c.set_px(cx + 6, 30, (255, 62, 62))

    draw_snowfall(c, rng, 75)
    return "Jolly Winter Snowman"


def scene_fireplace(c: PixelCanvas, rng: random.Random) -> str:
    # Cozy wallpaper
    wall_a = rng.choice([(88, 22, 28), (22, 64, 42), (34, 36, 72)])
    wall_b = lerp_color(wall_a, (0, 0, 0), 0.25)
    for y in range(106):
        for x in range(WIDTH):
            c.set_px(x, y, wall_a if (x // 8) % 2 == 0 else wall_b)

    # Wooden floorboards
    for y in range(106, HEIGHT):
        col = (94, 54, 28) if (y % 5 != 0) else (62, 34, 16)
        c.hline(0, WIDTH - 1, y, col)

    # Brick chimney breast
    bx, by, bw, bh = 22, 18, 84, 90
    for y in range(by, by + bh):
        row_idx = (y - by) // 6
        offset = 6 if (row_idx % 2 == 1) else 0
        for x in range(bx, bx + bw):
            is_mortar = ((y - by) % 6 == 0) or ((x - bx + offset) % 12 == 0)
            if is_mortar:
                c.set_px(x, y, (72, 64, 62))
            else:
                brick_seed = ((x - bx + offset) // 12) * 31 + row_idx * 17
                shade = (brick_seed % 3) * 10
                c.set_px(x, y, (148 + shade, 58 + shade // 2, 46 + shade // 2))

    # Hearth opening
    hx, hy, hw, hh = 38, 62, 52, 46
    c.rect(hx - 2, hy - 2, hw + 4, hh + 2, (58, 52, 52))
    c.rect(hx, hy, hw, hh, (18, 12, 14))
    # Hearthstone ledge
    c.rect(18, 104, 92, 6, (112, 108, 114))
    c.hline(18, 109, 104, (148, 144, 152))

    # Firewood logs
    c.rect(46, 94, 36, 8, (88, 46, 22))
    c.rect(50, 91, 28, 6, (112, 62, 30))
    c.circle(46, 98, 4, (132, 82, 42))
    c.circle(82, 98, 4, (64, 32, 16))

    # Crackling pixel flames & warm hearth glow
    c.add_glow(64, 86, 48, (255, 130, 35), 0.38)
    for y in range(68, 97):
        t = (y - 68) / 29.0
        half_w = int(4 + t * 18)
        for x in range(64 - half_w, 64 + half_w + 1):
            wave = math.sin(x * 0.35 + y * 0.25) * 4 + rng.uniform(-2, 2)
            if y > 72 + abs(x - 64) * 0.8 + wave:
                dist = abs(x - 64) / max(1, half_w)
                if y > 86 and dist < 0.45:
                    col = (255, 250, 175)
                elif y > 80 and dist < 0.7:
                    col = (255, 198, 52)
                else:
                    col = (242, 82, 22)
                c.set_px(x, y, col)
    # Floating embers
    for _ in range(14):
        c.set_px(rng.randint(46, 82), rng.randint(64, 78), rng.choice([(255, 220, 80), (255, 110, 30)]))

    # Wooden mantel shelf
    c.rect(14, 44, 100, 7, (116, 68, 34))
    c.hline(14, 113, 44, (156, 98, 54))
    c.hline(14, 113, 50, (74, 40, 18))

    # Evergreen garland + glowing fairy lights on mantel
    for x in range(18, 110):
        sag = int(abs(math.sin((x - 18) / 92.0 * math.pi * 3)) * 5)
        c.rect(x, 42 + sag, 2, 4, (24, 118, 52))
        if x % 2 == 0:
            c.set_px(x, 42 + sag, (48, 158, 72))
    bulb_cols = [(255, 55, 55), (255, 215, 55), (60, 195, 255), (255, 110, 210)]
    for i, lx in enumerate(range(22, 108, 9)):
        sag = int(abs(math.sin((lx - 18) / 92.0 * math.pi * 3)) * 5)
        bc = bulb_cols[i % len(bulb_cols)]
        c.add_glow(lx, 44 + sag, 5, bc, 0.4)
        c.set_px(lx, 44 + sag, bc)

    # Candles on mantel
    for cx_c, ch_c in ((26, 14), (100, 14), (64, 10)):
        c.rect(cx_c - 2, 44 - ch_c, 5, ch_c, (248, 238, 216))
        c.add_glow(cx_c, 41 - ch_c, 10, (255, 190, 65), 0.55)
        c.vline(cx_c, 40 - ch_c, 43 - ch_c, (255, 230, 110))
        c.set_px(cx_c, 40 - ch_c, (255, 255, 230))

    # Three hanging Christmas stockings
    stockings = [
        (30, (218, 36, 48), (248, 248, 252)),
        (60, (36, 152, 74), (255, 224, 78)),
        (90, (46, 118, 224), (248, 248, 252)),
    ]
    for sx, scol, cuff in stockings:
        c.rect(sx, 51, 9, 4, cuff)
        c.rect(sx + 1, 55, 7, 13, scol)
        c.rect(sx - 3, 64, 11, 6, scol)
        c.rect(sx - 3, 65, 3, 4, cuff)

    return "Crackling Christmas Hearth"


def scene_gingerbread_house(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((14, 12, 42), (48, 26, 78))
    c.sky_gradient(sky_top, sky_bot, 92)
    draw_stars(c, rng, 82, 48)
    draw_moon(c, 102, 22, 9, crescent=False)
    draw_snow_hills(c, 92, rng)

    # Gingerbread house walls
    hx, hy, hw, hh = 30, 56, 68, 44
    cookie = (176, 102, 46)
    cookie_dark = (142, 78, 32)
    c.rect(hx, hy, hw, hh, cookie)
    c.rect(hx, hy, 3, hh, cookie_dark)
    c.rect(hx + hw - 3, hy, 3, hh, cookie_dark)
    # Dotted cookie texture
    for y in range(hy + 2, hy + hh - 2, 4):
        for x in range(hx + 4, hx + hw - 4, 6):
            c.set_px(x + (y % 3), y, (158, 88, 38))

    # Frosting roof
    c.triangle(hx - 10, hy + 2, 64, 24, hx + hw + 10, hy + 2, cookie)
    c.triangle(hx - 10, hy, 64, 20, hx + hw + 10, hy, (250, 250, 255))
    # Colorful gumdrops along roof slopes
    gumdrops = [(245, 48, 68), (52, 210, 96), (255, 210, 48), (64, 185, 255), (235, 85, 220)]
    for i in range(7):
        t = i / 6.0
        gx_l = int((hx - 6) + (64 - (hx - 6)) * t)
        gy = int(hy - 2 - (hy - 22) * t)
        gx_r = int((hx + hw + 6) - (hx + hw + 6 - 64) * t)
        c.circle(gx_l, gy, 2, gumdrops[i % len(gumdrops)])
        c.circle(gx_r, gy, 2, gumdrops[(i + 2) % len(gumdrops)])

    # Scalloped white icing along eaves
    for ix in range(hx - 6, hx + hw + 7, 6):
        c.circle(ix, hy + 2, 3, (250, 250, 255))

    # Striped candy cane pillars
    for cx_p in (hx + 2, hx + hw - 6):
        for y in range(hy + 6, hy + hh):
            col = (238, 38, 52) if ((y // 3) % 2 == 0) else (255, 255, 255)
            c.rect(cx_p, y, 4, 1, col)

    # Peppermint swirl in gable
    c.circle(64, 42, 7, (255, 255, 255))
    for angle in range(0, 360, 60):
        rad = math.radians(angle)
        c.line(64, 42, int(64 + math.cos(rad) * 6), int(42 + math.sin(rad) * 6), (236, 38, 52))
    c.circle(64, 42, 2, (236, 38, 52))

    # Glowing arched doorway
    dx, dy = 56, 74
    c.add_glow(64, 86, 18, (255, 195, 75), 0.45)
    c.rect(dx, dy, 16, 26, (255, 214, 92))
    c.circle(64, dy, 8, (255, 224, 118))
    c.rect_outline(dx - 1, dy, 18, 26, (255, 255, 255))

    # Glowing candy-framed windows
    for wx in (hx + 10, hx + hw - 22):
        wy = hy + 16
        c.add_glow(wx + 6, wy + 6, 12, (255, 195, 70), 0.35)
        c.rect(wx - 1, wy - 1, 14, 14, (255, 255, 255))
        c.rect(wx, wy, 12, 12, (255, 212, 88))
        c.vline(wx + 6, wy, wy + 11, (255, 255, 255))
        c.hline(wx, wx + 11, wy + 6, (255, 255, 255))

    # Yard candy canes
    for ccx in (14, 112):
        for y in range(86, 108):
            col = (238, 38, 52) if ((y // 3) % 2 == 0) else (255, 255, 255)
            c.rect(ccx, y, 3, 1, col)
        c.rect(ccx, 82, 8, 3, (238, 38, 52))
        c.rect(ccx + 5, 85, 3, 4, (255, 255, 255))

    draw_snowfall(c, rng, 60)
    return "Gingerbread Candy House"


def scene_snow_globe(c: PixelCanvas, rng: random.Random) -> str:
    # Dark festive parlor backdrop
    c.sky_gradient((14, 10, 28), (34, 18, 42), HEIGHT)
    # Table surface
    c.rect(0, 104, WIDTH, 24, (78, 44, 24))
    c.hline(0, WIDTH - 1, 104, (118, 72, 40))

    cx, cy, r = 64, 54, 44
    # Subtle exterior glow
    c.add_glow(cx, cy, r + 10, (120, 185, 255), 0.22)

    # Inside globe sky + snowy ground
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            dx, dy = x - cx, y - cy
            d2 = dx * dx + dy * dy
            if d2 <= r * r:
                if y < cy + 20:
                    t = (y - (cy - r)) / max(1, r + 20)
                    c.set_px(x, y, lerp_color((10, 22, 64), (36, 78, 138), t))
                else:
                    c.set_px(x, y, (238, 246, 255) if y < cy + 26 else (202, 222, 242))

    # Mini village inside globe
    draw_pine_tree(c, 42, cy + 23, 24, snowy=True)
    draw_pine_tree(c, 86, cy + 23, 22, snowy=True)
    # Mini cottage
    c.rect(53, cy + 6, 22, 16, (166, 94, 46))
    c.triangle(50, cy + 7, 64, cy - 6, 78, cy + 7, (242, 248, 255))
    c.add_glow(64, cy + 14, 10, (255, 200, 70), 0.5)
    c.rect(57, cy + 11, 5, 5, (255, 220, 95))
    c.rect(66, cy + 11, 5, 5, (255, 220, 95))

    # Swirling snow inside globe
    for _ in range(55):
        sx = rng.randint(cx - r + 4, cx + r - 4)
        sy = rng.randint(cy - r + 4, cy + 22)
        if (sx - cx) ** 2 + (sy - cy) ** 2 <= (r - 3) ** 2:
            c.set_px(sx, sy, (255, 255, 255))

    # Glass rim + specular curved highlight
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            dx, dy = x - cx, y - cy
            dist = math.sqrt(dx * dx + dy * dy)
            if r - 1.6 <= dist <= r + 0.5:
                c.blend_px(x, y, (195, 230, 255), 0.7)
            elif r - 8 <= dist <= r - 4 and dx < -10 and dy < -6:
                c.blend_px(x, y, (255, 255, 255), 0.55)

    # Ornate wooden & gold pedestal base
    c.rect(34, 92, 60, 6, (124, 62, 28))
    c.rect(28, 98, 72, 14, (96, 44, 20))
    c.rect(24, 110, 80, 6, (76, 34, 14))
    c.hline(34, 93, 92, (238, 194, 68))
    c.rect(48, 101, 32, 7, (236, 192, 64))
    c.rect(50, 103, 28, 3, (176, 128, 32))

    return "Magical Winter Snow Globe"


def scene_holly_wreath(c: PixelCanvas, rng: random.Random) -> str:
    # Deep festive wooden door background
    door_col = rng.choice([(108, 22, 30), (24, 52, 82), (76, 46, 26)])
    door_dark = lerp_color(door_col, (0, 0, 0), 0.32)
    door_lit = lerp_color(door_col, (255, 255, 255), 0.14)
    c.fill(door_col)
    for x in range(0, WIDTH, 16):
        c.vline(x, 0, HEIGHT - 1, door_dark)
        c.vline(x + 1, 0, HEIGHT - 1, door_lit)
    # Recessed door panel border
    c.rect_outline(8, 8, 112, 112, door_dark)
    c.rect_outline(10, 10, 108, 108, door_lit)

    cx, cy = 64, 64
    r_outer, r_inner = 44, 22
    # Layered leafy wreath
    for angle_deg in range(0, 360, 4):
        ang = math.radians(angle_deg)
        for ring, col in (
            (36, (14, 72, 34)),
            (33, (24, 108, 46)),
            (30, (42, 148, 62)),
            (38, (22, 96, 42)),
        ):
            lx = int(cx + math.cos(ang) * ring + rng.randint(-2, 2))
            ly = int(cy + math.sin(ang) * ring + rng.randint(-2, 2))
            c.circle(lx, ly, 4, col)

    # Bright holly berries + twinkling warm lights around wreath
    for i in range(12):
        ang = math.radians(i * 30 + 15)
        bx = int(cx + math.cos(ang) * 33)
        by = int(cy + math.sin(ang) * 33)
        if i % 2 == 0:
            # Red berry cluster
            for ox, oy in ((0, 0), (3, 1), (1, 3)):
                c.circle(bx + ox, by + oy, 2, (232, 28, 42))
                c.set_px(bx + ox - 1, by + oy - 1, (255, 160, 165))
        else:
            # Warm golden fairy light
            c.add_glow(bx, by, 8, (255, 210, 75), 0.55)
            c.circle(bx, by, 2, (255, 240, 145))

    # Crimson bow at top of wreath
    bow_red = (224, 28, 42)
    bow_hi = (255, 88, 98)
    bow_dark = (146, 14, 24)
    # Trailing ribbons
    c.triangle(cx - 2, cy - 30, cx - 14, cy - 10, cx - 6, cy - 8, bow_dark)
    c.triangle(cx + 2, cy - 30, cx + 14, cy - 10, cx + 6, cy - 8, bow_dark)
    # Bow loops
    c.ellipse(cx - 12, cy - 35, 11, 7, bow_red)
    c.ellipse(cx + 12, cy - 35, 11, 7, bow_red)
    c.ellipse(cx - 12, cy - 36, 7, 3, bow_hi)
    c.ellipse(cx + 12, cy - 36, 7, 3, bow_hi)
    c.circle(cx, cy - 34, 5, bow_dark)
    c.circle(cx, cy - 35, 4, bow_hi)

    # Golden glowing star / ornament hanging inside wreath center
    c.vline(cx, cy - 22, cy - 6, (238, 200, 75))
    c.add_glow(cx, cy + 4, 16, (255, 205, 70), 0.45)
    c.circle(cx, cy + 4, 9, (236, 184, 42))
    c.circle(cx - 2, cy + 1, 3, (255, 244, 170))

    return "Festive Holly Wreath"


def scene_north_pole_express(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((6, 12, 36), (22, 48, 92))
    c.sky_gradient(sky_top, sky_bot, 96)
    draw_aurora(c, rng)
    draw_stars(c, rng, 72, 44)
    draw_moon(c, 22, 22, 8, crescent=False)

    # Distant snow mountains
    for mx, mw, mh in ((24, 56, 40), (76, 68, 48), (118, 50, 36)):
        c.triangle(mx - mw // 2, 92, mx, 92 - mh, mx + mw // 2, 92, (46, 68, 108))
        c.triangle(mx - mw // 6, 92 - mh * 2 // 3, mx, 92 - mh, mx + mw // 6, 92 - mh * 2 // 3, (232, 244, 255))

    # Stone viaduct bridge
    c.rect(0, 86, WIDTH, 42, (62, 68, 86))
    c.hline(0, WIDTH - 1, 86, (235, 245, 255))
    c.hline(0, WIDTH - 1, 87, (195, 212, 232))
    for ax in (20, 64, 108):
        c.circle(ax, 108, 14, (14, 24, 48))
        c.rect(ax - 14, 108, 28, 20, (14, 24, 48))

    # Steam puffs trailing backward
    for i, (sx, sy, sr) in enumerate(((88, 56, 4), (78, 48, 6), (65, 42, 7), (48, 38, 8), (28, 36, 7))):
        for py in range(sy - sr, sy + sr + 1):
            for px in range(sx - sr, sx + sr + 1):
                if (px - sx) ** 2 + (py - sy) ** 2 <= sr * sr:
                    c.blend_px(px, py, (232, 240, 252), 0.6 - i * 0.09)

    # Vintage festive steam locomotive (moving right)
    ty = 64
    # Passenger coach
    c.rect(6, ty + 2, 40, 17, (186, 32, 42))
    c.rect(4, ty, 44, 3, (240, 246, 255))  # snow on roof
    c.hline(6, 45, ty + 16, (245, 202, 58))
    for wx in (11, 20, 29, 38):
        c.add_glow(wx + 3, ty + 9, 7, (255, 205, 80), 0.35)
        c.rect(wx, ty + 6, 6, 7, (255, 224, 110))
    # Coupling
    c.rect(46, ty + 14, 6, 3, (40, 44, 52))
    # Locomotive cab + boiler
    c.rect(52, ty, 18, 19, (198, 34, 44))
    c.rect(50, ty - 2, 22, 3, (240, 246, 255))
    c.rect(56, ty + 4, 8, 7, (255, 222, 105))
    c.rect(70, ty + 5, 28, 14, (34, 38, 48))
    c.rect(70, ty + 14, 28, 3, (206, 36, 48))
    c.hline(70, 97, ty + 5, (245, 205, 62))
    # Smokestack + cowcatcher
    c.rect(86, ty - 3, 6, 9, (40, 44, 56))
    c.rect(85, ty - 5, 8, 3, (245, 205, 62))
    c.triangle(98, ty + 19, 98, ty + 12, 107, ty + 19, (214, 172, 48))
    # Headlight beam (soft fading cone)
    c.add_glow(99, ty + 8, 14, (255, 232, 120), 0.65)
    for bx in range(100, WIDTH):
        t = (bx - 100) / max(1, WIDTH - 100)
        spread = int(2 + t * 11)
        for by in range(ty + 8 - spread, ty + 8 + spread + 1):
            edge = 1.0 - abs(by - (ty + 8)) / max(1, spread + 1)
            c.blend_px(bx, by, (255, 240, 155), 0.42 * (1.0 - t * 0.65) * edge)
    c.rect(97, ty + 6, 3, 4, (255, 252, 200))

    # Wheels
    for wx in (14, 38, 58, 72, 84, 94):
        c.circle(wx, ty + 20, 4, (32, 34, 42))
        c.circle(wx, ty + 20, 2, (238, 194, 58))

    draw_snowfall(c, rng, 50)
    return "North Pole Express"


def scene_winter_lantern(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((6, 12, 32), (18, 36, 68))
    c.sky_gradient(sky_top, sky_bot, HEIGHT)
    draw_stars(c, rng, 110, 50)

    # Warm radial lantern glow illuminating the whole winter night
    lx, ly = 64, 68
    c.add_glow(lx, ly, 58, (255, 168, 48), 0.42)
    c.add_glow(lx, ly, 32, (255, 212, 88), 0.55)

    # Snow-laden pine branch across top
    c.line(0, 18, 92, 24, (74, 42, 22))
    c.line(0, 19, 92, 25, (92, 54, 28))
    for bx in range(4, 96, 6):
        by = 18 + int(bx * 0.065)
        for dx, dy in ((-4, 6), (-2, 8), (0, 9), (2, 7), (4, 5)):
            c.line(bx, by, bx + dx, by + dy, (26, 98, 46))
        c.rect(bx - 2, by - 3, 5, 3, (238, 246, 255))

    # Hanging hook & lantern frame
    iron = (32, 36, 46)
    iron_hi = (72, 80, 96)
    c.vline(lx, 23, 35, iron)
    c.circle(lx, 36, 4, iron)
    c.circle(lx, 36, 2, (20, 34, 64))
    # Lantern cap
    c.triangle(lx - 18, 48, lx, 38, lx + 18, 48, iron)
    c.rect(lx - 20, 48, 40, 4, iron)
    c.hline(lx - 18, lx + 18, 48, iron_hi)
    # Lantern glass chamber
    c.rect(lx - 14, 52, 28, 34, (255, 212, 86))
    c.rect(lx - 10, 56, 20, 26, (255, 236, 138))
    # Candle & bright flame inside
    c.rect(lx - 4, 72, 8, 14, (248, 240, 224))
    c.ellipse(lx, 65, 4, 7, (255, 178, 42))
    c.ellipse(lx, 66, 2, 4, (255, 252, 215))
    # Iron mullions
    c.rect(lx - 16, 52, 3, 34, iron)
    c.rect(lx + 13, 52, 3, 34, iron)
    c.rect(lx - 6, 52, 2, 34, iron)
    c.rect(lx + 4, 52, 2, 34, iron)
    # Lantern base
    c.rect(lx - 19, 86, 38, 5, iron)
    c.rect(lx - 15, 91, 30, 4, iron)
    c.hline(lx - 17, lx + 17, 86, iron_hi)

    # Decorative holly on lantern top
    c.circle(lx - 8, 46, 3, (34, 138, 56))
    c.circle(lx + 8, 46, 3, (34, 138, 56))
    c.circle(lx, 46, 2, (236, 32, 46))

    draw_snowfall(c, rng, 70)
    return "Glowing Winter Lantern"


def scene_candy_cane_lane(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((12, 14, 46), (52, 34, 88))
    c.sky_gradient(sky_top, sky_bot, 86)
    draw_stars(c, rng, 76, 48)
    draw_moon(c, 64, 22, 9, crescent=False)
    draw_snow_hills(c, 86, rng)

    # Perspective snowy lane leading to a glowing village tree
    for y in range(86, HEIGHT):
        t = (y - 86) / max(1, HEIGHT - 86)
        hw = int(6 + t * 44)
        for x in range(64 - hw, 64 + hw + 1):
            c.set_px(x, y, lerp_color((184, 206, 232), (146, 172, 208), t))

    # Distant glowing tree at center horizon
    draw_pine_tree(c, 64, 88, 28, snowy=True)
    draw_pixel_star(c, 64, 58, 3)

    # Row of giant candy canes + warm lampposts lining both sides
    specs = [
        (46, 86, 12, -1), (82, 86, 12, 1),
        (34, 96, 18, -1), (94, 96, 18, 1),
        (18, 112, 26, -1), (110, 112, 26, 1),
    ]
    for cx_c, base_y, h, side in specs:
        w = max(2, h // 6)
        for y in range(base_y - h, base_y):
            col = (238, 34, 48) if (((y - (base_y - h)) // max(2, w)) % 2 == 0) else (255, 255, 255)
            c.rect(cx_c, y, w, 1, col)
        # Hook
        hook_x = cx_c - w * 2 if side > 0 else cx_c
        c.rect(hook_x, base_y - h - w, w * 3, w, (238, 34, 48))
        tip_x = hook_x if side > 0 else hook_x + w * 2
        c.rect(tip_x, base_y - h, w, w * 2, (255, 255, 255))

    # String of festive overhead lights criss-crossing lane
    bulb_cols = [(255, 60, 65), (255, 215, 55), (55, 225, 115), (65, 185, 255)]
    for i, x in enumerate(range(16, 113, 8)):
        t = (x - 16) / 96.0
        y = int(42 + math.sin(t * math.pi) * 14)
        c.set_px(x, y - 1, (48, 54, 72))
        bc = bulb_cols[i % len(bulb_cols)]
        c.add_glow(x, y, 5, bc, 0.4)
        c.circle(x, y, 1, bc)

    draw_snowfall(c, rng, 65)
    return "Candy Cane Lane"


def scene_north_pole_signpost(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((4, 14, 34), (16, 48, 76))
    c.sky_gradient(sky_top, sky_bot, 92)
    draw_aurora(c, rng)
    draw_stars(c, rng, 80, 50)
    draw_snow_hills(c, 92, rng)

    for tx, th in ((16, 30), (30, 22), (104, 24), (116, 34)):
        draw_pine_tree(c, tx, 94, th, snowy=True, dark_tone=True)

    # Classic red-and-white striped North Pole post
    px = 60
    for y in range(28, 108):
        stripe = ((y // 5) % 2 == 0)
        c.rect(px, y, 8, 1, (228, 34, 46) if stripe else (248, 250, 255))
        c.rect(px + 6, y, 2, 1, (168, 22, 32) if stripe else (198, 212, 232))

    # Golden finial orb on top
    c.add_glow(px + 4, 24, 12, (255, 210, 70), 0.45)
    c.circle(px + 4, 24, 6, (242, 194, 52))
    c.circle(px + 2, 22, 2, (255, 248, 185))

    # Wooden directional signs
    signs = [
        (26, 40, 42, 12, -1, (148, 86, 42)),
        (60, 56, 44, 12, 1, (38, 128, 62)),
        (22, 72, 46, 12, -1, (186, 38, 48)),
    ]
    for sx, sy, sw, sh, direction, col in signs:
        c.rect(sx, sy, sw, sh, col)
        c.rect_outline(sx, sy, sw, sh, lerp_color(col, (0, 0, 0), 0.35))
        # Pointed arrow tip
        if direction < 0:
            c.triangle(sx, sy, sx - 7, sy + sh // 2, sx, sy + sh - 1, col)
        else:
            c.triangle(sx + sw - 1, sy, sx + sw + 6, sy + sh // 2, sx + sw - 1, sy + sh - 1, col)
        # Pixel lettering bars + snow cap
        c.hline(sx + 2, sx + sw - 3, sy - 1, (242, 248, 255))
        for lx in range(sx + 6, sx + sw - 6, 4):
            c.rect(lx, sy + 4, 2, 4, (255, 248, 225))

    # Presents piled at the base
    draw_present(c, 42, 98, 14, 12, (46, 142, 235), (255, 224, 70))
    draw_present(c, 72, 100, 15, 11, (44, 174, 84), (236, 44, 56))

    draw_snowfall(c, rng, 65)
    return "North Pole Aurora Signpost"


def scene_star_of_winter(c: PixelCanvas, rng: random.Random) -> str:
    sky_top, sky_bot = ((6, 10, 38), (28, 38, 88))
    c.sky_gradient(sky_top, sky_bot, 96)
    draw_stars(c, rng, 88, 65)

    # Radiant Christmas Star with long golden rays
    sx, sy = 64, 30
    c.add_glow(sx, sy, 38, (255, 220, 100), 0.42)
    c.add_glow(sx, sy, 16, (255, 248, 190), 0.65)
    # Long cardinal & diagonal rays
    for d in range(1, 28):
        a = max(0.0, 1.0 - d / 28.0)
        col = lerp_color((255, 250, 200), (255, 195, 65), d / 28.0)
        c.blend_px(sx + d, sy, col, a)
        c.blend_px(sx - d, sy, col, a)
        c.blend_px(sx, sy - d, col, a)
        c.blend_px(sx, sy + d, col, a)
        if d < 18:
            c.blend_px(sx + d, sy + d, col, a * 0.7)
            c.blend_px(sx - d, sy + d, col, a * 0.7)
            c.blend_px(sx + d, sy - d, col, a * 0.7)
            c.blend_px(sx - d, sy - d, col, a * 0.7)
    # Downward beam of light onto snowy chapel
    for y in range(sy + 4, 96):
        t = (y - sy) / 66.0
        hw = int(2 + t * 18)
        for x in range(sx - hw, sx + hw + 1):
            falloff = 1.0 - abs(x - sx) / max(1, hw)
            c.blend_px(x, y, (255, 232, 145), 0.14 * falloff * (1.0 - t * 0.4))
    c.circle(sx, sy, 3, (255, 255, 235))

    draw_snow_hills(c, 96, rng)

    # Peaceful snowy village chapel under the star
    c.rect(48, 76, 32, 24, (224, 230, 242))
    c.triangle(45, 77, 64, 64, 83, 77, (242, 248, 255))
    # Steeple
    c.rect(58, 52, 12, 16, (218, 224, 238))
    c.triangle(56, 52, 64, 38, 72, 52, (156, 46, 56))
    c.vline(64, 34, 38, (255, 222, 85))
    c.hline(62, 66, 36, (255, 222, 85))
    # Glowing stained glass window & doorway
    c.add_glow(64, 86, 16, (255, 200, 80), 0.45)
    c.circle(64, 73, 4, (255, 224, 110))
    c.rect(60, 84, 8, 16, (255, 208, 86))
    c.circle(64, 84, 4, (255, 224, 110))
    c.rect(52, 84, 4, 8, (255, 214, 95))
    c.rect(72, 84, 4, 8, (255, 214, 95))

    for tx, th in ((18, 34), (32, 26), (96, 28), (110, 36)):
        draw_pine_tree(c, tx, 98, th, snowy=True)

    draw_snowfall(c, rng, 55)
    return "Silent Night Chapel"


PROCEDURAL_SCENES: list[tuple[str, Callable[[PixelCanvas, random.Random], str]]] = [
    ("christmas_tree", scene_christmas_tree),
    ("cozy_cabin", scene_cozy_cabin),
    ("santas_sleigh", scene_santas_sleigh),
    ("snowman", scene_snowman),
    ("fireplace", scene_fireplace),
    ("gingerbread_house", scene_gingerbread_house),
    ("snow_globe", scene_snow_globe),
    ("holly_wreath", scene_holly_wreath),
    ("north_pole_express", scene_north_pole_express),
    ("winter_lantern", scene_winter_lantern),
    ("candy_cane_lane", scene_candy_cane_lane),
    ("silent_night_chapel", scene_star_of_winter),
]

AI_PROMPTS: list[tuple[str, str]] = [
    ("Cozy Snow Cabin", "A cozy snowy log cabin at night with warm glowing golden windows, chimney smoke, decorated pine trees, and falling snow"),
    ("Starlit Christmas Tree", "A grand decorated Christmas tree glowing with colorful pixel ornaments, golden star topper, and wrapped presents in a snowy village square at night"),
    ("Santa's Moonlit Sleigh", "Santa Claus in his red sleigh pulled by flying reindeer with Rudolph's glowing red nose soaring across a giant full moon over snowy rooftops"),
    ("Jolly Snowman", "A cheerful pixel art snowman wearing a black top hat, red striped scarf, and carrot nose surrounded by snow-covered pines and falling snowflakes at night"),
    ("Crackling Christmas Hearth", "A warm stone fireplace with crackling pixel flames, hung red and green Christmas stockings, evergreen mantel garland, and glowing candles"),
    ("Gingerbread Candy House", "A whimsical gingerbread house covered in white icing, colorful gumdrops, peppermint swirls, and striped candy canes under a starry night sky"),
    ("Magical Snow Globe", "An ornate glass snow globe on a wooden base containing a tiny glowing winter village and Christmas tree with swirling snowflakes"),
    ("Festive Holly Wreath", "A lush evergreen Christmas wreath with bright red holly berries, a big crimson bow, and warm golden fairy lights on a dark wooden door"),
    ("North Pole Express", "A festive red and gold vintage steam train with glowing windows crossing a snowy stone viaduct under the aurora borealis"),
    ("Glowing Winter Lantern", "An antique iron lantern hanging from a snowy pine branch casting a warm golden glow on falling snowflakes in a dark winter forest"),
    ("Santa's Workshop", "Elves' cozy toy workshop at the North Pole with warm glowing windows, snow-covered roof, candy cane signpost, and northern lights"),
    ("Christmas Market Stall", "A festive wooden Christmas market stall strung with warm fairy lights, selling ornaments and hot cocoa in gentle snowfall at night"),
    ("Nutcracker Toy Soldier", "A vibrant red and gold wooden nutcracker soldier standing beside glowing presents and a twinkling Christmas tree"),
    ("Arctic Reindeer Under Aurora", "A majestic reindeer wearing a festive red scarf standing in a snowy pine clearing beneath glowing green and purple northern lights"),
    ("Winter Penguin Carolers", "Cute pixel art penguins wearing Santa hats and colorful scarves singing by a glowing vintage streetlamp in the snow"),
    ("Cozy Cat by the Tree", "A cozy orange tabby cat curled up sleeping on a rug in front of twinkling Christmas tree lights and wrapped gifts"),
    ("Robins on Snowy Holly", "Two plump red-breasted robins perched on a snow-dusted holly branch with bright red berries under a deep twilight sky"),
    ("Frozen Village Skating Pond", "Tiny bundled-up ice skaters gliding on a frozen pond surrounded by glowing Christmas trees and cozy cottages at night"),
    ("Stack of Glowing Presents", "A festive pile of brightly wrapped Christmas gifts with gold and red ribbons glowing softly beside twinkling fairy lights"),
    ("Polar Bear in a Santa Hat", "A friendly white polar bear wearing a red Santa hat and scarf watching colorful northern lights over icy snowdrifts"),
    ("Snowy Red Barn", "A classic red wooden barn with a giant glowing Christmas wreath on the loft door in a peaceful snow-covered meadow at night"),
    ("Steaming Mug of Hot Cocoa", "A festive red mug of hot cocoa topped with melting marshmallows, a peppermint candy cane, and rising steam beside glowing tree lights"),
    ("Christmas Bell & Pine", "Twin gleaming golden Christmas bells tied with a crimson velvet ribbon and evergreen pine sprigs against a starry midnight background"),
    ("Toy Train Around the Tree", "A charming miniature red and green toy train chugging in a circle around wrapped gifts beneath a glowing Christmas tree"),
    ("Snowy Owl on Pine", "A majestic white snowy owl perched on a frost-covered evergreen branch illuminated by a glowing crescent moon and gentle snowfall"),
    ("Elves Wrapping Gifts", "Two cheerful Christmas elves in green hats wrapping colorful presents at a cozy candlelit wooden workbench"),
    ("Gingerbread Man Parade", "Smiling frosted gingerbread cookies with colorful gumdrop buttons standing in front of candy canes and starry night lights"),
    ("Candlelit Church Window", "A glowing Gothic snowy village chapel at midnight with warm amber stained glass windows and a radiant Christmas star overhead"),
    ("Sledding Down Pine Hill", "A wooden red toboggan parked on a moonlit snowy hill overlooking a twinkling Christmas village in the valley below"),
    ("North Pole Lighthouse", "A red-and-white striped snowy lighthouse beaming warm golden light across frozen waters under a starry Christmas sky"),
    ("Fox in Winter Snow", "A cute bright orange fox wearing a tiny green knit scarf sitting in fresh snow under a glowing streetlamp"),
    ("Festive Cookie Plate for Santa", "A cozy plate of decorated Christmas tree cookies and a glass of milk on a wooden table illuminated by fireplace glow"),
]

AI_STYLE_ACCENTS: list[str] = [
    "classic 16-bit SNES holiday RPG pixel art aesthetic",
    "cozy modern indie pixel art style with warm glowing highlights",
    "nostalgic Game Boy Advance festive pixel illustration with rich shading",
    "crisp arcade-era holiday pixel art with bold jewel-tone colors",
]


def postprocess_ai_image(image_bytes: bytes, brightness: float) -> tuple[bytes, bytes]:
    """Resize an AI-generated image cleanly to 128x128 pixel art + LED-matrix version."""
    from PIL import Image, ImageEnhance, ImageFilter

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    # Center-crop to square
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    img = img.crop((left, top, left + side, top + side))

    # Downscale to 128x128 with crisp resampling + gentle sharpen + pixel-art palette feel
    img = img.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    img = img.filter(ImageFilter.UnsharpMask(radius=0.8, percent=135, threshold=2))
    img = ImageEnhance.Color(img).enhance(1.18)
    img = ImageEnhance.Contrast(img).enhance(1.08)

    # Quantize to 64 rich colors and convert back to RGB for authentic crisp pixel art
    img_pixel = img.quantize(colors=64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB")

    # Save full-brightness PNG for web preview
    web_buf = io.BytesIO()
    img_pixel.save(web_buf, format="PNG", optimize=True)
    web_png = web_buf.getvalue()

    # Build LED-matrix brightness/gamma adjusted PNG
    brightness = max(0.1, min(1.0, brightness))
    lut = [clamp(((i / 255.0) ** 1.15) * 255.0 * brightness) for i in range(256)]
    matrix_img = img_pixel.point(lut * 3)
    mat_buf = io.BytesIO()
    matrix_img.save(mat_buf, format="PNG", optimize=True)
    matrix_png = mat_buf.getvalue()

    return web_png, matrix_png


def generate_via_gemini(
    title: str,
    subject: str,
    api_key: str,
    brightness: float,
    rng: random.Random,
) -> tuple[bytes, bytes, str]:
    configured = os.environ.get("GEMINI_IMAGE_MODEL", "").strip()
    # Nano Banana 2 (gemini-3.1-flash-image-preview) -> Nano Banana (gemini-2.5-flash-image)
    models_to_try = [configured] if configured else [
        "gemini-3.1-flash-image-preview",
        "gemini-2.5-flash-image",
    ]

    style_accent = rng.choice(AI_STYLE_ACCENTS)
    prompt = (
        f"Create a crisp 128x128-style {style_accent} illustration of: {subject}. "
        "Designed specifically for a 128x128 square RGB LED matrix display: "
        "bold readable pixel silhouettes, vibrant festive reds/greens/golds, rich dark night background "
        "for high LED contrast (avoid large washed-out white areas), centered full-bleed square composition, "
        "strictly no text, no letters, no watermark, no border or frame."
    )

    last_err: Optional[Exception] = None
    for model in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["IMAGE"],
                    "imageConfig": {"aspectRatio": "1:1"},
                },
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            for cand in data.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        raw_bytes = base64.b64decode(inline["data"])
                        web_png, mat_png = postprocess_ai_image(raw_bytes, brightness)
                        label = "Nano Banana 2" if "3.1" in model else "Nano Banana"
                        return web_png, mat_png, f"{label} ({model})"

            last_err = RuntimeError(f"Model {model} returned no inline image data: {str(data)[:240]}")
        except Exception as exc:
            print(f"[warn] Gemini model '{model}' failed: {exc}", file=sys.stderr)
            last_err = exc

    raise RuntimeError(f"All Gemini Nano Banana models failed: {last_err}")


def generate_via_openai(title: str, subject: str, api_key: str, brightness: float) -> tuple[bytes, bytes, str]:
    model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1").strip() or "gpt-image-1"
    prompt = (
        f"Crisp 16-bit retro pixel art illustration of {subject}. "
        "Designed for a 128x128 RGB LED matrix display: clean bold pixel shapes, "
        "vibrant festive Christmas colors, dark high-contrast background, centered composition, no text, no border."
    )
    url = "https://api.openai.com/v1/images/generations"
    body: dict[str, object] = {
        "model": model,
        "prompt": prompt,
        "size": "1024x1024",
        "n": 1,
    }
    if model.startswith("dall-e"):
        body["response_format"] = "b64_json"

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    item = data["data"][0]
    if "b64_json" in item:
        raw_bytes = base64.b64decode(item["b64_json"])
    elif "url" in item:
        with urllib.request.urlopen(item["url"], timeout=60) as img_resp:
            raw_bytes = img_resp.read()
    else:
        raise RuntimeError("OpenAI response did not include image data")

    web_png, mat_png = postprocess_ai_image(raw_bytes, brightness)
    return web_png, mat_png, f"openai ({model})"


def generate_procedural(
    scene_name: Optional[str],
    last_scene: Optional[str],
    brightness: float,
    seed: Optional[int] = None,
) -> tuple[bytes, bytes, str, str]:
    rng = random.Random(seed)
    if scene_name:
        matches = [(k, fn) for k, fn in PROCEDURAL_SCENES if k == scene_name]
        if not matches:
            available = ", ".join(k for k, _ in PROCEDURAL_SCENES)
            raise ValueError(f"Unknown scene '{scene_name}'. Available: {available}")
        key, fn = matches[0]
    else:
        candidates = [(k, fn) for k, fn in PROCEDURAL_SCENES if k != last_scene] or PROCEDURAL_SCENES
        key, fn = rng.choice(candidates)

    canvas = PixelCanvas(WIDTH, HEIGHT)
    title = fn(canvas, rng)
    web_png = canvas.to_png_bytes()
    mat_png = canvas.copy_scaled_for_matrix(brightness=brightness).to_png_bytes()
    return web_png, mat_png, title, key


def build_index_html(meta: dict) -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Christmas 128×128 LED Matrix Feed</title>
  <style>
    :root {
      --bg: #080d1a;
      --panel: #11192e;
      --border: #233356;
      --text: #eef4ff;
      --muted: #93a7cc;
      --gold: #ffd45a;
      --red: #ff5468;
      --green: #4de08a;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: radial-gradient(circle at top, #132247 0%, var(--bg) 60%);
      color: var(--text);
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 28px 16px 48px;
    }
    header {
      text-align: center;
      margin-bottom: 24px;
    }
    h1 {
      margin: 0 0 6px;
      font-size: clamp(1.5rem, 3vw, 2.2rem);
      letter-spacing: 0.02em;
    }
    .subtitle {
      color: var(--muted);
      font-size: 0.95rem;
      margin: 0;
    }
    .main-card {
      background: rgba(17, 25, 46, 0.92);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 24px;
      max-width: 720px;
      width: 100%;
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.5);
    }
    .stage-wrap {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 16px;
    }
    .matrix-frame {
      position: relative;
      width: min(384px, 100%);
      aspect-ratio: 1 / 1;
      background: #000;
      border-radius: 12px;
      padding: 10px;
      border: 2px solid #2b3c63;
      box-shadow: 0 0 40px rgba(255, 212, 90, 0.12), inset 0 0 18px rgba(0,0,0,0.8);
    }
    .matrix-screen {
      position: relative;
      width: 100%;
      height: 100%;
      overflow: hidden;
      border-radius: 4px;
    }
    #live-img {
      width: 100%;
      height: 100%;
      display: block;
      image-rendering: pixelated;
      image-rendering: crisp-edges;
    }
    .led-grid {
      position: absolute;
      inset: 0;
      pointer-events: none;
      opacity: 0;
      transition: opacity 0.2s ease;
      background-image:
        radial-gradient(circle, transparent 48%, rgba(0, 0, 0, 0.65) 75%);
      background-size: calc(100% / 128) calc(100% / 128);
    }
    .led-grid.active { opacity: 1; }
    .panel-seams {
      position: absolute;
      inset: 0;
      pointer-events: none;
      opacity: 0;
      transition: opacity 0.2s ease;
    }
    .panel-seams.active { opacity: 1; }
    .panel-seams::before {
      content: "";
      position: absolute;
      left: 50%;
      top: 0;
      bottom: 0;
      width: 1px;
      background: rgba(255, 255, 255, 0.22);
    }
    .panel-seams::after {
      content: "";
      position: absolute;
      top: 50%;
      left: 0;
      right: 0;
      height: 1px;
      background: rgba(255, 255, 255, 0.22);
    }
    .controls {
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      gap: 10px;
    }
    button, .pill-link {
      background: #1b2948;
      color: var(--text);
      border: 1px solid #334a7d;
      border-radius: 999px;
      padding: 7px 14px;
      font-size: 0.85rem;
      cursor: pointer;
      text-decoration: none;
      transition: background 0.15s, border-color 0.15s;
    }
    button:hover, .pill-link:hover {
      background: #253860;
      border-color: var(--gold);
    }
    button.active {
      background: #2b4475;
      border-color: var(--gold);
      color: var(--gold);
    }
    .meta-grid {
      margin-top: 20px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 10px;
    }
    .meta-item {
      background: rgba(8, 13, 26, 0.6);
      border: 1px solid #1e2d4d;
      border-radius: 10px;
      padding: 10px 12px;
    }
    .meta-label {
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
    }
    .meta-value {
      margin-top: 4px;
      font-size: 0.95rem;
      font-weight: 600;
      word-break: break-word;
    }
    .history-section {
      margin-top: 28px;
      max-width: 720px;
      width: 100%;
    }
    .history-section h2 {
      font-size: 1.05rem;
      margin: 0 0 12px;
      color: var(--muted);
      font-weight: 600;
    }
    .history-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
      gap: 10px;
    }
    .thumb {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 6px;
      cursor: pointer;
      transition: transform 0.15s, border-color 0.15s;
      text-align: center;
    }
    .thumb:hover {
      transform: translateY(-2px);
      border-color: var(--gold);
    }
    .thumb img {
      width: 100%;
      aspect-ratio: 1 / 1;
      display: block;
      border-radius: 4px;
      image-rendering: pixelated;
    }
    .thumb span {
      display: block;
      margin-top: 5px;
      font-size: 0.7rem;
      color: var(--muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    footer {
      margin-top: 32px;
      color: var(--muted);
      font-size: 0.8rem;
      text-align: center;
    }
  </style>
</head>
<body>
  <header>
    <h1>🎄 Christmas 128×128 Matrix</h1>
    <p class="subtitle">Auto-generated 128×128 pixel art hourly (09:00–19:00 GMT/UTC) for Pimoroni Interstate 75 W (2×2 64×64 HUB75)</p>
  </header>

  <main class="main-card">
    <div class="stage-wrap">
      <div class="matrix-frame">
        <div class="matrix-screen">
          <img id="live-img" src="latest.png" alt="Latest 128x128 Christmas Pixel Art" />
          <div id="led-grid" class="led-grid active"></div>
          <div id="panel-seams" class="panel-seams"></div>
        </div>
      </div>

      <div class="controls">
        <button id="btn-led" class="active" type="button">LED Dot Grid</button>
        <button id="btn-seams" type="button">2×2 Panel Seams</button>
        <button id="btn-matrix-mode" type="button">Preview Matrix Brightness</button>
        <a class="pill-link" href="latest.png" target="_blank">latest.png</a>
        <a class="pill-link" href="matrix.png" target="_blank">matrix.png</a>
        <a class="pill-link" href="meta.json" target="_blank">meta.json</a>
      </div>
    </div>

    <div class="meta-grid">
      <div class="meta-item">
        <div class="meta-label">Current Scene</div>
        <div class="meta-value" id="meta-title">Loading…</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Updated</div>
        <div class="meta-value" id="meta-time">—</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Generator</div>
        <div class="meta-value" id="meta-gen">—</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Frame ID</div>
        <div class="meta-value" id="meta-id">—</div>
      </div>
    </div>
  </main>

  <section class="history-section">
    <h2>Recent Frames (click to preview)</h2>
    <div class="history-grid" id="history-grid"></div>
  </section>

  <footer>
    Auto-checks for new art every 60 seconds · Endpoint for Interstate 75 W: <code>meta.json</code> &amp; <code>matrix.png</code>
  </footer>

  <script>
    let useMatrixPreview = false;
    let currentMeta = null;

    const liveImg = document.getElementById("live-img");
    const ledGrid = document.getElementById("led-grid");
    const panelSeams = document.getElementById("panel-seams");
    const btnLed = document.getElementById("btn-led");
    const btnSeams = document.getElementById("btn-seams");
    const btnMatrix = document.getElementById("btn-matrix-mode");

    btnLed.addEventListener("click", () => {
      ledGrid.classList.toggle("active");
      btnLed.classList.toggle("active");
    });

    btnSeams.addEventListener("click", () => {
      panelSeams.classList.toggle("active");
      btnSeams.classList.toggle("active");
    });

    btnMatrix.addEventListener("click", () => {
      useMatrixPreview = !useMatrixPreview;
      btnMatrix.classList.toggle("active", useMatrixPreview);
      if (currentMeta) {
        liveImg.src = (useMatrixPreview ? "matrix.png" : "latest.png") + "?v=" + encodeURIComponent(currentMeta.id);
      }
    });

    async function refreshFeed() {
      try {
        const res = await fetch("meta.json?t=" + Date.now(), { cache: "no-store" });
        if (!res.ok) return;
        const meta = await res.json();
        const changed = !currentMeta || currentMeta.id !== meta.id;
        currentMeta = meta;

        document.getElementById("meta-title").textContent = meta.title || "Christmas Pixel Art";
        document.getElementById("meta-gen").textContent = meta.generator || "procedural";
        document.getElementById("meta-id").textContent = (meta.id || "").slice(0, 12);
        if (meta.timestamp_utc) {
          const dt = new Date(meta.timestamp_utc);
          document.getElementById("meta-time").textContent = dt.toLocaleString();
        }

        if (changed) {
          liveImg.src = (useMatrixPreview ? "matrix.png" : "latest.png") + "?v=" + encodeURIComponent(meta.id);
        }

        const grid = document.getElementById("history-grid");
        grid.innerHTML = "";
        (meta.history || []).forEach((item) => {
          const card = document.createElement("div");
          card.className = "thumb";
          card.title = item.title + " (" + item.timestamp_utc + ")";
          const img = document.createElement("img");
          img.src = item.file;
          img.alt = item.title;
          const label = document.createElement("span");
          label.textContent = item.title;
          card.appendChild(img);
          card.appendChild(label);
          card.addEventListener("click", () => {
            liveImg.src = item.file;
            document.getElementById("meta-title").textContent = item.title + " (History)";
          });
          grid.appendChild(card);
        });
      } catch (err) {
        console.warn("Could not refresh meta.json:", err);
      }
    }

    refreshFeed();
    setInterval(refreshFeed, 60000);
  </script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate 128x128 Christmas pixel art for Interstate 75 W.")
    parser.add_argument("--out", default="site", help="Output site directory (default: site)")
    parser.add_argument(
        "--mode",
        default=os.environ.get("GENERATOR_MODE", "auto"),
        choices=["auto", "gemini", "openai", "procedural"],
        help="Generation backend (default: auto)",
    )
    parser.add_argument("--scene", default=None, help="Optional procedural scene key override")
    parser.add_argument(
        "--brightness",
        type=float,
        default=float(os.environ.get("MATRIX_BRIGHTNESS", "0.65")),
        help="LED matrix brightness scale 0.1-1.0 (default: 0.65)",
    )
    parser.add_argument("--seed", type=int, default=None, help="Optional RNG seed for reproducible testing")
    args = parser.parse_args()

    out_dir = Path(args.out)
    history_dir = out_dir / "history"
    out_dir.mkdir(parents=True, exist_ok=True)
    history_dir.mkdir(parents=True, exist_ok=True)

    # Load existing metadata to preserve rolling history & avoid repeating the same scene twice
    meta_path = out_dir / "meta.json"
    existing_history: list[dict] = []
    last_scene: Optional[str] = None
    if meta_path.exists():
        try:
            old_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            existing_history = old_meta.get("history", [])
            last_scene = old_meta.get("scene")
        except Exception:
            pass

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()

    web_png: Optional[bytes] = None
    mat_png: Optional[bytes] = None
    title = ""
    scene_key = ""
    generator_name = "procedural"

    # Choose AI prompt (avoid repeating previous title)
    rng = random.Random(args.seed)
    ai_candidates = [p for p in AI_PROMPTS if p[0] != last_scene] or AI_PROMPTS
    ai_title, ai_subject = rng.choice(ai_candidates)

    if args.mode in ("auto", "gemini") and gemini_key and not args.scene:
        try:
            web_png, mat_png, generator_name = generate_via_gemini(
                ai_title, ai_subject, gemini_key, args.brightness, rng
            )
            title = ai_title
            scene_key = ai_title
        except Exception as exc:
            print(f"[warn] Gemini generation failed ({exc}); falling back...", file=sys.stderr)
            if args.mode == "gemini":
                raise

    if web_png is None and args.mode in ("auto", "openai") and openai_key and not args.scene:
        try:
            web_png, mat_png, generator_name = generate_via_openai(ai_title, ai_subject, openai_key, args.brightness)
            title = ai_title
            scene_key = ai_title
        except Exception as exc:
            print(f"[warn] OpenAI generation failed ({exc}); falling back...", file=sys.stderr)
            if args.mode == "openai":
                raise

    if web_png is None:
        web_png, mat_png, title, scene_key = generate_procedural(
            scene_name=args.scene,
            last_scene=last_scene,
            brightness=args.brightness,
            seed=args.seed,
        )
        generator_name = "procedural"

    assert web_png is not None and mat_png is not None

    now = datetime.datetime.now(datetime.timezone.utc)
    timestamp_utc = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    frame_hash = hashlib.sha256(mat_png).hexdigest()[:12]
    frame_id = f"{now.strftime('%Y%m%d%H%M%S')}-{frame_hash[:6]}"

    # Write main outputs
    (out_dir / "latest.png").write_bytes(web_png)
    (out_dir / "matrix.png").write_bytes(mat_png)

    hist_filename = f"{frame_id}.png"
    (history_dir / hist_filename).write_bytes(web_png)

    new_entry = {
        "id": frame_id,
        "title": title,
        "scene": scene_key,
        "generator": generator_name,
        "timestamp_utc": timestamp_utc,
        "file": f"history/{hist_filename}",
    }

    # Prepend and prune rolling history
    history = [new_entry] + [h for h in existing_history if h.get("id") != frame_id]
    history = history[:MAX_HISTORY]

    keep_files = {Path(h["file"]).name for h in history if h.get("file")}
    for old_file in history_dir.glob("*.png"):
        if old_file.name not in keep_files:
            try:
                old_file.unlink()
            except OSError:
                pass

    meta = {
        "id": frame_id,
        "sha256": frame_hash,
        "title": title,
        "scene": scene_key,
        "generator": generator_name,
        "timestamp_utc": timestamp_utc,
        "width": WIDTH,
        "height": HEIGHT,
        "brightness": args.brightness,
        "latest_url": "latest.png",
        "matrix_url": "matrix.png",
        "history": history,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    # Write webpage and .nojekyll (so GitHub Pages serves everything cleanly)
    (out_dir / "index.html").write_text(build_index_html(meta), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Generated '{title}' [{generator_name}] -> {out_dir / 'latest.png'} ({len(web_png)} B) & matrix.png ({len(mat_png)} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
