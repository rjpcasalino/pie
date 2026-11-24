#!/usr/bin/env python3
"""
immich-device-albums.py:
- Ensures Guest user exists in Immich with active timeline and no onboarding friction
- Configures partner sharing from all users to Guest
- Groups all photos into albums based on camera make & model (e.g. Canon EOS 5D Mark IV, Apple iPhone SE, etc.)
- Shares all device albums with Guest
- Creates public shared links for all device albums for LAN users
- Generates a standalone, responsive LAN Photo Sharing Portal at /var/www/lan-share/index.html
  with SVG QR codes for easy phone scanning (no rock.home.arpa DNS required)
"""

import os
import sys
import json
import re
import datetime
import subprocess
import urllib.request
import urllib.parse

IMMICH_URL = "http://127.0.0.1:2283"
STATE_DIR = "/var/lib/immich-ingest"
KEY_FILE = os.path.join(STATE_DIR, "api.key")
WEB_DIR = "/var/www/lan-share"
QR_DIR = os.path.join(WEB_DIR, "qr")
MANIFEST_FILE = os.path.join(WEB_DIR, "manifest.json")
LOG_FILE = "/var/log/immich-device-albums.log"

LAN_IP = "192.168.12.122"
MDNS_HOST = "bufflehead.local"

def log(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass

def run_sql(query):
    cmd = ["sudo", "-u", "postgres", "psql", "-d", "immich", "-t", "-A"]
    res = subprocess.run(cmd, input=query, capture_output=True, text=True, check=True)
    return res.stdout.strip()

def get_api_key():
    if os.path.exists(KEY_FILE):
        token = open(KEY_FILE).read().strip()
        if token:
            try:
                req = urllib.request.Request(f"{IMMICH_URL}/api/users/me", headers={"x-api-key": token})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == 200:
                        return token
            except Exception:
                pass
    import secrets, hashlib
    token = secrets.token_urlsafe(32).replace("-", "").replace("_", "")
    digest_hex = hashlib.sha256(token.encode()).hexdigest()
    sql = (
        "DELETE FROM api_key WHERE name='bufflehead-sdcard-ingest'; "
        "INSERT INTO api_key (name, key, \"userId\", permissions) "
        f"SELECT 'bufflehead-sdcard-ingest', decode('{digest_hex}', 'hex'), id, '{{all}}' "
        "FROM \"user\" WHERE \"isAdmin\" = true ORDER BY \"createdAt\" ASC LIMIT 1;"
    )
    run_sql(sql)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(KEY_FILE, "w") as f:
        f.write(token + "\n")
    os.chmod(KEY_FILE, 0o600)
    return token

def api_call(endpoint, token, method="GET", data=None):
    url = f"{IMMICH_URL}{endpoint}"
    req = urllib.request.Request(url, method=method)
    req.add_header("x-api-key", token)
    req.add_header("Content-Type", "application/json")
    if data is not None:
        req.data = json.dumps(data).encode("utf-8")
    with urllib.request.urlopen(req, timeout=30) as resp:
        content = resp.read().decode("utf-8")
        return json.loads(content) if content else None

def format_device_name(make, model):
    make = (make or "").strip()
    model = (model or "").strip()
    if not make and not model:
        return "Scans & Other Devices"
    if "Newcolor" in make or "Newcolor" in model:
        return "Scans & Other Devices"
    if not make:
        return model
    if not model:
        return make
    if model.lower().startswith(make.lower()):
        return model
    return f"{make} {model}"

def slugify(text):
    s = re.sub(r'[^a-zA-Z0-9]+', '-', text.lower()).strip('-')
    return s[:50]

def generate_svg_qr(url, out_path):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    try:
        cmd = ["qrencode", "-t", "SVG", "-o", out_path, url]
        subprocess.run(cmd, check=True, capture_output=True)
        return True
    except Exception:
        return False

def generate_portal_html(albums, last_updated):
    cards_html = []
    for idx, a in enumerate(albums, 1):
        name = a["name"]
        count = a["count"]
        slug = a.get("slug") or f"album-{idx}"
        key = a["key"]
        ip_url = a["lan_ip_url"]
        mdns_url = a["mdns_url"]
        qr_file = f"qr/{slug}.svg"

        # Determine icon based on device name
        icon = "📷"
        if "iPhone" in name or "Apple" in name:
            icon = "📱"
        elif "Scan" in name:
            icon = "📄"
        elif "Hasselblad" in name:
            icon = "📸"

        card = f"""
        <div class="card" id="card-{slug}">
            <div class="card-header">
                <span class="device-icon">{icon}</span>
                <div class="device-info">
                    <h3 class="device-title">{name}</h3>
                    <div class="device-badges">
                        <span class="badge badge-count">{count} photos</span>
                        <span class="badge badge-public">LAN Public Share</span>
                    </div>
                </div>
            </div>
            
            <div class="card-actions">
                <a href="{ip_url}" target="_blank" rel="noopener" class="btn btn-primary">
                    <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M19 19H5V5h7V3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14c1.1 0 2-.9 2-2v-7h-2v7zM14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7z"/></svg>
                    Open Album
                </a>
                <button class="btn btn-secondary" onclick="toggleQR('{slug}')">
                    <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M3 3h8v8H3zm2 2v4h4V5zm8-2h8v8h-8zm2 2v4h4V5zM3 13h8v8H3zm2 2v4h4v-4zm13-2h3v2h-3zm-3 2h2v2h-2zm3 2h3v4h-3zm-3 2h2v2h-2zm-2-4h2v2h-2zm4-2h2v2h-2z"/></svg>
                    Scan QR
                </button>
            </div>

            <div class="qr-container" id="qr-{slug}">
                <p class="qr-label">Point phone camera to open on Wi-Fi:</p>
                <div class="qr-box">
                    <img src="{qr_file}" alt="QR Code for {name}" class="qr-img" loading="lazy" />
                </div>
                <div class="links-box">
                    <span class="link-label">Direct IP:</span> <a href="{ip_url}">{ip_url}</a><br/>
                    <span class="link-label">mDNS:</span> <a href="{mdns_url}">{mdns_url}</a>
                </div>
            </div>
        </div>
        """
        cards_html.append(card)

    cards_joined = "\n".join(cards_html)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Homelab Photo Share — bufflehead</title>
    <style>
        :root {{
            --bg-base: #0f172a;
            --bg-surface: #1e293b;
            --bg-card: #182234;
            --border: #334155;
            --text: #f8fafc;
            --text-muted: #94a3b8;
            --primary: #38bdf8;
            --primary-hover: #0ea5e9;
            --accent: #10b981;
            --warning: #f59e0b;
        }}
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            background: var(--bg-base);
            color: var(--text);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            padding: 24px 16px;
            line-height: 1.5;
        }}
        .container {{
            max-width: 1040px;
            margin: 0 auto;
        }}
        header {{
            margin-bottom: 24px;
            border-bottom: 1px solid var(--border);
            padding-bottom: 20px;
        }}
        .header-title {{
            font-size: 1.85rem;
            font-weight: 700;
            display: flex;
            align-items: center;
            gap: 12px;
            color: #ffffff;
        }}
        .header-subtitle {{
            color: var(--text-muted);
            margin-top: 6px;
            font-size: 0.95rem;
        }}
        .dns-banner {{
            background: #1e3a5f;
            border: 1px solid #2563eb;
            border-radius: 8px;
            padding: 12px 16px;
            margin-top: 16px;
            display: flex;
            align-items: center;
            gap: 12px;
            font-size: 0.9rem;
        }}
        .guest-banner {{
            background: #1e293b;
            border: 1px solid #10b981;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 28px;
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 16px;
        }}
        .guest-info h4 {{
            color: #34d399;
            font-size: 1.05rem;
            margin-bottom: 4px;
            display: flex;
            align-items: center;
            gap: 8px;
        }}
        .guest-info p {{
            color: var(--text-muted);
            font-size: 0.88rem;
        }}
        .guest-info code {{
            background: #0f172a;
            padding: 2px 6px;
            border-radius: 4px;
            color: #38bdf8;
            font-size: 0.9rem;
        }}
        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
            gap: 20px;
        }}
        .card {{
            background: var(--bg-surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 18px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            transition: transform 0.15s ease, border-color 0.15s ease;
        }}
        .card:hover {{
            transform: translateY(-2px);
            border-color: #475569;
        }}
        .card-header {{
            display: flex;
            gap: 14px;
            align-items: flex-start;
            margin-bottom: 16px;
        }}
        .device-icon {{
            font-size: 1.9rem;
            line-height: 1;
            background: #0f172a;
            border-radius: 8px;
            padding: 8px;
            border: 1px solid var(--border);
        }}
        .device-info {{
            flex: 1;
        }}
        .device-title {{
            font-size: 1.1rem;
            font-weight: 600;
            color: #ffffff;
            margin-bottom: 6px;
            line-height: 1.3;
        }}
        .device-badges {{
            display: flex;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .badge {{
            font-size: 0.75rem;
            font-weight: 600;
            padding: 2px 8px;
            border-radius: 9999px;
            text-transform: uppercase;
            letter-spacing: 0.03em;
        }}
        .badge-count {{
            background: #0369a1;
            color: #e0f2fe;
        }}
        .badge-public {{
            background: #065f46;
            color: #d1fae5;
        }}
        .card-actions {{
            display: flex;
            gap: 10px;
            margin-top: 8px;
        }}
        .btn {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            padding: 9px 14px;
            border-radius: 6px;
            font-size: 0.88rem;
            font-weight: 500;
            cursor: pointer;
            text-decoration: none;
            border: none;
            transition: background 0.15s ease;
        }}
        .btn-primary {{
            background: #0284c7;
            color: #ffffff;
            flex: 1;
        }}
        .btn-primary:hover {{
            background: #0369a1;
        }}
        .btn-secondary {{
            background: #334155;
            color: #f1f5f9;
        }}
        .btn-secondary:hover {{
            background: #475569;
        }}
        .qr-container {{
            display: none;
            margin-top: 14px;
            padding-top: 14px;
            border-top: 1px dashed var(--border);
            text-align: center;
        }}
        .qr-label {{
            font-size: 0.8rem;
            color: var(--text-muted);
            margin-bottom: 8px;
        }}
        .qr-box {{
            background: #ffffff;
            padding: 10px;
            border-radius: 8px;
            display: inline-block;
            margin-bottom: 8px;
        }}
        .qr-img {{
            width: 140px;
            height: 140px;
            display: block;
        }}
        .links-box {{
            font-size: 0.75rem;
            color: var(--text-muted);
            word-break: break-all;
            text-align: left;
            background: #0f172a;
            padding: 8px;
            border-radius: 6px;
        }}
        .links-box a {{
            color: #38bdf8;
            text-decoration: none;
        }}
        .links-box a:hover {{
            text-decoration: underline;
        }}
        .link-label {{
            color: #94a3b8;
            font-weight: 600;
        }}
        footer {{
            margin-top: 48px;
            padding-top: 20px;
            border-top: 1px solid var(--border);
            text-align: center;
            color: var(--text-muted);
            font-size: 0.82rem;
        }}
    </style>
    <script>
        function toggleQR(slug) {{
            const el = document.getElementById('qr-' + slug);
            if (el.style.display === 'block') {{
                el.style.display = 'none';
            }} else {{
                el.style.display = 'block';
            }}
        }}
    </script>
</head>
<body>
    <div class="container">
        <header>
            <div class="header-title">
                <span>📸</span> Bufflehead Photo Sharing
            </div>
            <p class="header-subtitle">
                Local Area Network Access • Photos grouped by camera & device • No custom DNS required
            </p>
            <div class="dns-banner">
                <span style="font-size: 1.25rem;">ℹ️</span>
                <div>
                    <strong>LAN Direct Links:</strong> If your phone or laptop doesn't resolve <code>home.arpa</code>, these links connect directly via IP <code>{LAN_IP}</code> or Bonjour/mDNS <code>{MDNS_HOST}</code>.
                </div>
            </div>
        </header>

        <div class="guest-banner">
            <div class="guest-info">
                <h4><span>👥</span> Browse the Entire Photo Timeline as Guest</h4>
                <p>Want to explore all photos by date, faces, places, and map? Log into Immich using the Guest profile:</p>
                <p style="margin-top: 6px;">URL: <code>http://{LAN_IP}</code> or <code>http://{MDNS_HOST}</code> • Username: <code>guest@home.arpa</code> (or click Guest) • Password: <code>guest</code></p>
            </div>
            <a href="http://{LAN_IP}" class="btn btn-primary" style="white-space: nowrap; padding: 10px 18px;">
                Open Full Immich App
            </a>
        </div>

        <h2 style="font-size: 1.25rem; font-weight: 600; margin-bottom: 16px; color: #cbd5e1;">Device Albums ({len(albums)})</h2>

        <div class="grid">
            {cards_joined}
        </div>

        <footer>
            Bufflehead Immich Server • Local Subnet 192.168.12.0/24 • Last updated: {last_updated}
        </footer>
    </div>
</body>
</html>
"""
    return html

def main():
    log("=== Starting Immich Device Albums & LAN Sharing Sync ===")
    token = get_api_key()

    # 1. Ensure Guest user exists
    log("Ensuring Guest user exists...")
    users = api_call("/api/users", token)
    user_map = {u["name"]: u["id"] for u in users}
    guest_id = user_map.get("Guest")
    if not guest_id:
        log("Creating Guest user...")
        try:
            guest = api_call("/api/admin/users", token, method="POST", data={
                "email": "guest@home.arpa",
                "password": "guest",
                "name": "Guest",
                "isAdmin": False,
                "shouldChangePassword": False
            })
            guest_id = guest["id"]
        except Exception as e:
            log(f"WARN: user creation error: {e}")
            # Try fetching from DB directly
            guest_id = run_sql("SELECT id FROM \"user\" WHERE email='guest@home.arpa' LIMIT 1;")

    log(f"Guest user ID is: {guest_id}")

    # Set onboarding complete for Guest
    if guest_id:
        run_sql(f"""
            INSERT INTO user_metadata ("userId", key, value)
            VALUES ('{guest_id}', 'onboarding', '{{"isOnboarded": true}}')
            ON CONFLICT ("userId", key) DO UPDATE SET value = '{{"isOnboarded": true}}';
        """)

        # Ensure partner sharing from all non-guest users with inTimeline=true
        run_sql(f"""
            INSERT INTO partner ("sharedById", "sharedWithId", "inTimeline")
            SELECT id, '{guest_id}', true
            FROM "user"
            WHERE id != '{guest_id}'
            ON CONFLICT ("sharedById", "sharedWithId") DO UPDATE SET "inTimeline" = true;
        """)

    # 2. Query all assets with EXIF make and model
    log("Querying assets and camera metadata...")
    raw = run_sql("""
        SELECT a.id, COALESCE(TRIM(e.make), ''), COALESCE(TRIM(e.model), '')
        FROM asset a
        LEFT JOIN asset_exif e ON a.id = e."assetId"
        WHERE a."deletedAt" IS NULL;
    """)

    device_assets = {}
    for line in raw.splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            aid, make, model = parts[0], parts[1], parts[2]
            dname = format_device_name(make, model)
            device_assets.setdefault(dname, []).append(aid)

    log(f"Found {len(device_assets)} distinct camera device groups across {sum(len(v) for v in device_assets.values())} assets.")

    # 3. Check existing albums and shared links
    existing_albums = api_call("/api/albums", token)
    album_by_name = {a["albumName"]: a for a in existing_albums}

    existing_links = api_call("/api/shared-links", token)
    links_by_album = {}
    for link in existing_links:
        if link.get("album"):
            links_by_album[link["album"]["id"]] = link

    # 4. Sync each device album
    album_summary = []
    os.makedirs(QR_DIR, exist_ok=True)

    for dev_name, asset_ids in sorted(device_assets.items(), key=lambda x: -len(x[1])):
        slug = slugify(dev_name)
        album = album_by_name.get(dev_name)
        if not album:
            log(f"Creating album '{dev_name}'...")
            album = api_call("/api/albums", token, method="POST", data={
                "albumName": dev_name,
                "description": f"Photos taken with {dev_name}"
            })
            album_by_name[dev_name] = album
        album_id = album["id"]

        # Find assets not yet in album
        current_in_album = set(run_sql(f"""
            SELECT "assetId" FROM album_asset WHERE "albumId" = '{album_id}';
        """).splitlines())
        to_add = [aid for aid in asset_ids if aid not in current_in_album]
        if to_add:
            log(f"Adding {len(to_add)} assets to album '{dev_name}'...")
            for i in range(0, len(to_add), 500):
                chunk = to_add[i:i+500]
                api_call(f"/api/albums/{album_id}/assets", token, method="PUT", data={"ids": chunk})

        # Share album with Guest
        if guest_id:
            album_users = run_sql(f"""
                SELECT "userId" FROM album_user WHERE "albumId" = '{album_id}';
            """).splitlines()
            if guest_id not in album_users:
                run_sql(f"""
                    INSERT INTO album_user ("albumId", "userId", role)
                    VALUES ('{album_id}', '{guest_id}', 'viewer')
                    ON CONFLICT DO NOTHING;
                """)

        # Ensure shared link exists
        shared_link = links_by_album.get(album_id)
        if not shared_link:
            log(f"Creating public shared link for '{dev_name}'...")
            try:
                shared_link = api_call("/api/shared-links", token, method="POST", data={
                    "type": "ALBUM",
                    "albumId": album_id,
                    "allowDownload": True,
                    "showMetadata": True,
                    "slug": slug
                })
            except Exception:
                shared_link = api_call("/api/shared-links", token, method="POST", data={
                    "type": "ALBUM",
                    "albumId": album_id,
                    "allowDownload": True,
                    "showMetadata": True
                })
            links_by_album[album_id] = shared_link

        link_key = shared_link["key"]
        ip_url = f"http://{LAN_IP}/share/{link_key}"
        mdns_url = f"http://{MDNS_HOST}/share/{link_key}"

        # Generate SVG QR code
        qr_path = os.path.join(QR_DIR, f"{slug}.svg")
        generate_svg_qr(ip_url, qr_path)

        album_summary.append({
            "name": dev_name,
            "count": len(asset_ids),
            "album_id": album_id,
            "key": link_key,
            "slug": slug,
            "lan_ip_url": ip_url,
            "mdns_url": mdns_url
        })

    # Also ensure Camera SD Imports album is shared with Guest and has shared link
    sd_album = album_by_name.get("Camera SD Imports")
    if sd_album and guest_id:
        run_sql(f"""
            INSERT INTO album_user ("albumId", "userId", role)
            VALUES ('{sd_album["id"]}', '{guest_id}', 'viewer')
            ON CONFLICT DO NOTHING;
        """)

    # 5. Write Manifest and Web Portal
    log("Generating LAN Sharing Portal HTML & Manifest...")
    with open(MANIFEST_FILE, "w") as f:
        json.dump(album_summary, f, indent=2)

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    portal_html = generate_portal_html(album_summary, now_str)
    with open(os.path.join(WEB_DIR, "index.html"), "w") as f:
        f.write(portal_html)

    log(f"=== Complete! Successfully synced {len(album_summary)} device albums & LAN portal at http://{LAN_IP}/lan ===")
    return 0

if __name__ == "__main__":
    sys.exit(main())
