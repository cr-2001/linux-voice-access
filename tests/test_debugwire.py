#!/usr/bin/env python3
"""Daemon wiring of the debug capture: the seams around the event writer.

Run: python tests/test_debugwire.py (fakes and tmp dirs; no X, mic, network).
"""

import array
import json
import math
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon
from linux_voice_access import session as session_mod
from linux_voice_access.daemon import DebugLog, debug_config, make_deliver
from linux_voice_access.session import LiveSession
from linux_voice_access.missed_speech_audit import analyze
from linux_voice_access.grammar import load_map
from linux_voice_access.stt.engines import SAMPLE_RATE

from _support import FakeRec, FakeVad, wait_until

# ----------------------------------------------------------- synthetic audio


def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    n = int(dur_s * SAMPLE_RATE)
    a = array.array("h", [0]) * n
    for i in range(n):
        a[i] = int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
    return a.tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(int(dur_s * SAMPLE_RATE) * 2)


class StubEngine:
    def __init__(self, texts) -> None:
        self._texts = iter(texts)
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        _sr, samples = source
        self.sizes.append(len(samples))
        return next(self._texts, "")


def make_session(
    tmp: Path, frames, texts, end_n: int = 4800, paste=None, dbg_enabled: bool = False
):
    dbg = DebugLog(root=tmp / "captures", enabled=dbg_enabled, chunk_s=300)
    rec, vad, eng = FakeRec(frames), FakeVad(end_n), StubEngine(texts)
    pastes, emitted, logs = [], [], []
    sess = LiveSession(
        engine=eng,
        paste=paste if paste is not None else pastes.append,
        emit=emitted.append,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
        dbg=dbg,
        engine_snapshot={"engine": "stub", "threads": 4},
    )
    return sess, {
        "rec": rec,
        "vad": vad,
        "eng": eng,
        "dbg": dbg,
        "pastes": pastes,
        "emitted": emitted,
        "logs": logs,
    }


def session_dirs(tmp: Path) -> list[Path]:
    root = tmp / "captures"
    return sorted(p for p in root.iterdir()) if root.is_dir() else []


def read_events(d: Path) -> list[dict]:
    return [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines()]


def ev_names(events: list[dict]) -> list[str]:
    return [e["ev"] for e in events]


# --------------------------------------------------- 1. off = zero change


def test_with_debug_disabled_pasting_still_works_and_no_capture_directory_is_ever_created():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sess, p = make_session(tmp, [burst(0.4, 300), silence(0.35)], ["one"], dbg_enabled=False)
        sess.press()
        ok = wait_until(lambda: bool(p["pastes"]))
        sess.release()
        assert ok and p["pastes"] == ["one "], "off: paste still lands"
        assert not (tmp / "captures").exists(), "off: NO capture root is ever created"
        sess2, _p2 = make_session(tmp, [burst(0.4, 300), silence(0.35)], ["x"], dbg_enabled=False)
        sess2.press()
        sess2.teardown()
        assert not (tmp / "captures").exists(), "off: teardown creates nothing either"


# ------------------------------------------- 2. live session with debug on


def test_with_debug_enabled_a_live_session_writes_one_event_stream_and_a_continuous_wav_holding_every_frame():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frames = [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)]
        sess, p = make_session(tmp, frames, ["one", "two"], dbg_enabled=True)
        sess.press()
        wait_until(lambda: len(p["pastes"]) == 2)
        sess.release()
        dirs = session_dirs(tmp)
        assert len(dirs) == 1 and dirs[0].name.startswith("session-"), "on: one session dir"
        evs = read_events(dirs[0])
        names = ev_names(evs)
        assert names[0] == "session_open" and names[-1] == "session_close", (
            "on: session_open first, session_close last"
        )
        open_ev = evs[0]
        assert (
            open_ev["live"] is True
            and open_ev["mode"] == "toggle"
            and open_ev["cfg"]["engine"] == "stub"
        ), "on: session_open carries the config snapshot"
        assert {e["sid"] for e in evs if "sid" in e} == {open_ev["sid"]}, (
            "on: sid consistent across the events that carry one"
        )
        assert [e["text"] for e in evs if e["ev"] == "transcribe"] == ["one", "two"], (
            "on: transcribe events match the two segments"
        )
        assert all(
            isinstance(e["ms"], int) and e["chars"] == len(e["text"])
            for e in evs
            if e["ev"] == "transcribe"
        ), "on: transcribe reports latency and length"
        eof = [e for e in evs if e["ev"] == "recorder_eof"]
        assert len(eof) == 1 and eof[0]["frames"] >= 4 and eof[0]["zero_frames"] is False, (
            "on: recorder_eof reports the frame count"
        )
        assert not any(e["ev"] == "dead_input" for e in evs), (
            "on: a session with real audio writes NO dead_input"
        )
        close_ev = next(e for e in evs if e["ev"] == "session_close")
        assert close_ev["frames"] >= 4 and close_ev["segments"] == 0, (
            "on: session_close counts frames and segments"
        )
        assert not {"vad_onset", "vad_offset", "segment_emit"} & set(names), (
            "on: test-double VAD -> NO position events (skipped, not faked)"
        )
        assert list(dirs[0].glob("chunk-*.wav")) == [dirs[0] / "chunk-000.wav"], (
            "on: close patched the chunk into a parseable WAV"
        )
        import wave

        with wave.open(str(dirs[0] / "chunk-000.wav"), "rb") as fh:
            n = fh.getnframes()
            data = fh.readframes(n)
        fed = sum(len(f) for f in frames) // 2
        assert n == fed and data[:4096] == frames[0][:4096], (
            "on: continuous WAV holds every frame fed, incl. the silences"
        )


# -------------------------------------- 3. missed audio -> CANDIDATE (fake)


def test_a_session_that_heard_nothing_writes_exactly_one_dead_input_event_naming_the_device():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        orig = session_mod.read_default_capture_source_name
        session_mod.read_default_capture_source_name = lambda: "Dead Mic"
        try:
            sess, p = make_session(tmp, [silence(0.05)] * 32, [], dbg_enabled=True)
            sess.press()
            wait_until(lambda: not p["rec"]._q)
            sess.release()
            evs = read_events(session_dirs(tmp)[0])
            di = [e for e in evs if e["ev"] == "dead_input"]
            assert len(di) == 1, "on: dead session writes exactly one dead_input event"
            assert (
                di
                and di[0]["samples"] == int(32 * 0.05 * SAMPLE_RATE)
                and di[0]["peak"] == 0
                and di[0]["duration_s"] == 1.6
                and di[0]["device"] == "Dead Mic"
            ), "on: dead_input carries samples, peak, duration, device"
            assert di and {di[0]["sid"]} == {e["sid"] for e in evs if "sid" in e}, (
                "on: the event's sid matches the session's other events"
            )
        finally:
            session_mod.read_default_capture_source_name = orig


def test_a_burst_the_test_double_vad_missed_still_surfaces_as_a_candidate_when_the_saved_session_is_analyzed():
    """A test-double VAD emits segments without bounds, so the second burst
    goes unnoticed; the continuous tee plus the analyzer still surface the
    loud window as CANDIDATE."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # frame-grid lengths (160 ms) and 2.08 s of leading silence: the
        # production detector warms its noise-floor window for 2 s and
        # quantizes burst edges to its 160 ms frames
        frames = [silence(2.08), burst(0.32, 300), silence(0.32), burst(0.32, 700), silence(0.32)]
        sess, p = make_session(tmp, frames, ["one"], dbg_enabled=True)
        sess.press()
        wait_until(lambda: bool(p["pastes"]))
        sess.release()
        d = session_dirs(tmp)[0]
        _, rep = analyze(d)
        assert rep.totals.frames == sum(len(f) for f in frames) // 2, (
            "missed: analyzer saw the whole session"
        )
        assert rep.totals.bursts == 2, "missed: loud bursts become exactly two detector bursts"
        assert rep.totals.candidates == 2 and rep.totals.covered == 0, (
            "missed: with no VAD events AT ALL both bursts are candidates"
        )
        row = sorted(rep.rows, key=lambda r: r.start_sample)[1]
        want = (len(frames[0]) + len(frames[1]) + len(frames[2])) // 2
        assert abs(row.start_sample - want) < int(0.06 * SAMPLE_RATE), (
            f"missed: candidate lands on the second burst "
            f"(frame grid): got {row.start_sample} want {want} "
            f"starts={[r.start_sample for r in sorted(rep.rows, key=lambda r: r.start_sample)]}"
        )


# --------------------------- 4. real StreamVad (skip cleanly without stack)


def real_stack():
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        print("SKIP real-stack checks: sherpa_onnx not importable here")
        return None
    from linux_voice_access.stt.engines import models_dir

    model = models_dir() / "models/silero_vad.onnx"
    wav = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus" / "u01.wav"
    if not model.is_file() or not wav.is_file():
        print("SKIP real-stack checks: silero model or tests/audio/corpus missing")
        return None
    import wave

    with wave.open(str(wav), "rb") as h:
        return h.readframes(h.getnframes())


def test_the_real_stream_vad_writes_bracketed_position_events_and_a_segment_wav_that_is_a_byte_exact_slice_of_the_continuous_wav():
    u1 = real_stack()
    if u1 is None:
        pytest.skip("real-stack checks need sherpa_onnx + model + corpus")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frame_n = int(0.16 * SAMPLE_RATE) * 2
        frames = [u1[i : i + frame_n] for i in range(0, len(u1), frame_n)]
        gap = bytes(int(2.0 * SAMPLE_RATE) * 2)
        frames += [gap[i : i + frame_n] for i in range(0, len(gap), frame_n)]
        dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
        vad_holder = {}

        def make_vad():
            from linux_voice_access.vad import StreamVad

            v = StreamVad(end_silence_long_s=1.5)
            vad_holder["v"] = v
            return v

        eng = StubEngine(["alpha"])
        pastes = []
        sess = LiveSession(
            engine=eng,
            paste=pastes.append,
            emit=lambda t: None,
            recorder=lambda: FakeRec(frames),
            stream_vad=make_vad,
            dbg=dbg,
            engine_snapshot={"engine": "stub"},
        )
        sess.press()
        landed = wait_until(lambda: bool(pastes), timeout=30.0)
        sess.release()
        assert landed and pastes == ["alpha "], "real: one paste while session open"
        d = session_dirs(tmp)[0]
        evs = read_events(d)
        onsets = [e for e in evs if e["ev"] == "vad_onset"]
        offsets = [e for e in evs if e["ev"] == "vad_offset"]
        emits = [e for e in evs if e["ev"] == "segment_emit"]
        assert len(onsets) == len(offsets) == len(emits) == 1, (
            "real: one onset/offset/emit trio for the one utterance"
        )
        if len(emits) != 1:
            return
        on, off, em = onsets[0], offsets[0], emits[0]
        # The preroll ring (default preroll_s=1.0) starts the emit window
        # up to a second before the detected onset by design. The window
        # must still bracket the transitions: tail pad 0.16 s, head
        # tolerance preroll + pad. See tests/test_preroll.py for
        # preroll=0 equality.
        assert (
            em["start_sample"] <= on["sample"] <= off["sample"] <= em["end_sample"]
            and on["sample"] - em["start_sample"] <= int(1.16 * SAMPLE_RATE)
            and em["end_sample"] - off["sample"] <= int(0.16 * SAMPLE_RATE)
        ), "real: padded emit window brackets the raw transitions"
        assert em["pad_applied"] == int(0.15 * SAMPLE_RATE), "real: pad applied to the engine slice"
        import wave

        with wave.open(str(d / em["file"]), "rb") as fh:
            seg_bytes = fh.readframes(fh.getnframes())
        with wave.open(str(d / "chunk-000.wav"), "rb") as fh:
            cont = fh.readframes(fh.getnframes())
        sl = cont[em["start_sample"] * 2 : em["end_sample"] * 2]
        assert sl == seg_bytes and (em["end_sample"] - em["start_sample"]) == len(seg_bytes) // 2, (
            "real: segment file == byte-exact slice of the continuous file"
        )
        assert len(cont) // 2 > em["end_sample"], (
            "real: continuous file is LONGER than the emitted audio "
            "(the silence around it — and anything missed — is on disk)"
        )
        _, rep = analyze(d)
        assert rep.totals.covered >= 1, "real: analyzer covers the spoken utterance"
        # Speech bounds, not the preroll-padded emit window, define covered
        # audio: what the VAD bracketed never surfaces as a candidate;
        # intra-segment re-opening is interval coverage in classify.
        cand = [
            r
            for r in rep.rows
            if r.classification == "CANDIDATE"
            and r.start_sample < off["sample"]
            and r.end_sample > on["sample"]
        ]
        assert not cand, (
            f"real: no candidate overlaps the detected speech "
            f"(cand={[(r.start_sample, r.end_sample) for r in cand]} "
            f"on={on['sample']} off={off['sample']})"
        )


# ------------------------------------------------- 5. deliver event routing


def test_deliver_records_one_routed_event_per_utterance_naming_route_target_and_error():
    import io
    import contextlib

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cmap_toml = tmp / "cmds.toml"
        cmap_toml.write_text(
            'version = 1\n\n[[command]]\nsay = "page down"\naction = "keys"\ntarget = "Next"\n'
        )
        # empty paste map for route=paste (no X here: paste_text is patched)
        empty_toml = tmp / "empty.toml"
        empty_toml.write_text("version = 1\n")
        import subprocess

        (tmp / "SHA256SUMS").write_text(  # bless like the host workflow
            subprocess.run(
                ["sha256sum", "cmds.toml", "empty.toml"], cwd=tmp, capture_output=True, text=True
            ).stdout
        )
        dbg = DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
        sid = dbg.open_session("toggle", True, {})
        dbg.context = {"sid": sid, "g": "g1"}

        real_paste = daemon.paste_text
        real_fwc = daemon.focused_window_class
        real_run = daemon.executors.run
        try:
            daemon.paste_text = lambda *a, **kw: None
            deliver = make_deliver(load_map(empty_toml), 1, "ctrl+v", {}, dbg)
            with contextlib.redirect_stderr(io.StringIO()):
                deliver("some prose")
            daemon.focused_window_class = lambda: "konsole"
            daemon.executors.run = lambda cmd, app, **kw: None
            deliver2 = make_deliver(load_map(cmap_toml), 1, "ctrl+v", {}, dbg)
            with contextlib.redirect_stderr(io.StringIO()):
                deliver2("page down")

            def boom(cmd, app, **kw):
                raise RuntimeError("xdotool says no")

            daemon.executors.run = boom
            with contextlib.redirect_stderr(io.StringIO()):
                deliver2("page down")
        finally:
            daemon.paste_text = real_paste
            daemon.focused_window_class = real_fwc
            daemon.executors.run = real_run
            dbg.context = {}
            dbg.close_session()
        evs = read_events(session_dirs(tmp)[0])
        dvs = [e for e in evs if e["ev"] == "deliver"]
        assert len(dvs) == 3, "deliver: three routed utterances logged"
        if len(dvs) != 3:
            return
        assert dvs[0]["route"] == "paste" and "cmd" not in dvs[0], (
            "deliver: paste route recorded, unset fields omitted"
        )
        assert (
            dvs[1]["route"] == "command"
            and dvs[1]["cmd"] == "page down"
            and dvs[1]["target"]
            and dvs[1]["app"] == "konsole"
            and "error" not in dvs[1]
        ), "deliver: command route records cmd/action/target/app, no error key on success"
        assert dvs[2]["route"] == "command" and "RuntimeError" in dvs[2]["error"], (
            "deliver: failed command keeps the error text"
        )
        assert all(e["sid"] == sid and e["g"] == "g1" for e in dvs), (
            "deliver: sid/g context merged from the worker"
        )
        # disabled logger: event names still validated (typo dies anywhere)
        off = DebugLog(enabled=False)
        try:
            off.event("deliver", route="paste", not_a_contract_field=1)
            raise AssertionError("deliver: field validation active even when disabled")
        except ValueError:
            assert True, "deliver: field validation active even when disabled"


# ------------------------------------------------------- 6. worker_died


def test_a_dying_paste_worker_logs_a_worker_died_event_and_release_still_completes_cleanly(
    monkeypatch: pytest.MonkeyPatch,
):
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # The daemon re-raises after logging worker_died (the traceback in
        # stderr is the production design), so the death would escape into
        # the default thread excepthook and pytest would blame whichever
        # test is running then. Catch it here - this test owns the death -
        # and assert on it below.
        thread_deaths: list[BaseException] = []
        monkeypatch.setattr(
            threading, "excepthook", lambda args: thread_deaths.append(args.exc_value)
        )

        def raiser(text: str) -> None:
            raise ValueError("executor exploded")  # not a paste-failure class

        sess, p = make_session(
            tmp, [burst(0.4, 300), silence(0.35)], ["one"], paste=raiser, dbg_enabled=True
        )
        sess.press()
        # The worker thread dies on the ValueError; the drain must still
        # finish and release must not hang past DRAIN_TIMEOUT_S.
        sess.release()
        assert True, "died: release completed despite worker death"
        # The death reaches the default excepthook of the worker lane thread.
        assert wait_until(lambda: len(thread_deaths) == 1, 5.0), (
            "died: the worker death reached the thread excepthook"
        )
        assert [repr(e) for e in thread_deaths] == ["ValueError('executor exploded')"], (
            "died: the worker death reached the thread excepthook exactly once"
        )
        assert p["logs"] == [], (
            "died: the uncaught class produced no count-only stderr line "
            "(it is not a paste failure — the thread simply died)"
        )
        d = session_dirs(tmp)[0]
        evs = read_events(d)
        names = ev_names(evs)
        assert (
            "worker_died" in names
            and "ValueError" in next(e for e in evs if e["ev"] == "worker_died")["error"]
        ), "died: worker_died event logged with the exception repr"
        assert names.index("transcribe") < names.index("worker_died"), (
            "died: transcribe happened before the death"
        )
        assert names[-1] == "session_close", "died: session still closed cleanly"


# -------------------------------------------------------- 7. config wiring


def test_debug_config_reads_enabled_and_chunk_s_and_rejects_a_zero_chunk_s_at_startup():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        good = tmp / "a.toml"
        good.write_text("[debug]\nenabled = true\nchunk_s = 60\n")
        assert debug_config(good) == (True, 60), "cfg: enabled + chunk_s read"
        bad = tmp / "b.toml"
        bad.write_text("[debug]\nchunk_s = 0\n")
        try:
            debug_config(bad)
            raise AssertionError("cfg: chunk_s 0 rejected at startup")
        except ValueError:
            assert True, "cfg: chunk_s 0 rejected at startup"
        none = tmp / "c.toml"
        none.write_text("[segmentation]\nvad_threshold = 0.3\n")
        assert debug_config(none) == (False, 300), "cfg: absent [debug] table = off, default 300"
        empty = tmp / "empty.toml"
        empty.write_text("", encoding="utf-8")
        assert debug_config(empty) == (False, 300), "cfg: empty config = off"
        try:
            debug_config(tmp / "nope.toml")
            raise AssertionError("cfg: missing explicit file raises FileNotFoundError")
        except FileNotFoundError:
            assert True, "cfg: missing explicit file raises FileNotFoundError"
        import subprocess

        r = subprocess.run(
            [sys.executable, "-m", "linux_voice_access.daemon", "--help"],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).resolve().parents[1]),
            env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"},
        )
        assert r.returncode == 0 and "--debug" in r.stdout, "cfg: --debug is a real daemon flag"
