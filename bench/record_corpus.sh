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

pause() { # wait for Enter on the REAL terminal (stdin may be redirected)
  read -r _ < /dev/tty
}
dur() { # wav duration in seconds, "?" on unreadable file
  python3 - "$1" <<'WAVEOF' 2>/dev/null || echo "?"
import sys, wave
w = wave.open(sys.argv[1]); print(f"{w.getnframes()/w.getframerate():.1f}")
WAVEOF
}
rec() { # rec DEST [expected-text] — Enter starts, Enter stops; existing take is kept
  local dest="$1" text="${2:-}"
  if [ -s "$dest" ] && [ "$(dur "$dest")" != "0."* ]; then
    log "exists $(dur "$dest")s -> skip (rm $(basename "$dest") to redo): $dest"; return
  fi
  log "READY -> Enter to speak (hard cap 15 s)"
  pause
  pw-record --rate=16000 --channels=1 "$dest" & local pid=$!
  sleep 0.3
  log "  REC -> go ahead. Enter to STOP when done."
  pause
  kill -INT "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
  printf '%s\n' "$text" > "${dest%.wav}.txt"   # edit if you deviated
  local d; d="$(dur "$dest")"
  case "$d" in ""|"?"|0.*) log "  WARN ${d}s — very short, likely empty take";; *) log "  ok ${d}s";; esac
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
  if [ -s "$CORPUS/long.wav" ] && [ "$(dur "$CORPUS/long.wav")" != "0."* ]; then
    log "long.wav exists $(dur "$CORPUS/long.wav")s -> skip (rm to redo)"
  else
    log "continuous read-aloud (~60 s) — read the passage naturally, pauses ok:"
    sed 's/^/    > /' "$PASS" >&2
    log "Enter to START reading (stops itself at 65 s)"; pause
    timeout 65 pw-record --rate=16000 --channels=1 "$CORPUS/long.wav" || true
    log "  $(dur "$CORPUS/long.wav")s recorded"
  fi
  cp "$PASS" "$CORPUS/long.txt"   # ground truth = the passage as written
else
  log "long_passage.txt missing — skipping long take"
fi

CMDS="$BENCH_DIR/commands.toml"
if [ ! -s "$CMDS" ]; then
  log "commands.toml missing — skipping command reps"
else
  log "command reps (each phrase x10) — speak ONLY the phrase"
  python - "$CMDS" "$CORPUS/commands" <<'PYEOF'
import sys, tomllib, pathlib, subprocess, time
sys.stdin = open("/dev/tty")   # input() must read the keyboard, not this heredoc
def pause(prompt):
    print(prompt, flush=True)
    sys.stdin.readline()
cmds = tomllib.loads(pathlib.Path(sys.argv[1]).read_text())
out = pathlib.Path(sys.argv[2])
for n, row in enumerate(cmds.get("commands", [])):
    phrase = row["phrase"]
    for rep in range(10):
        dest = out / f"cmd{n:02d}_{rep:02d}.wav"
        if dest.exists() and dest.stat().st_size > 16000:  # >0.5 s of 16k mono
            print(f"exists -> skip (delete to redo): {dest.name}", flush=True)
            continue
        pause(f">>> say: {phrase}  [{rep+1}/10]  (Enter to START)")
        p = subprocess.Popen(["pw-record", "--rate=16000", "--channels=1",
                              str(dest)])
        time.sleep(0.3)
        pause("    REC -> go ahead. Enter to STOP.")
        p.send_signal(2); p.wait()
        dest.with_suffix(".txt").write_text(phrase + "\n")
PYEOF
fi

log "corpus complete: $(find "$CORPUS" -name '*.wav' | wc -l) wavs — FILL the .txt expected files before benching"
