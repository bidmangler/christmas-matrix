"""
Christmas 128x128 Canva Playlist Display for Pimoroni Interstate 75 W (RP2350).

Upload both this file (as main.py) and your configured config.py to the Interstate 75 W
using Thonny. On power-up it will:
  1. Immediately display the last cached PNG from flash (if available)
  2. Connect to Wi-Fi and fetch BASE_URL/meta.json (your Canva 128x128 playlist)
  3. Rotate to a fresh Christmas pixel-art frame every ROTATE_INTERVAL_SECONDS
     (default 600s = 10 minutes on the dot, 24/7, independent of GitHub cron jitter)
  4. Periodically refresh meta.json so newly added Canva designs appear automatically

Onboard button controls:
  - Button A: Refresh playlist and skip to the next Canva frame immediately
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
STATE_FILE = "state.json"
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


def load_state():
    try:
        with open(STATE_FILE, "r") as f:
            return json.loads(f.read())
    except Exception:
        return {"index": 0, "frame_id": "", "sha": ""}


def save_state(state):
    try:
        with open(STATE_FILE, "w") as f:
            f.write(json.dumps(state))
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
    current_url = url
    headers = {"User-Agent": "Interstate75W/2.0"}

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
    """Stream PNG directly to flash in 1KB chunks, verify PNG header, then atomically rename."""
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

    try:
        os.remove(dest_path)
    except OSError:
        pass
    os.rename(TEMP_PNG, dest_path)
    return total


def fetch_playlist(wlan):
    if not connect_wifi(wlan):
        return None
    base = config.BASE_URL.rstrip("/")
    bust = str(time.ticks_ms())
    try:
        set_status_led(0, 20, 35)
        meta = fetch_json(base + "/meta.json?t=" + bust)
        set_status_led(0, 0, 0)
        return meta
    except Exception as exc:
        print("Failed to fetch meta.json:", exc)
        set_status_led(45, 0, 0)
        time.sleep(0.3)
        set_status_led(0, 0, 0)
        return None


def show_frame(wlan, meta, state, advance=False, force=False, sleeping=False):
    if not meta:
        return state
    if not connect_wifi(wlan):
        return state

    base = config.BASE_URL.rstrip("/")
    variant = getattr(config, "IMAGE_VARIANT", "matrix")
    url_key = "web_url" if variant == "web" else "matrix_url"
    playlist = meta.get("playlist") or []

    if playlist:
        idx = int(state.get("index", 0)) % len(playlist)
        if advance and len(playlist) > 1:
            idx = (idx + 1) % len(playlist)
        item = playlist[idx]
        frame_id = str(item.get("id", idx))
        frame_sha = str(item.get("sha", ""))
        title = str(item.get("title", frame_id))
        rel_url = item.get(url_key) or item.get("matrix_url") or "matrix.png"
    else:
        idx = 0
        frame_id = str(meta.get("id", ""))
        frame_sha = str(meta.get("version", ""))
        title = str(meta.get("title", "Christmas Art"))
        rel_url = meta.get(url_key) or "matrix.png"

    same_frame = (
        (not force)
        and file_exists(CACHED_PNG)
        and state.get("frame_id") == frame_id
        and state.get("sha") == frame_sha
    )
    if same_frame:
        print("Already displaying:", title)
        return state

    img_url = base + "/" + rel_url.lstrip("/") + "?v=" + (frame_sha or str(time.ticks_ms()))
    try:
        set_status_led(0, 25, 35)
        print("Downloading [", idx + 1, "/", max(1, len(playlist)), "]:", title)
        size = download_png(img_url, CACHED_PNG)
        print("Saved", CACHED_PNG, "(", size, "bytes )")

        state = {"index": idx, "frame_id": frame_id, "sha": frame_sha}
        save_state(state)

        if not sleeping:
            display_png_file(CACHED_PNG)

        set_status_led(0, 40, 0)
        time.sleep(0.2)
        set_status_led(0, 0, 0)
        return state
    except Exception as exc:
        print("Frame download/render failed:", exc)
        set_status_led(45, 0, 0)
        time.sleep(0.4)
        set_status_led(0, 0, 0)
        return state


def main():
    wlan = network.WLAN(network.STA_IF)
    state = load_state()
    sleeping = False

    rotate_s = int(getattr(config, "ROTATE_INTERVAL_SECONDS", 600))
    refresh_s = int(getattr(config, "PLAYLIST_REFRESH_SECONDS", 1800))
    rotate_ms = rotate_s * 1000
    refresh_ms = refresh_s * 1000

    # Show cached PNG immediately on boot so the matrix lights up right away
    if file_exists(CACHED_PNG):
        try:
            print("Displaying cached image on boot...")
            display_png_file(CACHED_PNG)
        except Exception as exc:
            print("Cached PNG unreadable:", exc)
            show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)
    else:
        show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)

    meta = fetch_playlist(wlan)
    if meta:
        # Start on the live clock slot if no saved index yet, otherwise advance cleanly
        playlist = meta.get("playlist") or []
        if playlist and not state.get("frame_id"):
            state["index"] = int(meta.get("active_index", 0)) % len(playlist)
        state = show_frame(wlan, meta, state, advance=False, force=not file_exists(CACHED_PNG), sleeping=sleeping)

    if not file_exists(CACHED_PNG):
        show_status_screen("WAIT...", "Check config.py", "BASE_URL / WiFi", PEN_RED)

    last_rotate = time.ticks_ms()
    last_refresh = time.ticks_ms()
    prev_a = False
    prev_b = False

    print("Running 24/7 Canva rotation loop. Rotate every", rotate_s, "s | Refresh playlist every", refresh_s, "s")
    print("Button A = Next frame now | Button B = Sleep/Wake display")

    while True:
        now = time.ticks_ms()

        btn_a = i75.switch_pressed(SWITCH_A)
        btn_b = i75.switch_pressed(SWITCH_B)

        if btn_a and not prev_a:
            print("Button A pressed -> refreshing playlist & advancing frame")
            sleeping = False
            fresh_meta = fetch_playlist(wlan)
            if fresh_meta:
                meta = fresh_meta
                last_refresh = time.ticks_ms()
            state = show_frame(wlan, meta, state, advance=True, force=True, sleeping=False)
            last_rotate = time.ticks_ms()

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
                    state = show_frame(wlan, meta, state, advance=False, force=True, sleeping=False)

        prev_a = btn_a
        prev_b = btn_b

        # Periodically refresh meta.json to pick up any newly added Canva frames
        if time.ticks_diff(now, last_refresh) >= refresh_ms or meta is None:
            fresh_meta = fetch_playlist(wlan)
            if fresh_meta:
                meta = fresh_meta
            last_refresh = time.ticks_ms()

        # Rotate to the next Canva frame every ROTATE_INTERVAL_SECONDS (exact 10 minutes!)
        if time.ticks_diff(now, last_rotate) >= rotate_ms:
            if meta is None:
                meta = fetch_playlist(wlan)
            state = show_frame(wlan, meta, state, advance=True, force=False, sleeping=sleeping)
            last_rotate = time.ticks_ms()

        time.sleep(0.1)


if __name__ == "__main__":
    main()
