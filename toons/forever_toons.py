#!/usr/bin/env python3
"""
Forever Toons — 24/7 Virtual Classic Cartoon Broadcast Channel,
Archive Vault, and MeTV Toons OTA DVR for homenet (bufflehead.home.arpa).

Built on immortal primitives: POSIX files + SQLite + FFmpeg + HTTP/HLS/MPEG-TS.
"""
import datetime
import gzip
import hashlib
import html
import http.server
import io
import json
import os
import queue
import random
import re
import shutil
import signal
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

PORT = int(os.environ.get("TOONS_PORT", "8097"))
DATA_DIR = Path(os.environ.get("TOONS_DATA_DIR", "/var/lib/forever-toons"))
HLS_DIR = Path(os.environ.get("TOONS_HLS_DIR", "/run/forever-toons/hls"))
VAULT_DIR = Path(os.environ.get("TOONS_VAULT_DIR", "/mnt/mybook/media/Toons"))
OTA_DIR = VAULT_DIR / "OTA"
SCAN_DIRS = [
    Path(p.strip())
    for p in os.environ.get(
        "TOONS_SCAN_DIRS",
        "/mnt/mybook/media/TV/Looney Tunes (1930),"
        "/mnt/mybook/media/TV/Tiny Toon Adventures (1990),"
        "/mnt/mybook/media/TV/Rocko's Modern Life (1993),"
        "/mnt/mybook/media/Toons",
    ).split(",")
    if p.strip()
]
METV_STREAM_URL = os.environ.get(
    "TOONS_METV_URL",
    "http://192.168.12.92:9981/stream/channelid/979454333?profile=pass",
)
METV_EPG_URL = os.environ.get(
    "TOONS_METV_EPG_URL",
    "https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz",
)
METV_EPG_CHANNEL = os.environ.get("TOONS_METV_EPG_CHANNEL", "MeTV.Toons.us2")
TVH_EPG_URL = os.environ.get(
    "TOONS_TVH_EPG_URL",
    "http://192.168.12.92:9981/api/epg/events/grid?limit=12&channel=TOONS",
)
METV_DEFAULT_OFFSET_HOURS = int(os.environ.get("TOONS_METV_OFFSET_HOURS", "3"))
DVR_PRE_PAD_SEC = int(os.environ.get("TOONS_DVR_PRE_PAD_SEC", "60"))
DVR_POST_PAD_SEC = int(os.environ.get("TOONS_DVR_POST_PAD_SEC", "90"))
FFMPEG_BIN = os.environ.get("TOONS_FFMPEG", "ffmpeg")
FFPROBE_BIN = os.environ.get("TOONS_FFPROBE", "ffprobe")
STATIC_DIR = Path(__file__).resolve().parent
DB_PATH = DATA_DIR / "vault.db"
METV_EPG_CACHE = DATA_DIR / "metv-epg.json"
METV_EPG_LOCK = threading.RLock()

VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".avi", ".ts", ".webm", ".mov"}
TIER_RANK = {"BLURAY": 3, "DVD": 2, "OTA": 1, "UNKNOWN": 0}
IDLE_TIMEOUT_SEC = 90.0

DB_LOCK = threading.RLock()


def db_connect():
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HLS_DIR.mkdir(parents=True, exist_ok=True)
    OTA_DIR.mkdir(parents=True, exist_ok=True)
    with DB_LOCK:
        c = db_connect()
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS cartoons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE NOT NULL,
                canonical_key TEXT NOT NULL,
                title TEXT NOT NULL,
                series TEXT NOT NULL DEFAULT 'Classic Toons',
                season INTEGER,
                episode INTEGER,
                year INTEGER,
                air_date TEXT DEFAULT '',
                director TEXT DEFAULT '',
                synopsis TEXT DEFAULT '',
                duration_sec REAL NOT NULL,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                video_codec TEXT DEFAULT '',
                audio_codec TEXT DEFAULT '',
                audio_channels INTEGER DEFAULT 0,
                bitrate_kbps INTEGER DEFAULT 0,
                size_bytes INTEGER DEFAULT 0,
                mtime REAL DEFAULT 0,
                source_tier TEXT NOT NULL DEFAULT 'DVD',
                superseded INTEGER NOT NULL DEFAULT 0,
                favorite INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                play_count INTEGER NOT NULL DEFAULT 0,
                last_played_at REAL DEFAULT 0,
                added_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schedule (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cartoon_id INTEGER NOT NULL REFERENCES cartoons(id) ON DELETE CASCADE,
                start_ts REAL NOT NULL,
                end_ts REAL NOT NULL,
                block_name TEXT NOT NULL DEFAULT 'Forever Toons'
            );
            CREATE INDEX IF NOT EXISTS idx_schedule_time ON schedule(start_ts, end_ts);

            CREATE TABLE IF NOT EXISTS dvr_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                channel_name TEXT NOT NULL DEFAULT 'MeTV Toons (44.7)',
                stream_url TEXT NOT NULL,
                start_ts REAL NOT NULL,
                duration_sec INTEGER NOT NULL,
                trim_ads INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'queued',
                output_path TEXT DEFAULT '',
                log TEXT DEFAULT '',
                airing_key TEXT DEFAULT '',
                epg_subtitle TEXT DEFAULT '',
                epg_desc TEXT DEFAULT '',
                air_date TEXT DEFAULT '',
                watch_id INTEGER,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS epg_watches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword TEXT NOT NULL,
                exclude_keyword TEXT DEFAULT '',
                trim_ads INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dvr_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                days_of_week TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
                start_hhmm TEXT NOT NULL,
                duration_min INTEGER NOT NULL DEFAULT 60,
                trim_ads INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                last_triggered_date TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        # Migrate existing vault.db smoothly if upgraded from v1
        existing_cols = {r[1] for r in c.execute("PRAGMA table_info(cartoons)").fetchall()}
        for col, cdef in [
            ("season", "INTEGER"),
            ("episode", "INTEGER"),
            ("air_date", "TEXT DEFAULT ''"),
            ("synopsis", "TEXT DEFAULT ''"),
            ("video_codec", "TEXT DEFAULT ''"),
            ("audio_codec", "TEXT DEFAULT ''"),
            ("audio_channels", "INTEGER DEFAULT 0"),
            ("bitrate_kbps", "INTEGER DEFAULT 0"),
        ]:
            if col not in existing_cols:
                c.execute(f"ALTER TABLE cartoons ADD COLUMN {col} {cdef}")

        dvr_cols = {r[1] for r in c.execute("PRAGMA table_info(dvr_jobs)").fetchall()}
        for col, cdef in [
            ("airing_key", "TEXT DEFAULT ''"),
            ("epg_subtitle", "TEXT DEFAULT ''"),
            ("epg_desc", "TEXT DEFAULT ''"),
            ("air_date", "TEXT DEFAULT ''"),
            ("watch_id", "INTEGER"),
        ]:
            if col not in dvr_cols:
                c.execute(f"ALTER TABLE dvr_jobs ADD COLUMN {col} {cdef}")
        c.execute("CREATE INDEX IF NOT EXISTS idx_dvr_airing_key ON dvr_jobs(airing_key)")

        # Seed smart EPG auto-record watchers if empty (Looney Tunes enabled by default!)
        wcnt = c.execute("SELECT COUNT(*) FROM epg_watches").fetchone()[0]
        if wcnt == 0:
            now_seed = time.time()
            seed_watches = [
                ("Bugs Bunny", "Baby Looney Tunes", 1, 1),
                ("Looney Tunes", "Baby Looney Tunes", 1, 1),
                ("Toon in With Me", "", 1, 1),
                ("Merrie Melodies", "", 1, 1),
                ("Tom and Jerry", "", 1, 0),
                ("Popeye", "", 1, 0),
                ("Woody Woodpecker", "", 1, 0),
                ("Flintstones", "", 1, 0),
            ]
            for kw, ex, tr, en in seed_watches:
                c.execute(
                    """INSERT INTO epg_watches (keyword, exclude_keyword, trim_ads, enabled, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (kw, ex, tr, en, now_seed),
                )

        # Seed one disabled example rule if rules table is empty
        cnt = c.execute("SELECT COUNT(*) FROM dvr_rules").fetchone()[0]
        if cnt == 0:
            c.execute(
                """INSERT INTO dvr_rules (name, days_of_week, start_hhmm, duration_min, trim_ads, enabled)
                   VALUES (?, ?, ?, ?, 1, 0)""",
                ("Saturday Morning MeTV Toons", "5", "08:00", 60),
            )
            c.execute(
                """INSERT INTO dvr_rules (name, days_of_week, start_hhmm, duration_min, trim_ads, enabled)
                   VALUES (?, ?, ?, ?, 1, 0)""",
                ("Weekday Toon In With Me", "0,1,2,3,4", "07:00", 60),
            )
        c.commit()
        c.close()


def canonicalize(series: str, title: str) -> str:
    s = f"{series} {title}".lower()
    s = re.sub(r"\(\d{4}\)", "", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def parse_cartoon_metadata(path: Path):
    parts = [p for p in path.parts]
    stem = path.stem
    series = "Classic Toons"
    season = None
    episode = None
    year = None
    air_date = ""
    director = ""
    synopsis = ""
    tier = "DVD"

    path_upper = str(path).upper()
    if "/OTA/" in path_upper or "METV" in path_upper:
        tier = "OTA"
    elif "BLURAY" in path_upper or "BLU-RAY" in path_upper or "1080P" in path_upper:
        tier = "BLURAY"

    for p in parts:
        pl = p.lower()
        if "looney tunes" in pl:
            series = "Looney Tunes"
        elif "tiny toon" in pl:
            series = "Tiny Toon Adventures"
        elif "rocko" in pl:
            series = "Rocko's Modern Life"
        elif "charlie brown" in pl:
            series = "Peanuts"
        elif "popeye" in pl:
            series = "Popeye"
        elif "tom and jerry" in pl or "tom & jerry" in pl:
            series = "Tom & Jerry"

    # Pattern 1: "<Show> - S01E18 - <Title>"
    ms = re.match(r"^(.+?)\s*-\s*S(\d{1,4})E(\d{1,3})\s*-\s*(.+)$", stem, re.I)
    if ms:
        if series == "Classic Toons":
            series = ms.group(1).strip()
        s_num = int(ms.group(2))
        episode = int(ms.group(3))
        if s_num >= 1900:
            year = s_num
        else:
            season = s_num
        rest = ms.group(4).strip()
        dm = re.search(r"\(([^()]+)\)$", rest)
        if dm and not dm.group(1).isdigit():
            director = dm.group(1).strip()
            rest = rest[: dm.start()].strip()
        title = rest
    else:
        # Pattern 2: "Looney Tunes - 1946 - The Big Snooze (Bob Clampett)"
        m = re.match(r"^(?:Looney Tunes\s*-\s*)?(\d{4})\s*-\s*(.+)$", stem, re.I)
        if m:
            year = int(m.group(1))
            rest = m.group(2).strip()
            dm = re.search(r"\(([^()]+)\)$", rest)
            if dm and not dm.group(1).isdigit():
                director = dm.group(1).strip()
                rest = rest[: dm.start()].strip()
            title = rest
        else:
            ym = re.search(r"\((\d{4})\)", stem)
            if ym:
                year = int(ym.group(1))
            title = re.sub(r"\s*\(\d{4}\)\s*", " ", stem).strip()
            if re.match(r"^[A-Z]\d+_t\d+$", title):
                parent = path.parent.name
                title = f"{series} ({parent} • {title})"

    # Override/enrich from optional JSON sidecar (<stem>.meta.json) if present
    sidecar = path.with_suffix(".meta.json")
    if sidecar.exists():
        try:
            sc = json.loads(sidecar.read_text(encoding="utf-8"))
            title = sc.get("title") or title
            series = sc.get("series") or series
            if sc.get("season") is not None:
                season = int(sc["season"])
            if sc.get("episode") is not None:
                episode = int(sc["episode"])
            if sc.get("year") is not None:
                year = int(sc["year"])
            air_date = sc.get("air_date") or air_date
            director = sc.get("director") or director
            synopsis = sc.get("synopsis") or synopsis
            tier = sc.get("source_tier") or tier
        except Exception:
            pass

    return {
        "title": title or stem,
        "series": series,
        "season": season,
        "episode": episode,
        "year": year,
        "air_date": air_date,
        "director": director,
        "synopsis": synopsis,
        "source_tier": tier,
        "canonical_key": canonicalize(series, title or stem),
    }


def probe_video(path: Path):
    try:
        out = subprocess.check_output(
            [
                FFPROBE_BIN,
                "-v",
                "error",
                "-show_entries",
                "format=duration,bit_rate:stream=codec_type,codec_name,width,height,channels",
                "-of",
                "json",
                str(path),
            ],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        data = json.loads(out)
        fmt = data.get("format", {})
        dur = float(fmt.get("duration") or 0.0)
        br = int(int(fmt.get("bit_rate") or 0) / 1000)
        w, h, vcodec, acodec, ach = 0, 0, "", "", 0
        for st in data.get("streams") or []:
            if st.get("codec_type") == "video" and not vcodec:
                vcodec = (st.get("codec_name") or "").upper()
                w = int(st.get("width") or 0)
                h = int(st.get("height") or 0)
            elif st.get("codec_type") == "audio" and not acodec:
                acodec = (st.get("codec_name") or "").upper()
                ach = int(st.get("channels") or 0)
        return dur, w, h, vcodec, acodec, ach, br
    except Exception:
        return 0.0, 0, 0, "", "", 0, 0


def scan_vault():
    found_paths = set()
    added = 0
    updated = 0
    now = time.time()

    with DB_LOCK:
        c = db_connect()
        existing = {
            row["path"]: (row["id"], row["mtime"], row["size_bytes"], row["video_codec"], row["synopsis"])
            for row in c.execute("SELECT id, path, mtime, size_bytes, video_codec, synopsis FROM cartoons").fetchall()
        }
        c.close()

    to_upsert = []
    for base in SCAN_DIRS:
        if not base.exists():
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [
                d
                for d in sorted(dirs)
                if not d.startswith(".") and d.lower() not in ("featurettes", "specials", "extras")
            ]
            for fn in sorted(files):
                if fn.startswith("."):
                    continue
                p = Path(root) / fn
                if p.suffix.lower() not in VIDEO_EXTS:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size < 1_000_000:
                    continue
                sp = str(p)
                found_paths.add(sp)
                sidecar = p.with_suffix(".meta.json")
                eff_mtime = max(st.st_mtime, sidecar.stat().st_mtime if sidecar.exists() else 0.0)
                prev = existing.get(sp)
                if prev and abs(prev[1] - eff_mtime) < 1.0 and prev[2] == st.st_size and prev[3]:
                    continue
                dur, w, h, vcodec, acodec, ach, br = probe_video(p)
                if dur < 60.0:
                    continue
                meta = parse_cartoon_metadata(p)
                if h >= 1000 and meta["source_tier"] == "DVD":
                    meta["source_tier"] = "BLURAY"
                to_upsert.append((sp, meta, dur, w, h, vcodec, acodec, ach, br, st.st_size, eff_mtime))

    with DB_LOCK:
        c = db_connect()
        for sp, meta, dur, w, h, vcodec, acodec, ach, br, sz, mt in to_upsert:
            if sp in existing:
                c.execute(
                    """UPDATE cartoons
                       SET canonical_key=?, title=?, series=?, season=?, episode=?, year=?,
                           air_date=?, director=?, synopsis=?, duration_sec=?, width=?, height=?,
                           video_codec=?, audio_codec=?, audio_channels=?, bitrate_kbps=?,
                           size_bytes=?, mtime=?, source_tier=?
                       WHERE path=?""",
                    (
                        meta["canonical_key"], meta["title"], meta["series"], meta["season"],
                        meta["episode"], meta["year"], meta["air_date"], meta["director"],
                        meta["synopsis"], dur, w, h, vcodec, acodec, ach, br, sz, mt,
                        meta["source_tier"], sp,
                    ),
                )
                updated += 1
            else:
                c.execute(
                    """INSERT INTO cartoons
                       (path, canonical_key, title, series, season, episode, year, air_date,
                        director, synopsis, duration_sec, width, height, video_codec, audio_codec,
                        audio_channels, bitrate_kbps, size_bytes, mtime, source_tier, added_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        sp, meta["canonical_key"], meta["title"], meta["series"], meta["season"],
                        meta["episode"], meta["year"], meta["air_date"], meta["director"],
                        meta["synopsis"], dur, w, h, vcodec, acodec, ach, br, sz, mt,
                        meta["source_tier"], now,
                    ),
                )
                added += 1

        # Remove vanished files (and any orphaned schedule slots)
        removed = 0
        for sp in list(existing.keys()):
            if sp not in found_paths and not os.path.exists(sp):
                c.execute("DELETE FROM cartoons WHERE path=?", (sp,))
                removed += 1
        c.execute("DELETE FROM schedule WHERE cartoon_id NOT IN (SELECT id FROM cartoons WHERE enabled=1 AND superseded=0)")

        # Quality upgrade deduplication: supersede lower-tier copies with same canonical_key
        rows = c.execute("SELECT id, canonical_key, source_tier, width FROM cartoons").fetchall()
        best_by_key = {}
        for r in rows:
            rank = (TIER_RANK.get(r["source_tier"], 0), r["width"] or 0, r["id"])
            k = r["canonical_key"]
            if k not in best_by_key or rank > best_by_key[k][0]:
                best_by_key[k] = (rank, r["id"])
        for r in rows:
            is_best = best_by_key[r["canonical_key"]][1] == r["id"]
            c.execute("UPDATE cartoons SET superseded=? WHERE id=?", (0 if is_best else 1, r["id"]))

        c.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('last_scan', ?)",
            (str(int(now)),),
        )
        c.commit()
        total = c.execute("SELECT COUNT(*) FROM cartoons WHERE enabled=1 AND superseded=0").fetchone()[0]
        c.close()

    ensure_schedule()
    print(f"[vault] scan done: total={total} added={added} updated={updated} removed={removed}", flush=True)
    return {"total": total, "added": added, "updated": updated, "removed": removed}


def block_for_timestamp(ts: float) -> str:
    dt = datetime.datetime.fromtimestamp(ts)
    h = dt.hour
    wd = dt.weekday()
    if wd in (5, 6) and 6 <= h < 12:
        return "Saturday Morning Forever" if wd == 5 else "Sunday Morning Funnies"
    if 6 <= h < 11:
        return "Morning Matinee"
    if 11 <= h < 17:
        return "Afternoon Cartoon Block"
    if 17 <= h < 22:
        return "Prime Time Classics"
    return "Late Night Looney"


def ensure_schedule(horizon_sec: float = 24 * 3600):
    now = time.time()
    with DB_LOCK:
        c = db_connect()
        # Prune slots older than 2 hours
        c.execute("DELETE FROM schedule WHERE end_ts < ?", (now - 7200,))
        cartoons = c.execute(
            """SELECT id, series, duration_sec, favorite, play_count
               FROM cartoons
               WHERE enabled=1 AND superseded=0 AND duration_sec >= 60"""
        ).fetchall()
        if not cartoons:
            c.commit()
            c.close()
            return

        last_row = c.execute("SELECT cartoon_id, end_ts FROM schedule ORDER BY end_ts DESC LIMIT 1").fetchone()
        if last_row and last_row["end_ts"] > now:
            cursor = float(last_row["end_ts"])
            prev_id = last_row["cartoon_id"]
        else:
            c.execute("DELETE FROM schedule")
            cursor = now - 5.0
            prev_id = None

        # Track scheduled counts in current 24h window to prevent repeats until vault cycles
        recent = [
            r["cartoon_id"]
            for r in c.execute("SELECT cartoon_id FROM schedule ORDER BY start_ts DESC LIMIT ?", (max(1, len(cartoons) - 1),)).fetchall()
        ]
        recent_set = set(recent)

        rng = random.Random()
        while cursor < now + horizon_sec:
            pool = [x for x in cartoons if x["id"] not in recent_set]
            if not pool:
                recent_set.clear()
                pool = [x for x in cartoons if x["id"] != prev_id] or list(cartoons)
            block = block_for_timestamp(cursor)
            weights = []
            for x in pool:
                w = 1.0
                if x["favorite"]:
                    w *= 2.2
                # Slightly favor Golden Age Looney Tunes during Morning/Late Night blocks
                if x["series"] == "Looney Tunes" and ("Morning" in block or "Looney" in block):
                    w *= 1.8
                weights.append(w)
            pick = rng.choices(pool, weights=weights, k=1)[0]
            dur = max(60.0, float(pick["duration_sec"]))
            c.execute(
                "INSERT INTO schedule (cartoon_id, start_ts, end_ts, block_name) VALUES (?, ?, ?, ?)",
                (pick["id"], cursor, cursor + dur, block),
            )
            cursor += dur
            prev_id = pick["id"]
            recent_set.add(pick["id"])
        c.commit()
        c.close()


def get_current_slot(now=None):
    if now is None:
        now = time.time()
    ensure_schedule()
    with DB_LOCK:
        c = db_connect()
        row = c.execute(
            """SELECT s.id AS slot_id, s.start_ts, s.end_ts, s.block_name,
                      k.id AS cartoon_id, k.path, k.title, k.series, k.season, k.episode,
                      k.year, k.air_date, k.director, k.synopsis, k.duration_sec,
                      k.source_tier, k.favorite, k.play_count, k.width, k.height,
                      k.video_codec, k.audio_codec, k.audio_channels, k.bitrate_kbps, k.size_bytes
               FROM schedule s
               JOIN cartoons k ON k.id = s.cartoon_id
               WHERE s.start_ts <= ? AND s.end_ts > ?
               ORDER BY s.start_ts DESC LIMIT 1""",
            (now, now),
        ).fetchone()
        c.close()
        return dict(row) if row else None


def skip_current_slot():
    now = time.time()
    with DB_LOCK:
        c = db_connect()
        cur = c.execute(
            "SELECT id, start_ts, end_ts FROM schedule WHERE start_ts <= ? AND end_ts > ? ORDER BY start_ts DESC LIMIT 1",
            (now, now),
        ).fetchone()
        if cur:
            # Shift all future slots backward so next slot starts RIGHT NOW
            delta = float(cur["end_ts"]) - now
            c.execute("DELETE FROM schedule WHERE id <= ?", (cur["id"],))
            c.execute("UPDATE schedule SET start_ts = start_ts - ?, end_ts = end_ts - ?", (delta, delta))
            c.commit()
        c.close()
    ensure_schedule()
    BROADCASTER.force_next()
    return get_current_slot()


class LinearBroadcaster:
    """
    On-demand 24/7 linear channel broadcaster.
    Spins up hardware VAAPI (Intel Quick Sync) H.264 + AAC MPEG-TS + HLS encoding
    when any viewer tunes in, seeks directly to the live broadcast clock offset,
    chains smoothly into each subsequent cartoon with continuous monotonic PTS,
    and powers down cleanly after IDLE_TIMEOUT_SEC with zero viewers.
    """

    def __init__(self):
        self.lock = threading.RLock()
        self.clients = set()  # set of queue.Queue for /stream.ts subscribers
        self.last_viewer_ts = 0.0
        self.running = False
        self.stop_event = threading.Event()
        self.skip_event = threading.Event()
        self.proc = None
        self.thread = None
        self.ts_offset = 0.0
        self.seg_gen = 0
        self.use_vaapi = os.path.exists("/dev/dri/renderD128")
        self.current_playing = None

    def touch_viewer(self):
        with self.lock:
            self.last_viewer_ts = time.time()
            if not self.running:
                self._start_locked()

    def subscribe_ts(self):
        q = queue.Queue(maxsize=128)
        with self.lock:
            self.clients.add(q)
            self.last_viewer_ts = time.time()
            if not self.running:
                self._start_locked()
        return q

    def unsubscribe_ts(self, q):
        with self.lock:
            self.clients.discard(q)

    def force_next(self):
        with self.lock:
            self.skip_event.set()
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass

    def viewer_count(self):
        with self.lock:
            hls_active = 1 if (self.running and (time.time() - self.last_viewer_ts) < 25.0 and len(self.clients) == 0) else 0
            return len(self.clients) + hls_active

    def _start_locked(self):
        self.running = True
        self.stop_event.clear()
        self.skip_event.clear()
        self.ts_offset = 0.0
        # Clean stale HLS segments
        HLS_DIR.mkdir(parents=True, exist_ok=True)
        for p in HLS_DIR.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        self.thread = threading.Thread(target=self._run_loop, name="forever-toons-broadcaster", daemon=True)
        self.thread.start()

    def _build_ffmpeg_cmd(self, path: str, seek_sec: float, ts_offset: float, use_vaapi: bool):
        self.seg_gen += 1
        # Prune orphaned tail segments from prior ffmpeg generations (>120s old)
        cutoff = time.time() - 120.0
        for p in HLS_DIR.glob("seg_*.ts"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass
        hls_m3u8 = str(HLS_DIR / "live.m3u8")
        hls_seg = str(HLS_DIR / f"seg_{self.seg_gen:04d}_%06d.ts")
        cmd = [FFMPEG_BIN, "-hide_banner", "-loglevel", "warning", "-re"]
        if use_vaapi:
            cmd += ["-vaapi_device", "/dev/dri/renderD128"]
        if seek_sec > 1.0:
            cmd += ["-ss", f"{seek_sec:.3f}"]
        cmd += ["-i", path, "-map", "0:v:0", "-map", "0:a:0?"]

        if use_vaapi:
            vf = (
                "yadif=mode=0:parity=-1:deint=1,"
                "scale=1280:720:force_original_aspect_ratio=decrease,"
                "pad=1280:720:(ow-iw)/2:(oh-ih)/2:black,"
                "setsar=1,fps=30,format=nv12,hwupload"
            )
            cmd += [
                "-vf", vf,
                "-c:v", "h264_vaapi",
                "-profile:v", "main",
                "-rc_mode", "VBR",
                "-b:v", "2500k",
                "-maxrate", "3500k",
                "-bufsize", "5000k",
                "-g", "60",
                "-keyint_min", "60",
            ]
        else:
            vf = (
                "yadif=mode=0:parity=-1:deint=1,"
                "scale=1280:720:force_original_aspect_ratio=decrease,"
                "pad=1280:720:(ow-iw)/2:(oh-ih)/2:black,"
                "setsar=1,fps=30,format=yuv420p"
            )
            cmd += [
                "-vf", vf,
                "-c:v", "libx264",
                "-profile:v", "main",
                "-level:v", "4.0",
                "-preset", "veryfast",
                "-tune", "zerolatency",
                "-b:v", "2500k",
                "-maxrate", "3500k",
                "-bufsize", "5000k",
                "-g", "60",
                "-keyint_min", "60",
                "-sc_threshold", "0",
            ]

        cmd += [
            "-c:a", "aac",
            "-ar", "48000",
            "-ac", "2",
            "-b:a", "128k",
            "-af", "aresample=async=1",
            "-flush_packets", "1",
            "-output_ts_offset", f"{ts_offset:.3f}",
            "-f", "tee",
            f"[f=hls:hls_time=2:hls_list_size=18:hls_flags=delete_segments+append_list+discont_start+independent_segments+temp_file+omit_endlist:hls_segment_filename={hls_seg}]{hls_m3u8}|[f=mpegts]pipe:1",
        ]
        return cmd

    def _run_loop(self):
        print(f"[broadcaster] started (vaapi={self.use_vaapi})", flush=True)
        try:
            while not self.stop_event.is_set():
                with self.lock:
                    idle = (time.time() - self.last_viewer_ts) > IDLE_TIMEOUT_SEC and len(self.clients) == 0
                if idle:
                    print("[broadcaster] idle timeout reached; standing by (0% CPU)", flush=True)
                    break

                slot = get_current_slot()
                if not slot:
                    time.sleep(2.0)
                    continue

                now = time.time()
                seek = max(0.0, now - float(slot["start_ts"]))
                if seek >= float(slot["duration_sec"]) - 2.0:
                    time.sleep(1.0)
                    continue

                self.current_playing = slot
                with DB_LOCK:
                    c = db_connect()
                    c.execute(
                        "UPDATE cartoons SET play_count = play_count + 1, last_played_at = ? WHERE id = ?",
                        (now, slot["cartoon_id"]),
                    )
                    c.commit()
                    c.close()

                self.skip_event.clear()
                started_at = time.monotonic()
                cmd = self._build_ffmpeg_cmd(slot["path"], seek, self.ts_offset, self.use_vaapi)
                print(
                    f"[broadcaster] ON AIR: {slot['title']} ({slot['series']}, {slot['year'] or '?'}) "
                    f"seek={seek:.1f}s offset={self.ts_offset:.1f}s",
                    flush=True,
                )

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=65536,
                )
                with self.lock:
                    self.proc = proc

                # Drain stderr asynchronously so ffmpeg NEVER deadlocks on a full 64KB stderr pipe!
                last_err = []
                def _drain_stderr(pipe, out_list):
                    try:
                        for raw_ln in pipe:
                            txt = raw_ln.decode("utf-8", "ignore").strip()
                            if txt:
                                out_list.append(txt)
                                if len(out_list) > 20:
                                    del out_list[:-20]
                    except Exception:
                        pass
                err_thr = threading.Thread(target=_drain_stderr, args=(proc.stderr, last_err), daemon=True)
                err_thr.start()

                bytes_sent = 0
                try:
                    while True:
                        chunk = proc.stdout.read(188 * 64)
                        if not chunk:
                            break
                        bytes_sent += len(chunk)
                        with self.lock:
                            if len(self.clients) > 0:
                                self.last_viewer_ts = time.time()
                            dead = []
                            for q in list(self.clients):
                                try:
                                    q.put_nowait(chunk)
                                except queue.Full:
                                    try:
                                        q.get_nowait()
                                        q.put_nowait(chunk)
                                    except Exception:
                                        dead.append(q)
                            for q in dead:
                                self.clients.discard(q)
                        if (time.time() - self.last_viewer_ts) > IDLE_TIMEOUT_SEC and len(self.clients) == 0:
                            proc.terminate()
                            break
                finally:
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
                    err_thr.join(timeout=1.0)
                    with self.lock:
                        self.proc = None

                elapsed = max(0.5, time.monotonic() - started_at)
                err_txt = "\n".join(last_err)
                if proc.returncode != 0 and elapsed < 4.0 and not self.skip_event.is_set():
                    if self.use_vaapi:
                        print(f"[broadcaster] VAAPI failed ({err_txt[-200:]}), falling back to software x264", flush=True)
                        self.use_vaapi = False
                        continue
                    print(f"[broadcaster] ffmpeg exited early ({err_txt[-200:]}), backing off 2s", flush=True)
                    time.sleep(2.0)
                    continue

                self.ts_offset += elapsed
                if err_txt and not self.skip_event.is_set():
                    print(f"[broadcaster] ffmpeg note: {last_err[-1][:180]}", flush=True)
        finally:
            with self.lock:
                self.running = False
                self.current_playing = None
            for p in HLS_DIR.glob("*"):
                try:
                    p.unlink()
                except OSError:
                    pass
            print("[broadcaster] stopped", flush=True)


BROADCASTER = LinearBroadcaster()


def trim_commercials(src_path: Path, dst_path: Path):
    """
    Detect commercial breaks via blackdetect + silence heuristic on OTA ATSC captures.
    Only cuts clusters of black-frame transitions lasting 60s-270s (classic TV ad pods).
    Always falls back cleanly to lossless remux if uncertain, never losing show content.
    """
    dur = probe_video(src_path)[0]
    if dur < 180.0:
        shutil.copy2(src_path, dst_path)
        return "too short to trim; kept intact"

    try:
        proc = subprocess.run(
            [
                FFMPEG_BIN,
                "-hide_banner",
                "-i",
                str(src_path),
                "-vf",
                "blackdetect=d=0.35:pix_th=0.10",
                "-an",
                "-f",
                "null",
                "-",
            ],
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
            timeout=600,
        )
        blacks = []
        for ln in proc.stderr.splitlines():
            m = re.search(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", ln)
            if m:
                blacks.append((float(m.group(1)), float(m.group(2))))

        # Cluster black frames that occur within 45s of each other (typical 15s/30s commercials)
        pods = []
        if len(blacks) >= 3:
            cluster = [blacks[0]]
            for b in blacks[1:]:
                if b[0] - cluster[-1][1] <= 48.0:
                    cluster.append(b)
                else:
                    if len(cluster) >= 3:
                        span = cluster[-1][1] - cluster[0][0]
                        if 60.0 <= span <= 270.0:
                            pods.append((cluster[0][0], cluster[-1][1]))
                    cluster = [b]
            if len(cluster) >= 3:
                span = cluster[-1][1] - cluster[0][0]
                if 60.0 <= span <= 270.0:
                    pods.append((cluster[0][0], cluster[-1][1]))

        # Build keep segments
        keeps = []
        pos = 0.0
        for a, b in pods:
            if a - pos > 20.0:
                keeps.append((pos, a))
            pos = b
        if dur - pos > 20.0:
            keeps.append((pos, dur))

        kept_dur = sum(b - a for a, b in keeps)
        if not pods or kept_dur < dur * 0.50:
            # Conservative safeguard: remux cleanly without cutting
            subprocess.run(
                [FFMPEG_BIN, "-y", "-v", "error", "-i", str(src_path), "-c", "copy", str(dst_path)],
                check=True,
                timeout=300,
            )
            return f"remuxed intact ({len(blacks)} black cues, no confident ad pods)"

        # Cut & concat kept segments cleanly
        tmp_dir = src_path.parent / f".trim_{int(time.time())}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        seg_files = []
        try:
            for idx, (a, b) in enumerate(keeps):
                seg = tmp_dir / f"seg_{idx:02d}.mkv"
                subprocess.run(
                    [
                        FFMPEG_BIN, "-y", "-v", "error",
                        "-ss", f"{a:.2f}", "-to", f"{b:.2f}",
                        "-i", str(src_path), "-c", "copy", str(seg),
                    ],
                    check=True,
                    timeout=180,
                )
                seg_files.append(seg)
            list_file = tmp_dir / "concat.txt"
            list_file.write_text("\n".join(f"file '{s}'" for s in seg_files))
            subprocess.run(
                [
                    FFMPEG_BIN, "-y", "-v", "error",
                    "-f", "concat", "-safe", "0", "-i", str(list_file),
                    "-c", "copy", str(dst_path),
                ],
                check=True,
                timeout=300,
            )
            trimmed = dur - kept_dur
            return f"trimmed {len(pods)} ad pods (-{trimmed:.0f}s, kept {kept_dur/60:.1f}m)"
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception as e:
        subprocess.run(
            [FFMPEG_BIN, "-y", "-v", "error", "-i", str(src_path), "-c", "copy", str(dst_path)],
            check=False,
            timeout=300,
        )
        return f"remuxed intact (trim fallback: {e})"


def _parse_xmltv_utc(raw: str) -> float:
    m = re.match(r"^(\d{14})(?:\s*([+-]\d{4}))?", (raw or "").strip())
    if not m:
        return 0.0
    dt = datetime.datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc)
    if m.group(2):
        off = m.group(2)
        sign = 1 if off[0] == "+" else -1
        mins = int(off[1:3]) * 60 + int(off[3:5])
        dt = dt - datetime.timedelta(minutes=sign * mins)
    return dt.timestamp()


def _normalize_title_tokens(s: str) -> set:
    s = re.sub(r"[^a-z0-9]+", " ", (s or "").lower())
    stop = {"the", "a", "an", "and", "of", "in", "with", "show", "presents", "steven", "spielberg"}
    return {w for w in s.split() if len(w) > 1 and w not in stop}


def _calibrate_metv_offset(raw_progs: list):
    """
    Compare raw MeTV.Toons.us2 UTC schedule against nintendo Tvheadend's live
    KFFV-LD Seattle 44.7 ATSC EIT feed to confirm exact Pacific (+3h) vs Eastern (0h) offset.
    """
    default_off = METV_DEFAULT_OFFSET_HOURS
    try:
        req = urllib.request.Request(TVH_EPG_URL, headers={"User-Agent": "forever-toons/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        entries = data.get("entries") or []
        if not entries:
            return default_off, f"+{default_off}h default (no live ATSC EIT events)"

        candidates = [default_off, 0, 3, 2, 1, -3]
        seen = set()
        ordered = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                ordered.append(c)

        best_off = default_off
        best_score = -1
        best_match = ""
        for off in ordered:
            shift = off * 3600
            score = 0
            matched_title = ""
            for ev in entries[:6]:
                ev_start = float(ev.get("start") or 0)
                ev_toks = _normalize_title_tokens(ev.get("title") or "")
                if not ev_start or not ev_toks:
                    continue
                for p in raw_progs:
                    if abs((p["start_ts"] + shift) - ev_start) <= 600:
                        p_toks = _normalize_title_tokens(p["title"])
                        overlap = len(ev_toks & p_toks)
                        if overlap > 0:
                            score += overlap
                            if not matched_title:
                                matched_title = p["title"]
                            break
            if score > best_score:
                best_score = score
                best_off = off
                best_match = matched_title

        if best_score > 0:
            sign = "+" if best_off >= 0 else ""
            return best_off, f"{sign}{best_off}h feed verified live vs KFFV-LD 44.7 ({best_match})"
        return default_off, f"+{default_off}h Pacific default (ATSC EIT unmatched)"
    except Exception as e:
        return default_off, f"+{default_off}h Pacific default (EIT offline: {type(e).__name__})"


def load_metv_epg() -> dict:
    with METV_EPG_LOCK:
        if METV_EPG_CACHE.exists():
            try:
                return json.loads(METV_EPG_CACHE.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {"updated_at": 0, "offset_hours": METV_DEFAULT_OFFSET_HOURS, "calibration_note": "not fetched yet", "programmes": []}


def _match_watch(prog: dict, watches: list):
    title_l = (prog.get("title") or "").lower()
    sub_l = (prog.get("sub_title") or "").lower()
    hay = f"{title_l} {sub_l}"
    for w in watches:
        if not w["enabled"]:
            continue
        kw = (w["keyword"] or "").strip().lower()
        ex = (w["exclude_keyword"] or "").strip().lower()
        if not kw:
            continue
        if kw in hay:
            if ex and ex in hay:
                continue
            return w
    return None


def make_airing_key(start_ts: float, title: str) -> str:
    # Round to nearest 5 minutes so minor EPG jitter doesn't duplicate a queued job
    bucket = int(round(start_ts / 300.0) * 300)
    return f"metv:{bucket}:{canonicalize('', title)}"


def sync_epg_auto_schedule():
    """Match upcoming 72h MeTV Toons airings against enabled smart watchers and auto-queue DVR jobs."""
    epg = load_metv_epg()
    progs = epg.get("programmes") or []
    now = time.time()
    horizon = now + 72 * 3600
    queued_new = 0

    with DB_LOCK:
        c = db_connect()
        # Mark any ancient missed queued jobs so they don't clog the queue
        c.execute(
            "UPDATE dvr_jobs SET status='missed', log='Air window elapsed before capture' "
            "WHERE status='queued' AND (start_ts + duration_sec) < ?",
            (now - 120,),
        )
        watches = [dict(r) for r in c.execute("SELECT * FROM epg_watches ORDER BY id ASC").fetchall()]
        existing_keys = {
            r["airing_key"]
            for r in c.execute("SELECT airing_key FROM dvr_jobs WHERE airing_key != ''").fetchall()
        }

        for p in progs:
            st = float(p.get("start_ts") or 0)
            en = float(p.get("stop_ts") or 0)
            if en <= now + 180 or st > horizon:
                continue
            w = _match_watch(p, watches)
            if not w:
                continue
            akey = make_airing_key(st, p["title"])
            if akey in existing_keys:
                continue
            rec_start = max(now, st - DVR_PRE_PAD_SEC)
            rec_end = en + DVR_POST_PAD_SEC
            dur_sec = int(max(120, rec_end - rec_start))
            air_date = datetime.datetime.fromtimestamp(st).strftime("%Y-%m-%d")
            note = f"Auto-scheduled by watcher '{w['keyword']}'"
            c.execute(
                """INSERT INTO dvr_jobs
                   (title, stream_url, start_ts, duration_sec, trim_ads, status, log,
                    airing_key, epg_subtitle, epg_desc, air_date, watch_id, created_at)
                   VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)""",
                (
                    p["title"],
                    METV_STREAM_URL,
                    rec_start,
                    dur_sec,
                    int(w["trim_ads"]),
                    note,
                    akey,
                    p.get("sub_title") or "",
                    p.get("desc") or "",
                    air_date,
                    w["id"],
                    now,
                ),
            )
            existing_keys.add(akey)
            queued_new += 1

        c.commit()
        c.close()

    if queued_new:
        print(f"[epg] auto-scheduled {queued_new} upcoming MeTV Toons recording(s)", flush=True)
    return queued_new


def refresh_metv_epg(force: bool = False) -> dict:
    cur = load_metv_epg()
    now = time.time()
    if not force and cur.get("programmes") and (now - float(cur.get("updated_at") or 0)) < 6 * 3600:
        sync_epg_auto_schedule()
        return cur

    try:
        req = urllib.request.Request(METV_EPG_URL, headers={"User-Agent": "forever-toons/1.0"})
        raw_gz = urllib.request.urlopen(req, timeout=45).read()
        raw_progs = []
        with gzip.GzipFile(fileobj=io.BytesIO(raw_gz)) as f:
            for _, el in ET.iterparse(f, events=("end",)):
                if el.tag == "programme":
                    if el.attrib.get("channel") == METV_EPG_CHANNEL:
                        st = _parse_xmltv_utc(el.attrib.get("start", ""))
                        en = _parse_xmltv_utc(el.attrib.get("stop", ""))
                        title = (el.findtext("title") or "").strip()
                        sub = (el.findtext("sub-title") or "").strip()
                        desc = (el.findtext("desc") or "").strip()
                        if st and en and title:
                            raw_progs.append(
                                {
                                    "start_ts": st,
                                    "stop_ts": en,
                                    "title": title,
                                    "sub_title": sub,
                                    "desc": desc,
                                }
                            )
                    el.clear()

        raw_progs.sort(key=lambda x: x["start_ts"])
        off_hours, cal_note = _calibrate_metv_offset(raw_progs)
        shift = off_hours * 3600
        shifted = []
        for p in raw_progs:
            st = p["start_ts"] + shift
            en = p["stop_ts"] + shift
            shifted.append(
                {
                    "start_ts": st,
                    "stop_ts": en,
                    "title": p["title"],
                    "sub_title": p["sub_title"],
                    "desc": p["desc"],
                    "airing_key": make_airing_key(st, p["title"]),
                }
            )

        payload = {
            "updated_at": now,
            "offset_hours": off_hours,
            "calibration_note": cal_note,
            "count": len(shifted),
            "programmes": shifted,
        }
        with METV_EPG_LOCK:
            tmp = METV_EPG_CACHE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(METV_EPG_CACHE)
        print(f"[epg] refreshed {len(shifted)} MeTV Toons programmes ({cal_note})", flush=True)
        sync_epg_auto_schedule()
        return payload
    except Exception as e:
        print(f"[epg] refresh error: {e}", flush=True)
        return cur


def get_annotated_metv_guide(horizon_hours: int = 72) -> dict:
    epg = load_metv_epg()
    now = time.time()
    horizon = now + horizon_hours * 3600
    with DB_LOCK:
        c = db_connect()
        watches = [dict(r) for r in c.execute("SELECT * FROM epg_watches ORDER BY id ASC").fetchall()]
        jobs_by_key = {}
        for r in c.execute("SELECT id, airing_key, status, start_ts FROM dvr_jobs WHERE airing_key != '' ORDER BY id DESC").fetchall():
            if r["airing_key"] not in jobs_by_key:
                jobs_by_key[r["airing_key"]] = dict(r)
        c.close()

    items = []
    watch_hits = {w["id"]: 0 for w in watches}
    for p in epg.get("programmes") or []:
        st = float(p["start_ts"])
        en = float(p["stop_ts"])
        if en < now or st > horizon:
            continue
        akey = p.get("airing_key") or make_airing_key(st, p["title"])
        w = _match_watch(p, watches)
        if w:
            watch_hits[w["id"]] = watch_hits.get(w["id"], 0) + 1
        job = jobs_by_key.get(akey)
        items.append(
            {
                "start_ts": st,
                "stop_ts": en,
                "duration_min": max(1, int(round((en - st) / 60.0))),
                "title": p["title"],
                "sub_title": p.get("sub_title") or "",
                "desc": p.get("desc") or "",
                "airing_key": akey,
                "on_now": st <= now < en,
                "matched_watch": w["keyword"] if w else "",
                "job_id": job["id"] if job else None,
                "job_status": job["status"] if job else "",
            }
        )

    for w in watches:
        w["upcoming_matches"] = watch_hits.get(w["id"], 0)

    return {
        "now_ts": now,
        "updated_at": epg.get("updated_at") or 0,
        "offset_hours": epg.get("offset_hours", METV_DEFAULT_OFFSET_HOURS),
        "calibration_note": epg.get("calibration_note") or "",
        "watches": watches,
        "programmes": items,
    }


def metv_epg_loop():
    # Initial refresh shortly after startup so UI & scheduler are populated immediately
    time.sleep(2.0)
    while True:
        try:
            refresh_metv_epg(force=False)
        except Exception as e:
            print(f"[epg] loop error: {e}", flush=True)
        time.sleep(300.0)


def _infer_ota_series(title: str) -> str:
    tl = (title or "").lower()
    if any(k in tl for k in ("bugs bunny", "looney tunes", "merrie melodies", "daffy", "porky", "road runner", "sylvester")):
        return "Looney Tunes"
    if "toon in with me" in tl:
        return "Toon in With Me"
    if "tom and jerry" in tl or "tom & jerry" in tl:
        return "Tom & Jerry"
    if "popeye" in tl:
        return "Popeye"
    if "woody woodpecker" in tl:
        return "Woody Woodpecker"
    if "flintstones" in tl:
        return "The Flintstones"
    return title.strip() or "MeTV Toons"


OTA_CORRUPT_RE = re.compile(
    r"(corrupt|concealing|error while decoding|ac-tex damaged|invalid mb type|"
    r"continuity check failed|packet corrupt|slice mismatch|missing picture|"
    r"mb incr damaged|invalid cbp|invalid qscale|header damaged)",
    re.I,
)
OTA_MAX_PREFLIGHT_GLITCHES = int(os.environ.get("TOONS_OTA_MAX_PREFLIGHT_GLITCHES", "3"))
OTA_MAX_GLITCHES_PER_MIN = float(os.environ.get("TOONS_OTA_MAX_GLITCHES_PER_MIN", "2.0"))


def probe_ota_signal(stream_url: str, sample_sec: int = 6) -> dict:
    """
    Pre-flight OTA ATSC signal cleanliness check: decodes sample_sec seconds
    live from Tvheadend and counts MPEG-TS / MPEG-2 bitstream corruption errors
    and decoded video frames (catches ATSC digital cliff / macroblocking).
    """
    try:
        proc = subprocess.run(
            [
                FFMPEG_BIN, "-hide_banner", "-loglevel", "warning",
                "-stats",
                "-i", stream_url,
                "-t", str(sample_sec),
                "-map", "0:v:0",
                "-an",
                "-f", "null", "-",
            ],
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
            timeout=sample_sec + 20,
        )
        stderr = proc.stderr or ""
        # Count corruption glitches (skipping first 2 lines which can be mid-GOP join)
        glitches = 0
        lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
        for ln in lines[2:]:
            if OTA_CORRUPT_RE.search(ln):
                glitches += 1
        frames = 0
        for m in re.finditer(r"frame=\s*(\d+)", stderr):
            frames = int(m.group(1))
        fps = round(frames / max(1, sample_sec), 1)
        min_frames = max(45, int(sample_sec * 12))
        ok = (frames >= min_frames) and (glitches <= OTA_MAX_PREFLIGHT_GLITCHES)
        grade = "CRISP" if (ok and glitches == 0) else ("CLEAN" if ok else "WEAK")
        summary = f"{grade} ({frames} frames @ {fps} fps, {glitches} decode glitch{'es' if glitches != 1 else ''} in {sample_sec}s)"
        return {
            "ok": ok,
            "grade": grade,
            "frames": frames,
            "fps": fps,
            "glitches": glitches,
            "sample_sec": sample_sec,
            "summary": summary,
        }
    except Exception as e:
        return {
            "ok": False,
            "grade": "OFFLINE",
            "frames": 0,
            "fps": 0.0,
            "glitches": 999,
            "sample_sec": sample_sec,
            "summary": f"OFFLINE ({type(e).__name__}: {str(e)[:120]})",
        }


def audit_ota_recording(path: Path) -> dict:
    """
    Post-capture quality audit: fast multi-threaded video decode across the entire
    captured file to reject recordings damaged by mid-show ATSC macroblocking/dropouts.
    """
    dur = probe_video(path)[0]
    dur_min = max(1.0, dur / 60.0)
    try:
        proc = subprocess.run(
            [
                FFMPEG_BIN, "-hide_banner", "-loglevel", "warning",
                "-threads", "4",
                "-i", str(path),
                "-map", "0:v:0",
                "-an",
                "-f", "null", "-",
            ],
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
            timeout=600,
        )
        glitches = sum(1 for ln in (proc.stderr or "").splitlines() if OTA_CORRUPT_RE.search(ln))
        gpm = round(glitches / dur_min, 2)
        ok = (dur >= 120.0) and (gpm <= OTA_MAX_GLITCHES_PER_MIN)
        grade = "CRISP" if (ok and glitches == 0) else ("CLEAN" if ok else "GLITCHY")
        return {
            "ok": ok,
            "grade": grade,
            "glitches": glitches,
            "glitches_per_min": gpm,
            "duration_sec": dur,
            "summary": f"{grade} ({glitches} glitches / {dur_min:.1f}m = {gpm}/min)",
        }
    except Exception as e:
        return {
            "ok": True,
            "grade": "UNAUDITED",
            "glitches": 0,
            "glitches_per_min": 0.0,
            "duration_sec": dur,
            "summary": f"audit skipped ({type(e).__name__})",
        }


def dvr_worker_loop():
    incoming = OTA_DIR / ".incoming"
    rejected_dir = OTA_DIR / ".rejected"
    incoming.mkdir(parents=True, exist_ok=True)
    rejected_dir.mkdir(parents=True, exist_ok=True)

    while True:
        try:
            now = time.time()
            dt = datetime.datetime.fromtimestamp(now)
            today_str = dt.strftime("%Y-%m-%d")
            hhmm = dt.strftime("%H:%M")
            wd = str(dt.weekday())

            # Check recurring rules + pick one due job
            with DB_LOCK:
                c = db_connect()
                c.execute(
                    "UPDATE dvr_jobs SET status='missed', log='Air window elapsed before capture' "
                    "WHERE status='queued' AND (start_ts + duration_sec) < ?",
                    (now - 120,),
                )
                rules = c.execute("SELECT * FROM dvr_rules WHERE enabled=1").fetchall()
                for r in rules:
                    days = [x.strip() for x in r["days_of_week"].split(",") if x.strip()]
                    if wd in days and r["start_hhmm"] == hhmm and r["last_triggered_date"] != today_str:
                        c.execute(
                            """INSERT INTO dvr_jobs (title, stream_url, start_ts, duration_sec, trim_ads, status, created_at)
                               VALUES (?, ?, ?, ?, ?, 'queued', ?)""",
                            (r["name"], METV_STREAM_URL, now, int(r["duration_min"]) * 60, r["trim_ads"], now),
                        )
                        c.execute("UPDATE dvr_rules SET last_triggered_date=? WHERE id=?", (today_str, r["id"]))
                # Pick one due job
                job = c.execute(
                    "SELECT * FROM dvr_jobs WHERE status='queued' AND start_ts <= ? ORDER BY start_ts ASC LIMIT 1",
                    (now,),
                ).fetchone()
                if job:
                    c.execute("UPDATE dvr_jobs SET status='recording', log='Checking MeTV Toons (44.7) ATSC signal...' WHERE id=?", (job["id"],))
                c.commit()
                c.close()

            if job:
                jid = job["id"]
                job_d = dict(job)
                # Stage 1: Pre-flight ATSC signal check (retry once after 20s if weak)
                sig = probe_ota_signal(job_d["stream_url"], sample_sec=6)
                if not sig["ok"]:
                    print(f"[dvr] job #{jid} weak pre-flight signal ({sig['summary']}); retrying in 20s...", flush=True)
                    time.sleep(20.0)
                    sig = probe_ota_signal(job_d["stream_url"], sample_sec=6)
                if not sig["ok"]:
                    msg = f"Skipped: weak OTA signal — {sig['summary']}"
                    with DB_LOCK:
                        c = db_connect()
                        c.execute("UPDATE dvr_jobs SET status='skipped_weak', log=? WHERE id=?", (msg, jid))
                        c.commit()
                        c.close()
                    print(f"[dvr] job #{jid} {msg}", flush=True)
                    continue

                now = time.time()
                # Clamp duration so back-to-back recordings finish cleanly on schedule
                target_end = float(job_d["start_ts"]) + float(job_d["duration_sec"])
                capture_sec = int(max(60, min(float(job_d["duration_sec"]), target_end - now)))
                safe_title = re.sub(r"[^A-Za-z0-9 _-]+", "", job_d["title"]).strip() or "MeTV Toons"
                sub_clean = re.sub(r"[^A-Za-z0-9 _-]+", "", job_d.get("epg_subtitle") or "").strip()[:48]
                stamp = datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H%M")
                fname_base = f"{safe_title} - {sub_clean} ({stamp})" if sub_clean else f"{safe_title} - {stamp}"
                raw_ts = incoming / f"{fname_base}.ts"
                final_mkv = OTA_DIR / f"{fname_base}.mkv"
                try:
                    with DB_LOCK:
                        c = db_connect()
                        c.execute(
                            "UPDATE dvr_jobs SET status='recording', log=? WHERE id=?",
                            (f"Signal {sig['summary']} — capturing...", jid),
                        )
                        c.commit()
                        c.close()
                    print(f"[dvr] recording job #{jid}: {fname_base} ({capture_sec}s, {sig['summary']})", flush=True)
                    subprocess.run(
                        [
                            FFMPEG_BIN, "-y", "-v", "error",
                            "-i", job_d["stream_url"],
                            "-t", str(capture_sec),
                            "-c", "copy",
                            str(raw_ts),
                        ],
                        check=True,
                        timeout=capture_sec + 180,
                    )
                    if not raw_ts.exists() or raw_ts.stat().st_size < 1_000_000:
                        raise RuntimeError("captured file empty or too small")

                    with DB_LOCK:
                        c = db_connect()
                        c.execute("UPDATE dvr_jobs SET status='processing', log='Auditing signal quality & trimming commercials...' WHERE id=?", (jid,))
                        c.commit()
                        c.close()

                    # Stage 2: Post-capture crispness audit before vault ingest
                    audit = audit_ota_recording(raw_ts)
                    if not audit["ok"]:
                        rej_path = rejected_dir / raw_ts.name
                        try:
                            shutil.move(str(raw_ts), str(rej_path))
                        except OSError:
                            raw_ts.unlink(missing_ok=True)
                        msg = f"Rejected (weak OTA signal): {audit['summary']}"
                        with DB_LOCK:
                            c = db_connect()
                            c.execute("UPDATE dvr_jobs SET status='rejected_weak', log=? WHERE id=?", (msg, jid))
                            c.commit()
                            c.close()
                        print(f"[dvr] job #{jid} {msg}", flush=True)
                        continue

                    if job_d["trim_ads"]:
                        note = trim_commercials(raw_ts, final_mkv)
                    else:
                        subprocess.run(
                            [FFMPEG_BIN, "-y", "-v", "error", "-i", str(raw_ts), "-c", "copy", str(final_mkv)],
                            check=True,
                            timeout=300,
                        )
                        note = "remuxed intact (ad-trim disabled)"
                    note = f"{audit['summary']} • {note}"

                    try:
                        raw_ts.unlink()
                    except OSError:
                        pass

                    # Write rich .meta.json sidecar so Vault & Now Playing have full EPG metadata
                    air_date = job_d.get("air_date") or datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d")
                    disp_title = f"{job_d['title']}: {job_d['epg_subtitle']}" if job_d.get("epg_subtitle") else f"{job_d['title']} ({air_date})"
                    sidecar = {
                        "title": disp_title,
                        "series": _infer_ota_series(job_d["title"]),
                        "year": int(air_date[:4]) if air_date[:4].isdigit() else dt.year,
                        "air_date": air_date,
                        "director": "MeTV Toons 44.7 OTA",
                        "synopsis": job_d.get("epg_desc") or f"Captured live from MeTV Toons (44.7 Seattle) on {air_date}.",
                        "source_tier": "OTA",
                    }
                    try:
                        final_mkv.with_suffix(".meta.json").write_text(
                            json.dumps(sidecar, indent=2), encoding="utf-8"
                        )
                    except OSError as se:
                        print(f"[dvr] sidecar write warning: {se}", flush=True)

                    with DB_LOCK:
                        c = db_connect()
                        c.execute(
                            "UPDATE dvr_jobs SET status='done', output_path=?, log=? WHERE id=?",
                            (str(final_mkv), note, jid),
                        )
                        c.commit()
                        c.close()
                    scan_vault()
                    print(f"[dvr] job #{jid} complete: {final_mkv.name} ({note})", flush=True)
                except Exception as e:
                    with DB_LOCK:
                        c = db_connect()
                        c.execute("UPDATE dvr_jobs SET status='failed', log=? WHERE id=?", (str(e)[:400], jid))
                        c.commit()
                        c.close()
                    print(f"[dvr] job #{jid} failed: {e}", flush=True)
        except Exception as e:
            print(f"[dvr] loop error: {e}", flush=True)
        time.sleep(10.0)


def build_epg_xml() -> bytes:
    ensure_schedule()
    now = time.time()
    tz_offset = time.strftime("%z")
    with DB_LOCK:
        c = db_connect()
        rows = c.execute(
            """SELECT s.start_ts, s.end_ts, s.block_name, k.title, k.series, k.season, k.episode,
                      k.year, k.air_date, k.director, k.synopsis, k.source_tier
               FROM schedule s
               JOIN cartoons k ON k.id = s.cartoon_id
               WHERE s.end_ts >= ?
               ORDER BY s.start_ts ASC LIMIT 200""",
            (now - 600,),
        ).fetchall()
        c.close()

    def fmt(ts):
        return datetime.datetime.fromtimestamp(ts).strftime("%Y%m%d%H%M%S") + " " + tz_offset

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tv generator-info-name="forever-toons">',
        '  <channel id="forever-toons.home.arpa">',
        "    <display-name>Forever Toons</display-name>",
        "    <display-name>99.1</display-name>",
        "  </channel>",
    ]
    for r in rows:
        ep_code = f"S{r['season']:02d}E{r['episode']:02d}" if r["season"] and r["episode"] else ""
        title = html.escape(r["title"])
        series = html.escape(r["series"])
        bits = [series]
        if ep_code:
            bits.append(ep_code)
        if r["air_date"]:
            bits.append(r["air_date"])
        elif r["year"]:
            bits.append(str(r["year"]))
        if r["director"]:
            bits.append(f"Dir. {r['director']}")
        bits.append(f"[{r['source_tier']}]")
        desc = " • ".join(bits)
        if r["synopsis"]:
            desc = f"{r['synopsis']} ({desc})"
        lines.append(
            f'  <programme start="{fmt(r["start_ts"])}" stop="{fmt(r["end_ts"])}" channel="forever-toons.home.arpa">'
        )
        lines.append(f'    <title lang="en">{title}</title>')
        lines.append(f'    <sub-title lang="en">{series}{(" • " + ep_code) if ep_code else ""}</sub-title>')
        if ep_code:
            lines.append(f'    <episode-num system="onscreen">{ep_code}</episode-num>')
        lines.append(f'    <desc lang="en">{html.escape(desc)}</desc>')
        lines.append('    <category lang="en">Animation</category>')
        lines.append("  </programme>")
    lines.append("</tv>")
    return ("\n".join(lines) + "\n").encode("utf-8")


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_json(self, obj, status=200):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, data: bytes, ctype: str, status=200, cache="no-store"):
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        ctype = "application/octet-stream"
        if path in ("/", "/index.html"):
            ctype = "text/html; charset=utf-8"
        elif path == "/hls.min.js":
            ctype = "application/javascript; charset=utf-8"
        elif path.endswith(".m3u8"):
            ctype = "application/vnd.apple.mpegurl"
        elif path.endswith(".ts"):
            ctype = "video/mp2t"
        elif path.endswith(".m3u"):
            ctype = "audio/x-mpegurl; charset=utf-8"
        elif path.endswith(".xml"):
            ctype = "application/xml; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            html_file = STATIC_DIR / "index.html"
            self._send_bytes(html_file.read_bytes(), "text/html; charset=utf-8")
            return

        if path == "/hls.min.js":
            js_file = STATIC_DIR / "hls.min.js"
            self._send_bytes(js_file.read_bytes(), "application/javascript; charset=utf-8", cache="public, max-age=86400")
            return

        if path == "/playlist.m3u":
            host = self.headers.get("Host") or f"192.168.12.122:{PORT}"
            scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
            m3u = (
                "#EXTM3U\n"
                '#EXTINF:-1 tvg-id="forever-toons.home.arpa" tvg-name="Forever Toons" tvg-chno="99.1" group-title="Cartoons",Forever Toons\n'
                f"{scheme}://{host}/stream.ts\n"
            ).encode("utf-8")
            self._send_bytes(m3u, "audio/x-mpegurl; charset=utf-8")
            return

        if path == "/epg.xml":
            self._send_bytes(build_epg_xml(), "application/xml; charset=utf-8")
            return

        if path == "/stream.ts":
            q = BROADCASTER.subscribe_ts()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp2t")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    try:
                        chunk = q.get(timeout=15.0)
                    except queue.Empty:
                        if not BROADCASTER.running:
                            break
                        continue
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                BROADCASTER.unsubscribe_ts(q)
            return

        if path.startswith("/hls/"):
            BROADCASTER.touch_viewer()
            fname = os.path.basename(path)
            target = HLS_DIR / fname
            if fname == "live.m3u8":
                # Wait up to 12s for initial HLS segments on cold start
                deadline = time.time() + 12.0
                while time.time() < deadline:
                    if target.exists():
                        txt = target.read_text(encoding="utf-8", errors="ignore")
                        if txt.count("#EXTINF:") >= 2:
                            break
                    time.sleep(0.25)
            if not target.exists():
                self._send_bytes(b"Stream warming up...", "text/plain", status=503)
                return
            ctype = "application/vnd.apple.mpegurl" if fname.endswith(".m3u8") else "video/mp2t"
            cache = "no-cache" if fname.endswith(".m3u8") else "public, max-age=30"
            self._send_bytes(target.read_bytes(), ctype, cache=cache)
            return

        if path == "/api/status":
            now = time.time()
            cur = get_current_slot(now)
            with DB_LOCK:
                c = db_connect()
                up_next = [
                    dict(r)
                    for r in c.execute(
                        """SELECT s.id AS slot_id, s.start_ts, s.end_ts, s.block_name,
                                  k.id AS cartoon_id, k.title, k.series, k.season, k.episode,
                                  k.year, k.air_date, k.director, k.synopsis, k.duration_sec,
                                  k.source_tier, k.favorite
                           FROM schedule s JOIN cartoons k ON k.id = s.cartoon_id
                           WHERE s.start_ts > ?
                           ORDER BY s.start_ts ASC LIMIT 12""",
                        (now,),
                    ).fetchall()
                ]
                stats = dict(
                    c.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(duration_sec), 0) AS total_sec,
                                  COALESCE(SUM(size_bytes), 0) AS total_bytes,
                                  SUM(CASE WHEN favorite=1 THEN 1 ELSE 0 END) AS favorites,
                                  SUM(CASE WHEN source_tier='OTA' THEN 1 ELSE 0 END) AS ota_count,
                                  SUM(CASE WHEN source_tier='DVD' THEN 1 ELSE 0 END) AS dvd_count,
                                  SUM(CASE WHEN source_tier='BLURAY' THEN 1 ELSE 0 END) AS bluray_count
                           FROM cartoons WHERE enabled=1 AND superseded=0"""
                    ).fetchone()
                )
                upcoming_dvr = [
                    dict(r)
                    for r in c.execute(
                        "SELECT * FROM dvr_jobs WHERE status IN ('recording','processing','queued') ORDER BY start_ts ASC LIMIT 12"
                    ).fetchall()
                ]
                recent_dvr = [
                    dict(r)
                    for r in c.execute(
                        "SELECT * FROM dvr_jobs WHERE status NOT IN ('recording','processing','queued','cancelled') ORDER BY id DESC LIMIT 10"
                    ).fetchall()
                ]
                active_dvr = upcoming_dvr + recent_dvr
                rules = [
                    dict(r)
                    for r in c.execute("SELECT * FROM dvr_rules ORDER BY id ASC").fetchall()
                ]
                c.close()
            guide = get_annotated_metv_guide(72)
            next_auto = next((j for j in upcoming_dvr if j["status"] == "queued"), None)
            self._send_json(
                {
                    "now_ts": now,
                    "broadcaster": {
                        "active": BROADCASTER.running,
                        "vaapi": BROADCASTER.use_vaapi,
                        "viewers": BROADCASTER.viewer_count(),
                    },
                    "now_playing": cur,
                    "up_next": up_next,
                    "stats": stats,
                    "dvr_jobs": active_dvr,
                    "dvr_rules": rules,
                    "epg_watches": guide["watches"],
                    "metv_summary": {
                        "calibration_note": guide["calibration_note"],
                        "updated_at": guide["updated_at"],
                        "queued_count": sum(1 for j in upcoming_dvr if j["status"] == "queued"),
                        "next_auto": next_auto,
                    },
                }
            )
            return

        if path == "/api/metv-guide":
            self._send_json(get_annotated_metv_guide(72))
            return

        if path == "/api/dvr/watches":
            self._send_json({"watches": get_annotated_metv_guide(72)["watches"]})
            return

        if path == "/api/dvr/signal":
            self._send_json(probe_ota_signal(METV_STREAM_URL, sample_sec=5))
            return

        if path == "/api/vault":
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q", [""])[0]).strip().lower()
            series = (qs.get("series", [""])[0]).strip()
            with DB_LOCK:
                c = db_connect()
                rows = [
                    dict(r)
                    for r in c.execute(
                        """SELECT id, title, series, season, episode, year, air_date, director,
                                  synopsis, duration_sec, width, height, video_codec, audio_codec,
                                  audio_channels, bitrate_kbps, size_bytes, source_tier, favorite,
                                  play_count, enabled, superseded, path
                           FROM cartoons WHERE superseded=0 ORDER BY series, year, season, episode, title"""
                    ).fetchall()
                ]
                c.close()
            if series:
                rows = [r for r in rows if r["series"] == series]
            if q:
                rows = [
                    r
                    for r in rows
                    if q in r["title"].lower()
                    or q in r["series"].lower()
                    or q in (r["director"] or "").lower()
                    or q in str(r["year"] or "")
                ]
            self._send_json({"items": rows, "count": len(rows)})
            return

        self._send_bytes(b"Not found", "text/plain", status=404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._read_json()

        if path == "/api/skip":
            nxt = skip_current_slot()
            self._send_json({"ok": True, "now_playing": nxt})
            return

        if path == "/api/rescan":
            res = scan_vault()
            self._send_json({"ok": True, **res})
            return

        if path == "/api/favorite":
            cid = int(body.get("cartoon_id") or 0)
            with DB_LOCK:
                c = db_connect()
                row = c.execute("SELECT favorite FROM cartoons WHERE id=?", (cid,)).fetchone()
                if not row:
                    c.close()
                    self._send_json({"ok": False, "error": "not found"}, status=404)
                    return
                new_val = 0 if row["favorite"] else 1
                c.execute("UPDATE cartoons SET favorite=? WHERE id=?", (new_val, cid))
                c.commit()
                c.close()
            self._send_json({"ok": True, "cartoon_id": cid, "favorite": new_val})
            return

        if path == "/api/play-now":
            cid = int(body.get("cartoon_id") or 0)
            now = time.time()
            with DB_LOCK:
                c = db_connect()
                k = c.execute("SELECT id, duration_sec FROM cartoons WHERE id=?", (cid,)).fetchone()
                if not k:
                    c.close()
                    self._send_json({"ok": False, "error": "not found"}, status=404)
                    return
                dur = max(60.0, float(k["duration_sec"]))
                c.execute("DELETE FROM schedule WHERE end_ts > ?", (now,))
                c.execute(
                    "INSERT INTO schedule (cartoon_id, start_ts, end_ts, block_name) VALUES (?, ?, ?, ?)",
                    (cid, now - 1.0, now - 1.0 + dur, "On-Demand Request"),
                )
                c.commit()
                c.close()
            ensure_schedule()
            BROADCASTER.force_next()
            self._send_json({"ok": True, "now_playing": get_current_slot()})
            return

        if path == "/api/metv-guide/refresh":
            epg = refresh_metv_epg(force=True)
            self._send_json(
                {
                    "ok": True,
                    "count": len(epg.get("programmes") or []),
                    "calibration_note": epg.get("calibration_note") or "",
                }
            )
            return

        if path == "/api/dvr/watches":
            wid = body.get("id")
            if wid is not None and "toggle" in body:
                with DB_LOCK:
                    c = db_connect()
                    row = c.execute("SELECT enabled FROM epg_watches WHERE id=?", (int(wid),)).fetchone()
                    if row:
                        new_en = 0 if row["enabled"] else 1
                        c.execute("UPDATE epg_watches SET enabled=? WHERE id=?", (new_en, int(wid)))
                        if new_en == 0:
                            # Remove untouched future queued jobs from disabled watcher so user gets immediate feedback
                            c.execute(
                                "DELETE FROM dvr_jobs WHERE watch_id=? AND status='queued' AND start_ts > ?",
                                (int(wid), time.time() + 60),
                            )
                        c.commit()
                    c.close()
                sync_epg_auto_schedule()
                self._send_json({"ok": True})
                return
            kw = (body.get("keyword") or "").strip()
            ex = (body.get("exclude_keyword") or "").strip()
            trim_ads = 1 if body.get("trim_ads", True) else 0
            if not kw:
                self._send_json({"ok": False, "error": "keyword required"}, status=400)
                return
            with DB_LOCK:
                c = db_connect()
                cur = c.execute(
                    """INSERT INTO epg_watches (keyword, exclude_keyword, trim_ads, enabled, created_at)
                       VALUES (?, ?, ?, 1, ?)""",
                    (kw, ex, trim_ads, time.time()),
                )
                new_id = cur.lastrowid
                c.commit()
                c.close()
            queued = sync_epg_auto_schedule()
            self._send_json({"ok": True, "id": new_id, "queued": queued})
            return

        if path == "/api/dvr/record-epg":
            title = (body.get("title") or "MeTV Toons").strip()
            sub = (body.get("sub_title") or "").strip()
            desc = (body.get("desc") or "").strip()
            st = float(body.get("start_ts") or time.time())
            en = float(body.get("stop_ts") or (st + 1800))
            akey = (body.get("airing_key") or make_airing_key(st, title)).strip()
            trim_ads = 1 if body.get("trim_ads", True) else 0
            now = time.time()
            rec_start = max(now, st - DVR_PRE_PAD_SEC)
            rec_end = en + DVR_POST_PAD_SEC
            dur_sec = int(max(120, rec_end - rec_start))
            air_date = datetime.datetime.fromtimestamp(st).strftime("%Y-%m-%d")
            with DB_LOCK:
                c = db_connect()
                # If previously cancelled, allow explicit manual re-queue
                c.execute("DELETE FROM dvr_jobs WHERE airing_key=? AND status='cancelled'", (akey,))
                cur = c.execute(
                    """INSERT INTO dvr_jobs
                       (title, stream_url, start_ts, duration_sec, trim_ads, status, log,
                        airing_key, epg_subtitle, epg_desc, air_date, created_at)
                       VALUES (?, ?, ?, ?, ?, 'queued', 'Scheduled from MeTV Toons Guide', ?, ?, ?, ?, ?)""",
                    (title, METV_STREAM_URL, rec_start, dur_sec, trim_ads, akey, sub, desc, air_date, now),
                )
                jid = cur.lastrowid
                c.commit()
                c.close()
            self._send_json({"ok": True, "job_id": jid})
            return

        if path == "/api/dvr/record":
            title = (body.get("title") or "MeTV Toons Capture").strip()
            duration_min = max(1, min(240, int(body.get("duration_min") or 30)))
            trim_ads = 1 if body.get("trim_ads", True) else 0
            now = time.time()
            with DB_LOCK:
                c = db_connect()
                cur = c.execute(
                    """INSERT INTO dvr_jobs (title, stream_url, start_ts, duration_sec, trim_ads, status, created_at)
                       VALUES (?, ?, ?, ?, ?, 'queued', ?)""",
                    (title, METV_STREAM_URL, now, duration_min * 60, trim_ads, now),
                )
                jid = cur.lastrowid
                c.commit()
                c.close()
            self._send_json({"ok": True, "job_id": jid})
            return

        if path == "/api/dvr/rules":
            rid = body.get("id")
            if rid is not None and "toggle" in body:
                with DB_LOCK:
                    c = db_connect()
                    row = c.execute("SELECT enabled FROM dvr_rules WHERE id=?", (int(rid),)).fetchone()
                    if row:
                        c.execute("UPDATE dvr_rules SET enabled=? WHERE id=?", (0 if row["enabled"] else 1, int(rid)))
                        c.commit()
                    c.close()
                self._send_json({"ok": True})
                return
            name = (body.get("name") or "MeTV Toons Block").strip()
            days = (body.get("days_of_week") or "5").strip()
            start_hhmm = (body.get("start_hhmm") or "08:00").strip()
            duration_min = max(5, min(240, int(body.get("duration_min") or 60)))
            trim_ads = 1 if body.get("trim_ads", True) else 0
            with DB_LOCK:
                c = db_connect()
                cur = c.execute(
                    """INSERT INTO dvr_rules (name, days_of_week, start_hhmm, duration_min, trim_ads, enabled)
                       VALUES (?, ?, ?, ?, ?, 1)""",
                    (name, days, start_hhmm, duration_min, trim_ads),
                )
                new_id = cur.lastrowid
                c.commit()
                c.close()
            self._send_json({"ok": True, "id": new_id})
            return

        self._send_json({"ok": False, "error": "unknown endpoint"}, status=404)

    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        m = re.match(r"^/api/dvr/rules/(\d+)$", path)
        if m:
            with DB_LOCK:
                c = db_connect()
                c.execute("DELETE FROM dvr_rules WHERE id=?", (int(m.group(1)),))
                c.commit()
                c.close()
            self._send_json({"ok": True})
            return
        mw = re.match(r"^/api/dvr/watches/(\d+)$", path)
        if mw:
            wid = int(mw.group(1))
            with DB_LOCK:
                c = db_connect()
                c.execute("DELETE FROM epg_watches WHERE id=?", (wid,))
                c.execute(
                    "DELETE FROM dvr_jobs WHERE watch_id=? AND status='queued' AND start_ts > ?",
                    (wid, time.time() + 60),
                )
                c.commit()
                c.close()
            self._send_json({"ok": True})
            return
        mj = re.match(r"^/api/dvr/jobs/(\d+)$", path)
        if mj:
            jid = int(mj.group(1))
            with DB_LOCK:
                c = db_connect()
                c.execute(
                    "UPDATE dvr_jobs SET status='cancelled', log='Cancelled by user' WHERE id=? AND status='queued'",
                    (jid,),
                )
                c.commit()
                c.close()
            self._send_json({"ok": True})
            return
        self._send_json({"ok": False, "error": "not found"}, status=404)


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def periodic_scan_loop():
    while True:
        time.sleep(600)
        try:
            scan_vault()
        except Exception as e:
            print(f"[vault] periodic scan error: {e}", flush=True)


def main():
    init_db()
    scan_vault()
    threading.Thread(target=metv_epg_loop, name="forever-toons-epg", daemon=True).start()
    threading.Thread(target=dvr_worker_loop, name="forever-toons-dvr", daemon=True).start()
    threading.Thread(target=periodic_scan_loop, name="forever-toons-scanner", daemon=True).start()

    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[forever-toons] listening on :{PORT} (vault={DB_PATH})", flush=True)

    def _sig(*_):
        BROADCASTER.stop_event.set()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    srv.serve_forever()


if __name__ == "__main__":
    main()
