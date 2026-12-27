#!/usr/bin/env bash
# run_tests.sh — the whole pass/fail surface in one command.
# WHAT: 1) the pytest unit suite (one `pytest -q -ra` run over tests/, the
#       single unit-suite command — exit code is the verdict); 2) the
#       tracked-clip manifest scoring (tests/bench/align.py --manifest), the
#       eval runner mode that needs no new recordings.
# FLAGS: --bench  also replays the owner corpus through tests/bench/run.py
#        and gates the entry table against tests/bench/results/
#        board-baseline.json with compare.py (needs the untracked wavs;
#        skips with a note without them). --e2e runs the tests/e2e
#        scenarios (requires a booted guest; see docs/VM-PLAYBOOK.md).
# VERIFY: exit 0 = every surface green.
set -u
cd "$(dirname "$0")/.."
# Machine-local overrides (gitignored; pattern: scripts/run_tests.local.sh.example).
# Carries per-machine settings like the container models root - see AGENTS.md
# "Models are always available" (owner ruling 2026-12-27).
if [ -f scripts/run_tests.local.sh ]; then
  . scripts/run_tests.local.sh
fi
PY=${PY:-.venv/bin/python}
[ -x "$PY" ] || PY=python3
export PYTHONPATH=src
fail=0

# Gate 0: ruff lint over the whole repo (src, scripts, tests).
# Missing ruff = FAIL, never a silent skip.
if "$PY" -m ruff check src scripts tests; then
  echo "ruff gate: clean"
else
  fail=1
  echo "FAIL ruff gate (pip install --group dev)"
fi

# Gate 0b: typecheck ratchet - basedpyright (pyright-strict error
# surface) over src/ + scripts/, fails on growth vs tests/typecheck-baseline.json.
if "$PY" scripts/pyright_ratchet.py; then
  : # prints its own ACCEPT line
else
  fail=1
  echo "FAIL typecheck ratchet (see scripts/pyright_ratchet.py --help)"
fi

if "$PY" -m pytest -q -ra; then
  echo "unit files: all green"
else
  fail=1
fi

if ! "$PY" tests/bench/align.py --manifest tests/audio/recordings/manifest.jsonl \
     > /tmp/manifest-score.log 2>&1; then
  fail=1
  echo "FAIL manifest scoring (see /tmp/manifest-score.log)"
  grep -E "^FAIL" /tmp/manifest-score.log | head
else
  tail -1 /tmp/manifest-score.log
fi

if [ "${1:-}" = "--bench" ]; then
  if ls tests/audio/recordings/wavs/*.wav >/dev/null 2>&1; then
    rm -f /tmp/run-tests-board.json
    "$PY" tests/bench/run.py --out /tmp/run-tests-board.json > /tmp/run-tests-board.log 2>&1
    if [ ! -f /tmp/run-tests-board.json ]; then
      # run.py exits nonzero on RED takes too; a missing board is a crash.
      fail=1
      echo "FAIL corpus run (no board written; see /tmp/run-tests-board.log)"
    elif ! "$PY" tests/bench/compare.py tests/bench/results/board-baseline.json \
             /tmp/run-tests-board.json; then
      fail=1
      echo "FAIL board regressed vs tests/bench/results/board-baseline.json"
    fi
  else
    echo "SKIP bench: recording wavs absent (untracked; see recordings/README.md)"
  fi
elif [ "${1:-}" = "--e2e" ]; then
  for s in tests/e2e/scenarios/[ab]*.py; do
    name=$(basename "$s" .py)
    if ! "$PY" tests/e2e/run_scenario.py --scenario "$name"; then
      fail=1
      echo "FAIL scenario $name"
    fi
  done
fi

if [ "$fail" -eq 0 ]; then echo "run_tests: ALL GREEN"; else echo "run_tests: FAILURES"; fi
exit "$fail"
