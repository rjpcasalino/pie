#!/usr/bin/env bash
# build-nix-docs-zims.sh - Build and deploy Nix Reference & Nixpkgs Manual ZIMs for Kiwix
set -euo pipefail

DEST_HOST="bufflehead.home.arpa"
DEST_DIR="/mnt/wdblack/kiwix"
TMP_DIR="/tmp/nix-zims-build"
rm -rf "${TMP_DIR}"
mkdir -p "${TMP_DIR}"

echo "=== [1/4] Building Documentation via Nix ==="
NIX_DOC_PATH=$(nix build --no-link --print-out-paths nixpkgs#nix.doc)/share/doc/nix/manual
NIXPKGS_DOC_PATH=$(nix build --no-link --print-out-paths nixpkgs#nixpkgs-manual)/share/doc/nixpkgs

echo "Nix Manual Path: ${NIX_DOC_PATH}"
echo "Nixpkgs Manual Path: ${NIXPKGS_DOC_PATH}"

ZIM_TOOLS=$(nix build --no-link --print-out-paths nixpkgs#zim-tools)/bin/zimwriterfs

generate_logo() {
  local target="$1"
  python3 -c '
import zlib, struct, sys
w, h = 48, 48
raw = b""
for y in range(h):
    raw += b"\x00"
    for x in range(w):
        raw += bytes([82, 119, 195]) # Nix blue #5277C3

def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw))
png += chunk(b"IEND", b"")
with open(sys.argv[1], "wb") as f:
    f.write(png)
' "${target}"
}

echo "=== [2/4] Packaging Nix Reference Manual ZIM ==="
STAGE_NIX="${TMP_DIR}/nix_manual"
mkdir -p "${STAGE_NIX}"
cp -r "${NIX_DOC_PATH}"/* "${STAGE_NIX}/"
generate_logo "${STAGE_NIX}/logo.png"

OUT_NIX_ZIM="${TMP_DIR}/nix_manual_en_2.35.zim"
"${ZIM_TOOLS}" \
  -w index.html \
  -I logo.png \
  -l eng \
  -n nix-manual \
  -t "Nix Reference Manual" \
  -d "Official Nix Reference Manual (CLI, Flakes, Expressions & Builtins)" \
  -c "NixOS Foundation" \
  -p "12AngryPeople" \
  "${STAGE_NIX}" \
  "${OUT_NIX_ZIM}"

echo "=== [3/4] Packaging Nixpkgs Manual ZIM ==="
STAGE_PKGS="${TMP_DIR}/nixpkgs_manual"
mkdir -p "${STAGE_PKGS}"
cp -r "${NIXPKGS_DOC_PATH}"/* "${STAGE_PKGS}/"
generate_logo "${STAGE_PKGS}/logo.png"

OUT_PKGS_ZIM="${TMP_DIR}/nixpkgs_manual_en_26.11.zim"
"${ZIM_TOOLS}" \
  -w index.html \
  -I logo.png \
  -l eng \
  -n nixpkgs-manual \
  -t "Nixpkgs 26.11 Manual" \
  -d "Official Nixpkgs Manual (pkgs.mkShell, stdenv, package builders & library)" \
  -c "NixOS Foundation" \
  -p "12AngryPeople" \
  "${STAGE_PKGS}" \
  "${OUT_PKGS_ZIM}"

echo "=== [4/4] Deploying to ${DEST_HOST}:${DEST_DIR} ==="
scp "${OUT_NIX_ZIM}" "${OUT_PKGS_ZIM}" "${DEST_HOST}:/tmp/"
ssh "${DEST_HOST}" "sudo mv /tmp/nix_manual_en_2.35.zim /tmp/nixpkgs_manual_en_26.11.zim ${DEST_DIR}/ && \
sudo kiwix-manage ${DEST_DIR}/library.xml add ${DEST_DIR}/nix_manual_en_2.35.zim && \
sudo kiwix-manage ${DEST_DIR}/library.xml add ${DEST_DIR}/nixpkgs_manual_en_26.11.zim && \
sudo systemctl restart kiwix-serve"

rm -rf "${TMP_DIR}"
echo "[SUCCESS] Nix Reference & Nixpkgs Manual ZIMs successfully deployed to ${DEST_HOST}"
