#!/usr/bin/env python
"""The debug capture writer: files, rotation, event contract, run log.

Run: python tests/test_debuglog.py (synthetic PCM, tmp dirs; every
assertion checks bytes that landed on disk).
"""

from __future__ import annotations

import array
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, UTC
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linux_voice_access.debuglog as dbg
from linux_voice_access import events
from linux_voice_access.debuglog import CHUNK_SAMPLES, DebugLog, EVENTS, resolve_root
from linux_voice_access.stt.engines import SAMPLE_RATE


def raises(fn, *a, **kw) -> bool:
    try:
        fn(*a, **kw)
    except ValueError:
        return True
    return False


def err_msg(fn, *a, **kw) -> str:
    try:
        fn(*a, **kw)
    except ValueError as e:
        return str(e)
    return ""


def no_raise(fn, *a, **kw) -> bool:
    try:
        fn(*a, **kw)
    except ValueError:
        return False
    return True


# --- helpers ---------------------------------------------------------------


def sine_bytes(n_samples: int, freq: float = 440.0, amp: int = 12000) -> bytes:
    """A synthetic s16le "speech" burst: n_samples of a sine at freq."""
    return array.array(
        "h",
        (int(amp * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n_samples)),
    ).tobytes()


def wav_info(path: Path) -> tuple:
    """(channels, sampwidth, rate, comptype, nframes) via the stdlib reader."""
    with wave.open(str(path), "rb") as w:
        return (
            w.getnchannels(),
            w.getsampwidth(),
            w.getframerate(),
            w.getcomptype(),
            w.getnframes(),
        )


def wav_pcm(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes())


def raw_pcm(path: Path) -> bytes:
    """The tolerant reader the contract demands of every consumer: locate the
    'data' chunk-id and take the payload to EOF, ignoring what the size fields
    claim. A truncated final sample is dropped by the caller's // 2."""
    blob = path.read_bytes()
    i = blob.find(b"data")
    return b"" if i < 0 else blob[i + 8 :]


def header_sizes(path: Path) -> tuple[int, bytes, int]:
    """(RIFF chunk size, data chunk-id, data chunk size) straight from bytes."""
    blob = path.read_bytes()
    return (struct.unpack("<I", blob[4:8])[0], blob[36:40], struct.unpack("<I", blob[40:44])[0])


def read_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in event_lines(path)]


def event_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def new_log(root: Path, chunk_samples: int | None = None) -> DebugLog:
    """Enabled log; chunk_samples injects the rotation boundary — the public
    chunk_s is whole seconds, so tests set the documented instance seam
    _chunk_samples instead."""
    dlog = DebugLog(root=root, enabled=True)
    if chunk_samples is not None:
        dlog._chunk_samples = chunk_samples
    return dlog


# --- 1. disabled is a total no-op ------------------------------------------


def test_a_disabled_debug_log_writes_nothing_through_a_full_session_lifecycle():
    parent = Path(tempfile.mkdtemp())
    root = parent / "captures"
    dlog = DebugLog(root=root, enabled=False)
    sid = dlog.open_session("toggle", True, {"end_silence_long_s": 1.5})
    dlog.frame(sine_bytes(80))
    dlog.frame(sine_bytes(80))
    name = dlog.segment_file("g1", sine_bytes(160))
    dlog.event("vad_onset", sid=sid, g="g1", sample=80)
    dlog.event("recorder_eof", sid=sid, frames=2, zero_frames=True)
    dlog.close_session()
    assert sid == "", "disabled: open_session returns an empty sid"
    assert name == "", "disabled: segment_file returns no filename"
    assert not root.exists(), "disabled: a full lifecycle creates no directory"
    assert [p.name for p in parent.iterdir()] == [], (
        "disabled: nothing written next to the root either"
    )
    assert (dlog.frames, dlog.samples_written, dlog.segments) == (0, 0, 0), (
        "disabled: counters stay zero"
    )
    assert dlog.sid is None and dlog.dir is None, "disabled: sid/dir stay None"
    assert raises(dlog.event, "bogus"), "disabled: still rejects a contract-violating event name"


# --- 2. the directory appears only at open_session -------------------------


def test_the_capture_directory_appears_only_at_open_session_with_a_placeholder_chunk_header():
    root = Path(tempfile.mkdtemp()) / "captures"
    dlog = new_log(root)
    dlog.frame(sine_bytes(80))
    dlog.segment_file("g1", sine_bytes(80))
    assert not root.exists(), "enabled: frame()/segment_file() before open create nothing"
    dlog.open_session("toggle", True, {"a": 1})
    d = dlog.dir
    assert root.is_dir() and d is not None and d.is_dir(), (
        "enabled: open_session creates the root and the session dir"
    )
    assert d is not None and re.fullmatch(r"session-\d{8}T\d{6}(-\d+)?", d.name) is not None, (
        "session dir is named session-YYYYMMDDTHHMMSS"
    )
    assert dlog.sid == "s1", "sid is s1 for the first session of a run"
    assert sorted(p.name for p in d.iterdir()) == ["chunk-000.wav", "events.jsonl"], (
        "open_session opens chunk-000 and events.jsonl"
    )
    assert (d / "chunk-000.wav").stat().st_size == 44 and header_sizes(d / "chunk-000.wav") == (
        0xFFFFFFFF,
        b"data",
        0xFFFFFFFF,
    ), "chunk-000 starts as a 44-byte placeholder header"
    dlog.close_session()


# --- 3. resolve_root -------------------------------------------------------


def test_resolve_root_defaults_to_the_repo_debug_captures_dir_and_follows_the_env_override_without_creating_anything():
    tmp = Path(tempfile.mkdtemp())
    saved = os.environ.pop("LINUX_VOICE_ACCESS_DEBUG_DIR", None)
    try:
        r = resolve_root()
        assert (
            r.name == "debug-captures"
            and (r.parent / "src" / "linux_voice_access" / "debuglog.py").is_file()
        ), "default root is <repo>/debug-captures"
        assert (r.parent / "src").is_dir(), (
            "default root is the sibling of src/, not one level higher"
        )
        # resolve_root creates nothing even when a real capture already
        # lives in the default root.
        existed = r.exists()
        resolve_root()
        assert r.exists() == existed, "resolve_root creates nothing"
        os.environ["LINUX_VOICE_ACCESS_DEBUG_DIR"] = str(tmp / "cap" / "deeper")
        assert resolve_root() == tmp / "cap" / "deeper", (
            "$LINUX_VOICE_ACCESS_DEBUG_DIR overrides the default"
        )
        assert not (tmp / "cap").exists(), "the override is not created by resolving"
        os.environ["LINUX_VOICE_ACCESS_DEBUG_DIR"] = "~/linux-voice-access-dbg-probe"
        assert resolve_root() == Path.home() / "linux-voice-access-dbg-probe", (
            "~ in $LINUX_VOICE_ACCESS_DEBUG_DIR expands"
        )
        os.environ["LINUX_VOICE_ACCESS_DEBUG_DIR"] = str(tmp / "cap")
        dlog = DebugLog(enabled=True)  # root=None -> the env value
        dlog.open_session("toggle", False, {})
        assert dlog.dir is not None and dlog.dir.parent == tmp / "cap", (
            "DebugLog(root=None) captures under $LINUX_VOICE_ACCESS_DEBUG_DIR"
        )
        assert (dlog.dir / "chunk-000.wav").is_file() and (dlog.dir / "events.jsonl").is_file(), (
            "capture files land under the env root"
        )
        dlog.close_session()
    finally:
        os.environ.pop("LINUX_VOICE_ACCESS_DEBUG_DIR", None)
        if saved is not None:
            os.environ["LINUX_VOICE_ACCESS_DEBUG_DIR"] = saved


# --- 4. chunk rotation -----------------------------------------------------


def test_the_frame_stream_rotates_at_the_chunk_boundary_without_splitting_a_frame_and_stays_byte_exact():
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root, chunk_samples=240)
    dlog.open_session("toggle", True, {})
    d = dlog.dir
    fed = b""
    for k in range(5):  # 5 x 80 samples = 400 -> 240 + 160
        f = sine_bytes(80, freq=300.0 + 100.0 * k)
        dlog.frame(f)
        fed += f
    assert (dlog.samples_written, dlog.frames) == (400, 5), "counters track the stream"
    assert sorted(p.name for p in d.iterdir()) == [
        "chunk-000.wav",
        "chunk-001.wav",
        "events.jsonl",
    ], "rotation happened without waiting for close_session"
    assert wav_info(d / "chunk-000.wav")[4] == 240, (
        "chunk-000 is already patched at rotation (readable mid-session)"
    )
    dlog.close_session()
    c0, c1 = d / "chunk-000.wav", d / "chunk-001.wav"
    assert wav_info(c0)[4] == 240, "chunk-000 holds exactly the boundary samples"
    assert wav_info(c1)[4] == 160, "chunk-001 holds the remainder"
    assert sorted(p.name for p in d.iterdir() if p.name.startswith("chunk")) == [
        "chunk-000.wav",
        "chunk-001.wav",
    ], "no empty trailing chunk is written"
    assert wav_info(c0)[:4] == (1, 2, SAMPLE_RATE, "NONE") and wav_info(c1)[:4] == (
        1,
        2,
        SAMPLE_RATE,
        "NONE",
    ), "both chunks are 16 kHz mono s16le PCM"
    assert (wav_info(c0)[4] + wav_info(c1)[4]) / SAMPLE_RATE == 400 / SAMPLE_RATE, (
        "total duration equals the frames fed"
    )
    assert wav_pcm(c0) + wav_pcm(c1) == fed, (
        "the concatenated payload is byte-identical to what was fed"
    )
    riff, cid, data = header_sizes(c0)
    assert cid == b"data" and data == 480 and riff == 36 + 480, (
        "closed chunk carries real RIFF/data sizes"
    )

    dlog2 = new_log(root, chunk_samples=240)
    dlog2.open_session("toggle", True, {})
    d2 = dlog2.dir
    for _ in range(3):  # exactly one chunk
        dlog2.frame(sine_bytes(80, freq=500.0))
    dlog2.close_session()
    assert (
        sorted(p.name for p in d2.iterdir()) == ["chunk-000.wav", "events.jsonl"]
        and wav_info(d2 / "chunk-000.wav")[4] == 240
    ), "a frame that exactly fills a chunk rotates only on the next frame"

    dlog3 = new_log(root, chunk_samples=200)
    dlog3.open_session("toggle", True, {})
    d3 = dlog3.dir
    three = b""
    for k in range(3):  # 3 x 80 against a 200 boundary -> 160 + 80, never split
        f = sine_bytes(80, freq=600.0 + 100.0 * k)
        dlog3.frame(f)
        three += f
    dlog3.close_session()
    assert (
        wav_info(d3 / "chunk-000.wav")[4] == 160
        and wav_info(d3 / "chunk-001.wav")[4] == 80
        and wav_pcm(d3 / "chunk-000.wav") == three[:320]
    ), "a frame is never split across chunks (chunk-000 stops short)"
    assert wav_pcm(d3 / "chunk-000.wav") + wav_pcm(d3 / "chunk-001.wav") == three, (
        "the chunked stream is still byte-exact and in order"
    )
    dlog4 = new_log(root)
    dlog4.open_session("toggle", True, {})
    d4 = dlog4.dir
    assert raises(dlog4.frame, b"\x00\x01\x02"), (
        "an odd-length frame raises instead of desyncing the sample grid"
    )
    dlog4.frame(sine_bytes(80, freq=700.0))
    dlog4.close_session()
    assert wav_info(d4 / "chunk-000.wav")[4] == 80, "the rejected odd frame left the stream intact"
    assert CHUNK_SAMPLES == 300 * SAMPLE_RATE, (
        "CHUNK_SAMPLES is the documented default (300 s at 16 kHz)"
    )


# --- 5. crash simulation: an abandoned chunk --------------------------------


def test_a_chunk_left_open_by_a_crash_keeps_placeholder_sizes_yet_holds_its_whole_payload_for_a_tolerant_reader():
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root, chunk_samples=10_000)
    dlog.open_session("toggle", True, {})
    d = dlog.dir
    fed = b""
    for k in range(3):
        f = sine_bytes(80, freq=350.0 + 50.0 * k)
        dlog.frame(f)
        fed += f
    chunk = d / "chunk-000.wav"
    # No close_session(): the process is gone with the chunk still open.
    riff, cid, data = header_sizes(chunk)
    assert riff == 0xFFFFFFFF and data == 0xFFFFFFFF and cid == b"data", (
        "abandoned chunk keeps the placeholder sizes (0xFFFFFFFF)"
    )
    assert raw_pcm(chunk) == fed and len(raw_pcm(chunk)) // 2 == 240, (
        "abandoned chunk still holds its whole PCM payload for a tolerant reader"
    )

    other = Path(tempfile.mkdtemp())
    seg = DebugLog(root=other, enabled=True)
    seg.open_session("toggle", True, {})
    sd = seg.dir
    name = seg.segment_file("g9", fed)
    seg.close_session()
    torn = sd / "torn.wav"
    torn.write_bytes((sd / name).read_bytes() + b"\x00")
    torn_pcm = raw_pcm(torn)
    assert len(torn_pcm) % 2 == 1 and len(torn_pcm) // 2 == 240 and torn_pcm[: len(fed)] == fed, (
        "a truncated final sample is tolerated (read len // 2 samples)"
    )


# --- 6. segment_file -------------------------------------------------------


def test_a_written_segment_file_round_trips_its_bytes_immediately_under_the_contract_name():
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root)
    dlog.open_session("toggle", True, {})
    d = dlog.dir
    pcm = sine_bytes(320, freq=800.0)
    name = dlog.segment_file("g3", pcm)
    assert name == "seg-g3.wav", "segment_file returns the contract filename"
    assert (
        wav_info(d / name)[:4] == (1, 2, SAMPLE_RATE, "NONE")
        and wav_info(d / name)[4] == 320
        and wav_pcm(d / name) == pcm
    ), "seg file parses with wave and matches the engine input"
    assert header_sizes(d / name)[1:] == (b"data", 640) and header_sizes(d / name)[0] == 36 + 640, (
        "seg file is written whole (sizes correct immediately)"
    )
    assert dlog.segments == 1, "segment count tracked"
    one = dlog.segment_file("g4", sine_bytes(1, freq=1000.0))
    assert (
        one == "seg-g4.wav"
        and wav_info(d / one)[4] == 1
        and wav_pcm(d / one) == sine_bytes(1, freq=1000.0)
    ), "a single-sample engine input still round-trips"
    assert sorted(p.name for p in d.iterdir()) == [
        "chunk-000.wav",
        "events.jsonl",
        "seg-g3.wav",
        "seg-g4.wav",
    ], "segment files share the session dir with the chunks"
    dlog.close_session()


# --- 7. events.jsonl -------------------------------------------------------


def test_events_jsonl_carries_one_contract_line_per_call_from_session_open_through_session_close():
    events.drain()  # publishes queued by earlier tests are dispatched before this session opens
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root, chunk_samples=240)
    cfg = {"end_silence_long_s": 1.5, "engine": "parakeet", "path": Path("/offload")}
    sid = dlog.open_session("toggle", True, cfg)
    cfg["end_silence_long_s"] = 99.0  # the caller mutates its own dict afterwards
    for k in range(5):
        dlog.frame(sine_bytes(80, freq=300.0 + 100.0 * k))
        dlog.event("vad_onset", sid=sid, g="g1", sample=dlog.samples_written)
        if dlog.samples_written == 240:
            dlog.event("vad_offset", sid=sid, g="g1", sample=240, emitted=True, why="end_silence")
    start = dlog.samples_written
    seg_pcm = sine_bytes(320, freq=900.0)
    fname = dlog.segment_file("g3", seg_pcm)
    dlog.event(
        "segment_emit",
        sid=sid,
        g="g3",
        start_sample=start,
        end_sample=start + len(seg_pcm) // 2,
        pad_applied=1600,
        file=fname,
    )
    dlog.event("transcribe", sid=sid, g="g3", ms=412, chars=18, text="open the browser")
    dlog.event("deliver", sid=sid, g="g3", route="paste")
    dlog.event(
        "deliver",
        sid=sid,
        g="g4",
        route="command",
        cmd="page down",
        action="key",
        target="Page_Down",
        app="firefox",
    )
    dlog.event("recorder_eof", sid=sid, frames=5, zero_frames=False)
    dlog.event("worker_died", sid=sid, error="RuntimeError: boom")
    dlog.close_session()

    d = next(p for p in root.iterdir() if p.is_dir())
    ev_path = d / "events.jsonl"
    lines, evs = event_lines(ev_path), read_events(ev_path)
    assert (
        len(lines) == len(evs) == 14
        and ev_path.read_text().endswith("\n")
        and "\n\n" not in ev_path.read_text()
    ), "one JSON line per event call, newline-terminated"
    assert all(set(e) >= {"ts", "ev"} and e["ev"] in EVENTS for e in evs), (
        "every line carries ts + ev and a name inside the contract"
    )
    assert all(set(e) - {"ts", "ev"} <= set(EVENTS[e["ev"]]) for e in evs), (
        "every field name is inside its event's contract"
    )
    assert all(
        e["ts"].endswith("Z") and datetime.fromisoformat(e["ts"]).tzinfo == UTC for e in evs
    ), "ts parses as UTC ISO-8601 with milliseconds"
    first = evs[0]
    assert (
        first["ev"] == "session_open"
        and first["sid"] == sid
        and first["mode"] == "toggle"
        and first["live"] is True
        and first["cfg"]["engine"] == "parakeet"
    ), "session_open is the first line with sid/mode/live/cfg"
    assert first["cfg"]["end_silence_long_s"] == 1.5, "cfg snapshot is a copy taken at open"
    assert first["cfg"]["path"] == "/offload", "a Path in cfg is written as text, not fatal"
    assert [e["sample"] for e in evs if e["ev"] == "vad_onset"] == [80, 160, 240, 320, 400], (
        "vad_onset sample positions equal the frames fed"
    )
    off = next(e for e in evs if e["ev"] == "vad_offset")
    assert off["sample"] == 240 and off["emitted"] is True and off["why"] == "end_silence", (
        "vad_offset carries the detector's own sample and why"
    )
    seg_ev = next(e for e in evs if e["ev"] == "segment_emit")
    assert (
        seg_ev["start_sample"] == 400 == dlog.samples_written
        and seg_ev["end_sample"] - seg_ev["start_sample"] == 320
        and seg_ev["pad_applied"] == 1600
        and seg_ev["file"] == "seg-g3.wav"
        and (d / seg_ev["file"]).is_file()
    ), "segment_emit window matches the samples handed over"
    pastes = [e for e in evs if e["ev"] == "deliver"]
    assert set(pastes[0]) == {"ts", "ev", "sid", "g", "route"} and pastes[0]["route"] == "paste", (
        "unused deliver fields are omitted"
    )
    assert set(pastes[1]) == {"ts", "ev", "sid", "g", "route", "cmd", "action", "target", "app"}, (
        "a full deliver line keeps its fields"
    )
    assert (
        next(e for e in evs if e["ev"] == "transcribe")["text"] == "open the browser"
        and sum(1 for e in evs if "text" in e) == 1
    ), "transcribe is the only place text lands"
    last = evs[-1]
    assert (
        last["ev"] == "session_close"
        and set(last) == {"ts", "ev", "sid", "frames", "segments"}
        and last["frames"] == 5
        and last["segments"] == 1
        and last["sid"] == sid
    ), "session_close is the last line with frames/segments"
    assert dlog.samples_written == 400 and dlog.frames == 5, (
        "the final sample position is the total samples fed"
    )


# --- 8. contract enforcement -----------------------------------------------


def test_an_unknown_event_or_field_name_raises_value_error_naming_the_offender_while_every_contracted_name_is_accepted():
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root)
    dlog.open_session("toggle", True, {})
    assert raises(dlog.event, "bogus"), "event('bogus') raises ValueError"
    assert raises(dlog.event, "vad_onset", sid="s1", g="g1", sample=1, seconds=0.5), (
        "an unknown field on a known event raises ValueError"
    )
    assert "seconds" in err_msg(dlog.event, "vad_onset", sid="s1", g="g1", sample=1, seconds=0.5), (
        "the ValueError names the offending field"
    )
    assert raises(dlog.event, "vad_onsetts"), "a misspelled contract name raises"
    assert all(
        no_raise(dlog.event, ev, **dict.fromkeys(fields, 1)) for ev, fields in EVENTS.items()
    ), "every contract name and field is accepted"
    dlog.close_session()


# --- 9. close, reset, reopen, same-second dirs ------------------------------


def test_close_writes_session_close_silences_later_calls_and_reopening_starts_a_fresh_numbered_directory():
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root, chunk_samples=1000)
    dlog.open_session("toggle", True, {})
    d = dlog.dir
    for k in range(2):
        dlog.frame(sine_bytes(80, freq=400.0 + k))
    lines_before = len(event_lines(d / "events.jsonl"))
    dlog.close_session()
    assert dlog.sid is None and dlog.dir is None, "close resets sid/dir"
    assert (dlog.frames, dlog.samples_written) == (2, 160), (
        "close keeps the last session's counts readable"
    )
    closed_files = sorted(p.name for p in d.iterdir())
    closed_lines = len(event_lines(d / "events.jsonl"))
    assert closed_lines == lines_before + 1, "close_session wrote session_close"
    assert dlog.segment_file("g1", sine_bytes(80)) == "", (
        "frame()/event()/segment_file() after close return quietly"
    )
    dlog.frame(sine_bytes(80))
    dlog.event("vad_onset", sid="s1", g="g1", sample=999)
    assert (
        sorted(p.name for p in d.iterdir()) == closed_files
        and len(event_lines(d / "events.jsonl")) == closed_lines
    ), "calls after close_session write nothing"
    dlog.close_session()
    assert dlog.sid is None and dlog.dir is None, "close_session is idempotent"

    frozen = type(
        "FrozenDT",
        (datetime,),
        {
            "now": classmethod(
                lambda cls, tz=None: datetime(2026, 11, 23, 12, 0, 0, 123456, tzinfo=UTC)
            )
        },
    )
    real = dbg.datetime
    dbg.datetime = frozen
    try:  # three more sessions inside one clock second
        for i in range(2, 5):
            dlog.open_session("toggle", True, {})
            dlog.frame(sine_bytes(32))
            assert dlog.sid == f"s{i}" and dlog.samples_written == 32, (
                f"session {i} reopens with a fresh sid and sample counter"
            )
            dlog.close_session()
    finally:
        dbg.datetime = real
    names = sorted(p.name for p in root.iterdir())
    assert len(names) == 4, "two open_session calls create two dirs"
    stamps = [n for n in names if n.startswith("session-20261123T120000")]
    assert stamps == [
        "session-20261123T120000",
        "session-20261123T120000-2",
        "session-20261123T120000-3",
    ], "same-second sessions get the -N suffix"
    assert all(
        (root / n / "chunk-000.wav").is_file() and (root / n / "events.jsonl").is_file()
        for n in names
    ), "each session dir holds its own chunk and events"
    assert wav_info(root / stamps[-1] / "chunk-000.wav")[4] == 32, (
        "a reopened session restarts at chunk-000 with its own samples"
    )


# --- 9. the atspi event and the extra capture file ---------------------


def test_write_text_lands_a_dump_file_only_inside_an_open_session_and_the_atspi_event_names_it():
    """Named activation records one event line plus one node-dump file per
    command. The file writer behaves exactly like `event()`: sessionless or
    disabled means dropped, never raised, never a stray file."""
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root)
    sid = dlog.open_session("toggle", True, {})
    dlog.context = {"sid": sid, "g": 3}
    assert (
        dlog.write_text("atspi-s1-g3.jsonl", '{"kind": "atspi-dump"}\n') == "atspi-s1-g3.jsonl"
        and (dlog.dir / "atspi-s1-g3.jsonl").is_file()
    ), "write_text in an open session writes beside events.jsonl"
    assert (dlog.dir / "atspi-s1-g3.jsonl").read_text() == '{"kind": "atspi-dump"}\n', (
        "and returns what it stored for the event's file field"
    )
    dlog.event(
        "atspi_trace",
        app="konsole",
        query="new tab",
        verdict="FIRED",
        nodes=41,
        walked=612,
        ms=28,
        truncated=False,
        file="atspi-s1-g3.jsonl",
        detail="New Tab (push button @ frame:Konsole/tool bar)",
        sid=sid,
        g=3,
    )
    dlog.close_session()
    d = next(p for p in root.iterdir() if p.is_dir())
    ev = [e for e in read_events(d / "events.jsonl") if e["ev"] == "atspi_trace"]
    assert len(ev) == 1 and {
        "app",
        "query",
        "verdict",
        "nodes",
        "walked",
        "ms",
        "truncated",
        "file",
        "detail",
    } <= set(ev[0]), "the atspi event lands with its contract fields"
    assert ev[0]["sid"] == sid and ev[0]["g"] == 3, (
        "the producer stamps sid/g onto the row, as publish-time fills do"
    )
    assert "candidate" in err_msg(dlog.event, "atspi_trace", app="konsole", candidate="konsole"), (
        "an unknown atspi field is refused at the call site"
    )

    assert dlog.write_text("atspi-s9-g9.jsonl", "{}\n") is None and not any(
        p.name.startswith("atspi-") for p in root.iterdir()
    ), "write_text with no session open returns None and writes nothing"
    assert dbg.DebugLog(root=root, enabled=False).write_text(
        "atspi-s1-g1.jsonl", "{}\n"
    ) is None and not any(p.name.startswith("atspi-") for p in root.iterdir()), (
        "so does a disabled log, without touching the filesystem"
    )
    orphan_free = (
        not (root / "orphan-events.jsonl").exists()
        or "atspi_trace" not in (root / "orphan-events.jsonl").read_text()
    )
    assert orphan_free, "a sessionless atspi event is dropped like any stale one"


def test_a_bus_line_omits_unset_fields_and_publish_context_stamps_sid_and_g():
    """A kind published through the daemon's wrapper pattern — publish(evt,
    context) — lands tagged with the segment being delivered, and the
    fields the call left unset must be absent, not written as null. Readers
    decide between two flows on those two rules: the paste-gate cells match
    the ARMED confirm row to the dictation by its `g`, and a
    disambiguation oracle asks whether the deliver row carries an `error`
    key at all."""
    events.drain()  # publishes queued by earlier tests dispatch first
    root = Path(tempfile.mkdtemp())
    dlog = new_log(root)
    sid = dlog.open_session("inject", True, {})
    segment = {"sid": sid, "g": "i2"}
    events.publish(
        events.Confirm(
            outcome=events.ConfirmOutcome.ARMED,
            kind=events.ConfirmKind.PASTE,
            label="paste",
            app="com.example.app",
            chars=24,
        ),
        segment,
    )
    events.publish(
        events.Deliver(
            route=events.DeliveryRoute.COMMAND,
            cmd="hide numbers",
            action="atspi",
            target="hide_numbers",
            app="org.mozilla.firefox",
        ),
        segment,
    )
    events.drain()  # the pump has dispatched both writes
    dlog.close_session()
    session_dir = next(path for path in root.iterdir() if path.is_dir())
    rows = read_events(session_dir / "events.jsonl")
    confirm_row = next(row for row in rows if row["ev"] == "confirm")
    deliver_row = next(row for row in rows if row["ev"] == "deliver")
    assert confirm_row["sid"] == sid and confirm_row["g"] == "i2", (
        "the ARMED row carries the segment context of the dictation that armed it"
    )
    assert deliver_row["sid"] == sid and deliver_row["g"] == "i2", "the deliver row does too"
    assert "error" not in confirm_row and "error" not in deliver_row, (
        "an unset error is absent, not a null key"
    )
    assert not {"overview", "reason", "arg", "paste_text"} & set(deliver_row), (
        "every unset deliver field is omitted like the direct event() leg"
    )
    assert confirm_row["outcome"] == "ARMED" and confirm_row["chars"] == 24, (
        "the set fields ride unchanged"
    )


def test_the_run_log_tees_every_stderr_writer_into_the_capture_root_while_the_original_sink_keeps_receiving():
    """The run log tees fd 2 — this process's prints, raw fd writes, and a
    child process's stderr — into the capture root while the original sink
    keeps receiving every byte. The test parks fd 2 in a scratch file first
    so the tee's pass-through copy is inspectable."""
    root = Path(tempfile.mkdtemp())
    with (root / "sink.txt").open("wb") as sink:
        saved = os.dup(2)
        saved_stderr = sys.stderr
        sys.stderr.flush()
        os.dup2(sink.fileno(), 2)
        # Point sys.stderr at fd 2 itself so a `print(..., file=sys.stderr)`
        # follows the dup2'd fd and reaches the tee; pytest's capture otherwise
        # keeps sys.stderr on its own buffer, detached from fd 2.
        # SIM115 stays: this file object IS sys.stderr for the whole block,
        # closed in the finally below, so no `with` scope can own it here.
        sys.stderr = open(2, "w", closefd=False, buffering=1)  # noqa: SIM115
        try:
            dlog = DebugLog(root=root, enabled=True)
            path = dlog.start_run_log()
            assert path is not None and path.name.startswith("run-") and path.suffix == ".log", (
                "start_run_log returns a run-<stamp>.log path"
            )
            print("daemon-line-one", file=sys.stderr)
            sys.stderr.flush()  # pytest's capture makes stderr block-buffered
            os.write(2, b"raw-fd2-line\n")
            subprocess.run(
                [sys.executable, "-c", "import sys; print('child-stderr-line', file=sys.stderr)"],
                check=True,
            )
            dlog.stop_run_log()
            logged = path.read_text() if path is not None else ""
            assert "daemon-line-one" in logged, "the run log holds the daemon's own stderr line"
            assert "raw-fd2-line" in logged, "the run log holds a raw fd-2 write"
            assert "child-stderr-line" in logged, "the run log holds the child process's stderr"
            print("after-stop-line", file=sys.stderr)
            sys.stderr.flush()
        finally:
            sys.stderr.close()  # fdopen(closefd=False): fd 2 itself stays open
            sys.stderr = saved_stderr
            os.dup2(saved, 2)
            os.close(saved)
    sink_txt = (root / "sink.txt").read_text()
    assert "daemon-line-one" in sink_txt, "the original sink still received the daemon line"
    assert "child-stderr-line" in sink_txt, "the original sink still received the child line"
    assert "after-stop-line" in sink_txt and "after-stop-line" not in logged, (
        "after stop_run_log, stderr bypasses the run log"
    )
    assert DebugLog(root=root, enabled=False).start_run_log() is None, (
        "a disabled log never starts a run log"
    )
    d2 = DebugLog(root=root, enabled=True)
    first = d2.start_run_log()
    second = d2.start_run_log()
    assert first is not None and second is None, (
        "a second start_run_log is a no-op (one tee per run)"
    )
    d2.stop_run_log()
