#!/usr/bin/env python3
"""CLI controller for homenet FancyLink smart lights via bt.home.arpa BT Radar mesh."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_HUB = os.environ.get("BT_RADAR_URL", "http://bt.home.arpa:8080").rstrip("/")
MAC_ALIASES = {
    "office": "DC:8E:95:83:27:BF",
    "floor2": "E0:79:8D:B5:05:91",
    "2nd": "E0:79:8D:B5:05:91",
    "upstairs": "E0:79:8D:B5:05:91",
}


def _req(hub: str, path: str, body: dict[str, Any] | None = None, timeout: float = 35.0) -> Any:
    url = f"{hub}{path}"
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def _resolve_mac(val: str | None) -> str | None:
    if not val:
        return None
    low = val.strip().lower()
    if low == "all":
        return "all"
    return MAC_ALIASES.get(low, val.strip().upper())


def cmd_status(hub: str, read_live: bool = False) -> int:
    devs = _req(hub, "/api/devices?controllable=1&limit=100")
    lights = [d for d in devs if d.get("controllable_profile") == "silabs_light"]
    if not lights:
        print("No FancyLink lights found on mesh.")
        return 1
    for d in lights:
        mac = d["mac"]
        name = d.get("label") or d.get("name") or "FancyLink Light"
        eff = d.get("active_effect") or {}
        node = eff.get("node") or d.get("best_node") or "bt"
        rssi = d.get("rssi_last")
        rssi_s = f"{rssi} dBm" if rssi is not None else "--"
        if eff:
            em = eff.get("emoji") or "✨"
            sname = eff.get("scene_name") or eff.get("scene") or eff.get("effect")
            state_s = f"{em} {sname} · {eff.get('current_color', 'Running')} (steps: {eff.get('steps', 0)})"
        else:
            state_s = "idle (Alexa-ready)"
        print(f"• {name} [{mac}] via {node} ({rssi_s}) — {state_s}")
        if read_live and not eff:
            res = _req(hub, f"/api/command/{urllib.parse.quote(mac)}", {"action": "silabs_light_read"})
            st = res.get("state") or {}
            if res.get("ok") and st:
                extra = f"{st['kelvin']}K" if st.get("mode") == "ct" and st.get("kelvin") else st.get("color_hex", "")
                print(f"    live bulb state: {(st.get('power') or '?').upper()} · {st.get('brightness_pct', '?')}% · {extra}")
            else:
                print(f"    live read failed: {res.get('error', 'unknown')}")
    return 0


def cmd_scenes(hub: str) -> int:
    data = _req(hub, "/api/scenes")
    scenes = data.get("scenes") or []
    cur_cat = None
    for s in scenes:
        cat = s.get("category_label") or s.get("category")
        if cat != cur_cat:
            if cur_cat is not None:
                print()
            print(f"=== {cat} ===")
            cur_cat = cat
        print(f"  {s['emoji']}  {s['id']:<13} {s['name']:<17} {s['description']}")
    return 0


def cmd_scene(hub: str, args: argparse.Namespace) -> int:
    mac = _resolve_mac(args.mac)
    if mac and mac != "all":
        body: dict[str, Any] = {
            "action": "silabs_light_scene_start",
            "scene": args.name,
            "phase": args.phase,
        }
        if args.interval is not None:
            body["interval"] = args.interval
        if args.transition is not None:
            body["transition"] = args.transition
        if args.duration is not None:
            body["duration_min"] = args.duration
        res = _req(hub, f"/api/command/{urllib.parse.quote(mac)}", body)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    body = {
        "scene": args.name,
        "sync_mode": "mirror" if args.mirror else "complementary",
    }
    if args.interval is not None:
        body["interval"] = args.interval
    if args.transition is not None:
        body["transition"] = args.transition
    if args.duration is not None:
        body["duration_min"] = args.duration
    res = _req(hub, "/api/scene/all", body)
    print(f"Scene '{res.get('scene')}' ({res.get('sync_mode')}): {res.get('ok_count')}/{res.get('total')} lights updated.")
    for r in res.get("results") or []:
        st = "OK" if r.get("ok") else f"ERR: {r.get('error')}"
        print(f"  - {r.get('label')} [{r.get('mac')}] via {r.get('routed_node', '?')}: {st}")
    return 0 if res.get("ok") else 1


def cmd_notify(hub: str, args: argparse.Namespace) -> int:
    body: dict[str, Any] = {
        "color": args.color,
        "count": args.count,
        "brightness": args.brightness,
    }
    mac = _resolve_mac(args.mac)
    if mac:
        body["mac"] = mac
    res = _req(hub, "/api/notify", body)
    print(f"Notify flash ({res.get('color')} x{res.get('count')}): {res.get('ok_count')}/{res.get('total')} ok.")
    for t in res.get("targets") or []:
        rem = f" (resumed {t['resumed_scene']})" if t.get("resumed_scene") else ""
        print(f"  - {t.get('mac')} via {t.get('routed_node', '?')}: {'OK' if t.get('ok') else t.get('error')}{rem}")
    return 0 if res.get("ok") else 1


def cmd_schedules(hub: str, args: argparse.Namespace) -> int:
    if args.sched_action in ("enable", "disable"):
        if not args.sched_id:
            print("Specify a schedule id (run `homenet-lights schedules` to list ids).", file=sys.stderr)
            return 2
        res = _req(hub, "/api/schedules", {"id": args.sched_id, "enabled": args.sched_action == "enable"})
        scheds = res.get("schedules") or []
    else:
        scheds = (_req(hub, "/api/schedules") or {}).get("schedules") or []
    for s in scheds:
        flag = "ON " if s.get("enabled") else "OFF"
        print(f"  [{flag}] {s['id']:<19} {s['time']}  {s['scene']:<12} ({s.get('sync_mode', 'complementary')}) — {s['name']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="homenet-lights", description="Control homenet FancyLink smart lights via BT Radar.")
    p.add_argument("--hub", default=DEFAULT_HUB, help=f"BT Radar hub URL (default: {DEFAULT_HUB})")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="Show FancyLink lights and active shows")
    p_st.add_argument("--read", action="store_true", help="Also connect to idle bulbs to read live hardware state")

    sub.add_parser("scenes", help="List available light shows & ambient scenes")

    p_sc = sub.add_parser("scene", help="Start a light show across all lights (or one MAC)")
    p_sc.add_argument("name", help="Scene name (e.g. cyberpunk, bladerunner, fireplace, aurora, zen, sleep_fade, xmas)")
    p_sc.add_argument("--mirror", action="store_true", help="Sync all lights to the exact same color (default: alternating)")
    p_sc.add_argument("--complementary", action="store_true", help="Alternate colors across lights (default)")
    p_sc.add_argument("--mac", default=None, help="Target one stick (office, floor2, or MAC) or 'all'")
    p_sc.add_argument("--phase", type=int, default=0, help="Phase offset when targeting one MAC")
    p_sc.add_argument("--interval", type=float, default=None, help="Override step interval in seconds")
    p_sc.add_argument("--transition", type=int, default=None, help="Override hardware transition in 0.1s units")
    p_sc.add_argument("--duration", type=float, default=None, help="Duration in minutes (for sleep_fade)")

    p_warm = sub.add_parser("warm", help="Set all lights to Warm White (releases BLE for Alexa)")
    p_warm.add_argument("--kelvin", type=int, default=2700)
    p_warm.add_argument("--brightness", type=int, default=100)

    sub.add_parser("off", help="Turn off all FancyLink lights")
    sub.add_parser("stop", help="Stop active shows and release BLE for Alexa")

    p_not = sub.add_parser("notify", help="Briefly flash a color alert and restore prior state/scene")
    p_not.add_argument("color", nargs="?", default="cyan", help="Color name (cyan, red, green, amber, magenta, ...) or #rrggbb")
    p_not.add_argument("--count", type=int, default=2, help="Number of flashes (1-5)")
    p_not.add_argument("--brightness", type=int, default=100)
    p_not.add_argument("--mac", default=None, help="Target stick: office (default), floor2, all, or MAC")

    p_sch = sub.add_parser("schedules", help="List or toggle daily light schedules")
    p_sch.add_argument("sched_action", nargs="?", default="list", choices=["list", "enable", "disable"])
    p_sch.add_argument("sched_id", nargs="?", default=None)

    args = p.parse_args()
    try:
        if args.cmd == "status":
            return cmd_status(args.hub, read_live=args.read)
        if args.cmd == "scenes":
            return cmd_scenes(args.hub)
        if args.cmd == "scene":
            return cmd_scene(args.hub, args)
        if args.cmd == "warm":
            res = _req(args.hub, "/api/scene/all", {"scene": "warm_white", "kelvin": args.kelvin, "brightness": args.brightness})
            print(f"Warm White ({args.kelvin}K, {args.brightness}%): {res.get('ok_count')}/{res.get('total')} lights updated.")
            return 0 if res.get("ok") else 1
        if args.cmd in ("off", "stop"):
            res = _req(args.hub, "/api/scene/all", {"scene": args.cmd})
            print(f"{args.cmd.upper()}: {res.get('ok_count')}/{res.get('total')} lights updated.")
            return 0 if res.get("ok") else 1
        if args.cmd == "notify":
            return cmd_notify(args.hub, args)
        if args.cmd == "schedules":
            return cmd_schedules(args.hub, args)
    except Exception as e:
        print(f"Error communicating with {args.hub}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
