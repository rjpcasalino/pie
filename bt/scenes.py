#!/usr/bin/env python3
"""Shared FancyLink / Silabs DMP ZCL-over-BLE light protocol & curated scene engine.

Used by both bt_radar.py (hub) and bt_satellite.py (mesh satellites) so multi-floor
lights stay in exact wall-clock lockstep without drift. Stdlib-only (Python 3.11+).
"""

from __future__ import annotations

import datetime
import math
import time
from typing import Any

SILABS_LIGHT_SVC_UUID = "bae55b96-7d19-458d-970c-50613d801bc9"
SILABS_LIGHT_STATE_UUID = "76e137ac-b15f-49d7-9c4c-e278e6492ad9"

# ---------------------------------------------------------------------------
# Color math & Zigbee ZCL-over-BLE frame builders
# ---------------------------------------------------------------------------

def rgb_to_cie_xy_u16(r: int, g: int, b: int) -> tuple[int, int]:
    """Convert 8-bit sRGB (0..255) to Zigbee/FancyLink CIE 1931 XY uint16 (0..65279)."""
    def lin(c: float) -> float:
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92

    rl = lin(max(0, min(255, int(r))) / 255.0)
    gl = lin(max(0, min(255, int(g))) / 255.0)
    bl = lin(max(0, min(255, int(b))) / 255.0)
    X = rl * 0.664511 + gl * 0.154324 + bl * 0.162028
    Y = rl * 0.283881 + gl * 0.668433 + bl * 0.047685
    Z = rl * 0.000088 + gl * 0.072310 + bl * 0.986039
    s = X + Y + Z
    if s <= 1e-6:
        return (20480, 21560)
    x = max(0.0, min(0.996, X / s))
    y = max(0.0, min(0.996, Y / s))
    return (min(65279, round(x * 65535)), min(65279, round(y * 65535)))


def hex_to_cie_xy_u16(hex_str: str) -> tuple[int, int]:
    hx = str(hex_str or "#ffffff").strip().lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    if len(hx) != 6:
        hx = "ffd4a3"
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return rgb_to_cie_xy_u16(r, g, b)


def cie_xy_u16_to_hex(x_u16: int, y_u16: int) -> str:
    """Approximate CIE 1931 XY uint16 (0..65279) back to a display #rrggbb hex color."""
    x = max(0.01, min(0.99, x_u16 / 65535.0))
    y = max(0.01, min(0.99, y_u16 / 65535.0))
    Y = 1.0
    X = (Y / y) * x
    Z = (Y / y) * max(0.0, 1.0 - x - y)
    r = X * 1.656492 - Y * 0.354851 - Z * 0.255038
    g = -X * 0.707196 + Y * 1.655397 + Z * 0.036152
    b = X * 0.051713 - Y * 0.121364 + Z * 1.011530
    r, g, b = max(0.0, r), max(0.0, g), max(0.0, b)
    m = max(r, g, b, 1e-6)
    if m > 1.0:
        r, g, b = r / m, g / m, b / m

    def gamma(u: float) -> int:
        v = 12.92 * u if u <= 0.0031308 else 1.055 * (u ** (1.0 / 2.4)) - 0.055
        return max(0, min(255, round(v * 255)))

    return f"#{gamma(r):02x}{gamma(g):02x}{gamma(b):02x}"


def kelvin_to_hex(kelvin: int) -> str:
    """Approximate correlated color temperature (2000K..6500K) to a display #rrggbb hex."""
    t = max(1800, min(7000, int(kelvin))) / 100.0
    if t <= 66:
        r = 255
        g = max(0, min(255, round(99.4708025861 * math.log(max(1.0, t)) - 161.1195681661)))
        if t <= 19:
            b = 0
        else:
            b = max(0, min(255, round(138.5177312231 * math.log(max(1.0, t - 10.0)) - 305.0447927307)))
    else:
        r = max(0, min(255, round(329.698727446 * ((t - 60.0) ** -0.1332047592))))
        g = max(0, min(255, round(288.1221695283 * ((t - 60.0) ** -0.0755148492))))
        b = 255
    return f"#{r:02x}{g:02x}{b:02x}"


def fancylink_power(on: bool, ctrl: int = 0x03) -> bytes:
    return bytes([ctrl, 0x06, 0x00, 0x01 if on else 0x00])


def fancylink_brightness(pct: int, trans: int = 4, ctrl: int = 0x03) -> bytes:
    lvl = max(1, min(254, round(max(1, min(100, int(pct))) * 254 / 100)))
    return bytes([ctrl, 0x08, 0x00, 0x00, lvl]) + max(0, min(65535, int(trans))).to_bytes(2, "little")


def fancylink_brightness_onoff(pct: int, trans: int = 4, ctrl: int = 0x03) -> bytes:
    lvl = max(0, min(254, round(max(0, min(100, int(pct))) * 254 / 100)))
    return bytes([ctrl, 0x08, 0x00, 0x04, lvl]) + max(0, min(65535, int(trans))).to_bytes(2, "little")


def fancylink_color_xy(x_u16: int, y_u16: int, trans: int = 10, ctrl: int = 0x03) -> bytes:
    return (
        bytes([ctrl, 0x00, 0x03, 0x07])
        + max(0, min(65279, int(x_u16))).to_bytes(2, "little")
        + max(0, min(65279, int(y_u16))).to_bytes(2, "little")
        + max(0, min(65535, int(trans))).to_bytes(2, "little")
    )


def fancylink_temp(kelvin: int, trans: int = 4, ctrl: int = 0x03) -> bytes:
    """Zigbee ZCL Color Control (0x0300) MoveToColorTemperature (0x0A) in mireds (1,000,000 / K)."""
    k = max(2000, min(6500, int(kelvin)))
    mired = max(153, min(500, round(1_000_000 / k)))
    return bytes([ctrl, 0x00, 0x03, 0x0A]) + mired.to_bytes(2, "little") + max(0, min(65535, int(trans))).to_bytes(2, "little")


def fancylink_identify_effect(effect_id: int = 0x00, variant: int = 0x00, ctrl: int = 0x03) -> bytes:
    """Zigbee ZCL Identify (0x0003) TriggerEffect (0x40): 0=Blink, 1=Breathe, 2=Okay, 11=ChannelChange."""
    return bytes([ctrl, 0x03, 0x00, 0x40, effect_id & 0xFF, variant & 0xFF])


def decode_fancylink_state(raw: bytes) -> dict[str, Any]:
    """Decode the 10-byte live state characteristic (76e137ac-b15f-49d7-9c4c-e278e6492ad9).

    Verified wire layout on FancyLink LXF101:
      [0]    power (0x00=off, 0x01=on)
      [1]    level (0x00..0xfe -> brightness 0..100%)
      [2]    color_mode (0x00=hs, 0x01=xy, 0x02=ct)
      [3]    saturation / extra byte
      [4..5] cie_x (uint16 LE, 0..65279)
      [6..7] cie_y (uint16 LE, 0..65279)
      [8..9] color_temp (uint16 LE; Kelvin when >=1000 or mireds when 100..600)
    """
    out: dict[str, Any] = {"hex": raw.hex(), "len": len(raw)}
    if len(raw) < 10:
        return out
    powered = bool(raw[0])
    level = raw[1]
    mode_code = raw[2]
    mode_map = {0: "hs", 1: "xy", 2: "ct"}
    mode = mode_map.get(mode_code, f"mode_{mode_code}")
    cie_x = int.from_bytes(raw[4:6], "little")
    cie_y = int.from_bytes(raw[6:8], "little")
    ct_raw = int.from_bytes(raw[8:10], "little")

    kelvin: int | None = None
    if ct_raw >= 1000:
        kelvin = ct_raw
    elif 100 <= ct_raw <= 600:
        kelvin = round(1_000_000 / ct_raw)

    if mode == "ct" and kelvin is not None:
        color_hex = kelvin_to_hex(kelvin)
    elif cie_x or cie_y:
        color_hex = cie_xy_u16_to_hex(cie_x, cie_y)
    else:
        color_hex = "#ffd4a3"

    out.update({
        "power": "on" if powered else "off",
        "brightness_pct": round(level * 100 / 254),
        "level": level,
        "mode": mode,
        "cie_x": cie_x,
        "cie_y": cie_y,
        "kelvin": kelvin,
        "color_hex": color_hex,
        "ts": time.time(),
    })
    return out


# ---------------------------------------------------------------------------
# Named notification flash colors
# ---------------------------------------------------------------------------

NOTIFY_COLORS: dict[str, str] = {
    "cyan": "#00f0ff",
    "magenta": "#ff00aa",
    "red": "#ff1e2d",
    "green": "#10ff60",
    "amber": "#ff9e00",
    "yellow": "#ffe600",
    "blue": "#1a75ff",
    "purple": "#9d4edd",
    "white": "#ffffff",
    "warm": "#ffd4a3",
    "pink": "#ff4da6",
}


def resolve_notify_color(color: str | None) -> tuple[str, tuple[int, int]]:
    c = str(color or "cyan").strip().lower()
    hx = NOTIFY_COLORS.get(c, c if c.startswith("#") else f"#{c}")
    if len(hx.lstrip("#")) not in (3, 6):
        hx = "#00f0ff"
    return hx, hex_to_cie_xy_u16(hx)


# ---------------------------------------------------------------------------
# Curated FancyLink Light Show Catalog
# ---------------------------------------------------------------------------

def _xy_step(name: str, hex_col: str, bri: int = 100, xy: tuple[int, int] | None = None) -> dict[str, Any]:
    xu, yu = xy if xy is not None else hex_to_cie_xy_u16(hex_col)
    return {"label": name, "mode": "xy", "x": xu, "y": yu, "brightness": bri, "hex": hex_col}


def _ct_step(name: str, kelvin: int, bri: int = 100) -> dict[str, Any]:
    return {"label": name, "mode": "temp", "kelvin": kelvin, "brightness": bri, "hex": kelvin_to_hex(kelvin)}


# Keep original tuned Xmas XY coordinates for 100% fidelity with existing show
XMAS_PALETTE_XY: list[tuple[str, int, int]] = [
    ("Christmas Red",   44236, 20644),
    ("Emerald Green",   11272, 46202),
    ("Warm Gold",       34078, 28508),
    ("Candy Cane Red",  42598, 19005),
    ("Pine Green",      12124, 44564),
    ("Snow Frost",      18678, 19988),
]

SCENES: dict[str, dict[str, Any]] = {
    # --- Cyberpunk & High-Energy ---
    "cyberpunk": {
        "id": "cyberpunk",
        "name": "Cyberpunk 2077",
        "emoji": "⚡",
        "category": "cyberpunk",
        "description": "Electric cyan, hot magenta, acid violet & neon pink pulses",
        "default_interval": 2.0,
        "default_transition": 6,
        "swatches": ["#00f0ff", "#ff00aa", "#7b2cbf", "#ff2a85"],
        "steps": [
            _xy_step("Electric Cyan",   "#00f0ff", 100),
            _xy_step("Hot Magenta",     "#ff00aa", 96),
            _xy_step("Acid Violet",     "#7b2cbf", 84),
            _xy_step("Neon Pink",       "#ff2a85", 100),
            _xy_step("Hyper Cyan",      "#00d4ff", 90),
            _xy_step("Deep Indigo",     "#3a0ca3", 82),
        ],
    },
    "bladerunner": {
        "id": "bladerunner",
        "name": "Blade Runner",
        "emoji": "🌧️",
        "category": "cyberpunk",
        "description": "Moody dystopian amber fog, sodium streetlamps & rain-slick teal",
        "default_interval": 3.2,
        "default_transition": 22,
        "swatches": ["#ff7b00", "#00b4d8", "#d95d00", "#006d77"],
        "steps": [
            _xy_step("Smog Amber",      "#ff7b00", 88),
            _xy_step("Rain Cyan",       "#00b4d8", 76),
            _xy_step("Sodium Street",   "#e85d04", 92),
            _xy_step("Neon Teal",       "#008b8b", 70),
            _xy_step("Haze Gold",       "#ff9e00", 82),
            _xy_step("Midnight Cyan",   "#0077b6", 68),
        ],
    },
    "synthwave": {
        "id": "synthwave",
        "name": "Synthwave",
        "emoji": "🌆",
        "category": "cyberpunk",
        "description": "80s outrun sunset orange, laser magenta & ultraviolet horizon",
        "default_interval": 2.4,
        "default_transition": 12,
        "swatches": ["#ff5e00", "#ff007f", "#9d4edd", "#00bbf9"],
        "steps": [
            _xy_step("Outrun Orange",   "#ff5e00", 98),
            _xy_step("Laser Magenta",   "#ff007f", 100),
            _xy_step("Ultraviolet",     "#9d4edd", 86),
            _xy_step("Electric Blue",   "#00bbf9", 94),
            _xy_step("Miami Pink",      "#ff4da6", 96),
            _xy_step("Arcade Violet",   "#6a00f4", 84),
        ],
    },
    "matrix": {
        "id": "matrix",
        "name": "Matrix Rain",
        "emoji": "💚",
        "category": "cyberpunk",
        "description": "CRT phosphor green digital rain with pulsing intensity",
        "default_interval": 1.8,
        "default_transition": 7,
        "swatches": ["#00ff41", "#008f11", "#39ff14", "#003b00"],
        "steps": [
            _xy_step("Phosphor Green",  "#00ff41", 100),
            _xy_step("Deep Emerald",    "#008f11", 58),
            _xy_step("Terminal Lime",   "#39ff14", 92),
            _xy_step("Dark Jade",       "#006422", 48),
            _xy_step("Matrix Mint",     "#52ff88", 85),
            _xy_step("Code Green",      "#00c832", 68),
        ],
    },
    "alert": {
        "id": "alert",
        "name": "Cyber Alert",
        "emoji": "🚨",
        "category": "cyberpunk",
        "description": "High-contrast crimson & electric cyan tactical pulse",
        "default_interval": 1.1,
        "default_transition": 2,
        "swatches": ["#ff0022", "#990011", "#00d4ff", "#ff1e2d"],
        "steps": [
            _xy_step("Red Alert",       "#ff0022", 100),
            _xy_step("Crimson Low",     "#cc0018", 45),
            _xy_step("Tactical Cyan",   "#00d4ff", 100),
            _xy_step("Deep Pulse",      "#0044aa", 45),
        ],
    },

    # --- Calm & Ambient ---
    "fireplace": {
        "id": "fireplace",
        "name": "Fireplace",
        "emoji": "🔥",
        "category": "calm",
        "description": "Organic warm ember & flame flicker with gentle brightness dance",
        "default_interval": 1.4,
        "default_transition": 9,
        "swatches": ["#ff5400", "#ff8500", "#ffb703", "#cc3300"],
        "dynamic": "fireplace",
        "steps": [
            _xy_step("Deep Ember",      "#e63900", 56),
            _xy_step("Hearth Flame",    "#ff6d00", 78),
            _xy_step("Warm Spark",      "#ff9e00", 86),
            _xy_step("Glowing Coal",    "#d64000", 50),
            _xy_step("Amber Flicker",   "#ff7b00", 72),
            _xy_step("Golden Tip",      "#ffb703", 82),
        ],
    },
    "aurora": {
        "id": "aurora",
        "name": "Aurora Borealis",
        "emoji": "🌌",
        "category": "calm",
        "description": "Slow-gliding northern lights in arctic teal, emerald & soft violet",
        "default_interval": 5.5,
        "default_transition": 42,
        "swatches": ["#00d9a5", "#00b4d8", "#7c3aed", "#10b981"],
        "steps": [
            _xy_step("Borealis Green",  "#10b981", 84),
            _xy_step("Arctic Teal",     "#00d9a5", 88),
            _xy_step("Glacial Cyan",    "#00b4d8", 76),
            _xy_step("Deep Sea",        "#0284c7", 68),
            _xy_step("Aurora Violet",   "#7c3aed", 72),
            _xy_step("Polar Mint",      "#34d399", 82),
        ],
    },
    "sunset": {
        "id": "sunset",
        "name": "Sunset Glow",
        "emoji": "🌅",
        "category": "calm",
        "description": "Warm peach, rose gold, soft coral & twilight amber drift",
        "default_interval": 4.5,
        "default_transition": 32,
        "swatches": ["#ff8c42", "#ff5e78", "#ffb56b", "#9b5de5"],
        "steps": [
            _xy_step("Golden Peach",    "#ffb56b", 88),
            _xy_step("Warm Apricot",    "#ff8c42", 84),
            _xy_step("Rose Gold",       "#ff6b8b", 78),
            _xy_step("Soft Coral",      "#ff7557", 82),
            _xy_step("Twilight Mauve",  "#9b5de5", 66),
            _xy_step("Honey Dusk",      "#ffa94d", 80),
        ],
    },
    "zen": {
        "id": "zen",
        "name": "Zen Breathe",
        "emoji": "🧘",
        "category": "calm",
        "description": "Gentle warm-white candle breathing (2400K–2800K, 52%–88%)",
        "default_interval": 3.5,
        "default_transition": 30,
        "swatches": ["#ffd4a3", "#ffb973", "#ffe1bd", "#ffa857"],
        "steps": [
            _ct_step("Inhale Warm (2700K)",  2700, 88),
            _ct_step("Soft Hold (2600K)",    2600, 74),
            _ct_step("Exhale Calm (2400K)",  2400, 52),
            _ct_step("Gentle Rise (2550K)",  2550, 68),
            _ct_step("Warm Glow (2800K)",    2800, 84),
            _ct_step("Deep Calm (2400K)",    2400, 56),
        ],
    },
    "circadian": {
        "id": "circadian",
        "name": "Circadian Day",
        "emoji": "☀️",
        "category": "calm",
        "description": "Tracks Seattle time of day: crisp daylight → golden dusk → cozy night",
        "default_interval": 30.0,
        "default_transition": 50,
        "swatches": ["#fff4e0", "#ffe0b2", "#ffb76b", "#ff8c42"],
        "dynamic": "circadian",
        "steps": [],
    },
    "sleep_fade": {
        "id": "sleep_fade",
        "name": "Sleep Fade",
        "emoji": "🌙",
        "category": "calm",
        "description": "Smoothly dims warm amber over 15–30 min then turns off cleanly",
        "default_interval": 10.0,
        "default_transition": 80,
        "default_duration_min": 15,
        "swatches": ["#ffbe76", "#ff9f43", "#e67e22", "#6c3a14"],
        "dynamic": "sleep_fade",
        "steps": [],
    },

    # --- Seasonal & Classic ---
    "xmas": {
        "id": "xmas",
        "name": "Xmas Classic",
        "emoji": "🎄",
        "category": "seasonal",
        "description": "Festive red, emerald green, warm gold & frost holiday cycle",
        "default_interval": 2.5,
        "default_transition": 10,
        "swatches": ["#ef4444", "#10b981", "#f59e0b", "#bae6fd"],
        "steps": [
            _xy_step("Christmas Red",  "#ef4444", 100, (44236, 20644)),
            _xy_step("Emerald Green",  "#10b981", 100, (11272, 46202)),
            _xy_step("Warm Gold",      "#f59e0b", 100, (34078, 28508)),
            _xy_step("Candy Cane Red", "#f43f5e", 100, (42598, 19005)),
            _xy_step("Pine Green",     "#22c55e", 100, (12124, 44564)),
            _xy_step("Snow Frost",     "#bae6fd", 100, (18678, 19988)),
        ],
    },
    "rainbow": {
        "id": "rainbow",
        "name": "Rainbow Prism",
        "emoji": "🌈",
        "category": "seasonal",
        "description": "Silky 12-step full-spectrum color wheel across both sticks",
        "default_interval": 2.2,
        "default_transition": 18,
        "swatches": ["#ff2a2a", "#ffb700", "#00e676", "#2979ff"],
        "steps": [
            _xy_step("Crimson",        "#ff1e2d", 95),
            _xy_step("Tangerine",      "#ff7b00", 95),
            _xy_step("Solar Yellow",   "#ffd600", 95),
            _xy_step("Chartreuse",     "#80ff00", 95),
            _xy_step("Emerald",        "#00e676", 95),
            _xy_step("Aquamarine",     "#00f5d4", 95),
            _xy_step("Sky Cyan",       "#00bbf9", 95),
            _xy_step("Cobalt Blue",    "#2979ff", 95),
            _xy_step("Royal Indigo",   "#5e35b1", 95),
            _xy_step("Electric Violet","#9d4edd", 95),
            _xy_step("Hot Magenta",    "#ff00aa", 95),
            _xy_step("Rose Pink",      "#ff4d79", 95),
        ],
    },
}

SCENE_ORDER = [
    "cyberpunk", "bladerunner", "synthwave", "matrix", "alert",
    "fireplace", "aurora", "sunset", "zen", "circadian", "sleep_fade",
    "xmas", "rainbow",
]

CATEGORY_LABELS = {
    "cyberpunk": "Cyberpunk & Neon",
    "calm": "Calm & Ambient",
    "seasonal": "Seasonal & Classic",
}


def get_scene(scene_id: str | None) -> dict[str, Any]:
    sid = str(scene_id or "xmas").strip().lower()
    return SCENES.get(sid, SCENES["xmas"])


def list_scenes_metadata() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sid in SCENE_ORDER:
        sc = SCENES[sid]
        item: dict[str, Any] = {
            "id": sc["id"],
            "name": sc["name"],
            "emoji": sc["emoji"],
            "category": sc["category"],
            "category_label": CATEGORY_LABELS.get(sc["category"], sc["category"]),
            "description": sc["description"],
            "default_interval": sc["default_interval"],
            "default_transition": sc["default_transition"],
            "swatches": sc["swatches"],
        }
        if "default_duration_min" in sc:
            item["default_duration_min"] = sc["default_duration_min"]
        out.append(item)
    return out


def _circadian_target(now_ts: float) -> tuple[str, int, int]:
    """Compute (phase_label, kelvin, brightness_pct) from local system time."""
    dt = datetime.datetime.fromtimestamp(now_ts)
    h = dt.hour + dt.minute / 60.0
    if 6.0 <= h < 8.5:
        frac = (h - 6.0) / 2.5
        k = round(2700 + frac * (4300 - 2700))
        bri = round(60 + frac * 30)
        return (f"Sunrise ({k}K)", k, bri)
    if 8.5 <= h < 16.5:
        # Gentle noon peak around 5200K
        mid = 1.0 - abs(h - 12.5) / 4.0
        k = round(4500 + mid * 700)
        return (f"Daylight ({k}K)", k, 100)
    if 16.5 <= h < 20.0:
        frac = (h - 16.5) / 3.5
        k = round(4500 - frac * (4500 - 2700))
        bri = round(95 - frac * 15)
        return (f"Golden Dusk ({k}K)", k, bri)
    if 20.0 <= h < 22.5:
        frac = (h - 20.0) / 2.5
        k = round(2700 - frac * (2700 - 2200))
        bri = round(78 - frac * 30)
        return (f"Cozy Evening ({k}K)", k, bri)
    return ("Late Night (2100K)", 2100, 32)


def compute_scene_step(
    scene_id: str,
    now_ts: float,
    started_ts: float,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute the exact light step for `scene_id` at wall-clock `now_ts`."""
    cfg = cfg or {}
    sc = get_scene(scene_id)
    sid = sc["id"]
    interval = max(0.8, float(cfg.get("interval") or sc["default_interval"]))
    trans = max(0, min(600, int(cfg.get("transition") if cfg.get("transition") is not None else sc["default_transition"])))
    phase = int(cfg.get("phase", 0))
    dyn = sc.get("dynamic")

    if dyn == "circadian":
        label, kelvin, bri = _circadian_target(now_ts)
        return {
            "scene": sid,
            "emoji": sc["emoji"],
            "scene_name": sc["name"],
            "label": label,
            "mode": "temp",
            "kelvin": kelvin,
            "brightness": bri,
            "transition": trans,
            "interval": interval,
            "hex": kelvin_to_hex(kelvin),
            "done": False,
        }

    if dyn == "sleep_fade":
        dur_min = max(1.0, min(120.0, float(cfg.get("duration_min") or sc.get("default_duration_min", 15))))
        dur_sec = dur_min * 60.0
        elapsed = max(0.0, now_ts - float(started_ts or now_ts))
        frac = min(1.0, elapsed / dur_sec)
        if frac >= 1.0:
            return {
                "scene": sid,
                "emoji": sc["emoji"],
                "scene_name": sc["name"],
                "label": "Sleep Fade Complete (Off)",
                "mode": "temp",
                "kelvin": 2000,
                "brightness": 1,
                "transition": 20,
                "interval": interval,
                "hex": "#331a00",
                "done": True,
            }
        # Smooth ease-out curve from 78% @ 2700K -> 4% @ 2000K
        kelvin = round(2700 - frac * 700)
        bri = max(4, round(78 * ((1.0 - frac) ** 1.35)))
        rem_min = max(1, math.ceil((dur_sec - elapsed) / 60.0))
        return {
            "scene": sid,
            "emoji": sc["emoji"],
            "scene_name": sc["name"],
            "label": f"Dimming {bri}% · {rem_min}m left",
            "mode": "temp",
            "kelvin": kelvin,
            "brightness": bri,
            "transition": trans,
            "interval": interval,
            "hex": kelvin_to_hex(kelvin),
            "done": False,
        }

    steps = sc["steps"]
    slot = int(now_ts / interval)

    if dyn == "fireplace":
        # Deterministic pseudo-random organic flicker per (slot, phase) so two sticks
        # shimmer naturally without identical lockstep or needing shared RNG state.
        h = ((slot * 2654435761) ^ ((phase + 1) * 2246822519)) & 0xFFFFFFFF
        base = steps[h % len(steps)]
        jitter_bri = ((h >> 8) % 21) - 10  # -10..+10%
        bri = max(42, min(92, int(base["brightness"]) + jitter_bri))
        jitter_x = ((h >> 16) % 1400) - 700
        jitter_y = ((h >> 22) % 900) - 450
        step_trans = max(4, min(18, trans + (((h >> 4) % 7) - 3)))
        return {
            "scene": sid,
            "emoji": sc["emoji"],
            "scene_name": sc["name"],
            "label": f"{base['label']} ({bri}%)",
            "mode": "xy",
            "x": max(1000, min(65000, int(base["x"]) + jitter_x)),
            "y": max(1000, min(65000, int(base["y"]) + jitter_y)),
            "brightness": bri,
            "transition": step_trans,
            "interval": interval,
            "hex": base["hex"],
            "done": False,
        }

    # Standard wall-clock lockstep palette scene (Mirror phase=0 vs Complementary phase=1..N)
    step_idx = (slot + phase) % len(steps)
    st = steps[step_idx]
    out: dict[str, Any] = {
        "scene": sid,
        "emoji": sc["emoji"],
        "scene_name": sc["name"],
        "label": st["label"],
        "mode": st["mode"],
        "brightness": int(st.get("brightness", 100)),
        "transition": trans,
        "interval": interval,
        "hex": st["hex"],
        "done": False,
    }
    if st["mode"] == "xy":
        out["x"] = int(st["x"])
        out["y"] = int(st["y"])
    else:
        out["kelvin"] = int(st["kelvin"])
    return out
