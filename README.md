# 🎄 Christmas 128×128 LED Matrix (Canva + GitHub Pages + Pimoroni Interstate 75 W)

Publishes a curated **60-design 128×128 Christmas pixel-art pack** (5 hours of variety at 5-minute intervals, including 12 New Zealand Christmas scenes) to **GitHub Pages**, and rotates through them **every 5 minutes on the dot from 08:00 to 23:00** over Wi-Fi on a **Pimoroni Interstate 75 W (RP2350)** driving four **64×64 HUB75 LED matrix panels** in a **2×2 (128×128)** array.

## How It Works

<p align="center">
  <img src="docs/system-infographic.png" alt="How the Christmas 128×128 LED Matrix Works" width="520" />
</p>

1. **Canva Pixel-Art Pack (`canva_frames/`)**
   - All 60 square 16-bit Christmas pixel-art designs (51 from your Canva folder **`Christmas Matrix 128x128`** plus 9 New Zealand Christmas scenes) are stored at `128×128` lossless RGB PNG in `canva_frames/`.
   - **Easy top-ups anytime**: Ask Antigravity to generate more designs in Canva (or drop your own square designs into your **`Christmas Matrix 128x128`** Canva folder and ask to sync it), commit, and push — both the webpage and your Interstate 75 W pick up the new frames automatically!

2. **GitHub Actions & GitHub Pages (`.github/workflows/generate-and-deploy.yml`)**
   - Runs `scripts/build_site.py` (100% Python standard library — zero external dependencies) whenever you push to `main` (and hourly at `:07`).
   - Generates both full-brightness web PNGs (`frames/<id>_web.png`) and LED-matrix PNGs (`frames/<id>_matrix.png`, **100% brightness** by default, configurable via `MATRIX_BRIGHTNESS`).
   - Publishes `meta.json` (full playlist + `rotate_seconds: 300`) and a live preview webpage (`index.html` with LED dot-grid toggle, 2×2 seam toggle, countdown timer, and Canva links) to the squashed `gh-pages` branch.

3. **Pimoroni Interstate 75 W (RP2350) (`interstate75w/`)**
   - `main.py` connects to Wi-Fi, syncs wall-clock time via NTP (with HTTP `Date` header fallback), fetches `meta.json`, and advances to the next Canva frame **every 5 minutes on its own clock**.
   - **Active timer (08:00–23:00)**: Automatically blanks the LED panels at **23:00** and wakes back up at **08:00** (configurable via `ACTIVE_START_HOUR`, `ACTIVE_END_HOUR`, and `TIMEZONE_OFFSET_HOURS` in `config.py`).
   - Re-checks `meta.json` every 30 minutes (or whenever you press Button A) so any Canva top-ups appear automatically.
   - **Button A**: Wake display, refresh playlist, and skip to the next Christmas frame immediately.
   - **Button B**: Toggle manual sleep / wake override (automatically resets at the next 08:00 / 23:00 schedule boundary).

---

## Step 1: GitHub Pages Setup

1. Push `main` to GitHub (the **Publish Canva Christmas 128x128 Matrix** workflow runs automatically and publishes to `gh-pages`).
2. Confirm **Settings → Pages** is set to **Deploy from a branch → `gh-pages` / `/ (root)`**.
3. *(Optional)* Under **Settings → Secrets and variables → Actions → Variables**, set `MATRIX_BRIGHTNESS` (default `1.0` = 100%, range `0.1`–`1.0`) or `ROTATE_SECONDS` (default `300` = 5 minutes).

---

## Step 2: Upload to Your Interstate 75 W in Thonny

> **Power Supply Reminder:** Four 64×64 HUB75 panels (16,384 RGB LEDs) require an external **5V power supply** (e.g., 5V 10A+) connected to the panels / Interstate 75 W screw terminals.

1. Open `interstate75w/config.example.py` in **Thonny**, update `WIFI_SSID`, `WIFI_PASSWORD`, `WIFI_COUNTRY`, and `BASE_URL` (`https://YOUR_USERNAME.github.io/christmas-matrix`), and save it to the board as **`config.py`**.
2. Open `interstate75w/main.py` in **Thonny** and save it to the board as **`main.py`**.
3. Click **Run** (or power-cycle). It connects to Wi-Fi, syncs the clock via NTP, rotates through your Canva frames every 5 minutes during **08:00–23:00**, and automatically blanks the panels overnight!

*(A standalone procedural pixel-art generator is also kept in `scripts/generate_christmas_art.py` if you ever want to use it offline.)*
