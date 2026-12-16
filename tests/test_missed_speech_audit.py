#!/usr/bin/env python3
"""The capture audit: detector replay, classify joins, crash tolerance, CLI.

Run: python tests/test_missed_speech_audit.py (synthetic WAVs; exit code
is the verdict).
"""
import contextlib
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl.missed_speech_audit import LoudBurst, analyze, classify
from voicectl.missed_speech_audit import _read_wav_samples, audio_candidates
from voicectl.missed_speech_audit import main, print_report, read_session

from _support import check, summary  # noqa: E402

SR = 16000


def approx(a, b: float, tol: float = 1e-6) -> bool:
    return a is not None and abs(a - b) <= tol


# --- fixtures: synthetic audio + the on-disk capture contract ------------------

def sine(n: int, amp: float = 12000.0, freq: float = 440.0) -> list[int]:
    return [int(amp * math.sin(2 * math.pi * freq * i / SR)) for i in range(n)]


def silence(n: int) -> list[int]:
    return [0] * n


def bed(n: int, amp: int = 300) -> list[int]:
    """Deterministic alternating-tone noise bed: RMS == amp, ~-40.8 dBFS —
    a realistic floor for the floor-relative tests."""
    return [amp if i % 2 else -amp for i in range(n)]


def pcm_bytes(samples) -> bytes:
    return array("h", samples).tobytes()


def write_wav_wave(path: Path, samples) -> None:
    payload = pcm_bytes(samples)
    with path.open("wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(payload)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, SR, SR * 2, 2, 16))
        f.write(b"data" + struct.pack("<I", len(payload)))
        f.write(payload)


def write_wav_placeholder(path: Path, samples, data_size: int,
                          odd_byte: bool = False) -> None:
    """Wave header whose declared data size is larger than the payload —
    exactly the stale-size case the reader must clamp — plus an optional
    odd trailing byte the loader must drop."""
    payload = pcm_bytes(samples)
    if odd_byte:
        payload += b"\x00"
    with path.open("wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE")
        f.write(b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, SR, SR * 2, 2, 16))
        f.write(b"data" + struct.pack("<I", data_size))
        f.write(payload)


def write_events(path: Path, lines: list[object]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for obj in lines:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))
            f.write("\n")


def make_session_a(root: Path) -> Path:
    """Fabricated crash-terminated session (two chunks, malformed line).

    chunk-000 (wave-written, real sizes, 7.0 s = 112000 samples):
      2.0 s silence | burst 32000-40000 (+onset 33280, offset 40500)
      | 2.0 s silence | burst 72000-78400 (no events)
      | 1.2 s silence | burst 97600-107200 (+onset 105600, 500 ms late)
      | 0.3 s silence
    chunk-001 (hand-built, placeholder sizes + odd trailing byte, 24000
    samples): 0.6 s silence | burst 121600-129600 global (no events).
    The EnergyRescuer re-reports these frame-quantized (160 ms):
      30720-40960, 71680-79360, 97280-107520, 120320-130560.
    """
    d = root / "session-a"
    d.mkdir()
    audio = (silence(2 * SR) + sine(8000) + silence(2 * SR)
             + sine(6400) + silence(int(1.2 * SR)) + sine(9600)
             + silence(int(0.3 * SR)))
    assert len(audio) == 112000
    write_wav_wave(d / "chunk-000.wav", audio)
    write_wav_placeholder(
        d / "chunk-001.wav",
        silence(9600) + sine(8000) + silence(int(0.4 * SR)),
        data_size=0xFFFFFFFF, odd_byte=True)
    write_events(d / "events.jsonl", [
        {"ev": "session_open", "sid": "s1", "mode": "ptt", "live": False,
         "cfg": {"chunk_s": 300}},
        {"ev": "vad_onset", "sid": "s1", "sample": 33280},
        {"ev": "vad_offset", "sid": "s1", "sample": 40500,
         "emitted": True, "why": "end_silence"},
        "{malformed json",
        {"ev": "vad_onset", "sid": "s1", "sample": 105600},
        {"ev": "segment_emit", "sid": "s1", "seg": "g0",
         "start_sample": 51520, "end_sample": 60160},
    ])
    return d


# --- 1. detector replay ---------------------------------------------------------

def test_the_detector_reports_frame_quantized_bursts_relative_to_the_tracked_floor_and_drops_quiet_or_short_or_sub_warmup_audio():
    # one clean word after a silent warmup: exactly one burst, frame edges
    samples = array("h", silence(2 * SR) + sine(8000) + silence(SR))
    bursts, floor = audio_candidates(samples, 8.0, 0.15)
    check("clean word -> one frame-quantized burst",
          len(bursts) == 1 and bursts[0].start_sample == 30720
          and bursts[0].end_sample == 40960)
    check("warmup primer leaves the first word audible (starts before 2 s)",
          bursts[0].start_sample < 2 * SR)
    check("floor tracked while replaying (digital-zero silence fixture)",
          floor is not None and floor < -200)

    # Floor-relative gate: with a -40.8 dBFS bed the +8 dB threshold sits
    # near -32.8 dBFS, so a -69 dBFS tone stays invisible and a -23 dBFS
    # tone is a burst. Segment lengths are frame-aligned (2560) and the
    # bed tail keeps the p20 window floor on the bed itself; a silence
    # tail would drag it.
    quiet = sine(7680, amp=20.0)      # ~ -69 dBFS RMS
    loud = sine(7680, amp=3000.0)     # ~ -23 dBFS RMS
    samples = array("h", bed(33280) + quiet + loud + bed(33280))
    bursts, floor = audio_candidates(samples, 8.0, 0.15)
    check("bed raises the floor (≈ -40.8 dBFS)",
          floor is not None and -42.0 < floor < -40.0)
    check("tone under floor+snr is NOT a burst; loud tone is",
          len(bursts) == 1 and bursts[0].start_sample == 40960)

    # warmup: a short session seeds the floor only — nothing is reportable
    bursts, _ = audio_candidates(array("h", sine(1000)), 8.0, 0.15)
    check("sub-warmup session: no bursts", bursts == [])

    # EOF tail: audio ending mid-burst still closes and reports
    bursts, _ = audio_candidates(array("h", silence(2 * SR) + sine(8000)),
                                 8.0, 0.15)
    check("held burst closes at EOF via the silence tail",
          len(bursts) == 1 and bursts[0].end_sample == 40960)

    # min-dur override
    samples = array("h", silence(2 * SR) + sine(8000) + silence(SR))
    kept = audio_candidates(samples, 8.0, 0.15)[0]
    dropped = audio_candidates(samples, 8.0, 0.7)[0]
    check("--min-dur drops a 0.64 s burst at 0.7, keeps it at 0.15",
          len(kept) == 1 and dropped == [])


# --- 2. classify ------------------------------------------------------------------

def test_classify_marks_bursts_covered_only_for_nearby_vad_edges_and_late_onset_only_past_300_ms():
    bursts = [LoudBurst(10000, 13200, -12.0),    # onset inside margin, early
              LoudBurst(50000, 56000, -20.0),    # covered by vad_offset only
              LoudBurst(100000, 106400, -10.0),  # no edges near
              LoudBurst(200000, 206400, -30.0)]  # onset exactly 300 ms late
    events = [{"ev": "vad_onset", "sample": 12800},
              {"ev": "vad_offset", "sample": 57000},
              {"ev": "vad_onset", "sample": 204800}]
    rows = classify(bursts, events)
    check("onset in margin -> COVERED",
          rows[0].classification == "COVERED"
          and not rows[0].late_onset)
    check("nearest_onset_ms signed vs burst start",
          approx(rows[0].nearest_onset_ms, 175.0))
    check("vad_offset alone covers",
          rows[1].classification == "COVERED")
    check("no edge in margin -> CANDIDATE",
          rows[2].classification == "CANDIDATE")
    check("exactly 300 ms onset is NOT late (>300 required)",
          rows[3].classification == "COVERED"
          and not rows[3].late_onset)
    rows_late = classify(
        [LoudBurst(200000, 206400, -30.0)],
        [{"ev": "vad_onset", "sample": 200000 + 4801}])
    check("onset 300 ms + 1 sample late -> late_onset",
          rows_late[0].late_onset and rows_late[0].classification == "COVERED")
    check("no onsets at all -> nearest None",
          classify(bursts, [])[0].nearest_onset_ms is None)
    rows_int = classify(
        [LoudBurst(40000, 50000, -12.0), LoudBurst(300000, 310000, -12.0)],
        [{"ev": "vad_onset", "sample": 20000},
         {"ev": "vad_offset", "sample": 70000},
         {"ev": "vad_onset", "sample": 250000}])
    check("burst wholly inside closed onset-offset interval -> COVERED",
          rows_int[0].classification == "COVERED")
    check("burst after an unclosed onset stays CANDIDATE (session tail)",
          rows_int[1].classification == "CANDIDATE")


# --- 3. end-to-end on the fabricated session --------------------------------------

def test_analyzing_a_crash_terminated_session_yields_right_totals_verdicts_and_a_candidates_first_table():
    tmp = Path(tempfile.mkdtemp())
    d = make_session_a(tmp)
    sess, rep = analyze(d)
    check("chunk frames summed (wave + placeholder chunk)",
          sess.frames == 112000 + 24000)
    check("chunk count", len(sess.chunk_names) == 2
          and not sess.bad_chunk_names)
    check("malformed event line counted, not fatal",
          sess.malformed_event_lines == 1 and len(sess.events) == 5)
    t = rep.totals
    check("totals", (t.frames, t.chunks, t.bursts, t.covered,
                     t.candidates, t.late_onsets, t.malformed_event_lines)
          == (136000, 2, 4, 2, 2, 1, 1))
    check("report notes name the production detector model",
          any("EnergyRescuer" in n and "latch OFF" in n for n in rep.notes))
    by_start = {r.start_sample: r for r in rep.rows}
    check("frame-quantized burst starts from the production detector",
          set(by_start) == {30720, 71680, 97280, 120320})
    r1, r2 = by_start.get(30720), by_start.get(71680)
    r3, r4 = by_start.get(97280), by_start.get(120320)
    check("burst with onset -> COVERED, onset_ms +160",
          r1 is not None and r1.classification == "COVERED"
          and r1.end_sample == 40960
          and approx(r1.nearest_onset_ms, 160.0))
    check("bare burst -> CANDIDATE with slice coords",
          r2 is not None and r2.classification == "CANDIDATE"
          and r2.end_sample == 79360 and approx(r2.dur_s, 0.48)
          and approx(r2.nearest_onset_ms, 2120.0))  # 105600 nearer than 33280
    check("onset 520 ms after burst start -> COVERED + late_onset",
          r3 is not None and r3.classification == "COVERED"
          and r3.late_onset and approx(r3.nearest_onset_ms, 520.0))
    check("cross-chunk burst: placeholder chunk's burst at global coords",
          r4 is not None and r4.classification == "CANDIDATE"
          and r4.end_sample == 130560
          and approx(r4.start_s, 120320 / SR)
          and approx(r4.nearest_onset_ms, -920.0))
    check("digital-silence fixture floor reported (well under -200)",
          all(r.floor_db < -200 for r in (r1, r2, r3, r4) if r is not None))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print_report(rep)
    out = buf.getvalue()
    check("report header carries totals", "frames=136000" in out
          and "bursts=4" in out
          and "late_onsets=1" in out and "malformed_event_lines=1" in out)
    check("report columns include sample offsets",
          "start_sample" in out and "end_sample" in out)
    cols = [line.split() for line in out.splitlines()]
    cols = [c for c in cols if c and c[0] in ("CANDIDATE", "COVERED")]
    check("printed rows sorted candidates-first",
          [c[0] for c in cols]
          == ["CANDIDATE", "CANDIDATE", "COVERED", "COVERED"])
    check("within class sorted dur desc (ties keep sample order)",
          [int(c[7]) for c in cols] == [120320, 71680, 30720, 97280])
    check("late-onset row carries the late marker",
          cols[3][1] == "late" and cols[0][1] == "-"
          and cols[3][7] == "97280")
    return d, sess


# --- 4. crash tolerance -----------------------------------------------------------

def test_the_session_reader_survives_placeholder_stale_odd_and_unparseable_chunk_files_and_tolerates_missing_events():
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
    sess = read_session(d)
    check("placeholder chunk yields its samples", sess.frames == 1000)
    twin = tmp / "twin.wav"
    write_wav_wave(twin, payload)
    twin_samples = _read_wav_samples(twin)
    check("manual placeholder read == wave read of same audio",
          twin_samples is not None
          and list(sess.samples) == list(twin_samples))
    stale = tmp / "session-C"
    stale.mkdir()
    write_wav_placeholder(stale / "chunk-000.wav", payload,
                          data_size=1_000_000)  # declared > actual
    check("stale declared size clamped to actual payload",
          read_session(stale).frames == 1000)
    tiny = tmp / "trunc.bin"
    tiny.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt "
                     + (16).to_bytes(4, "little")
                     + b"\x10\x00\x00\x00\x01\x00\x01\x00"
                     + b"\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00"
                     + b"data" + (1_000_000).to_bytes(4, "little")
                     + b"\x00\x01\x02")
    tiny_samples = _read_wav_samples(tiny)
    check("odd trailing byte tolerated, truncated sample dropped",
          tiny_samples is not None and list(tiny_samples) == [256])

    # missing chunk index -> estimated chunk-length of silence padding
    gapd = tmp / "session-gap"
    gapd.mkdir()
    write_wav_wave(gapd / "chunk-000.wav", silence(320))
    write_wav_wave(gapd / "chunk-002.wav", sine(320))
    sess_g = read_session(gapd)
    check("missing chunk index padded with chunk-length silence",
          sess_g.frames == 960 and len(sess_g.chunk_names) == 2)

    # unparseable chunk file: counted as bad, skipped, no crash
    badd = tmp / "session-bad"
    badd.mkdir()
    (badd / "chunk-000.wav").write_bytes(b"garbage, no data chunk here")
    sess_b = read_session(badd)
    check("unparseable chunk skipped not fatal",
          sess_b.frames == 0 and sess_b.bad_chunk_names
          == ["chunk-000.wav"])

    # dir without events.jsonl at all
    noe = tmp / "session-noevents"
    noe.mkdir()
    write_wav_wave(noe / "chunk-000.wav", silence(640))
    sess_n = read_session(noe)
    check("missing events.jsonl tolerated",
          sess_n.events == [] and sess_n.malformed_event_lines == 0)

    # short session (below warmup): fine, boring, no bursts + warmup note
    _, rep = analyze(tmp / "session-B")
    check("sub-warmup dir yields zero reportable bursts",
          rep.totals.bursts == 0)
    check("warmup limit stated in the notes",
          any("warmup" in n for n in rep.notes))
    check("read_session raises FileNotFoundError on missing dir",
          _raises(read_session, tmp / "nope"))


def _raises(fn, *a) -> bool:
    try:
        fn(*a)
        return False
    except FileNotFoundError:
        return True


# --- 5. CSV + exit codes + -m -------------------------------------------------------

def test_the_csv_flag_writes_a_header_and_one_classified_row_per_burst(session_a_dir: Path):
    tmp = Path(tempfile.mkdtemp())
    csvp = tmp / "bursts.csv"
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = main([str(session_a_dir), "--csv", str(csvp)])
    check("main exit 0 with --csv", rc == 0)
    lines = csvp.read_text().splitlines()
    check("--csv header",
          lines[0] == "classification,start_sample,end_sample,floor_db")
    check("--csv one row per classified burst", len(lines) - 1 == 4)
    check("--csv rows carry verdicts and global sample coords",
          lines[1].split(",")[0] in ("CANDIDATE", "COVERED")
          and any(line.split(",")[1] == "120320" for line in lines[1:]))


def test_the_cli_exits_2_on_a_missing_session_dir_and_on_a_bogus_flag(session_a_dir: Path):
    tmp = Path(tempfile.mkdtemp())
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        rc = main([str(tmp / "definitely-not-here")])
    check("missing session dir exits 2", rc == 2)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            main(["--bogus-flag", str(session_a_dir)])
        code = 0
    except SystemExit as e:
        code = e.code
    check("bad flag exits 2", code == 2)


def test_the_module_invocation_prints_the_ranked_table_without_transcript_text(session_a_dir: Path):
    tmp = Path(tempfile.mkdtemp())
    root = Path(__file__).resolve().parents[1]
    envp = dict(os.environ, PYTHONPATH=str(root / "src"))
    r = subprocess.run([sys.executable, "-m", "voicectl.missed_speech_audit",
                        str(session_a_dir)],
                       capture_output=True, text=True, env=envp,
                       cwd=str(tmp))
    check("python -m voicectl.missed_speech_audit exits 0", r.returncode == 0)
    check("-m stdout carries the ranked table",
          "candidates=2" in r.stdout and "120320" in r.stdout
          and "late" in r.stdout)
    check("transcript-shaped values never printed by CLI",
          "text" not in r.stdout.lower())


print()
for test in (test_the_detector_reports_frame_quantized_bursts_relative_to_the_tracked_floor_and_drops_quiet_or_short_or_sub_warmup_audio,
             test_classify_marks_bursts_covered_only_for_nearby_vad_edges_and_late_onset_only_past_300_ms,
             test_the_session_reader_survives_placeholder_stale_odd_and_unparseable_chunk_files_and_tolerates_missing_events):
    print(f"--- {test.__name__}")
    test()
print("--- test_analyzing_a_crash_terminated_session_yields_right_totals_verdicts_and_a_candidates_first_table")
d_a, _ = test_analyzing_a_crash_terminated_session_yields_right_totals_verdicts_and_a_candidates_first_table()
for test in (test_the_csv_flag_writes_a_header_and_one_classified_row_per_burst,
             test_the_cli_exits_2_on_a_missing_session_dir_and_on_a_bogus_flag,
             test_the_module_invocation_prints_the_ranked_table_without_transcript_text):
    print(f"--- {test.__name__}")
    test(d_a)

print()
summary()
