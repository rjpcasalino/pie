#!/usr/bin/env bash
set -euo pipefail

MANIFEST="/var/www/lan-share/manifest.json"
if [ ! -f "$MANIFEST" ]; then
  echo "Generating manifest via immich-device-albums..."
  sudo systemctl start immich-device-albums.service
fi

if [ "${1:-}" = "--sync" ]; then
  sudo systemctl start immich-device-albums.service
  sudo journalctl -u immich-device-albums.service -n 20 --no-pager
  exit 0
fi

if [ "${1:-}" = "--qr" ]; then
  TARGET="${2:-}"
  if [ -z "$TARGET" ]; then
    echo "Usage: immich-share --qr <album-number-or-name>"
    exit 1
  fi
  python3 - "$MANIFEST" "$TARGET" << 'EOF'
import sys, json, subprocess
manifest_path, target = sys.argv[1], sys.argv[2]
with open(manifest_path) as f:
    albums = json.load(f)
matched = None
if target.isdigit():
    idx = int(target) - 1
    if 0 <= idx < len(albums):
        matched = albums[idx]
else:
    for a in albums:
        name = a.get("name", "")
        slug = a.get("slug", "")
        if target.lower() in name.lower() or target.lower() in slug.lower():
            matched = a
            break
if not matched:
    print(f"No album matching '{target}'")
    sys.exit(1)
url = matched["lan_ip_url"]
print(f"\n=== {matched['name']} ({matched['count']} photos) ===")
print(f"LAN IP:  {url}")
print(f"mDNS:    {matched['mdns_url']}\n")
subprocess.run(["qrencode", "-t", "ANSIUTF8", url])
EOF
  exit 0
fi

python3 - "$MANIFEST" << 'EOF'
import sys, json
manifest_path = sys.argv[1]
with open(manifest_path) as f:
    albums = json.load(f)
print("=" * 104)
print("                       BUFFLEHEAD IMMICH — LAN PHOTO SHARE & ALBUMS")
print("=" * 104)
print("LAN Sharing Hub:    http://192.168.12.122/lan  or  http://bufflehead.local/lan")
print("Full Immich Guest:  http://192.168.12.122/     (Login: guest@home.arpa / guest)")
print("-" * 104)
print(f"{'#':<3} {'Device / Camera Album':<42} {'Photos':<8} {'Direct LAN Link (No rock DNS needed)'}")
print("-" * 104)
for idx, a in enumerate(albums, 1):
    print(f"{idx:<3} {a['name']:<42} {a['count']:<8} {a['lan_ip_url']}")
print("=" * 104)
print("Tip: Run 'immich-share --qr <number>' to display a scannable terminal QR code (e.g. immich-share --qr 1)")
print("     Run 'immich-share --sync' to force-refresh all device albums and manifest")
print("=" * 104)
EOF
