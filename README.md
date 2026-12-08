# 🎄 Christmas 128×128 LED Matrix (GitHub Pages + Pimoroni Interstate 75 W)

Automatically generates fresh **128×128 procedural Christmas pixel art every 10 minutes**, publishes it to **GitHub Pages**, and displays it over Wi-Fi on a **Pimoroni Interstate 75 W (RP2350)** driving four **64×64 HUB75 LED matrix panels** in a **2×2 (128×128)** array.

## Architecture

1. **GitHub Actions (`.github/workflows/generate-and-deploy.yml`)**
   - Runs every **10 minutes** (`*/10 * * * *`), on push to `main`, or manually via **Actions → Run workflow**.
   - Runs `scripts/generate_christmas_art.py` (100% Python standard library — zero external dependencies, no API keys required) to generate:
     - `latest.png` — 128×128 full-brightness crisp pixel art for web viewing
     - `matrix.png` — 128×128 LED-matrix-tuned PNG (65% brightness & gentle gamma curve so colors pop without overloading your 5V power supply)
     - `meta.json` — current frame ID, title, timestamp, and rolling 24-frame history
     - `index.html` — live pixel-art preview web page with an LED dot-grid toggle, 2×2 seam preview, and clickable recent-frames gallery
   - Publishes to a single squashed commit on the `gh-pages` branch so the repository never bloats over time.
   - Includes **12 handcrafted procedural Christmas scenes** (Starlit Christmas Tree, Cozy Snowy Cabin, Santa's Moonlit Sleigh, Jolly Snowman, Crackling Christmas Hearth, Gingerbread Candy House, Magical Snow Globe, Festive Holly Wreath, North Pole Express, Glowing Winter Lantern, Candy Cane Lane, Silent Night Chapel) with randomized palettes, starfields, aurora, snow, and lighting so every frame is unique.

2. **Pimoroni Interstate 75 W (RP2350) (`interstate75w/`)**
   - `test_panels.py` — 2×2 quadrant calibration pattern to verify wiring, orientation, and RGB color order.
   - `config.example.py` — template for your Wi-Fi credentials and GitHub Pages URL (save on the board as `config.py`).
   - `main.py` — connects to Wi-Fi, polls `meta.json` every 2 minutes (~300 bytes), streams `matrix.png` directly to flash whenever a new frame is published, and decodes it via `pngdec`.
   - **Button A**: Force an immediate refresh.
   - **Button B**: Toggle display sleep / wake (blank screen at night).

---

## Step 1: Push to GitHub & Enable GitHub Pages

1. Create a new **public** repository on GitHub (for example, `christmas-matrix`). Do not initialize it with a README.
2. In PowerShell inside this project folder, push your local repository:
   ```powershell
   git remote add origin https://github.com/YOUR_USERNAME/christmas-matrix.git
   git push -u origin main
   ```
3. Open your repository on GitHub and wait ~30 seconds for the **Generate & Publish Christmas 128x128 Art** workflow (under the **Actions** tab) to finish its first run and create the `gh-pages` branch.
4. Go to **Settings → Pages**:
   - **Source**: `Deploy from a branch`
   - **Branch**: `gh-pages` / `/ (root)`
   - Click **Save**.
5. After ~1 minute, your live feed will be available at:
   - Webpage: `https://YOUR_USERNAME.github.io/christmas-matrix/`
   - Matrix PNG: `https://YOUR_USERNAME.github.io/christmas-matrix/matrix.png`
   - Metadata: `https://YOUR_USERNAME.github.io/christmas-matrix/meta.json`

### Optional: Customize Brightness or Schedule

- Under **Settings → Secrets and variables → Actions → Variables**, you can set `MATRIX_BRIGHTNESS` (default `0.65`, range `0.1`–`1.0`).
- To restrict the 10-minute updates to daytime hours (e.g., 09:00–19:00 GMT/UTC), change the cron in `.github/workflows/generate-and-deploy.yml` from `*/10 * * * *` to `*/10 9-19 * * *`.

> **Note on GitHub Actions timing:** GitHub's `*/10 * * * *` cron schedule can occasionally drift by a few minutes during peak load. Because the Interstate 75 W checks `meta.json` every 2 minutes, each new image appears automatically shortly after it is published.

---

## Step 2: Set Up the Interstate 75 W (RP2350) in Thonny

> **Power Supply Reminder:** Four 64×64 HUB75 panels (16,384 RGB LEDs) draw far more current than a laptop USB port can supply. Always connect a dedicated **5V external power supply** (e.g., 5V 10A+ for a 2×2 array) to the panels / Interstate 75 W screw terminals.

### 2a. Verify Your 2×2 Panel Layout (Optional if Already Tested)
1. Open `interstate75w/test_panels.py` in **Thonny** and click **Run** (F5).
2. Confirm the 4 quadrants appear as:
   - **Top-Left**: Red (`1 TL`)
   - **Top-Right**: Green (`2 TR`)
   - **Bottom-Left**: Blue (`3 BL`)
   - **Bottom-Right**: Gold (`4 BR`)
   - All four arrows pointing **UP**.

### 2b. Upload `config.py` and `main.py`
1. Open `interstate75w/config.example.py` in **Thonny**.
2. Update `WIFI_SSID`, `WIFI_PASSWORD`, `WIFI_COUNTRY`, and `BASE_URL` (e.g., `"https://YOUR_USERNAME.github.io/christmas-matrix"`).
3. Click **File → Save as… → Raspberry Pi Pico** and save it as **`config.py`**.
4. Open `interstate75w/main.py` in **Thonny**, then click **File → Save as… → Raspberry Pi Pico** and save it as **`main.py`**.
5. Press **Run** (or power-cycle the Interstate 75 W). It will connect to Wi-Fi, download the latest 128×128 Christmas pixel art, cache it to flash, and automatically update whenever a new frame is published!
