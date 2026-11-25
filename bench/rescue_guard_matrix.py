#!/usr/bin/env python3
"""rescue_guard_matrix.py — the documented gate guard matrix re-run with the
LIVE command map as it stands (count printed at runtime; HS-76.12..15 added
the navigation phrases to the HS-77.5 alias set — a number can only move
because the vocabulary moved it).

bench/gate_tune.py measured the shipped gate config (restricted grammar +
difflib >= 0.7, continuous 0.5 s context) against a one-phrase target:
noisy 14/14, quiet 10/10, guards 0/2 (bench/results/gate-tune-2026-11-24.md
§Recommendation). That script is the tuning evidence for exactly one target
phrase; this script re-runs the SAME fixtures through the SAME decode under
PRODUCTION matching — CommandGate armed with every say phrase of the live
grammar/commands.toml, best-ratio >= 0.7 wins — so a number can only move
because the wider vocabulary moved it. The new single-word entries are the
risk to measure: does "down" steal a noisy/quiet "page down" (best-ratio
tie-break), and do the two dictation guards now fire on anything.

Fixtures (identical to gate_tune's recommendation cell and to
tests/test_gate.py's regression sets):
  noisy  tests/fixtures/pagedown-noisy-raw/n00..n13.wav (owner-ruled 14 real
         "page down" utterances, session-20261124T035131, ±0.5 s pad)
  quiet  tests/fixtures/pagedown/gate_g*.wav (10 hits, session-20261123T233329)
  guards tests/fixtures/pagedown/guard_u01.wav + guard_u02.wav (dictation
         slices that must never fire)

Prints per-fixture decode, best matched phrase and the difflib ratios of
each decode against "page down", "down" and "up" (crosstalk report — this
script reports, it tunes nothing), then the three headline counts. Writes
no files. Reads only.

Run:  cd /project/voicectl && VOICECTL_OFFLOAD=/offload/voicectl \
          .venv/bin/python bench/rescue_guard_matrix.py
"""
from __future__ import annotations

import difflib
import sys
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
from voicectl.commandgate import CommandGate  # noqa: E402
from voicectl.grammar import load_map, normalize  # noqa: E402
from voicectl.stt.engines import (get_engine, load_profile,  # noqa: E402
                                  pcm_float, pin_threads)

SR = 16000
FX = REPO_ROOT / "tests" / "fixtures"


def read_floats(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 \
            and w.getframerate() == SR, f"{path}: want mono 16 kHz s16le"
        return pcm_float(w.readframes(w.getnframes()))


def main() -> int:
    profile = load_profile()
    pin_threads(profile)
    cmap = load_map(REPO_ROOT / "grammar" / "commands.toml")
    eng = get_engine("vosk")
    gate = CommandGate(eng, cmap.phrases())
    print(f"map: {len(gate.phrases)} phrases {list(gate.phrases)}")
    print(f"match rule: best difflib ratio >= {CommandGate.FUZZY_RATIO}\n")

    def probe(label: str, paths: list[Path], expect: str | None) -> int:
        hits = 0
        print(f"--- {label}")
        for p in paths:
            text = gate.text(read_floats(p))
            best = gate.match(text)
            key = " ".join(w for w in normalize(text).split() if w != "unk")
            ratios = " ".join(
                f"{ph}={difflib.SequenceMatcher(None, key, ph).ratio():.3f}"
                for ph in ("page down", "down", "up"))
            ok = (best == expect)
            hits += ok
            print(f"  {'OK ' if ok else 'MISS'} {p.parent.name}/{p.name}: "
                  f"decode={text!r} matched={best!r} | {ratios}")
        print(f"  => {label}: {hits}/{len(paths)}")
        return hits

    noisy = sorted((FX / "pagedown-noisy-raw").glob("n*.wav"))
    quiet = sorted((FX / "pagedown").glob("gate_g*.wav"))
    guards = sorted((FX / "pagedown").glob("guard_u0*.wav"))
    assert len(noisy) == 14 and len(quiet) == 10 and len(guards) == 2, \
        "fixture sets changed shape — fix the script, not the numbers"
    n = probe("noisy (expect page down x14)", noisy, "page down")
    q = probe("quiet (expect page down x10)", quiet, "page down")
    silent = probe("guards (expect no match x2)", guards, None)
    print(f"\nHEADLINE ({len(gate.phrases)}-phrase live map): noisy {n}/14, "
          f"quiet {q}/10, guards {2 - silent}/2 fired")
    return 0 if (n, q, silent) == (14, 10, 2) else 1


if __name__ == "__main__":
    raise SystemExit(main())
