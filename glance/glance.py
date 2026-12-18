#!/usr/bin/env python3
"""Seattle Glance Board for Raspberry Pi + Waveshare 2.7" e-Paper HAT V2 (264x176).

Data sources:
- Rock DNS Insights: AdGuard Home (/control/stats) + Glances (:61208) on 192.168.12.80
- Weather & 5-day forecast: Open-Meteo (Seattle 47.6062, -122.3321)
- Air Quality (US AQI / PM2.5): Open-Meteo Air Quality API

HAT Buttons (BCM GPIO):
- Key 1 (GPIO 5):  Today (Weather + AQI + Sunrise/Sunset)
- Key 2 (GPIO 6):  5-Day Forecast
- Key 3 (GPIO 13): Rock DNS Insights (AdGuard Home + OpenBSD Health)
- Key 4 (GPIO 19): Force Refresh
"""
import argparse
import base64
import datetime
import json
import os
import ssl
import time
import urllib.request
from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 264, 176
LAT, LON = 47.6062, -122.3321
ROCK_IP = "192.168.12.80"

BTN_PINS = {5: "today", 6: "forecast", 13: "rock", 19: "refresh"}
BTN_DOUBLE = {5: "homenet", 6: "ota", 13: "qr", 19: "invert"}
DOUBLE_PRESS_SEC = 0.40

WMO_CODES = {
    0: "Clear", 1: "Mainly Clear", 2: "Partly Cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime Fog",
    51: "Lt Drizzle", 53: "Drizzle", 55: "Hvy Drizzle",
    61: "Lt Rain", 63: "Rain", 65: "Hvy Rain",
    71: "Lt Snow", 73: "Snow", 75: "Hvy Snow",
    80: "Showers", 81: "Mod Showers", 82: "Hvy Showers",
    95: "T-Storm",
}


def load_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/run/current-system/sw/share/X11/fonts/DejaVuSans-Bold.ttf" if bold else "/run/current-system/sw/share/X11/fonts/DejaVuSans.ttf",
    ]
    # Also search Nix store font paths if provided via env
    env_font = os.environ.get("GLANCE_FONT_BOLD" if bold else "GLANCE_FONT")
    if env_font:
        candidates.insert(0, env_font)
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def fetch_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "seattle-epaper-glance/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_all_data():
    data = {"fetched": datetime.datetime.now().strftime("%I:%M %p").lstrip("0")}
    # 1. Open-Meteo Weather
    try:
        w_url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
            "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation_probability"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"
            "&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=America%2FLos_Angeles&forecast_days=5"
        )
        data["weather"] = fetch_json(w_url)
    except Exception as e:
        data["weather_err"] = str(e)

    # 2. Open-Meteo Air Quality
    try:
        a_url = (
            f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={LAT}&longitude={LON}"
            "&current=us_aqi,pm2_5"
        )
        data["aqi"] = fetch_json(a_url)
    except Exception as e:
        data["aqi_err"] = str(e)

    # 3. Rock DNS Insights (AdGuard Home + Glances)
    rock = {}
    try:
        rock["glances"] = fetch_json(f"http://{ROCK_IP}:61208/api/4/quicklook", timeout=3)
    except Exception as e:
        rock["glances_err"] = str(e)
    try:
        user = os.environ.get("ADGUARD_USER", "")
        pw = os.environ.get("ADGUARD_PASS", "")
        headers = {"User-Agent": "seattle-epaper-glance/1.0"}
        if user and pw:
            tok = base64.b64encode(f"{user}:{pw}".encode()).decode()
            headers["Authorization"] = f"Basic {tok}"
        ctx = ssl._create_unverified_context()
        req = urllib.request.Request(f"https://{ROCK_IP}/control/stats", headers=headers)
        with urllib.request.urlopen(req, timeout=4, context=ctx) as resp:
            rock["adguard"] = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        rock["adguard_err"] = str(e)
    data["rock"] = rock

    return data


def draw_header(draw, title, updated, f_title, f_small):
    draw.rectangle((0, 0, W - 1, 22), fill=0)
    draw.text((6, 3), title, font=f_title, fill=1)
    uw = draw.textlength(updated, font=f_small)
    draw.text((W - uw - 6, 5), updated, font=f_small, fill=1)


def draw_footer(draw, active, f_small):
    draw.line((0, H - 18, W - 1, H - 18), fill=0)
    labels = [("1:Today", "today"), ("2:5-Day", "forecast"), ("3:Rock", "rock"), ("4:Sync", "refresh")]
    x = 6
    for text, key in labels:
        tw = draw.textlength(text, font=f_small)
        if key == active:
            draw.rectangle((x - 3, H - 16, x + tw + 3, H - 2), fill=0)
            draw.text((x, H - 15), text, font=f_small, fill=1)
        else:
            draw.text((x, H - 15), text, font=f_small, fill=0)
        x += 66


def render_today(data):
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_big = load_font(44, bold=True)
    f_med = load_font(16, bold=True)
    f_txt = load_font(13, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "SEATTLE TODAY", data.get("fetched", ""), f_med, f_sm)

    w = data.get("weather", {})
    cur = w.get("current", {})
    daily = w.get("daily", {})

    temp = cur.get("temperature_2m")
    feels = cur.get("apparent_temperature")
    code = cur.get("weather_code", -1)
    wind = cur.get("wind_speed_10m")
    rain = cur.get("precipitation_probability")
    cond = WMO_CODES.get(code, f"Code {code}")

    temp_s = f"{round(temp)}°F" if temp is not None else "--°F"
    d.text((8, 28), temp_s, font=f_big, fill=0)
    d.text((8, 78), cond, font=f_med, fill=0)

    # Right column metrics
    rx = 136
    d.line((128, 28, 128, 148), fill=0)
    if feels is not None:
        d.text((rx, 30), f"Feels: {round(feels)}°F", font=f_txt, fill=0)
    if wind is not None:
        d.text((rx, 48), f"Wind:  {round(wind)} mph", font=f_txt, fill=0)
    if rain is not None:
        d.text((rx, 66), f"Rain:  {rain}%", font=f_txt, fill=0)

    aqi_cur = data.get("aqi", {}).get("current", {})
    us_aqi = aqi_cur.get("us_aqi")
    if us_aqi is not None:
        d.text((rx, 84), f"AQI:   {us_aqi}", font=f_txt, fill=0)

    # High/Low + Sunrise/Sunset
    hi = daily.get("temperature_2m_max", [None])[0]
    lo = daily.get("temperature_2m_min", [None])[0]
    if hi is not None and lo is not None:
        d.text((8, 104), f"H:{round(hi)}°  L:{round(lo)}°", font=f_txt, fill=0)

    sr = (daily.get("sunrise", [""])[0] or "").split("T")[-1]
    ss = (daily.get("sunset", [""])[0] or "").split("T")[-1]
    if sr and ss:
        d.text((8, 124), f"Sun {sr} - {ss}", font=f_sm, fill=0)

    draw_footer(d, "today", f_sm)
    return img


def render_forecast(data):
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_med = load_font(15, bold=True)
    f_txt = load_font(13, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "SEATTLE 5-DAY", data.get("fetched", ""), f_med, f_sm)

    daily = data.get("weather", {}).get("daily", {})
    times = daily.get("time", [])
    highs = daily.get("temperature_2m_max", [])
    lows = daily.get("temperature_2m_min", [])
    rains = daily.get("precipitation_probability_max", [])
    codes = daily.get("weather_code", [])

    y = 28
    for i in range(min(5, len(times))):
        dt = datetime.datetime.strptime(times[i], "%Y-%m-%d")
        day_s = "Today" if i == 0 else dt.strftime("%a")
        hi = round(highs[i]) if i < len(highs) else 0
        lo = round(lows[i]) if i < len(lows) else 0
        rn = rains[i] if i < len(rains) else 0
        cd = WMO_CODES.get(codes[i] if i < len(codes) else -1, "")[:11]

        d.text((6, y), f"{day_s:<5}", font=f_txt, fill=0)
        d.text((54, y), f"{hi:>2}°/{lo:<2}°", font=f_txt, fill=0)
        d.text((112, y), f"{rn:>3}%", font=f_txt, fill=0)
        d.text((152, y), cd, font=f_txt, fill=0)
        y += 24
        if i < 4:
            d.line((6, y - 4, W - 6, y - 4), fill=0)

    draw_footer(d, "forecast", f_sm)
    return img


def render_rock(data):
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_med = load_font(15, bold=True)
    f_big = load_font(22, bold=True)
    f_txt = load_font(12, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "ROCK DNS INSIGHTS", data.get("fetched", ""), f_med, f_sm)
    rock = data.get("rock", {})
    ag = rock.get("adguard")
    gl = rock.get("glances")

    if ag:
        q = int(ag.get("num_dns_queries", 0))
        b = int(ag.get("num_blocked_filtering", 0))
        pct = (100.0 * b / q) if q else 0.0
        ms = float(ag.get("avg_processing_time", 0.0)) * 1000.0
        d.text((8, 28), f"{q:,}", font=f_big, fill=0)
        d.text((8, 53), "DNS Queries (24h)", font=f_sm, fill=0)

        d.line((136, 28, 136, 72), fill=0)
        d.text((144, 28), f"{pct:.1f}%", font=f_big, fill=0)
        d.text((144, 53), f"Blocked ({b:,})", font=f_sm, fill=0)

        d.line((6, 76, W - 6, 76), fill=0)
        top_blk = ag.get("top_blocked_domains", [])
        top_dom = next(iter(top_blk[0].keys()), "-") if top_blk else "-"
        d.text((8, 82), f"Avg DNS: {ms:.1f} ms", font=f_txt, fill=0)
        d.text((8, 100), f"Top Blk: {top_dom[:24]}", font=f_txt, fill=0)
    else:
        d.text((8, 42), "AdGuard API unreachable", font=f_txt, fill=0)

    d.line((6, 122, W - 6, 122), fill=0)
    if gl:
        cpu = round(gl.get("cpu", 0))
        mem = round(gl.get("mem", 0))
        d.text((8, 130), f"OpenBSD: ONLINE  CPU {cpu}%  MEM {mem}%", font=f_sm, fill=0)
    else:
        d.text((8, 130), "OpenBSD: OFFLINE (192.168.12.80)", font=f_sm, fill=0)

    draw_footer(d, "rock", f_sm)
    return img


def render_homenet(data):
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_med = load_font(15, bold=True)
    f_txt = load_font(13, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "HOMENET PULSE", data.get("fetched", ""), f_med, f_sm)
    hosts = [
        ("bufflehead", "192.168.12.122"),
        ("rex", "192.168.12.103"),
        ("nintendo", "192.168.12.92"),
        ("porthole", "192.168.12.138"),
    ]
    y = 30
    for name, ip in hosts:
        try:
            q = fetch_json(f"http://{ip}:61208/api/4/quicklook", timeout=2)
            cpu = round(q.get("cpu", 0))
            mem = round(q.get("mem", 0))
            s_str = f"CPU {cpu:>2}%  MEM {mem:>2}%"
        except Exception:
            s_str = "OFFLINE"
        d.text((8, y), f"{name:<11}", font=f_txt, fill=0)
        d.text((104, y), s_str, font=f_txt, fill=0)
        y += 28
        if y < 140:
            d.line((8, y - 6, W - 8, y - 6), fill=0)

    draw_footer(d, "homenet", f_sm)
    return img


def render_ota(data):
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_med = load_font(15, bold=True)
    f_txt = load_font(12, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "SEATTLE OTA NOW", data.get("fetched", ""), f_med, f_sm)
    wanted = ["4.1", "5.1", "7.1", "13.1", "16.1"]
    by_ch = {}
    try:
        epg = fetch_json("http://192.168.12.92:9981/api/epg/events/grid?mode=now&limit=100", timeout=3)
        for ev in epg.get("entries", []):
            ch = str(ev.get("channelNumber", ""))
            if ch in wanted and ch not in by_ch:
                by_ch[ch] = (ev.get("channelName", ""), ev.get("title", ""))
    except Exception:
        pass

    y = 28
    for ch in wanted:
        cname, title = by_ch.get(ch, ("-", "No EPG"))
        d.text((6, y), f"{ch:<4} {cname[:5]:<5}", font=f_txt, fill=0)
        d.text((82, y), title[:24], font=f_txt, fill=0)
        y += 24
        if y < 145:
            d.line((6, y - 4, W - 6, y - 4), fill=0)

    draw_footer(d, "ota", f_sm)
    return img


def render_qr(data):
    import qrcode
    img = Image.new("1", (W, H), 1)
    d = ImageDraw.Draw(img)
    f_med = load_font(15, bold=True)
    f_txt = load_font(13, bold=False)
    f_sm = load_font(11, bold=False)

    draw_header(d, "HOMENET DASH", data.get("fetched", ""), f_med, f_sm)
    qr = qrcode.QRCode(box_size=3, border=1)
    qr.add_data("https://dash.home.arpa")
    qr.make(fit=True)
    qimg = qr.make_image(fill_color="black", back_color="white").convert("1")
    qimg = qimg.resize((120, 120))
    img.paste(qimg, (12, 30))

    d.text((142, 42), "Scan for", font=f_txt, fill=0)
    d.text((142, 62), "dash.home.arpa", font=f_txt, fill=0)
    d.text((142, 92), "TV: tv.home.arpa", font=f_sm, fill=0)
    d.text((142, 112), "4x2: Dark Mode", font=f_sm, fill=0)
    draw_footer(d, "qr", f_sm)
    return img


def render_view(view, data, dark=False):
    if view == "forecast":
        img = render_forecast(data)
    elif view == "rock":
        img = render_rock(data)
    elif view == "homenet":
        img = render_homenet(data)
    elif view == "ota":
        img = render_ota(data)
    elif view == "qr":
        img = render_qr(data)
    else:
        img = render_today(data)
    if dark:
        img = ImageOps.invert(img.convert("L")).convert("1")
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", metavar="DIR", help="Render PNG previews to DIR and exit (no hardware)")
    ap.add_argument("--interval", type=int, default=900, help="Refresh interval seconds (default 900)")
    args = ap.parse_args()

    data = fetch_all_data()

    if args.preview:
        os.makedirs(args.preview, exist_ok=True)
        for v in ("today", "forecast", "rock"):
            out = os.path.join(args.preview, f"{v}.png")
            render_view(v, data).save(out)
            print(f"Wrote {out}")
        return

    import gpiod
    from gpiod.line import Bias, Direction, Edge
    from waveshare_epd import epd2in7

    epd = epd2in7.EPD()
    btn_req = gpiod.request_lines(
        "/dev/gpiochip0",
        consumer="seattle-glance-btn",
        config={
            pin: gpiod.LineSettings(
                direction=Direction.INPUT,
                edge_detection=Edge.FALLING,
                bias=Bias.PULL_UP,
                debounce_period=datetime.timedelta(milliseconds=50),
            )
            for pin in BTN_PINS
        },
    )

    view = "rock"
    dark = False
    last_fetch = time.monotonic()

    def paint():
        print(f"[glance] painting view={view} dark={dark}", flush=True)
        epd.init()
        epd.display(epd.getbuffer(render_view(view, data, dark=dark)))
        epd.sleep()
        print(f"[glance] painted view={view} ok", flush=True)

    paint()

    try:
        while True:
            now = time.monotonic()
            if now - last_fetch >= args.interval:
                data = fetch_all_data()
                last_fetch = now
                paint()

            if btn_req.wait_edge_events(timeout=0.5):
                evs = btn_req.read_edge_events()
                pin = evs[0].line_offset
                # Wait briefly for a second press on the same pin (double-press)
                is_double = False
                if btn_req.wait_edge_events(timeout=DOUBLE_PRESS_SEC):
                    evs2 = btn_req.read_edge_events()
                    if any(e.line_offset == pin for e in evs2):
                        is_double = True

                action = BTN_DOUBLE.get(pin) if is_double else BTN_PINS.get(pin)
                print(f"[glance] button GPIO {pin} ({'2x' if is_double else '1x'}) -> {action}", flush=True)
                if not action:
                    continue
                if action == "refresh":
                    data = fetch_all_data()
                    last_fetch = time.monotonic()
                elif action == "invert":
                    dark = not dark
                else:
                    view = action
                paint()
    finally:
        try:
            epd2in7.epdconfig.module_exit(cleanup=True)
        except Exception:
            pass
        btn_req.release()


if __name__ == "__main__":
    main()
