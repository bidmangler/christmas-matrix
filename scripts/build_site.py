#!/usr/bin/env python3
"""
Build the GitHub Pages Christmas 128x128 LED Matrix site from exported Canva PNG frames.

Zero external dependencies (Python standard library only).
Reads 128x128 PNGs from ./canva_frames/ (using manifest.json if present, plus any
extra *.png files added to the folder), produces LED-matrix brightness/gamma-tuned
versions alongside the full-brightness web previews, and writes:
  - site/frames/<id>_web.png     : full-brightness 128x128 RGB PNG
  - site/frames/<id>_matrix.png  : LED-matrix brightness-tuned 128x128 RGB PNG
  - site/latest.png              : active frame (full brightness)
  - site/matrix.png              : active frame (LED-matrix tuned)
  - site/meta.json               : playlist + active frame metadata for the Interstate 75 W
  - site/index.html              : live gallery & 10-minute auto-rotating web viewer
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import struct
import time
import zlib
from pathlib import Path

WIDTH = 128
HEIGHT = 128
ROTATE_SECONDS = 300  # 5 minutes


def clamp(v: float, lo: int = 0, hi: int = 255) -> int:
    if v < lo:
        return lo
    if v > hi:
        return hi
    return int(round(v))


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_rgb(png_bytes: bytes) -> tuple[int, int, bytearray]:
    """Decode a standard non-interlaced 8-bit RGB/RGBA/Palette PNG into raw RGB bytes."""
    if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Not a valid PNG file")

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    idat_parts: list[bytes] = []
    palette: Optional[bytes] = None

    while pos < len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        ctype = png_bytes[pos + 4 : pos + 8]
        cdata = png_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length

        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _cm, _fm, interlace = struct.unpack(">IIBBBBB", cdata)
        elif ctype == b"PLTE":
            palette = cdata
        elif ctype == b"IDAT":
            idat_parts.append(cdata)
        elif ctype == b"IEND":
            break

    if bit_depth != 8 or interlace != 0:
        raise ValueError(f"Unsupported PNG format (bit_depth={bit_depth}, interlace={interlace})")

    if color_type == 2:
        bpp = 3
    elif color_type == 6:
        bpp = 4
    elif color_type == 3:
        bpp = 1
        if palette is None:
            raise ValueError("Indexed PNG missing PLTE chunk")
    elif color_type == 0:
        bpp = 1
    else:
        raise ValueError(f"Unsupported PNG color_type={color_type}")

    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * bpp
    prev_row = bytearray(stride)
    rgb = bytearray(width * height * 3)

    in_pos = 0
    for y in range(height):
        flt = raw[in_pos]
        in_pos += 1
        row = bytearray(raw[in_pos : in_pos + stride])
        in_pos += stride

        if flt == 1:  # Sub
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif flt == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev_row[i]) & 0xFF
        elif flt == 3:  # Average
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev_row[i]) >> 1)) & 0xFF
        elif flt == 4:  # Paeth
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(a, b, c)) & 0xFF
        elif flt != 0:
            raise ValueError(f"Unsupported PNG filter type {flt}")

        out_base = y * width * 3
        if color_type == 2:
            rgb[out_base : out_base + width * 3] = row
        elif color_type == 6:
            for x in range(width):
                si = x * 4
                di = out_base + x * 3
                a = row[si + 3] / 255.0
                rgb[di] = clamp(row[si] * a)
                rgb[di + 1] = clamp(row[si + 1] * a)
                rgb[di + 2] = clamp(row[si + 2] * a)
        elif color_type == 3:
            assert palette is not None
            for x in range(width):
                idx = row[x] * 3
                di = out_base + x * 3
                rgb[di] = palette[idx]
                rgb[di + 1] = palette[idx + 1]
                rgb[di + 2] = palette[idx + 2]
        elif color_type == 0:
            for x in range(width):
                v = row[x]
                di = out_base + x * 3
                rgb[di] = v
                rgb[di + 1] = v
                rgb[di + 2] = v

        prev_row = row

    return width, height, rgb


def encode_png_rgb(width: int, height: int, rgb: bytearray) -> bytes:
    """Encode raw RGB bytes as standard 8-bit non-interlaced RGB PNG (100% pngdec-compatible)."""
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)  # Filter None
        start = y * stride
        raw.extend(rgb[start : start + stride])

    def chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def scale_rgb_for_matrix(rgb: bytearray, brightness: float = 1.0, gamma: float = 1.15) -> bytearray:
    """Apply LED-matrix brightness and gamma curve (passes through 100% unmodified at 1.0)."""
    brightness = max(0.1, min(1.0, brightness))
    if brightness >= 0.999:
        return bytearray(rgb)
    lut = bytes(clamp(((i / 255.0) ** gamma) * 255.0 * brightness) for i in range(256))
    return bytearray(lut[b] for b in rgb)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "frame"


def load_frames(frames_dir: Path) -> tuple[list[dict], str]:
    manifest_path = frames_dir / "manifest.json"
    entries: list[dict] = []
    seen_files: set[str] = set()
    folder_url = ""

    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        folder_url = manifest.get("folder_url", "")
        for item in manifest.get("frames", []):
            fname = item.get("file", "")
            fpath = frames_dir / fname
            if fname and fpath.exists():
                entries.append(
                    {
                        "id": item.get("id") or slugify(fpath.stem),
                        "title": item.get("title") or fpath.stem.replace("_", " ").title(),
                        "file": fname,
                        "canva_id": item.get("canva_id", ""),
                        "canva_url": item.get("canva_url", ""),
                    }
                )
                seen_files.add(fname)

    # Also auto-include any extra *.png files dropped directly into canva_frames/
    for extra in sorted(frames_dir.glob("*.png")):
        if extra.name not in seen_files:
            entries.append(
                {
                    "id": slugify(extra.stem),
                    "title": re.sub(r"^\d+[_-]+", "", extra.stem).replace("_", " ").replace("-", " ").title(),
                    "file": extra.name,
                    "canva_id": "",
                    "canva_url": "",
                }
            )
            seen_files.add(extra.name)

    if not entries:
        raise FileNotFoundError(f"No 128x128 PNG frames found in {frames_dir}")

    return entries, folder_url


def build_index_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Christmas 128×128 LED Matrix · Canva Pixel Art</title>
  <style>
    :root {
      --bg: #080d1a;
      --panel: #11192e;
      --border: #233356;
      --text: #eef4ff;
      --muted: #93a7cc;
      --gold: #ffd45a;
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
      max-width: 760px;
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
      box-shadow: 0 0 40px rgba(255, 212, 90, 0.14), inset 0 0 18px rgba(0,0,0,0.8);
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
      background-image: radial-gradient(circle, transparent 48%, rgba(0, 0, 0, 0.65) 75%);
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
      background: rgba(255, 255, 255, 0.25);
    }
    .panel-seams::after {
      content: "";
      position: absolute;
      top: 50%;
      left: 0;
      right: 0;
      height: 1px;
      background: rgba(255, 255, 255, 0.25);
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
    .meta-value a {
      color: var(--gold);
      text-decoration: none;
    }
    .meta-value a:hover { text-decoration: underline; }
    .gallery-section {
      margin-top: 28px;
      max-width: 760px;
      width: 100%;
    }
    .gallery-section h2 {
      font-size: 1.05rem;
      margin: 0 0 12px;
      color: var(--muted);
      font-weight: 600;
    }
    .gallery-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(108px, 1fr));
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
    .thumb.current {
      border-color: var(--gold);
      box-shadow: 0 0 16px rgba(255, 212, 90, 0.25);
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
      font-size: 0.72rem;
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
    <p class="subtitle">Canva 128×128 pixel art rotating every 5 minutes (08:00–23:00) on Pimoroni Interstate 75 W (2×2 64×64 HUB75)</p>
  </header>

  <main class="main-card">
    <div class="stage-wrap">
      <div class="matrix-frame">
        <div class="matrix-screen">
          <img id="live-img" src="latest.png" alt="Christmas 128x128 Pixel Art" />
          <div id="led-grid" class="led-grid active"></div>
          <div id="panel-seams" class="panel-seams"></div>
        </div>
      </div>

      <div class="controls">
        <button id="btn-led" class="active" type="button">LED Dot Grid</button>
        <button id="btn-seams" type="button">2×2 Panel Seams</button>
        <button id="btn-matrix-mode" type="button">Preview Matrix Brightness</button>
        <button id="btn-live" class="active" type="button">Live 5-Min Sync</button>
        <a class="pill-link" href="meta.json" target="_blank">meta.json</a>
      </div>
    </div>

    <div class="meta-grid">
      <div class="meta-item">
        <div class="meta-label">Current Scene</div>
        <div class="meta-value" id="meta-title">Loading…</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Next Rotation</div>
        <div class="meta-value" id="meta-countdown">—</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Source</div>
        <div class="meta-value" id="meta-source">Canva Pack</div>
      </div>
      <div class="meta-item">
        <div class="meta-label">Playlist</div>
        <div class="meta-value" id="meta-count">—</div>
      </div>
    </div>
  </main>

  <section class="gallery-section">
    <h2>Canva Pixel-Art Collection (click any frame to preview)</h2>
    <div class="gallery-grid" id="gallery-grid"></div>
  </section>

  <footer>
    Interstate 75 W endpoint: <code>meta.json</code> &amp; <code>frames/&lt;id&gt;_matrix.png</code> (rotates every 5 minutes, active 08:00–23:00)
  </footer>

  <script>
    let useMatrixPreview = false;
    let liveSync = true;
    let selectedIndex = 0;
    let currentMeta = null;

    const liveImg = document.getElementById("live-img");
    const ledGrid = document.getElementById("led-grid");
    const panelSeams = document.getElementById("panel-seams");
    const btnLed = document.getElementById("btn-led");
    const btnSeams = document.getElementById("btn-seams");
    const btnMatrix = document.getElementById("btn-matrix-mode");
    const btnLive = document.getElementById("btn-live");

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
      renderSelected();
    });

    btnLive.addEventListener("click", () => {
      liveSync = true;
      btnLive.classList.add("active");
      syncToClock();
    });

    function getClockIndex() {
      if (!currentMeta || !currentMeta.playlist || !currentMeta.playlist.length) return 0;
      const step = currentMeta.rotate_seconds || 300;
      return Math.floor(Date.now() / (step * 1000)) % currentMeta.playlist.length;
    }

    function renderSelected() {
      if (!currentMeta || !currentMeta.playlist || !currentMeta.playlist.length) return;
      const item = currentMeta.playlist[selectedIndex] || currentMeta.playlist[0];
      const url = useMatrixPreview ? item.matrix_url : item.web_url;
      liveImg.src = url + "?v=" + encodeURIComponent(currentMeta.version || "");
      document.getElementById("meta-title").textContent = item.title;

      const srcEl = document.getElementById("meta-source");
      if (item.canva_url) {
        srcEl.innerHTML = '<a href="' + item.canva_url + '" target="_blank" rel="noopener">Open in Canva ↗</a>';
      } else {
        srcEl.textContent = "Canva Pack";
      }

      document.getElementById("meta-count").textContent =
        (selectedIndex + 1) + " / " + currentMeta.playlist.length + " frames";

      document.querySelectorAll(".thumb").forEach((el, idx) => {
        el.classList.toggle("current", idx === selectedIndex);
      });
    }

    function syncToClock() {
      if (!currentMeta || !liveSync) return;
      const idx = getClockIndex();
      if (idx !== selectedIndex || !liveImg.dataset.loaded) {
        selectedIndex = idx;
        liveImg.dataset.loaded = "1";
        renderSelected();
      }
    }

    function updateCountdown() {
      if (!currentMeta) return;
      const step = currentMeta.rotate_seconds || 300;
      const rem = step - (Math.floor(Date.now() / 1000) % step);
      const mins = Math.floor(rem / 60);
      const secs = String(rem % 60).padStart(2, "0");
      document.getElementById("meta-countdown").textContent = mins + "m " + secs + "s";
      if (liveSync) syncToClock();
    }

    async function loadMeta() {
      try {
        const res = await fetch("meta.json?t=" + Date.now(), { cache: "no-store" });
        if (!res.ok) return;
        currentMeta = await res.json();

        const grid = document.getElementById("gallery-grid");
        grid.innerHTML = "";
        (currentMeta.playlist || []).forEach((item, idx) => {
          const card = document.createElement("div");
          card.className = "thumb";
          card.title = item.title;
          const img = document.createElement("img");
          img.src = item.web_url;
          img.alt = item.title;
          const label = document.createElement("span");
          label.textContent = item.title;
          card.appendChild(img);
          card.appendChild(label);
          card.addEventListener("click", () => {
            liveSync = false;
            btnLive.classList.remove("active");
            selectedIndex = idx;
            renderSelected();
          });
          grid.appendChild(card);
        });

        selectedIndex = getClockIndex();
        renderSelected();
        updateCountdown();
      } catch (err) {
        console.warn("Could not load meta.json:", err);
      }
    }

    loadMeta();
    setInterval(updateCountdown, 1000);
    setInterval(loadMeta, 300000);
  </script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GitHub Pages site from Canva 128x128 pixel-art PNGs.")
    parser.add_argument("--frames", default="canva_frames", help="Input Canva frames directory (default: canva_frames)")
    parser.add_argument("--out", default="site", help="Output site directory (default: site)")
    parser.add_argument(
        "--brightness",
        type=float,
        default=float(os.environ.get("MATRIX_BRIGHTNESS", "1.0")),
        help="LED matrix brightness scale 0.1-1.0 (default: 1.0 = 100%%)",
    )
    parser.add_argument(
        "--rotate-seconds",
        type=int,
        default=int(os.environ.get("ROTATE_SECONDS", str(ROTATE_SECONDS))),
        help="Rotation interval in seconds (default: 300 = 5 minutes)",
    )
    args = parser.parse_args()

    frames_dir = Path(args.frames)
    out_dir = Path(args.out)
    out_frames = out_dir / "frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_frames.mkdir(parents=True, exist_ok=True)

    entries, folder_url = load_frames(frames_dir)
    playlist: list[dict] = []
    version_hasher = hashlib.sha256()

    for entry in entries:
        src_path = frames_dir / entry["file"]
        raw_png = src_path.read_bytes()
        w, h, rgb = decode_png_rgb(raw_png)
        if w != WIDTH or h != HEIGHT:
            raise ValueError(f"{src_path.name} must be {WIDTH}x{HEIGHT}, got {w}x{h}")

        web_png = encode_png_rgb(w, h, rgb)
        matrix_rgb = scale_rgb_for_matrix(rgb, brightness=args.brightness)
        matrix_png = encode_png_rgb(w, h, matrix_rgb)

        fid = entry["id"]
        web_rel = f"frames/{fid}_web.png"
        mat_rel = f"frames/{fid}_matrix.png"
        (out_dir / web_rel).write_bytes(web_png)
        (out_dir / mat_rel).write_bytes(matrix_png)

        frame_sha = hashlib.sha256(matrix_png).hexdigest()[:10]
        version_hasher.update(f"{fid}:{frame_sha};".encode("utf-8"))

        playlist.append(
            {
                "id": fid,
                "sha": frame_sha,
                "title": entry["title"],
                "web_url": web_rel,
                "matrix_url": mat_rel,
                "canva_id": entry["canva_id"],
                "canva_url": entry["canva_url"],
            }
        )
        print(f"Prepared {fid}: web={len(web_png)}B, matrix={len(matrix_png)}B")

    now = datetime.datetime.now(datetime.timezone.utc)
    active_index = (int(time.time()) // max(1, args.rotate_seconds)) % len(playlist)
    active = playlist[active_index]

    # Also write latest.png & matrix.png for direct single-image access
    (out_dir / "latest.png").write_bytes((out_dir / active["web_url"]).read_bytes())
    (out_dir / "matrix.png").write_bytes((out_dir / active["matrix_url"]).read_bytes())

    meta = {
        "version": version_hasher.hexdigest()[:12],
        "id": active["id"],
        "title": active["title"],
        "active_index": active_index,
        "rotate_seconds": args.rotate_seconds,
        "brightness": args.brightness,
        "generator": "canva",
        "canva_folder_url": folder_url,
        "timestamp_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "width": WIDTH,
        "height": HEIGHT,
        "latest_url": "latest.png",
        "matrix_url": "matrix.png",
        "playlist": playlist,
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (out_dir / "index.html").write_text(build_index_html(), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Built site with {len(playlist)} Canva frames (version={meta['version']}, active={active['title']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
