#!/usr/bin/env python3
"""
Homenet TV & AVR Control Service for dash.home.arpa (127.0.0.1:61216)
Tracks and controls:
  - firetv   : Fire TV Omni (192.168.12.15, ADB :5555)
  - samsung_q60 : Samsung Q60 55" Bonus Room (192.168.14.80 via rexII, Tizen :8001/:8002 + WoL)
  - samsung_m7  : Samsung M7 32" Smart Monitor (192.168.12.44, Tizen :8001/:8002 + WoL)
  - porthole : Porthole 7" Pi 4B Touch Kiosk (192.168.12.138, SSH + porthole-tv :8097)
  - marantz  : Marantz NR1510 AVR on zits monitor (192.168.12.2, Telnet :23)
"""

import asyncio
import concurrent.futures
import base64
import datetime
import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import websockets
except ImportError:
    websockets = None

LISTEN_HOST = os.environ.get("TVCTL_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("TVCTL_PORT", "61216"))
STATE_DIR = Path(os.environ.get("TVCTL_STATE_DIR", "/var/lib/tv-control"))
TOKENS_FILE = STATE_DIR / "tokens.json"
ADB_HOME = STATE_DIR / "adb"
STATIC_DIR = Path(__file__).resolve().parent

TVH_URL = os.environ.get("TVH_URL", "http://192.168.12.92:9981")
TVH_USER = os.environ.get("TVH_USER", "")
TVH_PASS = os.environ.get("TVH_PASS", "")
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096")
JELLYFIN_API_KEY = os.environ.get("JELLYFIN_API_KEY", "")
TOONS_URL = os.environ.get("TOONS_URL", "http://127.0.0.1:8097")
FORGEJO_LOCAL_URL = os.environ.get("FORGEJO_LOCAL_URL", "http://127.0.0.1:3002")
FORGEJO_READ_TOKEN = os.environ.get("FORGEJO_READ_TOKEN", "")

SSH_OPTS = [
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=3",
    "-o", "StrictHostKeyChecking=accept-new",
]

DEVICES = {
    "firetv": {
        "id": "firetv",
        "name": "Fire TV Omni",
        "location": "Living Room",
        "type": "firetv",
        "ip": "192.168.12.15",
        "port": 5555,
    },
    "samsung_q60": {
        "id": "samsung_q60",
        "name": 'Samsung Q60 55"',
        "location": "Bonus Room",
        "type": "tizen",
        "ip": "192.168.14.80",
        "mac": "70:b1:3d:3b:de:ff",
        "wol_via": "root@rexii.home.arpa",
        "wol_bcast": "192.168.14.255",
        "wol_iface": "end0",
        "apps": [
            {"id": "OtaTvPlay1.OtaLiveTV", "label": "OTA Live TV"},
            {"id": "ToonsApp01.ForeverToons", "label": "Forever Toons"},
            {"id": "AprZAARz4r.Jellyfin", "label": "Jellyfin"},
            {"id": "111299001912", "label": "YouTube"},
            {"id": "3201807016597", "label": "Apple TV"},
            {"id": "3201907018807", "label": "Netflix"},
        ],
    },
    "samsung_m7": {
        "id": "samsung_m7",
        "name": 'Samsung M7 32"',
        "location": "Smart Monitor",
        "type": "tizen",
        "ip": "192.168.12.44",
        "mac": "4c:57:39:3f:e4:b2",
        "wol_via": None,
        "wol_bcast": "192.168.12.255",
        "apps": [
            {"id": "111299001912", "label": "YouTube"},
            {"id": "3201807016597", "label": "Apple TV"},
            {"id": "3201907018807", "label": "Netflix"},
            {"id": "org.tizen.browser", "label": "Browser"},
        ],
    },
    "porthole": {
        "id": "porthole",
        "name": 'Porthole 7" TV',
        "location": "Pi 4B Kiosk",
        "type": "porthole",
        "ip": "192.168.12.138",
        "ssh_target": "rjpc@porthole.home.arpa",
    },
    "marantz": {
        "id": "marantz",
        "name": "Marantz NR1510",
        "location": "2.0 Polk Bookshelf · zits AVR",
        "type": "marantz",
        "ip": "192.168.12.2",
        "port": 23,
    },
}

FIRETV_APP_NAMES = {
    "net.rjpc.homenettv": "Homenet TV",
    "net.rjpc.forevertunes": "Forever Tunes",
    "net.rjpc.forevertoons": "Forever Toons",
    "net.rjpc.hdmiswitcher": "HDMI Switcher",
    "net.rjpc.launcherswitcher": "Launcher Switch",
    "org.jellyfin.androidtv.debug": "Jellyfin",
    "org.jellyfin.androidtv": "Jellyfin",
    "com.spocky.projengmenu": "Projectivy",
    "com.amazon.tv.launcher": "Amazon Home",
    "com.apple.atve.amazon.appletv": "Apple TV",
    "com.netflix.ninja": "Netflix",
    "com.amazon.firetv.youtube": "YouTube",
    "com.google.android.youtube.tv": "YouTube",
    "com.disney.disneyplus": "Disney+",
    "com.hbo.hbonow": "Max",
    "com.amazon.avod": "Prime Video",
    "com.amazon.tv.livetv": "Fire Live TV",
    "com.plexapp.android": "Plex",
    "com.spotify.tv.android": "Spotify",
    "com.peacock.peacockfiretv": "Peacock",
    "com.hulu.plus": "Hulu",
    "com.cbs.ott": "Paramount+",
    "com.tubitv": "Tubi",
    "tv.pluto.android": "Pluto TV",
    "org.pbskids.video": "PBS Kids",
    "com.amazon.tv.ftvambient": "Ambient Mode",
    "com.amazon.ftv.screensaver": "Screensaver",
    "com.amazon.ftv.profilepicker": "Profile Picker",
    "com.amazon.bueller.photos": "Screensaver",
}

FIRETV_KEYS = {
    "UP": 19, "DOWN": 20, "LEFT": 21, "RIGHT": 22, "OK": 23,
    "BACK": 4, "HOME": 3, "MENU": 82, "PLAY_PAUSE": 85,
    "REWIND": 89, "FAST_FORWARD": 90,
    # Note: Do NOT send KEYCODE_INFO (165) on Fire OS 8 — FireTVKeyPolicyManager hijacks
    # keycode 165 as the IR-fallback Alexa voice key and pops up IRFallbackDialog
    # ("To use this feature, pair your remote with this TV.").
    "CH_UP": 166, "CH_DOWN": 167, "GUIDE": 172, "SETTINGS": 176, "CC": 175,
    "VOL_UP": 24, "VOL_DOWN": 25, "MUTE": 164,
    "WAKE": 224, "SLEEP": 223, "POWER": 26,
}

TIZEN_KEYS = {
    "UP": "KEY_UP", "DOWN": "KEY_DOWN", "LEFT": "KEY_LEFT", "RIGHT": "KEY_RIGHT",
    "OK": "KEY_ENTER", "BACK": "KEY_RETURN", "HOME": "KEY_HOME", "MENU": "KEY_MENU",
    "SOURCE": "KEY_SOURCE", "INFO": "KEY_INFO", "GUIDE": "KEY_GUIDE",
    "CH_UP": "KEY_CHUP", "CH_DOWN": "KEY_CHDOWN",
    "VOL_UP": "KEY_VOLUP", "VOL_DOWN": "KEY_VOLDOWN", "MUTE": "KEY_MUTE",
    "PLAY_PAUSE": "KEY_PLAY", "PAUSE": "KEY_PAUSE",
    "POWER": "KEY_POWER", "CC": "KEY_CAPTION",
}

PORTHOLE_MODES = {
    "1": "Dashboard",
    "2": "Live TV",
    "3": "Forever Toons",
    "4": "Open WebUI",
    "5": "Uptime Kuma",
}

MARANTZ_INPUTS = [
    {"id": "TV", "label": "TV Audio"},
    {"id": "GAME", "label": "Game"},
    {"id": "MPLAY", "label": "Media Player"},
    {"id": "BD", "label": "Blu-ray"},
    {"id": "SAT/CBL", "label": "CBL/SAT"},
    {"id": "DVD", "label": "DVD"},
    {"id": "AUX1", "label": "AUX1"},
    {"id": "NET", "label": "HEOS / Net"},
    {"id": "BT", "label": "Bluetooth"},
]

STATE_LOCK = threading.Lock()
CACHE = {
    "devices": {},
    "context": {"tuners": [], "tuner_summary": "0/2 idle", "toons": {}, "jellyfin_sessions": []},
    "updated": "",
}
TOKEN_LOCK = threading.Lock()
MARANTZ_LOCK = threading.Lock()
MARANTZ_HEOS_LOCK = threading.Lock()
MARANTZ_HEOS_PID = None
TUNES_URL = os.environ.get("TUNES_URL", "http://127.0.0.1:8098")
TUNES_PUBLIC_URL = os.environ.get("TUNES_PUBLIC_URL", "http://192.168.12.122:8098")
ADB_LOCK = threading.Lock()


def now_str():
    return datetime.datetime.now().strftime("%H:%M:%S")


def load_tokens():
    with TOKEN_LOCK:
        try:
            if TOKENS_FILE.exists():
                return json.loads(TOKENS_FILE.read_text())
        except Exception:
            pass
        return {}


def save_token(dev_id, token):
    with TOKEN_LOCK:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        data = {}
        if TOKENS_FILE.exists():
            try:
                data = json.loads(TOKENS_FILE.read_text())
            except Exception:
                data = {}
        data[dev_id] = token
        tmp = TOKENS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        os.chmod(tmp, 0o600)
        tmp.replace(TOKENS_FILE)


def http_get_json(url, timeout=2.0, headers=None, digest_auth=None):
    if digest_auth and digest_auth[0]:
        pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pm.add_password(None, url, digest_auth[0], digest_auth[1])
        opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(pm))
        req = urllib.request.Request(url, headers=headers or {})
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_post(url, timeout=3.0, data=b""):
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# Shared Context: Tvheadend + Forever Toons + Jellyfin Sessions
# ---------------------------------------------------------------------------

def poll_context():
    ctx = {"tuners": [], "tuner_summary": "0/2 idle", "toons": {}, "jellyfin_sessions": []}

    # 1. Forever Toons
    try:
        st = http_get_json(f"{TOONS_URL}/api/status", timeout=1.5)
        np = st.get("now_playing") or {}
        bc = st.get("broadcaster") or {}
        title = np.get("title") or ""
        series = np.get("series") or np.get("block_name") or ""
        label = f"{series}: {title}" if series and title and series.lower() not in title.lower() else (title or series or "On Air")
        ctx["toons"] = {
            "active": bool(bc.get("active")),
            "viewers": bc.get("viewers", 0),
            "title": label,
            "block": np.get("block_name", ""),
        }
    except Exception:
        pass

    # 2. Tvheadend active subscriptions
    try:
        auth = (TVH_USER, TVH_PASS) if TVH_USER else None
        subs = http_get_json(f"{TVH_URL}/api/status/subscriptions", timeout=2.0, digest_auth=auth)
        entries = subs.get("entries") or []
        tuners = []
        for e in entries:
            tuners.append({
                "channel": e.get("channel") or e.get("title") or "OTA",
                "client": e.get("hostname") or e.get("username") or "",
                "service": e.get("service") or "",
                "state": e.get("state") or "",
            })
        ctx["tuners"] = tuners
        if tuners:
            ch_list = ", ".join(sorted({t["channel"] for t in tuners if t["channel"]}))
            ctx["tuner_summary"] = f"{len(tuners)}/2: {ch_list}"
        else:
            ctx["tuner_summary"] = "0/2 idle"
    except Exception:
        pass

    # 3. Jellyfin active sessions
    if JELLYFIN_API_KEY:
        try:
            sess = http_get_json(
                f"{JELLYFIN_URL}/Sessions",
                timeout=2.0,
                headers={"Authorization": f'MediaBrowser Token="{JELLYFIN_API_KEY}"'},
            )
            active = []
            for s in sess:
                item = s.get("NowPlayingItem")
                if not item:
                    continue
                name = item.get("Name") or ""
                series = item.get("SeriesName") or ""
                if series and name:
                    title = f"{series} · {name}"
                else:
                    title = name or series
                active.append({
                    "ip": s.get("RemoteEndPoint") or "",
                    "device": s.get("DeviceName") or "",
                    "client": s.get("Client") or "",
                    "title": title,
                    "paused": bool((s.get("PlayState") or {}).get("IsPaused")),
                })
            ctx["jellyfin_sessions"] = active
        except Exception:
            pass

    return ctx


def correlate_playing(ip, ctx):
    for s in ctx.get("jellyfin_sessions") or []:
        if ip and ip in (s.get("ip") or ""):
            prefix = "⏸ " if s.get("paused") else ""
            return prefix + s["title"]
    for t in ctx.get("tuners") or []:
        if ip and ip in (t.get("client") or ""):
            return f"OTA: {t['channel']}"
    return ""


# ---------------------------------------------------------------------------
# Fire TV Omni Adapter (ADB :5555)
# ---------------------------------------------------------------------------

def adb_env():
    env = os.environ.copy()
    ADB_HOME.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(ADB_HOME)
    env["ANDROID_USER_HOME"] = str(ADB_HOME / ".android")
    return env


def adb_ensure_connected(ip, port):
    addr = f"{ip}:{port}"
    with ADB_LOCK:
        env = adb_env()
        subprocess.run(
            ["adb", "connect", addr],
            env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4.0,
        )


def adb_run(ip, port, args, timeout=12.0, binary=False):
    addr = f"{ip}:{port}"
    env = adb_env()
    cmd_args = list(args)
    if cmd_args and cmd_args[0] == "shell" and (len(cmd_args) < 2 or cmd_args[1] != "-n"):
        cmd_args = ["shell", "-n"] + cmd_args[1:]
    res = subprocess.run(
        ["adb", "-s", addr] + cmd_args,
        env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
    )
    if res.returncode != 0:
        adb_ensure_connected(ip, port)
        res = subprocess.run(
            ["adb", "-s", addr] + cmd_args,
            env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
        )
    if binary:
        return res.returncode, res.stdout
    return res.returncode, res.stdout.decode("utf-8", "replace")


def poll_firetv(cfg, ctx):
    ip, port = cfg["ip"], cfg["port"]
    base = {
        "id": cfg["id"], "name": cfg["name"], "location": cfg["location"], "type": "firetv",
        "ip": ip, "online": False, "power": "Offline", "app": "—", "app_pkg": "",
        "playing": "—", "volume": "—", "launcher": "—", "updated": now_str(),
    }
    try:
        rc, out = adb_run(ip, port, ["shell", (
            "dumpsys power | grep -m1 'mWakefulness='; "
            "echo '---FOCUS---'; "
            "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -n2; "
            "echo '---AUDIO---'; "
            "dumpsys audio | grep -A 8 'STREAM_MUSIC:' | head -n9; "
            "echo '---ACC---'; "
            "settings get secure enabled_accessibility_services; "
            "echo '---MSESS---'; "
            "dumpsys media_session | grep -E 'package=|active=|state=PlaybackState|description=' | head -n 60; "
            "echo '---AMBIENT---'; "
            "settings list secure | grep -E '^(ambient_experience_enabled|ambient_inactivity_to|ambient_motion_detection|ambient_turn_off_in_darkroom|ambient_quiet_hours|sleep_timeout|screensaver_enabled)='; "
            "echo -n 'screen_off_timeout='; settings get system screen_off_timeout"
        )], timeout=9.5)
        if rc != 0 or not out.strip():
            return base

        base["online"] = True
        m_wake = re.search(r"mWakefulness=(\w+)", out)
        wake = m_wake.group(1) if m_wake else "Awake"
        base["power"] = "Awake" if wake == "Awake" else ("Screensaver" if wake == "Dreaming" else "Asleep")

        m_pkg = re.search(r"u0\s+([a-zA-Z0-9_.]+)/", out)
        pkg = m_pkg.group(1) if m_pkg else ""
        base["app_pkg"] = pkg
        base["app"] = FIRETV_APP_NAMES.get(pkg, pkg.split(".")[-1] if pkg else "Home")

        muted = "Muted: true" in out
        m_max = re.search(r"Max:\s*(\d+)", out)
        vmax = int(m_max.group(1)) if m_max else 100
        m_vol = (
            re.search(r"Current:.*?speaker\):\s*(\d+)", out)
            or re.search(r"Current:.*?:\s*(\d+)", out)
            or re.search(r"streamVolume:(\d+)", out)
        )
        if muted:
            base["volume"] = "Muted"
        elif m_vol:
            v = int(m_vol.group(1))
            pct = round(v * 100 / vmax) if vmax > 0 else v
            base["volume"] = f"{pct}%"
        else:
            base["volume"] = "On"

        base["launcher"] = "Projectivy" if "projengmenu" in out else "Amazon Home"

        # Parse Android MediaSession metadata (Peacock, Disney+, Apple TV, Netflix, YouTube, Spotify, PBS Kids, etc.)
        msess_playing = ""
        if "---MSESS---" in out:
            msess_txt = out.split("---MSESS---", 1)[1].split("---AMBIENT---", 1)[0]
            sessions = []
            cur = None
            for ln in msess_txt.splitlines():
                ln_s = ln.strip()
                if ln_s.startswith("package="):
                    if cur:
                        sessions.append(cur)
                    cur = {"pkg": ln_s.split("=", 1)[1].strip(), "active": False, "state": 0, "desc": ""}
                elif cur is not None:
                    if ln_s == "active=true":
                        cur["active"] = True
                    elif ln_s.startswith("state=PlaybackState"):
                        ms = re.search(r"state=(\d+)", ln_s)
                        if ms:
                            cur["state"] = int(ms.group(1))
                    elif "description=" in ln_s:
                        raw_d = ln_s.split("description=", 1)[1]
                        parts = [x.strip() for x in raw_d.split(",") if x.strip() and x.strip().lower() != "null"]
                        if parts:
                            cur["desc"] = " · ".join(parts[:2])
            if cur:
                sessions.append(cur)

            # Prefer active/playing session matching foreground app, then any actively playing session
            chosen = None
            for s in sessions:
                if s["pkg"] == pkg and s["desc"] and s["state"] in (2, 3, 6):
                    chosen = s
                    break
            if not chosen:
                for s in sessions:
                    if s["active"] and s["desc"] and s["state"] in (3, 6):
                        chosen = s
                        break
            if not chosen:
                for s in sessions:
                    if s["pkg"] == pkg and s["desc"] and s["active"]:
                        chosen = s
                        break
            if chosen:
                prefix = "⏸ " if chosen["state"] == 2 else ""
                msess_playing = prefix + chosen["desc"]

        playing = msess_playing or correlate_playing(ip, ctx)
        if not playing and pkg == "net.rjpc.homenettv":
            rc2, hnt_out = adb_run(ip, port, ["shell", "logcat -d -t 250 -s HomenetTV:I 2>/dev/null | grep 'Tuning ' | tail -n1"], timeout=3.5)
            if rc2 == 0:
                m_tune = re.search(r"Tuning \[[^\]]+\]\s+(.+?)\s+->", hnt_out)
                if m_tune:
                    playing = m_tune.group(1).strip()
        if not playing and pkg == "net.rjpc.hdmiswitcher":
            playing = "HDMI Input"
        if pkg == "com.amazon.tv.ftvambient":
            if wake == "Dreaming":
                base["power"] = "Ambient"
            if not playing:
                playing = "Ambient Experience"
        base["playing"] = playing if playing else ("Standby" if base["power"] == "Asleep" else "Idle")

        # Parse Ambient Experience settings
        if "---AMBIENT---" in out:
            amb_raw = {}
            for ln in out.split("---AMBIENT---", 1)[1].splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    amb_raw[k.strip()] = v.strip()
            def _to_int(val, default):
                try:
                    return int(val)
                except Exception:
                    return default
            qh = amb_raw.get("ambient_quiet_hours", "")
            if qh.lower() in ("null", "none"):
                qh = ""
            base["ambient"] = {
                "enabled": amb_raw.get("ambient_experience_enabled", "1") == "1",
                "darkroom_off": amb_raw.get("ambient_turn_off_in_darkroom", "1") == "1",
                "motion_wake": amb_raw.get("ambient_motion_detection", "0") == "1",
                "screensaver_enabled": amb_raw.get("screensaver_enabled", "1") == "1",
                "inactivity_ms": _to_int(amb_raw.get("ambient_inactivity_to", "900000"), 900000),
                "screen_off_ms": _to_int(amb_raw.get("screen_off_timeout", "600000"), 600000),
                "sleep_ms": _to_int(amb_raw.get("sleep_timeout", "1560000"), 1560000),
                "quiet_hours": qh,
            }
        return base
    except Exception as e:
        base["error"] = str(e)
        return base


def control_firetv(cfg, action, payload):
    ip, port = cfg["ip"], cfg["port"]
    try:
        if action == "key":
            k = (payload.get("key") or "").upper()
            fast_cmds = {
                "VOL_UP": ["shell", "cmd", "media_session", "volume", "--show", "--stream", "3", "--adj", "raise"],
                "VOL_DOWN": ["shell", "cmd", "media_session", "volume", "--show", "--stream", "3", "--adj", "lower"],
                "MUTE": ["shell", "cmd", "media_session", "dispatch", "mute"],
                "PLAY_PAUSE": ["shell", "cmd", "media_session", "dispatch", "play-pause"],
                "REWIND": ["shell", "cmd", "media_session", "dispatch", "rewind"],
                "FAST_FORWARD": ["shell", "cmd", "media_session", "dispatch", "fast-forword"],
            }
            if k in fast_cmds:
                rc, _ = adb_run(ip, port, fast_cmds[k], timeout=8.0)
                return rc == 0, f"Sent {k}"
            code = FIRETV_KEYS.get(k)
            if code is None:
                return False, f"Unknown key {k}"
            rc, _ = adb_run(ip, port, ["shell", "input", "keyevent", str(code)], timeout=15.0)
            return rc == 0, f"Sent {k}"
        if action == "power":
            mode = (payload.get("mode") or "toggle").lower()
            code = FIRETV_KEYS["WAKE"] if mode == "wake" else (FIRETV_KEYS["SLEEP"] if mode == "sleep" else FIRETV_KEYS["POWER"])
            rc, _ = adb_run(ip, port, ["shell", "input", "keyevent", str(code)], timeout=15.0)
            return rc == 0, f"Power {mode}"
        if action == "app":
            app = (payload.get("app") or "").lower()
            cmds = {
                "homenettv": ["shell", "am", "start", "-n", "net.rjpc.homenettv/.ui.MainActivity"],
                "forevertunes": ["shell", "am", "start", "-n", "net.rjpc.forevertunes/.MainActivity"],
                "forevertoons": ["shell", "am", "start", "-n", "net.rjpc.forevertoons/.MainActivity"],
                "hdmi": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity"],
                "hdmi1": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "1"],
                "hdmi2": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "2"],
                "hdmi3": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "3"],
                "hdmi4": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "4"],
                "launcher_switch": ["shell", "am", "start", "-n", "net.rjpc.launcherswitcher/.MainActivity"],
                "appletv": ["shell", "monkey", "-p", "com.apple.atve.amazon.appletv", "-c", "android.intent.category.LAUNCHER", "1"],
                "jellyfin": ["shell", "monkey", "-p", "org.jellyfin.androidtv.debug", "-c", "android.intent.category.LEANBACK_LAUNCHER", "1"],
                "youtube": ["shell", "monkey", "-p", "com.amazon.firetv.youtube", "-c", "android.intent.category.LAUNCHER", "1"],
                "ambient": ["shell", "dumpsys power | grep -qE 'mWakefulness=(Asleep|Dozing)' && input keyevent 224 && sleep 1.2; am start -n com.android.systemui/.Somnambulator"],
                "ambient_settings": ["shell", "am", "start", "-a", "com.amazon.tv.ftvambient.action.SETTINGS"],
                "tv_settings": ["shell", "am", "start", "-n", "com.amazon.tv.launcher/.ui.SettingsActivity"],
                "home": ["shell", "input", "keyevent", "3"],
            }
            cmd = cmds.get(app)
            if not cmd:
                return False, f"Unknown app {app}"
            rc, out = adb_run(ip, port, cmd, timeout=15.0)
            if rc != 0 or "Exception" in out or "Error:" in out:
                return False, f"Failed to launch {app}"
            return True, f"Launched {app}"
        if action == "text":
            txt = (payload.get("text") or "").strip()
            if not txt:
                return False, "Empty text"
            safe = txt.replace(" ", "%s")
            quoted = "'" + safe.replace("'", "'\"'\"'") + "'"
            rc, _ = adb_run(ip, port, ["shell", f"input text {quoted}"], timeout=15.0)
            return rc == 0, "Text sent"
        if action == "ambient":
            shell_cmds = []
            if "enabled" in payload:
                v = "1" if bool(payload["enabled"]) else "0"
                shell_cmds.append(f"settings put secure ambient_experience_enabled {v}")
            if "darkroom_off" in payload:
                v = "1" if bool(payload["darkroom_off"]) else "0"
                shell_cmds.append(f"settings put secure ambient_turn_off_in_darkroom {v}")
            if "motion_wake" in payload:
                v = "1" if bool(payload["motion_wake"]) else "0"
                shell_cmds.append(f"settings put secure ambient_motion_detection {v}")
            if "screensaver_enabled" in payload:
                v = "1" if bool(payload["screensaver_enabled"]) else "0"
                shell_cmds.append(f"settings put secure screensaver_enabled {v}")
            if "inactivity_ms" in payload:
                ms = int(payload["inactivity_ms"])
                if ms < 0 or ms > 2147483647:
                    return False, "Invalid inactivity_ms"
                shell_cmds.append(f"settings put secure ambient_inactivity_to {ms}")
            if "screen_off_ms" in payload:
                ms = int(payload["screen_off_ms"])
                if ms < 60000 or ms > 2147483647:
                    return False, "Invalid screen_off_ms"
                shell_cmds.append(f"settings put system screen_off_timeout {ms}")
            if "sleep_ms" in payload:
                ms = int(payload["sleep_ms"])
                if ms < 0 or ms > 2147483647:
                    return False, "Invalid sleep_ms"
                shell_cmds.append(f"settings put secure sleep_timeout {ms}")
            if "quiet_hours" in payload:
                qh = str(payload["quiet_hours"] or "").strip()
                if not qh:
                    shell_cmds.append("settings delete secure ambient_quiet_hours")
                else:
                    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?/([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?", qh)
                    if not m:
                        return False, "Invalid quiet_hours format (use HH:MM/HH:MM)"
                    norm = f"{m.group(1)}:{m.group(2)}:{m.group(3) or '00'}/{m.group(4)}:{m.group(5)}:{m.group(6) or '00'}"
                    shell_cmds.append(f"settings put secure ambient_quiet_hours {norm}")
            if not shell_cmds:
                return False, "No ambient settings specified"
            rc, _ = adb_run(ip, port, ["shell", "; ".join(shell_cmds)], timeout=10.0)
            return rc == 0, "Updated Ambient settings"
        if action == "action":
            act = payload.get("action") or ""
            if act == "restart_homenettv":
                adb_run(ip, port, ["shell", "am", "force-stop", "net.rjpc.homenettv"], timeout=10.0)
                rc, _ = adb_run(ip, port, ["shell", "am", "start", "-n", "net.rjpc.homenettv/.ui.MainActivity"], timeout=15.0)
                return rc == 0, "Restarted Homenet TV"
            if act == "reboot":
                rc, _ = adb_run(ip, port, ["reboot"], timeout=10.0)
                return rc == 0, "Rebooting Fire TV"
        return False, f"Unsupported action {action}"
    except Exception as e:
        return False, f"Fire TV error: {e}"

def screenshot_firetv(cfg):
    rc, data = adb_run(cfg["ip"], cfg["port"], ["exec-out", "screencap", "-p"], timeout=8.0, binary=True)
    if rc == 0 and data.startswith(b"\x89PNG"):
        return data
    return None


# ---------------------------------------------------------------------------
# Samsung Tizen Adapter (REST :8001 + WSS :8002 + WoL)
# ---------------------------------------------------------------------------

def send_wol(mac, bcast="192.168.12.255", via_ssh=None, iface=None):
    mac_hex = mac.replace(":", "").replace("-", "")
    if len(mac_hex) != 12 or not re.fullmatch(r"[0-9a-fA-F]{12}", mac_hex):
        return False, "Invalid MAC"
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", bcast):
        return False, "Invalid broadcast address"
    if iface and not re.fullmatch(r"[A-Za-z0-9_.-]+", iface):
        return False, "Invalid interface name"
    pkt = bytes.fromhex("ff" * 6 + mac_hex * 16)
    if via_ssh:
        bind_opt = f",so-bindtodevice={iface}" if iface else ""
        carrier_check = ""
        if iface:
            carrier_check = (
                f'if [ "$(cat /sys/class/net/{iface}/carrier 2>/dev/null || echo 0)" != "1" ]; then '
                f'echo "NO-CARRIER on {iface} (TV Ethernet port is powered off in standby)" >&2; exit 2; fi; '
            )
        remote_cmd = (
            f"set -e; {carrier_check}"
            f'tmp=$(mktemp /tmp/wol.XXXXXX); trap \'rm -f "$tmp"\' EXIT; cat > "$tmp"; '
            f'for p in 9 9 7; do socat - "UDP4-DATAGRAM:{bcast}:${{p}},broadcast{bind_opt}" < "$tmp"; sleep 0.08; done'
        )
        res = subprocess.run(
            ["ssh", *SSH_OPTS, via_ssh, remote_cmd],
            input=pkt, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8.0,
        )
        if res.returncode == 0:
            via_label = via_ssh.split("@")[-1].split(".")[0]
            return True, f"WoL burst (3x) sent via {via_label}" + (f" ({iface})" if iface else "")
        err = res.stderr.decode("utf-8", "replace").strip() or f"ssh/socat exit {res.returncode}"
        return False, f"WoL failed: {err}"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for port in (9, 9, 7):
            s.sendto(pkt, (bcast, port))
            time.sleep(0.08)
    finally:
        s.close()
    return True, "WoL burst (3x) sent"


async def tizen_ws_send(ip, dev_id, key=None, pair_only=False):
    if websockets is None:
        return False, "python websockets package not installed"
    name_b64 = base64.b64encode(b"Homenet Dash").decode("ascii")
    tokens = load_tokens()
    tok = tokens.get(dev_id, "")
    url = f"wss://{ip}:8002/api/v2/channels/samsung.remote.control?name={name_b64}"
    if tok:
        url += f"&token={urllib.parse.quote(tok)}"
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    timeout = 25.0 if pair_only else 5.0
    try:
        async with websockets.connect(url, ssl=ssl_ctx, open_timeout=4.0) as ws:
            deadline = time.monotonic() + timeout
            ev = ""
            new_tok = None
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False, "Pairing timed out on TV screen"
                raw = await asyncio.wait_for(ws.recv(), timeout=rem)
                msg = json.loads(raw)
                ev = msg.get("event", "")
                if ev == "ms.channel.unauthorized":
                    return False, "Pairing denied on TV screen"
                if ev == "ms.channel.timeOut":
                    return False, "Pairing timed out on TV screen"
                tok_in = (msg.get("data") or {}).get("token")
                if tok_in:
                    new_tok = str(tok_in)
                    save_token(dev_id, new_tok)
                if ev == "ms.channel.connect":
                    break
            if pair_only:
                return True, ("Paired (token saved)" if new_tok else "Connected (already paired)")
            if key:
                cmd = {
                    "method": "ms.remote.control",
                    "params": {
                        "Cmd": "Click",
                        "DataOfCmd": key,
                        "Option": "false",
                        "TypeOfRemote": "SendRemoteKey",
                    },
                }
                await ws.send(json.dumps(cmd))
                await asyncio.sleep(0.15)
            return True, f"Sent {key}"
    except Exception as e:
        return False, f"Tizen WS error: {e}"


def poll_tizen(cfg, ctx):
    ip = cfg["ip"]
    tokens = load_tokens()
    paired = bool(tokens.get(cfg["id"]))
    base = {
        "id": cfg["id"], "name": cfg["name"], "location": cfg["location"], "type": "tizen",
        "ip": ip, "online": False, "power": "Standby", "app": "—",
        "playing": "—", "paired": "Paired" if paired else "Unpaired",
        "apps": cfg["apps"], "updated": now_str(),
    }
    try:
        info = http_get_json(f"http://{ip}:8001/api/v2/", timeout=1.8)
        dev = info.get("device") or {}
        pstate = (dev.get("PowerState") or "on").lower()
        base["online"] = True
        base["power"] = "ON" if pstate == "on" else "Standby"
        base["model"] = dev.get("modelName") or ""

        if base["power"] == "ON":
            running_app = "Home / TV"
            for a in cfg["apps"]:
                try:
                    st = http_get_json(f"http://{ip}:8001/api/v2/applications/{a['id']}", timeout=0.6)
                    if st.get("visible") or st.get("running"):
                        running_app = a["label"]
                        if st.get("visible"):
                            break
                except Exception:
                    pass
            base["app"] = running_app
            playing = correlate_playing(ip, ctx)
            if not playing and running_app == "Forever Toons":
                playing = (ctx.get("toons") or {}).get("title") or "Forever Toons"
            base["playing"] = playing or "Active"
        else:
            base["playing"] = "Standby"
    except Exception:
        pass
    return base


def control_tizen(cfg, action, payload):
    ip = cfg["ip"]
    if action == "power":
        mode = (payload.get("mode") or "toggle").lower()
        if mode == "wake":
            return send_wol(cfg["mac"], cfg["wol_bcast"], cfg.get("wol_via"), cfg.get("wol_iface"))
        return asyncio.run(tizen_ws_send(ip, cfg["id"], key="KEY_POWER"))
    if action == "key":
        k = (payload.get("key") or "").upper()
        tkey = TIZEN_KEYS.get(k)
        if not tkey:
            return False, f"Unknown Tizen key {k}"
        return asyncio.run(tizen_ws_send(ip, cfg["id"], key=tkey))
    if action == "app":
        app_id = payload.get("app") or ""
        if not app_id:
            return False, "Missing app id"
        try:
            code, _ = http_post(f"http://{ip}:8001/api/v2/applications/{urllib.parse.quote(app_id)}", timeout=3.5)
            return (200 <= code < 300), f"Launched {app_id} (HTTP {code})"
        except Exception as e:
            return False, f"Launch failed: {e}"
    if action == "action" and payload.get("action") == "pair_tizen":
        return asyncio.run(tizen_ws_send(ip, cfg["id"], pair_only=True))
    return False, f"Unsupported Tizen action {action}"


# ---------------------------------------------------------------------------
# Porthole 7" Pi 4B Kiosk Adapter (SSH -> porthole-tv :8097 & launch-kiosk)
# ---------------------------------------------------------------------------

def poll_porthole(cfg, ctx):
    base = {
        "id": cfg["id"], "name": cfg["name"], "location": cfg["location"], "type": "porthole",
        "ip": cfg["ip"], "online": False, "power": "Offline", "mode": "—", "mode_id": "1",
        "playing": "—", "recording": "Idle", "disk_free": "—", "updated": now_str(),
    }
    try:
        cmd = "cat /tmp/kiosk-mode 2>/dev/null || echo 1; echo '---JSON---'; curl -sf http://127.0.0.1:8097/api/status 2>/dev/null || echo '{}'"
        res = subprocess.run(["ssh", *SSH_OPTS, cfg["ssh_target"], cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=4.0)
        if res.returncode != 0:
            return base
        out = res.stdout.decode("utf-8", "replace")
        parts = out.split("---JSON---", 1)
        mid = parts[0].strip() or "1"
        st = json.loads(parts[1].strip() or "{}") if len(parts) > 1 else {}
        base["online"] = True
        base["power"] = "Online"
        base["mode_id"] = mid
        base["mode"] = PORTHOLE_MODES.get(mid, f"Mode {mid}")
        rec = st.get("recording") or {}
        base["recording"] = "REC" if rec.get("active") else "Idle"
        base["disk_free"] = rec.get("free_human") or "—"
        if st.get("playing"):
            base["playing"] = st.get("title") or "Playing"
        elif mid == "3":
            base["playing"] = (ctx.get("toons") or {}).get("title") or "Forever Toons"
        else:
            base["playing"] = base["mode"]
    except Exception as e:
        base["error"] = str(e)
    return base


def control_porthole(cfg, action, payload):
    target = cfg["ssh_target"]
    if action == "mode":
        mid = str(payload.get("mode") or "1")
        if mid not in PORTHOLE_MODES:
            return False, "Invalid mode"
        cmd = f"WAYLAND_DISPLAY=wayland-1 XDG_RUNTIME_DIR=/run/user/1000 SWAYSOCK=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1) launch-kiosk {mid} >/dev/null 2>&1 &"
        res = subprocess.run(["ssh", *SSH_OPTS, target, cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5.0)
        return res.returncode == 0, f"Switched Porthole to {PORTHOLE_MODES[mid]}"
    if action == "key":
        k = (payload.get("key") or "").upper()
        ep = {
            "CH_UP": "/api/channel/next",
            "CH_DOWN": "/api/channel/prev",
            "STOP": "/api/control/stop",
            "REC": "/api/record/toggle",
            "SKIP_TOON": "/api/toons/skip",
        }.get(k)
        if not ep:
            return False, f"Unknown Porthole key {k}"
        res = subprocess.run(["ssh", *SSH_OPTS, target, f"curl -sf -X POST http://127.0.0.1:8097{ep}"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5.0)
        return res.returncode == 0, f"Porthole {k}"
    return False, f"Unsupported Porthole action {action}"


# ---------------------------------------------------------------------------
# Marantz NR1510 AVR Adapter (Telnet :23)
# ---------------------------------------------------------------------------

def marantz_exchange(ip, port, commands, read_wait=0.25):
    with MARANTZ_LOCK:
        s = socket.create_connection((ip, port), timeout=2.0)
        try:
            s.settimeout(0.5)
            for c in commands:
                s.sendall((c + "\r").encode("ascii"))
                time.sleep(0.12)
            time.sleep(read_wait)
            buf = b""
            while True:
                try:
                    chunk = s.recv(1024)
                    if not chunk:
                        break
                    buf += chunk
                except socket.timeout:
                    break
            return [line.strip() for line in buf.decode("ascii", "replace").split("\r") if line.strip()]
        finally:
            s.close()


def parse_marantz_vol(raw):
    # MV24 -> 24.0 (display = raw - 80 dB); MV245 -> 24.5
    digits = re.sub(r"[^0-9]", "", raw)
    if not digits:
        return None, "—"
    if len(digits) == 3:
        val = int(digits) / 10.0
    else:
        val = float(int(digits))
    db = val - 80.0
    return val, f"{val:.0f} ({db:+.0f} dB)"


def heos_exchange(ip, cmd, wait=1.8):
    with MARANTZ_HEOS_LOCK:
        s = socket.create_connection((ip, 1255), timeout=2.5)
        try:
            s.settimeout(1.0)
            s.sendall((cmd.strip() + "\r\n").encode("utf-8"))
            buf = b""
            end = time.time() + wait
            last_obj = {}
            while time.time() < end:
                try:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    lines = [ln.strip() for ln in buf.decode("utf-8", "replace").splitlines() if ln.strip()]
                    if lines:
                        try:
                            obj = json.loads(lines[-1])
                            last_obj = obj
                            msg = str((obj.get("heos") or {}).get("message") or "")
                            if "command under process" not in msg:
                                return obj
                        except Exception:
                            pass
                except socket.timeout:
                    if last_obj:
                        return last_obj
            return last_obj
        finally:
            s.close()


def get_marantz_heos_pid(ip):
    global MARANTZ_HEOS_PID
    if MARANTZ_HEOS_PID is not None:
        return MARANTZ_HEOS_PID
    try:
        res = heos_exchange(ip, "heos://player/get_players", wait=2.0)
        pl = res.get("payload") or []
        if pl and isinstance(pl, list):
            MARANTZ_HEOS_PID = int(pl[0]["pid"])
    except Exception:
        pass
    return MARANTZ_HEOS_PID


def poll_marantz(cfg, ctx):
    base = {
        "id": cfg["id"], "name": cfg["name"], "location": cfg["location"], "type": "marantz",
        "ip": cfg["ip"], "online": False, "power": "Offline", "input": "—", "playing": "—",
        "volume": "—", "volume_num": 25, "volume_max": 70, "mute": "Off",
        "sound_mode": "—", "eco": "—", "mdax": "OFF", "dimmer": "Bright", "sleep": "OFF",
        "active_station": "", "inputs": MARANTZ_INPUTS, "updated": now_str(),
    }
    dim_labels = {"00": "100%", "01": "60%", "02": "30%", "03": "Off", "BRI": "100%", "DIM": "60%", "DAR": "30%", "OFF": "Off"}
    try:
        lines = marantz_exchange(
            cfg["ip"],
            cfg["port"],
            ["PW?", "SI?", "MV?", "MU?", "MS?", "ECO?", "PSMDAX ?", "PSDIM ?", "SLP?"],
            read_wait=0.32,
        )
        base["online"] = True
        for ln in lines:
            if ln == "PWON":
                base["power"] = "ON"
            elif ln == "PWSTANDBY":
                base["power"] = "Standby"
            elif ln.startswith("SI") and not ln.startswith("SV") and not ln.startswith("SINFA"):
                base["input"] = ln[2:]
            elif ln.startswith("MVMAX"):
                v_max, _ = parse_marantz_vol(ln[5:])
                if v_max is not None:
                    base["volume_max"] = round(v_max)
            elif ln.startswith("MV"):
                vnum, vstr = parse_marantz_vol(ln[2:])
                if vnum is not None:
                    base["volume_num"] = vnum
                    base["volume"] = vstr
            elif ln == "MUON":
                base["mute"] = "Muted"
            elif ln == "MUOFF":
                base["mute"] = "Off"
            elif ln.startswith("MS"):
                base["sound_mode"] = ln[2:].strip()
            elif ln.startswith("ECO"):
                base["eco"] = ln[3:].strip()
            elif ln.startswith("PSMDAX "):
                base["mdax"] = ln[7:].strip()
            elif ln.startswith("PSDIM "):
                code = ln[6:].strip()
                base["dimmer"] = dim_labels.get(code, code)
            elif ln.startswith("SLP"):
                slp = ln[3:].strip()
                base["sleep"] = "OFF" if slp == "OFF" else f"{int(slp)}m" if slp.isdigit() else slp
        if base["mute"] == "Muted":
            base["volume"] = "Muted"

        # Enrich Now Playing from Forever Tunes first when streaming on NET/HEOS, falling back to raw HEOS metadata
        tunes_np = ""
        if base["power"] == "ON" and base["input"] in ("NET", "HEOS"):
            try:
                tm = http_get_json(f"{TUNES_URL}/api/marantz", timeout=3.2)
                m_obj = tm.get("marantz") or {}
                base["active_station"] = str(tm.get("active_station") or m_obj.get("station_id") or "")
                if m_obj.get("play_state") == "play" and m_obj.get("now_playing"):
                    cand = str(m_obj["now_playing"]).strip()
                    if cand.lower() not in ("url stream", "url stream — url stream"):
                        tunes_np = cand
            except Exception:
                pass

        if tunes_np:
            base["playing"] = tunes_np
        elif base["power"] == "ON" and base["input"] in ("NET", "HEOS", "MPLAY", "TUNER"):
            pid = get_marantz_heos_pid(cfg["ip"])
            if pid is not None:
                try:
                    ps = heos_exchange(cfg["ip"], f"heos://player/get_play_state?pid={pid}", wait=1.2)
                    msg = str((ps.get("heos") or {}).get("message") or "")
                    if "state=play" in msg:
                        np = heos_exchange(cfg["ip"], f"heos://player/get_now_playing_media?pid={pid}", wait=1.2)
                        pl = np.get("payload") or {}
                        if isinstance(pl, dict):
                            song = str(pl.get("song") or "").strip()
                            artist = str(pl.get("artist") or "").strip()
                            station = str(pl.get("station") or "").strip()
                            if artist and song and artist.lower() not in song.lower():
                                base["playing"] = f"{artist} — {song}"
                            else:
                                base["playing"] = song or station or "HEOS Playing"
                except Exception:
                    pass
    except Exception as e:
        base["error"] = str(e)
    return base


def control_marantz(cfg, action, payload):
    ip, port = cfg["ip"], cfg["port"]
    try:
        if action == "power":
            mode = (payload.get("mode") or "toggle").lower()
            if mode == "wake" or mode == "on":
                marantz_exchange(ip, port, ["PWON"])
                return True, "Marantz ON"
            if mode == "sleep" or mode == "standby":
                marantz_exchange(ip, port, ["PWSTANDBY"])
                return True, "Marantz Standby"
            cur = CACHE["devices"].get("marantz", {}).get("power")
            cmd = "PWSTANDBY" if cur == "ON" else "PWON"
            marantz_exchange(ip, port, [cmd])
            return True, f"Sent {cmd}"
        if action == "key":
            k = (payload.get("key") or "").upper()
            if k == "VOL_UP":
                marantz_exchange(ip, port, ["MVUP"])
                return True, "Volume +"
            if k == "VOL_DOWN":
                marantz_exchange(ip, port, ["MVDOWN"])
                return True, "Volume -"
            if k == "MUTE":
                cur_m = CACHE["devices"].get("marantz", {}).get("mute")
                cmd = "MUOFF" if cur_m == "Muted" else "MUON"
                marantz_exchange(ip, port, [cmd])
                return True, f"Sent {cmd}"
            return False, f"Unknown Marantz key {k}"
        if action == "action":
            act = payload.get("action") or ""
            if act == "set_volume":
                val = max(0, min(70, int(float(payload.get("value", 30)))))
                marantz_exchange(ip, port, [f"MV{val:02d}"])
                return True, f"Volume set to {val}"
            if act == "set_input":
                src = re.sub(r"[^A-Z0-9/]", "", str(payload.get("value") or "").upper())
                if not src:
                    return False, "Missing input"
                marantz_exchange(ip, port, [f"SI{src}"])
                return True, f"Input -> {src}"
            if act == "set_sound_mode":
                allowed_ms = {
                    "STEREO": "MSSTEREO",
                    "DIRECT": "MSDIRECT",
                    "PURE DIRECT": "MSPURE DIRECT",
                    "VIRTUAL": "MSVIRTUAL",
                    "AUTO": "MSAUTO",
                }
                key = str(payload.get("value") or "").upper().strip()
                cmd = allowed_ms.get(key)
                if not cmd:
                    return False, f"Unsupported sound mode {key}"
                marantz_exchange(ip, port, [cmd])
                return True, f"Sound Mode -> {key.title()}"
            if act == "set_eco":
                allowed_eco = {"ON": "ECOON", "AUTO": "ECOAUTO", "OFF": "ECOOFF"}
                key = str(payload.get("value") or "").upper().strip()
                cmd = allowed_eco.get(key)
                if not cmd:
                    return False, f"Unsupported ECO mode {key}"
                marantz_exchange(ip, port, [cmd])
                return True, f"ECO -> {key}"
            if act == "set_mdax":
                allowed_mdax = {"OFF": "PSMDAX OFF", "LOW": "PSMDAX LOW", "MID": "PSMDAX MID", "HI": "PSMDAX HI"}
                key = str(payload.get("value") or "").upper().strip()
                cmd = allowed_mdax.get(key)
                if not cmd:
                    return False, f"Unsupported M-DAX {key}"
                marantz_exchange(ip, port, [cmd])
                return True, f"M-DAX -> {key}"
            if act == "set_dimmer":
                allowed_dim = {"BRI": "PSDIM BRI", "DIM": "PSDIM DIM", "DAR": "PSDIM DAR", "OFF": "PSDIM OFF", "SEL": "PSDIM SEL"}
                key = str(payload.get("value") or "SEL").upper().strip()
                cmd = allowed_dim.get(key)
                if not cmd:
                    return False, f"Unsupported Dimmer {key}"
                marantz_exchange(ip, port, [cmd])
                return True, f"Front Display -> {key}"
            if act == "set_sleep":
                val = str(payload.get("value") or "OFF").upper().strip()
                if val == "OFF":
                    cmd = "SLPOFF"
                elif val.isdigit() and 1 <= int(val) <= 120:
                    cmd = f"SLP{int(val):03d}"
                else:
                    return False, f"Invalid sleep timer {val}"
                marantz_exchange(ip, port, [cmd])
                return True, f"Sleep Timer -> {val if val == 'OFF' else val + ' min'}"
            if act == "skip_track":
                sid = re.sub(r"[^a-z0-9_-]", "", str(payload.get("value") or "").lower())
                if not sid:
                    sid = str(CACHE["devices"].get("marantz", {}).get("active_station") or "midnight")
                req = urllib.request.Request(f"{TUNES_URL}/api/station/{sid}/skip", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    res = json.loads(resp.read().decode("utf-8") or "{}")
                return bool(res.get("ok", True)), f"Skipped track on {sid}"
            if act == "tune_station":
                sid = re.sub(r"[^a-z0-9_-]", "", str(payload.get("value") or "freeform").lower())
                req = urllib.request.Request(
                    f"{TUNES_URL}/api/marantz/tune",
                    data=json.dumps({"station": sid}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    res = json.loads(resp.read().decode("utf-8") or "{}")
                if res.get("ok"):
                    return True, f"Tuned Forever Tunes: {sid}"
                return False, res.get("error") or "Forever Tunes tune failed"
            if act == "heos_stop":
                try:
                    req = urllib.request.Request(f"{TUNES_URL}/api/marantz/stop", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
                    with urllib.request.urlopen(req, timeout=4.0) as resp:
                        resp.read()
                except Exception:
                    pass
                pid = get_marantz_heos_pid(ip)
                if pid is not None:
                    heos_exchange(ip, f"heos://player/set_play_state?pid={pid}&state=stop", wait=1.5)
                    return True, "HEOS playback stopped"
                return False, "HEOS player unavailable"
        return False, f"Unsupported Marantz action {action}"
    except Exception as e:
        return False, f"Marantz error: {e}"


# ---------------------------------------------------------------------------
# Poller Loop & HTTP Server
# ---------------------------------------------------------------------------

def poll_one(dev_id, ctx):
    cfg = DEVICES[dev_id]
    t = cfg["type"]
    if t == "firetv":
        return poll_firetv(cfg, ctx)
    if t == "tizen":
        return poll_tizen(cfg, ctx)
    if t == "porthole":
        return poll_porthole(cfg, ctx)
    if t == "marantz":
        return poll_marantz(cfg, ctx)
    return {}


def refresh_device_async(dev_id, delay=0.6):
    def _run():
        time.sleep(delay)
        ctx = poll_context()
        res = poll_one(dev_id, ctx)
        with STATE_LOCK:
            CACHE["devices"][dev_id] = res
            CACHE["context"] = ctx
            CACHE["updated"] = now_str()
    threading.Thread(target=_run, daemon=True).start()


def poller_loop():
    pool = ThreadPoolExecutor(max_workers=6)
    while True:
        try:
            ctx = poll_context()
            futs = {did: pool.submit(poll_one, did, ctx) for did in DEVICES}
            new_devs = {}
            for did, f in futs.items():
                try:
                    new_devs[did] = f.result(timeout=8.0)
                except Exception as e:
                    new_devs[did] = {"id": did, "name": DEVICES[did]["name"], "power": "Err", "error": str(e)}
            with STATE_LOCK:
                CACHE["devices"] = new_devs
                CACHE["context"] = ctx
                CACHE["updated"] = now_str()
        except Exception:
            pass
        time.sleep(15)



# ---------------------------------------------------------------------------
# Cross-Node Antigravity CLI Session Tracker (zits & arty)
# ---------------------------------------------------------------------------

AGY_NODES = [
    ("zits", "rjpc@zits.home.arpa"),
    ("arty", "rjpc@arty.home.arpa"),
]
AGY_CACHE_FILE = STATE_DIR / "agy_sessions.json"
AGY_LOCK = threading.Lock()
AGY_STATE = {"nodes": {}, "sessions": [], "summary": {"zits": "—", "arty": "—", "nodes_status": "Loading…"}}

AGY_COLLECTOR_SCRIPT = r"""
import json, os, re, sys
root = os.path.expanduser("~/.gemini/antigravity-cli/brain")
cands = []
if os.path.isdir(root):
    for cid in os.listdir(root):
        cdir = os.path.join(root, cid)
        tlog = os.path.join(cdir, ".system_generated", "logs", "transcript.jsonl")
        if os.path.isfile(tlog):
            cands.append((os.path.getmtime(tlog), cid, cdir, tlog))
cands.sort(reverse=True)
cands = cands[:20]
out = []
for mtime, cid, cdir, tlog in cands:
    mds = sorted(f for f in os.listdir(cdir) if f.endswith(".md"))
    users = []
    last_reply = ""
    try:
        with open(tlog, errors="ignore") as f:
            for line in f:
                if '"USER_INPUT"' not in line and '"PLANNER_RESPONSE"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                t = o.get("type", "")
                txt = str(o.get("text") or o.get("content") or "")
                if t == "USER_INPUT":
                    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", txt, re.S)
                    clean = (m.group(1) if m else txt).strip()
                    clean = re.sub(r"\s+", " ", clean)
                    if clean:
                        users.append(clean)
                elif t == "PLANNER_RESPONSE" and txt.strip():
                    last_reply = re.sub(r"\s+", " ", txt.strip())[:240]
    except Exception:
        pass
    if not users and not mds:
        continue
    out.append({
        "id": cid,
        "short_id": cid[:8],
        "mtime": mtime,
        "turns": len(users),
        "first_req": users[0][:140] if users else "",
        "last_req": users[-1][:160] if users else "",
        "recent_reqs": [u[:180] for u in users[-8:]],
        "last_reply": last_reply,
        "artifacts": mds,
        "path": cdir,
    })
print(json.dumps(out))
"""


def _load_agy_disk_cache():
    try:
        if AGY_CACHE_FILE.exists():
            return json.loads(AGY_CACHE_FILE.read_text("utf-8"))
    except Exception:
        pass
    return {"by_node": {}}


def _save_agy_disk_cache(by_node):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = AGY_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"by_node": by_node}, indent=2), "utf-8")
        tmp.replace(AGY_CACHE_FILE)
    except Exception:
        pass


def _short_summary_line(items):
    if not items:
        return "None"
    s = items[0]
    ts = time.strftime("%m/%d %H:%M", time.localtime(s["mtime"]))
    req = (s.get("last_req") or s.get("first_req") or "").strip()
    if len(req) > 26:
        req = req[:24] + "…"
    return f"{s['short_id']} ({ts}) {req}"


def poll_agy_sessions_once():
    disk = _load_agy_disk_cache()
    by_node = dict(disk.get("by_node") or {})
    node_status = {}

    def _probe(pair):
        name, target = pair
        try:
            res = subprocess.run(
                ["ssh", *SSH_OPTS, target, "python3", "-"],
                input=AGY_COLLECTOR_SCRIPT.encode("utf-8"),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8.0,
            )
            if res.returncode == 0 and res.stdout.strip():
                items = json.loads(res.stdout.decode("utf-8", "replace"))
                for it in items:
                    it["node"] = name
                    it["updated"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(it["mtime"]))
                return name, True, items
        except Exception:
            pass
        return name, False, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(AGY_NODES)) as ex:
        for name, ok, items in ex.map(_probe, AGY_NODES):
            if ok and items is not None:
                by_node[name] = items
                node_status[name] = {"online": True, "count": len(items), "updated": now_str()}
            else:
                cached = by_node.get(name) or []
                node_status[name] = {"online": False, "count": len(cached), "updated": "cached"}

    _save_agy_disk_cache(by_node)
    merged = []
    for name, _ in AGY_NODES:
        merged.extend(by_node.get(name) or [])
    merged.sort(key=lambda x: x.get("mtime", 0), reverse=True)

    online_cnt = sum(1 for v in node_status.values() if v.get("online"))
    summary = {
        "zits": _short_summary_line(by_node.get("zits") or []),
        "arty": _short_summary_line(by_node.get("arty") or []),
        "nodes_status": f"{online_cnt}/{len(AGY_NODES)} live · {len(merged)} recent",
    }
    with AGY_LOCK:
        AGY_STATE["nodes"] = node_status
        AGY_STATE["sessions"] = merged[:40]
        AGY_STATE["summary"] = summary
        AGY_STATE["updated"] = now_str()


def agy_poller_loop():
    while True:
        try:
            poll_agy_sessions_once()
        except Exception as e:
            print(f'agy_poller error: {e}', flush=True)
        time.sleep(30)


# ---------------------------------------------------------------------------
# Homenet Steward & Forgejo Open PR Tracker (git.home.arpa)
# ---------------------------------------------------------------------------

STEWARD_LOCK = threading.Lock()
STEWARD_STATE = {
    "open_prs": 0,
    "open_label": "0 pending",
    "latest_pr": "None open",
    "repos_summary": "11 active · main locked",
    "prs": [],
    "updated": "—",
}
STEWARD_AUDIT_CACHE = {
    "runs": [],
    "findings": [],
    "lessons": [],
    "trajectories": [],
    "updated": "—",
}
YANG_SSH_TARGET = os.environ.get("YANG_SSH_TARGET", "rjpc@192.168.12.69")

STEWARD_AUDIT_SCRIPT = r"""
import glob, json, os, sqlite3, time
base = os.path.expanduser("~/.local/share/homenet-steward")
dbp = os.path.join(base, "steward.db")
out = {"runs": [], "findings": [], "lessons": [], "trajectories": []}
if os.path.isfile(dbp):
    c = sqlite3.connect(dbp)
    c.row_factory = sqlite3.Row
    for r in c.execute("SELECT id, started_ts, finished_ts, repos_scanned, findings_detected, prs_opened FROM runs ORDER BY id DESC LIMIT 20"):
        out["runs"].append({
            "id": r["id"],
            "time": time.strftime("%m/%d %H:%M", time.localtime(r["started_ts"])),
            "duration_sec": round(max(0.0, float(r["finished_ts"] - r["started_ts"])), 1),
            "repos_scanned": r["repos_scanned"],
            "findings_detected": r["findings_detected"],
            "prs_opened": r["prs_opened"],
        })
    for f in c.execute("SELECT fingerprint, repo, tier, category, title, status, pr_number, pr_url, attempts, last_error, updated_ts FROM findings ORDER BY updated_ts DESC LIMIT 40"):
        out["findings"].append(dict(f))
    for l in c.execute("SELECT repo, pr_number, note, created_ts FROM lessons ORDER BY id DESC LIMIT 20"):
        out["lessons"].append(dict(l))
    c.close()

tdir = os.path.join(base, "trajectories")
if os.path.isdir(tdir):
    files = sorted(glob.glob(os.path.join(tdir, "*.traj.json")), key=os.path.getmtime, reverse=True)[:25]
    for fp in files:
        fn = os.path.basename(fp)
        mtime = os.path.getmtime(fp)
        parts = fn[:-10].rsplit("-", 2)
        repo = parts[0] if len(parts) == 3 else fn.split("-")[0]
        fprint = parts[1][:8] if len(parts) == 3 else ""
        try:
            d = json.load(open(fp))
            info = d.get("info") or {}
            mstats = info.get("model_stats") or {}
            mname = (((info.get("config") or {}).get("model") or {}).get("model_name") or "").replace("ollama_chat/", "")
            ex = info.get("exit_status") or ""
            if not ex and d.get("messages"):
                ex = ((d["messages"][-1].get("extra") or {}).get("exit_status")) or d["messages"][-1].get("content") or ""
            out["trajectories"].append({
                "file": fn,
                "repo": repo,
                "fp": fprint,
                "time": time.strftime("%m/%d %H:%M:%S", time.localtime(mtime)),
                "calls": mstats.get("api_calls", 0),
                "model": mname,
                "exit_status": str(ex)[:28],
            })
        except Exception:
            pass
print(json.dumps(out))
"""


def poll_steward_audit_once():
    try:
        res = subprocess.run(
            ["ssh", *SSH_OPTS, YANG_SSH_TARGET, "wsl -d Ubuntu-24.04 python3 -"],
            input=STEWARD_AUDIT_SCRIPT.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10.0,
        )
        if res.returncode == 0 and res.stdout.strip():
            parsed = json.loads(res.stdout.decode("utf-8", "replace"))
            parsed["updated"] = now_str()
            with STEWARD_LOCK:
                STEWARD_AUDIT_CACHE.update(parsed)
    except Exception as e:
        print(f"steward_audit error: {e}", flush=True)


def fetch_steward_trajectory(fname):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.traj\.json", fname or ""):
        return {"error": "Invalid trajectory filename"}
    script = f"""
import json, os
p = os.path.expanduser("~/.local/share/homenet-steward/trajectories/{fname}")
if not os.path.isfile(p):
    print(json.dumps({{"error": "Trajectory not found"}}))
else:
    d = json.load(open(p))
    info = d.get("info") or {{}}
    msgs = d.get("messages") or []
    task = str(msgs[1].get("content") or "") if len(msgs) > 1 else ""
    steps = []
    turn = 0
    i = 2
    while i < len(msgs):
        m = msgs[i]
        role = m.get("role")
        if role == "assistant":
            turn += 1
            tcs = m.get("tool_calls") or []
            cmd = ""
            if tcs:
                try:
                    cmd = json.loads((tcs[0].get("function") or {{}}).get("arguments") or "{{}}").get("command", "")
                except Exception:
                    cmd = str(tcs)
            rc = None
            out_txt = ""
            if i + 1 < len(msgs) and msgs[i + 1].get("role") == "tool":
                i += 1
                raw_obs = str(msgs[i].get("content") or "")
                try:
                    obs = json.loads(raw_obs)
                    rc = obs.get("returncode")
                    out_txt = obs.get("output") or (obs.get("output_head", "") + "\\n...\\n" + obs.get("output_tail", ""))
                except Exception:
                    out_txt = raw_obs
            steps.append({{"turn": turn, "thought": str(m.get("content") or ""), "command": cmd, "returncode": rc, "output": out_txt}})
        elif role == "user" and (m.get("extra") or {{}}).get("interrupt_type"):
            turn += 1
            ex = m.get("extra") or {{}}
            steps.append({{"turn": turn, "thought": str(ex.get("model_response") or ""), "command": "[Format / Tool Call Error]", "returncode": 1, "output": str(m.get("content") or "")}})
        i += 1
    ex_st = info.get("exit_status") or (((msgs[-1].get("extra") or {{}}).get("exit_status")) if msgs else "")
    mname = (((info.get("config") or {{}}).get("model") or {{}}).get("model_name") or "").replace("ollama_chat/", "")
    print(json.dumps({{
        "file": "{fname}",
        "model": mname,
        "calls": (info.get("model_stats") or {{}}).get("api_calls", turn),
        "exit_status": ex_st,
        "task": task[:6000],
        "steps": steps,
    }}))
"""
    res = subprocess.run(
        ["ssh", *SSH_OPTS, YANG_SSH_TARGET, "wsl -d Ubuntu-24.04 python3 -"],
        input=script.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=10.0,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return {"error": res.stderr.decode("utf-8", "replace")[:300] or "SSH fetch failed"}
    return json.loads(res.stdout.decode("utf-8", "replace"))


def poll_steward_prs_once():
    if not FORGEJO_READ_TOKEN:
        return
    headers = {"Authorization": f"token {FORGEJO_READ_TOKEN}", "Accept": "application/json"}
    repos = http_get_json(f"{FORGEJO_LOCAL_URL}/api/v1/user/repos?limit=50", timeout=4.0, headers=headers)
    if not isinstance(repos, list):
        return
    active_cnt = 0
    archived_cnt = 0
    open_prs = []
    all_recent_prs = []
    for r in repos:
        rname = str(r.get("name") or "")
        owner = str(((r.get("owner") or {}).get("login")) or "rjpc")
        if r.get("archived"):
            archived_cnt += 1
            continue
        if rname != "homenet-steward":
            active_cnt += 1
        pulls = http_get_json(
            f"{FORGEJO_LOCAL_URL}/api/v1/repos/{owner}/{rname}/pulls?state=all&limit=10",
            timeout=3.0,
            headers=headers,
        )
        if not isinstance(pulls, list):
            continue
        for pr in pulls:
            item = {
                "repo": rname,
                "number": pr.get("number"),
                "title": str(pr.get("title") or ""),
                "state": str(pr.get("state") or ""),
                "merged": bool(pr.get("merged")),
                "author": str(((pr.get("user") or {}).get("login")) or ""),
                "updated_at": str(pr.get("updated_at") or ""),
                "url": f"https://git.home.arpa/{owner}/{rname}/pulls/{pr.get('number')}",
            }
            all_recent_prs.append(item)
            if item["state"] == "open":
                open_prs.append(item)

    open_prs.sort(key=lambda x: x["updated_at"], reverse=True)
    all_recent_prs.sort(key=lambda x: x["updated_at"], reverse=True)

    if open_prs:
        top = open_prs[0]
        short_t = top["title"][:30] + ("…" if len(top["title"]) > 30 else "")
        latest_lbl = f"{top['repo']} #{top['number']}: {short_t}"
        open_lbl = f"{len(open_prs)} awaiting review"
    elif all_recent_prs:
        top = all_recent_prs[0]
        tag = "merged" if top["merged"] else top["state"]
        short_t = top["title"][:24] + ("…" if len(top["title"]) > 24 else "")
        latest_lbl = f"{top['repo']} #{top['number']} ({tag}): {short_t}"
        open_lbl = "0 pending"
    else:
        latest_lbl = "No PRs yet"
        open_lbl = "0 pending"

    with STEWARD_LOCK:
        STEWARD_STATE.update({
            "open_prs": len(open_prs),
            "open_label": open_lbl,
            "latest_pr": latest_lbl,
            "repos_summary": f"{active_cnt} active · {archived_cnt} archived",
            "prs": open_prs[:15],
            "updated": now_str(),
        })


def steward_poller_loop():
    ticks = 0
    while True:
        try:
            poll_steward_prs_once()
            if ticks % 2 == 0:
                poll_steward_audit_once()
            ticks += 1
        except Exception as e:
            print(f"steward_poller error: {e}", flush=True)
        time.sleep(30)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            raw = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8", "replace"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            html_file = STATIC_DIR / "index.html"
            return self._send(200, html_file.read_bytes(), "text/html; charset=utf-8")

        if path in ("/sessions", "/sessions/", "/sessions/index.html"):
            html_file = STATIC_DIR / "sessions.html"
            return self._send(200, html_file.read_bytes(), "text/html; charset=utf-8")

        if path in ("/sessions/api", "/api/sessions"):
            with AGY_LOCK:
                return self._send(200, AGY_STATE)

        if path in ("/steward", "/steward/", "/steward/index.html"):
            html_file = STATIC_DIR / "steward.html"
            return self._send(200, html_file.read_bytes(), "text/html; charset=utf-8")

        if path in ("/steward/api", "/api/steward"):
            with STEWARD_LOCK:
                return self._send(200, STEWARD_STATE)

        if path in ("/steward/audit", "/api/steward/audit"):
            with STEWARD_LOCK:
                has_data = STEWARD_AUDIT_CACHE["updated"] != "—"
            if not has_data:
                poll_steward_audit_once()
            with STEWARD_LOCK:
                return self._send(200, STEWARD_AUDIT_CACHE)

        if path in ("/steward/trajectory", "/api/steward/trajectory"):
            qs = urllib.parse.parse_qs(parsed.query)
            fname = (qs.get("file") or [""])[0]
            return self._send(200, fetch_steward_trajectory(fname))

        if path == "/api/tvs":
            with STATE_LOCK:
                return self._send(200, CACHE)

        m = re.match(r"^/api/tvs/([a-z0-9_]+)$", path)
        if m:
            did = m.group(1)
            with STATE_LOCK:
                d = CACHE["devices"].get(did)
            if not d:
                return self._send(404, {"error": "unknown device"})
            return self._send(200, d)

        m_ss = re.match(r"^/api/tvs/([a-z0-9_]+)/screenshot\.png$", path)
        if m_ss:
            did = m_ss.group(1)
            if did != "firetv":
                return self._send(404, {"error": "screenshot unsupported"})
            png = screenshot_firetv(DEVICES["firetv"])
            if not png:
                return self._send(503, {"error": "screencap failed"})
            return self._send(200, png, "image/png")

        return self._send(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/toons/skip":
            try:
                code, _ = http_post(f"{TOONS_URL}/api/skip", timeout=3.0)
                refresh_device_async("porthole", delay=1.0)
                return self._send(200, {"ok": 200 <= code < 300, "message": "Skipped cartoon"})
            except Exception as e:
                return self._send(500, {"ok": False, "message": str(e)})

        if path in ("/sessions/refresh", "/api/sessions/refresh"):
            poll_agy_sessions_once()
            with AGY_LOCK:
                return self._send(200, AGY_STATE)

        if path in ("/steward/refresh", "/api/steward/refresh"):
            poll_steward_prs_once()
            with STEWARD_LOCK:
                return self._send(200, STEWARD_STATE)

        if path in ("/steward/sync", "/api/steward/sync"):
            poll_steward_prs_once()
            poll_steward_audit_once()
            with STEWARD_LOCK:
                return self._send(200, STEWARD_AUDIT_CACHE)

        if path == "/api/refresh":
            for did in DEVICES:
                refresh_device_async(did, delay=0.05)
            return self._send(200, {"ok": True, "message": "Refreshing"})

        m = re.match(r"^/api/tvs/([a-z0-9_]+)/(key|power|app|text|mode|action|ambient)$", path)
        if not m:
            return self._send(404, {"ok": False, "message": "not found"})
        did, act = m.group(1), m.group(2)
        cfg = DEVICES.get(did)
        if not cfg:
            return self._send(404, {"ok": False, "message": "unknown device"})

        try:
            payload = self._read_json()
        except Exception:
            payload = {}

        t = cfg["type"]
        try:
            if t == "firetv":
                ok, msg = control_firetv(cfg, act, payload)
            elif t == "tizen":
                ok, msg = control_tizen(cfg, act, payload)
            elif t == "porthole":
                ok, msg = control_porthole(cfg, act, payload)
            elif t == "marantz":
                ok, msg = control_marantz(cfg, act, payload)
            else:
                ok, msg = False, "unsupported"
        except Exception as e:
            ok, msg = False, f"Error: {e}"

        refresh_device_async(did, delay=0.8)
        return self._send(200 if ok else 500, {"ok": ok, "message": msg})


def main():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # Kick off immediate initial poll in background
    threading.Thread(target=poller_loop, daemon=True).start()
    threading.Thread(target=agy_poller_loop, daemon=True).start()
    threading.Thread(target=steward_poller_loop, daemon=True).start()
    srv = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    print(f"tv-control listening on http://{LISTEN_HOST}:{LISTEN_PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
