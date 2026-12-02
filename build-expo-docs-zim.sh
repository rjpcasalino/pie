#!/usr/bin/env bash
# build-expo-docs-zim.sh - Build and deploy Expo Documentation ZIM for Kiwix
set -euo pipefail

WORK_DIR="/tmp/expo-docs-build"
DATE_STAMP="$(date '+%Y-%m')"
ZIM_NAME="expo_en_all_${DATE_STAMP}.zim"
OUT_ZIM="/tmp/${ZIM_NAME}"
DEST_HOST="bufflehead.home.arpa"
DEST_DIR="/mnt/wdblack/kiwix"

echo "=== [1/4] Fetching Expo docs from https://docs.expo.dev/llms.txt ==="
rm -rf "${WORK_DIR}"
mkdir -p "${WORK_DIR}"

python3 - "${WORK_DIR}" <<'PYEOF'
import concurrent.futures
import html
import os
import re
import struct
import sys
import urllib.request
import zlib

work_dir = sys.argv[1]
BASE_URL = "https://docs.expo.dev"
LLMS_TXT_URL = f"{BASE_URL}/llms.txt"

def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "KiwixExpoBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")

def inline_md(text: str) -> str:
    # Escape HTML first
    text = html.escape(text)
    # Inline code
    code_spans = []
    def save_code(m):
        code_spans.append(f"<code>{m.group(1)}</code>")
        return f"\x00CODE{len(code_spans)-1}\x00"
    text = re.sub(r"`([^`]+)`", save_code, text)
    # Links [label](url)
    def repl_link(m):
        label, href = m.group(1), m.group(2)
        if href.startswith(BASE_URL + "/") and href.endswith(".md"):
            rel = href[len(BASE_URL) + 1:-3] + ".html"
            return f'<a href="/{rel}">{label}</a>'
        return f'<a href="{href}">{label}</a>'
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", repl_link, text)
    # Bold & italic
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)
    # Restore code spans
    for i, span in enumerate(code_spans):
        text = text.replace(f"\x00CODE{i}\x00", span)
    return text

def md_to_html(md_text: str, fallback_title: str) -> tuple[str, str]:
    # Strip YAML frontmatter if present
    title = fallback_title
    if md_text.startswith("---\n"):
        end = md_text.find("\n---\n", 4)
        if end != -1:
            fm = md_text[4:end]
            m = re.search(r"^title:\s*['\"]?(.+?)['\"]?\s*$", fm, re.MULTILINE)
            if m:
                title = m.group(1).strip()
            md_text = md_text[end + 5:]

    lines = md_text.splitlines()
    out = []
    in_code = False
    code_lang = ""
    code_buf = []
    in_list = False

    def close_list():
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for line in lines:
        if line.startswith("```"):
            if not in_code:
                close_list()
                in_code = True
                code_lang = line[3:].strip()
                code_buf = []
            else:
                in_code = False
                cls = f' class="language-{html.escape(code_lang)}"' if code_lang else ""
                out.append(f"<pre><code{cls}>{html.escape(chr(10).join(code_buf))}</code></pre>")
            continue
        if in_code:
            code_buf.append(line)
            continue

        stripped = line.strip()
        if not stripped:
            close_list()
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            close_list()
            lvl = len(m.group(1))
            heading_text = m.group(2).strip()
            if lvl == 1 and title == fallback_title:
                title = heading_text
            out.append(f"<h{lvl}>{inline_md(heading_text)}</h{lvl}>")
            continue

        if re.match(r"^[-*+]\s+", stripped):
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = re.sub(r"^[-*+]\s+", "", stripped)
            out.append(f"<li>{inline_md(item)}</li>")
            continue

        if stripped.startswith("> "):
            close_list()
            out.append(f"<blockquote>{inline_md(stripped[2:])}</blockquote>")
            continue

        close_list()
        out.append(f"<p>{inline_md(stripped)}</p>")

    if in_code and code_buf:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
    close_list()

    body = "\n".join(out)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)} - Expo Documentation</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; line-height: 1.6; color: #111; }}
    pre {{ background: #f4f4f6; padding: 1rem; overflow-x: auto; border-radius: 6px; }}
    code {{ font-family: ui-monospace, SFMono-Regular, monospace; background: #f4f4f6; padding: 0.1em 0.3em; border-radius: 3px; }}
    pre code {{ background: none; padding: 0; }}
    blockquote {{ border-left: 4px solid #4630eb; margin: 1rem 0; padding: 0.25rem 1rem; background: #f8f7ff; }}
  </style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""
    return title, doc

print("Downloading llms.txt...")
llms_txt = fetch_text(LLMS_TXT_URL)

# Write index.html from llms.txt (using relative links without leading slash)
_, index_html = md_to_html(llms_txt, "Expo Documentation")
index_html = index_html.replace('href="/', 'href="')
with open(os.path.join(work_dir, "index.html"), "w", encoding="utf-8") as f:
    f.write(index_html)

urls = sorted(set(re.findall(r"https://docs\.expo\.dev/[^)\s]+\.md", llms_txt)))
print(f"Found {len(urls)} documentation pages. Fetching concurrently...")

ok = 0
failed = 0

def process_url(url: str) -> bool:
    rel_md = url[len(BASE_URL) + 1:]
    rel_html = rel_md[:-3] + ".html"
    dest_path = os.path.join(work_dir, rel_html)
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    fallback_title = os.path.splitext(os.path.basename(rel_md))[0].replace("-", " ").title()
    try:
        md_content = fetch_text(url, timeout=20)
        _, page_html = md_to_html(md_content, fallback_title)
        # Convert root-relative links to relative depth
        depth = rel_html.count("/")
        prefix = "../" * depth
        page_html = page_html.replace('href="/', f'href="{prefix}')
        with open(dest_path, "w", encoding="utf-8") as f:
            f.write(page_html)
        return True
    except Exception as e:
        print(f"[WARN] Failed {url}: {e}", file=sys.stderr)
        return False

with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    for res in ex.map(process_url, urls):
        if res:
            ok += 1
        else:
            failed += 1

print(f"Done fetching Expo docs: {ok} succeeded, {failed} failed.")

# Generate 48x48 Expo dark/indigo logo PNG
w, h = 48, 48
raw = b""
for y in range(h):
    raw += b"\x00"
    for x in range(w):
        raw += bytes([28, 32, 36])  # Expo dark slate #1C2024

def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw))
png += chunk(b"IEND", b"")
with open(os.path.join(work_dir, "logo.png"), "wb") as f:
    f.write(png)
PYEOF

echo "=== [2/4] Packaging with zimwriterfs ==="
ZIM_TOOLS=$(nix build --no-link --print-out-paths nixpkgs#zim-tools)/bin/zimwriterfs
"${ZIM_TOOLS}" \
  -w index.html \
  -I logo.png \
  -l eng \
  -n expo-docs \
  -t "Expo Documentation" \
  -d "Official Expo & Expo Router documentation (SDK, CLI, EAS, Config Plugins)" \
  -c "Expo" \
  -p "12AngryPeople" \
  "${WORK_DIR}" \
  "${OUT_ZIM}"

echo "=== [3/4] Deploying to ${DEST_HOST}:${DEST_DIR} ==="
scp "${OUT_ZIM}" "${DEST_HOST}:/tmp/${ZIM_NAME}"
ssh "${DEST_HOST}" "sudo mv /tmp/${ZIM_NAME} ${DEST_DIR}/${ZIM_NAME} && sudo kiwix-manage ${DEST_DIR}/library.xml add ${DEST_DIR}/${ZIM_NAME} && sudo systemctl restart kiwix-serve"

echo "=== [4/4] Cleaning up ==="
rm -rf "${WORK_DIR}" "${OUT_ZIM}"
echo "[SUCCESS] Expo Documentation ZIM (${ZIM_NAME}) deployed and live on http://kiwix.home.arpa:8085"
