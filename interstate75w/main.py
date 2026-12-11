"""
Christmas 128x128 Canva Playlist Display for Pimoroni Interstate 75 W (RP2350).

Upload both this file (as main.py) and your configured config.py to the Interstate 75 W
using Thonny. On power-up it will:
  1. Connect to Wi-Fi and sync wall-clock time via NTP (with HTTP Date header fallback)
  2. Keep the LED matrix active only during ACTIVE_START_HOUR..ACTIVE_END_HOUR
     (default 08:00 to 23:00 local time) and blank it cleanly overnight
  3. Fetch BASE_URL/meta.json (your Canva 128x128 playlist, 100% brightness by default)
  4. Rotate to a fresh Christmas pixel-art frame every ROTATE_INTERVAL_SECONDS
     (default 300s = 5 minutes on the dot)
  5. Periodically refresh meta.json so newly added Canva designs appear automatically

Onboard button controls:
  - Button A: Wake display, refresh playlist, and skip to the next Canva frame immediately
  - Button B: Toggle manual sleep / wake override (automatically resets at next 08:00 / 23:00)
"""

import gc
import json
import machine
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
    import ntptime
except ImportError:
    ntptime = None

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

NTP_RESYNC_SECONDS = 21600  # Re-sync clock every 6 hours
MONTH_MAP = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}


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
    set_status_led(0, 0, 0)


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


def get_local_time_tuple():
    offset_s = int(float(getattr(config, "TIMEZONE_OFFSET_HOURS", 0)) * 3600)
    return time.localtime(time.time() + offset_s)


def is_time_synced():
    return time.localtime()[0] >= 2025


def sync_clock_ntp(wlan):
    """Sync the RP2350 RTC via NTP (UTC)."""
    if ntptime is None or not wlan.isconnected():
        return False
    for host in ("pool.ntp.org", "time.google.com", "time.cloudflare.com"):
        try:
            ntptime.host = host
            ntptime.settime()
            tm = get_local_time_tuple()
            print("NTP synced (%s) -> local %04d-%02d-%02d %02d:%02d:%02d" % (
                host, tm[0], tm[1], tm[2], tm[3], tm[4], tm[5]
            ))
            return True
        except Exception as exc:
            print("NTP sync failed on", host, ":", exc)
    return False


def sync_clock_from_http_date(date_header):
    """Fallback RTC sync using an HTTP Date header (e.g. 'Fri, 11 Dec 2026 11:08:00 GMT')."""
    if not date_header:
        return False
    try:
        parts = date_header.strip().split()
        # Expected: ['Fri,', '11', 'Dec', '2026', '11:08:00', 'GMT']
        day = int(parts[1])
        month = MONTH_MAP.get(parts[2])
        year = int(parts[3])
        hh, mm, ss = [int(x) for x in parts[4].split(":")]
        if month and year >= 2025:
            machine.RTC().datetime((year, month, day, 0, hh, mm, ss, 0))
            tm = get_local_time_tuple()
            print("RTC synced from HTTP Date -> local %04d-%02d-%02d %02d:%02d:%02d" % (
                tm[0], tm[1], tm[2], tm[3], tm[4], tm[5]
            ))
            return True
    except Exception as exc:
        print("HTTP Date parse failed:", exc)
    return False


def is_within_active_hours():
    """Return True when current local hour is inside [ACTIVE_START_HOUR, ACTIVE_END_HOUR)."""
    if not getattr(config, "ACTIVE_HOURS_ENABLED", True):
        return True
    if not is_time_synced():
        # Stay active until clock is synced so a temporary boot/NTP hiccup doesn't leave screen dark
        return True

    start_h = int(getattr(config, "ACTIVE_START_HOUR", 8)) % 24
    end_h = int(getattr(config, "ACTIVE_END_HOUR", 23)) % 24
    hour = get_local_time_tuple()[3]

    if start_h == end_h:
        return True
    if start_h < end_h:
        return start_h <= hour < end_h
    return hour >= start_h or hour < end_h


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
    headers = {"User-Agent": "Interstate75W/2.1"}

    for _ in range(max_redirects + 1):
        gc.collect()
        if _urequests is not None:
            resp = _urequests.get(current_url, headers=headers)
            status = getattr(resp, "status_code", 200)
            resp_headers = getattr(resp, "headers", None)
            if not is_time_synced() and resp_headers:
                date_hdr = resp_headers.get("Date") or resp_headers.get("date")
                if date_hdr:
                    sync_clock_from_http_date(date_hdr)
            if status in (301, 302, 303, 307, 308):
                loc = None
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
        if not sleeping:
            display_png_file(CACHED_PNG)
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

    rotate_s = int(getattr(config, "ROTATE_INTERVAL_SECONDS", 300))
    refresh_s = int(getattr(config, "PLAYLIST_REFRESH_SECONDS", 1800))
    rotate_ms = rotate_s * 1000
    refresh_ms = refresh_s * 1000
    ntp_resync_ms = NTP_RESYNC_SECONDS * 1000

    # Connect Wi-Fi and sync wall-clock time first so quiet hours (23:00-08:00) are respected on boot
    if file_exists(CACHED_PNG):
        try:
            display_png_file(CACHED_PNG)
        except Exception:
            show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)
    else:
        show_status_screen("XMAS 128", "Connecting WiFi...", config.WIFI_SSID)

    if connect_wifi(wlan):
        sync_clock_ntp(wlan)

    meta = fetch_playlist(wlan)
    schedule_active = is_within_active_hours()
    # manual_override: None (follow schedule), True (force awake), False (force blank)
    manual_override = None
    display_on = schedule_active

    if not display_on:
        print("Outside active hours (08:00-23:00) -> blanking display until morning")
        blank_display()
    elif meta:
        playlist = meta.get("playlist") or []
        if playlist and not state.get("frame_id"):
            state["index"] = int(meta.get("active_index", 0)) % len(playlist)
        state = show_frame(wlan, meta, state, advance=False, force=not file_exists(CACHED_PNG), sleeping=False)
    elif not file_exists(CACHED_PNG):
        show_status_screen("WAIT...", "Check config.py", "BASE_URL / WiFi", PEN_RED)

    last_rotate = time.ticks_ms()
    last_refresh = time.ticks_ms()
    last_ntp = time.ticks_ms()
    prev_a = False
    prev_b = False

    start_h = int(getattr(config, "ACTIVE_START_HOUR", 8))
    end_h = int(getattr(config, "ACTIVE_END_HOUR", 23))
    print("Running Canva rotation loop | Rotate every", rotate_s, "s | Active %02d:00-%02d:00" % (start_h, end_h))
    print("Button A = Next frame now | Button B = Sleep/Wake toggle")

    while True:
        now = time.ticks_ms()

        # Check scheduled active hours (08:00 - 23:00); clear any manual override on boundary change
        new_schedule_active = is_within_active_hours()
        if new_schedule_active != schedule_active:
            schedule_active = new_schedule_active
            manual_override = None
            if schedule_active:
                print("Active hours started -> waking display")
                display_on = True
                if meta is None:
                    meta = fetch_playlist(wlan)
                if meta:
                    state = show_frame(wlan, meta, state, advance=True, force=False, sleeping=False)
                elif file_exists(CACHED_PNG):
                    display_png_file(CACHED_PNG)
                last_rotate = time.ticks_ms()
            else:
                print("Active hours ended -> blanking display until %02d:00" % start_h)
                display_on = False
                blank_display()

        btn_a = i75.switch_pressed(SWITCH_A)
        btn_b = i75.switch_pressed(SWITCH_B)

        if btn_a and not prev_a:
            print("Button A pressed -> waking, refreshing playlist & advancing frame")
            manual_override = True
            display_on = True
            fresh_meta = fetch_playlist(wlan)
            if fresh_meta:
                meta = fresh_meta
                last_refresh = time.ticks_ms()
            state = show_frame(wlan, meta, state, advance=True, force=True, sleeping=False)
            last_rotate = time.ticks_ms()

        if btn_b and not prev_b:
            display_on = not display_on
            manual_override = display_on
            if not display_on:
                print("Button B pressed -> display sleeping")
                blank_display()
            else:
                print("Button B pressed -> display waking")
                if file_exists(CACHED_PNG):
                    display_png_file(CACHED_PNG)
                else:
                    state = show_frame(wlan, meta, state, advance=False, force=True, sleeping=False)
                last_rotate = time.ticks_ms()

        prev_a = btn_a
        prev_b = btn_b

        # Periodically re-sync NTP (or retry if clock wasn't synced at boot)
        ntp_due = (not is_time_synced() and time.ticks_diff(now, last_ntp) >= 60000) or (
            time.ticks_diff(now, last_ntp) >= ntp_resync_ms
        )
        if ntp_due:
            if connect_wifi(wlan):
                sync_clock_ntp(wlan)
            last_ntp = time.ticks_ms()

        # Only fetch/rotate frames when the display is active
        if display_on:
            if time.ticks_diff(now, last_refresh) >= refresh_ms or meta is None:
                fresh_meta = fetch_playlist(wlan)
                if fresh_meta:
                    meta = fresh_meta
                last_refresh = time.ticks_ms()

            if time.ticks_diff(now, last_rotate) >= rotate_ms:
                if meta is None:
                    meta = fetch_playlist(wlan)
                state = show_frame(wlan, meta, state, advance=True, force=False, sleeping=False)
                last_rotate = time.ticks_ms()

        time.sleep(0.1)


if __name__ == "__main__":
    main()
