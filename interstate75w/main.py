"""
Christmas 128x128 Web Image Display for Pimoroni Interstate 75 W (RP2350).

Upload both this file (as main.py) and your configured config.py to the Interstate 75 W
using Thonny. On power-up it will:
  1. Immediately show the last cached image from flash (if available)
  2. Connect to Wi-Fi
  3. Poll BASE_URL/meta.json every CHECK_INTERVAL_SECONDS
  4. Whenever a new 15-minute image is published, stream BASE_URL/matrix.png to flash
     and display it on the 2x2 64x64 (128x128) HUB75 LED matrix

Onboard button controls:
  - Button A: Force an immediate refresh right now
  - Button B: Toggle display sleep / wake (blank screen at night)
"""

import gc
import json
import network
import os
import time
import pngdec
import interstate75
from interstate75 import Interstate75, DISPLAY_INTERSTATE75_128X128

try:
    import rp2
except ImportError:
    rp2 = None

try:
    import urequests as _urequests
except ImportError:
    try:
        import requests as _urequests
    except ImportError:
        _urequests = None

try:
    import urllib.urequest as _urequest
except ImportError:
    _urequest = None

import config

SWITCH_A = getattr(interstate75, "SWITCH_A", getattr(Interstate75, "SWITCH_A", 0))
SWITCH_B = getattr(interstate75, "SWITCH_B", getattr(Interstate75, "SWITCH_B", 1))

CACHED_PNG = "cached.png"
TEMP_PNG = "next.png"
LAST_ID_FILE = "last_id.txt"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def build_i75():
    kwargs = {"display": DISPLAY_INTERSTATE75_128X128}
    panel_type = getattr(config, "PANEL_TYPE", None)
    stb_invert = getattr(config, "STB_INVERT", None)
    color_order = getattr(config, "COLOR_ORDER", None)

    if panel_type:
        val = getattr(Interstate75, "PANEL_" + panel_type, getattr(interstate75, "PANEL_" + panel_type, None))
        if val is not None:
            kwargs["panel_type"] = val
    if stb_invert is not None:
        kwargs["stb_invert"] = stb_invert
    if color_order:
        val = getattr(
            Interstate75,
            "COLOR_ORDER_" + color_order,
            getattr(interstate75, "COLOR_ORDER_" + color_order, None),
        )
        if val is not None:
            kwargs["color_order"] = val

    return Interstate75(**kwargs)


i75 = build_i75()
display = i75.display
display.set_font("bitmap8")
png = pngdec.PNG(display)

PEN_BLACK = display.create_pen(0, 0, 0)
PEN_WHITE = display.create_pen(140, 140, 140)
PEN_RED = display.create_pen(180, 30, 40)
PEN_GREEN = display.create_pen(30, 160, 60)
PEN_GOLD = display.create_pen(180, 140, 30)


def set_status_led(r, g, b):
    if getattr(config, "STATUS_LED_ENABLED", True):
        try:
            i75.set_led(r, g, b)
        except Exception:
            pass


def file_exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def show_status_screen(title, line1="", line2="", color_pen=PEN_GOLD):
    """Display a minimal status message only when no cached image is available yet."""
    display.set_pen(PEN_BLACK)
    display.clear()
    display.set_pen(color_pen)
    display.text(title, 6, 32, wordwrap=116, scale=2)
    display.set_pen(PEN_WHITE)
    if line1:
        display.text(line1, 6, 70, wordwrap=116, scale=1)
    if line2:
        display.text(line2, 6, 90, wordwrap=116, scale=1)
    i75.update()


def display_png_file(path):
    gc.collect()
    display.set_pen(PEN_BLACK)
    display.clear()
    png.open_file(path)
    png.decode(0, 0)
    i75.update()


def blank_display():
    display.set_pen(PEN_BLACK)
    display.clear()
    i75.update()


def load_last_id():
    try:
        with open(LAST_ID_FILE, "r") as f:
            return f.read().strip()
    except OSError:
        return ""


def save_last_id(frame_id):
    try:
        with open(LAST_ID_FILE, "w") as f:
            f.write(frame_id)
    except OSError:
        pass


def connect_wifi(wlan, timeout_s=25):
    if wlan.isconnected():
        return True

    country = getattr(config, "WIFI_COUNTRY", None)
    if rp2 is not None and country:
        try:
            rp2.country(country)
        except Exception:
            pass

    wlan.active(True)
    # Disable Wi-Fi power-saving sleep for more reliable HTTPS downloads
    try:
        wlan.config(pm=0xA11140)
    except Exception:
        pass

    print("Connecting to Wi-Fi:", config.WIFI_SSID)
    wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)

    start = time.ticks_ms()
    step = 0
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), start) > timeout_s * 1000:
            print("Wi-Fi connection timed out (status:", wlan.status(), ")")
            set_status_led(40, 0, 0)
            return False
        set_status_led(0, 0, 35 if (step % 2 == 0) else 5)
        step += 1
        time.sleep(0.4)

    print("Wi-Fi connected! IP:", wlan.ifconfig()[0])
    set_status_led(0, 30, 0)
    time.sleep(0.25)
    set_status_led(0, 0, 0)
    return True


def _http_get_stream(url, max_redirects=3):
    """
    Open an HTTP/HTTPS GET stream with manual redirect handling.
    Returns (stream_like_object, closer_callable).
    """
    current_url = url
    headers = {"User-Agent": "Interstate75W/1.0"}

    for _ in range(max_redirects + 1):
        gc.collect()
        if _urequests is not None:
            resp = _urequests.get(current_url, headers=headers)
            status = getattr(resp, "status_code", 200)
            if status in (301, 302, 303, 307, 308):
                loc = None
                resp_headers = getattr(resp, "headers", None)
                if resp_headers:
                    loc = resp_headers.get("Location") or resp_headers.get("location")
                resp.close()
                if not loc:
                    raise OSError("Redirect without Location header")
                current_url = loc
                continue
            if status != 200:
                resp.close()
                raise OSError("HTTP status " + str(status))
            return resp, resp.close
        elif _urequest is not None:
            resp = _urequest.urlopen(current_url)
            return resp, resp.close
        else:
            raise RuntimeError("Neither urequests nor urllib.urequest is available in firmware")

    raise OSError("Too many redirects")


def fetch_json(url):
    resp, closer = _http_get_stream(url)
    try:
        if hasattr(resp, "text"):
            raw = resp.text
        else:
            raw = resp.read().decode("utf-8")
        return json.loads(raw)
    finally:
        closer()
        gc.collect()


def download_png(url, dest_path):
    """Stream PNG directly to flash in 1KB chunks, verify header, then atomically rename."""
    resp, closer = _http_get_stream(url)
    total = 0
    header_checked = False
    try:
        with open(TEMP_PNG, "wb") as f:
            stream = getattr(resp, "raw", None)
            if stream is not None and hasattr(stream, "read"):
                while True:
                    chunk = stream.read(1024)
                    if not chunk:
                        break
                    if not header_checked:
                        if not chunk.startswith(PNG_SIGNATURE):
                            raise ValueError("Downloaded file is not a valid PNG")
                        header_checked = True
                    f.write(chunk)
                    total += len(chunk)
            else:
                data = resp.content if hasattr(resp, "content") else resp.read()
                if not data.startswith(PNG_SIGNATURE):
                    raise ValueError("Downloaded file is not a valid PNG")
                f.write(data)
                total = len(data)
    except Exception:
        try:
            os.remove(TEMP_PNG)
        except OSError:
            pass
        raise
    finally:
        closer()
        gc.collect()

    if total < 64:
        try:
            os.remove(TEMP_PNG)
        except OSError:
            pass
        raise ValueError("Downloaded PNG unexpectedly small: " + str(total))

    # Atomic replace on LittleFS/FAT
    try:
        os.remove(dest_path)
    except OSError:
        pass
    os.rename(TEMP_PNG, dest_path)
    return total


def check_and_update(wlan, current_id, force=False, sleeping=False):
    """Check meta.json and download a new PNG if the frame ID changed."""
    if not connect_wifi(wlan):
        return current_id

    base = config.BASE_URL.rstrip("/")
    image_file = getattr(config, "IMAGE_FILENAME", "matrix.png")
    bust = str(time.ticks_ms())

    try:
        set_status_led(0, 20, 35)  # Cyan while checking
        meta = fetch_json(base + "/meta.json?t=" + bust)
        remote_id = str(meta.get("id", ""))
        title = str(meta.get("title", ""))
        print("Remote frame:", remote_id, "-", title)

        needs_download = force or (not file_exists(CACHED_PNG)) or (remote_id and remote_id != current_id)
        if not needs_download:
            print("Already showing latest frame.")
            set_status_led(0, 0, 0)
            return current_id

        img_url = base + "/" + image_file + "?v=" + (remote_id or bust)
        print("Downloading:", img_url)
        size = download_png(img_url, CACHED_PNG)
        print("Saved", CACHED_PNG, "(", size, "bytes )")

        if remote_id:
            save_last_id(remote_id)
            current_id = remote_id

        if not sleeping:
            display_png_file(CACHED_PNG)

        # Quick green flash to indicate successful update
        set_status_led(0, 40, 0)
        time.sleep(0.2)
        set_status_led(0, 0, 0)
        return current_id

    except Exception as exc:
        print("Update failed:", exc)
        set_status_led(45, 0, 0)
        time.sleep(0.4)
        set_status_led(0, 0, 0)
        return current_id


def main():
    wlan = network.WLAN(network.STA_IF)
    current_id = load_last_id()
    sleeping = False
    check_interval_ms = int(getattr(config, "CHECK_INTERVAL_SECONDS", 180)) * 1000

    # Show cached image immediately on boot if we have one
    if file_exists(CACHED_PNG):
        try:
            print("Displaying cached image on boot...")
            display_png_file(CACHED_PNG)
        except Exception as exc:
            print("Cached PNG unreadable:", exc)
            show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)
    else:
        show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)

    # First check immediately on boot
    current_id = check_and_update(wlan, current_id, force=not file_exists(CACHED_PNG), sleeping=sleeping)

    if not file_exists(CACHED_PNG):
        show_status_screen("WAIT...", "Check config.py", "BASE_URL / WiFi", PEN_RED)

    last_check = time.ticks_ms()
    prev_a = False
    prev_b = False

    print("Running main loop. Poll interval:", check_interval_ms // 1000, "s")
    print("Button A = Refresh now | Button B = Sleep/Wake display")

    while True:
        now = time.ticks_ms()

        # Poll onboard buttons with edge detection
        btn_a = i75.switch_pressed(SWITCH_A)
        btn_b = i75.switch_pressed(SWITCH_B)

        if btn_a and not prev_a:
            print("Button A pressed -> forcing refresh")
            sleeping = False
            current_id = check_and_update(wlan, current_id, force=True, sleeping=False)
            last_check = time.ticks_ms()

        if btn_b and not prev_b:
            sleeping = not sleeping
            if sleeping:
                print("Button B pressed -> display sleeping")
                blank_display()
            else:
                print("Button B pressed -> display waking")
                if file_exists(CACHED_PNG):
                    display_png_file(CACHED_PNG)
                else:
                    current_id = check_and_update(wlan, current_id, force=True, sleeping=False)

        prev_a = btn_a
        prev_b = btn_b

        if time.ticks_diff(now, last_check) >= check_interval_ms:
            current_id = check_and_update(wlan, current_id, force=False, sleeping=sleeping)
            last_check = time.ticks_ms()

        time.sleep(0.1)


if __name__ == "__main__":
    main()
