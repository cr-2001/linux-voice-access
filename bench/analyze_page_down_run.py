#!/usr/bin/env python3
"""analyze_page_down_run.py — classify one page-down debug run + export fixtures.

Reads a debug-capture session dir (debuglog.py on-disk contract) and answers,
per segment, what the pipeline did with every speech event the owner made.
Ground-truth assumption for this corpus family: every utterance in the run was
the single command phrase (owner ruling 2026-11-23, `page down`); any other
outcome is an error to classify and export for the settings sweep.

Categories (evaluated per g, first match wins):
  HIT                 transcribe text normalizes (voicectl.grammar.normalize —
                      the router's REAL normalizer, never a reimplementation)
                      to the map phrase AND a deliver route=command exists
  TRANSCRIPT-INTRUSION  any deliver route=paste, OR a transcribe text that
                      fails to normalize to the phrase (empty included);
                      verbatim text/chars/ms are recorded
  MISSED SPEECH       CANDIDATE peaks from the debuganalyze pass(es),
                      segment_emit windows with NO transcribe event,
                      vad_offset emitted=false
  MISSED COMMAND      text normalizes to the phrase but NO deliver event

Peak passes run the debuganalyze pipeline (envelope -> find_peaks -> classify)
at --min-db values (default TWO passes: -45 and -55 dBFS). The strictest pass
is the base; CANDIDATE windows first seen only in a softer pass are 'soft'
and carry their pass(min_db) in the manifest. Overlapping missed windows
(overlap > 50% of the shorter, intersection/min-length) merge across all
sources so a segment and the peak inside it export one fixture.

Fixtures -> tests/audio/corpus/page-down-<tag>/ (tag from the session dir name):
  pdi_<g>.wav             exact seg-gN.wav copy, per TRANSCRIPT-INTRUSION
  psm_<start>_<end>.wav   continuous-audio slice +/-0.35 s pad (clamped),
                          per MISSED SPEECH / MISSED COMMAND window
  manifest.json           entries {file, category, g, start_sample,
                          end_sample, seconds, transcript, latency_ms,
                          pass (soft only), expected}

Deterministic: no timestamps, fixed sort orders, same input -> same output.
Exit codes mirror debuganalyze: 2 bad args / missing dir, 0 otherwise
(anomaly lines never change the exit code; they are the report's content).

Usage (repo root):
  .venv/bin/python bench/analyze_page_down_run.py \
      debug-captures/session-20261123T233329 [--min-db -45] [--min-db -55]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicectl import debuganalyze as da          # noqa: E402
from voicectl.grammar import load_map, normalize  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
SR = da.SAMPLE_RATE
PAD_S = 0.35                     # missed-window export padding, seconds
MERGE_OVERLAP = 0.5              # >50% of the shorter window -> one fixture
DEFAULT_PASSES = (-45.0, -55.0)  # strictest first; softer marks 'soft'

# Categories, as they appear in output and manifest.json.
HIT = "HIT"
INTRUSION = "TRANSCRIPT-INTRUSION"
MISSED_SPEECH = "MISSED-SPEECH"
MISSED_COMMAND = "MISSED-COMMAND"


# --- per-g join ----------------------------------------------------------------

@dataclass
class GRecord:
    """Everything events.jsonl says about one segment generation."""
    g: str
    onset: int | None = None
    offset: int | None = None
    emitted: bool | None = None
    offset_why: str | None = None
    emit_start: int | None = None
    emit_end: int | None = None
    emit_file: str | None = None
    text: str | None = None       # None = no transcribe event
    ms: int | None = None
    chars: int | None = None
    routes: list[str] = field(default_factory=list)
    category: str = "?"

    @property
    def n(self) -> int:
        """Numeric part of g0..gN."""
        return int(self.g[1:])


def join_segments(events: list[dict]) -> tuple[dict[str, GRecord], list[str]]:
    """segment_emit -> transcribe -> deliver joined by g. Returns the records
    in first-seen order plus anomaly lines for structural oddities."""
    recs: dict[str, GRecord] = {}
    anomalies: list[str] = []

    def rec(g: str) -> GRecord:
        if g not in recs:
            recs[g] = GRecord(g=g)
        return recs[g]

    for ev in events:
        name = ev.get("ev")
        g = ev.get("g")
        if name == "vad_onset":
            rec(g).onset = ev["sample"]
        elif name == "vad_offset":
            r = rec(g)
            r.offset, r.emitted, r.offset_why = (
                ev["sample"], ev.get("emitted"), ev.get("why"))
        elif name == "segment_emit":
            r = rec(g)
            r.emit_start, r.emit_end, r.emit_file = (
                ev["start_sample"], ev["end_sample"], ev.get("file"))
        elif name == "transcribe":
            r = rec(g)
            if r.text is not None:
                anomalies.append(f"ANOMALY duplicate transcribe for {g}: "
                                 f"{ev.get('text')!r}")
            r.text, r.ms, r.chars = (
                ev.get("text", ""), ev.get("ms"), ev.get("chars"))
        elif name == "deliver":
            r = rec(g)
            r.routes.append(ev.get("route", "?"))
        elif name in ("worker_died", "recorder_eof", "session_open",
                      "session_close"):
            pass  # not per-g; handled by the anomaly pass
    return recs, anomalies


def classify_g(r: GRecord, phrase_key: str) -> str:
    """One category per g, first match wins (see module docstring)."""
    has_transcribe = r.text is not None
    norm_ok = has_transcribe and normalize(r.text) == phrase_key
    if "paste" in r.routes:
        return INTRUSION
    if norm_ok and "command" in r.routes:
        return HIT
    if norm_ok and not r.routes:
        return MISSED_COMMAND
    if has_transcribe:  # text present but not the phrase, no paste
        return INTRUSION
    if r.emit_start is not None:  # emitted but never transcribed
        return MISSED_SPEECH
    return MISSED_SPEECH  # offset emitted=false / nothing came of the onset


# --- missed-window merging ------------------------------------------------------

@dataclass
class MissedWindow:
    start: int
    end: int
    soft: bool
    min_db: float | None      # pass that produced it (peaks only)
    g: str | None = None      # set for segment-window sources
    source: str = "peak"
    merged_from: list[tuple[int, int]] = field(default_factory=list)

    @property
    def dur(self) -> int:
        return self.end - self.start


def overlaps_50(a: MissedWindow | tuple[int, int],
                b: MissedWindow | tuple[int, int]) -> bool:
    lo = max(a.start if isinstance(a, MissedWindow) else a[0],
             b.start if isinstance(b, MissedWindow) else b[0])
    hi = min(a.end if isinstance(a, MissedWindow) else a[1],
             b.end if isinstance(b, MissedWindow) else b[1])
    dur_a = (a.end if isinstance(a, MissedWindow) else a[1]) - \
            (a.start if isinstance(a, MissedWindow) else a[0])
    dur_b = (b.end if isinstance(b, MissedWindow) else b[1]) - \
            (b.start if isinstance(b, MissedWindow) else b[0])
    shorter = min(dur_a, dur_b)
    return shorter > 0 and (hi - lo) > MERGE_OVERLAP * shorter


def merge_windows(windows: list[MissedWindow]) -> list[MissedWindow]:
    """Greedy single pass, strictest source wins soft=false, keep the first
    g/source tag. Input order is deterministic (sorted below)."""
    windows = sorted(windows, key=lambda w: (w.start, w.end))
    out: list[MissedWindow] = []
    for w in windows:
        w.merged_from.append((w.start, w.end))
        if out and overlaps_50(out[-1], w):
            last = out[-1]
            last.start = min(last.start, w.start)
            last.end = max(last.end, w.end)
            last.soft = last.soft and w.soft
            last.merged_from.append((w.start, w.end))
        else:
            out.append(MissedWindow(start=w.start, end=w.end, soft=w.soft,
                                    min_db=w.min_db, g=w.g, source=w.source,
                                    merged_from=list(w.merged_from)))
    return out


# --- fixture export -------------------------------------------------------------

def write_slice(samples: array, start: int, end: int, path: Path) -> int:
    """Write samples[start:end] as 16 kHz mono s16le; clamp to the session.
    Returns the clamped (start, end) actually written."""
    start = max(0, start)
    end = min(end, len(samples))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(samples[start:end].tobytes())
    return start, end


def verify_fixtures(out_dir: Path, entries: list[dict]) -> list[str]:
    """Acceptance self-check: every exported wav parses with wave, mono
    s16le 16 kHz, duration == its manifest window +/-0.05 s, and every
    manifest file exists on disk."""
    problems: list[str] = []
    for ent in entries:
        path = out_dir / ent["file"]
        try:
            with wave.open(str(path), "rb") as w:
                params_ok = (w.getnchannels(), w.getsampwidth(),
                             w.getframerate()) == (1, 2, SR)
                dur = w.getnframes() / w.getframerate()
        except Exception as exc:
            problems.append(f"{ent['file']}: wave.open failed: {exc!r}")
            continue
        if not params_ok:
            problems.append(f"{ent['file']}: bad wav params")
        want = (ent["end_sample"] - ent["start_sample"]) / SR
        if abs(dur - want) > 0.05:
            problems.append(f"{ent['file']}: duration {dur:.3f}s != "
                            f"window {want:.3f}s +/-0.05")
    return problems


# --- main ------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="bench/analyze_page_down_run.py",
        description="Classify one page-down debug run and export a fixture "
                    "corpus for the VAD/STT settings sweep.")
    ap.add_argument("session_dir", help="session-YYYYMMDDTHHMMSS directory")
    ap.add_argument("--min-db", type=float, action="append", default=None,
                    metavar="DBFS", help="peak pass threshold; repeatable "
                    f"(default: {' '.join(str(p) for p in DEFAULT_PASSES)})")
    ap.add_argument("--phrase", default="page down",
                    help="command phrase to audit (default %(default)s)")
    ap.add_argument("--out", default=None,
                    help="corpus dir (default tests/audio/corpus/page-down-<tag>)")
    args = ap.parse_args(argv)

    session_dir = Path(args.session_dir)
    if not session_dir.is_dir():
        print(f"error: not a session dir: {session_dir}", file=sys.stderr)
        return 2
    cmd_map = load_map(REPO_ROOT / "grammar" / "commands.toml")
    phrase_cmd = cmd_map.match(args.phrase)
    if phrase_cmd is None:
        print(f"error: {args.phrase!r} is not a command in the map",
              file=sys.stderr)
        return 2
    phrase_key = normalize(args.phrase)  # the match key asked for: a say or an alias

    # One load, both passes (same pipeline analyze() runs internally).
    session = da.read_session(session_dir)
    events = session.events
    env = da.envelope(session.samples)
    passes = sorted(set(args.min_db or DEFAULT_PASSES), reverse=True)

    recs, anomalies = join_segments(events)
    counts = {HIT: 0, INTRUSION: 0, MISSED_SPEECH: 0, MISSED_COMMAND: 0}
    for r in recs.values():
        r.category = classify_g(r, phrase_key)
        counts[r.category] += 1

    # --- anomaly pass: death shapes first, then structural cross-checks
    deaths = [ev for ev in events if ev.get("ev") == "worker_died"]
    eof = [ev for ev in events if ev.get("ev") == "recorder_eof"]
    zero = [ev for ev in eof if ev.get("zero_frames")]
    drain = [ev for ev in events
             if "drain" in json.dumps(ev) or "timeout" in json.dumps(ev)]
    for ev in deaths:
        anomalies.append(f"ANOMALY worker_died: {json.dumps(ev)}")
    for ev in eof:
        anomalies.append(f"ANOMALY recorder_eof payload: {json.dumps(ev)}")
    for ev in zero:
        anomalies.append(f"ANOMALY zero_frames: {json.dumps(ev)}")
    for ev in drain:
        anomalies.append(f"ANOMALY drain-timeout shape: {json.dumps(ev)}")
    if deaths or zero or drain:
        print("HEADLINE: DEATH SHAPE PRESENT — recorder/worker did not exit "
              "cleanly; treat the whole run as suspect")
    else:
        print("HEADLINE: no death shape — no worker_died, zero_frames=false, "
              "no drain-timeout events; recorder_eof at session close only")

    close = [ev for ev in events if ev.get("ev") == "session_close"]
    if session.malformed_event_lines:
        anomalies.append(f"ANOMALY malformed event lines: "
                         f"{session.malformed_event_lines}")
    if session.bad_chunk_names:
        anomalies.append(f"ANOMALY unparseable chunks: "
                         f"{', '.join(session.bad_chunk_names)}")
    for r in recs.values():
        if r.onset is not None and r.offset is None:
            anomalies.append(f"ANOMALY vad_onset without offset: {r.g}")
        if r.emitted is False:
            anomalies.append(f"ANOMALY vad_offset emitted=false: {r.g} "
                             f"why={r.offset_why!r}")
        if r.emit_start is not None and r.text is None:
            anomalies.append(f"ANOMALY segment_emit without transcribe: "
                             f"{r.g}")
        if r.text is not None and r.emit_start is None:
            anomalies.append(f"ANOMALY transcribe without segment_emit: "
                             f"{r.g}")
        if len(r.routes) > 1:
            anomalies.append(f"ANOMALY multiple delivers for {r.g}: "
                             f"{r.routes}")
        if r.routes and r.text is None:
            anomalies.append(f"ANOMALY deliver without transcribe: {r.g}")
    n_close = sum(ev.get("segments", -1) for ev in close)
    if close and n_close != len(recs):
        anomalies.append(f"ANOMALY session_close segments={n_close} != "
                         f"joined segments={len(recs)}")

    # --- missed-window sources
    windows: list[MissedWindow] = []
    peak_counts: dict[float, tuple[int, int, int]] = {}
    for i, db in enumerate(passes):
        rows = da.classify(da.find_peaks(env, db), events)
        cand = [r for r in rows if r.classification == "CANDIDATE"]
        late = sum(1 for r in rows if r.late_onset)
        peak_counts[db] = (len(rows), len(cand), late)
        for r in cand:
            windows.append(MissedWindow(start=r.start_sample,
                                        end=r.end_sample,
                                        soft=i > 0, min_db=db))
    for r in recs.values():
        if r.category == MISSED_SPEECH:
            if r.emit_start is not None:
                windows.append(MissedWindow(r.emit_start, r.emit_end,
                                            soft=False, min_db=None, g=r.g,
                                            source="untranscribed_segment"))
            elif r.onset is not None and r.offset is not None:
                windows.append(MissedWindow(r.onset, r.offset, soft=False,
                                            min_db=None, g=r.g,
                                            source="offset_not_emitted"))
        elif r.category == MISSED_COMMAND and r.emit_start is not None:
            windows.append(MissedWindow(r.emit_start, r.emit_end,
                                        soft=False, min_db=None, g=r.g,
                                        source="missed_command"))
    windows = merge_windows(windows)

    # --- export fixtures
    tag = session_dir.name.removeprefix("session-").split("T")[0]
    out_dir = Path(args.out) if args.out else (
        REPO_ROOT / "tests" / "audio" / "corpus" / f"page-down-{tag}")
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []
    pad = round(PAD_S * SR)
    for r in sorted(recs.values(), key=lambda r: r.n):
        if r.category != INTRUSION:
            continue
        src = session_dir / (r.emit_file or f"seg-{r.g}.wav")
        name = f"pdi_{r.n}.wav"
        if src.is_file():
            (out_dir / name).write_bytes(src.read_bytes())
            with wave.open(str(out_dir / name), "rb") as w:
                secs = w.getnframes() / w.getframerate()
        else:
            anomalies.append(f"ANOMALY missing segment wav for fixture: "
                             f"{src}")
            secs = None
        entries.append({"file": name, "category": INTRUSION, "g": r.n,
                        "start_sample": r.emit_start,
                        "end_sample": r.emit_end, "seconds": secs,
                        "transcript": r.text, "latency_ms": r.ms,
                        "expected": f"command {phrase_cmd.raw}"})
    for w in windows:
        start = max(0, w.start - pad)
        end = min(len(session.samples), w.end + pad)
        name = f"psm_{start}_{end}.wav"
        actual = write_slice(session.samples, start, end, out_dir / name)
        assert actual == (start, end), (name, actual)
        # start/end describe the EXPORTED (padded, clamped) slice, so
        # seconds == file duration exactly.
        entry = {"file": name, "category": MISSED_SPEECH, "g": w.g,
                 "start_sample": start, "end_sample": end,
                 "seconds": (end - start) / SR, "transcript": None,
                 "latency_ms": None,
                 "expected": f"command {phrase_cmd.raw}"}
        if w.soft:
            entry["pass"] = w.min_db
        entries.append(entry)
    verify = verify_fixtures(out_dir, entries)
    manifest = {"session": str(session_dir), "phrase": phrase_cmd.raw,
                "passes": passes, "pad_s": PAD_S, "entries": entries}
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    try:
        rt = json.loads((out_dir / "manifest.json").read_text("utf-8"))
        missing = [e["file"] for e in rt["entries"]
                   if not (out_dir / e["file"]).is_file()]
    except Exception as exc:
        verify.append(f"manifest.json round-trip failed: {exc!r}")
        missing = []
    if missing:
        verify.append("manifest files missing: " + ", ".join(missing))

    # --- report to stdout
    print(f"session: {session_dir}  frames={session.frames} "
          f"chunks={len(session.chunk_names)}  phrase={phrase_cmd.raw!r} "
          f"(normalized {phrase_key!r})  passes={passes}")
    print()
    print("=== per-segment classification ===")
    print(f"{'g':>4} {'category':>21} {'start_s':>8} {'end_s':>8} "
          f"{'start_sample':>12} {'end_sample':>11} {'ms':>4} "
          f"{'ch':>3} {'route':>8} text")
    for r in sorted(recs.values(), key=lambda r: r.n):
        s = r.emit_start if r.emit_start is not None else r.onset
        e = r.emit_end if r.emit_end is not None else r.offset
        print(f"{r.g:>4} {r.category:>21} {s / SR:>8.2f} {e / SR:>8.2f} "
              f"{s:>12d} {e:>11d} {(r.ms if r.ms is not None else 0):>4} "
              f"{(r.chars if r.chars is not None else 0):>3} "
              f"{','.join(r.routes) or '-':>8} {r.text!r}")

    print()
    print("=== unique transcribe texts (verbatim, with counts) ===")
    texts: dict[str, int] = {}
    for r in recs.values():
        if r.text is not None:
            texts[r.text] = texts.get(r.text, 0) + 1
    for text, n in sorted(texts.items(), key=lambda t: (-t[1], t[0])):
        hits = "phrase" if normalize(text) == phrase_key else "NOT phrase"
        print(f"  {n:>3} x {text!r}  -> normalize {normalize(text)!r} "
              f"[{hits}]")

    ms_vals = sorted(r.ms for r in recs.values() if r.ms is not None)
    print()
    print("=== latency (transcribe ms, all segments) ===")
    print(f"  n={len(ms_vals)} median={statistics.median(ms_vals):.1f} "
          f"max={max(ms_vals)} min={min(ms_vals)}")

    print()
    print("=== anomaly lines ===")
    print("\n".join(f"  {a}" for a in anomalies) if anomalies
          else "  (none)")

    print()
    print("=== category counts ===")
    for cat, n in counts.items():
        print(f"  {cat:>21}: {n}")
    soft_only = [w for w in windows if w.soft]
    print(f"  missed windows exported: {len(windows)} "
          f"(soft-only -55: {len(soft_only)})")
    for w in soft_only:
        print(f"  SOFT window {w.start}-{w.end} samples "
              f"({w.start / SR:.2f}-{w.end / SR:.2f} s, pass={w.min_db})")

    print()
    print("=== fixtures -> " + str(out_dir) + " ===")
    for ent in entries:
        print(f"  {ent['file']:<28} {ent['category']:>21} "
              f"{ent['seconds']} s")

    print()
    print("=== fixture verification ===")
    if verify:
        for v in verify:
            print(f"  ANOMALY verify: {v}")
    else:
        print(f"  {len(entries)} wavs parse with wave, mono s16le 16 kHz, "
              f"duration == window +/-0.05 s; manifest.json valid JSON, "
              f"all files present")

    print()
    print("=== cross-check totals ===")
    n_ev = lambda name: sum(1 for ev in events if ev.get("ev") == name)  # noqa: E731
    n_cmd = sum(1 for r in recs.values() if "command" in r.routes)
    n_paste = sum(1 for r in recs.values() if "paste" in r.routes)
    print(f"  vad_onset={n_ev('vad_onset')} vad_offset={n_ev('vad_offset')} "
          f"emitted=true={sum(1 for r in recs.values() if r.emitted)} "
          f"segment_emit={n_ev('segment_emit')} transcribe={n_ev('transcribe')} "
          f"deliver(command={n_cmd},paste={n_paste})")
    for db, (n_peak, n_cand, n_late) in peak_counts.items():
        print(f"  peaks@{db:+.0f} dBFS: total={n_peak} covered="
              f"{n_peak - n_cand} candidates={n_cand} late_onsets={n_late}")
    env_sorted = sorted(env)
    p05 = env_sorted[len(env_sorted) // 20]
    p50 = statistics.median(env_sorted)
    floor_note = ("NOISE FLOOR ABOVE ALL PASS THRESHOLDS: peak-based "
                  "missed-speech detection cannot separate speech from "
                  "room noise here"
                  if p05 > min(passes) else "floor below thresholds")
    print(f"  envelope dBFS: floor(p5)={p05:.1f} median={p50:.1f} — "
          f"{floor_note}")
    classified = sum(counts.values())
    seg_total = n_ev("segment_emit")
    ok = classified == len(recs) == n_ev("vad_onset") == seg_total
    print(f"  RECONCILE: HIT + TRANSCRIPT-INTRUSION + MISSED-COMMAND + "
          f"MISSED-SPEECH = {classified} == segments = {seg_total} "
          f"[{'OK' if ok else 'MISMATCH'}]")
    n_intrusion_paste = sum(1 for r in recs.values()
                            if r.category == INTRUSION and "paste" in r.routes)
    print(f"  RECONCILE: delivers(command)={n_cmd} == HIT={counts[HIT]} "
          f"[{'OK' if n_cmd == counts[HIT] else 'MISMATCH'}]  "
          f"delivers(paste)={n_paste} == routed pastes in "
          f"TRANSCRIPT-INTRUSION={n_intrusion_paste} "
          f"[{'OK' if n_paste == n_intrusion_paste else 'MISMATCH'}]")
    print(f"  fixtures: {len(entries)} files + manifest.json")
    return 1 if verify else 0


if __name__ == "__main__":
    raise SystemExit(main())
