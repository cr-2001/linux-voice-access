#!/usr/bin/env bash
# record_corpus.sh — record the owner's B1 corpus with pw-record (16 kHz mono).
# WHAT: interactive PTT-style recorder: for each line in the utterance file,
#       press Enter to start speaking, Enter again to stop -> WAV into bench/corpus/.
#       Plus one ~60 s READ of a written passage (VAD-stitch test; the ground truth
#       ships as long_passage.txt — nothing to transcribe) and the command reps (x10).
# WHY:  rankings must use the owner's voice + glossary terms, not leaderboards.
# CHANGES: writes $CORPUS/*.wav; expected text auto-filled from the scripts —
#          edit only the .txt of takes where you deviated from the prompt.
# VERIFY: 20 prose/term wavs + 1 long.wav + command wavs; `ls $CORPUS`.
# RISK: none. Audio stays in the repo (bench/corpus/, gitignored).
set -euo pipefail
log() { echo "[$(date +%H:%M:%S)] $*" >&2; }
command -v pw-record >/dev/null || { echo "pw-record missing (pipeewire-utils)"; exit 1; }
BENCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORPUS="${CORPUS_DIR:-$BENCH_DIR/corpus}"
mkdir -p "$CORPUS/commands"

rec() { # rec DEST [expected-text] — Enter starts, Enter stops
  local dest="$1" text="${2:-}"
  log "READY -> Enter to speak (hard cap 15 s)"
  read -r _
  pw-record --rate=16000 --channels=1 "$dest" & local pid=$!
  sleep 0.3
  read -r _ || true
  kill -INT "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
  printf '%s\n' "$text" > "${dest%.wav}.txt"   # edit if you deviated
  log "recorded $dest  (fix $(basename "${dest%.wav}.txt") only if your words differed)"
}

UTTER="$CORPUS/utterances.txt"
[ -s "$UTTER" ] || cp "$BENCH_DIR/utterances.example.txt" "$UTTER"
i=0
while IFS= read -r line; do
  [ -n "$line" ] || continue
  i=$((i+1))
  log "utterance $i: $line"
  rec "$CORPUS/u$(printf '%02d' "$i").wav" "$line"
done < <(grep -v '^#' "$UTTER" | grep -v '^[[:space:]]*$')

PASS="$BENCH_DIR/long_passage.txt"
if [ -s "$PASS" ]; then
  log "continuous read-aloud (~60 s) — read the passage naturally, pauses ok:"
  sed 's/^/    > /' "$PASS" >&2
  log "Enter to start"; read -r _
  timeout 65 pw-record --rate=16000 --channels=1 "$CORPUS/long.wav" || true
  cp "$PASS" "$CORPUS/long.txt"   # ground truth = the passage as written
else
  log "long_passage.txt missing — skipping long take"
fi

CMDS="$BENCH_DIR/commands.toml"
log "command reps (each phrase x10) — speak ONLY the phrase"
python - "$CMDS" "$CORPUS/commands" <<'PYEOF' || log "commands.toml missing — skipping command reps"
import sys, tomllib, pathlib, subprocess, time
cmds, out = tomllib.loads(pathlib.Path(sys.argv[1]).read_text()), pathlib.Path(sys.argv[2])
for n, row in enumerate(cmds.get("commands", [])):
    phrase = row["phrase"]
    for rep in range(10):
        print(f">>> say: {phrase}  [{rep+1}/10]  (Enter to start, Enter to stop)")
        input()
        p = subprocess.Popen(["pw-record", "--rate=16000", "--channels=1",
                              str(out / f"cmd{n:02d}_{rep:02d}.wav")])
        time.sleep(0.3); input(); p.send_signal(2); p.wait()
        (out / f"cmd{n:02d}_{rep:02d}.txt").write_text(phrase + "\n")
PYEOF

log "corpus complete: $(find "$CORPUS" -name '*.wav' | wc -l) wavs — FILL the .txt expected files before benching"
