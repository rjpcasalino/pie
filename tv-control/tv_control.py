#!/usr/bin/env python3
"""
Homenet TV & AVR Control Service for dash.home.arpa (127.0.0.1:61216)
Tracks and controls:
  - firetv   : Fire TV Omni (192.168.12.15, ADB :5555)
  - samsung_q60 : Samsung Q60 55" Bonus Room (192.168.14.80 via rexII, Tizen :8001/:8002 + WoL)
  - samsung_m7  : Samsung M7 32" Smart Monitor (192.168.12.44, Tizen :8001/:8002 + WoL)
  - porthole : Porthole 7" Pi 4B Touch Kiosk (192.168.12.138, SSH + porthole-tv :8097)
  - marantz  : Marantz NR1510 AVR on zits monitor (192.168.12.4, Telnet :23)
"""

import asyncio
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
        "location": "zits Monitor AVR",
        "type": "marantz",
        "ip": "192.168.12.4",
        "port": 23,
    },
}

FIRETV_APP_NAMES = {
    "net.rjpc.homenettv": "Homenet TV",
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
    "com.amazon.bueller.photos": "Screensaver",
}

FIRETV_KEYS = {
    "UP": 19, "DOWN": 20, "LEFT": 21, "RIGHT": 22, "OK": 23,
    "BACK": 4, "HOME": 3, "MENU": 82, "PLAY_PAUSE": 85,
    "REWIND": 89, "FAST_FORWARD": 90,
    "CH_UP": 166, "CH_DOWN": 167, "GUIDE": 172, "INFO": 165, "CC": 175,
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


def adb_run(ip, port, args, timeout=4.0, binary=False):
    addr = f"{ip}:{port}"
    with ADB_LOCK:
        env = adb_env()
        subprocess.run(["adb", "connect", addr], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3.0)
        res = subprocess.run(["adb", "-s", addr] + args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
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
            "dumpsys power | grep -E 'mWakefulness=' | head -n1; "
            "echo '---FOCUS---'; "
            "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -n2; "
            "echo '---AUDIO---'; "
            "dumpsys audio | grep -A 4 'STREAM_MUSIC:' | head -n5; "
            "echo '---ACC---'; "
            "settings get secure enabled_accessibility_services; "
            "echo '---HNT---'; "
            "logcat -d -s HomenetTV:I 2>/dev/null | grep 'Tuning ' | tail -n1"
        )], timeout=4.5)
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
        m_vol = re.search(r"streamVolume:(\d+)", out) or re.search(r"speaker\): (\d+)", out) or re.search(r"Current:.*?(\d+)", out)
        if muted:
            base["volume"] = "Muted"
        elif m_vol:
            # Fire TV STREAM_MUSIC max is typically 15 or 100
            v = int(m_vol.group(1))
            base["volume"] = f"{v}%" if v > 15 else f"{round(v * 100 / 15)}%"
        else:
            base["volume"] = "On"

        base["launcher"] = "Projectivy" if "projengmenu" in out else "Amazon Home"

        playing = correlate_playing(ip, ctx)
        if not playing and pkg == "net.rjpc.homenettv":
            m_tune = re.search(r"Tuning \[[^\]]+\]\s+(.+?)\s+->", out)
            if m_tune:
                playing = m_tune.group(1).strip()
        if not playing and pkg == "net.rjpc.hdmiswitcher":
            playing = "HDMI Input"
        base["playing"] = playing if playing else ("Standby" if base["power"] == "Asleep" else "Idle")
        return base
    except Exception as e:
        base["error"] = str(e)
        return base


def control_firetv(cfg, action, payload):
    ip, port = cfg["ip"], cfg["port"]
    if action == "key":
        k = (payload.get("key") or "").upper()
        code = FIRETV_KEYS.get(k)
        if code is None:
            return False, f"Unknown key {k}"
        rc, _ = adb_run(ip, port, ["shell", "input", "keyevent", str(code)], timeout=4.0)
        return rc == 0, f"Sent {k}"
    if action == "power":
        mode = (payload.get("mode") or "toggle").lower()
        code = FIRETV_KEYS["WAKE"] if mode == "wake" else (FIRETV_KEYS["SLEEP"] if mode == "sleep" else FIRETV_KEYS["POWER"])
        rc, _ = adb_run(ip, port, ["shell", "input", "keyevent", str(code)], timeout=4.0)
        return rc == 0, f"Power {mode}"
    if action == "app":
        app = (payload.get("app") or "").lower()
        cmds = {
            "homenettv": ["shell", "am", "start", "-n", "net.rjpc.homenettv/.ui.MainActivity"],
            "hdmi": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity"],
            "hdmi1": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "1"],
            "hdmi2": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "2"],
            "hdmi3": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "3"],
            "hdmi4": ["shell", "am", "start", "-n", "net.rjpc.hdmiswitcher/.MainActivity", "--ei", "port", "4"],
            "launcher_switch": ["shell", "am", "start", "-n", "net.rjpc.launcherswitcher/.MainActivity"],
            "appletv": ["shell", "monkey", "-p", "com.apple.atve.amazon.appletv", "-c", "android.intent.category.LAUNCHER", "1"],
            "jellyfin": ["shell", "monkey", "-p", "org.jellyfin.androidtv.debug", "-c", "android.intent.category.LEANBACK_LAUNCHER", "1"],
            "youtube": ["shell", "monkey", "-p", "com.amazon.firetv.youtube", "-c", "android.intent.category.LAUNCHER", "1"],
            "home": ["shell", "input", "keyevent", "3"],
        }
        cmd = cmds.get(app)
        if not cmd:
            return False, f"Unknown app {app}"
        adb_run(ip, port, ["shell", "input", "keyevent", "224"], timeout=3.0)
        rc, _ = adb_run(ip, port, cmd, timeout=5.0)
        return rc == 0, f"Launched {app}"
    if action == "text":
        txt = (payload.get("text") or "").strip()
        if not txt:
            return False, "Empty text"
        safe = txt.replace(" ", "%s")
        # Escape shell metacharacters
        quoted = "'" + safe.replace("'", "'\"'\"'") + "'"
        rc, _ = adb_run(ip, port, ["shell", f"input text {quoted}"], timeout=4.0)
        return rc == 0, "Text sent"
    if action == "action":
        act = payload.get("action") or ""
        if act == "restart_homenettv":
            adb_run(ip, port, ["shell", "am", "force-stop", "net.rjpc.homenettv"], timeout=4.0)
            rc, _ = adb_run(ip, port, ["shell", "am", "start", "-n", "net.rjpc.homenettv/.ui.MainActivity"], timeout=4.0)
            return rc == 0, "Restarted Homenet TV"
        if act == "reboot":
            rc, _ = adb_run(ip, port, ["reboot"], timeout=4.0)
            return rc == 0, "Rebooting Fire TV"
    return False, f"Unsupported action {action}"


def screenshot_firetv(cfg):
    rc, data = adb_run(cfg["ip"], cfg["port"], ["exec-out", "screencap", "-p"], timeout=8.0, binary=True)
    if rc == 0 and data.startswith(b"\x89PNG"):
        return data
    return None


# ---------------------------------------------------------------------------
# Samsung Tizen Adapter (REST :8001 + WSS :8002 + WoL)
# ---------------------------------------------------------------------------

def send_wol(mac, bcast="192.168.12.255", via_ssh=None):
    mac_hex = mac.replace(":", "").replace("-", "")
    if len(mac_hex) != 12:
        return False, "Invalid MAC"
    if via_ssh:
        py = (
            f"import socket; p=bytes.fromhex('ff'*6+'{mac_hex}'*16); "
            f"s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); "
            f"s.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1); "
            f"s.sendto(p,('{bcast}',9)); s.sendto(p,('255.255.255.255',9)); s.close()"
        )
        res = subprocess.run(["ssh", *SSH_OPTS, via_ssh, "python3", "-c", py], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=6.0)
        return res.returncode == 0, ("WoL sent via rexII" if res.returncode == 0 else res.stderr.decode("utf-8", "replace"))
    pkt = bytes.fromhex("ff" * 6 + mac_hex * 16)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.sendto(pkt, (bcast, 9))
    s.close()
    return True, "WoL sent"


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
    timeout = 20.0 if pair_only else 5.0
    try:
        async with websockets.connect(url, ssl=ssl_ctx, open_timeout=4.0) as ws:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            msg = json.loads(raw)
            ev = msg.get("event", "")
            if ev == "ms.channel.unauthorized":
                return False, "Pairing denied on TV screen"
            new_tok = (msg.get("data") or {}).get("token")
            if new_tok:
                save_token(dev_id, str(new_tok))
            if pair_only:
                return (ev == "ms.channel.connect"), (f"Paired (token saved)" if new_tok else f"Connected ({ev})")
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
            return send_wol(cfg["mac"], cfg["wol_bcast"], cfg.get("wol_via"))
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


def poll_marantz(cfg, ctx):
    base = {
        "id": cfg["id"], "name": cfg["name"], "location": cfg["location"], "type": "marantz",
        "ip": cfg["ip"], "online": False, "power": "Offline", "input": "—",
        "volume": "—", "volume_num": 30, "mute": "Off", "inputs": MARANTZ_INPUTS, "updated": now_str(),
    }
    try:
        lines = marantz_exchange(cfg["ip"], cfg["port"], ["PW?", "SI?", "MV?", "MU?"])
        base["online"] = True
        for ln in lines:
            if ln == "PWON":
                base["power"] = "ON"
            elif ln == "PWSTANDBY":
                base["power"] = "Standby"
            elif ln.startswith("SI") and not ln.startswith("SV"):
                base["input"] = ln[2:]
            elif ln.startswith("MV") and not ln.startswith("MVMAX"):
                vnum, vstr = parse_marantz_vol(ln[2:])
                if vnum is not None:
                    base["volume_num"] = vnum
                    base["volume"] = vstr
            elif ln == "MUON":
                base["mute"] = "Muted"
            elif ln == "MUOFF":
                base["mute"] = "Off"
        if base["mute"] == "Muted":
            base["volume"] = "Muted"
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
                val = max(0, min(75, int(float(payload.get("value", 30)))))
                marantz_exchange(ip, port, [f"MV{val:02d}"])
                return True, f"Volume set to {val}"
            if act == "set_input":
                src = re.sub(r"[^A-Z0-9/]", "", str(payload.get("value") or "").upper())
                if not src:
                    return False, "Missing input"
                marantz_exchange(ip, port, [f"SI{src}"])
                return True, f"Input -> {src}"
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

        if path == "/api/refresh":
            for did in DEVICES:
                refresh_device_async(did, delay=0.05)
            return self._send(200, {"ok": True, "message": "Refreshing"})

        m = re.match(r"^/api/tvs/([a-z0-9_]+)/(key|power|app|text|mode|action)$", path)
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

        refresh_device_async(did, delay=0.8)
        return self._send(200 if ok else 500, {"ok": ok, "message": msg})


def main():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    # Kick off immediate initial poll in background
    threading.Thread(target=poller_loop, daemon=True).start()
    srv = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    print(f"tv-control listening on http://{LISTEN_HOST}:{LISTEN_PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
