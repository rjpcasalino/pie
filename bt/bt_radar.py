#!/usr/bin/env python3
"""Dual-radio Bluetooth (BLE 5.0 + Classic BR/EDR) scanner daemon, SQLite store, and Web/API server."""

from __future__ import annotations

import asyncio
import csv
import glob
import io
import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from bleak import BleakClient, BleakScanner

from decoders import (
    classify_address_type,
    decode_ble_advertisement,
    decode_cod,
    load_oui_db,
    lookup_oui,
    rssi_proximity,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("bt-radar")

DATA_DIR = Path(os.environ.get("BT_RADAR_DATA_DIR", "/var/lib/bt-radar"))
DB_PATH = DATA_DIR / "bt_radar.db"
WEB_DIR = Path(__file__).resolve().parent
HTTP_PORT = int(os.environ.get("BT_RADAR_HTTP_PORT", "8080"))
HTTPS_PORT = int(os.environ.get("BT_RADAR_HTTPS_PORT", "443"))
REDIRECT_PORT = int(os.environ.get("BT_RADAR_REDIRECT_PORT", "80"))
TLS_CERT = os.environ.get("BT_RADAR_TLS_CERT", "/etc/ssl/ca/wildcard.fullchain.crt")
TLS_KEY = os.environ.get("BT_RADAR_TLS_KEY", "/etc/ssl/ca/wildcard.key")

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
                ver_map = {"6": "BT 4.0", "7": "BT 4.1", "8": "BT 4.2", "9": "BT 5.0", "10": "BT 5.1", "11": "BT 5.2", "12": "BT 5.3", "13": "BT 5.4"}
                btmgmt_info[cur]["ver"] = ver_map.get(m2.group(2), f"HCI v{m2.group(2)}")
            if "current settings:" in ln and "powered" in ln:
                btmgmt_info[cur]["up"] = True
    except Exception as e:
        log.warning("btmgmt info failed: %s", e)

    adapters: list[dict[str, Any]] = []
    for hci_path in sorted(glob.glob("/sys/class/bluetooth/hci*")):
        hci = os.path.basename(hci_path)
        idx = int(hci.replace("hci", ""))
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

    # Self-heal Broadcom BCM20702A1 / dwc2 cold-boot HCI_Reset timeout (-110) via USB re-authorize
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
        self.ble_hci: str | None = None
        self.classic_hci: str | None = None
        self.classic_idx: int | None = None
        self._load_all()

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
    ) -> None:
        now = time.time()
        mac = mac.upper()
        with self.lock:
            existing = self.devices.get(mac)
            if existing is None:
                existing = {
                    "mac": mac,
                    "transport": transport,
                    "addr_type": addr_type,
                    "name": name or "",
                    "vendor": vendor or "",
                    "category": category or "Unknown",
                    "device_type": device_type or "",
                    "details": dict(details),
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
                if vendor and not existing["vendor"]:
                    existing["vendor"] = vendor
                if category and category != "Unknown":
                    # Prioritize Tracker / Sensor / Audio over generic Apple/Unknown
                    if existing["category"] in ("Unknown", "Apple", "Smart Home") or category == "Tracker":
                        existing["category"] = category
                if device_type and (not existing["device_type"] or len(device_type) > len(existing["device_type"])):
                    existing["device_type"] = device_type
                merged = dict(existing.get("details") or {})
                for k, v in details.items():
                    if k in ("protocols", "services") and isinstance(v, list):
                        prev = merged.get(k) or []
                        merged[k] = sorted(set(prev) | set(v))
                    else:
                        merged[k] = v
                existing["details"] = merged
                if rssi is not None:
                    existing["rssi_last"] = rssi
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
                self.pending_rssi.append((mac, now, int(rssi)))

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
            d["details"] = det
            if probe_data.get("device_name") and not d["name"]:
                d["name"] = probe_data["device_name"]
            if probe_data.get("manufacturer") and not d["vendor"]:
                d["vendor"] = probe_data["manufacturer"]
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
        cnt = int(out.get("rssi_cnt") or 0)
        out["rssi_avg"] = round(float(out.get("rssi_sum", 0.0)) / cnt, 1) if cnt > 0 else None
        out["proximity"] = rssi_proximity(out.get("rssi_last"))
        return out

    def list_devices(
        self,
        active_only: bool = False,
        category: str | None = None,
        transport: str | None = None,
        hide_rpa: bool = False,
        limit: int = 500,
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
                if hide_rpa and d["addr_type"] == "Rotating RPA" and not d["name"] and not d["label"] and d["category"] != "Tracker":
                    continue
                out.append(self._serialize_device(d))
            out.sort(key=lambda x: (not x["pinned"], -(x["rssi_last"] if x["rssi_last"] is not None else -999), -x["last_seen"]))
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
                "trackers_24h": sum(1 for d in devs if d["category"] == "Tracker" and (now - d["last_seen"]) <= 86400),
                "classic_total": sum(1 for d in devs if d["transport"] in ("Classic", "Dual")),
                "sensors_total": sum(1 for d in devs if d["category"] == "Sensor"),
                "rpa_24h": sum(1 for d in devs if d["addr_type"] == "Rotating RPA" and (now - d["last_seen"]) <= 86400),
                "ble_packets": self.ble_packets,
                "classic_sweeps": self.classic_sweeps,
                "adapters": self.adapters,
                "ts": now,
            }


async def ble_scanner_loop(store: RadarStore) -> None:
    """Continuous active/passive BLE scanner using bleak on the BT 5.0 adapter."""
    if not store.ble_hci:
        log.error("No BLE adapter available!")
        return

    def callback(device, adv) -> None:
        store.ble_packets += 1
        props = (device.details or {}).get("props", {}) if isinstance(device.details, dict) else {}
        addr_type_raw = props.get("AddressType")
        local_name = adv.local_name or (device.name if device.name and device.name.replace("-", ":").upper() != device.address.upper() else None)
        decoded = decode_ble_advertisement(
            mac=device.address,
            local_name=local_name,
            manufacturer_data=adv.manufacturer_data or {},
            service_data=adv.service_data or {},
            service_uuids=adv.service_uuids or [],
            tx_power=adv.tx_power,
            addr_type_raw=addr_type_raw,
        )
        store.record_sighting(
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

    log.info("Starting continuous BLE scanner on %s", store.ble_hci)
    while True:
        try:
            async with BleakScanner(detection_callback=callback, adapter=store.ble_hci, scanning_mode="active"):
                # Periodically restart every 180s to keep BlueZ RSSI/adv stream fresh
                await asyncio.sleep(180)
        except Exception as e:
            log.warning("BLE scanner on %s restarted after error: %s", store.ble_hci, e)
            await asyncio.sleep(5)


def classic_scanner_thread(store: RadarStore) -> None:
    """Continuous Classic Bluetooth (BR/EDR) inquiry loop on the dedicated BT 4.0 adapter."""
    if store.classic_idx is None or not store.classic_hci:
        log.warning("No Classic BR/EDR adapter available; Classic inquiry disabled.")
        return

    log.info("Starting Classic BR/EDR scanner on %s (index %d)", store.classic_hci, store.classic_idx)
    dev_re = re.compile(r"dev_found:\s+([0-9A-Fa-f:]{17})\s+type\s+BR/EDR\s+rssi\s+(-?\d+)")
    name_re = re.compile(r"^\s*name\s+(.+)$")
    cod_re = re.compile(r"^\s*cod\s+0x([0-9A-Fa-f]+)")

    while True:
        try:
            # Pause briefly if sharing single adapter with BLE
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
                    # Try remote name request if we haven't named this Classic MAC yet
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
                details: dict[str, Any] = {}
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


def probe_device(store: RadarStore, mac: str) -> dict[str, Any]:
    """Run active GATT (BLE) and/or SDP (Classic) inspection on a device."""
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
        async def _gatt() -> dict[str, Any]:
            gatt_res: dict[str, Any] = {"services": []}
            async with BleakClient(mac, adapter=store.ble_hci, timeout=12.0) as client:
                for svc in client.services:
                    chars = []
                    for ch in svc.characteristics:
                        chars.append({"uuid": ch.uuid, "desc": ch.description, "props": ch.properties})
                        if "read" in ch.properties and ch.uuid.lower().startswith(
                            ("00002a00-", "00002a29-", "00002a24-", "00002a26-", "00002a27-", "00002a19-")
                        ):
                            try:
                                raw = await client.read_gatt_char(ch.uuid)
                                if ch.uuid.lower().startswith("00002a19-") and raw:
                                    gatt_res["battery_pct"] = raw[0]
                                else:
                                    txt = raw.decode("utf-8", errors="ignore").strip("\x00 ")
                                    key_map = {
                                        "00002a00-": "device_name",
                                        "00002a29-": "manufacturer",
                                        "00002a24-": "model",
                                        "00002a26-": "firmware",
                                        "00002a27-": "hardware",
                                    }
                                    for pfx, k in key_map.items():
                                        if ch.uuid.lower().startswith(pfx) and txt:
                                            gatt_res[k] = txt
                            except Exception:
                                pass
                    gatt_res["services"].append({"uuid": svc.uuid, "desc": svc.description, "chars": chars})
            return gatt_res

        try:
            g = asyncio.run(_gatt())
            result["gatt"] = g
            for k in ("device_name", "manufacturer", "model", "firmware", "battery_pct"):
                if k in g:
                    result[k] = g[k]
            result["ok"] = True
        except Exception as e:
            result["gatt_error"] = str(e)

    store.save_probe(mac, result)
    return result


def make_handler(store: RadarStore):
    index_bytes = (WEB_DIR / "index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                self._send(200, index_bytes, "text/html; charset=utf-8")
                return
            if path == "/api/stats":
                self._send_json(store.get_stats())
                return
            if path == "/api/devices":
                active_only = qs.get("active", ["0"])[0] == "1"
                hide_rpa = qs.get("hide_rpa", ["0"])[0] == "1"
                category = qs.get("category", [None])[0]
                transport = qs.get("transport", [None])[0]
                limit = int(qs.get("limit", ["500"])[0])
                self._send_json(store.list_devices(active_only, category, transport, hide_rpa, limit))
                return
            if path.startswith("/api/device/"):
                mac = urllib.parse.unquote(path[len("/api/device/"):]).strip("/")
                detail = store.get_device_detail(mac)
                if not detail:
                    self._send_json({"error": "not found"}, 404)
                else:
                    self._send_json(detail)
                return
            if path == "/api/export.csv":
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["mac", "transport", "addr_type", "label", "name", "vendor", "category", "device_type", "rssi_last", "rssi_min", "rssi_max", "sightings", "first_seen", "last_seen"])
                for d in store.list_devices(limit=5000):
                    w.writerow([d["mac"], d["transport"], d["addr_type"], d["label"], d["name"], d["vendor"], d["category"], d["device_type"], d["rssi_last"], d["rssi_min"], d["rssi_max"], d["sightings"], d["first_seen"], d["last_seen"]])
                self._send(200, buf.getvalue().encode(), "text/csv; charset=utf-8")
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
                res = probe_device(store, mac)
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
            if tick % 1200 == 0:  # Every ~1 hour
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

    threading.Thread(target=persistence_loop, args=(store,), daemon=True).start()
    threading.Thread(target=classic_scanner_thread, args=(store,), daemon=True).start()

    handler = make_handler(store)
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

    asyncio.run(ble_scanner_loop(store))


if __name__ == "__main__":
    main()
