#!/usr/bin/env bash
# Generate synced .en.srt subtitles locally using Whisper (Option B fallback)
# Usage:
#   ./whisper-subs.sh /path/to/episode.mkv
#   ./whisper-subs.sh bufflehead:"/mnt/mybook/media/TV/Northern_Exposure/Season 1/S01E01.mkv"
set -euo pipefail

MODEL="${WHISPER_MODEL:-medium.en}"
TARGET="${1:?Usage: $0 <local-file-or-bufflehead:/path/to/video>}"

if [[ "$TARGET" == bufflehead:* ]]; then
  REMOTE_PATH="${TARGET#bufflehead:}"
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  BASE="$(basename "$REMOTE_PATH")"
  STEM="${BASE%.*}"
  echo "Pulling audio from bufflehead:$REMOTE_PATH ..."
  ssh bufflehead "ffmpeg -v error -i $(printf '%q' "$REMOTE_PATH") -vn -ac 1 -ar 16000 -f wav -" > "$TMP_DIR/$STEM.wav"
  echo "Transcribing with Whisper ($MODEL)..."
  nix run nixpkgs#openai-whisper -- "$TMP_DIR/$STEM.wav" \
    --model "$MODEL" --language en --output_format srt --output_dir "$TMP_DIR"
  REMOTE_SRT="${REMOTE_PATH%.*}.en.srt"
  echo "Uploading $REMOTE_SRT ..."
  scp "$TMP_DIR/$STEM.srt" "bufflehead:$REMOTE_SRT"
  echo "Done: bufflehead:$REMOTE_SRT"
else
  OUT_DIR="$(dirname "$TARGET")"
  BASE="$(basename "$TARGET")"
  STEM="${BASE%.*}"
  echo "Transcribing $TARGET with Whisper ($MODEL)..."
  nix run nixpkgs#openai-whisper -- "$TARGET" \
    --model "$MODEL" --language en --output_format srt --output_dir "$OUT_DIR"
  mv -f "$OUT_DIR/$STEM.srt" "$OUT_DIR/$STEM.en.srt"
  echo "Done: $OUT_DIR/$STEM.en.srt"
fi
