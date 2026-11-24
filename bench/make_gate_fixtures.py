#!/usr/bin/env python3
"""make_gate_fixtures.py — build the vosk command-gate regression fixtures
(one-shot, deterministic, byte-identical on rerun; writes nothing outside
tests/fixtures/pagedown/).

What it writes, and why each file exists:

  gate_g<N>.wav   the ±0.35 s CONTINUOUS context slice the daemon's command
                  gate slices around the segment's engine span
                  (chunk[start_sample-5600 : end_sample+5600], clamped) for
                  each of the 10 "page down" mishearings of the owner
                  session session-20261123T233329 that vosk decodes stably
                  as the command — the tuning sweep's `vosk/live/c` 10/11
                  result, g26 excluded. The hit set is read from the sweep
                  artifact (all three repeats decode, cell not flagged
                  unstable), never hardcoded.
  guard_u01.wav   the owner dictation clips sliced like a segment per
  guard_u02.wav   simulate_pipeline.py's guard method: the whole wav is the
                  segment, so the ±0.35 s context is real audio clamped at
                  both file edges — i.e. the complete wav, mirroring the
                  run_guards "clamped" variant (never the zero-pad one:
                  silence padding is the measured-worse input shape). The
                  gate must NOT fire on these.
  expected.json   {file: {"expect": "page down" | "not-command",
                  "category": ...}} — consumed by tests/test_gate.py.

Inputs (all read-only, all repo-relative):
  debug-captures/session-20261123T233329/chunk-000.wav   continuous session audio
  bench/corpus/page-down-20261123/manifest.json          window offsets + category
  bench/results/page-down-tuning-20261123.json           the stable-hit decodes (vosk/live/c)
  bench/results/page-down-simulation-2026-11-24.json     guard cross-check (no false fire)
  bench/corpus/u01.wav, bench/corpus/u02.wav             guard audio

Run:  cd /project/voicectl && .venv/bin/python bench/make_gate_fixtures.py
"""
from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
from voicectl.grammar import normalize  # noqa: E402  (same match key the router uses)

SR = 16000
GATE_PAD_SAMP = 5600  # ±0.35 s at 16 kHz — the gate context, tuning variant c
CAPTURE = REPO_ROOT / "debug-captures" / "session-20261123T233329" / "chunk-000.wav"
MANIFEST = REPO_ROOT / "bench/corpus/page-down-20261123/manifest.json"
TUNING_JSON = REPO_ROOT / "bench/results/page-down-tuning-20261123.json"
SIM_JSON = REPO_ROOT / "bench/results/page-down-simulation-2026-11-24.json"
CORPUS = REPO_ROOT / "bench/corpus"
OUT = REPO_ROOT / "tests/fixtures/pagedown"


def read_body(path: Path) -> bytes:
    """s16le mono 16 kHz frames — the one shape the gate boundary accepts."""
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 \
            and w.getframerate() == SR, f"{path} must be mono 16 kHz s16le"
        return w.readframes(w.getnframes())


def write_wav(path: Path, body: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(body)


def stable_hits(phrase_norm: str) -> dict[int, str]:
    """g -> category for every failure fixture the vosk/live layer's variant c
    (continuous ±0.35 s slice) decoded to the phrase on ALL its repeats with
    no instability flag — the exact 10/11 the tuning report shipped."""
    art = json.loads(TUNING_JSON.read_text())
    assert art["phrase"] == "page down" and art["pad_s"] * SR == GATE_PAD_SAMP
    layer = next(l for l in art["layers"]
                 if l.get("engine") == "vosk" and l.get("knob") == "live")
    entries = {e["g"]: e for e in
               json.loads(MANIFEST.read_text())["entries"]}
    hits: dict[int, str] = {}
    for cell in layer["cells"]:
        if cell["variant"] != "c" or cell["g"] not in entries:
            continue
        all_hit = (not cell["unstable"]
                   and all(normalize(t) == phrase_norm for t in cell["texts"]))
        if all_hit:
            hits[cell["g"]] = entries[cell["g"]]["category"]
    assert len(hits) == len(entries) - 1, \
        f"expected {len(entries) - 1} stable hits among {len(entries)} " \
        f"fixtures, got {sorted(hits)}"
    return hits


def main() -> int:
    phrase_norm = normalize("page down")
    chunk = read_body(CAPTURE)
    n_samples = len(chunk) // 2
    entries = {e["g"]: e for e in json.loads(MANIFEST.read_text())["entries"]}
    OUT.mkdir(parents=True, exist_ok=True)
    expected: dict[str, dict[str, str]] = {}

    for g, category in sorted(stable_hits(phrase_norm).items()):
        e = entries[g]
        lo = max(0, e["start_sample"] - GATE_PAD_SAMP)
        hi = min(n_samples, e["end_sample"] + GATE_PAD_SAMP)
        name = f"gate_g{g}.wav"
        write_wav(OUT / name, chunk[lo * 2:hi * 2])
        expected[name] = {"expect": "page down", "category": category}
        print(f"wrote {name} ({(hi - lo) / SR:.2f} s continuous slice "
              f"[{lo}:{hi}] of chunk-000, category {category})")

    # Guards: mirror run_guards' clamped variant — the whole wav is the
    # segment, so its ±0.35 s context clamps to the file itself. The
    # simulation artifact must record both guards as not firing.
    sim = json.loads(SIM_JSON.read_text())
    sim_guards = {row["wav"]: row for row in sim["guards_per_repeat"][0]}
    assert set(sim_guards) == {"u01.wav", "u02.wav"}
    assert not any(r["vosk_clamped_fires"] and r["vosk_zeropad_fires"]
                   for r in sim_guards.values()), "guard fired in the sim"
    for wav_name in ("u01.wav", "u02.wav"):
        name = "guard_" + wav_name
        write_wav(OUT / name, read_body(CORPUS / wav_name))
        expected[name] = {"expect": "not-command", "category": "GUARD-DICTATION"}
        print(f"wrote {name} (guard, clamped ±0.35 s = the full clip)")

    (OUT / "expected.json").write_text(
        json.dumps(expected, indent=1, sort_keys=True) + "\n")
    print(f"wrote expected.json ({len(expected)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
