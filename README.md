# 🎄 Christmas 128×128 LED Matrix (Canva + GitHub Pages + Pimoroni Interstate 75 W)

Publishes a curated **36-design Canva 128×128 Christmas pixel-art pack** (6 hours of variety) to **GitHub Pages**, and rotates through them **every 10 minutes on the dot, 24/7** over Wi-Fi on a **Pimoroni Interstate 75 W (RP2350)** driving four **64×64 HUB75 LED matrix panels** in a **2×2 (128×128)** array.

## How It Works

<p align="center">
  <img src="docs/system-infographic.png" alt="How the Christmas 128×128 LED Matrix Works" width="520" />
</p>

1. **Canva Pixel-Art Pack (`canva_frames/`)**
   - All 36 square 16-bit Christmas pixel-art designs live in your Canva folder **`Christmas Matrix 128x128`** and are exported directly at `128×128` lossless RGB PNG into `canva_frames/`.
   - **Easy top-ups anytime**: Ask Antigravity to generate more designs in Canva (or drop your own square designs into your **`Christmas Matrix 128x128`** Canva folder and ask to sync it), commit, and push — both the webpage and your Interstate 75 W pick up the new frames automatically!

2. **GitHub Actions & GitHub Pages (`.github/workflows/generate-and-deploy.yml`)**
   - Runs `scripts/build_site.py` (100% Python standard library — zero external dependencies) whenever you push to `main` (and hourly at `:07`).
   - Generates both full-brightness web PNGs (`frames/<id>_web.png`) and LED-matrix-tuned PNGs (`frames/<id>_matrix.png`, scaled to 65% brightness with a gentle gamma curve for vibrant HUB75 colors and safe power draw).
   - Publishes `meta.json` (full playlist + `rotate_seconds: 600`) and a live preview webpage (`index.html` with LED dot-grid toggle, 2×2 seam toggle, countdown timer, and Canva links) to the squashed `gh-pages` branch.

3. **Pimoroni Interstate 75 W (RP2350) (`interstate75w/`)**
   - `main.py` connects to Wi-Fi, fetches `meta.json`, and advances to the next Canva frame **every 10 minutes on its own clock** — completely immune to GitHub Actions cron jitter, 24/7 even when your laptop is off!
   - Re-checks `meta.json` every 30 minutes (or whenever you press Button A) so any Canva top-ups appear automatically.
   - **Button A**: Refresh playlist and skip to the next Christmas frame immediately.
   - **Button B**: Toggle display sleep / wake (blank screen at night).

---

## Step 1: GitHub Pages Setup

1. Push `main` to GitHub (the **Publish Canva Christmas 128x128 Matrix** workflow runs automatically and publishes to `gh-pages`).
2. Confirm **Settings → Pages** is set to **Deploy from a branch → `gh-pages` / `/ (root)`**.
3. *(Optional)* Under **Settings → Secrets and variables → Actions → Variables**, set `MATRIX_BRIGHTNESS` (default `0.65`, range `0.1`–`1.0`) or `ROTATE_SECONDS` (default `600`).

---

## Step 2: Upload to Your Interstate 75 W in Thonny

> **Power Supply Reminder:** Four 64×64 HUB75 panels (16,384 RGB LEDs) require an external **5V power supply** (e.g., 5V 10A+) connected to the panels / Interstate 75 W screw terminals.

1. Open `interstate75w/config.example.py` in **Thonny**, update `WIFI_SSID`, `WIFI_PASSWORD`, `WIFI_COUNTRY`, and `BASE_URL` (`https://YOUR_USERNAME.github.io/christmas-matrix`), and save it to the board as **`config.py`**.
2. Open `interstate75w/main.py` in **Thonny** and save it to the board as **`main.py`**.
3. Click **Run** (or power-cycle). It immediately shows the cached image on boot, connects to Wi-Fi, downloads your Canva frames one by one every 10 minutes, and runs 24/7!

*(A standalone procedural pixel-art generator is also kept in `scripts/generate_christmas_art.py` if you ever want to use it offline.)*
