#!/usr/bin/env bash
# build-determinate-nix-zim.sh - Build and deploy Determinate Nix & Zero to Nix ZIM for Kiwix
set -euo pipefail

DEST_HOST="bufflehead.home.arpa"
DEST_DIR="/mnt/wdblack/kiwix"
TMP_DIR="/tmp/determinate-nix-build"
DATE_STAMP="$(date '+%Y-%m')"
ZIM_NAME="determinate_nix_en_all_${DATE_STAMP}.zim"
OUT_ZIM="/tmp/${ZIM_NAME}"

rm -rf "${TMP_DIR}"
mkdir -p "${TMP_DIR}"

echo "=== [1/4] Fetching Determinate Nix & Zero to Nix documentation ==="

python3 - "${TMP_DIR}" <<'PYEOF'
import concurrent.futures
import html
import os
import re
import struct
import sys
import urllib.parse
import urllib.request
import zlib
from bs4 import BeautifulSoup

tmp_dir = sys.argv[1]

DOCS_SITEMAP = "https://docs.determinate.systems/sitemap-0.xml"
ZTN_SITEMAP = "https://zero-to-nix.com/sitemap-0.xml"

def fetch_text(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "KiwixDeterminateBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")

docs_xml = fetch_text(DOCS_SITEMAP)
ztn_xml = fetch_text(ZTN_SITEMAP)

docs_urls = sorted(set(re.findall(r"<loc>(.*?)</loc>", docs_xml)))
ztn_urls = sorted(set(re.findall(r"<loc>(.*?)</loc>", ztn_xml)))

print(f"Found {len(docs_urls)} docs.determinate.systems URLs and {len(ztn_urls)} zero-to-nix.com URLs.")

def url_to_rel_path(url: str) -> tuple[str, str]:
    """Returns (prefix, rel_path) e.g. ('docs', 'determinate-nix/best-practices.html')."""
    p = urllib.parse.urlparse(url)
    path = p.path.strip("/")
    if "zero-to-nix.com" in p.netloc:
        prefix = "zero-to-nix"
    else:
        prefix = "docs"
    
    if not path:
        return prefix, "index.html"
    return prefix, f"{path}.html"

all_targets = {}
for u in docs_urls:
    all_targets[u] = url_to_rel_path(u)
for u in ztn_urls:
    all_targets[u] = url_to_rel_path(u)

def clean_and_render_page(raw_html: str, url: str) -> tuple[str, str]:
    soup = BeautifulSoup(raw_html, "html.parser")
    title_el = soup.find("title")
    title = title_el.get_text().strip() if title_el else "Determinate Nix Documentation"
    title = re.sub(r"\s*\|\s*Determinate Systems.*$", "", title).strip()

    for tag in soup(["script", "style", "nav", "header", "footer", "button", "aside"]):
        tag.decompose()

    # Find main content container
    main = (
        soup.find("main")
        or soup.find("article")
        or soup.find("div", class_=lambda c: c and "content" in c.lower())
        or soup.body
        or soup
    )

    # Rewrite internal absolute links to relative paths
    prefix, rel_path = all_targets[url]
    depth = (prefix + "/" + rel_path).count("/")
    up_prefix = "../" * depth

    for a in main.find_all("a", href=True):
        href = a["href"].strip()
        full_href = urllib.parse.urljoin(url, href)
        parsed_target = urllib.parse.urlparse(full_href)
        norm_url = f"{parsed_target.scheme}://{parsed_target.netloc}{parsed_target.path.rstrip('/')}/"
        if not norm_url.endswith("/"):
            norm_url += "/"
        
        # Match against our targets
        matched_target = None
        for cand_url, (c_prefix, c_rel) in all_targets.items():
            cand_norm = cand_url.rstrip("/") + "/"
            if norm_url == cand_norm:
                matched_target = f"{c_prefix}/{c_rel}"
                break
        
        if matched_target:
            hash_part = f"#{parsed_target.fragment}" if parsed_target.fragment else ""
            a["href"] = f"{up_prefix}{matched_target}{hash_part}"

    body_html = str(main)

    rendered = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)} - Determinate Nix Documentation</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      max-width: 900px;
      margin: 2rem auto;
      padding: 0 1.5rem;
      line-height: 1.6;
      color: #1e1e24;
      background: #fafafc;
    }}
    a {{ color: #53389e; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    pre {{
      background: #181926;
      color: #cad3f5;
      padding: 1rem;
      overflow-x: auto;
      border-radius: 8px;
      font-size: 0.95em;
    }}
    code {{
      font-family: ui-monospace, SFMono-Regular, "Fira Code", monospace;
      background: #eef0f6;
      padding: 0.15em 0.35em;
      border-radius: 4px;
      color: #4b32c3;
    }}
    pre code {{
      background: none;
      padding: 0;
      color: inherit;
    }}
    blockquote {{
      border-left: 4px solid #7c3aed;
      margin: 1.5rem 0;
      padding: 0.5rem 1rem;
      background: #f5f3ff;
      border-radius: 0 6px 6px 0;
    }}
    h1, h2, h3, h4 {{ color: #0f172a; font-weight: 600; margin-top: 1.5em; }}
    h1 {{ font-size: 2.2rem; border-bottom: 2px solid #e2e8f0; padding-bottom: 0.3em; }}
    .breadcrumbs {{ font-size: 0.9em; margin-bottom: 1.5rem; color: #64748b; }}
    .breadcrumbs a {{ color: #64748b; font-weight: 500; }}
  </style>
</head>
<body>
  <div class="breadcrumbs">
    <a href="{up_prefix}index.html">← Determinate Knowledge Home</a>
  </div>
  <main>
    {body_html}
  </main>
</body>
</html>
"""
    return title, rendered

def process_one(item):
    url, (prefix, rel_path) = item
    full_dest = os.path.join(tmp_dir, prefix, rel_path)
    os.makedirs(os.path.dirname(full_dest), exist_ok=True)
    try:
        raw = fetch_text(url)
        title, doc = clean_and_render_page(raw, url)
        with open(full_dest, "w", encoding="utf-8") as f:
            f.write(doc)
        return url, title, True
    except Exception as e:
        print(f"Error fetching {url}: {e}", file=sys.stderr)
        return url, "", False

print("Fetching and packaging 102 pages concurrently...")
manifest = []
with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
    for url, title, ok in ex.map(process_one, all_targets.items()):
        if ok:
            manifest.append((url, title, all_targets[url]))

print(f"Successfully processed {len(manifest)} pages.")

# Generate Master index.html
docs_items = []
ztn_items = []

for url, title, (prefix, rel_path) in sorted(manifest, key=lambda x: x[1]):
    target_link = f"{prefix}/{rel_path}"
    link_html = f'<li><a href="{target_link}">{html.escape(title)}</a></li>'
    if prefix == "docs":
        docs_items.append(link_html)
    else:
        ztn_items.append(link_html)

index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Determinate Nix & Zero to Nix Documentation</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      max-width: 960px;
      margin: 2.5rem auto;
      padding: 0 1.5rem;
      line-height: 1.6;
      color: #1e1e24;
      background: #fafafc;
    }}
    h1 {{ font-size: 2.4rem; color: #4338ca; margin-bottom: 0.2rem; }}
    h2 {{ color: #1e293b; border-bottom: 2px solid #e2e8f0; padding-bottom: 0.3em; margin-top: 2rem; }}
    a {{ color: #4f46e5; text-decoration: none; font-weight: 500; }}
    a:hover {{ text-decoration: underline; }}
    .subtitle {{ font-size: 1.15rem; color: #64748b; margin-bottom: 2rem; }}
    .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 2rem; margin-top: 1.5rem; }}
    @media (max-width: 700px) {{ .grid {{ grid-template-columns: 1fr; }} }}
    .card {{ background: white; padding: 1.5rem; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border: 1px solid #e2e8f0; }}
    ul {{ list-style-type: none; padding-left: 0; }}
    li {{ margin: 0.5rem 0; }}
    .tag {{ display: inline-block; font-size: 0.75rem; text-transform: uppercase; font-weight: 700; padding: 0.2em 0.5em; border-radius: 4px; background: #ede9fe; color: #5b21b6; margin-right: 0.5rem; }}
  </style>
</head>
<body>
  <h1>Determinate Nix Documentation</h1>
  <div class="subtitle">Complete offline technical guides for Determinate Nix, FlakeHub & Zero to Nix.</div>

  <div class="grid">
    <div class="card">
      <h2><span class="tag">Technical Guides</span>Determinate Systems Docs</h2>
      <p>Documentation on Determinate Nix daemon (<code>determinate-nixd</code>), FlakeHub CLI (<code>fh</code>), binary caches, lazy trees, parallel eval, and enterprise CI.</p>
      <ul>
        {"".join(docs_items)}
      </ul>
    </div>
    <div class="card">
      <h2><span class="tag">Tutorials</span>Zero to Nix Guides</h2>
      <p>Actionable, flakes-centric learning paths from fundamentals to advanced developer environments and hermetic builds.</p>
      <ul>
        {"".join(ztn_items)}
      </ul>
    </div>
  </div>
</body>
</html>
"""

with open(os.path.join(tmp_dir, "index.html"), "w", encoding="utf-8") as f:
    f.write(index_html)

# Generate 48x48 Determinate Indigo/Purple Logo PNG (#4F46E5)
w, h = 48, 48
raw = b""
for y in range(h):
    raw += b"\x00"
    for x in range(w):
        raw += bytes([79, 70, 229]) # Indigo #4F46E5

def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw))
png += chunk(b"IEND", b"")
with open(os.path.join(tmp_dir, "logo.png"), "wb") as f:
    f.write(png)

print("HTML staging and logo generation complete.")
PYEOF

echo "=== [2/4] Packaging with zimwriterfs ==="
ZIM_TOOLS=$(nix build --no-link --print-out-paths nixpkgs#zim-tools)/bin/zimwriterfs

"${ZIM_TOOLS}" \
  -w index.html \
  -I logo.png \
  -l eng \
  -n determinate-nix \
  -t "Determinate Nix Documentation" \
  -d "Determinate Nix, FlakeHub and Zero to Nix documentation" \
  -c "Determinate Systems" \
  -p "12AngryPeople" \
  "${TMP_DIR}" \
  "${OUT_ZIM}"

echo "=== [3/4] Deploying to ${DEST_HOST}:${DEST_DIR} ==="
scp "${OUT_ZIM}" "${DEST_HOST}:/tmp/${ZIM_NAME}"
ssh "${DEST_HOST}" "sudo mv /tmp/${ZIM_NAME} ${DEST_DIR}/${ZIM_NAME} && \
sudo kiwix-manage ${DEST_DIR}/library.xml add ${DEST_DIR}/${ZIM_NAME} && \
sudo systemctl restart kiwix-serve"

echo "=== [4/4] Cleaning up ==="
rm -rf "${TMP_DIR}" "${OUT_ZIM}"
echo "[SUCCESS] Determinate Nix Documentation ZIM (${ZIM_NAME}) deployed and live on http://kiwix.home.arpa:8085"
