#!/usr/bin/env bash
# tests/bench/record.sh — record one sheet as one continuous take.
#
#   tests/bench/record.sh say-down-eight-times   # or any sheet name without .md
#   tests/bench/record.sh say-down-eight-times --redo   # overwrite an existing take
#
# Prints the sheet you read from, starts the microphone on Enter, stops on
# the next Enter. Saves 16 kHz mono to tests/audio/recordings/wavs/<name>.wav
# where the test runner and its paired expectations will find it.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
name="${1:?usage: record.sh <sheet-name> [--redo]}"
redo="${2:-}"
sheet="$REPO/tests/audio/recordings/sheets/$name.md"
wav="$REPO/tests/audio/recordings/wavs/$name.wav"
command -v pw-record >/dev/null || { echo "pw-record missing (dnf install pipewire-utils)"; exit 1; }
[ -s "$sheet" ] || { echo "no such sheet: $sheet"; exit 1; }
if [ -s "$wav" ] && [ "$redo" != "--redo" ]; then
  echo "take exists: $wav  (pass --redo to record over it)"; exit 1
fi
mkdir -p "$(dirname "$wav")"
echo "--- read this now (also in $sheet) ---"
tail -n +9 "$sheet"
echo "---------------------------------------"
read -r -p "Press Enter to START recording... " </dev/tty
echo "REC - leave ~1 s of silence, then speak. Press Enter to STOP."
pw-record --rate=16000 --channels=1 "$wav" & pid=$!
sleep 1
read -r </dev/tty
kill -INT "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
python3 - "$wav" <<'EOF'
import sys, wave
w = wave.open(sys.argv[1])
print(f"saved {sys.argv[1]}  ({w.getnframes() / w.getframerate():.1f}s)")
EOF
