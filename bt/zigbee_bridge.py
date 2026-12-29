#!/usr/bin/env python3
"""Native Zigbee 3.0 coordinator bridge (zigpy-znp) for bt-satellite / bt.home.arpa.

Replaces Home Assistant ZHA with a lightweight, zero-bloat asyncio coordinator
integrated directly into the homenet BT Radar mesh & curated scene engine.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from scenes import (
    cie_xy_u16_to_hex,
    compute_scene_step,
    get_scene,
    hex_to_cie_xy_u16,
    resolve_notify_color,
)

log = logging.getLogger("bt-zigbee")

CLUSTER_BASIC = 0x0000
CLUSTER_IDENTIFY = 0x0003
CLUSTER_ON_OFF = 0x0006
CLUSTER_LEVEL = 0x0008
CLUSTER_COLOR = 0x0300


def _norm_ieee(val: Any) -> str:
    return str(val or "").strip().upper()


def _find_light_endpoint(dev: Any) -> Any | None:
    """Return the primary non-ZDO endpoint exposing OnOff/Level/Color clusters."""
    best = None
    best_score = -1
    for ep_id, ep in (getattr(dev, "endpoints", None) or {}).items():
        if not ep_id:
            continue
        in_c = getattr(ep, "in_clusters", {}) or {}
        score = 0
        if CLUSTER_ON_OFF in in_c:
            score += 4
        if CLUSTER_LEVEL in in_c:
            score += 2
        if CLUSTER_COLOR in in_c:
            score += 2
        if score > best_score:
            best_score = score
            best = ep
    return best if best_score > 0 else None


def _device_capabilities(dev: Any) -> dict[str, Any]:
    ep = _find_light_endpoint(dev)
    in_c = (getattr(ep, "in_clusters", {}) or {}) if ep is not None else {}
    return {
        "endpoint_id": getattr(ep, "endpoint_id", None) if ep is not None else None,
        "has_on_off": CLUSTER_ON_OFF in in_c,
        "has_level": CLUSTER_LEVEL in in_c,
        "has_color": CLUSTER_COLOR in in_c,
        "has_identify": CLUSTER_IDENTIFY in in_c,
        "clusters": sorted(int(k) for k in in_c.keys()),
    }


def _color_capabilities(ep: Any) -> dict[str, bool]:
    """Detect whether the bulb's ColorControl cluster supports XY / CT."""
    color_c = ep.in_clusters.get(CLUSTER_COLOR) if ep is not None else None
    if color_c is None:
        return {"xy": False, "ct": False, "hs": False}
    try:
        raw_caps = color_c.get("color_capabilities")
        if raw_caps is not None:
            caps = int(raw_caps)
            return {
                "hs": bool(caps & 0x01),
                "xy": bool(caps & 0x08),
                "ct": bool(caps & 0x10),
            }
    except Exception:
        pass
    # Default optimistic if attribute hasn't been cached yet
    return {"xy": True, "ct": True, "hs": True}


class ZigbeeBridge:
    """Manages a local TI Z-Stack (SONOFF ZBDongle-P) Zigbee 3.0 coordinator."""

    def __init__(self, port: str, data_dir: Path, node: str, location: str, channel: int = 25):
        self.port = port
        self.data_dir = data_dir
        self.db_path = data_dir / "zigbee.db"
        self.effects_path = data_dir / "zigbee_effects.json"
        self.node = node
        self.location = location
        self.channel = channel

        self.app: Any = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.online: bool = False
        self.last_error: str = ""
        self.permit_join_until: float = 0.0
        self.recent_joins: list[dict[str, Any]] = []
        self._cmd_lock: asyncio.Lock | None = None
        self._scene_tasks: dict[str, asyncio.Task[Any]] = {}
        self.active_effects: dict[str, dict[str, Any]] = {}

    # --- zigpy ApplicationListener callbacks ---

    def device_joined(self, device: Any) -> None:
        ieee = _norm_ieee(device.ieee)
        log.info("Zigbee device joined: %s (nwk=0x%04x)", ieee, int(device.nwk))
        self.recent_joins.insert(0, {"ieee": ieee, "event": "joined", "ts": time.time()})
        self.recent_joins = self.recent_joins[:12]

    def device_initialized(self, device: Any) -> None:
        ieee = _norm_ieee(device.ieee)
        log.info(
            "Zigbee device initialized: %s (%s / %s)",
            ieee,
            getattr(device, "manufacturer", None),
            getattr(device, "model", None),
        )
        self.recent_joins.insert(
            0,
            {
                "ieee": ieee,
                "manufacturer": getattr(device, "manufacturer", None),
                "model": getattr(device, "model", None),
                "event": "initialized",
                "ts": time.time(),
            },
        )
        self.recent_joins = self.recent_joins[:12]

    def device_left(self, device: Any) -> None:
        ieee = _norm_ieee(device.ieee)
        log.info("Zigbee device left: %s", ieee)
        self._stop_scene_sync(ieee)

    def device_removed(self, device: Any) -> None:
        ieee = _norm_ieee(device.ieee)
        log.info("Zigbee device removed: %s", ieee)
        self._stop_scene_sync(ieee)

    # --- Lifecycle ---

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._cmd_lock = asyncio.Lock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if os.environ.get("BT_ZIGBEE_QUIRKS", "0") == "1":
            try:
                import zhaquirks  # type: ignore[import-not-found]
                zhaquirks.setup()
                log.info("Loaded zha-quirks device handlers")
            except Exception as e:
                log.warning("zha-quirks optional load skipped: %s", e)

        from zigpy.exceptions import FormationFailure, NetworkNotFormed  # type: ignore[import-not-found]
        from zigpy_znp.zigbee.application import ControllerApplication  # type: ignore[import-not-found]

        config = {
            "database_path": str(self.db_path),
            "device": {
                "path": self.port,
                "baudrate": 115200,
                "flow_control": None,
            },
            "network": {
                "channel": self.channel,
                "channels": [self.channel, 11, 20, 25],
                "tx_power": 20,
                "tx_power_maximum": 20,
            },
            "znp_config": {
                "tx_power": 20,
            },
            "ota": {
                "enabled": False,
            },
            "topology_scan_enabled": False,
        }

        while True:
            try:
                log.info("Starting Zigbee 3.0 coordinator on %s (db=%s, ch=%d)", self.port, self.db_path, self.channel)
                self.app = await ControllerApplication.new(config=config, auto_form=False, start_radio=False)
                await self.app.connect()
                try:
                    await self.app.start_network()
                    ni_cur = self.app.state.network_info
                    if len(self.app.devices) <= 1 and ni_cur.channel != self.channel:
                        log.info(
                            "Re-forming empty Zigbee network from ch=%s -> ch=%d at +20 dBm",
                            ni_cur.channel,
                            self.channel,
                        )
                        await self.app.form_network(fast=False)
                        await self.app.start_network()
                except NetworkNotFormed:
                    log.info("Zigbee network not formed yet — forming new network on channel %d", self.channel)
                    await self.app.form_network(fast=False)
                    await self.app.start_network()
                self.app.add_listener(self)
                self.online = True
                self.last_error = ""
                ni = self.app.state.network_info
                coord_ieee = _norm_ieee(self.app.state.node_info.ieee)
                log.info(
                    "Zigbee 3.0 coordinator ONLINE: ieee=%s ch=%s pan=0x%04x devices=%d",
                    coord_ieee,
                    ni.channel,
                    int(ni.pan_id),
                    max(0, len(self.app.devices) - 1),
                )
                self._load_and_resume_effects()
                return
            except Exception as e:
                self.online = False
                self.last_error = f"{type(e).__name__}: {e}"
                if self.app is not None:
                    try:
                        await self.app.shutdown()
                    except Exception:
                        pass
                    self.app = None
                log.warning("Zigbee coordinator startup failed (%s); retrying in 15s", self.last_error)
                await asyncio.sleep(15.0)

    def owns_mac(self, mac: str) -> bool:
        m = _norm_ieee(mac)
        if not m:
            return False
        if self.app is not None:
            for ieee in list(self.app.devices.keys()):
                if _norm_ieee(ieee) == m:
                    return True
        # 8-byte IEEE address (23 chars: XX:XX:XX:XX:XX:XX:XX:XX) is always Zigbee
        return len(m) == 23 and m.count(":") == 7

    def _get_device(self, ieee_str: str) -> Any | None:
        if not self.app:
            return None
        target = _norm_ieee(ieee_str)
        for ieee, dev in list(self.app.devices.items()):
            if _norm_ieee(ieee) == target:
                return dev
        return None

    # --- Status & device export for bt.home.arpa ---

    def status_snapshot(self) -> dict[str, Any]:
        now = time.time()
        rem = max(0, int(round(self.permit_join_until - now)))
        if not self.app or not self.online:
            return {
                "enabled": True,
                "online": False,
                "node": self.node,
                "location": self.location,
                "port": self.port,
                "permit_join_remaining": 0,
                "device_count": 0,
                "error": self.last_error or "initializing",
            }
        ni = self.app.state.network_info
        coord_ieee = _norm_ieee(self.app.state.node_info.ieee)
        paired = [d for ieee, d in list(self.app.devices.items()) if _norm_ieee(ieee) != coord_ieee]
        return {
            "enabled": True,
            "online": True,
            "node": self.node,
            "location": self.location,
            "port": self.port,
            "coordinator_ieee": coord_ieee,
            "channel": int(ni.channel) if ni.channel is not None else self.channel,
            "pan_id": f"0x{int(ni.pan_id):04X}" if ni.pan_id is not None else None,
            "permit_join_remaining": rem,
            "device_count": len(paired),
            "devices": self.export_devices(),
            "recent_joins": self.recent_joins[:6],
        }

    def export_devices(self) -> list[dict[str, Any]]:
        if not self.app or not self.online:
            return []
        coord_ieee = _norm_ieee(self.app.state.node_info.ieee)
        out: list[dict[str, Any]] = []
        for ieee, dev in list(self.app.devices.items()):
            ieee_s = _norm_ieee(ieee)
            if ieee_s == coord_ieee:
                continue
            caps = _device_capabilities(dev)
            mfr = getattr(dev, "manufacturer", None) or "Zigbee"
            model = getattr(dev, "model", None) or "Zigbee Device"
            ep = _find_light_endpoint(dev)
            ccaps = _color_capabilities(ep) if ep is not None else {"xy": False, "ct": False, "hs": False}
            lqi = getattr(dev, "lqi", None)
            rssi = getattr(dev, "rssi", None)
            if rssi is None and lqi is not None:
                # Approximate dBm from LQI (0..255 -> -95..-35 dBm) for radar UI display
                rssi = int(round(-95 + (max(0, min(255, int(lqi))) / 255.0) * 60))
            if rssi is None:
                rssi = -55

            is_light = caps["has_on_off"]
            profile = "silabs_light" if is_light else None
            name = f"{mfr} {model}".strip() if model and mfr.lower() not in model.lower() else (model or f"Zigbee {ieee_s[-5:]}")
            out.append(
                {
                    "mac": ieee_s,
                    "nwk": f"0x{int(dev.nwk):04X}",
                    "name": name,
                    "vendor": mfr,
                    "model": model,
                    "category": "Smart Home",
                    "device_type": "Zigbee Smart Light" if (caps["has_level"] or caps["has_color"]) else ("Zigbee Switch" if is_light else "Zigbee Device"),
                    "controllable_profile": profile,
                    "rssi": rssi,
                    "lqi": lqi,
                    "last_seen": getattr(dev, "last_seen", None) or time.time(),
                    "initialized": bool(getattr(dev, "is_initialized", False)),
                    "capabilities": {**caps, **ccaps},
                }
            )
        return out

    def public_effects(self) -> dict[str, dict[str, Any]]:
        return {
            mac: {k: v for k, v in cfg.items() if not k.startswith("_")}
            for mac, cfg in self.active_effects.items()
        }

    # --- Thread-safe sync entrypoints (called from HTTP server threads) ---

    def _run_coro(self, coro: Any, timeout: float = 25.0) -> Any:
        if not self.loop:
            return {"ok": False, "error": "Zigbee loop not running"}
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout)

    def permit_join(self, seconds: int = 120) -> dict[str, Any]:
        sec = max(0, min(254, int(seconds)))

        async def _go() -> dict[str, Any]:
            if not self.app or not self.online:
                return {"ok": False, "error": self.last_error or "Zigbee coordinator offline"}
            await self.app.permit(time_s=sec)
            self.permit_join_until = (time.time() + sec) if sec > 0 else 0.0
            log.info("Zigbee permit_join set to %ds", sec)
            return {"ok": True, "seconds": sec, "status": self.status_snapshot()}

        try:
            return self._run_coro(_go(), timeout=15.0)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def remove_device(self, ieee_str: str) -> dict[str, Any]:
        ieee_s = _norm_ieee(ieee_str)

        async def _go() -> dict[str, Any]:
            if not self.app or not self.online:
                return {"ok": False, "error": "Zigbee coordinator offline"}
            dev = self._get_device(ieee_s)
            if dev is None:
                return {"ok": False, "error": f"Zigbee device {ieee_s} not found"}
            self._stop_scene_sync(ieee_s)
            await self.app.remove(dev.ieee)
            return {"ok": True, "removed": ieee_s}

        try:
            return self._run_coro(_go(), timeout=20.0)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _save_effects(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            persisted = {
                ieee: {
                    "effect": info.get("effect"),
                    "interval": info.get("interval"),
                    "transition": info.get("transition"),
                    "phase": info.get("phase", 0),
                    **({"duration_min": info["duration_min"]} if info.get("duration_min") is not None else {}),
                }
                for ieee, info in self.active_effects.items()
                if info.get("effect") and info.get("effect") != "sleep_fade"
            }
            self.effects_path.write_text(json.dumps(persisted, indent=2))
        except Exception as e:
            log.warning("Could not save Zigbee effects: %s", e)

    def _load_and_resume_effects(self) -> None:
        if not self.effects_path.is_file():
            return
        try:
            saved = json.loads(self.effects_path.read_text())
            for ieee, cfg_in in saved.items():
                ieee_s = _norm_ieee(ieee)
                eff_id = str(cfg_in.get("effect") or "").strip().lower()
                if not eff_id or eff_id == "sleep_fade":
                    continue
                sc = get_scene(eff_id)
                cfg = {
                    "effect": sc["id"],
                    "scene": sc["id"],
                    "scene_name": sc["name"],
                    "emoji": sc["emoji"],
                    "node": self.node,
                    "connected": True,
                    "interval": max(1.5, float(cfg_in.get("interval") or sc.get("default_interval", 3.0))),
                    "transition": max(0, min(60, int(cfg_in.get("transition") if cfg_in.get("transition") is not None else sc.get("default_transition", 10)))),
                    "phase": int(cfg_in.get("phase", 0)),
                    "started_ts": time.time(),
                    "steps": 0,
                    "current_color": sc["name"],
                    "current_hex": sc["swatches"][0],
                    "current_brightness": 100,
                    "duration_min": cfg_in.get("duration_min"),
                }
                self.active_effects[ieee_s] = cfg
                self._scene_tasks[ieee_s] = asyncio.create_task(self._scene_runner(ieee_s, cfg))
                log.info("Auto-resumed Zigbee scene '%s' on %s", sc["id"], ieee_s)
        except Exception as e:
            log.warning("Could not resume Zigbee effects: %s", e)

    def _stop_scene_sync(self, ieee_s: str, persist: bool = True) -> None:
        task = self._scene_tasks.pop(ieee_s, None)
        if task and not task.done():
            task.cancel()
        removed = self.active_effects.pop(ieee_s, None)
        if persist and removed is not None:
            self._save_effects()

    async def _send_zcl_step(self, dev: Any, step: dict[str, Any]) -> None:
        ep = _find_light_endpoint(dev)
        if ep is None:
            return
        in_c = ep.in_clusters
        ccaps = _color_capabilities(ep)
        trans = max(0, min(65535, int(step.get("transition", 8))))
        if step.get("power") is False or step.get("done"):
            if CLUSTER_ON_OFF in in_c:
                await in_c[CLUSTER_ON_OFF].off()
            return
        if CLUSTER_ON_OFF in in_c:
            await in_c[CLUSTER_ON_OFF].on()
        if "brightness" in step and CLUSTER_LEVEL in in_c:
            lvl = max(1, min(254, round(max(1, min(100, int(step["brightness"]))) * 254 / 100)))
            await in_c[CLUSTER_LEVEL].move_to_level_with_on_off(level=lvl, transition_time=trans)
        if CLUSTER_COLOR in in_c:
            if step.get("mode") in ("ct", "temp") and step.get("kelvin") and ccaps.get("ct"):
                mired = max(153, min(500, round(1_000_000 / max(1800, min(6500, int(step["kelvin"]))))))
                await in_c[CLUSTER_COLOR].move_to_color_temp(color_temp_mireds=mired, transition_time=trans)
            elif step.get("hex") and ccaps.get("xy"):
                x_u16, y_u16 = hex_to_cie_xy_u16(step["hex"])
                await in_c[CLUSTER_COLOR].move_to_color(color_x=x_u16, color_y=y_u16, transition_time=trans)

    async def _scene_runner(self, ieee_s: str, cfg: dict[str, Any]) -> None:
        try:
            while ieee_s in self.active_effects:
                dev = self._get_device(ieee_s)
                if dev is None:
                    await asyncio.sleep(3.0)
                    continue
                now_ts = time.time()
                step = compute_scene_step(cfg["effect"], now_ts, cfg.get("started_ts", now_ts), cfg)
                try:
                    await self._send_zcl_step(dev, step)
                    cfg["steps"] = int(cfg.get("steps", 0)) + 1
                    cfg["connected"] = True
                    cfg["current_color"] = step.get("label") or step.get("hex") or ""
                    if step.get("hex"):
                        cfg["current_hex"] = step["hex"]
                    if step.get("brightness") is not None:
                        cfg["current_brightness"] = int(step["brightness"])
                    cfg["last_step_ts"] = now_ts
                    cfg["last_error"] = ""
                except Exception as e:
                    cfg["last_error"] = str(e)
                    log.debug("Zigbee scene step error on %s: %s", ieee_s, e)
                if step.get("done"):
                    break
                await asyncio.sleep(max(1.2, float(cfg.get("interval", 3.0))))
        except asyncio.CancelledError:
            pass
        finally:
            if self.active_effects.get(ieee_s) is cfg:
                self.active_effects.pop(ieee_s, None)
                self._save_effects()
            if self._scene_tasks.get(ieee_s) is asyncio.current_task():
                self._scene_tasks.pop(ieee_s, None)

    def command(self, mac: str, action: str, params: dict[str, Any]) -> dict[str, Any]:
        ieee_s = _norm_ieee(mac)

        async def _go() -> dict[str, Any]:
            if not self.app or not self.online:
                return {"ok": False, "node": self.node, "mac": ieee_s, "error": "Zigbee coordinator offline"}
            dev = self._get_device(ieee_s)
            if dev is None:
                return {"ok": False, "node": self.node, "mac": ieee_s, "error": f"Zigbee device {ieee_s} not paired"}
            ep = _find_light_endpoint(dev)
            if ep is None:
                return {"ok": False, "node": self.node, "mac": ieee_s, "error": "No controllable light/switch endpoint"}
            in_c = ep.in_clusters
            ccaps = _color_capabilities(ep)

            if action in ("silabs_light_scene_stop", "silabs_light_xmas_stop"):
                self._stop_scene_sync(ieee_s)
                return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}

            if action in ("silabs_light_scene_start", "silabs_light_xmas_start"):
                scene_id = "xmas" if action == "silabs_light_xmas_start" else str(params.get("scene") or params.get("effect") or "xmas")
                sc = get_scene(scene_id)
                self._stop_scene_sync(ieee_s)
                cfg = {
                    "effect": sc["id"],
                    "scene": sc["id"],
                    "scene_name": sc["name"],
                    "emoji": sc["emoji"],
                    "node": self.node,
                    "connected": True,
                    "interval": max(1.5, float(params.get("interval", sc.get("default_interval", 3.0)))),
                    "transition": max(0, min(60, int(params.get("transition", sc.get("default_transition", 10))))),
                    "phase": int(params.get("phase", 0)),
                    "started_ts": time.time(),
                    "steps": 0,
                    "current_color": sc["name"],
                    "current_hex": sc["swatches"][0],
                    "current_brightness": 100,
                    "duration_min": params.get("duration_min"),
                }
                self.active_effects[ieee_s] = cfg
                self._save_effects()
                self._scene_tasks[ieee_s] = asyncio.create_task(self._scene_runner(ieee_s, cfg))
                return {"ok": True, "node": self.node, "mac": ieee_s, "action": "silabs_light_scene_start", "scene": sc["id"], "effect": dict(cfg)}

            # Stop any active scene before direct manual control
            if action != "silabs_light_read":
                self._stop_scene_sync(ieee_s)

            assert self._cmd_lock is not None
            async with self._cmd_lock:
                if action == "silabs_light_read":
                    st: dict[str, Any] = {"transport": "Zigbee"}
                    if CLUSTER_ON_OFF in in_c:
                        try:
                            res, _ = await in_c[CLUSTER_ON_OFF].read_attributes(["on_off"])
                            if "on_off" in res:
                                st["power"] = "on" if bool(res["on_off"]) else "off"
                        except Exception:
                            pass
                    if CLUSTER_LEVEL in in_c:
                        try:
                            res, _ = await in_c[CLUSTER_LEVEL].read_attributes(["current_level"])
                            if "current_level" in res and res["current_level"] is not None:
                                st["brightness_pct"] = max(1, min(100, round(int(res["current_level"]) * 100 / 254)))
                        except Exception:
                            pass
                    if CLUSTER_COLOR in in_c:
                        try:
                            res, _ = await in_c[CLUSTER_COLOR].read_attributes(["color_mode", "color_temperature", "current_x", "current_y"])
                            if res.get("color_mode") == 2 and res.get("color_temperature"):
                                st["mode"] = "ct"
                                st["kelvin"] = round(1_000_000 / max(100, int(res["color_temperature"])))
                            elif res.get("current_x") is not None and res.get("current_y") is not None:
                                st["mode"] = "xy"
                                st["color_hex"] = cie_xy_u16_to_hex(int(res["current_x"]), int(res["current_y"]))
                        except Exception:
                            pass
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action, "state": st}

                if action in ("silabs_light_on", "on"):
                    await in_c[CLUSTER_ON_OFF].on()
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}

                if action in ("silabs_light_off", "off"):
                    await in_c[CLUSTER_ON_OFF].off()
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}

                if action == "toggle":
                    await in_c[CLUSTER_ON_OFF].toggle()
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}

                if action == "silabs_light_brightness":
                    pct = max(1, min(100, int(params.get("brightness", params.get("value", 100)))))
                    trans = max(0, min(60, int(params.get("transition", 4))))
                    if CLUSTER_LEVEL in in_c:
                        lvl = max(1, min(254, round(pct * 254 / 100)))
                        await in_c[CLUSTER_LEVEL].move_to_level_with_on_off(level=lvl, transition_time=trans)
                    else:
                        await in_c[CLUSTER_ON_OFF].on()
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action, "brightness": pct}

                if action == "silabs_light_temp":
                    kelvin = max(2000, min(6500, int(params.get("kelvin", params.get("value", 2700)))))
                    trans = max(0, min(60, int(params.get("transition", 4))))
                    await in_c[CLUSTER_ON_OFF].on()
                    if CLUSTER_COLOR in in_c and ccaps.get("ct"):
                        mired = max(153, min(500, round(1_000_000 / kelvin)))
                        await in_c[CLUSTER_COLOR].move_to_color_temp(color_temp_mireds=mired, transition_time=trans)
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action, "kelvin": kelvin}

                if action == "silabs_light_color":
                    hx = str(params.get("hex", params.get("color", "#ffd4a3")))
                    trans = max(0, min(60, int(params.get("transition", 6))))
                    await in_c[CLUSTER_ON_OFF].on()
                    if CLUSTER_COLOR in in_c and ccaps.get("xy"):
                        x_u16, y_u16 = hex_to_cie_xy_u16(hx)
                        await in_c[CLUSTER_COLOR].move_to_color(color_x=x_u16, color_y=y_u16, transition_time=trans)
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action, "hex": hx}

                if action == "silabs_light_warm_white":
                    kelvin = max(2000, min(6500, int(params.get("kelvin", 2700))))
                    pct = max(1, min(100, int(params.get("brightness", 100))))
                    await in_c[CLUSTER_ON_OFF].on()
                    if CLUSTER_LEVEL in in_c:
                        await in_c[CLUSTER_LEVEL].move_to_level_with_on_off(level=max(1, min(254, round(pct * 254 / 100))), transition_time=4)
                    if CLUSTER_COLOR in in_c and ccaps.get("ct"):
                        mired = max(153, min(500, round(1_000_000 / kelvin)))
                        await in_c[CLUSTER_COLOR].move_to_color_temp(color_temp_mireds=mired, transition_time=4)
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action, "kelvin": kelvin, "brightness": pct}

                if action in ("silabs_light_flash", "identify"):
                    if CLUSTER_IDENTIFY in in_c:
                        try:
                            await in_c[CLUSTER_IDENTIFY].identify(identify_time=3)
                            return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}
                        except Exception:
                            pass
                    # Fallback toggle pulse
                    hx = resolve_notify_color(str(params.get("color", "cyan")))
                    if CLUSTER_COLOR in in_c and ccaps.get("xy"):
                        x_u16, y_u16 = hex_to_cie_xy_u16(hx)
                        await in_c[CLUSTER_ON_OFF].on()
                        await in_c[CLUSTER_COLOR].move_to_color(color_x=x_u16, color_y=y_u16, transition_time=1)
                        await asyncio.sleep(0.8)
                        await in_c[CLUSTER_COLOR].move_to_color_temp(color_temp_mireds=370, transition_time=4)
                    else:
                        await in_c[CLUSTER_ON_OFF].toggle()
                        await asyncio.sleep(0.5)
                        await in_c[CLUSTER_ON_OFF].toggle()
                    return {"ok": True, "node": self.node, "mac": ieee_s, "action": action}

                return {"ok": False, "node": self.node, "mac": ieee_s, "error": f"Unsupported Zigbee action: {action}"}

        try:
            return self._run_coro(_go(), timeout=25.0)
        except Exception as e:
            return {"ok": False, "node": self.node, "mac": ieee_s, "error": str(e)}
