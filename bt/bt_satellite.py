#!/usr/bin/env python3
"""Lightweight multi-floor BLE satellite agent for bt.home.arpa.

Scans BLE continuously on a local adapter, streams raw sightings + heartbeats to
http://bt.home.arpa:8080/api/ingest, and serves a local dual-stack control API on
[::]:8081 for proxied GATT probes, Quick Controls, and persistent FancyLink Xmas shows.

Dependencies: Python 3.11+ stdlib + bleak (works on both NixOS and Debian/Raspbian).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import socket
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
    from bleak.args.bluez import BlueZScannerArgs, OrPattern
    from bleak.assigned_numbers import AdvertisementDataType
except Exception:
    BlueZScannerArgs = None  # type: ignore[assignment]
    OrPattern = None  # type: ignore[assignment]
    AdvertisementDataType = None  # type: ignore[assignment]

from powerview import POWERVIEW_SVC_UUID, execute_powerview_gatt
from scenes import (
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
    resolve_notify_color,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("bt-satellite")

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


def _make_bleak_client(mac_or_dev: Any, adapter: str | None, timeout: float = 12.0) -> BleakClient:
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


async def _resolve_ble_target(mac: str, adapter: str, timeout: float = 4.0) -> Any:
    try:
        try:
            found = await BleakScanner.find_device_by_address(mac, timeout=timeout, bluez={"adapter": adapter})
        except TypeError:
            found = await BleakScanner.find_device_by_address(mac, timeout=timeout, adapter=adapter)
        if found is not None:
            await asyncio.sleep(0.25)
            return found
    except Exception:
        pass
    return mac


async def _connect_with_retry(mac: str, adapter: str, timeout: float = 10.0, attempts: int = 2) -> BleakClient:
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


async def _discover_devices(adapter: str, timeout: float = 6.0):
    try:
        return await BleakScanner.discover(timeout=timeout, bluez={"adapter": adapter})
    except TypeError:
        return await BleakScanner.discover(timeout=timeout, adapter=adapter)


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


class SatelliteAgent:
    def __init__(
        self,
        node: str,
        location: str,
        adapter: str,
        hub_url: str,
        api_url: str,
        data_dir: Path,
        zigbee_port: str = "",
        zigbee_channel: int = 25,
    ):
        self.node = node
        self.location = location
        self.adapter = adapter
        self.hub_url = hub_url.rstrip("/")
        self.api_url = api_url.rstrip("/")
        self.data_dir = data_dir
        self.effects_path = data_dir / "effects.json"
        self.zigbee_port = zigbee_port.strip()
        self.zigbee_channel = int(zigbee_channel)
        self.zigbee: Any = None
        if self.zigbee_port:
            from zigbee_bridge import ZigbeeBridge
            self.zigbee = ZigbeeBridge(
                port=self.zigbee_port,
                data_dir=self.data_dir,
                node=self.node,
                location=self.location,
                channel=self.zigbee_channel,
            )

        self.loop: asyncio.AbstractEventLoop | None = None
        self._op_lock: asyncio.Lock | None = None
        self._pause_req: asyncio.Event | None = None
        self._scan_paused: asyncio.Event | None = None
        self._resume_ok: asyncio.Event | None = None
        self._effects_mgr_task: asyncio.Task | None = None
        self._effects_dirty: asyncio.Event | None = None

        self.ble_packets = 0
        self.last_hub_ok_ts = time.time()
        self.hub_isolated_cutoff_sec = float(os.environ.get("BT_HUB_ISOLATED_CUTOFF_SEC", "180.0"))
        self.active_effects: dict[str, dict[str, Any]] = {}
        self._effect_clients: dict[str, BleakClient] = {}
        self._batch_lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}

    def _public_effects(self) -> dict[str, dict[str, Any]]:
        out = {
            mac: {k: v for k, v in info.items() if not k.startswith("_")}
            for mac, info in self.active_effects.items()
        }
        if self.zigbee is not None:
            out.update(self.zigbee.public_effects())
        return out

    def _save_effects(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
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
            self.effects_path.write_text(json.dumps(persisted, indent=2))
        except Exception as e:
            log.warning("Could not persist effects: %s", e)

    def _load_effects(self) -> None:
        if not self.effects_path.is_file():
            return
        try:
            saved = json.loads(self.effects_path.read_text())
            for mac, cfg in saved.items():
                eff_id = str(cfg.get("effect") or "").strip().lower()
                if eff_id in SCENES and eff_id != "sleep_fade":
                    log.info("Auto-resuming '%s' scene on %s", eff_id, mac)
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
            log.warning("Could not load persisted effects: %s", e)

    def _has_active_effect(self) -> bool:
        """True only when a persistent (fast) BLE scene holds a live link and requires pausing continuous scan."""
        return any(not _is_burst_effect(cfg) for cfg in self.active_effects.values())

    async def _pause_scan_briefly(self) -> None:
        assert self._pause_req is not None and self._scan_paused is not None and self._resume_ok is not None
        self._resume_ok.clear()
        self._pause_req.set()
        try:
            await asyncio.wait_for(self._scan_paused.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(0.35)

    def _resume_scan(self) -> None:
        assert self._pause_req is not None and self._resume_ok is not None
        if self._has_active_effect():
            return
        self._pause_req.clear()
        self._resume_ok.set()

    async def _effects_manager_loop(self) -> None:
        clients = self._effect_clients
        last_discover_ts = 0.0

        async def _close_client(m: str, force_reset: bool = False) -> None:
            cl = clients.pop(m, None)
            await _safe_disconnect(cl)
            if force_reset:
                await _bluez_force_reset(m, self.adapter, remove=False)
            if m in self.active_effects and not _is_burst_effect(self.active_effects.get(m)):
                self.active_effects[m]["connected"] = False

        async def _run_burst_step(m: str, cfg: dict[str, Any]) -> None:
            """Connect-on-demand tick for slow scenes (e.g. circadian, sleep_fade): write step & disconnect immediately."""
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
            # Skip redundant BLE connects when target state is identical and recently refreshed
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
                cfg["node"] = self.node
                cfg["last_step_ts"] = now_ts
                cfg["_next_step_ts"] = (int(now_ts / iv) + 1) * iv
                return

            assert self._op_lock is not None
            async with self._op_lock:
                if m not in self.active_effects or self.active_effects[m] is not cfg:
                    return
                await self._pause_scan_briefly()
                cl: BleakClient | None = None
                try:
                    cl = await _connect_with_retry(m, self.adapter, timeout=10.0, attempts=2)
                    await asyncio.sleep(0.35)
                    if step.get("done"):
                        await _gatt_write(cl, SILABS_LIGHT_STATE_UUID, fancylink_power(False), response=True)
                        self.active_effects.pop(m, None)
                        self._save_effects()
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
                    cfg["current_color"] = step["label"]
                    cfg["current_hex"] = step["hex"]
                    cfg["current_brightness"] = target_bri
                    cfg["steps"] = cfg.get("steps", 0) + 1
                    cfg["last_step_ts"] = done_ts
                    cfg["last_error"] = ""
                    cfg["node"] = self.node
                    cfg["_consec_err"] = 0
                    cfg["_last_sent_key"] = step_key
                    cfg["_last_write_ts"] = done_ts
                    cfg["_next_step_ts"] = (int(done_ts / iv) + 1) * iv
                    log.info("Burst scene '%s' synced %s (%s, %d%%) on %s", cfg["effect"], m, step["label"], target_bri, self.node)
                except Exception as e:
                    err_s = repr(e) if not str(e) else str(e)
                    consec = int(cfg.get("_consec_err", 0)) + 1
                    cfg["_consec_err"] = consec
                    cfg["connected"] = False
                    cfg["last_error"] = err_s
                    cfg["_next_step_ts"] = time.time() + min(60.0, 12.0 * consec)
                    log.warning("Burst scene '%s' error (%d) on %s: %s", cfg.get("effect"), consec, m, err_s)
                    await _bluez_force_reset(m, self.adapter, remove=(consec >= 2))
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

                for m in list(clients.keys()):
                    cfg_m = self.active_effects.get(m)
                    if not cfg_m or _is_burst_effect(cfg_m) or not clients[m].is_connected:
                        await _close_client(m)

                dirty = bool(self._effects_dirty and self._effects_dirty.is_set())
                if dirty and self._effects_dirty:
                    self._effects_dirty.clear()

                now = time.time()
                hub_isolated = bool(
                    self.hub_url
                    and self.hub_isolated_cutoff_sec > 0
                    and (now - self.last_hub_ok_ts) > self.hub_isolated_cutoff_sec
                )
                if hub_isolated:
                    # Pause active BLE writes while cut off from bt-radar hub >3m so an isolated
                    # satellite cannot fight manual OFF/scene changes issued on healthy mesh nodes!
                    for m in list(clients.keys()):
                        await _close_client(m)
                    self._resume_scan()
                    await asyncio.sleep(2.0)
                    continue

                # 1. Handle connect-on-demand burst scenes (e.g. circadian, sleep_fade)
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
                need_discover = bool(unconnected) and (dirty or (not clients and (now - last_discover_ts) >= 8.0))

                if need_discover:
                    assert self._op_lock is not None
                    async with self._op_lock:
                        await self._pause_scan_briefly()
                        found: dict[str, Any] = {}
                        try:
                            if len(unconnected) == 1:
                                m0 = unconnected[0]
                                try:
                                    d0 = await BleakScanner.find_device_by_address(m0, timeout=6.0, bluez={"adapter": self.adapter})
                                except TypeError:
                                    d0 = await BleakScanner.find_device_by_address(m0, timeout=6.0, adapter=self.adapter)
                                if d0 is not None:
                                    found[d0.address.upper()] = d0
                            else:
                                devs = await _discover_devices(self.adapter, timeout=6.0)
                                for d in devs:
                                    found[d.address.upper()] = d
                        except Exception as e:
                            log.warning("Effects discovery error on %s: %s", self.adapter, e)
                        last_discover_ts = time.time()
                        await asyncio.sleep(0.5)

                        for m in unconnected:
                            if m not in self.active_effects or _is_burst_effect(self.active_effects.get(m)):
                                continue
                            dev = found.get(m)
                            if dev is None:
                                self.active_effects[m]["connected"] = False
                                self.active_effects[m]["current_color"] = "Not in BLE range"
                                self.active_effects[m]["last_error"] = f"Not advertising in BLE range ({m})"
                                continue
                            cl: BleakClient | None = None
                            try:
                                cfg_init = self.active_effects[m]
                                init_step = compute_scene_step(cfg_init["effect"], time.time(), cfg_init.get("started_ts", time.time()), cfg_init)
                                is_initial = int(cfg_init.get("steps") or 0) == 0
                                cl = _make_bleak_client(dev, self.adapter, timeout=12.0)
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
                                log.info("Scene '%s' %s to %s on %s (%s)", cfg_init["effect"], "connected" if is_initial else "reconnected seamlessly", m, self.adapter, self.node)
                            except Exception as e:
                                err_s = repr(e) if not str(e) else str(e)
                                log.warning("Scene connect failed on %s: %s", m, err_s)
                                self.active_effects[m]["connected"] = False
                                self.active_effects[m]["last_error"] = err_s
                                await _safe_disconnect(cl)
                                await _bluez_force_reset(m, self.adapter, remove=True)
                                await asyncio.sleep(0.5)

                if not clients:
                    slept = 0.0
                    while slept < 1.0:
                        if not self.active_effects or (self._effects_dirty and self._effects_dirty.is_set()):
                            break
                        await asyncio.sleep(0.25)
                        slept += 0.25
                    continue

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
                            self._save_effects()
                            log.info("Scene '%s' completed on %s (light powered off)", cfg["effect"], m)
                            continue
                        target_bri = int(step.get("brightness", 100))
                        prev_bri = cfg.get("_last_bri")
                        # Avoid tiny <=2% brightness micro-writes on fast scenes so Silabs PWM queue doesn't throw UNLIKELY_ERROR (0x0e)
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
                        cfg["current_color"] = step["label"]
                        cfg["current_hex"] = step["hex"]
                        cfg["current_brightness"] = target_bri
                        cfg["steps"] = cfg.get("steps", 0) + 1
                        cfg["last_step_ts"] = time.time()
                        cfg["last_error"] = ""
                        cfg["node"] = self.node
                        cfg["_consec_err"] = 0
                    except Exception as e:
                        err_s = repr(e) if not str(e) else str(e)
                        consec = int(cfg.get("_consec_err", 0)) + 1
                        cfg["_consec_err"] = consec
                        cfg["last_error"] = err_s
                        log.warning("Scene '%s' step error (%d) on %s: %s", cfg.get("effect"), consec, m, err_s)
                        if not cl.is_connected or consec >= 2 or isinstance(e, asyncio.TimeoutError):
                            await _close_client(m, force_reset=True)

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
            "node": self.node,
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
            self._save_effects()
        pub = {k: v for k, v in eff_obj.items() if not k.startswith("_")}
        return {"ok": True, "action": "silabs_light_scene_start", "scene": sc["id"], "node": self.node, "effect": pub}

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
            return {"ok": False, "error": "Satellite loop not initialized"}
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
            return {"ok": False, "error": "Satellite loop not initialized"}
        async def _stop():
            was_active = self.active_effects.pop(mac, None)
            self._save_effects()
            if self._effects_dirty is not None:
                self._effects_dirty.set()
            assert self._op_lock is not None
            async with self._op_lock:
                cl = self._effect_clients.pop(mac, None)
                if cl is not None:
                    await _safe_disconnect(cl)
                    await _bluez_force_reset(mac, self.adapter, remove=False)
                    await asyncio.sleep(0.8)
                elif was_active is not None:
                    await _bluez_force_reset(mac, self.adapter, remove=False)
                    await asyncio.sleep(0.4)
            self._resume_scan()
            return {"ok": True, "action": "silabs_light_scene_stop", "node": self.node, "mac": mac}
        return asyncio.run_coroutine_threadsafe(_stop(), self.loop).result(timeout=20.0)

    def run_exclusive(self, coro, timeout: float = 35.0) -> Any:
        if not self.loop:
            raise RuntimeError("Satellite loop not initialized")
        async def _wrapped():
            assert self._op_lock is not None
            async with self._op_lock:
                await self._pause_scan_briefly()
                try:
                    return await coro
                finally:
                    self._resume_scan()
        return asyncio.run_coroutine_threadsafe(_wrapped(), self.loop).result(timeout=timeout)

    def probe(self, mac: str) -> dict[str, Any]:
        mac = mac.upper()
        async def _run():
            gatt_res: dict[str, Any] = {"services": []}
            writable_count = 0
            detected_profile = ""
            client = await _connect_with_retry(mac, self.adapter, timeout=10.0, attempts=2)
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
            out: dict[str, Any] = {
                "ok": True,
                "ts": time.time(),
                "transport": "BLE",
                "node": self.node,
                "gatt": gatt_res,
                "writable_count": writable_count,
            }
            if detected_profile:
                out["detected_profile"] = detected_profile
            for k in ("device_name", "manufacturer", "model", "firmware", "hardware", "serial", "battery_pct"):
                if k in gatt_res:
                    out[k] = gatt_res[k]
            return out

        try:
            return self.run_exclusive(_run(), timeout=30.0)
        except Exception as e:
            return {"ok": False, "ts": time.time(), "transport": "BLE", "node": self.node, "gatt_error": repr(e) if not str(e) else str(e)}

    def command(self, mac: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
        mac = mac.upper()
        if self.zigbee is not None and self.zigbee.owns_mac(mac):
            return self.zigbee.command(mac, action, params)
        if action in ("silabs_light_xmas_start", "silabs_light_scene_start"):
            scene = "xmas" if action == "silabs_light_xmas_start" else str(params.get("scene") or params.get("effect") or "xmas")
            return self.start_scene(
                mac,
                scene=scene,
                interval=float(params["interval"]) if params.get("interval") is not None else None,
                transition=int(params["transition"]) if params.get("transition") is not None else None,
                phase=int(params.get("phase", 0)),
                duration_min=float(params["duration_min"]) if params.get("duration_min") is not None else None,
            )
        if action in ("silabs_light_xmas_stop", "silabs_light_scene_stop"):
            return self.stop_effect(mac)
        if mac in self.active_effects and action.startswith("silabs_light_"):
            self.stop_effect(mac)

        async def _run():
            client = await _connect_with_retry(mac, self.adapter, timeout=10.0, attempts=2)
            try:
                if action in ("switchbot_press", "switchbot_on", "switchbot_off"):
                    cmd_map = {
                        "switchbot_press": bytes([0x57, 0x01, 0x00]),
                        "switchbot_on": bytes([0x57, 0x01, 0x01]),
                        "switchbot_off": bytes([0x57, 0x01, 0x02]),
                    }
                    data = cmd_map[action]
                    await client.write_gatt_char(SWITCHBOT_WRITE_UUID, data, response=False)
                    return {"ok": True, "node": self.node, "action": action, "uuid": SWITCHBOT_WRITE_UUID, "sent_hex": data.hex()}
                if action in ("hatch_read", "hatch_on", "hatch_off", "hatch_color", "hatch_sound", "hatch_volume"):
                    if action == "hatch_read":
                        raw = bytes(await client.read_gatt_char(HATCH_FEEDBACK_UUID))
                        return {"ok": True, "node": self.node, "action": action, "state": _decode_hatch_feedback(raw)}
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
                        hx = str(params.get("color", "#ff9944")).lstrip("#")
                        bri_pct = max(0, min(100, int(params.get("brightness", 50))))
                        pkt = b"SC" + bytes([int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), round(bri_pct * 255 / 100)])
                    await client.write_gatt_char(HATCH_WRITE_UUID, pkt, response=True)
                    return {"ok": True, "node": self.node, "action": action, "uuid": HATCH_WRITE_UUID, "sent_hex": pkt.hex()}
                if action in ("govee_on", "govee_off", "govee_brightness", "govee_color"):
                    if action == "govee_on":
                        pkt = _govee_packet(0x01, bytes([0x01]))
                    elif action == "govee_off":
                        pkt = _govee_packet(0x01, bytes([0x00]))
                    elif action == "govee_brightness":
                        pct = max(0, min(100, int(params.get("brightness", 100))))
                        pkt = _govee_packet(0x04, bytes([round(pct * 255 / 100)]))
                    else:
                        hx = str(params.get("color", "#ffffff")).lstrip("#")
                        pkt = _govee_packet(0x05, bytes([0x02, int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)]))
                    await client.write_gatt_char(GOVEE_WRITE_UUID, pkt, response=False)
                    return {"ok": True, "node": self.node, "action": action, "uuid": GOVEE_WRITE_UUID, "sent_hex": pkt.hex()}
                if action in ("silabs_light_on", "silabs_light_off", "silabs_light_read", "silabs_light_brightness", "silabs_light_color", "silabs_light_temp", "silabs_light_warm_white", "silabs_light_flash"):
                    if action == "silabs_light_read":
                        raw = await _gatt_read(client, SILABS_LIGHT_STATE_UUID)
                        return {
                            "ok": True,
                            "node": self.node,
                            "action": action,
                            "uuid": SILABS_LIGHT_STATE_UUID,
                            "value": _format_gatt_value(raw),
                            "state": decode_fancylink_state(raw),
                        }
                    if action == "silabs_light_flash":
                        hx, (fx, fy) = resolve_notify_color(params.get("color", "cyan"))
                        count = max(1, min(5, int(params.get("count", 2))))
                        bri = max(20, min(100, int(params.get("brightness", 100))))
                        orig_state: dict[str, Any] = {}
                        try:
                            orig_raw = await _gatt_read(client, SILABS_LIGHT_STATE_UUID)
                            orig_state = decode_fancylink_state(orig_raw)
                        except Exception:
                            pass
                        await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_power(True), response=True)
                        await asyncio.sleep(0.12)
                        await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_color_xy(fx, fy, trans=1), response=True)
                        for idx in range(count):
                            await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_brightness(bri, trans=1), response=True)
                            await asyncio.sleep(0.28)
                            await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_brightness(15, trans=1), response=True)
                            await asyncio.sleep(0.22 if idx + 1 < count else 0.15)
                        # Restore previous bulb state cleanly unless caller is resuming a scene
                        if orig_state and params.get("restore", True):
                            if orig_state.get("power") == "off":
                                await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_power(False), response=True)
                            else:
                                orig_bri = max(1, int(orig_state.get("brightness_pct", 100)))
                                await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_brightness(orig_bri, trans=2), response=True)
                                await asyncio.sleep(0.15)
                                if orig_state.get("mode") == "ct" and orig_state.get("kelvin"):
                                    await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_temp(int(orig_state["kelvin"]), trans=3), response=True)
                                elif orig_state.get("cie_x") or orig_state.get("cie_y"):
                                    await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_color_xy(int(orig_state["cie_x"]), int(orig_state["cie_y"]), trans=3), response=True)
                        return {"ok": True, "node": self.node, "action": action, "color": hx, "count": count, "restored": bool(orig_state and params.get("restore", True))}
                    if action == "silabs_light_warm_white":
                        kelvin = int(params.get("kelvin", 2700))
                        bri = int(params.get("brightness", 100))
                        trans = int(params.get("transition", 4))
                        await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_power(True), response=True)
                        await asyncio.sleep(0.25)
                        await _gatt_write(client, SILABS_LIGHT_STATE_UUID, fancylink_brightness(bri, trans=2), response=True)
                        await asyncio.sleep(0.3)
                        pkt = fancylink_temp(kelvin, trans=trans)
                        await _gatt_write(client, SILABS_LIGHT_STATE_UUID, pkt, response=True)
                        return {"ok": True, "node": self.node, "action": action, "kelvin": kelvin, "brightness": bri, "uuid": SILABS_LIGHT_STATE_UUID, "sent_hex": pkt.hex()}
                    if action == "silabs_light_on":
                        pkt = fancylink_power(True)
                    elif action == "silabs_light_off":
                        pkt = fancylink_power(False)
                    elif action == "silabs_light_brightness":
                        pkt = fancylink_brightness(int(params.get("brightness", 100)), trans=int(params.get("transition", 4)))
                    elif action == "silabs_light_temp":
                        pkt = fancylink_temp(int(params.get("kelvin", 2700)), trans=int(params.get("transition", 4)))
                    else:
                        xu, yu = hex_to_cie_xy_u16(str(params.get("color", "#ffd4a3")))
                        pkt = fancylink_color_xy(xu, yu, trans=int(params.get("transition", 4)))
                    await _gatt_write(client, SILABS_LIGHT_STATE_UUID, pkt, response=True)
                    return {"ok": True, "node": self.node, "action": action, "uuid": SILABS_LIGHT_STATE_UUID, "sent_hex": pkt.hex()}
                if action in ("alert_high", "alert_mild", "alert_off"):
                    lvl = {"alert_off": 0, "alert_mild": 1, "alert_high": 2}[action]
                    data = bytes([lvl])
                    await client.write_gatt_char(IMMEDIATE_ALERT_UUID, data, response=False)
                    return {"ok": True, "node": self.node, "action": action, "uuid": IMMEDIATE_ALERT_UUID, "sent_hex": data.hex()}
                if action.startswith("powerview_"):
                    res = await execute_powerview_gatt(client, action, params)
                    res["node"] = self.node
                    return res
                return {"ok": False, "node": self.node, "error": f"Unknown action: {action}"}
            finally:
                await _safe_disconnect(client)

        try:
            return self.run_exclusive(_run(), timeout=25.0)
        except Exception as e:
            return {"ok": False, "node": self.node, "action": action, "error": repr(e) if not str(e) else str(e)}

    def gatt_read(self, mac: str, uuid: str) -> dict[str, Any]:
        mac = mac.upper()
        async def _run():
            client = await _connect_with_retry(mac, self.adapter, timeout=10.0, attempts=2)
            try:
                raw = bytes(await client.read_gatt_char(uuid))
                return {"ok": True, "node": self.node, "mac": mac, "uuid": uuid, "value": _format_gatt_value(raw)}
            finally:
                await _safe_disconnect(client)
        try:
            return self.run_exclusive(_run(), timeout=25.0)
        except Exception as e:
            return {"ok": False, "node": self.node, "mac": mac, "uuid": uuid, "error": repr(e) if not str(e) else str(e)}

    def gatt_write(self, mac: str, uuid: str, hex_str: str, response: bool = False) -> dict[str, Any]:
        mac = mac.upper()
        try:
            data = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", hex_str))
            if not data:
                return {"ok": False, "error": "Empty hex payload"}
        except ValueError as e:
            return {"ok": False, "error": f"Invalid hex: {e}"}
        async def _run():
            client = await _connect_with_retry(mac, self.adapter, timeout=10.0, attempts=2)
            try:
                await client.write_gatt_char(uuid, data, response=response)
                return {"ok": True, "node": self.node, "mac": mac, "uuid": uuid, "sent_hex": data.hex(), "response": response}
            finally:
                await _safe_disconnect(client)
        try:
            return self.run_exclusive(_run(), timeout=25.0)
        except Exception as e:
            return {"ok": False, "node": self.node, "mac": mac, "uuid": uuid, "error": repr(e) if not str(e) else str(e)}

    def shipper_thread(self) -> None:
        """Ships batched BLE advertisements + heartbeat to the central bt-radar hub every 3s."""
        ingest_url = f"{self.hub_url}/api/ingest"
        last_err_ts = 0.0
        while True:
            time.sleep(3.0)
            with self._batch_lock:
                batch = list(self._pending.values())
                self._pending.clear()
            payload = {
                "node": self.node,
                "location": self.location,
                "api_url": self.api_url,
                "adapter": self.adapter,
                "ble_packets": self.ble_packets,
                "scanning": (self.adapter.lower() not in ("", "none")) and (not self._has_active_effect()),
                "active_effects": self._public_effects(),
                "sightings": batch,
                "ts": time.time(),
            }
            if self.zigbee is not None:
                payload["zigbee"] = self.zigbee.status_snapshot()
                payload["zigbee_devices"] = self.zigbee.export_devices()
            try:
                req = urllib.request.Request(
                    ingest_url,
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    raw_resp = resp.read()
                self.last_hub_ok_ts = time.time()
                try:
                    hub_ack = json.loads(raw_resp.decode() or "{}")
                except Exception:
                    hub_ack = {}
                for cmac in hub_ack.get("cancel_effects") or []:
                    cm = str(cmac).upper()
                    if cm in self.active_effects:
                        log.info("Hub revoked stale scene on %s; stopping local effect", cm)
                        try:
                            self.stop_effect(cm)
                        except Exception as se:
                            log.warning("Failed stopping hub-revoked scene on %s: %s", cm, se)
            except Exception as e:
                now = time.time()
                if now - last_err_ts > 30.0:
                    log.warning("Hub ingest error (%s): %s", ingest_url, e)
                    last_err_ts = now

    async def run_forever(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._op_lock = asyncio.Lock()
        self._pause_req = asyncio.Event()
        self._scan_paused = asyncio.Event()
        self._resume_ok = asyncio.Event()
        self._resume_ok.set()
        self._load_effects()
        if self.zigbee is not None:
            asyncio.create_task(self.zigbee.start())

        if self.adapter.lower() in ("", "none"):
            log.info("Starting Zigbee-only satellite '%s' (%s) -> hub %s", self.node, self.location, self.hub_url)
            while True:
                await asyncio.sleep(60)

        def callback(device, adv) -> None:
            self.ble_packets += 1
            props = (device.details or {}).get("props", {}) if isinstance(device.details, dict) else {}
            local_name = adv.local_name or (
                device.name if device.name and device.name.replace("-", ":").upper() != device.address.upper() else None
            )
            mdata = {str(k): bytes(v).hex() for k, v in (adv.manufacturer_data or {}).items()}
            sdata = {str(k): bytes(v).hex() for k, v in (adv.service_data or {}).items()}
            mac = device.address.upper()
            rec = {
                "mac": mac,
                "rssi": adv.rssi,
                "name": local_name,
                "addr_type_raw": props.get("AddressType"),
                "manufacturer_data": mdata,
                "service_data": sdata,
                "service_uuids": list(adv.service_uuids or []),
                "tx_power": adv.tx_power,
                "ts": time.time(),
            }
            with self._batch_lock:
                self._pending[mac] = rec

        log.info("Starting BLE satellite '%s' (%s) on %s (passive receive-only) -> hub %s", self.node, self.location, self.adapter, self.hub_url)
        scan_mode = os.environ.get("BT_SCAN_MODE", "passive").strip().lower()
        while True:
            while self._pause_req.is_set() or self._has_active_effect():
                self._scan_paused.set()
                await asyncio.sleep(0.5)
            await self._resume_ok.wait()
            if self._pause_req.is_set() or self._has_active_effect():
                self._scan_paused.set()
                continue
            self._scan_paused.clear()
            scanner = None
            try:
                scanner = _make_bleak_scanner(callback, self.adapter, scan_mode=scan_mode)
                await scanner.start()
                elapsed = 0.0
                while elapsed < 180.0:
                    if self._pause_req.is_set() or self._has_active_effect():
                        break
                    await asyncio.sleep(0.25)
                    elapsed += 0.25
            except Exception as e:
                err_s = str(e)
                log.warning("BLE scanner (%s) on %s error: %s", scan_mode, self.adapter, err_s)
                if scan_mode == "passive" and ("or_patterns" in err_s.lower() or "monitor" in err_s.lower() or "not supported" in err_s.lower() or "experimental" in err_s.lower()):
                    log.warning("Falling back to active BLE scan on %s (BlueZ passive monitor unavailable)", self.adapter)
                    scan_mode = "active"
                await asyncio.sleep(3.0)
            finally:
                if scanner is not None:
                    try:
                        await scanner.stop()
                    except Exception:
                        pass
                if self._pause_req.is_set() or self._has_active_effect():
                    self._scan_paused.set()


class DualStackHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    allow_reuse_address = True

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def make_handler(agent: SatelliteAgent):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, obj: Any, code: int = 200) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/health":
                resp = {
                    "ok": True,
                    "node": agent.node,
                    "location": agent.location,
                    "adapter": agent.adapter,
                    "ble_packets": agent.ble_packets,
                    "scanning": not agent._has_active_effect(),
                    "active_effects": agent._public_effects(),
                    "ts": time.time(),
                }
                if agent.zigbee is not None:
                    resp["zigbee"] = agent.zigbee.status_snapshot()
                self._send_json(resp)
                return
            if self.path == "/zigbee/status":
                if agent.zigbee is None:
                    self._send_json({"enabled": False, "online": False})
                else:
                    self._send_json(agent.zigbee.status_snapshot())
                return
            self._send_json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode() or "{}")
            except Exception:
                body = {}

            if path == "/zigbee/permit-join":
                if agent.zigbee is None:
                    self._send_json({"ok": False, "error": "Zigbee not enabled on this satellite"}, 400)
                else:
                    self._send_json(agent.zigbee.permit_join(int(body.get("seconds", 120))))
                return
            if path == "/zigbee/remove":
                if agent.zigbee is None:
                    self._send_json({"ok": False, "error": "Zigbee not enabled on this satellite"}, 400)
                else:
                    self._send_json(agent.zigbee.remove_device(str(body.get("ieee") or body.get("mac") or "")))
                return

            if path.startswith("/probe/"):
                mac = urllib.parse.unquote(path[len("/probe/"):]).strip("/")
                self._send_json(agent.probe(mac))
                return
            if path.startswith("/command/"):
                mac = urllib.parse.unquote(path[len("/command/"):]).strip("/")
                self._send_json(agent.command(mac, str(body.get("action", "")), body))
                return
            if path.startswith("/gatt/") and path.endswith("/read"):
                mac = urllib.parse.unquote(path[len("/gatt/") : -len("/read")]).strip("/")
                self._send_json(agent.gatt_read(mac, str(body.get("uuid", ""))))
                return
            if path.startswith("/gatt/") and path.endswith("/write"):
                mac = urllib.parse.unquote(path[len("/gatt/") : -len("/write")]).strip("/")
                self._send_json(agent.gatt_write(mac, str(body.get("uuid", "")), str(body.get("hex", "")), bool(body.get("response", False))))
                return
            self._send_json({"error": "not found"}, 404)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return Handler


def main() -> None:
    p = argparse.ArgumentParser(description="BLE satellite agent for bt.home.arpa")
    p.add_argument("--node", default=socket.gethostname().split(".")[0])
    p.add_argument("--location", default="Remote")
    p.add_argument("--adapter", default="hci0")
    p.add_argument("--hub", default="http://bt.home.arpa:8080")
    p.add_argument("--port", type=int, default=8081)
    p.add_argument("--api-url", default="")
    p.add_argument("--data-dir", default="/var/lib/bt-satellite")
    p.add_argument("--zigbee-port", default="")
    p.add_argument("--zigbee-channel", type=int, default=25)
    args = p.parse_args()

    api_url = args.api_url or f"http://{args.node}.home.arpa:{args.port}"
    agent = SatelliteAgent(
        node=args.node,
        location=args.location,
        adapter=args.adapter,
        hub_url=args.hub,
        api_url=api_url,
        data_dir=Path(args.data_dir),
        zigbee_port=args.zigbee_port,
        zigbee_channel=args.zigbee_channel,
    )

    threading.Thread(target=agent.shipper_thread, daemon=True).start()
    srv = DualStackHTTPServer(("::", args.port), make_handler(agent))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("Satellite control API listening on [::]:%d (advertised as %s)", args.port, api_url)
    asyncio.run(agent.run_forever())


if __name__ == "__main__":
    main()
