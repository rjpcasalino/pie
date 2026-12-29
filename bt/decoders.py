"""Bluetooth BLE & Classic BR/EDR protocol decoders, vendor lookup, and device classification."""

from __future__ import annotations

import os
import re
import struct
from typing import Any

POWERVIEW_SHADE_TYPES: dict[int, str] = {
    1: "Designer Roller",
    4: "Roman",
    5: "Bottom Up",
    6: "Duette",
    7: "Top Down",
    8: "Duette TDBU",
    9: "Duette DuoLite TDBU",
    10: "Duette SkyLift",
    18: "Pirouette",
    19: "Provenance Woven Wood",
    23: "Silhouette",
    31: "Vignette",
    32: "Vignette",
    33: "Duette Architella TDBU",
    38: "Silhouette Duolite",
    39: "Parkland",
    40: "Everwood Blinds",
    42: "Roller Blind",
    43: "Facette",
    44: "Twist",
    47: "Pleated TDBU",
    49: "AC Roller",
    51: "Venetian Tilt",
    52: "Banded Shades",
    53: "Sonnette",
    62: "Venetian Tilt",
    65: "Vignette Duolite",
    66: "Palm Beach Shutters",
    72: "Silhouette",
    74: "Luminette Left",
    75: "Luminette Right",
    79: "Duolite Lift",
    84: "Vignette",
    95: "Aura Illuminated",
    100: "Venetian Wood Blinds",
    103: "Designer Banded Tilt",
    104: "Aria Soft Blinds",
    105: "Aria Soft Blinds",
    108: "Duette DuoMotion",
}


def _decode_powerview_v2(payload: bytes) -> dict[str, Any] | None:
    if len(payload) != 9:
        return None
    home_id = int.from_bytes(payload[0:2], "little")
    type_id = int(payload[2])
    flags = payload[3] & 0x03
    pos1_raw = ((payload[4] & 0x0F) << 6) | ((payload[3] >> 2) & 0x3F)
    pos1_pct = round(pos1_raw / 10.0, 1)
    tilt_pct = int(payload[7])
    bat_map = {3: 100, 2: 50, 1: 20, 0: 0}
    battery_pct = bat_map.get((payload[8] >> 6) & 0x03, 100)
    model_name = POWERVIEW_SHADE_TYPES.get(type_id, f"PowerView Shade (Type {type_id})")
    return {
        "home_id_hex": f"0x{home_id:04x}",
        "type_id": type_id,
        "model_name": model_name,
        "position_pct": pos1_pct,
        "tilt_pct": tilt_pct,
        "is_opening": flags == 0x02,
        "is_closing": flags == 0x01,
        "battery_pct": battery_pct,
    }

# Bluetooth SIG Company Identifiers (common consumer, audio, IoT, auto, medical, smart home vendors)
COMPANY_IDS: dict[int, str] = {
    0x0001: "Nokia",
    0x0002: "Intel",
    0x0003: "IBM",
    0x0004: "Toshiba",
    0x0006: "Microsoft",
    0x000A: "Qualcomm",
    0x000D: "Texas Instruments",
    0x000F: "Broadcom",
    0x0010: "Motorola",
    0x001D: "Qualcomm",
    0x0030: "ST Microelectronics",
    0x0046: "MediaTek",
    0x004C: "Apple",
    0x0057: "Harman / JBL",
    0x0059: "Nordic Semiconductor",
    0x005D: "Realtek",
    0x0065: "HP Inc.",
    0x0075: "Samsung",
    0x0078: "Nike",
    0x0087: "Garmin",
    0x008A: "Jawbone",
    0x009E: "Bose",
    0x00A1: "Logitech",
    0x00B5: "Swirl",
    0x00C4: "LG Electronics",
    0x00D2: "Dialog Semiconductor",
    0x00E0: "Google",
    0x00F0: "PayPal",
    0x0104: "Bang & Olufsen",
    0x0106: "Sennheiser",
    0x010F: "HiSilicon",
    0x0118: "Radius Networks",
    0x012D: "Sony",
    0x0131: "Cypress",
    0x013A: "Tencent",
    0x0157: "Anhui Huami (Amazfit)",
    0x015D: "Estimote",
    0x0171: "Amazon",
    0x018E: "Google (Nest)",
    0x019A: "Vizio",
    0x01AB: "Meta / Oculus",
    0x01B5: "Nest Labs",
    0x01DA: "Logitech",
    0x01E5: "Polar",
    0x0211: "Telink",
    0x022B: "Tesla",
    0x027D: "Huawei",
    0x02D5: "OMRON",
    0x02E5: "Espressif",
    0x02FF: "Silicon Labs",
    0x0310: "SGL",
    0x038F: "Xiaomi",
    0x0397: "Lego",
    0x03C2: "Snapchat",
    0x03DA: "Enphase",
    0x0401: "Roku",
    0x0434: "Hatch Baby",
    0x0499: "Ruuvi",
    0x04B8: "Epson",
    0x0528: "Lunera",
    0x0553: "Nintendo",
    0x058E: "Meta",
    0x05A7: "Sonos",
    0x05AC: "Apple",
    0x060F: "Signify (Philips Hue)",
    0x0642: "Oura Health",
    0x067C: "Tile",
    0x068E: "Razer",
    0x06E1: "Wyze",
    0x072F: "OnePlus",
    0x0757: "Ring",
    0x079A: "Oppo",
    0x07D0: "Govee",
    0x0819: "Hunter Douglas",
    0x0822: "Shenzhen Goodix",
    0x0870: "Wyze Labs",
    0x0878: "Chamberlain (myQ)",
    0x08AA: "Peloton",
    0x08EC: "Anker / Soundcore",
    0x0969: "SwitchBot (Woan)",
    0x09C8: "Nothing Technology",
    0x0A12: "Dyson",
    0x0B09: "Oral-B",
    0x0B83: "Roborock",
    0x0D00: "Fitbit",
    0x2702: "Govee",
    0x8801: "Govee",
    0x8802: "Govee",
    0xEC88: "Govee",
}

# Standard & well-known 16-bit and custom BLE Service UUIDs
SERVICE_UUID_16: dict[str, str] = {
    "1800": "Generic Access",
    "1801": "Generic Attribute",
    "1802": "Immediate Alert",
    "1803": "Link Loss",
    "1804": "Tx Power",
    "1805": "Current Time",
    "1808": "Glucose",
    "1809": "Health Thermometer",
    "180a": "Device Information",
    "180d": "Heart Rate",
    "180f": "Battery Service",
    "1810": "Blood Pressure",
    "1812": "HID (Keyboard/Mouse)",
    "1814": "Running Speed/Cadence",
    "1816": "Cycling Speed/Cadence",
    "1818": "Cycling Power",
    "181a": "Environmental Sensing",
    "181b": "Body Composition",
    "181c": "User Data",
    "181d": "Weight Scale",
    "1826": "Fitness Machine",
    "184e": "Audio Stream Control",
    "184f": "Broadcast Audio Scan",
    "1853": "Common Audio (LE Audio)",
    "fc9f": "Google Nearby",
    "fcd2": "BTHome v2",
    "fd2a": "Sony",
    "fd3d": "SwitchBot",
    "fd44": "Apple Find My",
    "fd5a": "Samsung SmartTag",
    "fd6f": "Exposure Notification",
    "fd72": "Logitech",
    "fd87": "Google",
    "fdab": "Xiaomi",
    "fdb2": "Roku",
    "fdc1": "Hunter Douglas PowerView",
    "fdf7": "HP Inc.",
    "fe03": "Amazon",
    "fe07": "Sonos",
    "fe0f": "Signify (Philips Hue)",
    "fe15": "Amazon",
    "fe26": "Google",
    "fe2c": "Google Fast Pair",
    "fe3c": "Alibaba",
    "fe50": "Google",
    "fe59": "Nordic DFU",
    "fe65": "Chipolo Tracker",
    "fe78": "Hewlett-Packard",
    "fe8f": "Philips Lighting",
    "fe95": "Xiaomi MiBeacon",
    "fe9f": "Google",
    "fea0": "Google Chromecast",
    "feaa": "Google Eddystone / FMDN",
    "feaf": "Nest Labs",
    "febe": "Bose",
    "fec7": "Apple Notification Center",
    "fec8": "Apple",
    "fec9": "Apple",
    "fed8": "Google",
    "feec": "Tile Tracker",
    "feed": "Tile Tracker",
    "fef3": "Google",
    "fef5": "Dialog Semiconductor",
    "ff00": "Custom Vendor Service",
    "fff0": "Custom Vendor Service",
    "bae55b96-7d19-458d-970c-50613d801bc9": "Silabs DMP Light",
    "1d14d6ee-fd63-4fa1-bfa4-8f47b42119f0": "Silabs OTA DFU",
    "cba20d00-224d-11e6-9fb8-0002a5d5c51b": "SwitchBot Control",
}

APPLE_AIRPODS_MODELS: dict[int, str] = {
    0x0220: "AirPods (1st Gen)",
    0x0F20: "AirPods (2nd Gen)",
    0x1320: "AirPods (3rd Gen)",
    0x1920: "AirPods (4th Gen)",
    0x1B20: "AirPods (4th Gen ANC)",
    0x0E20: "AirPods Pro (1st Gen)",
    0x1420: "AirPods Pro (2nd Gen)",
    0x2420: "AirPods Pro (2nd Gen USB-C)",
    0x0A20: "AirPods Max",
    0x1F20: "AirPods Max (USB-C)",
    0x0320: "Powerbeats3",
    0x0520: "BeatsX",
    0x0620: "Beats Solo3",
    0x0920: "Beats Studio3",
    0x0B20: "Powerbeats Pro",
    0x0C20: "Beats Solo Pro",
    0x1020: "Beats Flex",
    0x1120: "Beats Studio Buds",
    0x1220: "Beats Fit Pro",
    0x1620: "Beats Studio Buds+",
    0x1720: "Beats Studio Pro",
    0x2520: "Beats Solo 4",
}

APPLE_NEARBY_ACTIONS: dict[int, str] = {
    0x01: "Apple TV Setup",
    0x04: "Mobile Backup",
    0x05: "Watch Setup",
    0x06: "Apple TV Pair",
    0x07: "Internet Relay",
    0x08: "Wi-Fi Password Share",
    0x09: "iOS Setup",
    0x0A: "Repair",
    0x0B: "Speaker / HomePod Setup",
    0x0C: "Apple Pay",
    0x0D: "Whole Home Audio Setup",
    0x0E: "Developer Tools Pairing",
    0x0F: "Answered Call",
    0x10: "Ended Call",
    0x11: "DD Ping",
    0x12: "DD Pong",
    0x13: "Remote AutoFill",
    0x14: "Companion Link Proximity",
    0x15: "Remote Management",
    0x16: "Remote AutoFill Pong",
    0x17: "Remote Display",
    0x19: "HomePod Setup",
    0x20: "Join This Apple TV",
    0x27: "Apple TV Connecting",
}

APPLE_ACTIVITY_LEVELS: dict[int, str] = {
    0x00: "Activity Unknown",
    0x01: "Idle / Locked",
    0x03: "Audio Playing (Locked)",
    0x05: "Screen On (Idle)",
    0x07: "Screen On (Active)",
    0x09: "Video Playing",
    0x0A: "Watch on Wrist",
    0x0B: "Recent User Interaction",
    0x0D: "Driving",
    0x0E: "Phone Call",
}

MAJOR_DEVICE_CLASSES: dict[int, tuple[str, str]] = {
    0x00: ("Misc", "Unknown"),
    0x01: ("Computer", "Computer"),
    0x02: ("Phone", "Phone"),
    0x03: ("LAN / Network", "Smart Home"),
    0x04: ("Audio / Video", "Audio"),
    0x05: ("Peripheral", "Peripheral"),
    0x06: ("Imaging", "Peripheral"),
    0x07: ("Wearable", "Wearable"),
    0x08: ("Toy", "Unknown"),
    0x09: ("Health", "Sensor"),
    0x1F: ("Uncategorized", "Unknown"),
}

MINOR_DEVICE_CLASSES: dict[tuple[int, int], str] = {
    (0x01, 0x01): "Desktop",
    (0x01, 0x02): "Server",
    (0x01, 0x03): "Laptop",
    (0x01, 0x04): "Handheld PC",
    (0x01, 0x06): "Wearable Computer",
    (0x01, 0x07): "Tablet",
    (0x02, 0x01): "Cellular",
    (0x02, 0x02): "Cordless Phone",
    (0x02, 0x03): "Smartphone",
    (0x04, 0x01): "Wearable Headset",
    (0x04, 0x02): "Hands-free Audio",
    (0x04, 0x04): "Microphone",
    (0x04, 0x05): "Loudspeaker",
    (0x04, 0x06): "Headphones",
    (0x04, 0x07): "Portable Audio",
    (0x04, 0x08): "Car Audio",
    (0x04, 0x09): "Set-top Box",
    (0x04, 0x0A): "HiFi Audio",
    (0x04, 0x0E): "Video Display / Loudspeaker",
    (0x04, 0x0F): "Video Conferencing",
    (0x04, 0x12): "Gaming / Toy",
    (0x05, 0x01): "Joystick",
    (0x05, 0x02): "Gamepad",
    (0x05, 0x03): "Remote Control",
    (0x05, 0x10): "Keyboard",
    (0x05, 0x20): "Mouse / Pointing",
    (0x05, 0x30): "Keyboard + Mouse",
    (0x06, 0x04): "Display",
    (0x06, 0x08): "Camera",
    (0x06, 0x10): "Scanner",
    (0x06, 0x20): "Printer",
    (0x07, 0x01): "Wristwatch",
    (0x07, 0x05): "Glasses",
}

OUI_DB: dict[str, str] = {}


def load_oui_db(paths: list[str] | None = None) -> int:
    """Load IEEE OUI database (hwdata oui.txt) into OUI_DB keyed by 6-char uppercase hex."""
    candidates = paths or [
        os.environ.get("BT_RADAR_OUI_FILE", ""),
        "/run/current-system/sw/share/hwdata/oui.txt",
        "/usr/share/hwdata/oui.txt",
        "/usr/share/misc/oui.txt",
    ]
    pat = re.compile(r"^([0-9A-Fa-f]{6})\s+\(base 16\)\s+(.+)$")
    for p in candidates:
        if not p or not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    m = pat.match(line)
                    if m:
                        OUI_DB[m.group(1).upper()] = m.group(2).strip()
            if OUI_DB:
                return len(OUI_DB)
        except OSError:
            continue
    return len(OUI_DB)


def lookup_oui(mac: str) -> str | None:
    prefix = mac.replace(":", "").replace("-", "").upper()[:6]
    if len(prefix) != 6:
        return None
    return OUI_DB.get(prefix)


def classify_address_type(mac: str, bluez_addr_type: str | None, transport: str) -> str:
    """Return Public, Random Static, Rotating RPA, or Non-Resolvable Random."""
    if transport == "Classic":
        return "Public"
    if bluez_addr_type == "public":
        return "Public"
    try:
        first_byte = int(mac.split(":")[0], 16)
    except Exception:
        return "Unknown"
    top2 = (first_byte >> 6) & 0x03
    if bluez_addr_type == "random":
        if top2 == 0b11:
            return "Random Static"
        if top2 == 0b01:
            return "Rotating RPA"
        if top2 == 0b00:
            return "Non-Resolvable"
        return "Random"
    if lookup_oui(mac):
        return "Public"
    if top2 == 0b01:
        return "Rotating RPA"
    if top2 == 0b11:
        return "Random Static"
    return "Public"


def rssi_proximity(rssi: int | None) -> str:
    if rssi is None:
        return "Unknown"
    if rssi >= -55:
        return "Immediate"
    if rssi >= -70:
        return "Near"
    if rssi >= -84:
        return "Room"
    return "Far"


def short_uuid(u: str) -> str:
    u_low = u.lower().strip()
    if u_low.endswith("-0000-1000-8000-00805f9b34fb") and len(u_low) == 36:
        return u_low[4:8]
    if len(u_low) == 4:
        return u_low
    return u_low


def decode_cod(cod: int) -> dict[str, Any]:
    """Decode 24-bit Classic Bluetooth Class of Device."""
    major = (cod >> 8) & 0x1F
    minor = (cod >> 2) & 0x3F
    svc_bits = (cod >> 13) & 0x7FF
    major_name, category = MAJOR_DEVICE_CLASSES.get(major, ("Other", "Unknown"))
    minor_name = MINOR_DEVICE_CLASSES.get((major, minor))
    services = []
    svc_map = [
        (0, "Limited Discoverable"),
        (3, "Positioning"),
        (4, "Networking"),
        (5, "Rendering"),
        (6, "Capturing"),
        (7, "Object Transfer"),
        (8, "Audio"),
        (9, "Telephony"),
        (10, "Information"),
    ]
    for bit, label in svc_map:
        if svc_bits & (1 << bit):
            services.append(label)
    desc = f"{major_name}: {minor_name}" if minor_name else major_name
    if minor_name in ("Video Display / Loudspeaker", "Set-top Box"):
        category = "TV/Media"
    return {
        "cod_hex": f"0x{cod:06x}",
        "major": major_name,
        "minor": minor_name or "",
        "description": desc,
        "services": services,
        "category": category,
    }


def _decode_apple_continuity(payload: bytes) -> dict[str, Any]:
    """Parse Apple 0x004C Continuity TLV frames."""
    res: dict[str, Any] = {"vendor": "Apple", "category": "Apple", "protocols": []}
    i = 0
    n = len(payload)
    while i + 2 <= n:
        ptype = payload[i]
        plen = payload[i + 1]
        data = payload[i + 2 : i + 2 + plen]
        i += 2 + plen

        if ptype == 0x02 and len(data) >= 21:
            uuid_hex = data[0:16].hex()
            uuid_str = f"{uuid_hex[0:8]}-{uuid_hex[8:12]}-{uuid_hex[12:16]}-{uuid_hex[16:20]}-{uuid_hex[20:32]}"
            major, minor = struct.unpack(">HH", data[16:20])
            tx_pwr = struct.unpack("b", data[20:21])[0]
            res["protocols"].append("iBeacon")
            res["device_type"] = "iBeacon"
            res["ibeacon"] = {"uuid": uuid_str, "major": major, "minor": minor, "tx_power": tx_pwr}
        elif ptype == 0x05:
            res["protocols"].append("AirDrop")
            res.setdefault("device_type", "Apple Device (AirDrop)")
        elif ptype == 0x07 and len(data) >= 3:
            res["protocols"].append("Proximity Pairing")
            res["category"] = "Audio"
            model_id = (data[1] << 8) | data[2]
            model = APPLE_AIRPODS_MODELS.get(model_id, f"Apple Audio (0x{model_id:04x})")
            res["device_type"] = model
            if len(data) >= 8:
                b6, b7 = data[6], data[7]
                left = (b6 >> 4) & 0x0F
                right = b6 & 0x0F
                case = b7 & 0x0F
                bat = {}
                if 0 <= left <= 10:
                    bat["left_pct"] = left * 10
                if 0 <= right <= 10:
                    bat["right_pct"] = right * 10
                if 0 <= case <= 10:
                    bat["case_pct"] = case * 10
                if bat:
                    res["battery"] = bat
        elif ptype == 0x09:
            res["protocols"].append("AirPlay Target")
            res["category"] = "TV/Media"
            res.setdefault("device_type", "AirPlay Target (Apple TV / Speaker)")
        elif ptype == 0x0A:
            res["protocols"].append("AirPlay Source")
            res.setdefault("device_type", "Apple Device (AirPlay)")
        elif ptype == 0x0C:
            res["protocols"].append("Handoff")
            res.setdefault("device_type", "Apple Device (Handoff)")
        elif ptype == 0x0F and len(data) >= 2:
            action = data[1]
            act_name = APPLE_NEARBY_ACTIONS.get(action, f"Action 0x{action:02x}")
            res["protocols"].append(f"Nearby Action: {act_name}")
            res.setdefault("device_type", f"Apple ({act_name})")
        elif ptype == 0x10 and len(data) >= 2:
            activity = data[0] & 0x0F
            act_str = APPLE_ACTIVITY_LEVELS.get(activity, f"State 0x{activity:x}")
            res["protocols"].append(f"Nearby Info ({act_str})")
            res["activity"] = act_str
            res.setdefault("device_type", "iPhone / Mac / iPad")
        elif ptype == 0x12:
            status_byte = data[0] if data else 0
            bat_bits = (status_byte >> 6) & 0x03
            bat_str = ["Full", "Medium", "Low", "Critical"][bat_bits]
            fm_dev_bits = (status_byte >> 4) & 0x03
            fm_dev_names = {
                0: "Apple Device",
                1: "AirTag",
                2: "Find My Accessory",
                3: "AirPods",
            }
            fm_kind = fm_dev_names.get(fm_dev_bits, "Find My Device")
            if len(data) >= 25:
                # 25+ byte Offline Finding payload = device separated from owner (true tracker beacon)
                res["protocols"].append("Find My / AirTag (Separated)")
                res["is_tracker"] = True
                res["category"] = "Tracker"
                res["device_type"] = f"{fm_kind} / Find My Tracker (Separated)"
                res["tracker_state"] = f"Separated from owner · Battery {bat_str}"
            else:
                # Short 2-byte Owner-Nearby beacon is broadcast by every nearby iPhone/Mac/iPad/Watch/AirPods
                # and rotates its BLE MAC every ~15 minutes (~96 MACs/day/device); keep under Apple, not Tracker.
                res["protocols"].append("Apple Find My")
                res.setdefault("category", "Apple")
                res["device_type"] = "Apple Find My (Owner Nearby)"
                res["tracker_state"] = f"Owner nearby · Battery {bat_str}"
        else:
            res["protocols"].append(f"Continuity 0x{ptype:02x}")
            res.setdefault("device_type", "Apple Device")
    return res


def _decode_switchbot(svc_data: bytes, mfg_data: bytes | None) -> dict[str, Any] | None:
    """Decode SwitchBot Meter/Bot/Hub BLE service data (0xFD3D) or mfg data (0x0969)."""
    out: dict[str, Any] = {"vendor": "SwitchBot", "category": "Smart Home", "controllable_profile": "switchbot"}
    if svc_data and len(svc_data) >= 3:
        dtype = svc_data[0] & 0x7F
        bat = svc_data[2] & 0x7F
        type_names = {
            0x48: "SwitchBot Bot",
            0x54: "SwitchBot Meter",
            0x69: "SwitchBot Meter Plus",
            0x77: "SwitchBot Outdoor Meter",
            0x63: "SwitchBot Curtain",
            0x64: "SwitchBot Contact Sensor",
            0x73: "SwitchBot Motion Sensor",
            0x76: "SwitchBot Hub",
        }
        out["device_type"] = type_names.get(dtype, f"SwitchBot (0x{dtype:02x})")
        if 0 <= bat <= 100:
            out["battery_pct"] = bat
        if dtype in (0x54, 0x69, 0x77) and len(svc_data) >= 6:
            out["category"] = "Sensor"
            out["controllable_profile"] = ""
            temp_frac = (svc_data[3] & 0x0F) * 0.1
            temp_int = svc_data[4] & 0x7F
            pos = bool(svc_data[4] & 0x80)
            temp_c = (temp_int + temp_frac) if pos else -(temp_int + temp_frac)
            humidity = svc_data[5] & 0x7F
            out["sensor"] = {
                "temp_c": round(temp_c, 1),
                "temp_f": round(temp_c * 9.0 / 5.0 + 32.0, 1),
                "humidity_pct": humidity,
                "battery_pct": bat,
            }
        elif dtype in (0x64, 0x73):
            out["category"] = "Sensor"
            out["controllable_profile"] = ""
        return out
    if mfg_data and len(mfg_data) >= 12:
        temp_frac = (mfg_data[8] & 0x0F) * 0.1
        temp_int = mfg_data[9] & 0x7F
        pos = bool(mfg_data[9] & 0x80)
        temp_c = (temp_int + temp_frac) if pos else -(temp_int + temp_frac)
        humidity = mfg_data[10] & 0x7F
        if -40 <= temp_c <= 85 and 0 <= humidity <= 100 and (temp_int != 0 or humidity != 0):
            out["category"] = "Sensor"
            out["device_type"] = "SwitchBot Meter"
            out["controllable_profile"] = ""
            out["sensor"] = {
                "temp_c": round(temp_c, 1),
                "temp_f": round(temp_c * 9.0 / 5.0 + 32.0, 1),
                "humidity_pct": humidity,
            }
            return out
    return out


def _decode_govee(cid: int, payload: bytes) -> dict[str, Any] | None:
    """Decode Govee H5075/H5074/H5100 thermometer-hygrometer broadcasts."""
    if cid == 0xEC88 and len(payload) >= 5:
        raw = int.from_bytes(payload[1:4], "big")
        neg = bool(raw & 0x800000)
        raw &= 0x7FFFFF
        temp_c = (raw // 1000) / 10.0
        if neg:
            temp_c = -temp_c
        hum = (raw % 1000) / 10.0
        bat = payload[4]
        if -40 <= temp_c <= 85 and 0 <= hum <= 100 and 0 <= bat <= 100:
            return {
                "vendor": "Govee",
                "category": "Sensor",
                "device_type": "Govee Hygrometer",
                "sensor": {
                    "temp_c": round(temp_c, 1),
                    "temp_f": round(temp_c * 9.0 / 5.0 + 32.0, 1),
                    "humidity_pct": round(hum, 1),
                    "battery_pct": bat,
                },
            }
    return None


def _decode_bthome_v2(payload: bytes) -> dict[str, Any] | None:
    """Decode unencrypted BTHome v2 (0xFCD2) sensor advertisements."""
    if len(payload) < 3:
        return None
    flags = payload[0]
    if (flags & 0xE0) != 0x40 or (flags & 0x01):
        return None
    sensor: dict[str, Any] = {}
    i = 1
    while i < len(payload):
        oid = payload[i]
        i += 1
        if oid == 0x01 and i + 1 <= len(payload):
            sensor["battery_pct"] = payload[i]
            i += 1
        elif oid == 0x02 and i + 2 <= len(payload):
            tc = struct.unpack_from("<h", payload, i)[0] * 0.01
            sensor["temp_c"] = round(tc, 1)
            sensor["temp_f"] = round(tc * 9.0 / 5.0 + 32.0, 1)
            i += 2
        elif oid == 0x03 and i + 2 <= len(payload):
            sensor["humidity_pct"] = round(struct.unpack_from("<H", payload, i)[0] * 0.01, 1)
            i += 2
        elif oid == 0x2E and i + 1 <= len(payload):
            sensor["humidity_pct"] = payload[i]
            i += 1
        elif oid == 0x45 and i + 2 <= len(payload):
            tc = struct.unpack_from("<h", payload, i)[0] * 0.1
            sensor["temp_c"] = round(tc, 1)
            sensor["temp_f"] = round(tc * 9.0 / 5.0 + 32.0, 1)
            i += 2
        else:
            break
    if not sensor:
        return None
    return {"category": "Sensor", "device_type": "BTHome v2 Sensor", "sensor": sensor}


def decode_ble_advertisement(
    mac: str,
    local_name: str | None,
    manufacturer_data: dict[int, bytes],
    service_data: dict[str, bytes],
    service_uuids: list[str],
    tx_power: int | None,
    addr_type_raw: str | None,
) -> dict[str, Any]:
    """Decode BLE advertisement into structured vendor, category, device_type, controllable_profile, and details."""
    addr_type = classify_address_type(mac, addr_type_raw, "BLE")
    vendor: str | None = None
    category = "Unknown"
    device_type = ""
    controllable_profile = ""
    is_tracker = False
    protocols: list[str] = []
    details: dict[str, Any] = {}

    if addr_type == "Public":
        oui_v = lookup_oui(mac)
        if oui_v and oui_v.lower() != "private":
            vendor = oui_v

    # Normalize service UUIDs
    svc_names: list[str] = []
    short_uuids: set[str] = set()
    for u in service_uuids or []:
        su = short_uuid(u)
        short_uuids.add(su)
        svc_names.append(SERVICE_UUID_16.get(su, su))
    for u in (service_data or {}).keys():
        su = short_uuid(u)
        short_uuids.add(su)
        lbl = SERVICE_UUID_16.get(su, su)
        if lbl not in svc_names:
            svc_names.append(lbl)

    if svc_names:
        details["services"] = sorted(set(svc_names))

    # Manufacturer data decoding
    if manufacturer_data:
        details["mfg_hex"] = {f"0x{cid:04x}": val.hex() for cid, val in manufacturer_data.items()}
        for cid, payload in manufacturer_data.items():
            if (not vendor or vendor in ("Silicon Laboratories", "Private")) and cid in COMPANY_IDS:
                vendor = COMPANY_IDS[cid]
            if cid == 0x004C:
                ap = _decode_apple_continuity(payload)
                vendor = "Apple"
                category = ap.get("category", "Apple")
                device_type = ap.get("device_type", device_type)
                is_tracker = is_tracker or bool(ap.get("is_tracker"))
                protocols.extend(ap.get("protocols", []))
                for k in ("ibeacon", "battery", "activity", "tracker_state"):
                    if k in ap:
                        details[k] = ap[k]
            elif cid == 0x0006:
                vendor = "Microsoft"
                if payload and payload[0] == 0x01:
                    protocols.append("Microsoft CDP")
                    category = "Computer"
                    device_type = device_type or "Windows PC / Surface"
                elif payload and payload[0] == 0x03:
                    protocols.append("Swift Pair")
                    category = "Peripheral"
                    device_type = device_type or "Swift Pair Device"
                else:
                    category = "Computer"
                    device_type = device_type or "Microsoft Device"
            elif cid == 0x0075:
                vendor = "Samsung"
                protocols.append("Samsung BLE")
                category = "TV/Media" if (local_name and "TV" in local_name.upper()) else "Smart Home"
                device_type = device_type or "Samsung Device"
            elif cid == 0x0171:
                vendor = "Amazon"
                protocols.append("Amazon BLE")
                category = "Smart Home"
                device_type = device_type or "Amazon Echo / Fire Device"
            elif cid == 0x0819:
                vendor = "Hunter Douglas"
                protocols.append("PowerView Gen 3")
                category = "Smart Home"
                pv = _decode_powerview_v2(payload)
                if pv:
                    details["shade"] = pv
                    details["battery_pct"] = pv["battery_pct"]
                    device_type = f"Hunter Douglas {pv['model_name']}"
                else:
                    device_type = "Hunter Douglas PowerView Shade"
            elif cid == 0x0878:
                vendor = "Chamberlain (myQ)"
                protocols.append("myQ BLE")
                category = "Smart Home"
                device_type = "Chamberlain / LiftMaster Garage Door"
            elif cid == 0x0434:
                vendor = "Hatch Baby"
                category = "Smart Home"
                device_type = "Hatch Rest Sound Machine"
                controllable_profile = controllable_profile or "hatch"
            elif cid in (0x0870, 0x06E1):
                vendor = "Wyze Labs"
                category = "Smart Home"
                device_type = device_type or "Wyze Smart Device"
            elif cid == 0x0065:
                vendor = "HP Inc."
                category = "Peripheral"
                device_type = device_type or "HP Printer"
            elif cid == 0x05A7:
                vendor = "Sonos"
                category = "Audio"
                device_type = device_type or "Sonos Speaker"
            elif cid == 0x009E:
                vendor = "Bose"
                category = "Audio"
                device_type = device_type or "Bose Audio"
            elif cid == 0x0057:
                vendor = "Harman / JBL"
                category = "Audio"
                device_type = device_type or "JBL / Harman Audio"
            elif cid == 0x012D:
                vendor = "Sony"
                category = "Audio"
                device_type = device_type or "Sony Device"
            elif cid == 0x067C:
                vendor = "Tile"
                category = "Tracker"
                device_type = "Tile Tracker"
                is_tracker = True
            elif cid == 0x08AA:
                vendor = "Peloton"
                category = "Wearable"
                device_type = device_type or "Peloton Equipment"
            elif cid in (0xEC88, 0x07D0, 0x2702, 0x8801, 0x8802):
                vendor = "Govee"
                gv = _decode_govee(cid, payload)
                if gv:
                    category = gv["category"]
                    device_type = gv["device_type"]
                    details["sensor"] = gv["sensor"]
                else:
                    category = "Smart Home"
                    device_type = device_type or "Govee Smart Light"
                    controllable_profile = "govee"
            elif cid == 0x0969:
                sb = _decode_switchbot(b"", payload)
                vendor = "SwitchBot"
                if sb:
                    category = sb["category"]
                    device_type = sb.get("device_type", "SwitchBot Bot / Device")
                    if sb.get("controllable_profile"):
                        controllable_profile = sb["controllable_profile"]
                    if "sensor" in sb:
                        details["sensor"] = sb["sensor"]
                else:
                    category = "Smart Home"
                    device_type = device_type or "SwitchBot Device"
                    controllable_profile = "switchbot"
            elif cid == 0x0499 and len(payload) >= 18 and payload[0] == 5:
                vendor = "Ruuvi"
                category = "Sensor"
                device_type = "RuuviTag"
                tc = struct.unpack_from(">h", payload, 1)[0] * 0.005
                hum = struct.unpack_from(">H", payload, 3)[0] * 0.0025
                pres = (struct.unpack_from(">H", payload, 5)[0] + 50000) / 100.0
                details["sensor"] = {
                    "temp_c": round(tc, 1),
                    "temp_f": round(tc * 9.0 / 5.0 + 32.0, 1),
                    "humidity_pct": round(hum, 1),
                    "pressure_hpa": round(pres, 1),
                }

    # Service data decoding
    if service_data:
        details["svc_hex"] = {short_uuid(u): v.hex() for u, v in service_data.items()}
        for u, payload in service_data.items():
            su = short_uuid(u)
            if su == "fe2c":
                vendor = vendor or "Google"
                protocols.append("Google Fast Pair")
                category = "Audio" if category == "Unknown" else category
                device_type = device_type or "Google Fast Pair Accessory"
            elif su == "feaa":
                vendor = vendor or "Google"
                if payload and payload[0] in (0x40, 0x41):
                    protocols.append("Google Find My Device")
                    category = "Tracker"
                    device_type = "Google Find My Tracker"
                    is_tracker = True
                else:
                    protocols.append("Eddystone Beacon")
                    device_type = device_type or "Eddystone Beacon"
            elif su in ("feed", "feec"):
                vendor = "Tile"
                category = "Tracker"
                device_type = "Tile Tracker"
                is_tracker = True
                protocols.append("Tile")
            elif su == "fd5a":
                vendor = "Samsung"
                category = "Tracker"
                device_type = "Samsung SmartTag"
                is_tracker = True
                protocols.append("SmartTag")
            elif su == "fe65":
                vendor = "Chipolo"
                category = "Tracker"
                device_type = "Chipolo Tracker"
                is_tracker = True
                protocols.append("Chipolo")
            elif su == "fd3d":
                sb = _decode_switchbot(payload, None)
                if sb:
                    vendor = "SwitchBot"
                    category = sb["category"]
                    device_type = sb.get("device_type", "SwitchBot")
                    if sb.get("controllable_profile"):
                        controllable_profile = sb["controllable_profile"]
                    if "sensor" in sb:
                        details["sensor"] = sb["sensor"]
                    if "battery_pct" in sb:
                        details["battery_pct"] = sb["battery_pct"]
                    protocols.append("SwitchBot")
            elif su == "fcd2":
                bt2 = _decode_bthome_v2(payload)
                if bt2:
                    category = "Sensor"
                    device_type = bt2["device_type"]
                    details["sensor"] = bt2["sensor"]
                    protocols.append("BTHome v2")
            elif su == "fe95":
                vendor = vendor or "Xiaomi"
                protocols.append("MiBeacon")
                category = "Sensor" if category == "Unknown" else category
                device_type = device_type or "Xiaomi MiBeacon Device"

    # Service UUID category & controllability hints
    if "feed" in short_uuids or "feec" in short_uuids:
        vendor = vendor or "Tile"
        category = "Tracker"
        device_type = device_type or "Tile Tracker"
        is_tracker = True
    if "fd5a" in short_uuids:
        vendor = vendor or "Samsung"
        category = "Tracker"
        device_type = device_type or "Samsung SmartTag"
        is_tracker = True
    if "fdc1" in short_uuids:
        vendor = "Hunter Douglas"
        category = "Smart Home"
        device_type = device_type or "Hunter Douglas PowerView Shade"
    if "feaf" in short_uuids:
        vendor = "Google (Nest)"
        category = "Smart Home"
        device_type = device_type or "Google Nest Device"
    if "fe78" in short_uuids or "fdf7" in short_uuids:
        vendor = "HP Inc."
        category = "Peripheral"
        device_type = device_type or "HP Printer"
    if "bae55b96-7d19-458d-970c-50613d801bc9" in short_uuids:
        category = "Smart Home"
        device_type = device_type or "Smart Light (Silabs DMP)"
        controllable_profile = "silabs_light"
    if "cba20d00-224d-11e6-9fb8-0002a5d5c51b" in short_uuids or "fd3d" in short_uuids:
        vendor = "SwitchBot"
        category = "Smart Home" if category == "Unknown" else category
        controllable_profile = controllable_profile or "switchbot"
    if "1802" in short_uuids and not controllable_profile:
        controllable_profile = "immediate_alert"
    if "180d" in short_uuids and category == "Unknown":
        category = "Wearable"
        device_type = device_type or "Heart Rate Monitor"
    if "1812" in short_uuids and category == "Unknown":
        category = "Peripheral"
        device_type = device_type or "BLE Keyboard / Mouse"
    if "fe07" in short_uuids:
        vendor = vendor or "Sonos"
        category = "Audio"
        device_type = device_type or "Sonos Speaker"
    if "fe0f" in short_uuids or "fe8f" in short_uuids:
        vendor = vendor or "Signify (Philips Hue)"
        category = "Smart Home"
        device_type = device_type or "Philips Hue Light"
    if "fea0" in short_uuids:
        vendor = vendor or "Google"
        category = "TV/Media"
        device_type = device_type or "Chromecast / Google TV"
    if "fe03" in short_uuids or "fe15" in short_uuids:
        vendor = vendor or "Amazon"
        category = "Smart Home"
        device_type = device_type or "Amazon Echo / Fire Device"
    if "fdb2" in short_uuids:
        vendor = vendor or "Roku"
        category = "TV/Media"
        device_type = device_type or "Roku Device"

    # Name-based hints
    if local_name:
        ln = local_name.lower()
        if ln.startswith("ari:"):
            vendor = "Hunter Douglas"
            category = "Smart Home"
            device_type = "Hunter Douglas Aria Soft Blinds"
        elif "bweetech" in ln:
            vendor = "Bweetech"
            category = "Smart Home"
            device_type = "Bweetech Smart Light"
            controllable_profile = controllable_profile or "silabs_light"
        elif ln.startswith("ihoment_") or ln.startswith("govee_"):
            vendor = "Govee"
            category = "Smart Home"
            device_type = f"Govee Smart Light ({local_name.split('_')[1] if '_' in local_name else local_name})"
            controllable_profile = "govee"
        elif "wohand" in ln:
            vendor = "SwitchBot"
            category = "Smart Home"
            device_type = "SwitchBot Bot"
            controllable_profile = "switchbot"
        elif "hatch" in ln:
            vendor = "Hatch Baby"
            category = "Smart Home"
            device_type = local_name
            controllable_profile = controllable_profile or "hatch"
        elif ln.startswith("c6500xk") or ln.startswith("c5500xk"):
            vendor = "Quantum Fiber"
            category = "Smart Home"
            device_type = "Quantum Fiber SmartNID"
        elif "wyze" in ln:
            vendor = "Wyze Labs"
            category = "Smart Home"
            device_type = local_name
        elif any(k in ln for k in ("tv", "roku", "fire tv", "apple tv", "samsung", "lg webos", "marantz", "denon")):
            if category in ("Unknown", "Smart Home"):
                category = "TV/Media"
        elif any(k in ln for k in ("airpods", "buds", "bose", "sonos", "jbl", "sony wh", "sony wf", "beats", "speaker", "headphone", "soundbar")):
            category = "Audio"
        elif any(k in ln for k in ("watch", "garmin", "fitbit", "whoop", "oura", "peloton", "polar")):
            category = "Wearable"
        elif any(k in ln for k in ("echo", "nest", "switchbot", "govee", "hue", "lutron", "rachio", "ring", "lock", "thermostat", "plug")):
            if category == "Unknown":
                category = "Smart Home"
        elif any(k in ln for k in ("keyboard", "mouse", "trackpad", "mx master", "mx keys", "controller", "gamepad", "xbox", "dualsense")):
            category = "Peripheral"
        elif any(k in ln for k in ("iphone", "pixel", "galaxy")):
            category = "Phone"
        elif any(k in ln for k in ("macbook", "imac", "thinkpad", "laptop", "desktop")):
            category = "Computer"
        elif any(k in ln for k in ("tile", "airtag", "smarttag", "chipolo")):
            category = "Tracker"
            is_tracker = True

    if protocols:
        details["protocols"] = sorted(set(protocols))
    if tx_power is not None:
        details["tx_power"] = tx_power
    if is_tracker:
        details["is_tracker"] = True
    if controllable_profile:
        details["controllable_profile"] = controllable_profile

    # Likely connectable if it advertises GATT services, has a controllable profile, or is a named Public/Random Static device
    connectable = bool(
        controllable_profile
        or svc_names
        or (local_name and addr_type in ("Public", "Random Static"))
    )
    if connectable:
        details["connectable"] = True

    return {
        "addr_type": addr_type,
        "vendor": vendor or "",
        "category": category,
        "device_type": device_type,
        "is_tracker": is_tracker,
        "controllable_profile": controllable_profile,
        "connectable": connectable,
        "details": details,
    }
