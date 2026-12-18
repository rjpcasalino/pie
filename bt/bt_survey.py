#!/usr/bin/env python3
"""bt-survey: CLI client for bt-radar on bt.home.arpa."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8080"


def fetch_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 20.0):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def fmt_age(ts: float) -> str:
    d = max(0, int(time.time() - ts))
    if d < 60:
        return f"{d}s"
    if d < 3600:
        return f"{d // 60}m"
    if d < 86400:
        return f"{d // 3600}h"
    return f"{d // 86400}d"


def summarize_detail(dev: dict) -> str:
    det = dev.get("details") or {}
    parts = []
    if dev.get("device_type"):
        parts.append(dev["device_type"])
    s = det.get("sensor")
    if isinstance(s, dict):
        if "temp_f" in s:
            parts.append(f"{s['temp_f']}F")
        if "humidity_pct" in s:
            parts.append(f"{s['humidity_pct']}%RH")
        if "battery_pct" in s:
            parts.append(f"Bat {s['battery_pct']}%")
    b = det.get("battery")
    if isinstance(b, dict):
        bp = []
        for k, lbl in (("left_pct", "L"), ("right_pct", "R"), ("case_pct", "Case")):
            if k in b:
                bp.append(f"{lbl}:{b[k]}%")
        if bp:
            parts.append(" ".join(bp))
    if det.get("tracker_state"):
        parts.append(det["tracker_state"])
    elif det.get("cod", {}).get("description"):
        parts.append(det["cod"]["description"])
    return " · ".join(parts)[:52]


def print_table(base_url: str, args: argparse.Namespace) -> None:
    stats = fetch_json(f"{base_url}/api/stats")
    params = {}
    if not args.all:
        params["active"] = "1"
    if args.trackers:
        params["category"] = "Tracker"
    elif args.sensors:
        params["category"] = "Sensor"
    if args.classic:
        params["transport"] = "Classic"
    if args.hide_rpa:
        params["hide_rpa"] = "1"
    qs = f"?{urllib.parse.urlencode(params)}" if params else ""
    devs = fetch_json(f"{base_url}/api/devices{qs}")

    if args.json:
        print(json.dumps({"stats": stats, "devices": devs}, indent=2))
        return

    adapters = ", ".join(
        f"{a['hci']}({a['role']}:{a['chip']})" for a in stats.get("adapters", [])
    )
    print(
        f"BT RADAR | Active(2m): {stats['active_2m']} | Total(24h): {stats['total_24h']} | "
        f"Classic: {stats['classic_total']} | Trackers: {stats['trackers_24h']} | Sensors: {stats['sensors_total']}"
    )
    print(f"Adapters: {adapters}")
    print("-" * 124)
    print(
        f"{'RSSI':>5}  {'PROX':<9} {'TR':<7} {'MAC':<17} {'ADDR':<12} {'CAT':<10} {'NAME / VENDOR':<24} {'DETAIL':<32} {'AGE':>4}"
    )
    print("-" * 124)
    for d in devs[: args.limit]:
        rssi = f"{d['rssi_last']}" if d.get("rssi_last") is not None else "--"
        name = d.get("label") or d.get("name") or d.get("vendor") or "(unnamed)"
        if d.get("label") and d.get("name") and d["label"] != d["name"]:
            name = f"{d['label']} ({d['name']})"
        print(
            f"{rssi:>5}  {d.get('proximity', ''):<9} {d.get('transport', ''):<7} "
            f"{d['mac']:<17} {d.get('addr_type', '')[:12]:<12} {d.get('category', '')[:10]:<10} "
            f"{name[:24]:<24} {summarize_detail(d)[:32]:<32} {fmt_age(d['last_seen']):>4}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="Survey surrounding Bluetooth devices via bt-radar")
    ap.add_argument("--url", default=DEFAULT_URL, help="bt-radar API base URL")
    ap.add_argument("--all", action="store_true", help="Include inactive devices (not just active <2m)")
    ap.add_argument("--trackers", action="store_true", help="Show only trackers / AirTags / Tiles")
    ap.add_argument("--classic", action="store_true", help="Show only Classic BR/EDR devices")
    ap.add_argument("--sensors", action="store_true", help="Show only environmental sensors")
    ap.add_argument("--hide-rpa", action="store_true", help="Hide unnamed rotating RPA MACs")
    ap.add_argument("--limit", type=int, default=60, help="Max rows to print")
    ap.add_argument("--watch", type=float, default=0, help="Refresh every N seconds")
    ap.add_argument("--json", action="store_true", help="Output raw JSON")
    ap.add_argument("--probe", metavar="MAC", help="Run active GATT/SDP deep probe on a MAC")
    ap.add_argument("--label", nargs=2, metavar=("MAC", "NAME"), help="Assign custom label to a MAC")
    args = ap.parse_args()

    try:
        if args.label:
            mac, label = args.label
            res = fetch_json(
                f"{args.url}/api/device/{urllib.parse.quote(mac)}/meta",
                method="POST",
                payload={"label": label, "pinned": True},
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.probe:
            res = fetch_json(
                f"{args.url}/api/probe/{urllib.parse.quote(args.probe)}",
                method="POST",
                payload={},
                timeout=30.0,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.watch > 0:
            while True:
                sys.stdout.write("\033[2J\033[H")
                print_table(args.url, args)
                time.sleep(args.watch)
        else:
            print_table(args.url, args)
        return 0
    except urllib.error.URLError as e:
        print(f"Error connecting to bt-radar at {args.url}: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
