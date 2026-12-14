#!/usr/bin/env python3
"""simulate_pipeline.py — end-to-end SIMULATION of the proposed page-down pipeline
over the full continuous capture, scored per real utterance (no daemon, no src edits).

Proposed pipeline (tests/bench/results/page-down-tuning-2026-11-23.md recommendation +
tests/bench/results/page-down-missed-2026-11-24.md VAD combo t0.3/m0.25/e1.5):
  1. StreamVad(end_silence_s=1.5, threshold=0.3, min_speech_duration=0.25) over the
     whole chunk in 160 ms frames (reuses bench/find_missed_utterances.replay).
  2. Gate per popped segment: vosk on the continuous slice
     chunk[start_sample-5600 : end_sample+5600] (the tuning sweep's variant c, ±0.35 s
     of real audio around the engine-input span = segment_emit [lo:hi]).
     grammar.normalize(vosk) == "page down"  =>  COMMAND fires.
  3. Else dictation: parakeet on the exact engine-input samples (live-style bytes).
     normalize == "page down" => COMMAND fires anyway (router-as-today);
     empty text => EMPTY; anything else => PASTED.

EXPECTED (ground truth for scoring) = the union of
  (a) the 29 live segment windows (events.jsonl segment_emit spans),
  (b) every MISSED window from the missed audit (manifest grid utterances) AND the
      whisper jsonl (class=MISSED); windows whose [start-0.4 s, end+0.4 s] touch merge,
      provenance kept per contributing source,
  (c) whisper's stretched-artifact windows ONLY when they sit >= 2 s outside every
      real window — those count separately as ARTIFACT-LIKELY, never in the headline.

Owner ground truth: every utterance in this session was the command "page down".

Determinism: the VAD pass is deterministic; vosk decodes nondeterministically on a
few borderline clips (tuning report: ~4 %), so every pop is decoded --repeats times
(2 by default) and cells whose text/verdict disagree across repeats are reported as
FLIP CELLS with the verbatim variants. Headline numbers use repeat 0; a window whose
fire flag flipped is additionally flagged conservative (it might not have fired).

Guards (must pass or exit 2): vosk gate on the two tests/audio/corpus dictation wavs sliced
like a segment (clamped AND zero-padded) must not fire; parakeet on those exact wavs
must be byte-equal to the tuning report's baseline strings.

Outputs (deterministic, no timestamps): tests/bench/results/page-down-simulation-2026-11-24.md
and .json. Usage:
    .venv/bin/python bench/simulate_pipeline.py [--repeats 2] [--capture DIR]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "bench"))
import find_missed_utterances as fm                     # noqa: E402  (replay, join, consts)
from voicectl import debuganalyze as da                 # noqa: E402
from voicectl.grammar import normalize                  # noqa: E402
from voicectl.stt.engines import (                      # noqa: E402
    get_engine, load_profile, pcm_float, pin_threads,
)

SR = da.SAMPLE_RATE
PHRASE_NORM = normalize(fm.PHRASE)                      # "page down"
CAPTURE_DEFAULT = REPO_ROOT / "debug-captures" / "session-20261123T233329"
MISS_MANIFEST = REPO_ROOT / "tests/audio/corpus/page-down-missed/manifest_missed.json"
WHISPER_JSONL = fm.WHISPER_JSONL
WHISPER_MD = REPO_ROOT / "tests/bench/results/page-down-full-transcribe-2026-11-24.md"
RESULT_MD = REPO_ROOT / "tests/bench/results/page-down-simulation-2026-11-24.md"
RESULT_JSON = REPO_ROOT / "tests/bench/results/page-down-simulation-2026-11-24.json"
CORPUS = REPO_ROOT / "tests/audio/corpus"

GATE_PAD_SAMP = 5600          # vosk gate context slice, ±0.35 s (tuning variant c)
ENGINE_PAD_SAMP = 2400        # StreamVad PAD_S = 0.15 s: engine span = raw bounds ±2400
DET_BACK_SAMP = 4800          # a pop counts for a window from 0.3 s before its start
DET_FWD_SAMP = 9600           # ... to 0.6 s after its end
MERGE_TOUCH_SAMP = 6400       # EXPECTED windows merge when padded ±0.4 s ranges touch
ART_OUT_SAMP = 2 * SR         # artifact windows join EXPECTED only >= 2 s outside all
GRID_COMBO_KEY = "t0.3/m0.25/e1.5"
PROPOSED = (0.3, 0.25, 1.5)   # threshold, min_speech, end_silence (fm.replay order)

# Parakeet rule-a baseline, byte-for-byte from tests/bench/results/page-down-tuning-2026-11-23.md.
GUARD_BASELINE = {
    "u01.wav": ("Quick note for later. The kitchen shelf needs a label "
                "and the invoice is due Friday."),
    "u02.wav": "Reminder to call the clinic on Monday morning about the new prescription refill.",
}


@dataclass
class Window:
    """One expected real utterance (or, when artifact=True, one ARTIFACT-LIKELY window)."""
    kind_id: int
    start: int
    end: int
    sources: list[str] = field(default_factory=list)
    artifact: bool = False
    live_g: str | None = None      # live group id when a live segment contributes

    @property
    def start_s(self) -> float:
        return self.start / SR

    @property
    def end_s(self) -> float:
        return self.end / SR


def fmt_s(samples: int) -> str:
    return f"{samples / SR:.2f}"


# --- EXPECTED --------------------------------------------------------------------

def live_segment_windows(events: list[dict]) -> dict[str, tuple[int, int]]:
    """g -> engine-input span [start_sample, end_sample) of each live segment
    (segment_emit; fallback [vad_onset, vad_offset] when segment_emit is missing)."""
    span: dict[str, tuple[int, int]] = {}
    for ev in events:
        g = ev.get("g")
        if not isinstance(g, str):
            continue
        if ev.get("ev") == "vad_onset":
            span.setdefault(g, [int(ev["sample"]), -1])  # type: ignore[list-item]
        elif ev.get("ev") == "vad_offset" and g in span and span[g][1] < 0:
            span[g][1] = int(ev["sample"])               # type: ignore[index]
        elif ev.get("ev") == "segment_emit":
            span[g] = [int(ev["start_sample"]), int(ev["end_sample"])]
    return {g: (s, e if e >= 0 else s) for g, (s, e) in span.items()}


def parse_artifact_windows(md_text: str) -> list[tuple[int, int, str]]:
    """The 'Held out of the count' lines of the full-transcribe report:
    (start_samp, end_samp, 'stretched'|'repeat')."""
    section = md_text.split("## Held out of the count", 1)
    if len(section) != 2:
        raise SystemExit("full-transcribe md: 'Held out of the count' section not found")
    out: list[tuple[int, int, str]] = []
    for line in section[1].split("##", 1)[0].splitlines():
        m = re.match(r"- \[(\d+\.\d+) s \.\. (\d+\.\d+) s\]", line.strip())
        if not m:
            continue
        a, b = (int(round(float(m.group(i)) * SR)) for i in (1, 2))
        if "over-long phrase" in line:
            out.append((a, b, "stretched"))
        elif "merged repeat" in line:
            out.append((a, b, "repeat"))
    return out


def build_expected(events: list[dict], segments: list[fm.Segment],
                   manifest: dict, jsonl: list[dict], md_text: str):
    """(real windows merged, kept artifact windows, audit info)."""
    live = live_segment_windows(events)
    raw: list[Window] = []
    for seg in segments:
        s, e = live[seg.g]
        raw.append(Window(-1, s, e, [f"live:{seg.g}"], live_g=seg.g))
    for u in manifest["grid_missed_utterances"]:
        raw.append(Window(-1, int(u["start_sample"]), int(u["end_sample"]),
                          [f"grid:{Path(u['slice']).stem}"]))
    for rec in jsonl:
        if rec.get("class") == "MISSED":
            raw.append(Window(-1, int(rec["start_sample"]), int(rec["end_sample"]),
                              [f"whisper:#{rec['n']}"]))

    # Merge windows whose [start-0.4 s, end+0.4 s] ranges touch; keep provenance.
    raw.sort(key=lambda w: (w.start, w.end))
    merged: list[Window] = []
    for w in raw:
        if merged and w.start - merged[-1].end <= MERGE_TOUCH_SAMP:
            m = merged[-1]
            m.end = max(m.end, w.end)
            m.sources += w.sources
            m.live_g = m.live_g or w.live_g
        else:
            merged.append(w)
    for i, w in enumerate(merged):
        w.kind_id = i

    # Artifact candidates: chain touching artifacts, keep only those >= 2 s outside
    # every real merged window.
    cands = parse_artifact_windows(md_text)
    cands.sort()
    chains: list[list] = []
    for a, b, kind in cands:
        if chains and a - chains[-1][1] <= MERGE_TOUCH_SAMP:
            chains[-1][1] = max(chains[-1][1], b)
            chains[-1][2].append(kind)
        else:
            chains.append([a, b, [kind]])
    artifacts: list[Window] = []
    dropped: list[dict] = []
    for a, b, kinds in chains:
        outside = all(b + ART_OUT_SAMP < w.start or a - ART_OUT_SAMP > w.end
                      for w in merged)
        if outside:
            artifacts.append(Window(-1, a, b,
                                    [f"artifact:{k}" for k in kinds], artifact=True))
        else:
            dropped.append({"start_s": round(a / SR, 3), "end_s": round(b / SR, 3),
                            "kinds": kinds})
    artifacts.sort(key=lambda w: w.start)
    for i, w in enumerate(artifacts):
        w.kind_id = len(merged) + i
    return merged, artifacts, {"raw_real": len(raw), "merged_real": len(merged),
                               "live": len(live), "artifact_candidates": len(cands),
                               "artifact_chains": len(chains),
                               "artifact_kept": len(artifacts), "artifact_dropped": dropped}


def live_outcome(seg: fm.Segment) -> str:
    if seg.is_command:
        return "COMMAND"
    if seg.empty:
        return "EMPTY"
    return "PASTED"


# --- DETECTION ---------------------------------------------------------------------

def detect(samples, threshold: float, min_speech: float, end_silence: float) -> list[dict]:
    """Whole chunk through the real StreamVad; one row per pop with the engine-input
    span [lo, hi) reconstructed the way vad._pop slices it (raw bounds ± PAD_S clamped).
    replay()'s own audio list is UNSCALED int16-as-float (a quirk of the old harness),
    so all engine bytes are rebuilt here through pcm_float (the engines.py contract)."""
    n = len(samples)
    pops = fm.replay(samples, 0, n, threshold, min_speech, end_silence)
    for p in pops:
        lo = max(0, p["raw_start"] - ENGINE_PAD_SAMP)
        hi = min(n, p["raw_end"] + ENGINE_PAD_SAMP)
        if len(p["audio"]) != hi - lo:
            raise SystemExit(f"pop span mismatch: audio {len(p['audio'])} vs [{lo},{hi})")
        p["lo"], p["hi"] = lo, hi
    return pops


def align_live(pops: list[dict], segments: list[fm.Segment]) -> tuple[list[str], list[int]]:
    """pops aligned to live segments (raw_start within fm.ALIGN_TOL_S of vad_onset);
    returns (live g's with no aligned pop, aligned pop idxs)."""
    tol = int(fm.ALIGN_TOL_S * SR)
    used: set[int] = set()
    missing: list[str] = []
    for seg in segments:
        hit = next((i for i, p in enumerate(pops)
                    if i not in used and abs(p["raw_start"] - seg.onset) <= tol), None)
        if hit is None:
            missing.append(seg.g)
        else:
            used.add(hit)
    return missing, sorted(used)


# --- GATE + DICTATION ----------------------------------------------------------------

def decode_pop(vosk, parakeet, samples, p: dict) -> dict:
    lo, hi = p["lo"], p["hi"]
    gate = pcm_float(samples[max(0, lo - GATE_PAD_SAMP):
                             min(len(samples), hi + GATE_PAD_SAMP)].tobytes())
    gate_raw = vosk.transcribe((SR, gate))
    gate_norm = normalize(gate_raw)
    if gate_norm == PHRASE_NORM:
        return {"gate_raw": gate_raw, "gate_norm": gate_norm, "via": "gate",
                "outcome": "COMMAND", "dict_text": None, "dict_norm": None}
    body = pcm_float(samples[lo:hi].tobytes())
    dict_text = parakeet.transcribe((SR, body))
    dnorm = normalize(dict_text)
    if dnorm == PHRASE_NORM:
        return {"gate_raw": gate_raw, "gate_norm": gate_norm, "via": "dict",
                "outcome": "COMMAND", "dict_text": dict_text, "dict_norm": dnorm}
    if dict_text.strip() == "":
        return {"gate_raw": gate_raw, "gate_norm": gate_norm, "via": None,
                "outcome": "EMPTY", "dict_text": dict_text, "dict_norm": dnorm}
    return {"gate_raw": gate_raw, "gate_norm": gate_norm, "via": None,
            "outcome": "PASTED", "dict_text": dict_text, "dict_norm": dnorm}


def assign_pops(pops: list[dict], windows: list[Window]) -> dict[int, list[int]]:
    """pop -> claimed window: first (leftmost) window whose [start-0.3 s, end+0.6 s]
    range contains the pop's raw_start; a pop is claimed by at most one window."""
    claims: dict[int, list[int]] = {w.kind_id: [] for w in windows}
    for i, p in enumerate(pops):
        for w in windows:
            if w.start - DET_BACK_SAMP <= p["raw_start"] <= w.end + DET_FWD_SAMP:
                claims[w.kind_id].append(i)
                break
    return claims


def score_window(window: Window, pop_idx: list[int], decodes: list[dict]) -> dict:
    """One window's result for one repeat."""
    detected = len(pop_idx) > 0
    fired = [i for i in pop_idx if decodes[i]["outcome"] == "COMMAND"]
    pasted = [i for i in pop_idx if decodes[i]["outcome"] == "PASTED"]
    n_fire = len(fired)
    if n_fire == 0 and not detected:
        result = "VANISHED"
    elif n_fire == 0 and pasted:
        result = "PASTED"
    elif n_fire == 0:
        result = "EMPTY"
    elif n_fire == 1:
        result = "HIT"
    else:
        result = "HIT+DOUBLE-FIRE"
    return {"window": window.kind_id, "detected": detected, "fires": n_fire,
            "result": result, "fire_pop": fired[0] if n_fire else None,
            "double": max(0, n_fire - 1),
            "paste_idxs": pasted,
            "empty_idxs": [i for i in pop_idx if decodes[i]["outcome"] == "EMPTY"]}


# --- GUARDS ---------------------------------------------------------------------

def read_wav_bytes(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == SR, \
            f"{path} must be mono 16 kHz s16le"
        return w.readframes(w.getnframes())


def run_guards(vosk, parakeet) -> list[dict]:
    rows: list[dict] = []
    zeros = b"\0" * (2 * GATE_PAD_SAMP)
    for name, baseline in GUARD_BASELINE.items():
        data = read_wav_bytes(CORPUS / name)
        clamp_norm = normalize(vosk.transcribe((SR, pcm_float(data))))
        pad_norm = normalize(vosk.transcribe(
            (SR, pcm_float(zeros + data + zeros))))
        dict_text = parakeet.transcribe((SR, pcm_float(data)))
        rows.append({
            "wav": name,
            "vosk_gate_clamped": clamp_norm,
            "vosk_clamped_fires": clamp_norm == PHRASE_NORM,
            "vosk_gate_zeropad": pad_norm,
            "vosk_zeropad_fires": pad_norm == PHRASE_NORM,
            "parakeet_text": dict_text,
            "parakeet_matches_baseline": dict_text == baseline,
        })
    return rows


# --- REPORT ---------------------------------------------------------------------

def verdict(head: dict, superset_missing: list[str], n_live: int,
            guard_ok: bool) -> tuple[bool, list[str]]:
    reasons = []
    ok = True
    checks = [
        (head["hits"] > head["live_fires"],
         f"command fires {head['live_fires']} -> {head['hits']}"),
        (head["pasted"] <= head["live_pasted"],
         f"pastes {head['live_pasted']} -> {head['pasted']}"),
        (head["empty"] <= head["live_empty"],
         f"engine-empty {head['live_empty']} -> {head['empty']}"),
        (head["vanished"] < head["live_vanished"],
         f"VAD-vanished {head['live_vanished']} -> {head['vanished']}"),
        (head["false_fire"] == 0,
         f"false command fires {head['false_fire']}"),
        (head["double_fires"] == 0,
         f"double-fires {head['double_fires']}"),
        (not superset_missing,
         f"live-segment superset: {n_live - len(superset_missing)}/{n_live} "
         f"pop at threshold 0.3"),
        (guard_ok, "guards"),
    ]
    for good, txt in checks:
        reasons.append(("PASS" if good else "FAIL") + " " + txt)
        ok = ok and good
    return ok, reasons


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--capture", default=str(CAPTURE_DEFAULT))
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--threshold", type=float, default=PROPOSED[0])
    ap.add_argument("--min-speech", type=float, default=PROPOSED[1])
    ap.add_argument("--end-silence", type=float, default=PROPOSED[2])
    args = ap.parse_args(argv)

    session = da.read_session(args.capture)
    samples = session.samples
    events = session.events
    segments = fm.join_segments(events)

    manifest = json.loads(MISS_MANIFEST.read_text())
    jsonl = [json.loads(line) for line in WHISPER_JSONL.read_text().splitlines() if line]
    expected, artifacts, audit = build_expected(events, segments, manifest, jsonl,
                                                WHISPER_MD.read_text())
    all_windows = expected + artifacts

    print(f"capture {session.frames} samples ({session.frames / SR:.1f} s); "
          f"live segments {len(segments)}; EXPECTED windows {audit['merged_real']} "
          f"({audit['live']} live + {audit['merged_real'] - audit['live']} missed-only); "
          f"artifact-likely {audit['artifact_kept']} "
          f"({audit['artifact_chains']} chains checked)")

    # --- detection (deterministic) ---
    pops = detect(samples, args.threshold, args.min_speech, args.end_silence)
    missing, aligned = align_live(pops, segments)
    if missing:
        print(f"RED FLAG: {len(missing)} live segment(s) no longer pop at threshold "
              f"{args.threshold}: {', '.join(missing)}")
    superset_ok = not missing
    extra_pops = [i for i in range(len(pops)) if i not in set(aligned)]

    # live-faithful repro at the daemon's own settings, same footing as the run above
    pops_def = detect(samples, *fm.LIVE_DEFAULTS)
    missing_def, aligned_def = align_live(pops_def, segments)
    default_faithful = not missing_def and len(pops_def) == len(segments)

    fs = manifest["full_session"][GRID_COMBO_KEY]
    cross = {"manifest_pops_total": fs["pops_total"], "sim_pops_total": len(pops),
             "manifest_segments_covered": fs["segments_covered"],
             "sim_segments_aligned": len(aligned),
             "manifest_unaligned_noise_pops": fs["unaligned_noise_pops"],
             "sim_unaligned_pops": len(extra_pops)}

    # --- gate + dictation, --repeats passes ---
    profile = load_profile(None)
    pin_threads(profile)
    print(f"warming engines (profile: {profile.engine}, threads {profile.threads}) ...")
    vosk, parakeet = get_engine("vosk", profile), get_engine("parakeet", profile)

    decodes: list[list[dict]] = []
    for r in range(args.repeats):
        decodes.append([decode_pop(vosk, parakeet, samples, p) for p in pops])
        print(f"decode pass {r + 1}/{args.repeats}: "
              f"{sum(d['outcome'] == 'COMMAND' for d in decodes[-1])} command fires "
              f"across {len(pops)} pops")
    guards_reps = [run_guards(vosk, parakeet) for _ in range(args.repeats)]
    guard_ok = all(not g["vosk_clamped_fires"] and not g["vosk_zeropad_fires"]
                   and g["parakeet_matches_baseline"]
                   for rep in guards_reps for g in rep)

    # --- flip cells: per pop, compare verdict fields across repeats ---
    flips: list[dict] = []
    for i in range(len(pops)):
        variants: dict[str, list[str]] = {}
        for key in ("gate_norm", "outcome", "dict_text"):
            vals = [json.dumps(decodes[r][i][key]) for r in range(args.repeats)]
            if len(set(vals)) > 1:
                variants[key] = vals
        if variants:
            flips.append({"pop": i, "start_s": round(pops[i]["raw_start"] / SR, 3),
                          "fields": variants})

    # --- per-window scoring per repeat ---
    claims = assign_pops(pops, all_windows)
    scores = [[score_window(w, claims[w.kind_id], decodes[r]) for w in expected]
              for r in range(args.repeats)]

    def extras(r: int) -> list[dict]:
        out = []
        for i in range(len(pops)):
            if any(i in v for v in claims.values()):
                continue
            d = decodes[r][i]
            out.append({"pop": i, "start_s": round(pops[i]["raw_start"] / SR, 3),
                        "outcome": d["outcome"], "gate_norm": d["gate_norm"],
                        "dict_text": d["dict_text"]})
        return out

    def headline(r: int) -> dict:
        sc = scores[r]
        hits = sum(s["result"].startswith("HIT") for s in sc)
        pasted = sum(1 for w, s in zip(expected, sc) for _ in s["paste_idxs"])
        empty = sum(s["result"] == "EMPTY" for s in sc)
        vanished = sum(s["result"] == "VANISHED" for s in sc)
        double = sum(s["double"] for s in sc)
        ex = extras(r)
        false_fire = sum(1 for e in ex if e["outcome"] == "COMMAND")
        noise_paste = sum(1 for e in ex if e["outcome"] == "PASTED")
        return {"expected": len(expected), "hits": hits,
                "fire_rate": round(hits / len(expected), 4),
                "pasted": pasted, "empty": empty, "vanished": vanished,
                "double_fires": double, "false_fire": false_fire,
                "noise_pastes": noise_paste, "extra_pops": len(ex)}

    live_counts = {"COMMAND": 0, "PASTED": 0, "EMPTY": 0}
    for seg in segments:
        live_counts[live_outcome(seg)] += 1
    live_vanished = audit["merged_real"] - len(segments)
    head = headline(0)
    head.update({"live_fires": live_counts["COMMAND"],
                 "live_pasted": live_counts["PASTED"],
                 "live_empty": live_counts["EMPTY"],
                 "live_vanished": live_vanished})
    ok, reasons = verdict(head, missing, len(segments), guard_ok)

    # --- report ---
    L: list[str] = []
    A = L.append
    A("# Page-down pipeline simulation — session-20261123T233329")
    A("")
    A("End-to-end simulation of the PROPOSED pipeline (StreamVad t0.3/m0.25/e1.5 + vosk")
    A("command gate on the continuous ±0.35 s slice + parakeet dictation fallback)")
    A("over `chunk-000.wav`, scored per real utterance. No daemon, no src edits.")
    A("Repro: `.venv/bin/python bench/simulate_pipeline.py --repeats 2`.")
    A("")
    A("## EXPECTED construction")
    A("")
    A(f"- live segment windows from events.jsonl: {audit['live']}")
    A(f"- missed windows (grid manifest + whisper jsonl MISSED) + live windows, merged")
    A(f"  when padded ±0.4 s ranges touch: {audit['raw_real']} -> **{audit['merged_real']}**")
    A(f"- whisper artifact chains: {audit['artifact_chains']} total, "
      f"{audit['artifact_kept']} kept as ARTIFACT-LIKELY (>= 2 s outside every real window), "
      f"{audit['artifact_chains'] - audit['artifact_kept']} dropped as adjacent to real windows")
    for d in audit["artifact_dropped"]:
        A(f"  - dropped chain {d['start_s']:.2f}-{d['end_s']:.2f} s ({', '.join(d['kinds'])})")
    A("")
    A("## Detection (threshold 0.3, min_speech 0.25, end_silence 1.5, 160 ms frames)")
    A("")
    A(f"- pops over the whole chunk: **{len(pops)}** (manifest cross-check "
      f"{GRID_COMBO_KEY}: {cross['manifest_pops_total']} pops, "
      f"{cross['manifest_segments_covered']} segments covered, "
      f"{cross['manifest_unaligned_noise_pops']} noise-only pops)")
    A(f"- **live-29 superset check: {'29/29 pop, PASS' if superset_ok else 'FAIL — ' + ', '.join(missing)}**")
    A(f"- default-replay control (t0.5/m0.25/e1.5): {len(pops_def)} pops, "
      f"all {len(segments)} live segments aligned, "
      f"{'live-faithful repro confirmed' if default_faithful else 'EXTRA/MISSING pops'}")
    A(f"- unaligned pops (not matching a live onset): {len(extra_pops)} — "
      f"{', '.join(fmt_s(pops[i]['raw_start']) + ' s' for i in extra_pops)}")
    A("")
    A("## Per-utterance table (repeat 0; ⚠ = repeat-dependent)")
    A("")
    A("| # | window (s) | detected | fire? | result | provenance | vosk gate | parakeet dict |")
    A("|---|---|---|---|---|---|---|---|")
    for w, s in zip(expected, scores[0]):
        pi = claims[w.kind_id]
        d = decodes[0][s["fire_pop"]] if s["fire_pop"] is not None else (
            decodes[0][pi[0]] if pi else None)
        gate = d["gate_norm"] if d else "—"
        dtext = (d["dict_text"] if (d and d["dict_text"] is not None) else "—") if d else "—"
        flip = any(f["pop"] in pi for f in flips)
        A(f"| {w.kind_id} | {fmt_s(w.start)}-{fmt_s(w.end)} "
          f"| {'yes' if s['detected'] else 'NO'} "
          f"| {'gate' if d and d['via'] == 'gate' else ('dict' if d and d['via'] == 'dict' else 'no')} "
          f"| {s['result']}{' ⚠' if flip else ''} "
          f"| {', '.join(w.sources)} | {gate!r} | {dtext!r} |")
    if artifacts:
        A("")
        A("ARTIFACT-LIKELY (counted separately, never in the headline):")
        for w in artifacts:
            s = score_window(w, claims[w.kind_id], decodes[0])
            A(f"- {fmt_s(w.start)}-{fmt_s(w.end)} s {', '.join(w.sources)}: "
              f"detected={s['detected']} result={s['result']}")
    else:
        A("")
        A("No whisper artifact window sat >= 2 s outside every real window, so "
          "ARTIFACT-LIKELY = 0 windows.")
    A("")
    A("## Extra pops (outside every expected window)")
    A("")
    for e in extras(0):
        A(f"- {e['start_s']:.2f} s: {e['outcome']} (gate {e['gate_norm']!r}, "
          f"dict {e['dict_text']!r})")
    if not extras(0):
        A("(none — every pop belongs to an expected window)")
    A("")
    A("## Flip cells (repeat disagreement)")
    A("")
    A(f"- **{len(flips)} flip cells** across {args.repeats} repeats")
    for f in flips:
        A(f"- pop {f['pop']} @ {f['start_s']:.2f} s: "
          + "; ".join(f"{k}: {v}" for k, v in f["fields"].items()))
    A("")
    A("## Guards")
    A("")
    for g in guards_reps[0]:
        A(f"- {g['wav']}: vosk gate clamped -> {g['vosk_gate_clamped']!r} "
          f"(fires: {g['vosk_clamped_fires']}), zero-padded -> {g['vosk_gate_zeropad']!r} "
          f"(fires: {g['vosk_zeropad_fires']}), parakeet byte-equal to baseline: "
          f"{g['parakeet_matches_baseline']}")
    multi = all(guards_reps[0] == rep for rep in guards_reps[1:])
    A(f"- repeats agree on every guard value: {multi}; "
      f"**guard verdict: {'CLEAN' if guard_ok else 'FAILED'}**")
    A("")
    A("## Before / after (of the "
      f"{audit['merged_real']} expected real utterances)")
    A("")
    A("| outcome | live as today | simulated proposed |")
    A("|---|---:|---:|")
    A(f"| command fires (page turned) | {live_counts['COMMAND']} | {head['hits']} |")
    A(f"| wrong text pasted | {live_counts['PASTED']} | {head['pasted']} |")
    A(f"| engine-empty (silent) | {live_counts['EMPTY']} | {head['empty']} |")
    A(f"| VAD-vanished (never popped) | {live_vanished} | {head['vanished']} |")
    A(f"| double-fires | 0 | {head['double_fires']} |")
    A(f"| false fire outside EXPECTED | 0 | {head['false_fire']} |")
    A("")
    A(f"Command-fire rate: {live_counts['COMMAND']}/{audit['merged_real']} = "
      f"{live_counts['COMMAND'] / audit['merged_real']:.0%} -> "
      f"{head['hits']}/{len(expected)} = {head['fire_rate']:.0%}")
    A("")
    A("## Verdict")
    A("")
    for r in reasons:
        A(f"- {r}")
    A("")
    A(("**The proposal is STRICTLY BETTER than live on this audio**: every category "
       "improves or ties, nothing regresses.") if ok else
      ("**NOT strictly better on this audio** — see the FAIL line(s) above."))
    A("")
    A("Determinism: VAD pass deterministic; engine decodes run twice, every")
    A("repeat-dependent cell is listed under flip cells; headline = repeat 0.")
    report_md = "\n".join(L) + "\n"
    RESULT_MD.write_text(report_md)

    json.dump({
        "config": {"threshold": args.threshold, "min_speech": args.min_speech,
                   "end_silence": args.end_silence, "repeats": args.repeats,
                   "gate_pad_samples": GATE_PAD_SAMP, "capture": str(args.capture)},
        "frames": session.frames, "audit": audit,
        "superset_check": {"missing_live": missing, "superset_ok": superset_ok,
                           "default_repro_pops": len(pops_def),
                           "default_faithful": default_faithful, "cross_check": cross},
        "windows": [{"id": w.kind_id, "start": w.start, "end": w.end,
                     "sources": w.sources, "artifact": w.artifact,
                     "pops": claims[w.kind_id],
                     "score_per_repeat": [score_window(w, claims[w.kind_id],
                                                       decodes[r])
                                          for r in range(args.repeats)]}
                    for w in all_windows],
        "pops": [{"i": i, "kind": p["kind"], "raw_start": p["raw_start"],
                  "raw_end": p["raw_end"], "lo": p["lo"], "hi": p["hi"],
                  "repeats": [{k: v for k, v in dec.items()}
                              for dec in (d[i] for d in decodes)]}
                 for i, p in enumerate(pops)],
        "extras_per_repeat": [extras(r) for r in range(args.repeats)],
        "flips": flips, "guards_per_repeat": guards_reps, "guard_ok": guard_ok,
        "live_counts": live_counts, "headline_repeat0": head,
        "headline_all": [headline(r) for r in range(args.repeats)],
        "verdict_ok": ok, "verdict_lines": reasons,
    }, RESULT_JSON.open("w"), indent=2, sort_keys=True)

    print("\n".join(reasons))
    print(f"\nEXPECTED {head['expected']} | fires {live_counts['COMMAND']} -> "
          f"{head['hits']} ({head['fire_rate']:.0%}) | pasted {live_counts['PASTED']} -> "
          f"{head['pasted']} | empty {live_counts['EMPTY']} -> {head['empty']} | "
          f"vanished {live_vanished} -> {head['vanished']} | double {head['double_fires']} "
          f"| false-fire {head['false_fire']} | flips {len(flips)} | "
          f"guards {'CLEAN' if guard_ok else 'FAILED'}")
    print(f"report: {RESULT_MD.relative_to(REPO_ROOT)}\njson:   {RESULT_JSON.relative_to(REPO_ROOT)}")
    return 0 if (guard_ok and superset_ok) else 2


if __name__ == "__main__":
    raise SystemExit(main())
