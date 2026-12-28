#!/usr/bin/env python3
"""
Homenet Smart IPv6 Path Watchdog & ASUS Router IPV6_FAST_REJECT Manager.

Encourages IPv6 everywhere on LAN and healthy WAN paths, while automatically
detecting broken or severely degraded dual-stack WAN IPv6 endpoints over the
HE.net 6in4 tunnel (v6tun0) and fast-rejecting only their specific /128 IPv6
address(es) on 192.168.12.1 (icmp6-addr-unreachable) for instant (<1 ms) IPv4
failover. Quarantined entries carry a 24h TTL and auto-heal when IPv6 recovers.
"""

import argparse
import datetime
import ipaddress
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

STATE_DIR = os.environ.get("IPV6_WATCHDOG_STATE_DIR", "/var/lib/ipv6-watchdog")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
REJECTS_FILE = os.path.join(STATE_DIR, "active-rejects.txt")
ROUTER_SSH = os.environ.get("IPV6_WATCHDOG_ROUTER", "rjpc@192.168.12.1")

SSH_OPTS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=5",
    "-o", "StrictHostKeyChecking=accept-new",
]

CURL_FMT = "%{http_code}|%{size_download}|%{time_starttransfer}|%{time_total}|%{time_connect}|%{remote_ip}"

DEFAULT_TTL_HOURS = 24
BAD_STREAK_THRESHOLD = 2

# Permanently pinned broken IPv6 endpoints (never auto-removed unless explicitly allowed)
DEFAULT_PINNED = {
    "2606:c220:6000::1": {
        "host": "edge.cache.flakehub.com",
        "reason": "Broken HE.net 6in4 route (pinned)",
    },
}

# Seeded initial 24h quarantine (auto-retests after 24h once BBR is active)
INITIAL_SEED_QUARANTINE = {
    "2a01:4f9:4b:4084::1": {
        "host": "cache.thalheim.io",
        "reason": "Transatlantic 6in4 packet reordering (440 KB/s vs fast IPv4; 24h auto-heal)",
        "ttl_hours": 24,
    },
}

# Monitored dual-stack bulk/infrastructure mirrors
MONITORS = [
    {"host": "cache.nixos.org", "url": "https://cache.nixos.org/nix-cache-info", "range": None, "role": "NixOS Cache"},
    {"host": "cache.flakehub.com", "url": "https://cache.flakehub.com/nix-cache-info", "range": None, "role": "FlakeHub Cache"},
    {"host": "edge.cache.flakehub.com", "url": "https://edge.cache.flakehub.com/", "range": None, "role": "FlakeHub Edge"},
    {"host": "cache.numtide.com", "url": "https://cache.numtide.com/nix-cache-info", "range": None, "role": "Numtide Cache"},
    {"host": "cache.thalheim.io", "url": "https://cache.thalheim.io/nix-cache-info", "range": None, "role": "Thalheim Cache"},
    {"host": "nix-community.cachix.org", "url": "https://nix-community.cachix.org/nix-cache-info", "range": None, "role": "Nix Community"},
    {"host": "dl.google.com", "url": "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb", "range": "0-2097151", "role": "Google Bulk CDN"},
    {"host": "archive.ubuntu.com", "url": "https://archive.ubuntu.com/ubuntu/ls-lR.gz", "range": "0-2097151", "role": "Ubuntu Mirror"},
    {"host": "security.ubuntu.com", "url": "https://security.ubuntu.com/ubuntu/ls-lR.gz", "range": "0-2097151", "role": "Ubuntu Security"},
    {"host": "cdn.openbsd.org", "url": "https://cdn.openbsd.org/pub/OpenBSD/8.0/amd64/SHA256", "range": None, "role": "OpenBSD CDN"},
    {"host": "github.com", "url": "https://github.com/robots.txt", "range": None, "role": "GitHub"},
    {"host": "objects.githubusercontent.com", "url": "https://objects.githubusercontent.com/", "range": None, "role": "GitHub Releases"},
    {"host": "huggingface.co", "url": "https://huggingface.co/robots.txt", "range": None, "role": "HuggingFace"},
]


def now_ts():
    return int(time.time())


def fmt_ts(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def atomic_write(path, content, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def norm_v6(ip_str):
    addr = ipaddress.IPv6Address(ip_str.split("/")[0].strip())
    return str(addr)


def resolve_families(host):
    v4, v6 = [], []
    try:
        for res in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
            fam, _, _, _, sockaddr = res
            ip = sockaddr[0]
            if fam == socket.AF_INET and ip not in v4:
                v4.append(ip)
            elif fam == socket.AF_INET6:
                nv6 = norm_v6(ip)
                if nv6 not in v6:
                    v6.append(nv6)
    except Exception:
        pass
    return v4, v6


def curl_probe(url, family, byte_range=None, timeout=6):
    cmd = [
        "curl",
        "-4" if family == 4 else "-6",
        "-sS",
        "--connect-timeout", "3",
        "--max-time", str(timeout),
        "-o", "/dev/null",
        "-w", CURL_FMT,
    ]
    if byte_range:
        cmd.extend(["-r", byte_range])
    cmd.append(url)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2)
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": 0, "mbps": 0.0, "rtt_ms": 0.0, "bytes": 0, "ip": "", "err": "timeout"}

    parts = (res.stdout or "").strip().split("|")
    if len(parts) < 6:
        return {"ok": False, "code": 0, "mbps": 0.0, "rtt_ms": 0.0, "bytes": 0, "ip": "", "err": (res.stderr or "curl failed").strip()}

    try:
        code = int(parts[0])
        size_b = float(parts[1])
        ttfb = float(parts[2])
        tot = float(parts[3])
        conn = float(parts[4])
        remote_ip = parts[5].strip()
    except Exception:
        return {"ok": False, "code": 0, "mbps": 0.0, "rtt_ms": 0.0, "bytes": 0, "ip": "", "err": "parse error"}

    ok = (100 <= code < 500)
    mbps = 0.0
    if ok and size_b >= 131072:
        xfer_s = max(0.03, tot - ttfb) if tot > ttfb + 0.015 else max(0.03, tot)
        mbps = round(size_b * 8.0 / xfer_s / 1_000_000.0, 1)
    rtt_ms = round(conn * 1000.0, 1)
    return {
        "ok": ok,
        "code": code,
        "mbps": mbps,
        "rtt_ms": rtt_ms,
        "bytes": int(size_b),
        "ip": remote_ip,
        "err": "" if ok else ((res.stderr or f"http {code}").strip()),
    }


def evaluate_degradation(p4, p6, has_range):
    if not p4["ok"]:
        return False, "IPv4 unreachable (skipping quarantine)"
    if not p6["ok"]:
        return True, f"IPv6 failed ({p6['err'] or 'no response'}) while IPv4 OK ({p4['rtt_ms']} ms)"
    if has_range and p4["bytes"] >= 262144 and p4["mbps"] >= 40.0:
        if p6["mbps"] < 40.0 and p4["mbps"] >= p6["mbps"] * 3.0:
            return True, f"IPv6 crawl {p6['mbps']} Mbps vs IPv4 {p4['mbps']} Mbps"
    if p6["rtt_ms"] > 150.0 and p4["rtt_ms"] > 0 and p6["rtt_ms"] >= p4["rtt_ms"] * 2.5:
        return True, f"High IPv6 RTT {p6['rtt_ms']} ms vs IPv4 {p4['rtt_ms']} ms"
    return False, "IPv6 healthy"


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                data = json.load(f)
            data.setdefault("pinned", dict(DEFAULT_PINNED))
            data.setdefault("quarantined", {})
            data.setdefault("streaks", {})
            data.setdefault("mirrors", [])
            return data
        except Exception:
            pass

    now = now_ts()
    seeded_q = {}
    for ip, meta in INITIAL_SEED_QUARANTINE.items():
        seeded_q[norm_v6(ip)] = {
            "host": meta["host"],
            "reason": meta["reason"],
            "since": now,
            "expires_at": now + int(meta["ttl_hours"] * 3600),
            "v4_mbps": 0.0,
            "v6_mbps": 0.0,
            "v4_rtt_ms": 0.0,
            "v6_rtt_ms": 0.0,
        }
    return {
        "updated": fmt_ts(now),
        "pinned": dict(DEFAULT_PINNED),
        "quarantined": seeded_q,
        "streaks": {},
        "mirrors": [],
    }


def active_reject_ips(state):
    now = now_ts()
    ips = set()
    for ip in state.get("pinned", {}):
        try:
            ips.add(norm_v6(ip))
        except Exception:
            pass
    for ip, meta in state.get("quarantined", {}).items():
        if meta.get("expires_at", 0) > now:
            try:
                ips.add(norm_v6(ip))
            except Exception:
                pass
    return sorted(ips)


def save_state(state):
    state["updated"] = fmt_ts(now_ts())
    ips = active_reject_ips(state)
    state["active_reject_count"] = len(ips)
    atomic_write(STATE_FILE, json.dumps(state, indent=2) + "\n")
    atomic_write(REJECTS_FILE, "".join(f"{ip}\n" for ip in ips))
    return ips


def router_run(script):
    res = subprocess.run(
        ["ssh", *SSH_OPTS, ROUTER_SSH, script],
        capture_output=True, text=True, timeout=15,
    )
    return res.returncode, res.stdout, res.stderr


def sync_router(ips):
    desired_lines = "\n".join(ips)
    remote = f"""
set -e
# 1. HE.net 6in4 MSS clamping + ICMPv6 Packet-Too-Big
ip6tables -t mangle -C FORWARD -o v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400 2>/dev/null || \
  ip6tables -t mangle -I FORWARD 1 -o v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400
ip6tables -t mangle -C FORWARD -i v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400 2>/dev/null || \
  ip6tables -t mangle -I FORWARD 1 -i v6tun0 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1400
ip6tables -C FORWARD -p icmpv6 --icmpv6-type packet-too-big -j ACCEPT 2>/dev/null || \
  ip6tables -I FORWARD 1 -p icmpv6 --icmpv6-type packet-too-big -j ACCEPT

# 2. Dedicated IPV6_FAST_REJECT chain at FORWARD #1
ip6tables -N IPV6_FAST_REJECT 2>/dev/null || true
ip6tables -C FORWARD -j IPV6_FAST_REJECT 2>/dev/null || ip6tables -I FORWARD 1 -j IPV6_FAST_REJECT

# Clean up any legacy inline FORWARD reject rules now managed inside IPV6_FAST_REJECT
ip6tables -D FORWARD -d 2606:c220:6000::1 -j REJECT --reject-with icmp6-addr-unreachable 2>/dev/null || true
ip6tables -D FORWARD -d 2a01:4f9:4b:4084::1 -j REJECT --reject-with icmp6-addr-unreachable 2>/dev/null || true

# Atomic sync only if rule set differs (preserves live packet/byte counters)
DESIRED=$(printf '%s' '{desired_lines}' | sed '/^$/d' | sort)
CURRENT=$(ip6tables -S IPV6_FAST_REJECT 2>/dev/null | awk '$1=="-A" && $3=="-d" {{ sub(/\\/128$/, "", $4); print $4 }}' | sort)
if [ "$DESIRED" != "$CURRENT" ]; then
  ip6tables -F IPV6_FAST_REJECT
  for ip in $DESIRED; do
    ip6tables -A IPV6_FAST_REJECT -d "$ip/128" -j REJECT --reject-with icmp6-addr-unreachable
  done
  echo "SYNCED_UPDATED"
else
  echo "SYNCED_UNCHANGED"
fi

# 3. Preserve RA MTU 1460 & clean upstream DNS on router
NEED_DNSMASQ_RESTART=0
if [ -f /etc/dnsmasq.conf ] && grep -q "^ra-param=br0,10,600$" /etc/dnsmasq.conf; then
  sed -i "s/^ra-param=br0,10,600$/ra-param=br0,mtu:1460,10,600/" /etc/dnsmasq.conf
  NEED_DNSMASQ_RESTART=1
fi
if [ -f /tmp/resolv.dnsmasq ] && grep -qE "205\\.171\\.|2001:470:b:68e::80" /tmp/resolv.dnsmasq; then
  printf "server=1.1.1.1\\nserver=1.0.0.1\\nserver=2606:4700:4700::1111\\nserver=2606:4700:4700::1001\\n" > /tmp/resolv.dnsmasq
  NEED_DNSMASQ_RESTART=1
fi
if [ "$NEED_DNSMASQ_RESTART" = "1" ]; then
  killall dnsmasq 2>/dev/null || true
  sleep 1
  dnsmasq --log-async
fi
"""
    rc, out, err = router_run(remote)
    if rc != 0:
        raise RuntimeError(f"router sync failed (rc={rc}): {err.strip()}")
    return out.strip()


def temp_unblock_v6(ip):
    router_run(
        f"ip6tables -D IPV6_FAST_REJECT -d {ip}/128 -j REJECT --reject-with icmp6-addr-unreachable 2>/dev/null || true"
    )


def cmd_probe():
    state = load_state()
    now = now_ts()
    pinned = state["pinned"]
    quarantined = state["quarantined"]
    streaks = state["streaks"]

    # Identify any expired quarantines so we can temporarily unblock & re-test for auto-heal
    expired_ips = [ip for ip, meta in list(quarantined.items()) if meta.get("expires_at", 0) <= now]
    for ip in expired_ips:
        temp_unblock_v6(ip)

    mirror_results = []
    # Include any custom quarantined hosts not in MONITORS
    monitored_hosts = {m["host"] for m in MONITORS}
    extra_monitors = []
    for ip, meta in list(quarantined.items()):
        h = meta.get("host", "")
        if h and h not in monitored_hosts:
            monitored_hosts.add(h)
            extra_monitors.append({"host": h, "url": f"https://{h}/", "range": None, "role": "Custom"})

    for m in MONITORS + extra_monitors:
        host = m["host"]
        url = m["url"]
        byte_range = m.get("range")
        v4_ips, v6_ips = resolve_families(host)
        dual_stack = bool(v4_ips and v6_ips)

        row = {
            "host": host,
            "role": m.get("role", "Mirror"),
            "dual_stack": dual_stack,
            "v4_ips": v4_ips[:2],
            "v6_ips": v6_ips[:2],
            "status": "ipv4_only" if v4_ips and not v6_ips else ("ipv6_only" if v6_ips and not v4_ips else "unknown"),
            "reason": "",
            "v4_mbps": 0.0,
            "v6_mbps": 0.0,
            "v4_rtt_ms": 0.0,
            "v6_rtt_ms": 0.0,
            "expires_at": 0,
        }

        if not dual_stack:
            row["reason"] = "Single-stack (never quarantined)"
            mirror_results.append(row)
            continue

        pinned_hit = next((ip for ip in v6_ips if ip in pinned), None)
        if pinned_hit:
            p4 = curl_probe(url, 4, byte_range=byte_range)
            row.update({
                "status": "pinned",
                "reason": pinned[pinned_hit].get("reason", "Pinned IPv4 failover"),
                "v4_mbps": p4["mbps"],
                "v4_rtt_ms": p4["rtt_ms"],
            })
            mirror_results.append(row)
            continue

        active_q_hit = next((ip for ip in v6_ips if ip in quarantined and quarantined[ip].get("expires_at", 0) > now), None)
        if active_q_hit:
            qmeta = quarantined[active_q_hit]
            p4 = curl_probe(url, 4, byte_range=byte_range)
            row.update({
                "status": "quarantined",
                "reason": qmeta.get("reason", "IPv4 failover active"),
                "v4_mbps": p4["mbps"],
                "v4_rtt_ms": p4["rtt_ms"],
                "v6_mbps": qmeta.get("v6_mbps", 0.0),
                "v6_rtt_ms": qmeta.get("v6_rtt_ms", 0.0),
                "expires_at": qmeta.get("expires_at", 0),
            })
            mirror_results.append(row)
            continue

        was_expired = any(ip in expired_ips for ip in v6_ips)
        p4 = curl_probe(url, 4, byte_range=byte_range)
        p6 = curl_probe(url, 6, byte_range=byte_range)
        degraded, reason = evaluate_degradation(p4, p6, bool(byte_range))

        row.update({
            "v4_mbps": p4["mbps"],
            "v6_mbps": p6["mbps"],
            "v4_rtt_ms": p4["rtt_ms"],
            "v6_rtt_ms": p6["rtt_ms"],
            "reason": reason,
        })

        if degraded:
            streaks[host] = streaks.get(host, 0) + 1
            if streaks[host] >= BAD_STREAK_THRESHOLD or was_expired:
                exp = now + DEFAULT_TTL_HOURS * 3600
                for ip in v6_ips:
                    quarantined[ip] = {
                        "host": host,
                        "reason": reason,
                        "since": now,
                        "expires_at": exp,
                        "v4_mbps": p4["mbps"],
                        "v6_mbps": p6["mbps"],
                        "v4_rtt_ms": p4["rtt_ms"],
                        "v6_rtt_ms": p6["rtt_ms"],
                    }
                row["status"] = "quarantined"
                row["expires_at"] = exp
            else:
                row["status"] = "degraded"
                row["reason"] = f"{reason} (strike {streaks[host]}/{BAD_STREAK_THRESHOLD})"
        else:
            streaks[host] = 0
            for ip in v6_ips:
                quarantined.pop(ip, None)
            row["status"] = "healthy"
            if was_expired:
                row["reason"] = "Auto-healed (IPv6 recovered)"

        mirror_results.append(row)

    # Drop any leftover expired quarantines whose hosts weren't re-quarantined
    for ip in list(quarantined.keys()):
        if quarantined[ip].get("expires_at", 0) <= now:
            quarantined.pop(ip, None)

    state["mirrors"] = mirror_results
    ips = save_state(state)
    sync_status = sync_router(ips)
    print(f"ipv6-watchdog probe complete: {len(mirror_results)} mirrors checked, {len(ips)} active fast-rejects ({sync_status})")


def cmd_sync():
    state = load_state()
    ips = save_state(state)
    sync_status = sync_router(ips)
    print(f"asus-ipv6-rules sync: {len(ips)} active fast-rejects ({sync_status})")


def cmd_check(host, url=None):
    v4_ips, v6_ips = resolve_families(host)
    target_url = url or f"https://{host}/"
    print(f"Host: {host}")
    print(f"  IPv4 (A):    {', '.join(v4_ips) if v4_ips else 'none'}")
    print(f"  IPv6 (AAAA): {', '.join(v6_ips) if v6_ips else 'none'}")
    p4 = curl_probe(target_url, 4) if v4_ips else None
    p6 = curl_probe(target_url, 6) if v6_ips else None
    if p4:
        print(f"  IPv4 probe:  ok={p4['ok']} http={p4['code']} connect={p4['rtt_ms']}ms speed={p4['mbps']}Mbps ip={p4['ip']} {p4['err']}")
    if p6:
        print(f"  IPv6 probe:  ok={p6['ok']} http={p6['code']} connect={p6['rtt_ms']}ms speed={p6['mbps']}Mbps ip={p6['ip']} {p6['err']}")
    if p4 and p6:
        degraded, reason = evaluate_degradation(p4, p6, False)
        he_warn = ""
        if p4["rtt_ms"] > 195 and p6["ok"] and p6["rtt_ms"] < p4["rtt_ms"]:
            he_warn = " [NOTE: IPv4 connect >195ms — libcurl Happy Eyeballs will race IPv6!]"
        print(f"  Verdict:     {'DEGRADED' if degraded else 'HEALTHY'} — {reason}{he_warn}")
    elif v6_ips and not v4_ips:
        print("  Verdict:     IPv6-ONLY (never fast-rejected)")


def cmd_reject(target, duration="24", reason="Manual v6-reject"):
    state = load_state()
    is_pin = (str(duration).lower() == "pin")
    hours = DEFAULT_TTL_HOURS if is_pin else max(1, int(duration))

    ips = []
    host_label = target
    try:
        ips = [norm_v6(target)]
    except ValueError:
        v4_ips, v6_ips = resolve_families(target)
        if not v6_ips:
            sys.exit(f"No AAAA records found for {target}")
        if not v4_ips:
            sys.exit(f"Refusing to reject {target}: IPv6-only host (no A record)")
        p4 = curl_probe(f"https://{target}/", 4)
        if not p4["ok"]:
            sys.exit(f"Refusing to reject {target}: IPv4 probe failed ({p4['err']})")
        ips = v6_ips

    now = now_ts()
    for ip in ips:
        if is_pin:
            state["pinned"][ip] = {"host": host_label, "reason": reason}
            state["quarantined"].pop(ip, None)
        else:
            state["quarantined"][ip] = {
                "host": host_label,
                "reason": reason,
                "since": now,
                "expires_at": now + hours * 3600,
                "v4_mbps": 0.0,
                "v6_mbps": 0.0,
                "v4_rtt_ms": 0.0,
                "v6_rtt_ms": 0.0,
            }
    active = save_state(state)
    sync_status = sync_router(active)
    mode_txt = "PINNED" if is_pin else f"quarantined for {hours}h"
    print(f"Fast-rejected {', '.join(ips)} ({host_label}) — {mode_txt} ({sync_status})")


def cmd_allow(target):
    state = load_state()
    removed = []
    try:
        ip = norm_v6(target)
        if ip in state["pinned"]:
            state["pinned"].pop(ip)
            removed.append(ip)
        if ip in state["quarantined"]:
            state["quarantined"].pop(ip)
            removed.append(ip)
    except ValueError:
        for ip in list(state["pinned"].keys()):
            if state["pinned"][ip].get("host") == target:
                state["pinned"].pop(ip)
                removed.append(ip)
        for ip in list(state["quarantined"].keys()):
            if state["quarantined"][ip].get("host") == target:
                state["quarantined"].pop(ip)
                removed.append(ip)
        _, v6_ips = resolve_families(target)
        for ip in v6_ips:
            if ip in state["pinned"]:
                state["pinned"].pop(ip)
                removed.append(ip)
            if ip in state["quarantined"]:
                state["quarantined"].pop(ip)
                removed.append(ip)
        state["streaks"].pop(target, None)

    active = save_state(state)
    sync_status = sync_router(active)
    if removed:
        print(f"Restored IPv6 for {', '.join(sorted(set(removed)))} ({sync_status})")
    else:
        print(f"No active fast-reject matched '{target}' ({sync_status})")


def cmd_status():
    state = load_state()
    now = now_ts()
    print(f"=== Smart IPv6 Watchdog (updated: {state.get('updated', 'never')}) ===")
    print("\nPinned IPv6 fast-rejects:")
    for ip, meta in sorted(state.get("pinned", {}).items()):
        print(f"  {ip:32s}  {meta.get('host',''):28s}  {meta.get('reason','')}")
    print("\nDynamic 24h quarantines (auto-heal):")
    q = state.get("quarantined", {})
    if not q:
        print("  (none)")
    for ip, meta in sorted(q.items()):
        rem_h = max(0.0, (meta.get("expires_at", 0) - now) / 3600.0)
        print(f"  {ip:32s}  {meta.get('host',''):28s}  TTL={rem_h:.1f}h  {meta.get('reason','')}")
    print("\nASUS Router (192.168.12.1) live IPV6_FAST_REJECT chain:")
    rc, out, err = router_run("ip6tables -L IPV6_FAST_REJECT -n -v 2>&1 || true")
    print(out.strip() if rc == 0 else f"  router error: {err.strip()}")


def main():
    p = argparse.ArgumentParser(description="Smart IPv6 Watchdog & ASUS IPV6_FAST_REJECT Manager")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("probe")
    sub.add_parser("sync")
    sub.add_parser("status")
    pc = sub.add_parser("check")
    pc.add_argument("host")
    pc.add_argument("url", nargs="?")
    pr = sub.add_parser("reject")
    pr.add_argument("target")
    pr.add_argument("duration", nargs="?", default="24")
    pr.add_argument("--reason", default="Manual v6-reject")
    pa = sub.add_parser("allow")
    pa.add_argument("target")

    args = p.parse_args()
    cmd = args.cmd or "probe"
    if cmd == "probe":
        cmd_probe()
    elif cmd == "sync":
        cmd_sync()
    elif cmd == "status":
        cmd_status()
    elif cmd == "check":
        cmd_check(args.host, args.url)
    elif cmd == "reject":
        cmd_reject(args.target, args.duration, args.reason)
    elif cmd == "allow":
        cmd_allow(args.target)


if __name__ == "__main__":
    main()
