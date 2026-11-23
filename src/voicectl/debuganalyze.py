#!/usr/bin/env python
"""voicectl.debuganalyze — peak-vs-event triage over one debug-capture session.

Reads one captured session dir (chunk-NNN.wav + events.jsonl, per the
debug-log on-disk contract) and RANKS sustained loud audio peaks that no
VAD event covers as CANDIDATE missed-speech clues for human listening.
A peak is a clue, never a verdict: keyboard thumps and notification blips
also peak in a quiet room, so every CANDIDATE row is meant to be confirmed
by ear before anything is concluded.

All positions in this report are GLOBAL SAMPLE indices at 16 kHz (never
seconds, never bytes); timestamps in the events are informational only.

Listening to a candidate (slice coordinates): the report's start_sample /
end_sample are global sample offsets. Chunk N covers global samples
[N*CHUNK_SAMPLES, (N+1)*CHUNK_SAMPLES) with CHUNK_SAMPLES = chunk_s * 16000
(default chunk_s=300 -> 4_800_000). Slice one chunk with the stdlib wave
module in one line — replace CHUNK, POS (sample within that chunk) and
COUNT (frames to keep):

  python -c "import wave; w=wave.open('CHUNK.wav'); w.setpos(POS); o=wave.open('slice.wav','wb'); o.setparams(w.getparams()); o.writeframes(w.readframes(COUNT)); o.close()"

A chunk left open by a crash has placeholder RIFF sizes (0xFFFFFFFF) and
wave.open still reads it; this module's own loader tolerates that case too.

Usage:
  python -m voicectl.debuganalyze <session-dir> [--min-db -45] [--min-dur 0.15] [--csv PATH]

--csv writes per-envelope-window rows (window_start_sample,rms_db) for
external plotting. Exit codes: 2 on bad args / missing session dir,
0 otherwise (a session with zero peaks is a fine, boring session).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 16000
FULL_SCALE = 32768.0      # int16 full scale for the dBFS reference
SILENCE_DB = -120.0       # reported floor instead of log10(0)
MARGIN_S = 0.2            # coverage slack around a peak (trailing detection)
LATE_ONSET_MS = 300.0     # onset this far after peak start -> late_onset
GAP_MERGE_S = 0.05        # word-internal stop: merge peaks split by less
DEFAULT_MIN_DB = -45.0
DEFAULT_MIN_DUR_S = 0.15


# --- session loading ---------------------------------------------------------

@dataclass
class SessionData:
    """One captured session: global int16 sample view + parsed events."""

    path: Path
    samples: array                      # 'h', chunks concatenated in order
    events: list[dict]
    malformed_event_lines: int
    chunk_names: list[str]              # chunk files that contributed samples
    bad_chunk_names: list[str]          # chunk files that failed to parse

    @property
    def frames(self) -> int:
        """Total PCM frames in the global sample view."""
        return len(self.samples)


def _chunk_index(path: Path) -> int:
    """Sort key: chunk-NNN.wav -> N (garbage suffixes sort last)."""
    try:
        return int(path.stem.split("-", 1)[1])
    except (IndexError, ValueError):
        return 1 << 60


def _find_data(raw: bytes) -> tuple[int, int] | None:
    """Locate the 'data' chunk: (payload_offset, declared_size) or None."""
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        i = 12
        while i + 8 <= len(raw):
            size = int.from_bytes(raw[i + 4:i + 8], "little")
            if raw[i:i + 4] == b"data":
                return i + 8, size
            i += 8 + size + (size & 1)
        # stale size on a pre-data chunk broke the walk: last-resort scan
        j = raw.find(b"data")
        if j != -1 and j + 8 <= len(raw):
            return j + 8, int.from_bytes(raw[j + 4:j + 8], "little")
    return None


def _pcm_to_samples(pcm: bytes) -> array:
    """s16le payload -> array('h'); a truncated final sample is dropped."""
    if len(pcm) & 1:
        pcm = pcm[:-1]
    a = array("h")
    a.frombytes(pcm)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _read_wav_samples(path: Path) -> array | None:
    """Read one chunk file's PCM. Tolerates placeholder/stale RIFF sizes
    (0xFFFFFFFF or declared > actual, the crash-left-open case) by taking
    min(declared, bytes to EOF) of the raw data chunk itself, and a
    truncated final sample. None when no 'data' chunk is findable."""
    raw = path.read_bytes()
    loc = _find_data(raw)
    if loc is None:
        return None
    body, declared = loc
    avail = len(raw) - body
    if declared != 0xFFFFFFFF and declared <= avail:
        try:  # sane sizes: trust the stdlib reader
            with wave.open(path, "rb") as w:
                return _pcm_to_samples(w.readframes(w.getnframes()))
        except Exception:
            pass  # fall through to the manual payload slice
    n = avail if declared == 0xFFFFFFFF else min(declared, avail)
    return _pcm_to_samples(raw[body:body + n])


def _read_events(path: Path) -> tuple[list[dict], int]:
    """events.jsonl -> (event dicts, malformed line count). Malformed lines
    are skipped, never fatal: the capture side may be mid-write on a crash."""
    events: list[dict] = []
    bad = 0
    if not path.is_file():
        return events, bad
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("ev"), str):
            bad += 1
            continue
        events.append(obj)
    return events, bad


def read_session(session_dir: Path | str) -> SessionData:
    """Load <dir>/chunk-*.wav (by index) and events.jsonl into one view.

    Chunk N is placed so it follows chunk N-1 exactly; a MISSING chunk file
    is padded with estimated-chunk-length silence so event sample indices
    stay aligned. Assumes non-last chunks are full (the writer only
    shortens the chunk it is still holding when it dies). Never crashes on
    a truncated or placeholder-size final chunk — that file is the point.
    """
    d = Path(session_dir)
    if not d.is_dir():
        raise FileNotFoundError(f"session dir not found: {d}")
    loaded: list[tuple[int, array]] = []
    good: list[str] = []
    bad: list[str] = []
    for f in sorted(d.glob("chunk-*.wav"), key=_chunk_index):
        arr = _read_wav_samples(f)
        if arr is None:
            bad.append(f.name)
            continue
        loaded.append((_chunk_index(f), arr))
        good.append(f.name)
    est = next((len(a) for _, a in loaded if len(a)), 0)
    samples = array("h")
    expected = 0
    for idx, arr in loaded:
        if idx > expected and est:
            samples.extend(array("h", bytes((idx - expected) * est * 2)))
        samples.extend(arr)
        expected = idx + 1
    events, malformed = _read_events(d / "events.jsonl")
    return SessionData(path=d, samples=samples, events=events,
                       malformed_event_lines=malformed,
                       chunk_names=good, bad_chunk_names=bad)


# --- envelope + peak finding --------------------------------------------------

def envelope(samples, win_s: float = 0.02) -> list[float]:
    """Per-window RMS in dBFS (int16 full scale = 0 dBFS).

    A full-scale sine reads about -3 dBFS (RMS, not peak). Silent windows
    report the SILENCE_DB floor instead of log10(0) crashing. A trailing
    partial window is included so peaks are not missed at session end.
    """
    win = max(1, int(round(win_s * SAMPLE_RATE)))
    out: list[float] = []
    n = len(samples)
    for start in range(0, n, win):
        part = samples[start:start + win]
        total = 0
        for x in part:
            total += x * x
        rms = math.sqrt(total / len(part)) / FULL_SCALE
        out.append(20.0 * math.log10(rms) if rms > 0.0 else SILENCE_DB)
    return out


@dataclass(frozen=True)
class Peak:
    """One loud interval; end_sample is exclusive."""

    start_sample: int
    end_sample: int
    max_db: float

    @property
    def start_s(self) -> float:
        return self.start_sample / SAMPLE_RATE

    @property
    def end_s(self) -> float:
        return self.end_sample / SAMPLE_RATE

    @property
    def dur_s(self) -> float:
        return (self.end_sample - self.start_sample) / SAMPLE_RATE


def find_peaks(env, min_db: float = DEFAULT_MIN_DB,
               min_dur_s: float = DEFAULT_MIN_DUR_S,
               win_s: float = 0.02) -> list[Peak]:
    """Runs of consecutive windows at/above min_db, in samples.

    Gaps of <= GAP_MERGE_S are merged first (a word-internal stop must not
    split one peak), then intervals shorter than min_dur_s are dropped
    (a notification blip is loud but short)."""
    win_samp = max(1, int(round(win_s * SAMPLE_RATE)))
    runs: list[list[int]] = []  # [first_win, last_win] inclusive
    for i, db in enumerate(env):
        if db >= min_db:
            if runs and runs[-1][1] == i - 1:
                runs[-1][1] = i
            else:
                runs.append([i, i])
    merged: list[list[int]] = []
    for run in runs:
        gap = (run[0] - merged[-1][1] - 1) * win_s if merged else 1e9
        if merged and gap <= GAP_MERGE_S + 1e-9:
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    peaks: list[Peak] = []
    for first, last in merged:
        if (last - first + 1) * win_s + 1e-9 >= min_dur_s:
            peaks.append(Peak(start_sample=first * win_samp,
                              end_sample=(last + 1) * win_samp,
                              max_db=max(env[first:last + 1])))
    return peaks


# --- classification -----------------------------------------------------------

@dataclass
class PeakRow:
    """Report row: one peak, its verdict-by-association and slice coords."""

    start_s: float
    end_s: float
    dur_s: float
    max_db: float
    start_sample: int
    end_sample: int
    classification: str          # "COVERED" | "CANDIDATE"
    late_onset: bool             # onset > LATE_ONSET_MS after peak start
    nearest_onset_ms: float | None  # signed, relative to peak start


@dataclass
class Totals:
    frames: int
    chunks: int
    peaks: int
    covered: int
    candidates: int
    late_onsets: int
    malformed_event_lines: int


@dataclass
class Report:
    session: Path
    totals: Totals
    rows: list[PeakRow]
    notes: list[str]


def _event_sample(ev: dict) -> int | None:
    v = ev.get("sample")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v)


def classify(peaks, events) -> list[PeakRow]:
    """Mark each peak COVERED when any vad_onset OR vad_offset sample falls
    in [start - MARGIN_S, end + MARGIN_S) (the trailing margin lets a late
    offset still count), else CANDIDATE. A covered peak whose onset landed
    more than 300 ms after the peak started is flagged late_onset — the
    'missed first word' shape of HS-76.7. nearest_onset_ms is the signed
    offset of the vad_onset closest to the peak start (None if no onsets).
    """
    onsets: list[int] = []
    edges: list[int] = []
    for ev in events:
        s = _event_sample(ev)
        if s is None:
            continue
        if ev["ev"] == "vad_onset":
            onsets.append(s)
            edges.append(s)
        elif ev["ev"] == "vad_offset":
            edges.append(s)
    onsets.sort()
    edges.sort()
    margin = int(round(MARGIN_S * SAMPLE_RATE))
    late_samp = int(round(LATE_ONSET_MS / 1000.0 * SAMPLE_RATE))
    rows: list[PeakRow] = []
    for p in peaks:
        lo, hi = p.start_sample - margin, p.end_sample + margin
        covered = any(lo <= s < hi for s in edges)
        late = covered and any(lo <= s < hi and s - p.start_sample > late_samp
                               for s in onsets)
        near_ms: float | None = None
        if onsets:
            near = min(onsets, key=lambda s: abs(s - p.start_sample))
            near_ms = (near - p.start_sample) * 1000.0 / SAMPLE_RATE
        rows.append(PeakRow(
            start_s=p.start_s, end_s=p.end_s, dur_s=p.dur_s,
            max_db=p.max_db, start_sample=p.start_sample,
            end_sample=p.end_sample,
            classification="COVERED" if covered else "CANDIDATE",
            late_onset=late, nearest_onset_ms=near_ms))
    return rows


# --- reporting ----------------------------------------------------------------

def build_report(session: SessionData, rows: list[PeakRow],
                 notes: list[str] | None = None) -> Report:
    covered = sum(1 for r in rows if r.classification == "COVERED")
    totals = Totals(
        frames=session.frames,
        chunks=len(session.chunk_names) + len(session.bad_chunk_names),
        peaks=len(rows),
        covered=covered,
        candidates=len(rows) - covered,
        late_onsets=sum(1 for r in rows if r.late_onset),
        malformed_event_lines=session.malformed_event_lines,
    )
    notes = notes or []
    if session.bad_chunk_names:
        notes.append("unparseable chunk files skipped: "
                     + ", ".join(session.bad_chunk_names))
    return Report(session=session.path, totals=totals, rows=rows,
                  notes=list(notes))


def analyze(session_dir: Path | str, min_db: float = DEFAULT_MIN_DB,
            min_dur_s: float = DEFAULT_MIN_DUR_S,
            win_s: float = 0.02) -> tuple[SessionData, Report]:
    """One-shot pipeline: read -> envelope -> peaks -> classify -> report."""
    session = read_session(session_dir)
    notes: list[str] = []
    if not session.samples:
        notes.append("no audio samples found in any chunk file")
    env = envelope(session.samples, win_s)
    rows = classify(find_peaks(env, min_db, min_dur_s, win_s), session.events)
    return session, build_report(session, rows, notes)


def print_report(report: Report, out=None) -> None:
    """Human-readable table. Rows sorted candidates-first, then longest
    first; sample-offset columns are copy-paste slice coordinates (see the
    module docstring for the one-line slice recipe)."""
    out = sys.stdout if out is None else out  # late-bind, redirect-safe
    t = report.totals
    print(f"session: {report.session}", file=out)
    print(f"frames={t.frames} chunks={t.chunks} peaks={t.peaks} "
          f"covered={t.covered} candidates={t.candidates} "
          f"late_onsets={t.late_onsets} malformed_event_lines="
          f"{t.malformed_event_lines}", file=out)
    for note in report.notes:
        print(f"note: {note}", file=out)
    print(f"{'class':>10} {'late':>4} {'start_s':>9} {'end_s':>9} "
          f"{'dur_s':>6} {'max_db':>7} {'onset_ms':>9} "
          f"{'start_sample':>13} {'end_sample':>11}", file=out)
    ordered = sorted(report.rows,
                     key=lambda r: (r.classification != "CANDIDATE",
                                    -r.dur_s))
    for r in ordered:
        onset = f"{r.nearest_onset_ms:+.0f}" if r.nearest_onset_ms is not None \
            else "-"
        print(f"{r.classification:>10} {'late' if r.late_onset else '-':>4} "
              f"{r.start_s:>9.2f} {r.end_s:>9.2f} {r.dur_s:>6.2f} "
              f"{r.max_db:>7.1f} {onset:>9} "
              f"{r.start_sample:>13d} {r.end_sample:>11d}", file=out)
    if not ordered:
        print("(no peaks: nothing to listen to)", file=out)


def write_csv(env, path: Path | str) -> None:
    """Envelope dump for external plotting: window_start_sample,rms_db."""
    win = max(1, int(round(0.02 * SAMPLE_RATE)))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("window_start_sample,rms_db\n")
        for i, db in enumerate(env):
            f.write(f"{i * win},{db:.2f}\n")


# --- CLI -----------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.debuganalyze",
        description="Rank loud audio peaks with no VAD event coverage as "
                    "candidate missed-speech clues for one debug-capture "
                    "session dir (peaks are clues, not verdicts).")
    ap.add_argument("session_dir", help="session-YYYYMMDDTHHMMSS directory")
    ap.add_argument("--min-db", type=float, default=DEFAULT_MIN_DB,
                    help="peak threshold in dBFS (default %(default)s)")
    ap.add_argument("--min-dur", type=float, default=DEFAULT_MIN_DUR_S,
                    help="minimum peak duration in seconds "
                         "(default %(default)s)")
    ap.add_argument("--csv", metavar="PATH", default=None,
                    help="also write window_start_sample,rms_db rows here")
    args = ap.parse_args(argv)  # bad args -> argparse exits 2
    session_dir = Path(args.session_dir)
    if not session_dir.is_dir():
        print(f"error: not a session dir: {session_dir}", file=sys.stderr)
        return 2
    try:
        session, report = analyze(session_dir, args.min_db, args.min_dur)
    except OSError as exc:  # e.g. permission-denied during read
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print_report(report)
    if args.csv:
        write_csv(envelope(session.samples), args.csv)
        print(f"csv: {args.csv}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
