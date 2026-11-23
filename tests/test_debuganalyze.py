#!/usr/bin/env python
"""tests/test_debuganalyze.py — peak-vs-event triage, headless proof.

Run:  <venv>/bin/python tests/test_debuganalyze.py   (plain script, no
framework, matching tests/test_paste.py style — works on a container venv
with no X, no mic, no network)

Fabricates debug-capture session dirs with the stdlib wave/json writers —
the analyzer consumes only the on-disk contract (chunk-NNN.wav +
events.jsonl), never voicectl.debuglog.

Proven:
  1. envelope dB sanity: full-scale sine ~0 dBFS (RMS, ~-3), silence is the
     floor, div-by-zero silence never crashes, trailing partial window kept,
  2. find_peaks: consecutive-over-threshold intervals, small gaps merged,
     blips shorter than min_dur dropped, sample-aligned coordinates,
  3. classify: burst with vad_onset -> COVERED, bare burst -> CANDIDATE,
     vad_offset-only coverage, exact 300 ms onset boundary NOT late,
     500 ms late onset -> late_onset (HS-76.7 shape), nearest_onset_ms,
  4. end-to-end on a fabricated 2-chunk session: totals, row coordinates,
     report sorts candidates first then longest,
  5. crash tolerance: placeholder data size 0xFFFFFFFF with fewer bytes
     than declared still yields its samples (wave-written twin identical);
     malformed events.jsonl line counted, not fatal; missing chunk index
     padded with estimated-length silence; truncated mid-header file
     skipped without crashing,
  6. --csv header + row count, exit codes 0 / 2, and python -m execution.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl import debuganalyze as da

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def approx(a, b: float, tol: float = 1e-6) -> bool:
    return a is not None and abs(a - b) <= tol


# --- fake session builders -----------------------------------------------------

SR = 16000
WIN = 320  # samples per 0.02 s envelope window at 16 kHz


def sine(n: int, amp: float = 12000.0, freq: float = 440.0) -> list[int]:
    return [int(amp * math.sin(2.0 * math.pi * freq * i / SR))
            for i in range(n)]


def silence(n: int) -> list[int]:
    return [0] * n


def pcm_bytes(samples) -> bytes:
    a = array("h", samples)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def write_wav_wave(path: Path, samples) -> None:
    """Normal file: wave module writes real (patched) RIFF sizes."""
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm_bytes(samples))


def write_wav_placeholder(path: Path, samples, data_size: int,
                          riff_size: int = 0xFFFFFFFF,
                          odd_byte: bool = False) -> None:
    """Hand-built WAV with placeholder/stale sizes, payload shorter than
    declared — the chunk a crash left open."""
    fmt = (b"fmt " + (16).to_bytes(4, "little")
           + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
           + (SR).to_bytes(4, "little") + (SR * 2).to_bytes(4, "little")
           + (2).to_bytes(2, "little") + (16).to_bytes(2, "little"))
    pcm = pcm_bytes(samples)
    data = b"data" + data_size.to_bytes(4, "little") + pcm
    raw = b"RIFF" + riff_size.to_bytes(4, "little") + b"WAVE" + fmt + data
    if odd_byte:
        raw += b"\x00"
    path.write_bytes(raw)


def write_events(path: Path, lines: list[object]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for obj in lines:
            if isinstance(obj, str):
                f.write(obj + "\n")
            else:
                f.write(json.dumps(obj) + "\n")


def make_session_a(root: Path) -> Path:
    """Main fabricated session; returns its dir.

    chunk-000 (wave-written, real sizes, 7.0 s = 112000 samples):
      2.0 s silence | burst 32000-40000 (+onset 33280, offset 40500)
      | 2.0 s silence | burst 72000-78400 (no events)
      | 1.2 s silence | burst 97600-107200 (+onset 105600, 500 ms late)
      | 0.3 s silence
    chunk-001 (hand-built, placeholder sizes + odd trailing byte, 24000
    samples): 0.6 s silence | burst 121600-129600 global (no events).
    """
    d = root / "session-A"
    d.mkdir()
    audio = (silence(2 * SR) + sine(8000) + silence(2 * SR)
             + sine(6400) + silence(int(1.2 * SR)) + sine(9600)
             + silence(int(0.3 * SR)))
    assert len(audio) == 112000, len(audio)
    write_wav_wave(d / "chunk-000.wav", audio)
    write_wav_placeholder(
        d / "chunk-001.wav",
        silence(9600) + sine(8000) + silence(int(0.4 * SR)),
        data_size=0xFFFFFFFF, odd_byte=True)
    write_events(d / "events.jsonl", [
        {"ev": "session_open", "sid": "s1", "mode": "live", "live": True,
         "cfg": {"chunk_s": 300}},
        "not-json {{{",
        {"ev": "vad_onset", "sid": "s1", "g": "g1", "sample": 33280},
        {"ev": "vad_offset", "sid": "s1", "g": "g1", "sample": 40500,
         "emitted": True, "why": "end_silence"},
        {"ev": "segment_emit", "sid": "s1", "g": "g1", "start_sample": 31400,
         "end_sample": 40600, "pad_applied": 1600, "file": "seg-g1.wav"},
        {"ev": "vad_onset", "sid": "s1", "g": "g2", "sample": 105600},
        {"ev": "session_close", "sid": "s1", "frames": 136000,
         "segments": 2},
    ])
    return d


# --- 1. envelope dB sanity ------------------------------------------------------

def t_envelope():
    env = da.envelope(sine(320, amp=32767.0))
    check("full-scale sine ~0 dBFS (RMS ~-3)", -4.5 < env[0] < -2.0)
    check("silence envelope is the floor",
          da.envelope(silence(640)) == [-120.0, -120.0])
    check("empty samples -> empty envelope", da.envelope([]) == [])
    check("trailing partial window included",
          len(da.envelope(silence(420))) == 2)
    check("envelope is per 20 ms window", len(da.envelope(silence(3200))) == 10)


# --- 2. find_peaks --------------------------------------------------------------

def t_find_peaks():
    env = [-80.0] * 10 + [-10.0] * 5 + [-80.0] * 2 + [-10.0] * 5 + [-80.0] * 20
    peaks = da.find_peaks(env)
    check("0.04 s gap merged into one peak", len(peaks) == 1)
    if peaks:
        check("merged peak spans gap",
              peaks[0].start_sample == 10 * WIN
              and peaks[0].end_sample == 22 * WIN)
        check("max_db taken across run", approx(peaks[0].max_db, -10.0))
    env2 = ([-80.0] * 10 + [-10.0] * 5 + [-80.0] * 6 + [-10.0] * 5
            + [-80.0] * 20)
    check("0.12 s gap kept split; blips below min_dur dropped",
          da.find_peaks(env2) == [])
    check("4 windows = 0.08 s dropped",
          da.find_peaks([-10.0] * 4) == [])
    p = da.find_peaks([-10.0] * 10)
    check("10 windows = 0.2 s kept", len(p) == 1 and approx(p[0].dur_s, 0.2))
    check("duration filter honors --min-dur override",
          len(da.find_peaks([-10.0] * 4, min_dur_s=0.05)) == 1)


# --- 3. classify ------------------------------------------------------------------

def t_classify():
    peaks = [da.Peak(10000, 13200, -12.0),   # onset inside margin, early
             da.Peak(50000, 56000, -20.0),   # covered by vad_offset only
             da.Peak(100000, 106400, -10.0),  # no edges near
             da.Peak(200000, 206400, -30.0)]  # onset exactly 300 ms late
    events = [{"ev": "vad_onset", "sample": 12800},
              {"ev": "vad_offset", "sample": 57000},
              {"ev": "vad_onset", "sample": 204800}]
    rows = da.classify(peaks, events)
    check("onset in margin -> COVERED",
          rows[0].classification == "COVERED"
          and not rows[0].late_onset)
    check("nearest_onset_ms signed vs peak start",
          approx(rows[0].nearest_onset_ms, 175.0))
    check("vad_offset alone covers",
          rows[1].classification == "COVERED")
    check("no edge in margin -> CANDIDATE",
          rows[2].classification == "CANDIDATE")
    check("exactly 300 ms onset is NOT late (>300 required)",
          rows[3].classification == "COVERED"
          and not rows[3].late_onset)
    rows_late = da.classify(
        [da.Peak(200000, 206400, -30.0)],
        [{"ev": "vad_onset", "sample": 200000 + 4801}])
    check("onset 300 ms + 1 sample late -> late_onset",
          rows_late[0].late_onset and rows_late[0].classification == "COVERED")
    check("no onsets at all -> nearest None",
          da.classify(peaks, [])[0].nearest_onset_ms is None)


# --- 4. end-to-end on the fabricated session --------------------------------------

def t_session_a():
    tmp = Path(tempfile.mkdtemp())
    d = make_session_a(tmp)
    sess, rep = da.analyze(d)
    check("chunk frames summed (wave + placeholder chunk)",
          sess.frames == 112000 + 24000)
    check("chunk count", len(sess.chunk_names) == 2
          and not sess.bad_chunk_names)
    check("malformed event line counted, not fatal",
          sess.malformed_event_lines == 1 and len(sess.events) == 6)
    t = rep.totals
    check("totals", (t.frames, t.chunks, t.peaks, t.covered,
                     t.candidates, t.late_onsets, t.malformed_event_lines)
          == (136000, 2, 4, 2, 2, 1, 1))
    by_start = {r.start_sample: r for r in rep.rows}
    check("row starts at window-aligned burst edges",
          set(by_start) == {32000, 72000, 97600, 121600})
    r1, r2 = by_start.get(32000), by_start.get(72000)
    r3, r4 = by_start.get(97600), by_start.get(121600)
    check("burst with onset -> COVERED, onset_ms +80",
          r1 is not None and r1.classification == "COVERED"
          and r1.end_sample == 40000
          and approx(r1.nearest_onset_ms, 80.0))
    check("bare burst -> CANDIDATE with slice coords",
          r2 is not None and r2.classification == "CANDIDATE"
          and r2.end_sample == 78400 and approx(r2.dur_s, 0.4)
          and approx(r2.nearest_onset_ms, 2100.0))  # 105600 is nearer than 33280
    check("onset 500 ms after peak start -> COVERED + late_onset",
          r3 is not None and r3.classification == "COVERED"
          and r3.late_onset and approx(r3.nearest_onset_ms, 500.0))
    check("cross-chunk peak: placeholder chunk's burst at global coords",
          r4 is not None and r4.classification == "CANDIDATE"
          and r4.end_sample == 129600
          and approx(r4.start_s, 121600 / SR)
          and approx(r4.nearest_onset_ms, -1000.0))
    check("loud bursts peak around -11.7 dBFS",
          all(-13.0 < r.max_db < -10.5 for r in (r1, r2, r3, r4)
              if r is not None))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        da.print_report(rep)
    out = buf.getvalue()
    check("report header carries totals", "frames=136000" in out
          and "late_onsets=1" in out and "malformed_event_lines=1" in out)
    check("report columns include sample offsets",
          "start_sample" in out and "end_sample" in out)
    cols = [line.split() for line in out.splitlines()]
    cols = [c for c in cols if c and c[0] in ("CANDIDATE", "COVERED")]
    check("printed rows sorted candidates-first",
          [c[0] for c in cols]
          == ["CANDIDATE", "CANDIDATE", "COVERED", "COVERED"])
    check("within class sorted dur desc (by slice coords)",
          [int(c[7]) for c in cols] == [121600, 72000, 97600, 32000])
    check("late-onset row carries the late marker",
          cols[2][1] == "late" and cols[0][1] == "-"
          and cols[2][7] == "97600")
    return d, sess


# --- 5. crash tolerance -----------------------------------------------------------

def t_crash_tolerance():
    tmp = Path(tempfile.mkdtemp())

    # placeholder sizes + odd trailing byte + stale (too-large) size
    d = tmp / "session-B"
    d.mkdir()
    payload = sine(1000, amp=20000.0)
    write_wav_placeholder(d / "chunk-000.wav", payload,
                          data_size=0xFFFFFFFF, odd_byte=True)
    write_events(d / "events.jsonl", [
        {"ev": "session_open", "sid": "s2", "mode": "ptt", "live": False,
         "cfg": {}}])
    sess = da.read_session(d)
    check("placeholder chunk yields its samples", sess.frames == 1000)
    twin = tmp / "twin.wav"
    write_wav_wave(twin, payload)
    check("manual placeholder read == wave read of same audio",
          list(sess.samples) == list(da._read_wav_samples(twin)))
    stale = tmp / "session-C"
    stale.mkdir()
    write_wav_placeholder(stale / "chunk-000.wav", payload,
                          data_size=1_000_000)  # declared > actual
    check("stale declared size clamped to actual payload",
          da.read_session(stale).frames == 1000)
    tiny = tmp / "trunc.bin"
    tiny.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt "
                     + (16).to_bytes(4, "little")
                     + b"\x10\x00\x00\x00\x01\x00\x01\x00"
                     + b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00"
                     + b"data" + (1_000_000).to_bytes(4, "little")
                     + b"\x00\x01\x02")
    check("odd trailing byte tolerated, truncated sample dropped",
          list(da._read_wav_samples(tiny)) == [256])

    # missing chunk index -> estimated chunk-length of silence padding
    gapd = tmp / "session-gap"
    gapd.mkdir()
    write_wav_wave(gapd / "chunk-000.wav", silence(320))
    write_wav_wave(gapd / "chunk-002.wav", sine(320))
    sess_g = da.read_session(gapd)
    check("missing chunk index padded with chunk-length silence",
          sess_g.frames == 960 and len(sess_g.chunk_names) == 2)

    # unparseable chunk file: counted as bad, skipped, no crash
    badd = tmp / "session-bad"
    badd.mkdir()
    (badd / "chunk-000.wav").write_bytes(b"garbage, no data chunk here")
    sess_b = da.read_session(badd)
    check("unparseable chunk skipped not fatal",
          sess_b.frames == 0 and sess_b.bad_chunk_names
          == ["chunk-000.wav"])

    # dir without events.jsonl at all
    noe = tmp / "session-noevents"
    noe.mkdir()
    write_wav_wave(noe / "chunk-000.wav", silence(640))
    sess_n = da.read_session(noe)
    check("missing events.jsonl tolerated",
          sess_n.events == [] and sess_n.malformed_event_lines == 0)

    # empty dir (no chunks, no events): fine, boring, zero peaks
    _, rep = da.analyze(tmp / "session-B")  # B has audio, no peaks (short)
    check("1000-sample dir yields zero reportable peaks", rep.totals.peaks == 0)
    check("read_session raises FileNotFoundError on missing dir",
          _raises(da.read_session, tmp / "nope"))


def _raises(fn, *a) -> bool:
    try:
        fn(*a)
        return False
    except FileNotFoundError:
        return True


# --- 6. CSV + exit codes + -m -------------------------------------------------------

def t_cli_and_csv(session_a_dir: Path, sess):
    tmp = Path(tempfile.mkdtemp())
    csvp = tmp / "env.csv"
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = da.main([str(session_a_dir), "--csv", str(csvp)])
    check("main exit 0 with --csv", rc == 0)
    lines = csvp.read_text().splitlines()
    check("--csv header", lines[0] == "window_start_sample,rms_db")
    check("--csv one row per envelope window",
          len(lines) - 1 == sess.frames // WIN == 425)
    check("--csv sample coords are global window starts",
          lines[1].split(",")[0] == "0"
          and lines[101].split(",")[0] == str(100 * WIN))
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2), contextlib.redirect_stderr(io.StringIO()):
        rc = da.main([str(tmp / "definitely-not-here")])
    check("missing session dir exits 2", rc == 2)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            da.main(["--bogus-flag", str(session_a_dir)])
        code = 0
    except SystemExit as e:
        code = e.code
    check("bad flag exits 2", code == 2)
    root = Path(__file__).resolve().parents[1]
    envp = dict(os.environ, PYTHONPATH=str(root / "src"))
    r = subprocess.run([sys.executable, "-m", "voicectl.debuganalyze",
                        str(session_a_dir)],
                       capture_output=True, text=True, env=envp,
                       cwd=str(tmp))
    check("python -m voicectl.debuganalyze exits 0", r.returncode == 0)
    check("-m stdout carries the ranked table",
          "candidates=2" in r.stdout and "121600" in r.stdout
          and "late" in r.stdout)
    check("transcript-shaped values never printed by CLI",
          "text" not in r.stdout.lower())


print()
for test in (t_envelope, t_find_peaks, t_classify, t_crash_tolerance):
    print(f"--- {test.__name__}")
    test()
print("--- t_session_a")
d_a, sess_a = t_session_a()
print("--- t_cli_and_csv")
t_cli_and_csv(d_a, sess_a)

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
