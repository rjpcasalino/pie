#!/usr/bin/env python3
"""Dual-radio Bluetooth (BLE 5.1 + Classic BR/EDR) scanner daemon, SQLite store, GATT controller, and Web/API server."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import csv
import datetime
import glob
import io
import json
import logging
import mimetypes
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from bleak import BleakClient, BleakScanner
try:
    from bleak.args.bluez import OrPattern
    from bleak.assigned_numbers import AdvertisementDataType
except Exception:
    OrPattern = None  # type: ignore[assignment]
    AdvertisementDataType = None  # type: ignore[assignment]

from decoders import (
    classify_address_type,
    decode_ble_advertisement,
    decode_cod,
    load_oui_db,
    lookup_oui,
    rssi_proximity,
)
from powerview import POWERVIEW_SVC_UUID, execute_powerview_gatt, parse_home_key
from scenes import (
    NOTIFY_COLORS,
    SCENES,
    SILABS_LIGHT_STATE_UUID,
    SILABS_LIGHT_SVC_UUID,
    compute_scene_step,
    decode_fancylink_state,
    fancylink_brightness,
    fancylink_color_xy,
    fancylink_power,
    fancylink_temp,
    get_scene,
    hex_to_cie_xy_u16,
    list_scenes_metadata,
    resolve_notify_color,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("bt-radar")

LOCAL_NODE = os.environ.get("BT_RADAR_NODE", "bt")
LOCAL_LOCATION = os.environ.get("BT_RADAR_LOCATION", "2nd Floor")
DATA_DIR = Path(os.environ.get("BT_RADAR_DATA_DIR", "/var/lib/bt-radar"))
DB_PATH = DATA_DIR / "bt_radar.db"
EFFECTS_PATH = DATA_DIR / "effects.json"
MESH_OWNERS_PATH = DATA_DIR / "mesh_scene_owners.json"
POWERVIEW_CONFIG_PATH = DATA_DIR / "powerview.json"
SCHEDULES_PATH = DATA_DIR / "schedules.json"
WEB_DIR = Path(__file__).resolve().parent
HTTP_PORT = int(os.environ.get("BT_RADAR_HTTP_PORT", "8080"))
HTTPS_PORT = int(os.environ.get("BT_RADAR_HTTPS_PORT", "443"))
REDIRECT_PORT = int(os.environ.get("BT_RADAR_REDIRECT_PORT", "80"))
TLS_CERT = os.environ.get("BT_RADAR_TLS_CERT", "/etc/ssl/ca/wildcard.fullchain.crt")
TLS_KEY = os.environ.get("BT_RADAR_TLS_KEY", "/etc/ssl/ca/wildcard.key")
ZIGBEE_PORT = os.environ.get("BT_RADAR_ZIGBEE_PORT", "").strip()
ZIGBEE_CHANNEL = int(os.environ.get("BT_RADAR_ZIGBEE_CHANNEL", "25"))

SWITCHBOT_WRITE_UUID = "cba20002-224d-11e6-9fb8-0002a5d5c51b"
GOVEE_WRITE_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"
HATCH_CTRL_SVC_UUID = "02240001-5efd-47eb-9c1a-de53f7a2b232"
HATCH_WRITE_UUID = "02240002-5efd-47eb-9c1a-de53f7a2b232"
HATCH_FEEDBACK_UUID = "02260002-5efd-47eb-9c1a-de53f7a2b232"
IMMEDIATE_ALERT_UUID = "00002a06-0000-1000-8000-00805f9b34fb"

HATCH_SOUNDS: dict[int, str] = {
    0: "None", 2: "Stream", 3: "Pink Noise", 4: "Dryer", 5: "Ocean",
    6: "Wind", 7: "Rain", 9: "Bird", 10: "Crickets", 11: "Brahms",
    13: "Twinkle", 14: "Rock-a-bye",
}

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS devices (
    mac TEXT PRIMARY KEY,
    transport TEXT NOT NULL DEFAULT 'BLE',
    addr_type TEXT NOT NULL DEFAULT 'Unknown',
    name TEXT NOT NULL DEFAULT '',
    vendor TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Unknown',
    device_type TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    rssi_last INTEGER,
    rssi_min INTEGER,
    rssi_max INTEGER,
    rssi_sum REAL NOT NULL DEFAULT 0,
    rssi_cnt INTEGER NOT NULL DEFAULT 0,
    tx_power INTEGER,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    sightings INTEGER NOT NULL DEFAULT 1,
    label TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rssi_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mac TEXT NOT NULL,
    ts REAL NOT NULL,
    rssi INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rssi_mac_ts ON rssi_history(mac, ts);
CREATE INDEX IF NOT EXISTS idx_devices_last_seen ON devices(last_seen);
"""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(errors="ignore").strip()
    except OSError:
        return ""


def discover_adapters() -> list[dict[str, Any]]:
    """Inspect /sys/class/bluetooth/hci* and match USB VID:PID & status via btmgmt."""
    btmgmt_info: dict[str, dict[str, Any]] = {}
    try:
        out = subprocess.check_output(["btmgmt", "info"], text=True, stderr=subprocess.DEVNULL, timeout=5)
        cur = None
        for ln in out.splitlines():
            m = re.match(r"^(hci\d+):\s+Primary controller", ln.strip())
            if m:
                cur = m.group(1)
                btmgmt_info[cur] = {"up": False, "addr": "", "ver": "?"}
                continue
            if not cur:
                continue
            m2 = re.search(r"addr\s+([0-9A-Fa-f:]{17})\s+version\s+(\d+)", ln)
            if m2:
                btmgmt_info[cur]["addr"] = m2.group(1).upper()
                ver_map = {
                    "6": "BT 4.0", "7": "BT 4.1", "8": "BT 4.2", "9": "BT 5.0",
                    "10": "BT 5.1", "11": "BT 5.2", "12": "BT 5.3", "13": "BT 5.4",
                }
                btmgmt_info[cur]["ver"] = ver_map.get(m2.group(2), f"HCI v{m2.group(2)}")
            if "current settings:" in ln and "powered" in ln:
                btmgmt_info[cur]["up"] = True
    except Exception as e:
        log.warning("btmgmt info failed: %s", e)

    adapters: list[dict[str, Any]] = []
    for hci_path in sorted(glob.glob("/sys/class/bluetooth/hci*")):
        hci = os.path.basename(hci_path)
        if not re.fullmatch(r"hci\d+", hci):
            continue
        idx = int(hci[3:])
        real = Path(hci_path).resolve()
        vid = pid = product = usb_dev = ""
        bus = "serial"
        for parent in [real] + list(real.parents):
            if (parent / "idVendor").is_file() and (parent / "idProduct").is_file():
                vid = _read_text(parent / "idVendor").lower()
                pid = _read_text(parent / "idProduct").lower()
                product = _read_text(parent / "product")
                usb_dev = str(parent)
                bus = "usb"
                break
        vidpid = f"{vid}:{pid}" if vid and pid else ""
        chip_map = {
            "0b05:190e": "ASUS USB-BT500 (RTL8761BU)",
            "0b05:17cb": "ASUS USB-BT400 (BCM20702A0)",
        }
        chip = chip_map.get(vidpid) or product or ("Onboard Pi UART BT" if bus == "serial" else vidpid or "Unknown BT")
        info = btmgmt_info.get(hci, {})
        adapters.append(
            {
                "hci": hci,
                "index": idx,
                "bus": bus,
                "usb_dev": usb_dev,
                "vidpid": vidpid,
                "chip": chip,
                "addr": info.get("addr", ""),
                "bt_ver": info.get("ver", "?"),
                "up": bool(info.get("up", False)),
                "role": "standby",
            }
        )
    return adapters


def assign_and_power_adapters() -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    """Power on USB adapters (auto-recovering any dwc2 firmware-timeout USB dongle) and assign BLE + Classic."""
    adapters = discover_adapters()
    reauthorized = False
    for a in adapters:
        if a["bus"] == "usb" and not a["up"]:
            try:
                subprocess.run(["btmgmt", "--index", str(a["index"]), "power", "on"], check=False, timeout=5)
                subprocess.run(["btmgmt", "--index", str(a["index"]), "le", "on"], check=False, timeout=5)
                subprocess.run(["btmgmt", "--index", str(a["index"]), "bredr", "on"], check=False, timeout=5)
            except Exception:
                pass
    time.sleep(0.5)
    adapters = discover_adapters()

    for a in adapters:
        if a["bus"] == "usb" and not a["up"] and a.get("usb_dev"):
            auth_path = Path(a["usb_dev"]) / "authorized"
            if auth_path.is_file():
                log.warning("USB adapter %s (%s) is down after boot; re-authorizing %s", a["hci"], a["chip"], a["usb_dev"])
                try:
                    auth_path.write_text("0\n")
                    time.sleep(1.0)
                    auth_path.write_text("1\n")
                    reauthorized = True
                except OSError as e:
                    log.warning("Failed to re-authorize %s: %s", a["usb_dev"], e)
    if reauthorized:
        time.sleep(3.5)
        adapters = discover_adapters()
        for a in adapters:
            if a["bus"] == "usb" and not a["up"]:
                subprocess.run(["btmgmt", "--index", str(a["index"]), "power", "on"], check=False, timeout=5)
        time.sleep(0.5)
        adapters = discover_adapters()

    usb_up = [a for a in adapters if a["bus"] == "usb" and a["up"]]
    all_up = [a for a in adapters if a["up"]]
    pool = usb_up or all_up

    ble_adapter = next((a for a in pool if a["vidpid"] == "0b05:190e"), None) or (pool[0] if pool else None)
    classic_adapter = next((a for a in pool if a["vidpid"] == "0b05:17cb" and a is not ble_adapter), None)
    if not classic_adapter:
        others = [a for a in pool if a is not ble_adapter]
        classic_adapter = others[0] if others else ble_adapter

    if ble_adapter:
        ble_adapter["role"] = "BLE+Classic" if classic_adapter is ble_adapter else "BLE"
    if classic_adapter and classic_adapter is not ble_adapter:
        classic_adapter["role"] = "Classic BR/EDR"

    return adapters, ble_adapter, classic_adapter


def _format_gatt_value(raw: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {"hex": raw.hex(), "len": len(raw)}
    if len(raw) == 1:
        out["uint8"] = raw[0]
    elif len(raw) == 2:
        out["uint16_le"] = int.from_bytes(raw, "little")
    try:
        txt = raw.decode("utf-8").strip("\x00")
        if txt and all(32 <= ord(c) < 127 or c in "\t\n\r" for c in txt):
            out["text"] = txt
    except UnicodeDecodeError:
        pass
    return out


def _passive_or_patterns() -> list[Any]:
    if OrPattern is None or AdvertisementDataType is None:
        return []
    # Keep <=5 patterns to stay within Broadcom Pi hardware AdvertisementMonitor slot limits
    return [
        OrPattern(0, AdvertisementDataType.FLAGS, b"\x06"),
        OrPattern(0, AdvertisementDataType.FLAGS, b"\x1a"),
        OrPattern(0, AdvertisementDataType.FLAGS, b"\x02"),
        OrPattern(0, AdvertisementDataType.FLAGS, b"\x04"),
        OrPattern(0, AdvertisementDataType.MANUFACTURER_SPECIFIC_DATA, b"\x4c\x00"),
    ]


def _make_bleak_scanner(callback, adapter: str, scan_mode: str = "passive") -> BleakScanner:
    if scan_mode == "passive":
        patterns = _passive_or_patterns()
        if patterns:
            try:
                return BleakScanner(
                    detection_callback=callback,
                    scanning_mode="passive",
                    bluez={"adapter": adapter, "or_patterns": patterns},
                )
            except TypeError:
                pass
    try:
        return BleakScanner(detection_callback=callback, scanning_mode="active", bluez={"adapter": adapter})
    except TypeError:
        return BleakScanner(detection_callback=callback, adapter=adapter, scanning_mode="active")


GATT_IO_TIMEOUT = 8.0
BURST_SCENE_MIN_INTERVAL = 15.0
BURST_REFRESH_SEC = 180.0


def _is_burst_effect(cfg: dict[str, Any] | None) -> bool:
    if not cfg:
        return False
    try:
        return float(cfg.get("interval") or 0.0) >= BURST_SCENE_MIN_INTERVAL
    except (TypeError, ValueError):
        return False


def _make_bleak_client(mac_or_dev: Any, adapter: str | None, timeout: float = 10.0) -> BleakClient:
    if not adapter:
        return BleakClient(mac_or_dev, timeout=timeout)
    try:
        return BleakClient(mac_or_dev, timeout=timeout, bluez={"adapter": adapter})
    except TypeError:
        return BleakClient(mac_or_dev, adapter=adapter, timeout=timeout)


async def _gatt_write(
    cl: BleakClient,
    uuid: str,
    data: bytes,
    response: bool = True,
    timeout: float = GATT_IO_TIMEOUT,
) -> None:
    await asyncio.wait_for(cl.write_gatt_char(uuid, data, response=response), timeout=timeout)


async def _gatt_read(cl: BleakClient, uuid: str, timeout: float = GATT_IO_TIMEOUT) -> bytes:
    raw = await asyncio.wait_for(cl.read_gatt_char(uuid), timeout=timeout)
    return bytes(raw)


async def _bluez_force_reset(mac: str, adapter: str | None = None, remove: bool = False) -> None:
    """Force BlueZ to drop any wedged/stale connection or GATT cache for mac."""
    mac = mac.upper()

    def _run() -> None:
        cmds = [["bluetoothctl", "disconnect", mac]]
        if remove:
            cmds.append(["bluetoothctl", "remove", mac])
        for cmd in cmds:
            try:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4.0, check=False)
            except Exception:
                pass

    await asyncio.to_thread(_run)


async def _safe_disconnect(cl: BleakClient | None) -> None:
    """Unconditionally disconnect BleakClient and close its BlueZ D-Bus socket to prevent FD leaks."""
    if cl is None:
        return
    try:
        await asyncio.wait_for(cl.disconnect(), timeout=5.0)
    except Exception:
        pass
    finally:
        backend = getattr(cl, "_backend", None)
        bus = getattr(backend, "_bus", None) if backend is not None else None
        if bus is not None:
            try:
                bus.disconnect()
            except Exception:
                pass
            try:
                backend._bus = None
            except Exception:
                pass


async def _resolve_ble_target(mac: str, adapter: str | None, timeout: float = 4.0) -> Any:
    try:
        if adapter:
            try:
                found = await BleakScanner.find_device_by_address(mac, timeout=timeout, bluez={"adapter": adapter})
            except TypeError:
                found = await BleakScanner.find_device_by_address(mac, timeout=timeout, adapter=adapter)
        else:
            found = await BleakScanner.find_device_by_address(mac, timeout=timeout)
        if found is not None:
            await asyncio.sleep(0.25)
            return found
    except Exception:
        pass
    return mac


async def _connect_with_retry(mac: str, adapter: str | None, timeout: float = 10.0, attempts: int = 2) -> BleakClient:
    last_err: Exception | None = None
    for attempt in range(attempts):
        target = await _resolve_ble_target(mac, adapter, timeout=4.0 if attempt == 0 else 5.0)
        cl = _make_bleak_client(target, adapter, timeout=timeout)
        try:
            await asyncio.wait_for(cl.connect(), timeout=timeout + 2.0)
            return cl
        except Exception as e:
            last_err = e
            await _safe_disconnect(cl)
            await _bluez_force_reset(mac, adapter, remove=(attempt >= 1))
            if attempt + 1 < attempts:
                await asyncio.sleep(0.8)
    assert last_err is not None
    raise last_err


def _decode_hatch_feedback(raw: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {"hex": raw.hex(), "len": len(raw)}
    if len(raw) >= 15 and raw[5] == ord("C") and raw[10] == ord("S") and raw[13] == ord("P"):
        r, g, b, bri = raw[6], raw[7], raw[8], raw[9]
        snd, vol = raw[11], raw[12]
        powered = not bool(raw[14] & 0x01)
        out.update({
            "power": "on" if powered else "off",
            "color_hex": f"#{r:02x}{g:02x}{b:02x}",
            "brightness_pct": round(bri * 100 / 255),
            "sound_id": snd,
            "sound": HATCH_SOUNDS.get(snd, f"Track {snd}"),
            "volume_pct": round(vol * 100 / 255),
        })
    return out


class BLECoordinator:
    """Shares a single asyncio loop between continuous BLE scanning, on-demand GATT ops, and persistent light effects."""

    def __init__(self, store: "RadarStore"):
        self.store = store
        self.loop: asyncio.AbstractEventLoop | None = None
        self._op_lock: asyncio.Lock | None = None
        self._pause_req: asyncio.Event | None = None
        self._scan_paused: asyncio.Event | None = None
        self._resume_ok: asyncio.Event | None = None
        self._effect_tasks: dict[str, asyncio.Task] = {}
        self._effects_mgr_task: asyncio.Task | None = None
        self._effects_dirty: asyncio.Event | None = None
        self.active_effects: dict[str, dict[str, Any]] = {}
        self._effect_clients: dict[str, BleakClient] = {}
        self.zigbee: Any = None

    def ensure_ble_adapter_up(self) -> str | None:
        """Check live btmgmt adapter power state; auto-power/re-authorize if USB BT dropped."""
        try:
            adapters = discover_adapters()
            cur = next((a for a in adapters if a["hci"] == self.store.ble_hci), None)
            if cur is not None and cur.get("up"):
                self.store.adapters = adapters
                return self.store.ble_hci
            log.warning(
                "BLE adapter %s is missing or powered DOWN; running auto-recovery...",
                self.store.ble_hci or "(none)",
            )
            return self.refresh_ble_adapter()
        except Exception as e:
            log.warning("BLE adapter health check failed: %s", e)
            return self.store.ble_hci

    def refresh_ble_adapter(self) -> str | None:
        """Re-discover USB Bluetooth adapters if the kernel reset/renumbered hciX."""
        try:
            adapters, ble_ad, classic_ad = assign_and_power_adapters()
            self.store.adapters = adapters
            self.store.ble_hci = ble_ad["hci"] if ble_ad else None
            self.store.classic_hci = classic_ad["hci"] if classic_ad else None
            self.store.classic_idx = classic_ad["index"] if classic_ad else None
            log.info("Refreshed adapters: BLE=%s Classic=%s", self.store.ble_hci, self.store.classic_hci)
            return self.store.ble_hci
        except Exception as e:
            log.warning("Adapter refresh failed: %s", e)
            return self.store.ble_hci

    def _save_effects_state(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            persisted = {
                mac: {
                    "effect": info.get("effect"),
                    "interval": info.get("interval"),
                    "transition": info.get("transition"),
                    "phase": info.get("phase", 0),
                    **({"duration_min": info["duration_min"]} if info.get("duration_min") is not None else {}),
                }
                for mac, info in self.active_effects.items()
                if info.get("effect") and info.get("effect") != "sleep_fade"
            }
            EFFECTS_PATH.write_text(json.dumps(persisted, indent=2))
        except Exception as e:
            log.warning("Could not persist effects state: %s", e)

    def _load_and_resume_effects(self) -> None:
        if not EFFECTS_PATH.is_file():
            return
        try:
            saved = json.loads(EFFECTS_PATH.read_text())
            for mac, cfg in saved.items():
                eff_id = str(cfg.get("effect") or "").strip().lower()
                if eff_id in SCENES and eff_id != "sleep_fade":
                    log.info("Auto-resuming persisted '%s' scene on %s", eff_id, mac)
                    self._start_scene_on_loop(
                        mac,
                        scene=eff_id,
                        interval=cfg.get("interval"),
                        transition=cfg.get("transition"),
                        phase=int(cfg.get("phase", 0)),
                        duration_min=cfg.get("duration_min"),
                        persist=False,
                    )
        except Exception as e:
            log.warning("Could not resume saved effects: %s", e)

    async def _pause_scan_briefly(self) -> None:
        assert self._pause_req is not None and self._scan_paused is not None and self._resume_ok is not None
        self._resume_ok.clear()
        self._pause_req.set()
        try:
            await asyncio.wait_for(self._scan_paused.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(0.35)

    def _has_connected_effect(self) -> bool:
        """True only when a persistent (fast) BLE scene holds a live link and requires pausing continuous scan."""
        return any(not _is_burst_effect(cfg) for cfg in self.active_effects.values())

    def _resume_scan(self) -> None:
        assert self._pause_req is not None and self._resume_ok is not None
        if self._has_connected_effect():
            return
        self._pause_req.clear()
        self._resume_ok.set()

    async def _effects_manager_loop(self) -> None:
        """Single coordinated loop managing burst (slow) and persistent (fast) light shows without scan collisions."""
        clients = self._effect_clients
        global_step = 0
        last_discover_ts = 0.0

        async def _close_client(m: str, force_reset: bool = False) -> None:
            cl = clients.pop(m, None)
            await _safe_disconnect(cl)
            if force_reset:
                await _bluez_force_reset(m, self.store.ble_hci, remove=False)
            if m in self.active_effects and not _is_burst_effect(self.active_effects.get(m)):
                self.active_effects[m]["connected"] = False

        async def _run_burst_step(m: str, cfg: dict[str, Any]) -> None:
            now_ts = time.time()
            step = compute_scene_step(cfg["effect"], now_ts, cfg.get("started_ts", now_ts), cfg)
            iv = max(BURST_SCENE_MIN_INTERVAL, float(step.get("interval", cfg.get("interval", 30.0))))
            target_bri = int(step.get("brightness", 100))
            step_key = (
                bool(step.get("done")),
                step.get("mode"),
                step.get("kelvin"),
                step.get("x"),
                step.get("y"),
                target_bri,
            )
            last_write_ts = float(cfg.get("_last_write_ts") or 0.0)
            if (
                not step.get("done")
                and cfg.get("_last_sent_key") == step_key
                and (now_ts - last_write_ts) < BURST_REFRESH_SEC
            ):
                cfg["connected"] = True
                cfg["burst_mode"] = True
                cfg["current_color"] = step["label"]
                cfg["current_hex"] = step["hex"]
                cfg["current_brightness"] = target_bri
                cfg["node"] = LOCAL_NODE
                cfg["last_step_ts"] = now_ts
                cfg["_next_step_ts"] = (int(now_ts / iv) + 1) * iv
                return

            assert self._op_lock is not None
            async with self._op_lock:
                if m not in self.active_effects or self.active_effects[m] is not cfg:
                    return
                await self._pause_scan_briefly()
                hci = await asyncio.to_thread(self.ensure_ble_adapter_up)
                if not hci:
                    cfg["connected"] = False
                    cfg["last_error"] = "No BLE adapter available"
                    cfg["_next_step_ts"] = time.time() + 15.0
                    self._resume_scan()
                    return
                cl: BleakClient | None = None
                try:
                    cl = await _connect_with_retry(m, hci, timeout=10.0, attempts=2)
                    await asyncio.sleep(0.35)
                    if step.get("done"):
                        await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_power(False), response=True)
                        self.active_effects.pop(m, None)
                        self._save_effects_state()
                        log.info("Burst scene '%s' completed on %s (light powered off)", cfg["effect"], m)
                        return
                    if cfg.get("_last_write_ts") is None or cfg.get("_consec_err", 0) > 0:
                        await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_power(True), response=True)
                        await asyncio.sleep(0.25)
                    if cfg.get("_last_bri") != target_bri or cfg.get("_last_write_ts") is None:
                        await _gatt_write(
                            cl,
                            SILABS_LIGHT_STATE_UUID,
                            fancylink_brightness(target_bri, trans=min(int(step["transition"]), 40)),
                            response=True,
                        )
                        cfg["_last_bri"] = target_bri
                        await asyncio.sleep(0.2)
                    if step["mode"] == "temp":
                        pkt = fancylink_temp(int(step["kelvin"]), trans=int(step["transition"]))
                    else:
                        pkt = fancylink_color_xy(int(step["x"]), int(step["y"]), trans=int(step["transition"]))
                    await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, pkt, response=True)
                    done_ts = time.time()
                    cfg["connected"] = True
                    cfg["burst_mode"] = True
                    cfg["node"] = LOCAL_NODE
                    cfg["current_color"] = step["label"]
                    cfg["current_hex"] = step["hex"]
                    cfg["current_brightness"] = target_bri
                    cfg["steps"] = cfg.get("steps", 0) + 1
                    cfg["last_step_ts"] = done_ts
                    cfg["last_error"] = ""
                    cfg["_consec_err"] = 0
                    cfg["_last_sent_key"] = step_key
                    cfg["_last_write_ts"] = done_ts
                    cfg["_next_step_ts"] = (int(done_ts / iv) + 1) * iv
                    log.info("Burst scene '%s' synced %s (%s, %d%%) on %s", cfg["effect"], m, step["label"], target_bri, hci)
                except Exception as e:
                    err_s = repr(e) if not str(e) else str(e)
                    consec = int(cfg.get("_consec_err", 0)) + 1
                    cfg["_consec_err"] = consec
                    cfg["connected"] = False
                    cfg["last_error"] = err_s
                    cfg["_next_step_ts"] = time.time() + min(60.0, 12.0 * consec)
                    log.warning("Burst scene '%s' error (%d) on %s: %s", cfg.get("effect"), consec, m, err_s)
                    await _bluez_force_reset(m, hci, remove=(consec >= 2))
                finally:
                    await _safe_disconnect(cl)
                    await asyncio.sleep(0.25)
                    self._resume_scan()

        try:
            while True:
                if not self.active_effects:
                    for m in list(clients.keys()):
                        await _close_client(m)
                    self._resume_scan()
                    await asyncio.sleep(0.5)
                    continue

                # Disconnect any MACs that were stopped, switched to burst, or dropped
                for m in list(clients.keys()):
                    cfg_m = self.active_effects.get(m)
                    if not cfg_m or _is_burst_effect(cfg_m) or not clients[m].is_connected:
                        await _close_client(m)

                dirty = bool(self._effects_dirty and self._effects_dirty.is_set())
                if dirty and self._effects_dirty:
                    self._effects_dirty.clear()

                now = time.time()
                # 1. Handle slow connect-on-demand burst scenes
                for m, cfg in list(self.active_effects.items()):
                    if not _is_burst_effect(cfg):
                        continue
                    due_ts = float(cfg.get("_next_step_ts") or 0.0)
                    if dirty or now >= due_ts:
                        await _run_burst_step(m, cfg)

                # 2. Handle persistent fast scenes (interval < 15s)
                persistent_macs = [m for m, cfg in list(self.active_effects.items()) if not _is_burst_effect(cfg)]
                unconnected = [m for m in persistent_macs if m not in clients]
                now = time.time()
                need_discover = bool(unconnected) and (
                    dirty
                    or (not clients and (now - last_discover_ts) >= 6.0)
                )

                if need_discover:
                    assert self._op_lock is not None
                    async with self._op_lock:
                        await self._pause_scan_briefly()
                        hci = await asyncio.to_thread(self.ensure_ble_adapter_up)
                        if not hci:
                            log.warning("Effects manager: no BLE adapter available")
                            await asyncio.sleep(5.0)
                            continue
                        # Discover unconnected targets (use fast targeted lookup for single device so scan stops in ~200ms)
                        found_devs: dict[str, Any] = {}
                        try:
                            if len(unconnected) == 1:
                                m0 = unconnected[0]
                                try:
                                    d0 = await BleakScanner.find_device_by_address(m0, timeout=6.0, bluez={"adapter": hci})
                                except TypeError:
                                    d0 = await BleakScanner.find_device_by_address(m0, timeout=6.0, adapter=hci)
                                if d0 is not None:
                                    found_devs[d0.address.upper()] = d0
                            else:
                                try:
                                    devs = await BleakScanner.discover(timeout=6.0, bluez={"adapter": hci})
                                except TypeError:
                                    devs = await BleakScanner.discover(timeout=6.0, adapter=hci)
                                for d in devs:
                                    found_devs[d.address.upper()] = d
                        except Exception as e:
                            err_s = str(e)
                            log.warning("Effects discovery error on %s: %s", hci, err_s)
                            if "adapter '" in err_s.lower() or "notready" in err_s.lower():
                                self.refresh_ble_adapter()
                        last_discover_ts = time.time()
                        await asyncio.sleep(0.5)

                        for m in unconnected:
                            if m not in self.active_effects or _is_burst_effect(self.active_effects.get(m)):
                                continue
                            dev = found_devs.get(m)
                            if dev is None:
                                self.active_effects[m]["connected"] = False
                                self.active_effects[m]["current_color"] = "Not in BLE range"
                                self.active_effects[m]["last_error"] = f"Not advertising in BLE range ({m})"
                                log.info("Effects manager: %s not advertising in range on %s", m, hci)
                                continue
                            cl: BleakClient | None = None
                            try:
                                cfg_init = self.active_effects[m]
                                init_step = compute_scene_step(cfg_init["effect"], time.time(), cfg_init.get("started_ts", time.time()), cfg_init)
                                is_initial = int(cfg_init.get("steps") or 0) == 0
                                cl = _make_bleak_client(dev, hci, timeout=12.0)
                                await asyncio.wait_for(cl.connect(), timeout=14.0)
                                await asyncio.sleep(0.45)
                                if is_initial:
                                    await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_power(True), response=True)
                                    await asyncio.sleep(0.35)
                                    init_trans = min(max(4, int(init_step.get("transition", 8))), 40)
                                    await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_brightness(init_step["brightness"], trans=init_trans), response=True)
                                    await asyncio.sleep(0.35)
                                    cfg_init["_last_bri"] = init_step["brightness"]
                                clients[m] = cl
                                cfg_init["connected"] = True
                                cfg_init["last_error"] = ""
                                cfg_init["_consec_err"] = 0
                                log.info("Scene '%s' %s to %s on %s", cfg_init["effect"], "connected" if is_initial else "reconnected seamlessly", m, hci)
                            except Exception as e:
                                err_s = repr(e) if not str(e) else str(e)
                                log.warning("Scene connect failed on %s: %s", m, err_s)
                                self.active_effects[m]["connected"] = False
                                self.active_effects[m]["last_error"] = err_s
                                await _safe_disconnect(cl)
                                await _bluez_force_reset(m, hci, remove=True)
                                await asyncio.sleep(0.5)

                if not clients:
                    slept = 0.0
                    while slept < 1.0:
                        if not self.active_effects or (self._effects_dirty and self._effects_dirty.is_set()):
                            break
                        await asyncio.sleep(0.25)
                        slept += 0.25
                    continue

                # Step all connected lights in synchronized lockstep
                min_interval = 2.5
                have_interval = False
                for m in list(clients.keys()):
                    cfg = self.active_effects.get(m)
                    cl = clients.get(m)
                    if not cfg or _is_burst_effect(cfg) or not cl or not cl.is_connected:
                        await _close_client(m)
                        continue
                    now_ts = time.time()
                    step = compute_scene_step(cfg["effect"], now_ts, cfg.get("started_ts", now_ts), cfg)
                    step_iv = max(0.8, float(step.get("interval", 2.5)))
                    min_interval = step_iv if not have_interval else min(min_interval, step_iv)
                    have_interval = True
                    try:
                        if step.get("done"):
                            await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_power(False), response=True)
                            await _close_client(m)
                            self.active_effects.pop(m, None)
                            self._save_effects_state()
                            log.info("Scene '%s' completed on %s (light powered off)", cfg["effect"], m)
                            continue
                        target_bri = int(step.get("brightness", 100))
                        prev_bri = cfg.get("_last_bri")
                        if prev_bri is None or abs(int(prev_bri) - target_bri) >= (3 if step_iv < 2.0 else 1):
                            await _gatt_write(
                                cl,
                                SILABS_LIGHT_STATE_UUID,
                                fancylink_brightness(target_bri, trans=min(int(step["transition"]), 40)),
                                response=True,
                            )
                            cfg["_last_bri"] = target_bri
                            await asyncio.sleep(0.24)
                        if step["mode"] == "temp":
                            pkt = fancylink_temp(int(step["kelvin"]), trans=int(step["transition"]))
                        else:
                            pkt = fancylink_color_xy(int(step["x"]), int(step["y"]), trans=int(step["transition"]))
                        await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, pkt, response=True)
                        cfg["connected"] = True
                        cfg["node"] = LOCAL_NODE
                        cfg["current_color"] = step["label"]
                        cfg["current_hex"] = step["hex"]
                        cfg["current_brightness"] = target_bri
                        cfg["steps"] = cfg.get("steps", 0) + 1
                        cfg["last_step_ts"] = time.time()
                        cfg["last_error"] = ""
                        cfg["_consec_err"] = 0
                    except Exception as e:
                        err_s = repr(e) if not str(e) else str(e)
                        consec = int(cfg.get("_consec_err", 0)) + 1
                        cfg["_consec_err"] = consec
                        cfg["last_error"] = err_s
                        log.warning("Scene '%s' step error (%d) on %s: %s", cfg.get("effect"), consec, m, err_s)
                        if not cl.is_connected or consec >= 2 or isinstance(e, asyncio.TimeoutError):
                            await _close_client(m, force_reset=True)
                global_step += 1

                # Align to wall-clock ticks so multi-floor lights stay in rhythm
                next_tick = (int(time.time() / min_interval) + 1) * min_interval
                wait_s = max(0.4, min(min_interval + 0.5, next_tick - time.time()))
                slept = 0.0
                while slept < wait_s:
                    if not self.active_effects or (self._effects_dirty and self._effects_dirty.is_set()):
                        break
                    await asyncio.sleep(0.25)
                    slept += 0.25
        finally:
            for m in list(clients.keys()):
                await _close_client(m)

    def _ensure_effects_mgr(self) -> None:
        assert self.loop is not None
        if self._effects_dirty is None:
            self._effects_dirty = asyncio.Event()
        if self._effects_mgr_task is None or self._effects_mgr_task.done():
            self._effects_mgr_task = self.loop.create_task(self._effects_manager_loop())

    def _start_scene_on_loop(
        self,
        mac: str,
        scene: str = "xmas",
        interval: float | None = None,
        transition: int | None = None,
        phase: int = 0,
        duration_min: float | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        assert self.loop is not None
        mac = mac.upper()
        sc = get_scene(scene)
        iv = max(0.8, min(120.0, float(interval))) if interval is not None else float(sc["default_interval"])
        tr = max(0, min(600, int(transition))) if transition is not None else int(sc["default_transition"])
        eff_obj: dict[str, Any] = {
            "effect": sc["id"],
            "scene": sc["id"],
            "scene_name": sc["name"],
            "emoji": sc["emoji"],
            "category": sc["category"],
            "mac": mac,
            "node": LOCAL_NODE,
            "interval": iv,
            "transition": tr,
            "phase": int(phase),
            "connected": False,
            "current_color": "Starting...",
            "current_hex": sc["swatches"][0],
            "current_brightness": 100,
            "steps": 0,
            "started_ts": time.time(),
            "last_error": "",
            "_last_bri": None,
        }
        if duration_min is not None:
            eff_obj["duration_min"] = max(1.0, min(120.0, float(duration_min)))
        elif "default_duration_min" in sc:
            eff_obj["duration_min"] = float(sc["default_duration_min"])
        self.active_effects[mac] = eff_obj
        self._ensure_effects_mgr()
        assert self._effects_dirty is not None
        self._effects_dirty.set()
        if persist:
            self._save_effects_state()
        pub = {k: v for k, v in eff_obj.items() if not k.startswith("_")}
        return {"ok": True, "action": "silabs_light_scene_start", "scene": sc["id"], "effect": pub}

    def start_scene(
        self,
        mac: str,
        scene: str = "xmas",
        interval: float | None = None,
        transition: int | None = None,
        phase: int = 0,
        duration_min: float | None = None,
    ) -> dict[str, Any]:
        if not self.loop:
            return {"ok": False, "error": "BLE coordinator not initialized"}
        async def _go():
            return self._start_scene_on_loop(
                mac,
                scene=scene,
                interval=interval,
                transition=transition,
                phase=phase,
                duration_min=duration_min,
                persist=True,
            )
        return asyncio.run_coroutine_threadsafe(_go(), self.loop).result(timeout=10.0)

    def start_xmas(self, mac: str, interval: float = 2.5, transition: int = 10, phase: int = 0) -> dict[str, Any]:
        return self.start_scene(mac, scene="xmas", interval=interval, transition=transition, phase=phase)

    def stop_effect(self, mac: str) -> dict[str, Any]:
        mac = mac.upper()
        if not self.loop:
            return {"ok": False, "error": "BLE coordinator not initialized"}
        async def _stop():
            was_active = self.active_effects.pop(mac, None)
            self._save_effects_state()
            if self._effects_dirty is not None:
                self._effects_dirty.set()
            assert self._op_lock is not None
            async with self._op_lock:
                cl = self._effect_clients.pop(mac, None)
                if cl is not None:
                    await _safe_disconnect(cl)
                    await _bluez_force_reset(mac, self.store.ble_hci, remove=False)
                    await asyncio.sleep(0.8)
                elif was_active is not None:
                    await _bluez_force_reset(mac, self.store.ble_hci, remove=False)
                    await asyncio.sleep(0.4)
            self._resume_scan()
            return {"ok": True, "action": "silabs_light_scene_stop", "mac": mac}
        return asyncio.run_coroutine_threadsafe(_stop(), self.loop).result(timeout=20.0)

    async def _zigbee_sync_loop(self) -> None:
        while True:
            try:
                if self.zigbee is not None and self.zigbee.online:
                    for z in self.zigbee.export_devices():
                        ieee = str(z.get("mac") or "").upper()
                        if not ieee:
                            continue
                        z_details = {
                            "zigbee": True,
                            "zigbee_node": LOCAL_NODE,
                            "nwk": z.get("nwk"),
                            "lqi": z.get("lqi"),
                            "model": z.get("model"),
                            "initialized": bool(z.get("initialized", False)),
                            "capabilities": z.get("capabilities") or {},
                        }
                        if z.get("controllable_profile"):
                            z_details["controllable_profile"] = z["controllable_profile"]
                        self.store.record_sighting(
                            mac=ieee,
                            transport="Zigbee",
                            rssi=z.get("rssi"),
                            name=z.get("name"),
                            addr_type="IEEE-64",
                            vendor=z.get("vendor") or "Zigbee",
                            category=z.get("category") or "Smart Home",
                            device_type=z.get("device_type") or "Zigbee Smart Light",
                            details=z_details,
                            tx_power=None,
                            node=LOCAL_NODE,
                        )
            except Exception as e:
                log.warning("Local Zigbee device sync error: %s", e)
            await asyncio.sleep(5.0)

    async def run_scanner_forever(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._op_lock = asyncio.Lock()
        self._pause_req = asyncio.Event()
        self._scan_paused = asyncio.Event()
        self._resume_ok = asyncio.Event()
        self._resume_ok.set()
        self._load_and_resume_effects()

        if self.zigbee is not None:
            asyncio.create_task(self.zigbee.start())
            asyncio.create_task(self._zigbee_sync_loop())

        if not self.store.ble_hci:
            log.error("No BLE adapter available!")
            while True:
                await asyncio.sleep(60)

        def callback(device, adv) -> None:
            self.store.ble_packets += 1
            props = (device.details or {}).get("props", {}) if isinstance(device.details, dict) else {}
            addr_type_raw = props.get("AddressType")
            local_name = adv.local_name or (
                device.name if device.name and device.name.replace("-", ":").upper() != device.address.upper() else None
            )
            decoded = decode_ble_advertisement(
                mac=device.address,
                local_name=local_name,
                manufacturer_data=adv.manufacturer_data or {},
                service_data=adv.service_data or {},
                service_uuids=adv.service_uuids or [],
                tx_power=adv.tx_power,
                addr_type_raw=addr_type_raw,
            )
            self.store.record_sighting(
                mac=device.address,
                transport="BLE",
                rssi=adv.rssi,
                name=local_name,
                addr_type=decoded["addr_type"],
                vendor=decoded["vendor"],
                category=decoded["category"],
                device_type=decoded["device_type"],
                details=decoded["details"],
                tx_power=adv.tx_power,
            )

        log.info("Starting continuous BLE scanner on %s (passive receive-only)", self.store.ble_hci)
        scan_mode = os.environ.get("BT_SCAN_MODE", "passive").strip().lower()
        zero_pkt_streaks = 0
        while True:
            while self._pause_req.is_set() or self._has_connected_effect():
                self._scan_paused.set()
                await asyncio.sleep(0.5)
            await self._resume_ok.wait()
            if self._pause_req.is_set() or self._has_connected_effect():
                self._scan_paused.set()
                continue
            self._scan_paused.clear()
            scanner = None
            try:
                hci = await asyncio.to_thread(self.ensure_ble_adapter_up)
                if not hci:
                    await asyncio.sleep(5)
                    continue
                scanner = _make_bleak_scanner(callback, hci, scan_mode=scan_mode)
                await scanner.start()
                elapsed = 0.0
                start_pkts = self.store.ble_packets
                last_pkt_ts = time.time()
                while elapsed < 180.0:
                    if self._pause_req.is_set() or self._has_connected_effect():
                        break
                    if self.store.ble_packets != start_pkts:
                        start_pkts = self.store.ble_packets
                        last_pkt_ts = time.time()
                        zero_pkt_streaks = 0
                    elif (time.time() - last_pkt_ts) >= 60.0:
                        zero_pkt_streaks += 1
                        if scan_mode == "passive" and zero_pkt_streaks >= 2:
                            log.warning(
                                "BLE passive Adv Monitor on %s yielded 0 packets for %ds (BlueZ status 0x0a); falling back to active BLE scan",
                                hci,
                                zero_pkt_streaks * 60,
                            )
                            scan_mode = "active"
                            zero_pkt_streaks = 0
                        else:
                            log.warning("BLE scanner on %s received 0 packets for 60s; checking adapter power state", hci)
                        await asyncio.to_thread(self.ensure_ble_adapter_up)
                        break
                    await asyncio.sleep(0.25)
                    elapsed += 0.25
            except Exception as e:
                err_s = str(e)
                log.warning("BLE scanner (%s) on %s restarted after error: %s", scan_mode, self.store.ble_hci, err_s)
                if scan_mode == "passive" and ("or_patterns" in err_s.lower() or "monitor" in err_s.lower() or "not supported" in err_s.lower() or "experimental" in err_s.lower()):
                    log.warning("Falling back to active BLE scan on %s (BlueZ passive monitor unavailable)", self.store.ble_hci)
                    scan_mode = "active"
                await asyncio.to_thread(self.ensure_ble_adapter_up)
                await asyncio.sleep(3)
            finally:
                if scanner is not None:
                    try:
                        await scanner.stop()
                    except Exception:
                        pass
                if self._pause_req.is_set() or self._has_connected_effect():
                    self._scan_paused.set()

    def run_exclusive(self, coro, timeout: float = 45.0) -> Any:
        """Pause BLE scanning cleanly, run an async GATT operation on the shared loop, and resume scanning."""
        if not self.loop:
            raise RuntimeError("BLE coordinator not initialized")

        async def _wrapped():
            assert self._op_lock is not None
            async with self._op_lock:
                await self._pause_scan_briefly()
                try:
                    return await coro
                finally:
                    self._resume_scan()

        fut = asyncio.run_coroutine_threadsafe(_wrapped(), self.loop)
        return fut.result(timeout=timeout)


class RadarStore:
    """Thread-safe in-memory device cache with batched SQLite persistence."""

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.devices: dict[str, dict[str, Any]] = {}
        self.dirty: set[str] = set()
        self.pending_rssi: list[tuple[str, float, int]] = []
        self.last_rssi_log: dict[str, float] = {}
        self.ble_packets = 0
        self.classic_sweeps = 0
        self.adapters: list[dict[str, Any]] = []
        self.satellites: dict[str, dict[str, Any]] = {}
        self.ble_hci: str | None = None
        self.classic_hci: str | None = None
        self.classic_idx: int | None = None
        self.scene_owners: dict[str, str | None] = {}
        self.powerview_home_key: str = ""
        self._load_scene_owners()
        self._load_powerview_config()
        self._load_all()
        self._redecode_persisted()

    def _load_powerview_config(self) -> None:
        if POWERVIEW_CONFIG_PATH.is_file():
            try:
                raw = json.loads(POWERVIEW_CONFIG_PATH.read_text())
                if isinstance(raw, dict) and raw.get("home_key"):
                    key_bytes = parse_home_key(str(raw["home_key"]))
                    self.powerview_home_key = key_bytes.hex()
            except Exception as e:
                log.warning("Could not load PowerView config: %s", e)

    def set_powerview_home_key(self, raw_key: str) -> dict[str, Any]:
        s = str(raw_key or "").strip()
        with self.lock:
            if not s:
                self.powerview_home_key = ""
            else:
                key_bytes = parse_home_key(s)
                self.powerview_home_key = key_bytes.hex()
            try:
                POWERVIEW_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
                POWERVIEW_CONFIG_PATH.write_text(json.dumps({"home_key": self.powerview_home_key}, indent=2))
                try:
                    os.chmod(POWERVIEW_CONFIG_PATH, 0o600)
                except OSError:
                    pass
            except Exception as e:
                log.warning("Could not save PowerView config: %s", e)
            return self.get_powerview_status()

    def get_powerview_status(self) -> dict[str, Any]:
        with self.lock:
            hk = self.powerview_home_key
            shades = [
                d for d in self.devices.values()
                if not d.get("hidden")
                and (
                    (d.get("details") or {}).get("controllable_profile") == "powerview_shade"
                    or (d.get("vendor") or "") == "Hunter Douglas"
                    or (d.get("name") or "").upper().startswith("ARI:")
                )
            ]
            home_ids = sorted({
                str(((d.get("details") or {}).get("shade") or {}).get("home_id_hex"))
                for d in shades
                if ((d.get("details") or {}).get("shade") or {}).get("home_id_hex")
            })
            encrypted_any = any(
                bool(((d.get("details") or {}).get("shade") or {}).get("encrypted", True))
                for d in shades
            )
            return {
                "configured": bool(len(hk) == 32),
                "masked_key": f"{hk[:4]}…{hk[-4:]}" if len(hk) == 32 else "",
                "shade_count": len(shades),
                "encrypted": encrypted_any,
                "home_ids": home_ids,
            }

    def _load_scene_owners(self) -> None:
        if MESH_OWNERS_PATH.is_file():
            try:
                raw = json.loads(MESH_OWNERS_PATH.read_text())
                if isinstance(raw, dict):
                    self.scene_owners = {str(k).upper(): (str(v) if v else None) for k, v in raw.items()}
            except Exception as e:
                log.warning("Could not load mesh scene owners: %s", e)

    def _save_scene_owners(self) -> None:
        try:
            MESH_OWNERS_PATH.parent.mkdir(parents=True, exist_ok=True)
            MESH_OWNERS_PATH.write_text(json.dumps(self.scene_owners, indent=2))
        except Exception as e:
            log.warning("Could not save mesh scene owners: %s", e)

    def set_scene_owner(self, mac: str, owner_node: str | None) -> None:
        mac = mac.upper()
        with self.lock:
            if self.scene_owners.get(mac) != owner_node:
                self.scene_owners[mac] = owner_node
                self._save_scene_owners()

    def reconcile_satellite_effects(self, node: str, reported_effects: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Filter out and collect cancel targets for any stale scene reported by a returning satellite."""
        cancel_macs: list[str] = []
        accepted: dict[str, Any] = {}
        with self.lock:
            for raw_mac, eff in (reported_effects or {}).items():
                mac = str(raw_mac).upper()
                if mac in self.scene_owners:
                    owner = self.scene_owners[mac]
                    if owner != node:
                        cancel_macs.append(mac)
                        continue
                else:
                    # Adopt existing active scene on first hub boot when ownership table has no entry yet
                    self.scene_owners[mac] = node
                    self._save_scene_owners()
                accepted[mac] = eff
        return accepted, cancel_macs

    def _load_all(self) -> None:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM devices").fetchall()
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json") or "{}")
                except Exception:
                    d["details"] = {}
                d["pinned"] = bool(d["pinned"])
                d["hidden"] = bool(d["hidden"])
                self.devices[d["mac"]] = d
        log.info("Loaded %d persisted devices from %s", len(self.devices), self.db_path)

    def _redecode_persisted(self) -> None:
        """Re-apply latest SIG/UUID decoders to persisted devices on startup."""
        updated = 0
        with self.lock:
            for mac, d in self.devices.items():
                if d.get("transport") == "Classic":
                    continue
                det = d.get("details") or {}
                mfg_data: dict[int, bytes] = {}
                for k, v in (det.get("mfg_hex") or {}).items():
                    try:
                        mfg_data[int(k, 16)] = bytes.fromhex(v)
                    except Exception:
                        pass
                svc_data: dict[str, bytes] = {}
                for k, v in (det.get("svc_hex") or {}).items():
                    try:
                        svc_data[k] = bytes.fromhex(v)
                    except Exception:
                        pass
                svcs = list(det.get("services") or [])
                addr_hint = "public" if d.get("addr_type") == "Public" else "random"
                dec = decode_ble_advertisement(
                    mac=mac,
                    local_name=d.get("name") or None,
                    manufacturer_data=mfg_data,
                    service_data=svc_data,
                    service_uuids=svcs,
                    tx_power=d.get("tx_power"),
                    addr_type_raw=addr_hint,
                )
                changed = False
                if dec["vendor"] and (not d["vendor"] or d["vendor"] in ("Silicon Laboratories", "Private")):
                    d["vendor"] = dec["vendor"]
                    changed = True
                if dec["category"] != "Unknown" and d["category"] in ("Unknown", ""):
                    d["category"] = dec["category"]
                    changed = True
                elif d["category"] == "Tracker" and dec["category"] == "Apple" and d.get("device_type") == "AirTag / Apple Find My (Owner Nearby)":
                    # Reclassify routine Owner-Nearby Apple Find My beacons out of Tracker
                    d["category"] = "Apple"
                    d["device_type"] = dec["device_type"]
                    det.pop("is_tracker", None)
                    changed = True
                if dec["device_type"] and (
                    not d["device_type"]
                    or d["device_type"] in ("SwitchBot Device", "Hunter Douglas PowerView Shade", "104", "105")
                ):
                    d["device_type"] = dec["device_type"]
                    changed = True
                for k in ("controllable_profile", "connectable", "shade", "battery_pct"):
                    if dec["details"].get(k) and det.get(k) != dec["details"].get(k):
                        if k == "controllable_profile" and det.get(k) and det.get(k) != "gatt_writable":
                            continue
                        det[k] = dec["details"][k]
                        changed = True
                # Preserve gatt_writable if already probed with writable chars
                if not det.get("controllable_profile") and det.get("writable_count", 0) > 0:
                    det["controllable_profile"] = "gatt_writable"
                    changed = True
                if changed:
                    d["details"] = det
                    self.dirty.add(mac)
                    updated += 1
        if updated:
            self.flush()
            log.info("Re-decoded %d persisted devices with updated signatures", updated)

    def record_sighting(
        self,
        mac: str,
        transport: str,
        rssi: int | None,
        name: str | None,
        addr_type: str,
        vendor: str,
        category: str,
        device_type: str,
        details: dict[str, Any],
        tx_power: int | None = None,
        node: str = LOCAL_NODE,
    ) -> None:
        now = time.time()
        mac = mac.upper()
        with self.lock:
            existing = self.devices.get(mac)
            if existing is None:
                det0 = dict(details)
                if rssi is not None:
                    det0["nodes"] = {node: {"rssi": int(rssi), "ts": now}}
                existing = {
                    "mac": mac,
                    "transport": transport,
                    "addr_type": addr_type,
                    "name": name or "",
                    "vendor": vendor or "",
                    "category": category or "Unknown",
                    "device_type": device_type or "",
                    "details": det0,
                    "rssi_last": rssi,
                    "rssi_min": rssi,
                    "rssi_max": rssi,
                    "rssi_sum": float(rssi) if rssi is not None else 0.0,
                    "rssi_cnt": 1 if rssi is not None else 0,
                    "tx_power": tx_power,
                    "first_seen": now,
                    "last_seen": now,
                    "sightings": 1,
                    "label": "",
                    "pinned": False,
                    "hidden": False,
                }
                self.devices[mac] = existing
            else:
                if existing["transport"] != transport and existing["transport"] != "Dual":
                    existing["transport"] = "Dual"
                if addr_type and (existing["addr_type"] in ("", "Unknown") or addr_type == "Public"):
                    existing["addr_type"] = addr_type
                if name and (not existing["name"] or len(name) > len(existing["name"])):
                    existing["name"] = name
                if vendor and (not existing["vendor"] or existing["vendor"] in ("Silicon Laboratories", "Private")):
                    existing["vendor"] = vendor
                if category and category != "Unknown":
                    if existing["category"] in ("Unknown", "Apple", "Smart Home") or category == "Tracker":
                        existing["category"] = category
                if device_type and (not existing["device_type"] or len(device_type) > len(existing["device_type"])):
                    existing["device_type"] = device_type
                merged = dict(existing.get("details") or {})
                nodes_map = dict(merged.get("nodes") or {})
                for k, v in details.items():
                    if k == "nodes":
                        continue
                    if k in ("protocols", "services") and isinstance(v, list):
                        prev = merged.get(k) or []
                        merged[k] = sorted(set(prev) | set(v))
                    elif k == "controllable_profile":
                        if v and (not merged.get(k) or merged.get(k) == "gatt_writable"):
                            merged[k] = v
                    else:
                        merged[k] = v
                if rssi is not None:
                    nodes_map[node] = {"rssi": int(rssi), "ts": now}
                merged["nodes"] = nodes_map
                existing["details"] = merged
                if rssi is not None:
                    # Keep strongest recent RSSI across all active nodes so distant satellites don't degrade signal
                    recent_rssis = [
                        int(info["rssi"])
                        for info in nodes_map.values()
                        if info.get("rssi") is not None and (now - float(info.get("ts", 0))) <= 120.0
                    ]
                    best_rssi = max(recent_rssis) if recent_rssis else int(rssi)
                    existing["rssi_last"] = best_rssi
                    existing["rssi_min"] = rssi if existing["rssi_min"] is None else min(existing["rssi_min"], rssi)
                    existing["rssi_max"] = rssi if existing["rssi_max"] is None else max(existing["rssi_max"], rssi)
                    existing["rssi_sum"] = float(existing.get("rssi_sum", 0.0)) + rssi
                    existing["rssi_cnt"] = int(existing.get("rssi_cnt", 0)) + 1
                if tx_power is not None:
                    existing["tx_power"] = tx_power
                existing["last_seen"] = now
                existing["sightings"] = int(existing.get("sightings", 0)) + 1

            self.dirty.add(mac)
            if rssi is not None and (now - self.last_rssi_log.get(mac, 0.0)) >= 30.0:
                self.last_rssi_log[mac] = now
                self.pending_rssi.append((mac, now, int(existing["rssi_last"] or rssi)))

    def ingest_satellite(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Ingest batched BLE advertisements + heartbeat from a remote bt-satellite node."""
        now = time.time()
        node = str(payload.get("node") or "").strip()
        if not node or node == LOCAL_NODE:
            return {"ok": False, "error": "Invalid satellite node name"}
        accepted_effects, cancel_effects = self.reconcile_satellite_effects(
            node, dict(payload.get("active_effects") or {})
        )
        if cancel_effects:
            log.info("Instructing satellite '%s' to cancel stale/unauthorized scenes: %s", node, cancel_effects)
        with self.lock:
            self.satellites[node] = {
                "node": node,
                "location": str(payload.get("location") or node),
                "api_url": str(payload.get("api_url") or f"http://{node}.home.arpa:8081").rstrip("/"),
                "adapter": str(payload.get("adapter") or "hci0"),
                "ble_packets": int(payload.get("ble_packets") or 0),
                "scanning": bool(payload.get("scanning", True)),
                "active_effects": accepted_effects,
                "zigbee": dict(payload.get("zigbee") or {}) if payload.get("zigbee") else None,
                "last_seen": now,
            }
        count = 0
        for z in payload.get("zigbee_devices") or []:
            ieee = str(z.get("mac") or "").upper()
            if not ieee:
                continue
            z_details = {
                "zigbee": True,
                "zigbee_node": node,
                "nwk": z.get("nwk"),
                "lqi": z.get("lqi"),
                "model": z.get("model"),
                "initialized": bool(z.get("initialized", False)),
                "capabilities": z.get("capabilities") or {},
            }
            if z.get("controllable_profile"):
                z_details["controllable_profile"] = z["controllable_profile"]
            self.record_sighting(
                mac=ieee,
                transport="Zigbee",
                rssi=z.get("rssi"),
                name=z.get("name"),
                addr_type="IEEE-64",
                vendor=z.get("vendor") or "Zigbee",
                category=z.get("category") or "Smart Home",
                device_type=z.get("device_type") or "Zigbee Smart Light",
                details=z_details,
                tx_power=None,
                node=node,
            )
            count += 1
        for s in payload.get("sightings") or []:
            mac = str(s.get("mac") or "").upper()
            if not mac:
                continue
            mfg_data: dict[int, bytes] = {}
            for k, v in (s.get("manufacturer_data") or {}).items():
                try:
                    mfg_data[int(k)] = bytes.fromhex(v)
                except Exception:
                    pass
            svc_data: dict[str, bytes] = {}
            for k, v in (s.get("service_data") or {}).items():
                try:
                    svc_data[k] = bytes.fromhex(v)
                except Exception:
                    pass
            decoded = decode_ble_advertisement(
                mac=mac,
                local_name=s.get("name"),
                manufacturer_data=mfg_data,
                service_data=svc_data,
                service_uuids=s.get("service_uuids") or [],
                tx_power=s.get("tx_power"),
                addr_type_raw=s.get("addr_type_raw"),
            )
            self.record_sighting(
                mac=mac,
                transport="BLE",
                rssi=s.get("rssi"),
                name=s.get("name"),
                addr_type=decoded["addr_type"],
                vendor=decoded["vendor"],
                category=decoded["category"],
                device_type=decoded["device_type"],
                details=decoded["details"],
                tx_power=s.get("tx_power"),
                node=node,
            )
            count += 1
        return {"ok": True, "node": node, "ingested": count, "cancel_effects": cancel_effects}

    def update_meta(self, mac: str, label: str | None = None, pinned: bool | None = None, hidden: bool | None = None) -> dict[str, Any] | None:
        mac = mac.upper()
        with self.lock:
            d = self.devices.get(mac)
            if not d:
                return None
            if label is not None:
                d["label"] = label
            if pinned is not None:
                d["pinned"] = bool(pinned)
            if hidden is not None:
                d["hidden"] = bool(hidden)
            self.dirty.add(mac)
            self.flush()
            return self._serialize_device(d)

    def save_probe(self, mac: str, probe_data: dict[str, Any]) -> None:
        mac = mac.upper()
        with self.lock:
            d = self.devices.get(mac)
            if not d:
                return
            det = dict(d.get("details") or {})
            det["probe"] = probe_data
            if probe_data.get("ok"):
                det["probed"] = True
                det["connectable"] = True
                wcount = int(probe_data.get("writable_count") or 0)
                det["writable_count"] = wcount
                if probe_data.get("detected_profile"):
                    det["controllable_profile"] = probe_data["detected_profile"]
                elif wcount > 0 and not det.get("controllable_profile"):
                    det["controllable_profile"] = "gatt_writable"
            d["details"] = det
            if probe_data.get("device_name") and not d["name"]:
                d["name"] = probe_data["device_name"]
            if probe_data.get("manufacturer") and (not d["vendor"] or d["vendor"] in ("Silicon Laboratories", "Private")):
                d["vendor"] = probe_data["manufacturer"]
            if probe_data.get("model") and not d["device_type"]:
                d["device_type"] = probe_data["model"]
            self.dirty.add(mac)
            self.flush()

    def flush(self) -> None:
        with self.lock:
            if not self.dirty and not self.pending_rssi:
                return
            dirty_macs = list(self.dirty)
            self.dirty.clear()
            rssi_rows = list(self.pending_rssi)
            self.pending_rssi.clear()

            with self.conn:
                for mac in dirty_macs:
                    d = self.devices.get(mac)
                    if not d:
                        continue
                    self.conn.execute(
                        """
                        INSERT INTO devices (
                            mac, transport, addr_type, name, vendor, category, device_type,
                            details_json, rssi_last, rssi_min, rssi_max, rssi_sum, rssi_cnt,
                            tx_power, first_seen, last_seen, sightings, label, pinned, hidden
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(mac) DO UPDATE SET
                            transport=excluded.transport,
                            addr_type=excluded.addr_type,
                            name=excluded.name,
                            vendor=excluded.vendor,
                            category=excluded.category,
                            device_type=excluded.device_type,
                            details_json=excluded.details_json,
                            rssi_last=excluded.rssi_last,
                            rssi_min=excluded.rssi_min,
                            rssi_max=excluded.rssi_max,
                            rssi_sum=excluded.rssi_sum,
                            rssi_cnt=excluded.rssi_cnt,
                            tx_power=excluded.tx_power,
                            last_seen=excluded.last_seen,
                            sightings=excluded.sightings,
                            label=excluded.label,
                            pinned=excluded.pinned,
                            hidden=excluded.hidden
                        """,
                        (
                            d["mac"], d["transport"], d["addr_type"], d["name"], d["vendor"],
                            d["category"], d["device_type"], json.dumps(d.get("details") or {}),
                            d["rssi_last"], d["rssi_min"], d["rssi_max"], d["rssi_sum"], d["rssi_cnt"],
                            d["tx_power"], d["first_seen"], d["last_seen"], d["sightings"],
                            d["label"], int(bool(d["pinned"])), int(bool(d["hidden"])),
                        ),
                    )
                if rssi_rows:
                    self.conn.executemany(
                        "INSERT INTO rssi_history (mac, ts, rssi) VALUES (?, ?, ?)",
                        rssi_rows,
                    )

    def prune_old(self) -> None:
        now = time.time()
        cutoff_rpa = now - 3 * 86400
        cutoff_other = now - 14 * 86400
        cutoff_rssi = now - 7 * 86400
        with self.lock:
            to_del = [
                m for m, d in self.devices.items()
                if not d["pinned"] and not d["label"] and (
                    (d["addr_type"] == "Rotating RPA" and d["last_seen"] < cutoff_rpa)
                    or d["last_seen"] < cutoff_other
                )
            ]
            for m in to_del:
                self.devices.pop(m, None)
            with self.conn:
                if to_del:
                    self.conn.executemany("DELETE FROM devices WHERE mac=?", [(m,) for m in to_del])
                self.conn.execute("DELETE FROM rssi_history WHERE ts < ?", (cutoff_rssi,))

    @staticmethod
    def _serialize_device(d: dict[str, Any]) -> dict[str, Any]:
        out = dict(d)
        det = out.get("details") or {}
        cnt = int(out.get("rssi_cnt") or 0)
        out["rssi_avg"] = round(float(out.get("rssi_sum", 0.0)) / cnt, 1) if cnt > 0 else None
        out["proximity"] = rssi_proximity(out.get("rssi_last"))
        out["controllable_profile"] = det.get("controllable_profile") or ""
        out["connectable"] = bool(det.get("connectable"))
        out["probed"] = bool(det.get("probed"))
        out["writable_count"] = int(det.get("writable_count") or 0)
        nodes = det.get("nodes") or {}
        out["nodes"] = nodes
        best_node = LOCAL_NODE
        if nodes:
            now = time.time()
            recent = [(n, info) for n, info in nodes.items() if (now - float(info.get("ts", 0))) <= 300.0 and info.get("rssi") is not None]
            if recent:
                best_node = max(recent, key=lambda item: (int(item[1]["rssi"]), item[0] == LOCAL_NODE))[0]
            else:
                best_node = max(nodes.items(), key=lambda item: float(item[1].get("ts", 0)))[0]
        out["best_node"] = best_node
        return out

    def list_devices(
        self,
        active_only: bool = False,
        category: str | None = None,
        transport: str | None = None,
        hide_rpa: bool = False,
        controllable_only: bool = False,
        limit: int = 500,
        node: str | None = None,
    ) -> list[dict[str, Any]]:
        now = time.time()
        with self.lock:
            out = []
            for d in self.devices.values():
                if d["hidden"]:
                    continue
                if active_only and (now - d["last_seen"]) > 120:
                    continue
                if category and d["category"] != category:
                    continue
                if transport and d["transport"] not in (transport, "Dual"):
                    continue
                if controllable_only and not (d.get("details") or {}).get("controllable_profile"):
                    continue
                if hide_rpa and d["addr_type"] == "Rotating RPA" and not d["name"] and not d["label"] and d["category"] != "Tracker":
                    continue
                ser = self._serialize_device(d)
                if node:
                    n_map = ser.get("nodes") or {}
                    if node not in n_map and ser.get("best_node") != node:
                        continue
                out.append(ser)
            out.sort(
                key=lambda x: (
                    not x["pinned"],
                    not bool(x.get("controllable_profile")),
                    (now - x["last_seen"]) > 300.0,
                    -(x["rssi_last"] if x["rssi_last"] is not None else -999),
                    -x["last_seen"],
                )
            )
            return out[:limit]

    def get_device_detail(self, mac: str) -> dict[str, Any] | None:
        mac = mac.upper()
        with self.lock:
            d = self.devices.get(mac)
            if not d:
                return None
            hist = [
                {"ts": r["ts"], "rssi": r["rssi"]}
                for r in self.conn.execute(
                    "SELECT ts, rssi FROM rssi_history WHERE mac=? ORDER BY ts DESC LIMIT 200",
                    (mac,),
                ).fetchall()
            ]
            hist.reverse()
            return {"device": self._serialize_device(d), "history": hist}

    def get_stats(self) -> dict[str, Any]:
        now = time.time()
        with self.lock:
            devs = [d for d in self.devices.values() if not d["hidden"]]
            return {
                "active_2m": sum(1 for d in devs if (now - d["last_seen"]) <= 120),
                "total_24h": sum(1 for d in devs if (now - d["last_seen"]) <= 86400),
                "total_all": len(devs),
                "controllable_total": sum(1 for d in devs if (d.get("details") or {}).get("controllable_profile")),
                "trackers_24h": sum(1 for d in devs if d["category"] == "Tracker" and (now - d["last_seen"]) <= 86400),
                "trackers_active": sum(1 for d in devs if d["category"] == "Tracker" and (now - d["last_seen"]) <= 600),
                "classic_total": sum(1 for d in devs if d["transport"] in ("Classic", "Dual")),
                "sensors_total": sum(1 for d in devs if d["category"] == "Sensor"),
                "rpa_24h": sum(1 for d in devs if d["addr_type"] == "Rotating RPA" and (now - d["last_seen"]) <= 86400),
                "ble_packets": self.ble_packets,
                "classic_sweeps": self.classic_sweeps,
                "adapters": self.adapters,
                "ts": now,
            }


def classic_scanner_thread(store: RadarStore, coord: BLECoordinator | None = None) -> None:
    """Continuous Classic Bluetooth (BR/EDR) inquiry loop on the dedicated BT 4.0 adapter."""
    if store.classic_idx is None or not store.classic_hci:
        log.warning("No Classic BR/EDR adapter available; Classic inquiry disabled.")
        return

    log.info("Starting Classic BR/EDR scanner on %s (index %d)", store.classic_hci, store.classic_idx)
    dev_re = re.compile(r"dev_found:\s+([0-9A-Fa-f:]{17})\s+type\s+BR/EDR\s+rssi\s+(-?\d+)")
    name_re = re.compile(r"^\s*name\s+(.+)$")
    cod_re = re.compile(r"^\s*cod\s+0x([0-9A-Fa-f]+)")

    while True:
        if coord is not None and coord.active_effects:
            # Avoid adjacent-dongle 2.4 GHz inquiry interference while hci0 drives live BLE lights
            time.sleep(5)
            continue
        try:
            if store.classic_hci == store.ble_hci:
                time.sleep(30)
            proc = subprocess.run(
                ["btmgmt", "--index", str(store.classic_idx), "find", "-b"],
                capture_output=True,
                text=True,
                timeout=35,
            )
            store.classic_sweeps += 1
            cur: dict[str, Any] | None = None
            found: list[dict[str, Any]] = []
            for ln in proc.stdout.splitlines():
                m = dev_re.search(ln)
                if m:
                    if cur:
                        found.append(cur)
                    cur = {"mac": m.group(1).upper(), "rssi": int(m.group(2)), "name": "", "cod": None}
                    continue
                if cur:
                    mn = name_re.match(ln)
                    if mn:
                        cur["name"] = mn.group(1).strip()
                    mc = cod_re.match(ln)
                    if mc:
                        cur["cod"] = int(mc.group(1), 16)
            if cur:
                found.append(cur)

            for item in found:
                mac = item["mac"]
                name = item["name"]
                if not name:
                    existing = store.devices.get(mac)
                    if not existing or not existing.get("name"):
                        try:
                            nm = subprocess.check_output(
                                ["hcitool", "-i", store.classic_hci, "name", mac],
                                text=True,
                                stderr=subprocess.DEVNULL,
                                timeout=6,
                            ).strip()
                            if nm:
                                name = nm
                        except Exception:
                            pass
                vendor = lookup_oui(mac) or ""
                details: dict[str, Any] = {"connectable": True}
                category = "Unknown"
                device_type = "Classic Bluetooth Device"
                if item["cod"] is not None:
                    cod_info = decode_cod(item["cod"])
                    details["cod"] = cod_info
                    category = cod_info["category"]
                    device_type = cod_info["description"]
                store.record_sighting(
                    mac=mac,
                    transport="Classic",
                    rssi=item["rssi"],
                    name=name,
                    addr_type="Public",
                    vendor=vendor,
                    category=category,
                    device_type=device_type,
                    details=details,
                )
        except Exception as e:
            log.warning("Classic BR/EDR sweep error on %s: %s", store.classic_hci, e)
        time.sleep(15)


async def _gatt_probe_async(mac: str, adapter: str, timeout: float = 10.0) -> dict[str, Any]:
    gatt_res: dict[str, Any] = {"services": []}
    writable_count = 0
    detected_profile = ""
    client = await _connect_with_retry(mac, adapter, timeout=timeout, attempts=2)
    try:
        for svc in client.services:
            su = svc.uuid.lower()
            if su == SILABS_LIGHT_SVC_UUID:
                detected_profile = detected_profile or "silabs_light"
            elif su == POWERVIEW_SVC_UUID:
                detected_profile = detected_profile or "powerview_shade"
            elif su == HATCH_CTRL_SVC_UUID:
                detected_profile = detected_profile or "hatch"
            elif su.startswith("00001802-"):
                detected_profile = detected_profile or "immediate_alert"
            chars = []
            for ch in svc.characteristics:
                cu = ch.uuid.lower()
                props = list(ch.properties)
                if cu == SWITCHBOT_WRITE_UUID:
                    detected_profile = "switchbot"
                elif cu == GOVEE_WRITE_UUID:
                    detected_profile = "govee"
                is_writable = ("write" in props or "write-without-response" in props)
                if is_writable and not cu.startswith(("00002a00-", "00002a01-", "00002a04-", "00002a05-")):
                    writable_count += 1
                ch_entry: dict[str, Any] = {"uuid": ch.uuid, "desc": ch.description, "props": props}
                if "read" in props:
                    try:
                        raw = await asyncio.wait_for(client.read_gatt_char(ch.uuid), timeout=3.0)
                        if raw is not None and len(raw) <= 64:
                            ch_entry["value"] = _format_gatt_value(bytes(raw))
                        if cu.startswith("00002a19-") and raw:
                            gatt_res["battery_pct"] = raw[0]
                        elif raw:
                            txt = bytes(raw).decode("utf-8", errors="ignore").strip("\x00 ")
                            key_map = {
                                "00002a00-": "device_name",
                                "00002a29-": "manufacturer",
                                "00002a24-": "model",
                                "00002a26-": "firmware",
                                "00002a27-": "hardware",
                                "00002a25-": "serial",
                            }
                            for pfx, k in key_map.items():
                                if cu.startswith(pfx) and txt:
                                    gatt_res[k] = txt
                    except Exception:
                        pass
                chars.append(ch_entry)
            gatt_res["services"].append({"uuid": svc.uuid, "desc": svc.description, "chars": chars})
    finally:
        await _safe_disconnect(client)
    gatt_res["writable_count"] = writable_count
    if detected_profile:
        gatt_res["detected_profile"] = detected_profile
    return gatt_res


def probe_device(store: RadarStore, coord: BLECoordinator, mac: str) -> dict[str, Any]:
    """Run active GATT (BLE, pausing scan cleanly) and/or SDP (Classic) inspection on a device."""
    mac = mac.upper()
    dev = store.devices.get(mac)
    transport = dev["transport"] if dev else "BLE"
    result: dict[str, Any] = {"ok": False, "ts": time.time(), "transport": transport}

    if transport in ("Classic", "Dual") and store.classic_hci:
        try:
            info_out = subprocess.check_output(
                ["hcitool", "-i", store.classic_hci, "info", mac],
                text=True,
                stderr=subprocess.STDOUT,
                timeout=10,
            )
            result["classic_info"] = info_out.strip()
            m_name = re.search(r"Device Name:\s*(.+)", info_out)
            if m_name:
                result["device_name"] = m_name.group(1).strip()
            result["ok"] = True
        except Exception as e:
            result["classic_info_error"] = str(e)
        try:
            sdp_out = subprocess.check_output(
                ["sdptool", "-i", store.classic_hci, "browse", mac],
                text=True,
                stderr=subprocess.STDOUT,
                timeout=12,
            )
            services = re.findall(r"Service Name:\s*(.+)", sdp_out)
            result["sdp_services"] = sorted(set(s.strip() for s in services))
            result["ok"] = True
        except Exception as e:
            result["sdp_error"] = str(e)

    if transport in ("BLE", "Dual") and store.ble_hci:
        try:
            g = coord.run_exclusive(_gatt_probe_async(mac, store.ble_hci, timeout=10.0), timeout=30.0)
            result["gatt"] = g
            result["writable_count"] = g.get("writable_count", 0)
            if g.get("detected_profile"):
                result["detected_profile"] = g["detected_profile"]
            for k in ("device_name", "manufacturer", "model", "firmware", "hardware", "serial", "battery_pct"):
                if k in g:
                    result[k] = g[k]
            result["ok"] = True
        except Exception as e:
            result["gatt_error"] = repr(e) if not str(e) else str(e)

    store.save_probe(mac, result)
    return result


def probe_batch_connectable(store: RadarStore, coord: BLECoordinator, limit: int = 6) -> dict[str, Any]:
    """Auto-identify strongest nearby unprobed connectable BLE devices in a single scan pause."""
    now = time.time()
    candidates = []
    with store.lock:
        for d in store.devices.values():
            det = d.get("details") or {}
            if d["hidden"] or det.get("probed"):
                continue
            if (now - d["last_seen"]) > 300:
                continue
            if d["addr_type"] == "Rotating RPA" and not d["name"]:
                continue
            if not det.get("connectable") and not d["name"]:
                continue
            if (d.get("rssi_last") or -120) < -88:
                continue
            candidates.append(d)
    candidates.sort(key=lambda x: -(x.get("rssi_last") or -120))
    targets = [c["mac"] for c in candidates[:limit]]
    if not targets or not store.ble_hci:
        return {"ok": True, "probed": [], "message": "No new nearby connectable candidates to probe."}

    async def _batch():
        out = []
        for mac in targets:
            res: dict[str, Any] = {"mac": mac, "ok": False, "ts": time.time(), "transport": "BLE"}
            try:
                g = await _gatt_probe_async(mac, store.ble_hci, timeout=8.0)
                res["gatt"] = g
                res["writable_count"] = g.get("writable_count", 0)
                if g.get("detected_profile"):
                    res["detected_profile"] = g["detected_profile"]
                for k in ("device_name", "manufacturer", "model", "firmware", "hardware", "serial", "battery_pct"):
                    if k in g:
                        res[k] = g[k]
                res["ok"] = True
            except Exception as e:
                res["gatt_error"] = repr(e) if not str(e) else str(e)
            store.save_probe(mac, res)
            out.append({
                "mac": mac,
                "ok": res["ok"],
                "device_name": res.get("device_name"),
                "manufacturer": res.get("manufacturer"),
                "model": res.get("model"),
                "writable_count": res.get("writable_count", 0),
                "error": res.get("gatt_error"),
            })
        return out

    results = coord.run_exclusive(_batch(), timeout=max(30.0, limit * 14.0))
    return {"ok": True, "count": len(results), "probed": results}


def _govee_packet(cmd: int, payload: bytes) -> bytes:
    buf = bytearray(20)
    buf[0] = 0x33
    buf[1] = cmd & 0xFF
    buf[2 : 2 + len(payload)] = payload[:17]
    xor = 0
    for b in buf[:19]:
        xor ^= b
    buf[19] = xor
    return bytes(buf)


def execute_device_command(store: RadarStore, coord: BLECoordinator, mac: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """Send high-level BLE GATT or local Zigbee commands (or start/stop persistent light effects)."""
    mac = mac.upper()
    if coord.zigbee is not None and coord.zigbee.owns_mac(mac):
        return coord.zigbee.command(mac, action, params)
    if not store.ble_hci:
        coord.refresh_ble_adapter()
    if not store.ble_hci:
        return {"ok": False, "error": "No BLE adapter available"}

    if action in ("silabs_light_xmas_start", "silabs_light_scene_start"):
        scene = "xmas" if action == "silabs_light_xmas_start" else str(params.get("scene") or params.get("effect") or "xmas")
        interval = float(params["interval"]) if params.get("interval") is not None else None
        transition = int(params["transition"]) if params.get("transition") is not None else None
        phase = int(params.get("phase", 0))
        duration_min = float(params["duration_min"]) if params.get("duration_min") is not None else None
        return coord.start_scene(
            mac,
            scene=scene,
            interval=interval,
            transition=transition,
            phase=phase,
            duration_min=duration_min,
        )

    if action in ("silabs_light_xmas_stop", "silabs_light_scene_stop"):
        return coord.stop_effect(mac)

    # Stop any active persistent effect before executing a manual light command on the same MAC
    if mac in coord.active_effects and action.startswith("silabs_light_"):
        coord.stop_effect(mac)

    async def _run() -> dict[str, Any]:
        hci = await asyncio.to_thread(coord.ensure_ble_adapter_up)
        if not hci:
            return {"ok": False, "error": "No BLE adapter available"}
        client = await _connect_with_retry(mac, hci, timeout=10.0, attempts=2)
        try:
            if action in ("switchbot_press", "switchbot_on", "switchbot_off"):
                cmd_map = {
                    "switchbot_press": bytes([0x57, 0x01, 0x00]),
                    "switchbot_on": bytes([0x57, 0x01, 0x01]),
                    "switchbot_off": bytes([0x57, 0x01, 0x02]),
                }
                data = cmd_map[action]
                await client.write_gatt_char(SWITCHBOT_WRITE_UUID, data, response=False)
                return {"ok": True, "action": action, "uuid": SWITCHBOT_WRITE_UUID, "sent_hex": data.hex()}

            if action in ("hatch_read", "hatch_on", "hatch_off", "hatch_color", "hatch_sound", "hatch_volume"):
                if action == "hatch_read":
                    raw = bytes(await client.read_gatt_char(HATCH_FEEDBACK_UUID))
                    return {"ok": True, "action": action, "state": _decode_hatch_feedback(raw)}
                if action == "hatch_on":
                    pkt = b"SI\x01"
                elif action == "hatch_off":
                    pkt = b"SI\x00"
                elif action == "hatch_sound":
                    trk = max(0, min(14, int(params.get("sound", 0))))
                    pkt = b"SN" + bytes([trk])
                elif action == "hatch_volume":
                    pct = max(0, min(100, int(params.get("volume", 30))))
                    pkt = b"SV" + bytes([round(pct * 255 / 100)])
                else:
                    hex_col = str(params.get("color", "#ff9944")).lstrip("#")
                    r, g, b = int(hex_col[0:2], 16), int(hex_col[2:4], 16), int(hex_col[4:6], 16)
                    bri_pct = max(0, min(100, int(params.get("brightness", 50))))
                    pkt = b"SC" + bytes([r, g, b, round(bri_pct * 255 / 100)])
                await client.write_gatt_char(HATCH_WRITE_UUID, pkt, response=True)
                return {"ok": True, "action": action, "uuid": HATCH_WRITE_UUID, "sent_hex": pkt.hex()}

            if action in ("govee_on", "govee_off", "govee_brightness", "govee_color"):
                if action == "govee_on":
                    pkt = _govee_packet(0x01, bytes([0x01]))
                elif action == "govee_off":
                    pkt = _govee_packet(0x01, bytes([0x00]))
                elif action == "govee_brightness":
                    pct = max(0, min(100, int(params.get("brightness", 100))))
                    val = round(pct * 255 / 100)
                    pkt = _govee_packet(0x04, bytes([val]))
                else:
                    hex_col = str(params.get("color", "#ffffff")).lstrip("#")
                    r, g, b = int(hex_col[0:2], 16), int(hex_col[2:4], 16), int(hex_col[4:6], 16)
                    pkt = _govee_packet(0x05, bytes([0x02, r, g, b]))
                await client.write_gatt_char(GOVEE_WRITE_UUID, pkt, response=False)
                return {"ok": True, "action": action, "uuid": GOVEE_WRITE_UUID, "sent_hex": pkt.hex()}

            if action in (
                "silabs_light_on",
                "silabs_light_off",
                "silabs_light_read",
                "silabs_light_brightness",
                "silabs_light_color",
                "silabs_light_temp",
                "silabs_light_warm_white",
                "silabs_light_flash",
            ):
                target_uuid = SILABS_LIGHT_STATE_UUID
                for svc in client.services:
                    if svc.uuid.lower() == SILABS_LIGHT_SVC_UUID:
                        for ch in svc.characteristics:
                            if ch.uuid.lower() == SILABS_LIGHT_STATE_UUID:
                                target_uuid = ch.uuid
                                break
                if action == "silabs_light_read":
                    raw = await _gatt_read(client, target_uuid)
                    return {
                        "ok": True,
                        "action": action,
                        "uuid": target_uuid,
                        "value": _format_gatt_value(raw),
                        "state": decode_fancylink_state(raw),
                    }
                if action == "silabs_light_flash":
                    hx, (fx, fy) = resolve_notify_color(params.get("color", "cyan"))
                    count = max(1, min(5, int(params.get("count", 2))))
                    bri = max(20, min(100, int(params.get("brightness", 100))))
                    orig_state: dict[str, Any] = {}
                    try:
                        orig_raw = await _gatt_read(client, target_uuid)
                        orig_state = decode_fancylink_state(orig_raw)
                    except Exception:
                        pass
                    await _gatt_write(client, target_uuid, fancylink_power(True), response=True)
                    await asyncio.sleep(0.12)
                    await _gatt_write(client, target_uuid, fancylink_color_xy(fx, fy, trans=1), response=True)
                    for idx in range(count):
                        await _gatt_write(client, target_uuid, fancylink_brightness(bri, trans=1), response=True)
                        await asyncio.sleep(0.28)
                        await _gatt_write(client, target_uuid, fancylink_brightness(15, trans=1), response=True)
                        await asyncio.sleep(0.22 if idx + 1 < count else 0.15)
                    if orig_state and params.get("restore", True):
                        if orig_state.get("power") == "off":
                            await _gatt_write(client, target_uuid, fancylink_power(False), response=True)
                        else:
                            orig_bri = max(1, int(orig_state.get("brightness_pct", 100)))
                            await _gatt_write(client, target_uuid, fancylink_brightness(orig_bri, trans=2), response=True)
                            await asyncio.sleep(0.15)
                            if orig_state.get("mode") == "ct" and orig_state.get("kelvin"):
                                await _gatt_write(client, target_uuid, fancylink_temp(int(orig_state["kelvin"]), trans=3), response=True)
                            elif orig_state.get("cie_x") or orig_state.get("cie_y"):
                                await _gatt_write(client, target_uuid, fancylink_color_xy(int(orig_state["cie_x"]), int(orig_state["cie_y"]), trans=3), response=True)
                    return {"ok": True, "action": action, "color": hx, "count": count, "restored": bool(orig_state and params.get("restore", True))}
                if action == "silabs_light_warm_white":
                    kelvin = int(params.get("kelvin", 2700))
                    bri = int(params.get("brightness", 100))
                    trans = int(params.get("transition", 4))
                    await _gatt_write(client, target_uuid, fancylink_power(True), response=True)
                    await asyncio.sleep(0.25)
                    await _gatt_write(client, target_uuid, fancylink_brightness(bri, trans=2), response=True)
                    await asyncio.sleep(0.3)
                    pkt = fancylink_temp(kelvin, trans=trans)
                    await _gatt_write(client, target_uuid, pkt, response=True)
                    return {"ok": True, "action": action, "kelvin": kelvin, "brightness": bri, "uuid": target_uuid, "sent_hex": pkt.hex()}
                if action == "silabs_light_on":
                    pkt = fancylink_power(True)
                elif action == "silabs_light_off":
                    pkt = fancylink_power(False)
                elif action == "silabs_light_brightness":
                    pct = int(params.get("brightness", 100))
                    pkt = fancylink_brightness(pct, trans=int(params.get("transition", 4)))
                elif action == "silabs_light_temp":
                    kelvin = int(params.get("kelvin", 2700))
                    pkt = fancylink_temp(kelvin, trans=int(params.get("transition", 4)))
                else:
                    xu, yu = hex_to_cie_xy_u16(str(params.get("color", "#ffd4a3")))
                    pkt = fancylink_color_xy(xu, yu, trans=int(params.get("transition", 4)))
                await _gatt_write(client, target_uuid, pkt, response=True)
                return {"ok": True, "action": action, "uuid": target_uuid, "sent_hex": pkt.hex()}

            if action in ("alert_high", "alert_mild", "alert_off"):
                lvl = {"alert_off": 0, "alert_mild": 1, "alert_high": 2}[action]
                data = bytes([lvl])
                await client.write_gatt_char(IMMEDIATE_ALERT_UUID, data, response=False)
                return {"ok": True, "action": action, "uuid": IMMEDIATE_ALERT_UUID, "sent_hex": data.hex()}

            if action.startswith("powerview_"):
                d_obj = store.devices.get(mac) or {}
                shade_meta = ((d_obj.get("details") or {}).get("shade") or {}) if d_obj else {}
                pv_params = dict(params)
                if not pv_params.get("home_key") and store.powerview_home_key:
                    pv_params["home_key"] = store.powerview_home_key
                return await execute_powerview_gatt(client, action, pv_params, shade_meta=shade_meta)

            return {"ok": False, "error": f"Unknown action: {action}"}
        finally:
            await _safe_disconnect(client)

    try:
        return coord.run_exclusive(_run(), timeout=25.0)
    except Exception as e:
        return {"ok": False, "action": action, "error": repr(e) if not str(e) else str(e)}


def gatt_read_char(store: RadarStore, coord: BLECoordinator, mac: str, uuid: str) -> dict[str, Any]:
    mac = mac.upper()
    if not store.ble_hci:
        return {"ok": False, "error": "No BLE adapter available"}

    async def _run() -> dict[str, Any]:
        client = await _connect_with_retry(mac, store.ble_hci, timeout=10.0, attempts=2)
        try:
            raw = bytes(await client.read_gatt_char(uuid))
            return {"ok": True, "mac": mac, "uuid": uuid, "value": _format_gatt_value(raw)}
        finally:
            await _safe_disconnect(client)

    try:
        return coord.run_exclusive(_run(), timeout=25.0)
    except Exception as e:
        return {"ok": False, "mac": mac, "uuid": uuid, "error": repr(e) if not str(e) else str(e)}


def gatt_write_char(store: RadarStore, coord: BLECoordinator, mac: str, uuid: str, hex_str: str, response: bool = False) -> dict[str, Any]:
    mac = mac.upper()
    if not store.ble_hci:
        return {"ok": False, "error": "No BLE adapter available"}
    try:
        clean = re.sub(r"[^0-9a-fA-F]", "", hex_str)
        data = bytes.fromhex(clean)
        if not data:
            return {"ok": False, "error": "Empty hex payload"}
    except ValueError as e:
        return {"ok": False, "error": f"Invalid hex: {e}"}

    async def _run() -> dict[str, Any]:
        client = await _connect_with_retry(mac, store.ble_hci, timeout=10.0, attempts=2)
        try:
            await client.write_gatt_char(uuid, data, response=response)
            return {"ok": True, "mac": mac, "uuid": uuid, "sent_hex": data.hex(), "response": response}
        finally:
            await _safe_disconnect(client)

    try:
        return coord.run_exclusive(_run(), timeout=25.0)
    except Exception as e:
        return {"ok": False, "mac": mac, "uuid": uuid, "error": repr(e) if not str(e) else str(e)}


def _merged_active_effects(store: RadarStore, coord: BLECoordinator) -> dict[str, dict[str, Any]]:
    now = time.time()
    out: dict[str, dict[str, Any]] = {}
    for m, eff in coord.active_effects.items():
        e = {k: v for k, v in eff.items() if not k.startswith("_")}
        e.setdefault("node", LOCAL_NODE)
        out[m] = e
    if coord.zigbee is not None:
        for m, eff in coord.zigbee.public_effects().items():
            e = dict(eff)
            e.setdefault("node", LOCAL_NODE)
            out[m.upper()] = e
    with store.lock:
        for sat in store.satellites.values():
            if (now - float(sat.get("last_seen", 0))) > 45.0:
                continue
            for m, eff in (sat.get("active_effects") or {}).items():
                e = {k: v for k, v in eff.items() if not k.startswith("_")}
                e.setdefault("node", sat["node"])
                out[m.upper()] = e
    return out


def _mesh_nodes_summary(store: RadarStore, coord: BLECoordinator) -> list[dict[str, Any]]:
    now = time.time()
    nodes = [{
        "node": LOCAL_NODE,
        "location": LOCAL_LOCATION,
        "role": "hub",
        "online": True,
        "adapter": store.ble_hci or "none",
        "ble_packets": store.ble_packets,
        "scanning": not coord._has_connected_effect(),
        "active_effects_count": len(coord.active_effects) + (len(coord.zigbee.active_effects) if coord.zigbee is not None else 0),
        "zigbee": coord.zigbee.status_snapshot() if coord.zigbee is not None else None,
        "last_seen": now,
    }]
    with store.lock:
        for sat in sorted(store.satellites.values(), key=lambda x: x["node"]):
            age = now - float(sat.get("last_seen", 0))
            if age > 600.0:
                continue
            online = age <= 30.0
            nodes.append({
                "node": sat["node"],
                "location": sat.get("location") or sat["node"],
                "role": "satellite",
                "online": online,
                "adapter": sat.get("adapter") or "hci0",
                "api_url": sat.get("api_url") or "",
                "ble_packets": int(sat.get("ble_packets") or 0),
                "scanning": bool(sat.get("scanning", True)) if online else False,
                "active_effects_count": len(sat.get("active_effects") or {}) if online else 0,
                "last_seen": sat.get("last_seen"),
            })
    return nodes


def _rank_target_nodes(
    store: RadarStore,
    coord: BLECoordinator,
    mac: str,
    requested_node: str | None = None,
) -> list[dict[str, Any] | None]:
    """Return ordered candidate nodes (None = local bt hub, dict = online satellite) for mac."""
    mac = mac.upper()
    now = time.time()
    with store.lock:
        online_sats = {
            n: dict(s)
            for n, s in store.satellites.items()
            if (now - float(s.get("last_seen", 0))) <= 45.0
        }
        if requested_node:
            if requested_node == LOCAL_NODE:
                return [None]
            sat = online_sats.get(requested_node)
            return [sat] if sat else []

        ordered: list[str] = []
        seen: set[str] = set()

        def _add(n: str) -> None:
            if n not in seen and (n == LOCAL_NODE or n in online_sats):
                seen.add(n)
                ordered.append(n)

        # 0. Zigbee devices MUST route exclusively to the online Zigbee coordinator satellite
        d = store.devices.get(mac)
        is_zigbee = bool(
            (d and (d.get("transport") == "Zigbee" or (d.get("details") or {}).get("zigbee")))
            or (len(mac) == 23 and mac.count(":") == 7)
        )
        if is_zigbee:
            targets: list[dict[str, Any] | None] = []
            if coord.zigbee is not None:
                targets.append(None)
            zb_sats = [
                s for s in online_sats.values()
                if isinstance(s.get("zigbee"), dict) and s["zigbee"].get("enabled")
            ]
            zb_sats.sort(key=lambda s: 0 if s["zigbee"].get("online") else 1)
            targets.extend(zb_sats)
            return targets

        # 1. Active effect owner first
        for n, s in online_sats.items():
            if mac in {k.upper() for k in (s.get("active_effects") or {}).keys()}:
                _add(n)
        if mac in coord.active_effects:
            _add(LOCAL_NODE)

        # 2. Recent sightings (<= 300s) sorted by strongest RSSI
        nodes_map = ((d.get("details") or {}).get("nodes") or {}) if d else {}
        recent: list[tuple[int, int, str]] = []
        older: list[tuple[int, float, str]] = []
        for n, info in nodes_map.items():
            if info.get("rssi") is None:
                continue
            if n != LOCAL_NODE and n not in online_sats:
                continue
            ts = float(info.get("ts", 0))
            age = now - ts
            if age <= 300.0:
                recent.append((int(info["rssi"]), 1 if n == LOCAL_NODE else 0, n))
            else:
                older.append((int(info["rssi"]), ts, n))
        for _, _, n in sorted(recent, reverse=True):
            _add(n)
        for _, _, n in sorted(older, reverse=True):
            _add(n)

        # 3. Remaining online nodes as failover (idle nodes before effect-busy nodes)
        remaining: list[tuple[int, int, str]] = []
        for n, s in online_sats.items():
            if n not in seen:
                busy = 1 if (s.get("active_effects") or {}) else 0
                remaining.append((busy, 0, n))
        if LOCAL_NODE not in seen:
            busy = 1 if coord.active_effects else 0
            remaining.append((busy, 1, LOCAL_NODE))
        for _, _, n in sorted(remaining):
            _add(n)

        return [None if n == LOCAL_NODE else online_sats[n] for n in ordered]


def _stop_effect_on_other_nodes(
    store: RadarStore,
    coord: BLECoordinator,
    mac: str,
    keep_node: str | None = None,
) -> None:
    """Stop any active effect for mac on nodes other than keep_node so two radios never collide."""
    mac = mac.upper()
    now = time.time()
    if keep_node != LOCAL_NODE and mac in coord.active_effects:
        try:
            coord.stop_effect(mac)
        except Exception:
            pass
    if keep_node != LOCAL_NODE and coord.zigbee is not None and mac in coord.zigbee.active_effects:
        try:
            coord.zigbee.command(mac, "silabs_light_scene_stop", {})
        except Exception:
            pass
    with store.lock:
        sats = [
            dict(s)
            for n, s in store.satellites.items()
            if n != keep_node
            and (now - float(s.get("last_seen", 0))) <= 45.0
            and mac in {k.upper() for k in (s.get("active_effects") or {}).keys()}
        ]
    for sat in sats:
        _proxy_satellite_post(sat, f"/command/{urllib.parse.quote(mac)}", {"action": "silabs_light_scene_stop"}, timeout=12.0)


def _list_fancylink_lights(store: RadarStore) -> list[dict[str, Any]]:
    devs = store.list_devices(controllable_only=True, limit=100)
    lights = [d for d in devs if d.get("controllable_profile") == "silabs_light"]
    lights.sort(key=lambda d: d["mac"])
    return lights


def _list_powerview_shades(store: RadarStore) -> list[dict[str, Any]]:
    devs = store.list_devices(controllable_only=False, limit=500)
    shades = [
        d for d in devs
        if d.get("controllable_profile") == "powerview_shade"
        or (d.get("vendor") or "") == "Hunter Douglas"
        or (d.get("name") or "").upper().startswith("ARI:")
    ]
    shades.sort(key=lambda d: ((d.get("label") or d.get("name") or "").lower(), d["mac"]))
    return shades


def _inject_powerview_params(store: RadarStore, mac: str, body: dict[str, Any]) -> dict[str, Any]:
    out = dict(body)
    d = store.devices.get(mac.upper()) or {}
    shade_meta = ((d.get("details") or {}).get("shade") or {}) if d else {}
    if not out.get("home_key") and store.powerview_home_key:
        out["home_key"] = store.powerview_home_key
    if "encrypted" not in out and "encrypted" in shade_meta:
        out["encrypted"] = bool(shade_meta["encrypted"])
    if "current_position" not in out and shade_meta.get("position_pct") is not None:
        out["current_position"] = shade_meta["position_pct"]
    if "reset_clock" not in out and shade_meta.get("reset_clock"):
        out["reset_clock"] = True
    return out


def _run_all_shades_command(store: RadarStore, coord: BLECoordinator, body: dict[str, Any]) -> dict[str, Any]:
    action = str(body.get("action") or "powerview_open").strip()
    if not action.startswith("powerview_"):
        action = f"powerview_{action}"
    shades = _list_powerview_shades(store)
    if not shades:
        return {"ok": False, "error": "No Hunter Douglas PowerView shades discovered in mesh", "total": 0, "ok_count": 0, "results": []}

    if not store.powerview_home_key and any(((s.get("details") or {}).get("shade") or {}).get("encrypted", True) for s in shades):
        return {
            "ok": False,
            "needs_home_key": True,
            "error": "Shades are encrypted (PowerView Home 0xa126) — paste your 32-hex HomeKey in Shades settings first.",
            "total": len(shades),
            "ok_count": 0,
            "results": [],
        }

    def _one(d: dict[str, Any]) -> dict[str, Any]:
        mac = d["mac"]
        cmd_body = dict(body)
        cmd_body["action"] = action
        res = _dispatch_light_command(store, coord, mac, cmd_body)
        return {"mac": mac, "label": d.get("label") or d.get("name") or mac, **res}

    # Limit concurrency to 2 so single-radio satellites serialize cleanly without GATT timeouts
    with ThreadPoolExecutor(max_workers=min(2, len(shades))) as ex:
        results = list(ex.map(_one, shades))

    ok_count = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_count == len(shades),
        "action": action,
        "ok_count": ok_count,
        "total": len(shades),
        "results": results,
    }


def _dispatch_light_command(store: RadarStore, coord: BLECoordinator, mac: str, body: dict[str, Any]) -> dict[str, Any]:
    mac = mac.upper()
    action = str(body.get("action", ""))
    if action.startswith("powerview_"):
        pv_body = _inject_powerview_params(store, mac, body)
        if pv_body.get("encrypted", True) and not pv_body.get("home_key"):
            return {
                "ok": False,
                "action": action,
                "mac": mac,
                "needs_home_key": True,
                "error": "Shade is encrypted (PowerView Home 0xa126) — configure your 32-hex HomeKey first.",
            }
        return _execute_with_failover(
            store, coord, mac, pv_body.get("node"),
            local_fn=lambda: execute_device_command(store, coord, mac, action, pv_body),
            sat_path=f"/command/{urllib.parse.quote(mac)}",
            body=pv_body,
            timeout=35.0,
            max_nodes=3,
        )
    if action in ("silabs_light_xmas_stop", "silabs_light_scene_stop"):
        store.set_scene_owner(mac, None)
        _stop_effect_on_other_nodes(store, coord, mac, keep_node=None)
        return {"ok": True, "action": action, "mac": mac, "routed_node": "mesh"}
    is_scene_start = action in ("silabs_light_xmas_start", "silabs_light_scene_start")
    if action.startswith("silabs_light_") and not is_scene_start:
        if action != "silabs_light_read":
            store.set_scene_owner(mac, None)
        _stop_effect_on_other_nodes(store, coord, mac, keep_node=None)
        time.sleep(0.5)
    res = _execute_with_failover(
        store, coord, mac, body.get("node"),
        local_fn=lambda: execute_device_command(store, coord, mac, action, body),
        sat_path=f"/command/{urllib.parse.quote(mac)}",
        body=body,
        timeout=30.0,
        max_nodes=1 if is_scene_start else 3,
    )
    if is_scene_start and res.get("ok"):
        owner = str(res.get("routed_node") or LOCAL_NODE)
        store.set_scene_owner(mac, owner)
        _stop_effect_on_other_nodes(store, coord, mac, keep_node=owner)
    return res


def _run_all_lights_scene(store: RadarStore, coord: BLECoordinator, body: dict[str, Any]) -> dict[str, Any]:
    scene = str(body.get("scene") or "warm_white").strip().lower()
    sync_mode = str(body.get("sync_mode") or "complementary").strip().lower()
    lights = _list_fancylink_lights(store)
    if not lights:
        return {"ok": False, "error": "No FancyLink lights found in mesh", "total": 0, "ok_count": 0, "results": []}

    def _one(idx: int, d: dict[str, Any]) -> dict[str, Any]:
        mac = d["mac"]
        if scene == "warm_white":
            cmd_body = {
                "action": "silabs_light_warm_white",
                "kelvin": int(body.get("kelvin", 2700)),
                "brightness": int(body.get("brightness", 100)),
            }
        elif scene == "off":
            cmd_body = {"action": "silabs_light_off"}
        elif scene == "stop":
            cmd_body = {"action": "silabs_light_scene_stop"}
        else:
            phase = 0 if sync_mode == "mirror" else (idx % 2)
            cmd_body = {
                "action": "silabs_light_scene_start",
                "scene": scene,
                "phase": phase,
            }
            if body.get("interval") is not None:
                cmd_body["interval"] = float(body["interval"])
            if body.get("transition") is not None:
                cmd_body["transition"] = int(body["transition"])
            if body.get("duration_min") is not None:
                cmd_body["duration_min"] = float(body["duration_min"])
        res = _dispatch_light_command(store, coord, mac, cmd_body)
        return {"mac": mac, "label": d.get("label") or d.get("name") or mac, **res}

    with ThreadPoolExecutor(max_workers=min(6, len(lights))) as ex:
        futs = [ex.submit(_one, idx, d) for idx, d in enumerate(lights)]
        results = [f.result() for f in futs]

    ok_count = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_count == len(lights),
        "scene": scene,
        "sync_mode": sync_mode,
        "ok_count": ok_count,
        "total": len(lights),
        "results": results,
    }


def _run_notify_flash(store: RadarStore, coord: BLECoordinator, body: dict[str, Any]) -> dict[str, Any]:
    color = str(body.get("color") or "cyan")
    count = max(1, min(5, int(body.get("count", 2))))
    brightness = max(20, min(100, int(body.get("brightness", 100))))
    target_req = str(body.get("mac") or "").strip()
    lights = _list_fancylink_lights(store)
    if not lights:
        return {"ok": False, "error": "No FancyLink lights found in mesh", "targets": []}

    if target_req.lower() == "all":
        targets = [d["mac"] for d in lights]
    elif target_req:
        targets = [target_req.upper()]
    else:
        # Default to Office stick if present, else first discovered FancyLink light
        office = next((d["mac"] for d in lights if d["mac"] == "DC:8E:95:83:27:BF"), None)
        targets = [office or lights[0]["mac"]]

    active_before = _merged_active_effects(store, coord)

    def _flash_one(mac: str) -> dict[str, Any]:
        prev_eff = active_before.get(mac)
        has_prev_scene = bool(prev_eff and prev_eff.get("effect") and prev_eff.get("effect") != "sleep_fade")
        res = _dispatch_light_command(
            store, coord, mac,
            {
                "action": "silabs_light_flash",
                "color": color,
                "count": count,
                "brightness": brightness,
                "restore": not has_prev_scene,
            },
        )
        if has_prev_scene and prev_eff:
            resume_body: dict[str, Any] = {
                "action": "silabs_light_scene_start",
                "scene": prev_eff["effect"],
                "phase": int(prev_eff.get("phase", 0)),
            }
            if prev_eff.get("interval") is not None:
                resume_body["interval"] = float(prev_eff["interval"])
            if prev_eff.get("transition") is not None:
                resume_body["transition"] = int(prev_eff["transition"])
            if prev_eff.get("node"):
                resume_body["node"] = prev_eff["node"]
            _dispatch_light_command(store, coord, mac, resume_body)
            res["resumed_scene"] = prev_eff["effect"]
        return {"mac": mac, **res}

    with ThreadPoolExecutor(max_workers=min(4, len(targets))) as ex:
        results = list(ex.map(_flash_one, targets))

    ok_count = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_count == len(targets),
        "color": color,
        "count": count,
        "ok_count": ok_count,
        "total": len(targets),
        "targets": results,
    }


DEFAULT_SCHEDULES: list[dict[str, Any]] = [
    {
        "id": "morning_circadian",
        "name": "Morning Circadian",
        "time": "07:30",
        "scene": "circadian",
        "sync_mode": "mirror",
        "enabled": False,
    },
    {
        "id": "evening_sunset",
        "name": "Evening Sunset Glow",
        "time": "18:30",
        "scene": "sunset",
        "sync_mode": "complementary",
        "enabled": False,
    },
    {
        "id": "night_cyberpunk",
        "name": "Night Cyberpunk",
        "time": "20:30",
        "scene": "cyberpunk",
        "sync_mode": "complementary",
        "enabled": False,
    },
    {
        "id": "bedtime_sleep",
        "name": "Bedtime Sleep Fade (20m)",
        "time": "22:30",
        "scene": "sleep_fade",
        "sync_mode": "mirror",
        "duration_min": 20,
        "enabled": False,
    },
]


class ScheduleManager:
    """Lightweight persisted HH:MM local-time light show scheduler."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.schedules: list[dict[str, Any]] = []
        self._last_fired: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text())
                if isinstance(data, list) and data:
                    self.schedules = data
                    return
            except Exception as e:
                log.warning("Could not load schedules: %s", e)
        self.schedules = [dict(s) for s in DEFAULT_SCHEDULES]

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.schedules, indent=2))
        except Exception as e:
            log.warning("Could not save schedules: %s", e)

    def list_schedules(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(s) for s in self.schedules]

    def update(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        with self.lock:
            if isinstance(body.get("schedules"), list):
                cleaned: list[dict[str, Any]] = []
                for idx, item in enumerate(body["schedules"]):
                    if not isinstance(item, dict):
                        continue
                    t_str = str(item.get("time") or "20:00").strip()
                    if not re.fullmatch(r"\d{2}:\d{2}", t_str):
                        continue
                    entry = {
                        "id": str(item.get("id") or f"sched_{idx}"),
                        "name": str(item.get("name") or item.get("scene") or "Schedule"),
                        "time": t_str,
                        "scene": str(item.get("scene") or "warm_white").strip().lower(),
                        "sync_mode": str(item.get("sync_mode") or "complementary").strip().lower(),
                        "enabled": bool(item.get("enabled", False)),
                    }
                    if item.get("duration_min") is not None:
                        entry["duration_min"] = float(item["duration_min"])
                    cleaned.append(entry)
                if cleaned:
                    self.schedules = cleaned
            elif body.get("id"):
                sid = str(body["id"])
                for s in self.schedules:
                    if s["id"] == sid:
                        if "enabled" in body:
                            s["enabled"] = bool(body["enabled"])
                        if "time" in body and re.fullmatch(r"\d{2}:\d{2}", str(body["time"])):
                            s["time"] = str(body["time"])
                        if "scene" in body:
                            s["scene"] = str(body["scene"]).strip().lower()
                        if "sync_mode" in body:
                            s["sync_mode"] = str(body["sync_mode"]).strip().lower()
                        if "duration_min" in body and body["duration_min"] is not None:
                            s["duration_min"] = float(body["duration_min"])
                        break
            self._save()
            return [dict(s) for s in self.schedules]

    def check_due(self) -> list[dict[str, Any]]:
        now = datetime.datetime.now()
        hhmm = now.strftime("%H:%M")
        today = now.strftime("%Y-%m-%d")
        due: list[dict[str, Any]] = []
        with self.lock:
            for s in self.schedules:
                if not s.get("enabled"):
                    continue
                if s.get("time") == hhmm and self._last_fired.get(s["id"]) != f"{today} {hhmm}":
                    self._last_fired[s["id"]] = f"{today} {hhmm}"
                    due.append(dict(s))
        return due


def schedule_runner_thread(store: RadarStore, coord: BLECoordinator, sched_mgr: ScheduleManager) -> None:
    while True:
        time.sleep(20)
        try:
            for s in sched_mgr.check_due():
                log.info("Running scheduled light scene '%s' (%s -> %s)", s.get("name"), s.get("time"), s.get("scene"))
                _run_all_lights_scene(store, coord, s)
        except Exception as e:
            log.warning("Schedule runner error: %s", e)


def _execute_with_failover(
    store: RadarStore,
    coord: BLECoordinator,
    mac: str,
    requested_node: str | None,
    local_fn,
    sat_path: str,
    body: dict[str, Any],
    timeout: float = 30.0,
    max_nodes: int = 3,
) -> dict[str, Any]:
    candidates = _rank_target_nodes(store, coord, mac, requested_node)
    if not candidates:
        return {"ok": False, "error": f"Requested node '{requested_node}' is offline"}
    tried: list[str] = []
    last_res: dict[str, Any] = {"ok": False, "error": "No online nodes available"}
    for target in candidates[: max(1, max_nodes)]:
        node_name = LOCAL_NODE if target is None else target["node"]
        tried.append(node_name)
        if target is None:
            res = local_fn()
            if isinstance(res, dict):
                res.setdefault("routed_node", LOCAL_NODE)
        else:
            res = _proxy_satellite_post(target, sat_path, body, timeout=timeout)
        if isinstance(res, dict) and res.get("ok"):
            res["tried_nodes"] = tried
            return res
        if isinstance(res, dict):
            last_res = res
        log.info("Node %s failed for %s (%s); trying next candidate if any", node_name, mac, last_res.get("error") or last_res.get("gatt_error"))
    last_res["tried_nodes"] = tried
    return last_res


def _proxy_satellite_post(sat: dict[str, Any], path: str, body: dict[str, Any], timeout: float = 35.0) -> dict[str, Any]:
    url = f"{sat['api_url'].rstrip('/')}{path}"
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode() or "{}")
            if isinstance(data, dict):
                data.setdefault("routed_node", sat["node"])
            return data
    except Exception as e:
        return {"ok": False, "routed_node": sat["node"], "error": f"Satellite {sat['node']} proxy error: {e}"}


def make_handler(store: RadarStore, coord: BLECoordinator, sched_mgr: ScheduleManager):
    legacy_bytes = (WEB_DIR / "index.html").read_bytes()
    expo_dir = (WEB_DIR / "web-dist").resolve()
    expo_index = expo_dir / "index.html"
    expo_index_bytes = expo_index.read_bytes() if expo_index.is_file() else legacy_bytes

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def do_OPTIONS(self) -> None:
            self._send(204, b"", "text/plain")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                self._send(200, expo_index_bytes, "text/html; charset=utf-8")
                return
            if path in ("/legacy", "/legacy/"):
                self._send(200, legacy_bytes, "text/html; charset=utf-8")
                return
            if path == "/api/stats":
                st = store.get_stats()
                st["nodes"] = _mesh_nodes_summary(store, coord)
                st["active_effects"] = _merged_active_effects(store, coord)
                zb = coord.zigbee.status_snapshot() if coord.zigbee is not None else None
                if zb is None:
                    now_ts = time.time()
                    with store.lock:
                        for s in store.satellites.values():
                            if (now_ts - float(s.get("last_seen", 0))) <= 45.0 and isinstance(s.get("zigbee"), dict) and s["zigbee"].get("enabled"):
                                zb = dict(s["zigbee"])
                                break
                st["zigbee"] = zb or {"enabled": False, "online": False}
                st["powerview"] = store.get_powerview_status()
                self._send_json(st)
                return
            if path == "/api/shades/config":
                self._send_json(store.get_powerview_status())
                return
            if path == "/api/zigbee/status":
                if coord.zigbee is not None:
                    self._send_json(coord.zigbee.status_snapshot())
                    return
                now_ts = time.time()
                sat = None
                with store.lock:
                    for s in store.satellites.values():
                        if (now_ts - float(s.get("last_seen", 0))) <= 45.0 and isinstance(s.get("zigbee"), dict) and s["zigbee"].get("enabled"):
                            sat = dict(s)
                            break
                if not sat:
                    self._send_json({"enabled": False, "online": False, "error": "No online Zigbee coordinator satellite"})
                else:
                    try:
                        with urllib.request.urlopen(f"{sat['api_url'].rstrip('/')}/zigbee/status", timeout=8.0) as resp:
                            self._send_json(json.loads(resp.read().decode() or "{}"))
                    except Exception:
                        self._send_json(sat.get("zigbee") or {"enabled": True, "online": False})
                return
            if path == "/api/scenes":
                self._send_json({
                    "scenes": list_scenes_metadata(),
                    "notify_colors": NOTIFY_COLORS,
                })
                return
            if path == "/api/schedules":
                self._send_json({"schedules": sched_mgr.list_schedules()})
                return
            if path == "/api/devices":
                active_only = qs.get("active", ["0"])[0] == "1"
                hide_rpa = qs.get("hide_rpa", ["0"])[0] == "1"
                controllable_only = qs.get("controllable", ["0"])[0] == "1"
                category = qs.get("category", [None])[0]
                transport = qs.get("transport", [None])[0]
                node_filter = qs.get("node", [None])[0]
                limit = int(qs.get("limit", ["500"])[0])
                devs = store.list_devices(active_only, category, transport, hide_rpa, controllable_only, limit, node=node_filter)
                all_effs = _merged_active_effects(store, coord)
                for d in devs:
                    if d["mac"] in all_effs:
                        d["active_effect"] = all_effs[d["mac"]]
                        if all_effs[d["mac"]].get("node"):
                            d["best_node"] = all_effs[d["mac"]]["node"]
                self._send_json(devs)
                return
            if path.startswith("/api/device/"):
                mac = urllib.parse.unquote(path[len("/api/device/"):]).strip("/")
                detail = store.get_device_detail(mac)
                if not detail:
                    self._send_json({"error": "not found"}, 404)
                else:
                    all_effs = _merged_active_effects(store, coord)
                    if detail["device"]["mac"] in all_effs:
                        detail["device"]["active_effect"] = all_effs[detail["device"]["mac"]]
                        if all_effs[detail["device"]["mac"]].get("node"):
                            detail["device"]["best_node"] = all_effs[detail["device"]["mac"]]["node"]
                    self._send_json(detail)
                return
            if path == "/api/export.csv":
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow([
                    "mac", "transport", "addr_type", "label", "name", "vendor", "category",
                    "device_type", "controllable_profile", "rssi_last", "rssi_min", "rssi_max",
                    "sightings", "first_seen", "last_seen",
                ])
                for d in store.list_devices(limit=5000):
                    w.writerow([
                        d["mac"], d["transport"], d["addr_type"], d["label"], d["name"], d["vendor"],
                        d["category"], d["device_type"], d["controllable_profile"], d["rssi_last"],
                        d["rssi_min"], d["rssi_max"], d["sightings"], d["first_seen"], d["last_seen"],
                    ])
                self._send(200, buf.getvalue().encode(), "text/csv; charset=utf-8")
                return
            # Serve static assets from compiled Expo Web bundle (web-dist/)
            if not path.startswith("/api/") and expo_dir.is_dir():
                rel = urllib.parse.unquote(path.lstrip("/"))
                cand = (expo_dir / rel).resolve()
                if str(cand).startswith(str(expo_dir)) and cand.is_file():
                    ctype = mimetypes.guess_type(str(cand))[0] or "application/octet-stream"
                    if ctype.startswith(("text/", "application/javascript", "application/json")):
                        ctype = f"{ctype}; charset=utf-8"
                    cache = "public, max-age=31536000, immutable" if "/_expo/static/" in path else "public, max-age=3600"
                    self._send(200, cand.read_bytes(), ctype, cache=cache)
                    return
                # SPA fallback for client-side tab routes (e.g. /Controls, /Devices)
                if "." not in Path(rel).name:
                    self._send(200, expo_index_bytes, "text/html; charset=utf-8")
                    return
            self._send(404, b"Not Found", "text/plain")

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode() or "{}")
            except Exception:
                body = {}

            if path == "/api/ingest":
                res = store.ingest_satellite(body)
                self._send_json(res)
                return
            if path in ("/api/zigbee/permit-join", "/api/zigbee/remove"):
                if coord.zigbee is not None:
                    if path == "/api/zigbee/permit-join":
                        sec = max(0, min(254, int(body.get("seconds", 120))))
                        res = coord.zigbee.permit_join(seconds=sec)
                    else:
                        rm_mac = str(body.get("ieee") or body.get("mac") or "").upper()
                        res = coord.zigbee.remove_device(rm_mac)
                        if res.get("ok") and rm_mac:
                            store.update_meta(rm_mac, hidden=True)
                    self._send_json(res)
                    return
                now_ts = time.time()
                sat = None
                with store.lock:
                    for s in store.satellites.values():
                        if (now_ts - float(s.get("last_seen", 0))) <= 45.0 and isinstance(s.get("zigbee"), dict) and s["zigbee"].get("enabled"):
                            sat = dict(s)
                            break
                if not sat:
                    self._send_json({"ok": False, "error": "No online Zigbee coordinator satellite"}, 503)
                    return
                subpath = path[len("/api"):]
                res = _proxy_satellite_post(sat, subpath, body, timeout=20.0)
                if path == "/api/zigbee/remove" and res.get("ok"):
                    rm_mac = str(body.get("ieee") or body.get("mac") or "").upper()
                    if rm_mac:
                        store.update_meta(rm_mac, hidden=True)
                self._send_json(res)
                return
            if path == "/api/probe-batch":
                limit = max(1, min(12, int(body.get("limit", 6))))
                res = probe_batch_connectable(store, coord, limit=limit)
                self._send_json(res)
                return
            if path.startswith("/api/device/") and path.endswith("/meta"):
                mac = urllib.parse.unquote(path[len("/api/device/") : -len("/meta")]).strip("/")
                res = store.update_meta(
                    mac,
                    label=body.get("label") if "label" in body else None,
                    pinned=body.get("pinned") if "pinned" in body else None,
                    hidden=body.get("hidden") if "hidden" in body else None,
                )
                if not res:
                    self._send_json({"error": "not found"}, 404)
                else:
                    self._send_json(res)
                return
            if path.startswith("/api/probe/"):
                mac = urllib.parse.unquote(path[len("/api/probe/"):]).strip("/")
                res = _execute_with_failover(
                    store, coord, mac, body.get("node"),
                    local_fn=lambda: probe_device(store, coord, mac),
                    sat_path=f"/probe/{urllib.parse.quote(mac)}",
                    body=body,
                    timeout=35.0,
                )
                if res.get("ok") and res.get("routed_node") != LOCAL_NODE:
                    store.save_probe(mac, res)
                self._send_json(res)
                return
            if path == "/api/scene/all":
                res = _run_all_lights_scene(store, coord, body)
                self._send_json(res)
                return
            if path == "/api/shades/config":
                try:
                    st = store.set_powerview_home_key(str(body.get("home_key") or ""))
                    self._send_json({"ok": True, "powerview": st})
                except ValueError as e:
                    self._send_json({"ok": False, "error": str(e)}, 400)
                return
            if path == "/api/shades/all":
                res = _run_all_shades_command(store, coord, body)
                self._send_json(res)
                return
            if path == "/api/notify":
                res = _run_notify_flash(store, coord, body)
                self._send_json(res)
                return
            if path == "/api/schedules":
                updated = sched_mgr.update(body)
                self._send_json({"ok": True, "schedules": updated})
                return
            if path.startswith("/api/command/"):
                mac = urllib.parse.unquote(path[len("/api/command/"):]).strip("/")
                res = _dispatch_light_command(store, coord, mac, body)
                self._send_json(res)
                return
            if path.startswith("/api/gatt/") and path.endswith("/read"):
                mac = urllib.parse.unquote(path[len("/api/gatt/") : -len("/read")]).strip("/")
                res = _execute_with_failover(
                    store, coord, mac, body.get("node"),
                    local_fn=lambda: gatt_read_char(store, coord, mac, str(body.get("uuid", ""))),
                    sat_path=f"/gatt/{urllib.parse.quote(mac)}/read",
                    body=body,
                    timeout=30.0,
                )
                self._send_json(res)
                return
            if path.startswith("/api/gatt/") and path.endswith("/write"):
                mac = urllib.parse.unquote(path[len("/api/gatt/") : -len("/write")]).strip("/")
                res = _execute_with_failover(
                    store, coord, mac, body.get("node"),
                    local_fn=lambda: gatt_write_char(
                        store, coord, mac,
                        str(body.get("uuid", "")),
                        str(body.get("hex", "")),
                        bool(body.get("response", False)),
                    ),
                    sat_path=f"/gatt/{urllib.parse.quote(mac)}/write",
                    body=body,
                    timeout=30.0,
                )
                self._send_json(res)
                return
            self._send_json({"error": "not found"}, 404)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return Handler


class DualStackHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    allow_reuse_address = True

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        host = (self.headers.get("Host") or "bt.home.arpa").split(":")[0]
        self.send_response(301)
        self.send_header("Location", f"https://{host}{self.path}")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def persistence_loop(store: RadarStore) -> None:
    tick = 0
    while True:
        time.sleep(3)
        try:
            store.flush()
            tick += 1
            if tick % 1200 == 0:
                store.prune_old()
        except Exception as e:
            log.warning("SQLite flush error: %s", e)


def main() -> None:
    oui_count = load_oui_db()
    log.info("Loaded %d IEEE OUI vendor prefixes", oui_count)

    adapters, ble_ad, classic_ad = assign_and_power_adapters()
    store = RadarStore(DB_PATH)
    store.adapters = adapters
    store.ble_hci = ble_ad["hci"] if ble_ad else None
    store.classic_hci = classic_ad["hci"] if classic_ad else None
    store.classic_idx = classic_ad["index"] if classic_ad else None
    log.info("Adapters: %s", adapters)

    coord = BLECoordinator(store)
    if ZIGBEE_PORT:
        from zigbee_bridge import ZigbeeBridge  # type: ignore[import-not-found]
        coord.zigbee = ZigbeeBridge(
            port=ZIGBEE_PORT,
            data_dir=DATA_DIR,
            node=LOCAL_NODE,
            location=LOCAL_LOCATION,
            channel=ZIGBEE_CHANNEL,
        )
        log.info("Configured local Zigbee 3.0 coordinator on %s (ch=%d)", ZIGBEE_PORT, ZIGBEE_CHANNEL)
    sched_mgr = ScheduleManager(SCHEDULES_PATH)

    threading.Thread(target=persistence_loop, args=(store,), daemon=True).start()
    threading.Thread(target=classic_scanner_thread, args=(store, coord), daemon=True).start()
    threading.Thread(target=schedule_runner_thread, args=(store, coord, sched_mgr), daemon=True).start()

    handler = make_handler(store, coord, sched_mgr)
    http_srv = DualStackHTTPServer(("::", HTTP_PORT), handler)
    threading.Thread(target=http_srv.serve_forever, daemon=True).start()
    log.info("Dual-stack HTTP API & UI listening on [::]:%d", HTTP_PORT)

    if os.path.isfile(TLS_CERT) and os.path.isfile(TLS_KEY):
        try:
            https_srv = DualStackHTTPServer(("::", HTTPS_PORT), handler)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=TLS_CERT, keyfile=TLS_KEY)
            https_srv.socket = ctx.wrap_socket(https_srv.socket, server_side=True)
            threading.Thread(target=https_srv.serve_forever, daemon=True).start()
            redir_srv = DualStackHTTPServer(("::", REDIRECT_PORT), RedirectHandler)
            threading.Thread(target=redir_srv.serve_forever, daemon=True).start()
            log.info("Dual-stack HTTPS UI listening on [::]:%d (HTTP :%d redirect enabled)", HTTPS_PORT, REDIRECT_PORT)
        except Exception as e:
            log.warning("Could not bind HTTPS :%d: %s", HTTPS_PORT, e)
    else:
        log.info("TLS cert not present at %s; serving HTTP only on [::]:%d", TLS_CERT, HTTP_PORT)

    asyncio.run(coord.run_scanner_forever())


if __name__ == "__main__":
    main()
