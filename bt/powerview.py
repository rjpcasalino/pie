#!/usr/bin/env python3
"""Hunter Douglas PowerView Gen 3 BLE telemetry decoder, pure-Python AES-128-CTR cipher, and GATT command driver.

Zero external crypto dependencies (works on NixOS and Raspbian venvs with stdlib + bleak only).
"""

from __future__ import annotations

import asyncio
import datetime
import re
from typing import Any
from zoneinfo import ZoneInfo

POWERVIEW_COMPANY_ID = 0x0819  # 2073
POWERVIEW_SVC_UUID = "0000fdc1-0000-1000-8000-00805f9b34fb"
POWERVIEW_TX_UUID = "cafe1001-c0ff-ee01-8000-a110ca7ab1e0"
POWERVIEW_V2_LEN = 9
KEEP_POSITION = 0x8000

# PowerView GATT opcodes (written little-endian on wire)
CMD_SET_POSITION = 0x01F7
CMD_STOP = 0xB8F7
CMD_ACTIVATE_SCENE = 0xBAF7
CMD_IDENTIFY = 0x11F7
CMD_POWER_STATUS = 0xDEFF
CMD_SET_TIME = 0x77FF

POWER_LEVELS: dict[int, int] = {
    3: 100,
    2: 50,
    1: 20,
    0: 0,
}

SHADE_TYPES: dict[int, str] = {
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
    26: "Skyline Left",
    27: "Skyline Right",
    28: "Skyline Split",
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
    54: "Vertical Slats Left",
    55: "Vertical Slats Right",
    56: "Vertical Slats Split",
    57: "Carole Roman",
    62: "Venetian Tilt",
    65: "Vignette Duolite",
    66: "Palm Beach Shutters",
    69: "Curtain Left",
    70: "Curtain Right",
    71: "Curtain Split",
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

TILT_TYPE_IDS = frozenset({
    18, 23, 38, 39, 40, 43, 44, 51, 54, 55, 56, 62, 66, 72, 74, 75, 100, 103, 104, 105,
})


# ---------------------------------------------------------------------------
# Pure-Python FIPS-197 AES-128-CTR (zero external C dependencies)
# PowerView BLE encrypts each GATT packet with AES-128-CTR using IV = 16 zero bytes
# ---------------------------------------------------------------------------

_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)

_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes128_expand_key(key: bytes) -> list[list[int]]:
    if len(key) != 16:
        raise ValueError("AES-128 key must be 16 bytes")
    w = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[(i // 4) - 1], _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum(w[r * 4 : (r + 1) * 4], []) for r in range(11)]


def _aes128_encrypt_block(block: bytes, round_keys: list[list[int]]) -> bytes:
    s = [block[i] ^ round_keys[0][i] for i in range(16)]
    for r in range(1, 10):
        # SubBytes + ShiftRows combined (column-major state)
        t = [
            _SBOX[s[0]],  _SBOX[s[5]],  _SBOX[s[10]], _SBOX[s[15]],
            _SBOX[s[4]],  _SBOX[s[9]],  _SBOX[s[14]], _SBOX[s[3]],
            _SBOX[s[8]],  _SBOX[s[13]], _SBOX[s[2]],  _SBOX[s[7]],
            _SBOX[s[12]], _SBOX[s[1]],  _SBOX[s[6]],  _SBOX[s[11]],
        ]
        # MixColumns + AddRoundKey
        rk = round_keys[r]
        ns = [0] * 16
        for c in range(0, 16, 4):
            a0, a1, a2, a3 = t[c], t[c + 1], t[c + 2], t[c + 3]
            x = a0 ^ a1 ^ a2 ^ a3
            ns[c]     = a0 ^ x ^ _xtime(a0 ^ a1) ^ rk[c]
            ns[c + 1] = a1 ^ x ^ _xtime(a1 ^ a2) ^ rk[c + 1]
            ns[c + 2] = a2 ^ x ^ _xtime(a2 ^ a3) ^ rk[c + 2]
            ns[c + 3] = a3 ^ x ^ _xtime(a3 ^ a0) ^ rk[c + 3]
        s = ns
    # Final round (SubBytes + ShiftRows + AddRoundKey, no MixColumns)
    rk10 = round_keys[10]
    out = [
        _SBOX[s[0]]  ^ rk10[0],  _SBOX[s[5]]  ^ rk10[1],  _SBOX[s[10]] ^ rk10[2],  _SBOX[s[15]] ^ rk10[3],
        _SBOX[s[4]]  ^ rk10[4],  _SBOX[s[9]]  ^ rk10[5],  _SBOX[s[14]] ^ rk10[6],  _SBOX[s[3]]  ^ rk10[7],
        _SBOX[s[8]]  ^ rk10[8],  _SBOX[s[13]] ^ rk10[9],  _SBOX[s[2]]  ^ rk10[10], _SBOX[s[7]]  ^ rk10[11],
        _SBOX[s[12]] ^ rk10[12], _SBOX[s[1]]  ^ rk10[13], _SBOX[s[6]]  ^ rk10[14], _SBOX[s[11]] ^ rk10[15],
    ]
    return bytes(out)


def aes128_ctr_zero_iv(key: bytes, data: bytes) -> bytes:
    """Encrypt/decrypt PowerView BLE payload with AES-128-CTR (counter initialized to 16 zero bytes per packet)."""
    rks = _aes128_expand_key(key)
    out = bytearray(len(data))
    ctr = 0
    for offset in range(0, len(data), 16):
        ks = _aes128_encrypt_block(ctr.to_bytes(16, "big"), rks)
        chunk = data[offset : offset + 16]
        for i, b in enumerate(chunk):
            out[offset + i] = b ^ ks[i]
        ctr += 1
    return bytes(out)


def parse_home_key(raw: str | None) -> bytes:
    """Parse either 32 hex chars ('0102...0f10') or '\\x01\\x02...' escaped form into 16 raw bytes."""
    if not raw:
        return b""
    s = str(raw).strip()
    if not s:
        return b""
    # Strip optional \x escapes, 0x prefixes, spaces, colons, hyphens, quotes
    s = s.strip("\"'")
    s = re.sub(r"\\x", "", s, flags=re.IGNORECASE)
    s = re.sub(r"0x", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[\s:\-]", "", s)
    if len(s) != 32 or not re.fullmatch(r"[0-9a-fA-F]{32}", s):
        raise ValueError("PowerView HomeKey must be 32 hexadecimal characters (16 bytes)")
    return bytes.fromhex(s)


# ---------------------------------------------------------------------------
# Passive BLE Advertisement Decoder (Company ID 0x0819, 9-byte V2 record)
# ---------------------------------------------------------------------------

def decode_powerview_mfg(payload: bytes) -> dict[str, Any] | None:
    """Decode Hunter Douglas PowerView Gen 3 9-byte V2 manufacturer payload."""
    if len(payload) != POWERVIEW_V2_LEN:
        return None
    home_id = int.from_bytes(payload[0:2], "little")
    type_id = int(payload[2])
    flags = payload[3] & 0x03
    pos1_raw = ((payload[4] & 0x0F) << 6) | ((payload[3] >> 2) & 0x3F)
    pos2_raw = (int(payload[5]) << 4) + (int(payload[4]) >> 4)
    pos1_pct = round(pos1_raw / 10.0, 1)
    pos2_pct = round((pos2_raw >> 2) / 10.0, 1)
    pos3 = int(payload[6])
    tilt_pct = int(payload[7])
    battery_pct = POWER_LEVELS.get((payload[8] >> 6) & 0x03, 100)
    is_opening = flags == 0x02
    is_closing = flags == 0x01
    is_charging = flags == 0x03
    reset_mode = bool(payload[8] & 0x01)
    reset_clock = bool(payload[8] & 0x02)
    model_name = SHADE_TYPES.get(type_id, f"PowerView Shade (Type {type_id})")

    if is_opening:
        motion = "opening"
    elif is_closing:
        motion = "closing"
    elif pos1_pct <= 1.0:
        motion = "closed"
    elif pos1_pct >= 99.0:
        motion = "open"
    else:
        motion = f"{round(pos1_pct)}%"

    return {
        "home_id": home_id,
        "home_id_hex": f"0x{home_id:04x}",
        "encrypted": bool(home_id != 0),
        "type_id": type_id,
        "model_name": model_name,
        "has_tilt": type_id in TILT_TYPE_IDS or tilt_pct > 0,
        "position_pct": pos1_pct,
        "position2_pct": pos2_pct,
        "position3": pos3,
        "tilt_pct": tilt_pct,
        "motion": motion,
        "is_opening": is_opening,
        "is_closing": is_closing,
        "battery_pct": battery_pct,
        "battery_charging": is_charging,
        "reset_mode": reset_mode,
        "reset_clock": reset_clock,
    }


def velocity_to_wire(percent: int) -> int:
    """Map 0-100% velocity to PowerView wire velocity byte (0 = default speed, 1..100 -> 10..160)."""
    p = int(percent)
    if p <= 0:
        return 0
    p = min(100, p)
    return 10 + round((p - 1) / 99.0 * 150)


def build_powerview_frame(opcode: int, seq: int, payload: bytes, home_key: bytes = b"", encrypted: bool = True) -> bytes:
    seq_b = max(1, min(255, int(seq)))
    frame = int(opcode).to_bytes(2, "little") + bytes([seq_b, len(payload)]) + payload
    if encrypted and len(home_key) == 16 and home_key != (b"\x00" * 16):
        return aes128_ctr_zero_iv(home_key, frame)
    return frame


def build_set_position_payload(
    pos1_pct: int | None = None,
    pos2_pct: int | None = None,
    pos3: int | None = None,
    tilt_pct: int | None = None,
    velocity_pct: int = 0,
) -> bytes:
    p1 = KEEP_POSITION if pos1_pct is None else max(0, min(100, int(round(pos1_pct)))) * 100
    p2 = KEEP_POSITION if pos2_pct is None else max(0, min(100, int(round(pos2_pct)))) * 100
    p3 = KEEP_POSITION if pos3 is None else max(0, min(100, int(round(pos3))))
    tl = KEEP_POSITION if tilt_pct is None else max(0, min(100, int(round(tilt_pct))))
    vel = velocity_to_wire(velocity_pct)
    return (
        p1.to_bytes(2, "little")
        + p2.to_bytes(2, "little")
        + p3.to_bytes(2, "little")
        + tl.to_bytes(2, "little")
        + bytes([vel])
    )


def build_set_time_payload(tz_name: str = "America/Los_Angeles") -> bytes:
    try:
        now = datetime.datetime.now(ZoneInfo(tz_name))
    except Exception:
        now = datetime.datetime.now()
    return now.year.to_bytes(2, "little") + bytes([
        now.month,
        now.day,
        now.hour,
        now.minute,
        now.second,
        now.isoweekday(),
    ])


# ---------------------------------------------------------------------------
# Async Bleak GATT Transaction Helper (shared by bt_radar.py and bt_satellite.py)
# ---------------------------------------------------------------------------

_SEQ_COUNTER = 1


async def execute_powerview_gatt(
    client: Any,
    action: str,
    params: dict[str, Any],
    shade_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a PowerView Gen 3 BLE command over an already-connected BleakClient."""
    global _SEQ_COUNTER
    meta = shade_meta or {}
    encrypted = bool(params.get("encrypted", meta.get("encrypted", True)))
    raw_key = str(params.get("home_key") or "").strip()
    home_key = parse_home_key(raw_key) if raw_key else b""

    if encrypted and not home_key:
        return {
            "ok": False,
            "action": action,
            "needs_home_key": True,
            "error": "Shade is encrypted (adopted into PowerView Home 0xa126) — set your 32-hex PowerView HomeKey in Shades settings first.",
        }

    if action == "powerview_open":
        opcode = CMD_SET_POSITION
        payload = build_set_position_payload(pos1_pct=100, velocity_pct=int(params.get("velocity", 0)))
    elif action == "powerview_close":
        opcode = CMD_SET_POSITION
        payload = build_set_position_payload(pos1_pct=0, velocity_pct=int(params.get("velocity", 0)))
    elif action == "powerview_position":
        pos1 = int(params["position"]) if params.get("position") is not None else None
        pos2 = int(params["position2"]) if params.get("position2") is not None else None
        tilt = int(params["tilt"]) if params.get("tilt") is not None else None
        if pos1 is None and pos2 is None and tilt is None:
            pos1 = 50
        opcode = CMD_SET_POSITION
        payload = build_set_position_payload(
            pos1_pct=pos1,
            pos2_pct=pos2,
            tilt_pct=tilt,
            velocity_pct=int(params.get("velocity", 0)),
        )
    elif action == "powerview_tilt":
        tilt = max(0, min(100, int(params.get("tilt", 50))))
        # Restate last known lift position when available (some tilt-capable shades ignore KEEP on pos1)
        cur_pos = params.get("current_position", meta.get("position_pct"))
        pos1 = int(round(float(cur_pos))) if cur_pos is not None else None
        opcode = CMD_SET_POSITION
        payload = build_set_position_payload(
            pos1_pct=pos1,
            tilt_pct=tilt,
            velocity_pct=int(params.get("velocity", 0)),
        )
    elif action == "powerview_stop":
        opcode = CMD_STOP
        payload = b""
    elif action == "powerview_identify":
        beeps = max(1, min(10, int(params.get("beeps", 3))))
        opcode = CMD_IDENTIFY
        payload = bytes([beeps])
    elif action == "powerview_sync_clock":
        opcode = CMD_SET_TIME
        payload = build_set_time_payload()
    else:
        return {"ok": False, "action": action, "error": f"Unknown PowerView action: {action}"}

    reply_evt = asyncio.Event()
    replies: list[bytes] = []

    def _on_notify(_sender: Any, data: bytearray) -> None:
        raw = bytes(data)
        if encrypted and len(home_key) == 16:
            dec = aes128_ctr_zero_iv(home_key, raw)
        else:
            dec = raw
        replies.append(dec)
        reply_evt.set()

    await asyncio.wait_for(client.start_notify(POWERVIEW_TX_UUID, _on_notify), timeout=6.0)
    try:
        # Opportunistically sync clock if shade advertised reset_clock=True (best-effort)
        if action != "powerview_sync_clock" and (params.get("reset_clock") or meta.get("reset_clock")):
            try:
                t_seq = _SEQ_COUNTER
                _SEQ_COUNTER = (_SEQ_COUNTER % 0xFF) + 1
                t_pkt = build_powerview_frame(CMD_SET_TIME, t_seq, build_set_time_payload(), home_key=home_key, encrypted=encrypted)
                reply_evt.clear()
                replies.clear()
                await asyncio.wait_for(client.write_gatt_char(POWERVIEW_TX_UUID, t_pkt, response=False), timeout=5.0)
                await asyncio.wait_for(reply_evt.wait(), timeout=2.5)
            except Exception:
                pass

        seq = _SEQ_COUNTER
        _SEQ_COUNTER = (_SEQ_COUNTER % 0xFF) + 1
        tx = build_powerview_frame(opcode, seq, payload, home_key=home_key, encrypted=encrypted)
        reply_evt.clear()
        replies.clear()
        await asyncio.wait_for(client.write_gatt_char(POWERVIEW_TX_UUID, tx, response=False), timeout=6.0)
        try:
            await asyncio.wait_for(reply_evt.wait(), timeout=5.5)
        except asyncio.TimeoutError:
            return {
                "ok": False,
                "action": action,
                "error": "Shade did not acknowledge command (verify PowerView HomeKey matches home 0xa126)",
            }

        resp = replies[-1]
        expected_hdr = (opcode & 0xFFEF).to_bytes(2, "little")
        if len(resp) < 4 or resp[0:2] != expected_hdr or resp[2] != seq:
            return {
                "ok": False,
                "action": action,
                "reply_hex": resp.hex(),
                "error": f"Invalid ACK from shade (wrong HomeKey or corrupted packet: {resp.hex()})",
            }
        if resp[3] >= 1 and len(resp) >= 5 and resp[4] != 0:
            return {
                "ok": False,
                "action": action,
                "reply_hex": resp.hex(),
                "error": f"Shade rejected command with status 0x{resp[4]:02x}",
            }
        return {
            "ok": True,
            "action": action,
            "seq": seq,
            "reply_hex": resp.hex(),
        }
    finally:
        try:
            await asyncio.wait_for(client.stop_notify(POWERVIEW_TX_UUID), timeout=3.0)
        except Exception:
            pass
