"""
Configuration for Pimoroni Interstate 75 W (RP2350) Christmas Matrix.

INSTRUCTIONS:
  1. Copy/save this file onto your Interstate 75 W in Thonny as:  config.py
  2. Fill in your Wi-Fi credentials and your GitHub Pages URL below.
  3. Do NOT commit config.py with real Wi-Fi passwords to a public Git repo
     (it is already listed in .gitignore).
"""

# --- Wi-Fi settings ---
WIFI_SSID = "YOUR_WIFI_NAME"
WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"
WIFI_COUNTRY = "GB"  # 2-letter ISO code, e.g. "US", "GB", "DE", "CA"

# --- GitHub Pages URL (no trailing slash) ---
# Example: "https://octocat.github.io/christmas-matrix"
BASE_URL = "https://YOUR_GITHUB_USERNAME.github.io/christmas-matrix"

# Use "matrix" (100% brightness by default, controlled by MATRIX_BRIGHTNESS in GitHub Actions)
# or "web" (always 100% full brightness)
IMAGE_VARIANT = "matrix"

# How often (in seconds) to rotate to the next Canva Christmas pixel-art frame.
# 300 seconds = every 5 minutes on the dot!
ROTATE_INTERVAL_SECONDS = 300

# How often (in seconds) to re-check meta.json for newly topped-up Canva designs.
PLAYLIST_REFRESH_SECONDS = 1800

# --- Active Display Schedule (local wall-clock hours, 24h format) ---
# Display is active from 08:00 until 23:00 (turns off at 23:00, wakes back up at 08:00).
ACTIVE_HOURS_ENABLED = True
ACTIVE_START_HOUR = 8   # 08:00
ACTIVE_END_HOUR = 23    # 23:00 (exclusive: off from 23:00 to 07:59)
TIMEZONE_OFFSET_HOURS = 0  # 0 = GMT/UTC (e.g. UK winter); set 1 for BST/CET, -5 for EST, etc.

# --- Optional HUB75 hardware tuning (leave as None unless needed) ---
# PANEL_TYPE: None (default), "GENERIC", or "FM6126A"
PANEL_TYPE = None

# STB_INVERT: None (default), True, or False (flip if rows look scrambled/ghosted)
STB_INVERT = None

# COLOR_ORDER: None (default), "RGB", "RBG", "GRB", "GBR", "BRG", or "BGR"
COLOR_ORDER = None

# Turn off the onboard RGB status LED while idle (recommended so it doesn't glow behind panels)
STATUS_LED_ENABLED = True
