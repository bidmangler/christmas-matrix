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

# Use LED-matrix brightness-tuned PNGs ("matrix") or full 100% brightness ("web")
IMAGE_VARIANT = "matrix"

# How often (in seconds) to rotate to the next Canva Christmas pixel-art frame.
# 600 seconds = every 10 minutes on the dot, 24/7!
ROTATE_INTERVAL_SECONDS = 600

# How often (in seconds) to re-check meta.json for newly topped-up Canva designs.
PLAYLIST_REFRESH_SECONDS = 1800

# --- Optional HUB75 hardware tuning (leave as None unless needed) ---
# PANEL_TYPE: None (default), "GENERIC", or "FM6126A"
PANEL_TYPE = None

# STB_INVERT: None (default), True, or False (flip if rows look scrambled/ghosted)
STB_INVERT = None

# COLOR_ORDER: None (default), "RGB", "RBG", "GRB", "GBR", "BRG", or "BGR"
COLOR_ORDER = None

# Turn off the onboard RGB status LED while idle (recommended so it doesn't glow behind panels)
STATUS_LED_ENABLED = True
