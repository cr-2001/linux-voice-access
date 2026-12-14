#!/usr/bin/env python3
"""tune_page_down.py — engine x input-window sweep on the page-down failure corpus.

Stage 1 (tests/bench/results/debug-run-analysis-2026-11-23.md) proved the VAD and the router
did their jobs in session-20261123T233329: 18/29 segments hit `page down`, and the 11
failures are ASR output on ~0.7-0.9 s windows (3 empty, 8 truncations/mishearings).
This sweep asks what makes those 11 windows transcribe to the phrase, and what that
costs the non-command speech that currently works.

Grid (every cell is one transcribe() call through the REAL boundary, voicectl.stt):
  engine   parakeet | vosk | whisper          (voicectl.stt.engines.ENGINES)
  variant  a  exact fixture wav as the daemon fed it          (live path)
           b  same samples + 0.3 s digital silence, prepended and appended
           c  continuous slice chunk-000.wav[start-0.35 s .. end+0.35 s] from the
              manifest start_sample/end_sample (real breathing room, not silence)
  knob     live     voicectl.toml [stt] as shipped (threads=4, no glossary)
           glossary glossary = bench/glossary.txt
             The only recognition knobs the shipped boundary exposes without a code
             edit: [stt].threads (parakeet num_threads / whisper cpu_threads / vosk
             through OMP_NUM_THREADS) and [stt].glossary, which engines.py feeds to
             whisper's initial_prompt and reads nowhere else. Language hints are not a
             grid axis: no adapter passes one (vosk's model is language-fixed,
             Whisper.transcribe() sends no language=, the parakeet model is English
             only), so adding them means editing src. threads is not a grid axis
             either: get_engine() caches one profile per engine per process and 4
             threads is a host-safety fixed value (AGENTS.md #5), so a threads axis
             costs one process per cell to move latency, not text — latency is
             measured per engine at the live profile instead. The glossary axis IS run
             on every engine, so "inert on parakeet/vosk" is measured, not read off
             the source.

Scoring: HIT iff voicectl.grammar.normalize(transcript) == normalize(manifest phrase)
— the router's real normalizer, never a reimplementation.

GUARD on every engine+knob: u01.wav + u02.wav (the owner dictation every accuracy
check here uses) through the same input rules a and b. Baseline = parakeet's own
live-rule output, captured as the first two calls of that process. A parakeet guard
text that differs from the baseline disqualifies that config loudly. Variant-c configs
are judged on the padded guard: ±0.35 s of real audio carries the same dictation risk
as ±0.3 s of silence, and u01/u02 have no continuous recording around them to slice.
vosk/whisper guards print verbatim with WER + word ratio for human review; only an
empty or truncated transcript disqualifies.

Determinism: every grid cell is decoded REPEATS times back to back. A cell whose
repeats disagree is reported as UNSTABLE (counts on stdout, verbatim variants in the
JSON) and counted a hit only if every repeat hit, because printing one of several
decodes would make the numbers a coin flip — measured, not assumed: an earlier single-
decode run flipped one whisper+glossary cell between `page down.` and a hallucinated
echo of the glossary terms. stdout is content only (no timings, fixed iteration order,
sorted tables) so two runs print byte-identical text; per-call latency, cold load and
RSS are non-deterministic by nature and go to the JSON artifact and to stderr.

One child process per engine x knob (get_engine caches the profile of the first call,
and a segfaulting engine must not take the sweep with it). Engine load failures and
per-call exceptions are recorded as cells, never dropped.

Exit codes: 0 all cells evaluated and every guard clean; 1 a cell or layer errored;
2 a parakeet guard regressed against the live baseline.

Usage (repo root):
  .venv/bin/python bench/tune_page_down.py [--json tests/bench/results/page-down-tuning-20261123.json]
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import re
import statistics
import subprocess
import sys
import time
import unicodedata
import wave
from array import array
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
from voicectl import grammar                  # noqa: E402
from voicectl.stt import engines as E         # noqa: E402

BENCH = REPO_ROOT / "bench"
CORPUS = REPO_ROOT / "tests" / "audio" / "corpus"
FIXTURES = CORPUS / "page-down-20261123"
MANIFEST = FIXTURES / "manifest.json"
RESULTS = REPO_ROOT / "tests" / "bench" / "results"
GLOSSARY = BENCH / "glossary.txt"
DEFAULT_JSON = RESULTS / "page-down-tuning-20261123.json"
SR = E.SAMPLE_RATE
SILENCE_S = 0.3                      # variant b padding
GUARD_UTTS = ("u01.wav", "u02.wav")  # owner dictation, the repo's accuracy reference
ENGINES = ("parakeet", "vosk", "whisper")   # DECISION.md lane order
VARIANTS = ("a", "b", "c")
KNOBS = ("live", "glossary")
VARIANT_DESC = {
    "a": "exact seg wav as the daemon fed it (live path)",
    "b": f"seg wav + {SILENCE_S} s silence both ends",
    "c": "continuous slice, window +/-{pad} s of real adjacent audio",
}
KNOB_DESC = {
    "live": "voicectl.toml [stt] as shipped (threads=4, glossary unset)",
    "glossary": f"glossary = {GLOSSARY.relative_to(REPO_ROOT)}",
}
# Guard rule a config is judged on: b and c both widen the window, a is the live rule.
GUARD_RULE = {"a": "a", "b": "b", "c": "b"}
# Tie-break only, and the order is DECISION.md's: tier-1 lane first, shipped config
# before a new knob, cheapest input transform first.
ENGINE_RANK = {name: i for i, name in enumerate(ENGINES)}
KNOB_RANK = {name: i for i, name in enumerate(KNOBS)}
VARIANT_RANK = {name: i for i, name in enumerate(VARIANTS)}
TRUNCATION_RATIO = 0.8       # guard words / reference words below this = truncated
REPEATS = 3                  # decodes per grid cell, to catch an engine that cannot
                             # repeat itself: a whisper decode with the glossary prompt
                             # was measured changing between two runs of this sweep
                             # (hallucinated glossary terms vs the real words)
BAD_GUARD = ("EMPTY", "TRUNCATED", "NO GUARD DATA", "BASELINE MISMATCH", "NO BASELINE")


# ---------------- audio ----------------

def read_wav_int16(path: Path) -> array:
    """16 kHz mono s16le wav -> int16 samples. Raises on anything else: a wrong rate or
    a second channel decoded silently is the classic ASR bug."""
    with wave.open(str(path), "rb") as w:
        sr, ch, width, raw = (w.getframerate(), w.getnchannels(),
                              w.getsampwidth(), w.readframes(w.getnframes()))
    if ch != 1 or width != 2:
        raise ValueError(f"{path.name}: {ch} ch/{width * 8}-bit; expected mono s16le")
    if sr != SR:
        raise ValueError(f"{path.name}: {sr} Hz; expected {SR}")
    return array("h", raw)


def build_source(variant: str, entry: dict, fixture: array, chunk: array,
                 pad_samples: int) -> tuple[int, list[float]]:
    """The three input rules, all fed as (sample_rate, samples) — what the daemon hands
    transcribe(). a/b come from the exported fixture, c from the continuous chunk at the
    manifest's own offsets."""
    if variant == "a":
        return SR, E.pcm_float(fixture.tobytes())
    if variant == "b":
        pad = int(round(SILENCE_S * SR))
        body = E.pcm_float(fixture.tobytes())
        return SR, [0.0] * pad + body + [0.0] * pad
    if variant == "c":
        lo = max(0, int(entry["start_sample"]) - pad_samples)
        hi = min(len(chunk), int(entry["end_sample"]) + pad_samples)
        return SR, E.pcm_float(chunk[lo:hi].tobytes())
    raise ValueError(f"unknown variant {variant!r}")


def window_is_chunk_window(entry: dict, fixture: array, chunk: array) -> bool:
    """Proof that variant c differs from variant a only by real audio around the cut:
    the fixture's samples must equal the chunk at exactly [start_sample, end_sample)."""
    lo, hi = int(entry["start_sample"]), int(entry["end_sample"])
    return hi <= len(chunk) and fixture == chunk[lo:hi]


# ---------------- scoring ----------------

def words(text: str) -> list[str]:
    """bench_asr.py's word units (NFKD, lowercase, [a-z0-9']+), so guard WER here is
    comparable with tests/bench/results/asr.json."""
    return re.findall(r"[a-z0-9']+", unicodedata.normalize("NFKD", text).lower())


def wer(ref: str, hyp: str) -> float:
    """Word error rate (edit distance / |ref|), bench_asr.wer's definition."""
    r, h = words(ref), words(hyp)
    if not r:
        return 0.0
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i]
        for j, hc in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / len(r)


def word_ratio(ref: str, hyp: str) -> float:
    """Guard length signal: hyp words / ref words (below TRUNCATION_RATIO = truncated)."""
    n = len(words(ref))
    return len(words(hyp)) / n if n else 0.0


def median(vals: list[float]) -> float | None:
    return round(statistics.median(vals), 1) if vals else None


def p95(vals: list[float]) -> float | None:
    """Nearest-rank 95th percentile: deterministic, no interpolation."""
    if not vals:
        return None
    s = sorted(vals)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def guard_refs() -> dict[str, str]:
    return {u: (CORPUS / u).with_suffix(".txt").read_text().strip() for u in GUARD_UTTS}


def call_times(layer: dict) -> list[float]:
    """Every timed grid decode in a layer — each cell carries one duration per repeat."""
    return [ms for c in layer.get("cells", []) for ms in (c.get("ms") or [])]


def historical_parakeet(utt: str) -> str | None:
    """tests/bench/results/asr.json's parakeet hypothesis for this utterance — the B1
    dictation row, used only to say whether model+venv still print the same text."""
    path = RESULTS / "asr.json"
    if not path.is_file():
        return None
    try:
        rows = json.loads(path.read_text()).get("rows", [])
    except json.JSONDecodeError:
        return None
    name = E.ENGINES["parakeet"].name
    for row in rows:
        if row.get("engine") == name and row.get("utt") == utt:
            return row.get("hyp")
    return None


# ---------------- child: one engine x knob ----------------

def profile_for(knob: str) -> E.Profile:
    """The live [stt] profile, plus the one recognition knob this sweep varies."""
    prof = E.load_profile()
    if knob == "live":
        return prof
    if knob == "glossary":
        return dataclasses.replace(prof, glossary=GLOSSARY)
    raise ValueError(f"unknown knob {knob!r}")


def child(engine: str, knob: str, pad_samples: int, repeats: int) -> int:
    """Transcribe every grid cell for one engine x knob; print the result as one JSON
    line on stdout. The profile is pinned before any engine module is imported."""
    prof = profile_for(knob)
    E.pin_threads(prof)
    out: dict = {"engine": engine, "knob": knob, "repeats": repeats,
                 "engine_name": E.ENGINES[engine].name,
                 "profile": {"config_engine": prof.engine, "threads": prof.threads,
                             "glossary": str(prof.glossary) if prof.glossary else None},
                 "cold_s": None, "rss_mib": None,
                 "load_error": None, "load_traceback": None,
                 "guard": {"a": {}, "b": {}}, "routes": {},
                 "window_equal": [], "cells": []}
    try:
        reason = E.ENGINES[engine].missing_reason()
        if reason:
            raise RuntimeError(f"engine not ready: {reason}")
        t0 = time.perf_counter()
        eng = E.get_engine(engine, prof)
        out["cold_s"] = time.perf_counter() - t0
    except Exception as exc:  # recorded, never skipped silently
        import traceback
        out["load_error"] = f"{type(exc).__name__}: {exc}"
        out["load_traceback"] = traceback.format_exc().splitlines()[-3:]
        print(json.dumps(out, sort_keys=True))
        return 0

    entries = load_manifest()["entries"]
    chunk = read_wav_int16(chunk_path())
    fixture = {int(e["g"]): read_wav_int16(FIXTURES / e["file"]) for e in entries}
    guard_pcm = {u: E.pcm_float(read_wav_int16(CORPUS / u).tobytes())
                 for u in GUARD_UTTS}

    def call(src):
        t = time.perf_counter()
        text = eng.transcribe(src)
        return text, (time.perf_counter() - t) * 1000.0

    # Guard rule a first — for parakeet those two calls ARE the live baseline, and as a
    # side effect they warm the model, so every timed grid cell below is a warm call.
    for u in GUARD_UTTS:
        text, ms = call((SR, guard_pcm[u]))
        out["guard"]["a"][u] = {"text": text, "ms": ms, "warmup": True}
    # The adapter's other input route (wav path vs (sr, samples) tuple): the daemon
    # feeds tuples, `voicectl.stt --file` feeds paths, they must agree.
    for u in GUARD_UTTS:
        text, ms = call(CORPUS / u)
        out["routes"][u] = {"text": text, "ms": ms,
                            "same_as_tuple": text == out["guard"]["a"][u]["text"]}

    for variant in VARIANTS:
        for e in sorted(entries, key=lambda e: int(e["g"])):
            g = int(e["g"])
            cell = {"g": g, "file": e["file"], "variant": variant,
                    "live_text": e["transcript"], "repeats": repeats}
            texts, times, error = [], [], None
            try:
                src = build_source(variant, e, fixture[g], chunk, pad_samples)
                for _ in range(repeats):   # same input, back to back
                    text, ms = call(src)
                    texts.append(text)
                    times.append(ms)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            cell.update(texts=texts, ms=times, error=error,
                        unstable=len(set(texts)) > 1 if texts else False)
            out["cells"].append(cell)

    pad = int(round(SILENCE_S * SR))
    for u in GUARD_UTTS:  # guard rule b: widening must not damage dictation
        text, ms = call((SR, [0.0] * pad + guard_pcm[u] + [0.0] * pad))
        out["guard"]["b"][u] = {"text": text, "ms": ms, "warmup": False}

    out["window_equal"] = [{"g": int(e["g"]),
                            "equal": window_is_chunk_window(e, fixture[int(e["g"])],
                                                            chunk)} for e in entries]
    out["rss_mib"] = round(E.rss_mib(), 1)
    print(json.dumps(out, sort_keys=True))
    return 0


# ---------------- child plumbing ----------------

def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def chunk_path() -> Path:
    """The continuous session audio the manifest offsets refer to. Read-only here."""
    p = REPO_ROOT / load_manifest()["session"] / "chunk-000.wav"
    if not p.is_file():
        raise FileNotFoundError(f"continuous session audio missing: {p}")
    return p


def run_child(engine: str, knob: str, pad_samples: int, repeats: int) -> dict:
    """One child per engine x knob. Its stderr passes through; a crash or unparsable
    stdout becomes an errored layer with every cell marked, never a silent gap."""
    cmd = [sys.executable, str(Path(__file__).resolve()), "--cell", engine,
           "--knob", knob, "--pad-samples", str(pad_samples),
           "--repeats", str(repeats)]
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO_ROOT))
    if res.stderr:
        sys.stderr.write(res.stderr)
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    try:
        return json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        tail = [ln for ln in (res.stderr or res.stdout).splitlines() if ln.strip()][-2:]
        return {"engine": engine, "knob": knob, "engine_name": E.ENGINES[engine].name,
                "profile": None, "cold_s": None, "rss_mib": None,
                "load_error": f"child exit {res.returncode}: {' | '.join(tail)}",
                "load_traceback": tail, "guard": {}, "routes": {},
                "window_equal": [], "cells": []}


# ---------------- evaluation ----------------

def guard_verdict(engine: str, knob: str, rule: str, layer: dict,
                  baseline: dict | None) -> dict:
    """One guard verdict per engine x knob x rule. parakeet must equal the live baseline
    exactly under rule a (rule a is the live input rule); every engine is disqualified by
    an empty or truncated guard on either utterance."""
    refs = guard_refs()
    guard = (layer.get("guard") or {}).get(rule) or {}
    rows, notes = [], []
    disqualified = False
    for u in GUARD_UTTS:
        entry = guard.get(u)
        if entry is None:
            rows.append({"utt": u, "text": None, "wer": None, "ratio": None,
                         "status": "NO GUARD DATA"})
            disqualified = True
            continue
        text = entry["text"]
        status = "OK"
        if not text.strip():
            status = "EMPTY"
        elif word_ratio(refs[u], text) < TRUNCATION_RATIO:
            status = "TRUNCATED"
        if (status == "OK" and engine == "parakeet" and rule == "a"):
            if baseline is None:
                status = "NO BASELINE"
            elif text != baseline[u]["text"]:
                status = "BASELINE MISMATCH"
        if status in BAD_GUARD:
            disqualified = True
            notes.append(f"{engine}/{knob} rule {rule} {u}: guard {status} ({text!r})")
        # Verbatim drift is reported, never disqualifying: on rule b (widened window) a
        # punctuation-only change leaves the router's normalized comparison and the WER
        # untouched, and rule a drift is already caught as BASELINE MISMATCH.
        rows.append({"utt": u, "text": text, "wer": round(wer(refs[u], text), 4),
                     "ratio": round(word_ratio(refs[u], text), 2), "status": status,
                     "same_as_live": (text == baseline[u]["text"] if engine == "parakeet"
                                      and baseline else None)})
    return {"rule": rule, "rows": rows, "disqualified": disqualified, "notes": notes}


def cell_verdict(cell: dict, phrase_key: str) -> dict:
    """One verdict per (config, fixture) from that cell's repeated decodes.

    A cell whose repeats disagree is UNSTABLE: the engine gave different text to the
    same bytes. Printing one of those texts would make the report a coin flip, so the
    display carries the counts, the verbatim variants stay in the JSON, and the hit is
    counted only when EVERY repeat hit (hits_optimistic shows the other bound)."""
    texts = cell.get("texts") or []
    err = cell.get("error")
    if err or not texts:
        return {"display": None, "hit": False, "hit_opt": False, "unstable": False,
                "repeats": len(texts), "hits_in_repeats": 0,
                "error": err or "no decode"}
    distinct = sorted(set(texts))
    hits = [grammar.normalize(t) == phrase_key for t in texts]
    display = distinct[0] if len(distinct) == 1 else (
        f"UNSTABLE: {len(hits)} decodes produced {len(distinct)} different transcripts"
        f" (verbatim in {RESULTS.name}/{DEFAULT_JSON.name})")
    return {"display": display, "hit": all(hits), "hit_opt": any(hits),
            "unstable": len(distinct) > 1, "repeats": len(texts),
            "hits_in_repeats": sum(hits), "error": None}


def evaluate(layers: list[dict], entries: list[dict], phrase_key: str) -> dict:
    """Fold the child output into per-config records (hits, per-fixture verdicts) plus
    one guard verdict per engine x knob x rule, shared by the configs on that rule."""
    by_g = sorted(int(e["g"]) for e in entries)
    baseline_layer = next((l for l in layers
                           if l["engine"] == "parakeet" and l["knob"] == "live"), None)
    baseline = (baseline_layer.get("guard") or {}).get("a") if baseline_layer else None
    if not baseline or not all(u in baseline for u in GUARD_UTTS):
        baseline = None

    verdicts: dict[str, dict] = {}
    cells_by_layer: dict[tuple[str, str], dict] = {}
    for layer in layers:
        engine, knob = layer["engine"], layer["knob"]
        for rule in ("a", "b"):
            verdicts[f"{engine}/{knob}/{rule}"] = guard_verdict(
                engine, knob, rule, layer, baseline)
        cells_by_layer[(engine, knob)] = {(int(c["g"]), c["variant"]): c
                                          for c in layer.get("cells", [])}

    configs: dict[str, dict] = {}
    for engine in ENGINES:
        for knob in KNOBS:
            key = (engine, knob)
            load_error = next((l.get("load_error") for l in layers
                               if (l["engine"], l["knob"]) == key), "layer missing")
            for variant in VARIANTS:
                cells, hits, hits_opt, unstable, errors = [], 0, 0, 0, 0
                for g in by_g:
                    raw = cells_by_layer.get(key, {}).get((g, variant))
                    if raw is None:
                        cells.append({"g": g, "display": None, "hit": False,
                                      "hit_opt": False, "unstable": False,
                                      "repeats": 0, "hits_in_repeats": 0,
                                      "error": load_error or "cell not evaluated"})
                        errors += 1
                        continue
                    v = cell_verdict(dict(raw, error=raw.get("error") or load_error),
                                     phrase_key)
                    cell = {"g": g, "file": raw["file"], **v}
                    hits += cell["hit"]
                    hits_opt += cell["hit_opt"]
                    unstable += cell["unstable"]
                    errors += bool(cell["error"])
                    cells.append(cell)
                verdict = verdicts[f"{engine}/{knob}/{GUARD_RULE[variant]}"]
                cid = f"{engine}/{knob}/{variant}"
                configs[cid] = {"id": cid, "engine": engine, "knob": knob,
                                "variant": variant, "hits": hits,
                                "hits_optimistic": hits_opt, "unstable": unstable,
                                "errors": errors, "repeats": max(
                                    (c["repeats"] for c in cells), default=0),
                                "guard_rule": GUARD_RULE[variant],
                                "disqualified": verdict["disqualified"],
                                "cells": cells}
    return {"configs": configs, "verdicts": verdicts, "baseline": baseline,
            "fixtures": by_g}


def sort_key(cfg: dict):
    return (-cfg["hits"], ENGINE_RANK[cfg["engine"]], KNOB_RANK[cfg["knob"]],
            VARIANT_RANK[cfg["variant"]])


# ---------------- reporting (stdout: content only) ----------------

def print_report(ev: dict, layers: list[dict], entries: list[dict], phrase_key: str,
                 pad_s: float, json_rel: str) -> int:
    by_g = {int(e["g"]): e for e in entries}
    configs, verdicts = ev["configs"], ev["verdicts"]
    n = len(by_g)
    chunk_samples = len(read_wav_int16(chunk_path()))
    print("page-down ASR tuning sweep — bench/tune_page_down.py")
    print("repro (repo root): .venv/bin/python bench/tune_page_down.py")
    print(f"corpus: {FIXTURES.relative_to(REPO_ROOT)}/manifest.json — {n} "
          f"TRANSCRIPT-INTRUSION fixtures, phrase `{phrase_key}` "
          f"(HIT = voicectl.grammar.normalize(transcript) == phrase)")
    print(f"continuous source: {chunk_path().relative_to(REPO_ROOT)} — "
          f"{chunk_samples} samples, read-only")
    print("variants: " + "; ".join(f"{v} {VARIANT_DESC[v].format(pad=pad_s)}"
                                   for v in VARIANTS))
    print("knobs: " + "; ".join(f"{k} {KNOB_DESC[k]}" for k in KNOBS))
    print()

    print("## Guard baseline (parakeet, live rule, first two calls of its process)")
    base = ev["baseline"]
    refs = guard_refs()
    if base:
        for u in GUARD_UTTS:
            hist = historical_parakeet(u)
            print(f"- {u} ref: `{refs[u]}`")
            print(f"- {u} baseline: `{base[u]['text']}` "
                  f"(WER {wer(refs[u], base[u]['text']):.3f}; "
                  f"asr.json 2026-11 row: {'identical' if hist == base[u]['text'] else repr(hist)})")
    else:
        print("- [FAIL] no baseline: the parakeet/live layer produced no guard, so no "
              "parakeet config can be recommended.")
    print()
    print("## Guard verdicts (rule a = live input rule, rule b = +/-0.3 s silence)")
    print("| engine | knob | rule | status | u01 verbatim | u02 verbatim |")
    print("|---|---|---|---|---|---|")
    for engine in ENGINES:
        for knob in KNOBS:
            for rule in ("a", "b"):
                v = verdicts.get(f"{engine}/{knob}/{rule}")
                if not v:
                    continue
                t = {r["utt"]: r for r in v["rows"]}
                stat = "; ".join(
                    f"{u[:-4]} {t[u]['status']} WER {t[u]['wer']:.3f}"
                    f" ratio {t[u]['ratio']:.2f}"
                    + (f" verbatim-{'same' if t[u]['same_as_live'] else 'drift'}"
                       if t[u]["same_as_live"] is not None else "")
                    for u in GUARD_UTTS)
                flag = " DISQUALIFIED" if v["disqualified"] else ""
                print(f"| {engine} | {knob} | {rule} | {stat}{flag} | "
                      f"`{t[GUARD_UTTS[0]]['text']}` | `{t[GUARD_UTTS[1]]['text']}` |")
    print()

    print(f"## Hits matrix (hits / {n}; conservative count, see Decode stability)")
    print("| engine | knob | " + " | ".join(VARIANTS) + " | guard |")
    print("|---|---|" + "---:|" * len(VARIANTS) + "---|")
    for engine in ENGINES:
        for knob in KNOBS:
            row = []
            for v in VARIANTS:
                cfg = configs.get(f"{engine}/{knob}/{v}")
                if cfg is None:
                    row.append("-")
                    continue
                mark = "*" if cfg["disqualified"] else ""
                row.append(f"{cfg['hits']}{mark}"
                           + ("†" if cfg["unstable"] else ""))
            guard = "clean" if not any(
                configs[f"{engine}/{knob}/{v}"]["disqualified"] for v in VARIANTS) \
                else "regressed"
            print(f"| {engine} | {knob} | " + " | ".join(row) + f" | {guard} |")
    print("- `*` = that config's guard verdict is not clean, so it cannot be recommended")
    print("- `†` = at least one fixture decoded differently on repeats; counted only when"
          " every repeat hit (best case is in the JSON as `hits_optimistic`)")
    print()

    notes = sorted({note for v in verdicts.values() for note in v["notes"]})
    print("## Guard regressions and errors")
    print("- none" if not notes else "\n".join(f"- **[DISQUALIFIED]** {note}"
                                               for note in notes))
    errored = sorted({cid for cid, c in configs.items() if c["errors"]})
    print(f"- configs with an errored or unevaluated cell: {errored or 'none'}")
    print()

    print("## Decode stability (same bytes decoded `--repeats` times per cell)")
    unstable = [(cid, c) for cid, c in sorted(configs.items()) if c["unstable"]]
    if unstable:
        print("- cells whose repeats disagreed — the engine gave the same bytes different"
              " text, so no single transcript can be printed for them (verbatim variants"
              f" are in {RESULTS.name}/{DEFAULT_JSON.name}):")
        for cid, cfg in unstable:
            gs = ", ".join(f"g{cell['g']} ({cell['repeats']} decodes)"
                           for cell in cfg["cells"] if cell["unstable"])
            print(f"  - `{cid}`: {gs}")
    else:
        print("- every cell decoded identically on all repeats: this stdout is a"
              " reproducible record of the run.")
    print()

    ranked = sorted((c for c in configs.values() if not c["disqualified"]),
                    key=sort_key)
    print("## Per-fixture transcripts, best two eligible configs")
    for rank, cfg in enumerate(ranked[:2], 1):
        extra = f", {cfg['unstable']} unstable" if cfg["unstable"] else ""
        print(f"### #{rank} `{cfg['id']}` — {cfg['hits']}/{n} hits"
              f" ({cfg['repeats']} decodes each{extra})")
        print("| g | s | live text (stage 1) | this config | hit |")
        print("|---:|---:|---|---|---|")
        for cell in cfg["cells"]:
            e = by_g[cell["g"]]
            shown = cell["display"] if cell["display"] is not None else cell["error"]
            print(f"| g{cell['g']} | {e['seconds']:.3f} | `{e['transcript'] or ''}` | "
                  f"`{shown}` | {'HIT' if cell['hit'] else ''} |")
        print()

    print("## Fixtures no config hits")
    never = [g for g in by_g
             if not any(cell["hit"] for c in configs.values()
                        for cell in c["cells"] if cell["g"] == g)]
    if never:
        for g in never:
            e = by_g[g]
            print(f"- g{g} ({e['file']}, {e['seconds']:.3f} s, live "
                  f"`{e['transcript'] or ''}`):")
            for cid in sorted(configs):
                cell = next(x for x in configs[cid]["cells"] if x["g"] == g)
                shown = cell["display"] if cell["display"] is not None else cell["error"]
                print(f"    - {cid}: {shown!r}")
    else:
        print("- none: every fixture normalizes to the phrase under some config.")
    print()

    want = len(ENGINES) * len(KNOBS) * len(VARIANTS) * n
    got = sum(len(c["cells"]) for c in configs.values())
    win = [w for l in layers for w in l.get("window_equal", [])]
    route = [(l["engine"], l["knob"], u, r["same_as_tuple"])
             for l in layers for u, r in (l.get("routes") or {}).items()]
    bad = [x for x in route if not x[3]]

    def layer_decodes(engine: str, knob: str):
        """(variant, g, sorted distinct repeated texts) for one layer — the fingerprint
        used to ask whether a knob changed anything on that engine."""
        return sorted((c["variant"], int(c["g"]), tuple(sorted(set(c.get("texts") or []))))
                      for l in layers if (l["engine"], l["knob"]) == (engine, knob)
                      for c in l.get("cells", []))

    inert = [engine for engine in ENGINES
             if layer_decodes(engine, "live")
             and layer_decodes(engine, "live") == layer_decodes(engine, "glossary")]
    print("## Completeness")
    print(f"- cells evaluated: {got}/{want} (engine x knob x variant x fixture)")
    print(f"- fixture window == chunk[start_sample:end_sample]: "
          f"{sum(1 for w in win if w['equal'])}/{len(win)} (so variant c differs from "
          f"a only by the audio around the cut)")
    print(f"- wav-path route == (sr, samples) route on the guards: "
          f"{len(route) - len(bad)}/{len(route)}{' — DISAGREEMENT: ' + str(bad) if bad else ''}")
    print(f"- glossary knob changes no transcript on: {', '.join(inert) or 'none'} "
          f"(engines.py reads profile.glossary only in the whisper adapter)")
    print()

    print("## Best config (deterministic ranking: hits, then DECISION.md lane order)")
    if ranked:
        best = ranked[0]
        print(f"- `{best['id']}` — {best['hits']}/{n} hits, guard clean")
        if len(ranked) > 1:
            print(f"- runner-up `{ranked[1]['id']}` — {ranked[1]['hits']}/{n} hits")
    else:
        print("- no eligible config: every config failed its guard")
    print()
    print(f"cold load / per-call latency / RSS are non-deterministic: they are in "
          f"{json_rel} and on stderr, never in this stdout.")
    mismatch = any("BASELINE MISMATCH" in note or "NO BASELINE" in note for note in notes)
    return 2 if mismatch else (1 if errored else 0)


# ---------------- main ----------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", type=Path, default=DEFAULT_JSON,
                    help="where to write the full results, including timings")
    ap.add_argument("--repeats", type=int, default=REPEATS,
                    help="decodes per grid cell; >1 detects an engine that cannot repeat"
                         " itself on the same bytes (default %(default)s)")
    ap.add_argument("--cell", choices=ENGINES, help=argparse.SUPPRESS)
    ap.add_argument("--knob", choices=KNOBS, help=argparse.SUPPRESS)
    ap.add_argument("--pad-samples", type=int, default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.repeats < 1:
        ap.error("--repeats must be >= 1")

    manifest = load_manifest()
    phrase_key = grammar.normalize(manifest["phrase"])
    pad_s = float(manifest.get("pad_s", 0.35))
    pad_samples = (args.pad_samples if args.pad_samples is not None
                   else int(round(pad_s * SR)))
    if args.cell:
        return child(args.cell, args.knob or "live", pad_samples, args.repeats)

    json_path = args.json if args.json.is_absolute() else (REPO_ROOT / args.json)
    t0 = time.perf_counter()
    layers = [run_child(engine, knob, pad_samples, args.repeats)
              for engine in ENGINES for knob in KNOBS]
    wall = time.perf_counter() - t0
    ev = evaluate(layers, manifest["entries"], phrase_key)
    rc = print_report(ev, layers, manifest["entries"], phrase_key, pad_s,
                      str(json_path.relative_to(REPO_ROOT)))

    results = {"wall_s": round(wall, 1),
               "phrase": phrase_key, "pad_s": pad_s, "silence_s": SILENCE_S,
               "repeats": args.repeats,
               "layers": layers,
               "configs": {cid: c for cid, c in sorted(ev["configs"].items())},
               "guard_verdicts": ev["verdicts"],
               "baseline": ev["baseline"],
               "latency": {f"{l['engine']}/{l['knob']}": {
                   "engine_name": l.get("engine_name"),
                   "cold_s": None if l.get("cold_s") is None else round(l["cold_s"], 2),
                   "rss_mib": l.get("rss_mib"), "load_error": l.get("load_error"),
                   "per_call_n": len(call_times(l)),
                   "per_call_median_ms": median(call_times(l)),
                   "per_call_p95_ms": p95(call_times(l))}
                   for l in layers}}
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(results, indent=1, sort_keys=True) + "\n")
    print(f"wrote {json_path.relative_to(REPO_ROOT)}", file=sys.stderr)
    for key, v in sorted(results["latency"].items()):
        print(f"[timing] {key}: cold={v['cold_s']}s per-call n={v['per_call_n']} "
              f"median={v['per_call_median_ms']}ms p95={v['per_call_p95_ms']}ms "
              f"rss={v['rss_mib']}MiB", file=sys.stderr)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
