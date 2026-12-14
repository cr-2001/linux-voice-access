#!/usr/bin/env python
"""voicectl.missed_speech_audit — audit one debug-capture session for speech
the live detector never claimed.

Reads one captured session dir (chunk-NNN.wav + events.jsonl, per the
debug-log on-disk contract), replays the audio through the PRODUCTION
detector — `voicectl.rescue.EnergyRescuer`, the floor-relative burst
catcher the live daemon runs — and RANKS the bursts that no VAD event
covers as CANDIDATE missed-speech clues for human listening. A burst is a
clue, never a verdict: keyboard thumps and notification blips also come
out loud in a quiet room, so every CANDIDATE row is meant to be confirmed
by ear before anything is concluded.

Detector model, including the two deliberate deviations from the live
lane, so a report is never misread:

- floor-relative p20 + `--snr-db` margin, production clamps 4..16 dB;
- the speech-mode latch is OFF: the latch exists to stop mid-dictation
  command firings in the live command lane, and an offline audit WANTS
  every loud interval, including one inside a dictation run;
- the production 2 s warmup seeds the floor from the capture's own first
  seconds as a primer, so the replay still hears the audio under it;
- the audio is followed by a silence tail at end-of-capture, so a burst
  still open when the session died closes and gets reported — the live
  session drops such a hold un-offered, an audit must not hide it.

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
  python -m voicectl.missed_speech_audit <session-dir> [--snr-db 8] [--min-dur 0.15] [--csv PATH]

--csv writes per-burst rows (classification,start_sample,end_sample,
floor_db) for external tooling. Exit codes: 2 on bad args / missing
session dir, 0 otherwise (a session with zero bursts is a fine, boring
session).
"""
from __future__ import annotations

import argparse
import json
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from .rescue import DEFAULT_MIN_SNR_DB, FRAME_SAMPLES, EnergyRescuer

SAMPLE_RATE = 16000
MARGIN_S = 0.2            # coverage slack around a burst (trailing detection)
LATE_ONSET_MS = 300.0     # onset this far after burst start -> late_onset
DEFAULT_MIN_DUR_S = 0.15  # shorter bursts are blips, not missed speech
SILENCE_TAIL_FRAMES = 4   # zero frames fed at EOF to close a held burst
                          # (covers the widest close clamp, 500 ms @ 160 ms)
WARMUP_FRAMES = -(-2 * SAMPLE_RATE // FRAME_SAMPLES)  # ceil(2 s / 160 ms) = 13
                          # must mirror EnergyRescuer's default warmup_s=2.0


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


# --- production detector replay ----------------------------------------------

@dataclass(frozen=True)
class LoudBurst:
    """One EnergyRescuer burst: session-absolute sample span (end
    exclusive) and the p20 noise floor the detector was tracking when the
    burst closed."""

    start_sample: int
    end_sample: int
    floor_db: float

    @property
    def start_s(self) -> float:
        return self.start_sample / SAMPLE_RATE

    @property
    def end_s(self) -> float:
        return self.end_sample / SAMPLE_RATE

    @property
    def dur_s(self) -> float:
        return (self.end_sample - self.start_sample) / SAMPLE_RATE


def audio_candidates(samples: array, min_snr_db: float,
                     min_dur_s: float) -> tuple[list[LoudBurst], float | None]:
    """Replay session audio through the production EnergyRescuer — the
    same class the daemon's reader feeds, recorder-shaped: one detector
    frame per feed() call, because feed() returns at most one candidate
    per call and the frame-at-a-time shape is load-bearing, not
    decoration.

    The speech-mode latch is disabled (see the module docstring). Silence
    frames follow the audio so a burst still open at end-of-capture
    closes and gets reported; the live session drops such a hold
    un-offered.

    Warmup primer: the first warmup window is fed once as primer before
    the replay. During warmup the rescuer seeds its floor but makes no
    burst decisions, so the primer can never leave burst state open —
    the replay that follows starts warm, floor seeded from this very
    capture's audio, and candidate positions are shifted back by the
    primer length. Without the primer the first 2 s of every offline
    replay would be undeetectable, and those seconds are exactly where
    "it never heard my first word" lives (the live rescuer is warm long
    before the press, fed from idle capture).

    Returns (bursts at least min_dur_s long, final tracked floor or None).
    """
    rescuer = EnergyRescuer(min_snr_db=min_snr_db, speech_mode_s=0.0)
    frame_bytes = FRAME_SAMPLES * 2
    raw = samples.tobytes()
    bursts: list[LoudBurst] = []

    def collect(cand, shift: int) -> None:
        if cand is None:
            return
        floor = rescuer.floor_db
        burst = LoudBurst(cand.burst_start_sample - shift,
                          cand.burst_end_sample - shift,
                          float(floor) if floor is not None else 0.0)
        if burst.dur_s + 1e-9 >= min_dur_s:
            bursts.append(burst)

    primer_n = 0
    if len(raw) >= WARMUP_FRAMES * frame_bytes:
        primer_n = WARMUP_FRAMES * frame_bytes
        rescuer.feed(raw[:primer_n])
    shift = primer_n // 2  # burst coordinates are samples, primer is bytes
    for off in range(0, len(raw), frame_bytes):
        collect(rescuer.feed(raw[off:off + frame_bytes]), shift)
    for _ in range(SILENCE_TAIL_FRAMES):
        collect(rescuer.feed(b"\x00" * frame_bytes), shift)
    return bursts, rescuer.floor_db


# --- classification -----------------------------------------------------------

@dataclass
class BurstRow:
    """Report row: one burst, its verdict-by-association and slice coords."""

    start_s: float
    end_s: float
    dur_s: float
    floor_db: float
    start_sample: int
    end_sample: int
    classification: str          # "COVERED" | "CANDIDATE"
    late_onset: bool             # onset > LATE_ONSET_MS after burst start
    nearest_onset_ms: float | None  # signed, relative to burst start


@dataclass
class Totals:
    frames: int
    chunks: int
    bursts: int
    covered: int
    candidates: int
    late_onsets: int
    malformed_event_lines: int


@dataclass
class Report:
    session: Path
    totals: Totals
    rows: list[BurstRow]
    notes: list[str]


def _event_sample(ev: dict) -> int | None:
    v = ev.get("sample")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v)


def classify(bursts, events) -> list[BurstRow]:
    """Mark each burst COVERED when any vad_onset OR vad_offset sample falls
    in [start - MARGIN_S, end + MARGIN_S) (the trailing margin lets a late
    offset still count), or when the burst sits wholly inside a CLOSED
    onset→offset interval — audio captured while the VAD was inside a
    speech segment was accounted for, even where the energy detector
    closed its burst across an intra-word pause. An onset whose segment
    never closed deliberately covers nothing beyond its edge: the tail of
    a crashed session is exactly where missed words live. Else CANDIDATE.
    A covered burst whose onset landed
    more than 300 ms after the burst started is flagged late_onset — the
    'missed first word' shape of HS-76.7. nearest_onset_ms is the signed
    offset of the vad_onset closest to the burst start (None if no onsets).
    """
    onsets: list[int] = []
    edges: list[int] = []
    intervals: list[tuple[int, int]] = []
    open_onset: int | None = None
    for ev in events:
        s = _event_sample(ev)
        if s is None:
            continue
        if ev["ev"] == "vad_onset":
            onsets.append(s)
            edges.append(s)
            open_onset = s
        elif ev["ev"] == "vad_offset":
            edges.append(s)
            if open_onset is not None:
                intervals.append((open_onset, s))
                open_onset = None
    onsets.sort()
    edges.sort()
    margin = int(round(MARGIN_S * SAMPLE_RATE))
    late_samp = int(round(LATE_ONSET_MS / 1000.0 * SAMPLE_RATE))
    rows: list[BurstRow] = []
    for p in bursts:
        lo, hi = p.start_sample - margin, p.end_sample + margin
        covered = (any(lo <= s < hi for s in edges)
                   or any(a - margin <= p.start_sample
                          and p.end_sample <= b + margin
                          for a, b in intervals))
        late = covered and any(lo <= s < hi and s - p.start_sample > late_samp
                               for s in onsets)
        near_ms: float | None = None
        if onsets:
            near = min(onsets, key=lambda s: abs(s - p.start_sample))
            near_ms = (near - p.start_sample) * 1000.0 / SAMPLE_RATE
        rows.append(BurstRow(
            start_s=p.start_s, end_s=p.end_s, dur_s=p.dur_s,
            floor_db=p.floor_db, start_sample=p.start_sample,
            end_sample=p.end_sample,
            classification="COVERED" if covered else "CANDIDATE",
            late_onset=late, nearest_onset_ms=near_ms))
    return rows


# --- reporting ----------------------------------------------------------------

def build_report(session: SessionData, rows: list[BurstRow],
                 notes: list[str] | None = None) -> Report:
    covered = sum(1 for r in rows if r.classification == "COVERED")
    totals = Totals(
        frames=session.frames,
        chunks=len(session.chunk_names) + len(session.bad_chunk_names),
        bursts=len(rows),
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


def analyze(session_dir: Path | str,
            min_snr_db: float = DEFAULT_MIN_SNR_DB,
            min_dur_s: float = DEFAULT_MIN_DUR_S) -> tuple[SessionData, Report]:
    """One-shot pipeline: read -> production-detector replay -> classify
    against the events -> report. The events join is this tool's own
    logic; the loudness decision belongs to voicectl.rescue alone."""
    session = read_session(session_dir)
    notes: list[str] = [
        f"detector: production EnergyRescuer (p20 floor + {min_snr_db:.1f} "
        "dB margin, speech-mode latch OFF)",
    ]
    if not session.samples:
        notes.append("no audio samples found in any chunk file")
    elif len(session.samples) < WARMUP_FRAMES * FRAME_SAMPLES:
        notes.append("session audio shorter than the detector warmup "
                     f"({WARMUP_FRAMES} x {FRAME_SAMPLES} samples): "
                     "floor seeding only, no burst possible")
    bursts, floor = audio_candidates(session.samples, min_snr_db, min_dur_s)
    if floor is not None:
        notes.append(f"final tracked noise floor: {floor:.1f} dBFS")
    rows = classify(bursts, session.events)
    return session, build_report(session, rows, notes)


def print_report(report: Report, out=None) -> None:
    """Human-readable table. Rows sorted candidates-first, then longest
    first; sample-offset columns are copy-paste slice coordinates (see the
    module docstring for the one-line slice recipe)."""
    out = sys.stdout if out is None else out  # late-bind, redirect-safe
    t = report.totals
    print(f"session: {report.session}", file=out)
    print(f"frames={t.frames} chunks={t.chunks} bursts={t.bursts} "
          f"covered={t.covered} candidates={t.candidates} "
          f"late_onsets={t.late_onsets} malformed_event_lines="
          f"{t.malformed_event_lines}", file=out)
    for note in report.notes:
        print(f"note: {note}", file=out)
    print(f"{'class':>10} {'late':>4} {'start_s':>9} {'end_s':>9} "
          f"{'dur_s':>6} {'floor_db':>8} {'onset_ms':>9} "
          f"{'start_sample':>13} {'end_sample':>11}", file=out)
    ordered = sorted(report.rows,
                     key=lambda r: (r.classification != "CANDIDATE",
                                    -r.dur_s))
    for r in ordered:
        onset = f"{r.nearest_onset_ms:+.0f}" if r.nearest_onset_ms is not None \
            else "-"
        print(f"{r.classification:>10} {'late' if r.late_onset else '-':>4} "
              f"{r.start_s:>9.2f} {r.end_s:>9.2f} {r.dur_s:>6.2f} "
              f"{r.floor_db:>8.1f} {onset:>9} "
              f"{r.start_sample:>13d} {r.end_sample:>11d}", file=out)
    if not ordered:
        print("(no detector bursts: nothing to listen to)", file=out)


def write_csv(report: Report, path: Path | str) -> None:
    """Per-burst rows for external tooling."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("classification,start_sample,end_sample,floor_db\n")
        for r in report.rows:
            f.write(f"{r.classification},{r.start_sample},{r.end_sample},"
                    f"{r.floor_db:.2f}\n")


# --- CLI -----------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.missed_speech_audit",
        description="Audit one debug-capture session: loud bursts the "
                    "production EnergyRescuer finds that no VAD event "
                    "covers, as candidate missed-speech clues (bursts are "
                    "clues, not verdicts).")
    ap.add_argument("session_dir", help="session-YYYYMMDDTHHMMSS directory")
    ap.add_argument("--snr-db", type=float, default=DEFAULT_MIN_SNR_DB,
                    help="burst threshold in dB above the rolling p20 "
                         "noise floor (production default %(default)s; "
                         "the detector clamps 4..16)")
    ap.add_argument("--min-dur", type=float, default=DEFAULT_MIN_DUR_S,
                    help="minimum burst duration in seconds "
                         "(default %(default)s)")
    ap.add_argument("--csv", metavar="PATH", default=None,
                    help="also write per-burst rows "
                         "(classification,start_sample,end_sample,floor_db) "
                         "here")
    args = ap.parse_args(argv)  # bad args -> argparse exits 2
    session_dir = Path(args.session_dir)
    if not session_dir.is_dir():
        print(f"error: not a session dir: {session_dir}", file=sys.stderr)
        return 2
    try:
        session, report = analyze(session_dir, args.snr_db, args.min_dur)
    except OSError as exc:  # e.g. permission-denied during read
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print_report(report)
    if args.csv:
        write_csv(report, args.csv)
        print(f"csv: {args.csv}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
