#!/usr/bin/env python


from __future__ import annotations

import array
import contextlib
import io
import math
import sys
import tempfile
import threading
import time
import types
import wave
from pathlib import Path

import numpy as np
import pytest
from reactivex import operators as op

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon as daemon_mod
from linux_voice_access import events
from linux_voice_access.capture import FRAME_S, Recorder, _drain_wav_header
from linux_voice_access.daemon import (
    denoise_config,
    make_command_gate,
    print_startup_diagnostics,
)
from linux_voice_access import session as session_mod
from linux_voice_access.session import LiveSession
from linux_voice_access.debuglog import DebugLog
from linux_voice_access.denoise import DenoiseStage
from linux_voice_access.segmentation import segmentation_vad_threshold
from linux_voice_access.stt.engines import (
    ENGINES,
    SAMPLE_RATE,
    decode_pcm_int16_to_float,
    encode_float_to_pcm_int16,
)
from linux_voice_access.vad import PAD_S, WINDOW, StreamVad, Vad

from _support import FakeRec, FakeVad, wait_until


def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    n = int(dur_s * SAMPLE_RATE)
    return array.array(
        "h", (int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n))
    ).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


def chunked(data: bytes, n: int) -> list[bytes]:
    return [data[i : i + n] for i in range(0, len(data), n)]


class StubEngine:
    def __init__(self, texts, gate=None, entered=None) -> None:
        self._texts = iter(texts)
        self._gate = gate
        self._entered = entered
        self.rates: list[int] = []
        self.sizes: list[int] = []  # sample counts only — counts, never bytes

    def transcribe(self, source) -> str:
        sr, samples = source
        self.rates.append(sr)
        self.sizes.append(len(samples))
        assert isinstance(samples, list) and all(isinstance(x, float) for x in samples)
        if self._entered is not None:
            self._entered.set()
        if self._gate is not None:
            self._gate.wait(10)
        return next(self._texts, "")


_open_subs: list = []


def record_capture_states(sink: list[str]) -> None:
    if events.mic_arm_state_changed.value.state != "idle":
        events.publish(events.MicArmStateChanged(state="idle"))
        events.drain()  # the seed must dispatch before the recorder skips its replay
    _open_subs.append(
        events.mic_arm_state_changed.pipe(op.skip(1)).subscribe(
            on_next=lambda evt: sink.append(evt.state)
        )
    )


@pytest.fixture(autouse=True)
def _dispose_bus_subs():
    yield
    while _open_subs:
        _open_subs.pop().dispose()


def make_session(frames, texts, end_n: int = 4800, paste=None, gate=None, entered=None):
    rec, vad, eng = FakeRec(frames), FakeVad(end_n), StubEngine(texts, gate, entered)
    states, pastes, emitted, logs = [], [], [], []
    sess = LiveSession(
        engine=eng,
        paste=paste if paste is not None else pastes.append,
        emit=emitted.append,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    return sess, {
        "rec": rec,
        "vad": vad,
        "eng": eng,
        "states": states,
        "pastes": pastes,
        "emitted": emitted,
        "logs": logs,
    }


def test_live_pastes_without_release_in_order():
    sess, p = make_session(
        [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)], ["one", "two"]
    )
    sess.press()
    events.drain()  # the pump has dispatched everything press published
    assert p["states"][0] == "rec", "press -> first state rec"
    assert p["vad"].resets == 1, "press resets the stream vad"
    ok = wait_until(lambda: len(p["pastes"]) == 2)
    assert ok, "segments paste WITHOUT release, after the end silence"
    assert p["pastes"] == ["one ", "two "], "trailing space joins utterances"
    events.drain()
    assert p["states"][-1] == "rec", "state stays rec while live"
    sess.release()
    events.drain()
    assert p["states"][-1] == "idle", "release ends at idle"
    assert p["eng"].rates == [SAMPLE_RATE, SAMPLE_RATE], "engine saw 16 kHz samples"
    assert p["vad"].closes == 1, "vad closed on release"


def test_think_starts_at_speech_onset_not_at_delivery():
    gate = threading.Event()
    entered = threading.Event()
    sess, parts = make_session(
        [burst(0.6, 300), silence(0.35)], ["one"], gate=gate, entered=entered
    )
    try:
        sess.press()
        onset = wait_until(lambda: "think" in parts["states"])
        assert onset, "panel goes blue when the detector opens the utterance"
        reached = wait_until(entered.is_set)
        assert reached, "the worker reached transcribe"
        events.drain()
        assert parts["states"].count("think") >= 2, "onset claim plus worker re-assert"
        assert parts["states"][-1] == "think", "blue held while the segment is in the engine"
        assert not parts["pastes"], "...and the utterance was still unheard when blue began"
        gate.set()
        settled = wait_until(lambda: len(parts["pastes"]) == 1)
        events.drain()
        assert settled and parts["states"][-1] == "rec", "delivered -> red again"
        sess.release()
        events.drain()
        assert parts["states"][-1] == "idle", "release still ends at idle"
    finally:
        gate.set()
        sess.teardown()


def test_think_state_flashes_per_segment_and_never_sticks():
    sess, parts = make_session([burst(0.4, 300), silence(0.35)], ["one"])
    try:
        sess.press()
        settled = wait_until(lambda: len(parts["pastes"]) == 1)
        assert settled, "segment pasted"
        events.drain()
        assert "think" in parts["states"], "worker claims think while transcribing"
        first = parts["states"].index("think")
        assert parts["states"][:first] == ["rec"], "think only starts on a live session"
        assert parts["states"][-1] == "rec", "an open session is red again once delivered"
        sess.release()
        events.drain()
        assert parts["states"][-1] == "idle", "release still ends at idle"
    finally:
        sess.teardown()


def test_transcribe_raise_restores_red_never_stuck_on_blue():
    class RaisingEngine:
        def transcribe(self, source) -> str:
            raise RuntimeError("engine died")

    recorder, vad = FakeRec([burst(0.4, 300), silence(0.35)]), FakeVad(4800)
    states, logs = [], []
    sess = LiveSession(
        engine=RaisingEngine(),
        paste=lambda _text: None,
        emit=lambda _text: None,
        recorder=lambda: recorder,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    try:
        sess.press()
        claimed = wait_until(lambda: "think" in states)
        assert claimed, "worker claimed think before transcribing"
        settled = wait_until(
            lambda: states[-1] == "rec" and any("live transcribe failed" in line for line in logs)
        )
        assert settled, "a raising engine still puts the panel back to red"
        sess.release()
        events.drain()
        assert states[-1] == "idle", "...and release still ends at idle"
    finally:
        sess.teardown()


def test_release_flushes_mid_utterance_tail():
    sess, p = make_session([burst(0.4, 300)], ["tail"])
    sess.press()
    ok = wait_until(p["rec"].idle)
    assert ok, "frames consumed while the session is open"
    time.sleep(0.1)  # settle: below the end silence nothing may paste
    assert not p["pastes"], "no paste before the end silence closes the segment"
    sess.release()  # synchronous drain: the tail paste must have landed
    assert p["pastes"] == ["tail "], "release flushes a mid-utterance tail, pasted before return"
    assert p["vad"].flushes == 1, "flush ran exactly once"
    assert p["rec"].stopped and p["rec"].stops == 1, "recorder stopped on release"


def test_three_utterances_paste_in_speech_order_and_the_release_tail_lands_last():
    frames = [burst(0.3, 300), silence(0.35)] * 3 + [burst(0.3, 700)]
    sess, p = make_session(frames, ["a", "b", "c", "tail"])
    sess.press()
    assert wait_until(lambda: len(p["pastes"]) == 3) and p["pastes"] == ["a ", "b ", "c "], (
        "three utterances paste in speech order"
    )
    sess.release()
    assert "".join(p["pastes"]) == "a b c tail ", "whole session reads joined, in order"


def session_with_a_failing_paste(text: str = "secret words"):

    def failing_paste(pasted: str) -> None:
        raise RuntimeError("xclip: no DISPLAY")

    return make_session([burst(0.4, 300), silence(0.35)], [text], paste=failing_paste)


def test_an_empty_engine_result_reaches_neither_the_paste_nor_the_emit_sink():
    sess, p = make_session([burst(0.4, 300), silence(0.35)], [""])
    sess.press()
    wait_until(p["rec"].idle)
    time.sleep(0.15)
    sess.release()
    assert not p["pastes"] and not p["emitted"], "empty engine result pastes nothing"


def test_a_failing_paste_falls_back_to_the_emit_sink_with_the_whole_transcript():
    sess, p = session_with_a_failing_paste()
    sess.press()
    ok = wait_until(lambda: bool(p["emitted"]))
    sess.release()
    assert ok and p["emitted"] == ["secret words"], "paste failure falls back to the emit sink"


def test_a_failed_paste_is_logged_as_counts_only():
    sess, p = session_with_a_failing_paste()
    sess.press()
    wait_until(lambda: bool(p["emitted"]))
    sess.release()
    assert any("live paste failed" in s for s in p["logs"]) and any(
        "1 paste failure(s)" in s for s in p["logs"]
    ), "paste failures are logged count-only"


def test_a_failed_paste_leaves_no_transcript_bytes_in_any_log_line():
    sess, p = session_with_a_failing_paste()
    sess.press()
    wait_until(lambda: bool(p["emitted"]))
    sess.release()
    lines = "\n".join(p["logs"])
    assert "secret words" not in lines, "no transcript bytes in any log line"


def test_kill_teardown_discards_everything():
    gate, entered = threading.Event(), threading.Event()
    sess, p = make_session([burst(0.4, 300), silence(0.35)], ["ghost"], gate=gate, entered=entered)
    sess.press()
    reached = wait_until(entered.is_set)  # worker parked inside transcribe()
    assert reached, "worker reached transcribe() before the kill"
    sess.teardown()
    gate.set()  # let the parked transcribe finish — it must not paste now
    gone = wait_until(
        lambda: (
            not [t for t in threading.enumerate() if t.name.startswith("linux-voice-access-live")]
        ),
        10.0,
    )
    assert gone and p["rec"].stopped and not p["pastes"] and not p["emitted"], (
        "kill switch: threads gone, recorder stopped, nothing pasted"
    )
    assert sess._raw_ring is None, "kill switch: the session's rolling raw copy is dropped too"


def test_a_failing_recorder_or_vad_factory_refuses_press_and_the_next_press_works():
    boom = {"fail": True}

    def recorder():
        if boom["fail"]:
            raise RuntimeError("no tmpfs capture dir")
        return FakeRec()

    vad = FakeVad(4800)
    states, logs, pastes = [], [], []
    sess = LiveSession(
        engine=StubEngine([]),
        paste=pastes.append,
        emit=lambda t: None,
        recorder=recorder,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    sess.press()
    events.drain()
    assert any("live capture failed" in s for s in logs) and states[-1] == "idle", (
        "failed press logs once and lands idle"
    )
    sess.release()  # stop with no open session: quiet, stays idle
    events.drain()
    assert states[-1] == "idle", "release after a failed press is a no-op"
    boom["fail"] = False
    sess.press()
    events.drain()
    assert states[-1] == "rec", "session works after a failed press"
    sess.release()
    events.drain()
    assert states[-1] == "idle", "...and ends idle"

    def bad_vad():
        raise ModuleNotFoundError("No module named 'sherpa_onnx'")

    states2, logs2 = [], []
    sess2 = LiveSession(
        engine=StubEngine([]),
        paste=pastes.append,
        emit=lambda t: None,
        recorder=lambda: FakeRec(),
        stream_vad=bad_vad,
        log=logs2.append,
    )
    record_capture_states(states2)
    sess2.press()
    events.drain()
    assert (
        any("live capture failed" in s and "sherpa_onnx" in s for s in logs2)
        and states2[-1] == "idle"
    ), "VAD factory ImportError: press refused, module named, state idle"
    sess2.release()  # no session open: must not raise, stays idle
    events.drain()
    assert states2[-1] == "idle", "release after a VAD-fault press stays idle"

    dead = FakeRec()
    dead.stopped = True  # frame() -> None immediately: closed pipe
    logs3 = []
    sess3 = LiveSession(
        engine=StubEngine([]),
        paste=pastes.append,
        emit=lambda t: None,
        recorder=lambda: dead,
        stream_vad=lambda: FakeVad(4800),
        log=logs3.append,
    )
    sess3.press()
    surfaced = wait_until(lambda: any("0 audio frames" in s for s in logs3))
    sess3.teardown()
    assert surfaced, "recorder dead before the first frame: surfaced in the log"


def wavish(pcm: bytes) -> bytes:
    return (
        b"RIFF"
        + (36 + len(pcm)).to_bytes(4, "little")
        + b"WAVE"
        + b"fmt "
        + (16).to_bytes(4, "little")
        + bytes(16)
        + b"data"
        + len(pcm).to_bytes(4, "little")
        + pcm
    )


def fake_stream_recorder(payload: bytes, frame_n: int) -> Recorder:
    fd, name = tempfile.mkstemp(prefix="vc-live-test-", suffix=".wav")
    with open(fd, "wb") as f:
        f.write(payload)
    rec = object.__new__(Recorder)
    rec.stream_mode, rec._first_frame, rec._odd = True, True, b""
    rec.frame_n, rec.stopped = frame_n, False
    rec._wav = Path(name)
    rec._fh = open(name, "rb")  # noqa: SIM115 - handed to the Recorder, which closes it in stop()
    Path(name).unlink()  # leave nothing behind: the open fd still reads it
    rec._proc = types.SimpleNamespace(poll=lambda: 0)
    return rec


def test_stream_mode_spawns_pw_record_onto_a_temp_wav_that_stop_unlinks():
    from pathlib import Path
    import linux_voice_access.capture as cap

    real_popen = cap.subprocess.Popen
    captured = []
    seen = []

    class FakeProc:
        pid = -1

        def poll(self):
            return None

        def send_signal(self, s):
            pass

        def wait(self, timeout=None):
            return 0

        def communicate(self, *a):
            return b"", b""

        def terminate(self):
            pass

        def kill(self):
            pass

    def fake_popen(argv, **kw):
        captured.append(argv)
        seen.append(Path(argv[-1]).is_file())  # mkstemp created it pre-spawn
        return FakeProc()

    cap.subprocess.Popen = fake_popen
    real_which = cap.shutil.which
    cap.shutil.which = lambda name: (
        "/usr/bin/pw-record" if name == "pw-record" else real_which(name)
    )
    rec = cap.Recorder.stream()
    try:
        rec.start()
    finally:
        cap.subprocess.Popen = real_popen
        cap.shutil.which = real_which
    argv = captured[-1]
    target = Path(argv[-1])
    assert target.name.startswith("vc-live-") and target.suffix == ".wav", (
        "stream spawn target is a temp vc-live-*.wav"
    )
    assert seen[-1], "stream spawn target exists as a regular file at spawn"
    assert argv[0] == "pw-record" and "--rate=16000" in argv and "--channels=1" in argv, (
        "stream spawn pins pw-record + rate + channels"
    )
    rec.stop()
    assert not target.exists(), "stop() unlinks the session wav"


def pcm_payload() -> bytes:
    return bytes((index * 7) % 256 for index in range(3000))


def drained_frames(rec: Recorder) -> list[bytes]:
    frames: list[bytes] = []
    while (frame := rec.next_frame()) is not None:
        frames.append(frame)
    return frames


def test_the_stream_recorder_absorbs_the_wav_header_and_delivers_every_pcm_byte():
    raw = pcm_payload()
    rec = fake_stream_recorder(wavish(raw), 1024)
    got = b"".join(drained_frames(rec))
    assert got == raw, "wav header absorbed, all pcm bytes through"


def test_reaching_the_end_of_the_file_marks_the_stream_recorder_stopped():
    raw = pcm_payload()
    rec = fake_stream_recorder(wavish(raw), 1024)
    drained_frames(rec)
    assert rec.stopped, "EOF marks the stream stopped"


def test_a_raw_stream_without_a_wav_header_passes_through_untouched():
    raw = pcm_payload()
    rec = fake_stream_recorder(raw, 1024)  # no header: raw stream passes through
    assert b"".join(drained_frames(rec)) == raw, "raw stream passes untouched"


def test_an_odd_frame_size_holds_back_the_half_sample_and_keeps_every_frame_even():
    raw = pcm_payload()
    rec = fake_stream_recorder(raw, 999)  # odd frame: samples never split
    sizes = [len(frame) for frame in drained_frames(rec)]
    assert all(size % 2 == 0 for size in sizes) and sum(sizes) == len(raw), (
        "odd reads carry the half sample, frames stay even"
    )


def test_drain_wav_header_returns_nothing_after_a_wav_header():
    assert _drain_wav_header(io.BytesIO(wavish(pcm_payload()))) == b"", (
        "_drain_wav_header returns nothing after a wav header"
    )


def test_drain_wav_header_hands_non_wav_bytes_back_as_data():
    assert _drain_wav_header(io.BytesIO(pcm_payload())) == pcm_payload()[:12], (
        "_drain_wav_header hands non-wav bytes back as data"
    )


def test_a_file_mode_recorder_refuses_next_frame():
    file_mode = object.__new__(Recorder)
    file_mode.stream_mode = False
    try:
        file_mode.next_frame()
        raise AssertionError("file-mode Recorder refuses frame()")
    except RuntimeError:
        assert True, "file-mode Recorder refuses frame()"


def test_stream_start_reaches_the_pw_record_lookup():
    try:
        Recorder.stream().start()
        raise AssertionError("stream start reaches the pw-record lookup")
    except RuntimeError as error:
        assert "pw-record" in str(error), "stream start reaches the pw-record lookup"


def test_a_tmpfs_file_destination_constructs_and_still_reaches_the_pw_record_lookup():
    from linux_voice_access.capture import _filesystem_type

    tmpfs_like = [d for d in ("/dev/shm",) if _filesystem_type(Path(d)) == "tmpfs"]
    if tmpfs_like:  # a tmpfs dest must construct, then fail at pw-record
        rec = Recorder(Path(tmpfs_like[0]) / "linux-voice-access-test-session-0001.wav")
        try:
            rec.start()
            raise AssertionError("file-mode start untouched (pw-record lookup runs)")
        except RuntimeError as error:
            assert "pw-record" in str(error), "file-mode start untouched (pw-record lookup runs)"


def test_file_mode_keeps_its_tmpfs_guard_on_non_tmpfs_dests():
    from linux_voice_access.capture import _filesystem_type

    assert _filesystem_type(Path("/tmp")) == "tmpfs" or _raises_valueerror_on_file_dest(), (
        "file mode keeps its tmpfs guard on non-tmpfs dests"
    )


def _grow_writer(fd, payload: bytes, live: dict) -> None:
    with open(fd, "wb") as f:
        for i in range(0, len(payload), 300):
            f.write(payload[i : i + 300])
            f.flush()
            time.sleep(0.03)
    live["alive"] = False


def test_the_recorder_rereads_the_growing_wav_to_completion_and_marks_eof_when_the_writer_exits():
    raw = bytes((i * 11) % 256 for i in range(2500))
    payload = wavish(raw)
    fd, name = tempfile.mkstemp(prefix="vc-live-test-", suffix=".wav")
    live = {"alive": True}
    writer = threading.Thread(target=_grow_writer, args=(fd, payload, live), daemon=True)
    writer.start()
    rec = object.__new__(Recorder)
    rec.stream_mode, rec._first_frame, rec._odd = True, True, b""
    rec.frame_n, rec.stopped = 512, False
    rec._wav = Path(name)
    rec._fh = open(name, "rb")  # noqa: SIM115 - read across the frame loop below, closed after it
    rec._proc = types.SimpleNamespace(poll=lambda: None if live["alive"] else 0)
    got: list[bytes] = []
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        f = rec.next_frame()
        if f is None:
            break
        got.append(f)
    writer.join(2.0)
    rec._fh.close()
    Path(name).unlink(missing_ok=True)
    assert bool(got) and b"".join(got) == raw, (
        "growing wav: frames complete, in order, header absorbed"
    )
    assert all(len(f) % 2 == 0 and len(f) <= 512 for f in got), (
        "growing wav: frames stay even and frame_n-bounded"
    )
    assert rec.stopped, "growing wav: writer exit marks EOF stopped"


def _raises_valueerror_on_file_dest() -> bool:
    try:
        Recorder(Path("/tmp/linux-voice-access-test.wav"))
    except ValueError:
        return True
    return False


class FakeDetector:
    def __init__(self) -> None:
        self.queue: list[types.SimpleNamespace] = []
        self.total = 0
        self.flushed = 0
        self.resets = 0
        self._armed = True

    def accept_waveform(self, samples) -> None:
        self.total += len(samples)
        if self._armed and self.total >= 24000:
            self._armed = False
            self.queue.append(types.SimpleNamespace(start=8000, samples=[0.0] * 8000))

    def flush(self) -> None:
        self.flushed += 1
        self.queue.append(types.SimpleNamespace(start=self.total - 1000, samples=[0.0] * 1000))

    def reset(self) -> None:
        self.queue.clear()
        self.total = 0
        self._armed = True
        self.resets += 1

    def empty(self) -> bool:
        return not self.queue

    @property
    def front(self):
        return self.queue[0]

    def pop(self) -> None:
        self.queue.pop(0)


def test_stream_vad_padding_matches_trim():
    sv = object.__new__(StreamVad)  # no sherpa here: the _pop math is the subject
    sv._cfg = (0.5, 0.25, 15.0)
    sv.end_silence_short_s = 0.5
    sv.end_silence_long_s = 0.8
    sv.long_after_s = 2.0
    sv._pending = None
    sv._det = FakeDetector()
    sv._built_end = 0.8
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv.preroll_s = 0.0  # preroll OFF here — plain PAD_S slicing must
    sv._preroll_n = 0  # stay byte-identical
    sv._ring_cap = 0
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    raw = bytes((i * 11) % 256 for i in range(60000))  # 30 s of deterministic "pcm"
    segs: list[list[float]] = []
    for frame in chunked(raw, int(FRAME_S * SAMPLE_RATE) * 2):
        segs.extend(sv.feed(frame))
    assert len(segs) == 1, "segment popped exactly once"
    pad = int(PAD_S * SAMPLE_RATE)
    lo, hi = 8000 - pad, min(sv._det.total, 8000 + 8000 + pad)
    assert segs[0] == decode_pcm_int16_to_float(raw[2 * lo : 2 * hi]), (
        "segment audio = [start-PAD, end+PAD] of the raw stream (Vad.trim rule)"
    )
    assert sv._consumed == hi, "consumed raw advanced to the segment end"
    assert len(sv._raw) == len(raw) - 2 * hi, (
        "audio older than the padding horizon dropped"
    )  # minus what no pop has claimed
    tail = sv.flush()
    assert len(tail) > 0 and sv._det.flushed == 1 and sv._consumed == len(raw) // 2, (
        "flush returns the remaining tail"
    )
    raw2 = bytes((i * 13) % 256 for i in range(10000))  # 5 s
    sv._det.queue.append(types.SimpleNamespace(start=sv._consumed + 2000, samples=[0.0] * 1000))
    seg = sv.feed(raw2)
    assert len(seg) == 1 and seg[0] == decode_pcm_int16_to_float(raw2), (
        "post-trim segment still indexes the stream, pad clamped to kept raw"
    )

    sv2 = object.__new__(StreamVad)
    sv2._cfg = (0.5, 0.25, 15.0)
    sv2.end_silence_short_s = 0.5
    sv2.end_silence_long_s = 0.8
    sv2.long_after_s = 2.0
    sv2._pending = None
    sv2._built_end = 0.8
    sv2._det = FakeDetector()
    sv2._det._armed = False  # this check owns the queue: onset < pad
    sv2._det.queue.append(types.SimpleNamespace(start=1000, samples=[0.0] * 4000))
    sv2._raw, sv2._consumed, sv2._part = bytearray(), 0, b""
    sv2.preroll_s, sv2._preroll_n, sv2._ring_cap = 0.0, 0, 0
    sv2._ring, sv2._ring_start, sv2._fed = bytearray(), 0, 0
    head = bytes((i * 5) % 256 for i in range(2560))  # one 80 ms frame
    segs = sv2.feed(head)
    assert len(segs) == 1, "segment with onset < PAD_S is never dropped"
    assert len(segs) == 1 and segs[0] == decode_pcm_int16_to_float(head), (
        "session-start pad clamps to sample 0, never wraps the window"
    )


def real_stack() -> tuple[bytes, bytes]:
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError as e:
        raise AssertionError("sherpa_onnx not importable (re-run scripts/setup_env.sh)") from e
    from linux_voice_access.stt.engines import models_dir

    model = models_dir() / "models/silero_vad.onnx"
    corpus = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus"
    wavs = [corpus / "u01.wav", corpus / "u02.wav"]
    if not model.is_file() or not all(w.is_file() for w in wavs):
        raise AssertionError(
            f"silero model or tests/audio/corpus missing under {models_dir()} "
            "— run scripts/fetch_models.sh"
        )
    import wave

    out = []
    for w in wavs:
        with wave.open(str(w), "rb") as h:
            out.append(h.readframes(h.getnframes()))
    return tuple(out)


def test_real_sherpa_pops_both_corpus_utterances_during_feed_and_flush_returns_the_mid_utterance_tail():
    """Real corpus utterances through the full production stack: both pop
    DURING feed while the session is open (no flush or keypress needed),
    the pop fires ~end_silence after the last word, a shorter
    end_silence closes sooner, the detection brackets the shipped
    trim()-oracle audio within one window, and a mid-utterance cut leaves
    a tail that release drains."""
    import json

    from linux_voice_access.debuglog import DebugLog

    u1, u2 = real_stack()
    sr = SAMPLE_RATE
    frame_n = int(FRAME_S * sr) * 2  # exactly Recorder.next_frame()'s shape
    gap = bytes(int(2.0 * sr) * 2)  # > end_silence: closes utterance 1
    trail = bytes(int(2.5 * sr) * 2)
    end_sil = 1.5

    class EchoEngine:
        def __init__(self) -> None:
            self.sizes: list[int] = []

        def transcribe(self, source) -> str:
            self.sizes.append(len(source[1]))
            return "x"

    def frames_of(data: bytes) -> list[bytes]:
        return [data[i : i + frame_n] for i in range(0, len(data), frame_n)]

    def session(data: bytes, end_long: float, tmp: Path | None = None):
        eng = EchoEngine()
        pastes: list[str] = []
        rec = FakeRec(frames_of(data))
        sess = LiveSession(
            engine=eng,
            paste=pastes.append,
            emit=lambda _state: None,
            end_silence_long_s=end_long,
            recorder=lambda: rec,
            dbg=DebugLog(root=tmp / "captures", enabled=True, chunk_s=300)
            if tmp is not None
            else DebugLog(enabled=False),
        )
        sess.press()
        return sess, eng, pastes, rec

    # Both utterances pop during feed; the debug bus brackets each one at
    # ~end_silence after its last word, at the shipped window.
    stream = u1 + gap + u2 + trail
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        sess, eng, pastes, rec = session(stream, end_sil, tmp)
        assert wait_until(lambda: len(pastes) >= 2, timeout=30.0), (
            "real sherpa: both corpus utterances pop DURING feed (no flush/keypress)"
        )
        assert wait_until(rec.idle, timeout=10.0), (
            "the whole stream was captured before the pops landed: the pop is "
            "the detector's close, not a reader stall"
        )
        assert eng.sizes and all(size >= int(0.5 * sr) for size in eng.sizes[:2])
        sess.release()
        dirs = sorted(entry for entry in (tmp / "captures").iterdir())
        events = [
            json.loads(line)
            for line in (dirs[0] / "events.jsonl").read_text().splitlines()
        ]
        onsets = [e["sample"] for e in events if e["ev"] == "vad_onset"]
        offs = [e["sample"] for e in events if e["ev"] == "vad_offset" and e["emitted"]]
        assert len(onsets) == 2 and len(offs) == 2, "two bracketed utterances on the bus"
        u1_end, u2_end = len(u1) // 2, (len(u1) + len(gap) + len(u2)) // 2
        for off, end in zip(offs, (u1_end, u2_end), strict=True):
            # the bus reports the detected word end; the corpus wavs end
            # with their speech, so the offset sits at the stream position
            # of that wav's end within the detector's window.
            assert abs(off - end) <= int(0.25 * sr), (
                f"real sherpa: offset {off} at the true end {end}"
            )
        ems = [e for e in events if e["ev"] == "segment_emit"]
        assert len(ems) == 2, "two segment emissions on the bus"
        base = Vad()
        corpus = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus"
        offs_abs = (0, (len(u1) + len(gap)) // 2)  # each wav's stream position
        for event, wav_name, wav_bytes, base_off in zip(
            ems, ("u01.wav", "u02.wav"), (u1, u2), offs_abs, strict=True
        ):
            trimmed = base.trim(corpus / wav_name)
            trim_at = base_off + wav_bytes.find(encode_float_to_pcm_int16(trimmed[:WINDOW])) // 2
            assert (
                event["start_sample"] <= trim_at + WINDOW
                and event["end_sample"] >= trim_at + len(trimmed) - WINDOW
            ), (
                f"real sherpa: live segment brackets trim()'s audio within one "
                f"detection window ({wav_name})"
            )

    # A shorter end_silence closes SOONER: with 1.6 s of trailing silence
    # the 0.8 setting has already pasted during the session, while the
    # shipped 1.5 setting holds the same utterance open through only
    # 1.0 s (next leg).
    only_short = u1 + bytes(int(1.6 * sr) * 2)
    sess, eng, pastes, rec = session(only_short, 0.8)
    assert wait_until(lambda: bool(pastes), timeout=10.0), (
        "real sherpa: end_silence 0.8 pops inside 1.6 s of silence where "
        "the shipped 1.5 s still holds the utterance open"
    )
    sess.release()

    # The shipped setting with only 1.0 s of silence: nothing pops
    # during the session, and release drains the still-open tail.
    only_short = u1 + bytes(int(1.0 * sr) * 2)
    sess, eng, pastes, rec = session(only_short, end_sil)
    assert wait_until(rec.idle, timeout=10.0), "every captured frame streamed"
    assert not wait_until(lambda: bool(pastes), timeout=1.0), (
        "real sherpa: no pop before end_silence has passed — fire ~end_silence "
        "after the last word, not sooner"
    )
    sess.release()
    assert len(pastes) == 1 and eng.sizes[-1] >= int(4.5 * sr), (
        "real sherpa: release flush returns the still-open utterance as the tail"
    )

    # Mid-utterance cut: u1 pops during the session, the truncated u2
    # leaves a tail that release pastes (>= 1.3 s of speech).
    cut = u1 + gap + u2[: int(2.5 * sr) * 2]
    sess, eng, pastes, rec = session(cut, end_sil)
    assert wait_until(lambda: len(pastes) == 1, timeout=30.0), (
        "real sherpa: the first utterance pops during the cut stream"
    )
    sess.release()
    assert len(pastes) == 2 and eng.sizes[-1] >= int(1.3 * sr), (
        "real sherpa: flush returns the mid-utterance tail"
    )
    # A fresh session pops again: the daemon reuses one VAD across presses.
    sess, eng, pastes, rec = session(u2 + trail, end_sil)
    assert wait_until(lambda: bool(pastes), timeout=30.0), (
        "real sherpa: a new session pops after the previous ones tore down"
    )
    sess.release()


def test_a_corpus_utterance_pastes_while_the_session_is_still_open_with_the_real_vad():
    u1, _ = real_stack()
    sr = SAMPLE_RATE
    frame_n = int(FRAME_S * sr) * 2
    frames = [u1[i : i + frame_n] for i in range(0, len(u1), frame_n)]
    gap = bytes(int(2.0 * sr) * 2)
    frames += [gap[i : i + frame_n] for i in range(0, len(gap), frame_n)]
    eng = StubEngine(["alpha"])
    states, pastes = [], []
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda t: None,
        recorder=lambda: FakeRec(frames),
        stream_vad=lambda: StreamVad(end_silence_long_s=1.5),
    )
    record_capture_states(states)
    sess.press()
    landed = wait_until(lambda: bool(pastes), timeout=30.0)
    events.drain()
    assert landed and states[-1] == "rec", (
        "pipeline: real VAD segment pastes while the session is open"
    )
    sess.release()
    assert eng.rates == [16000] and len(eng.sizes) == 1 and eng.sizes[0] > int(4.5 * sr), (
        "pipeline: engine got one real 16 kHz segment, not an empty frame"
    )
    assert pastes == ["alpha "], "pipeline: paste carries the joining trailing space"


def test_startup_diagnostics_names_the_running_interpreter_and_every_engines_availability_with_its_fix():
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        print_startup_diagnostics()
    lines = err.getvalue()
    assert f"interpreter {sys.executable}" in lines and f"prefix {sys.prefix}" in lines, (
        "diagnostics name the interpreter and the venv root"
    )
    assert all(f"engine {name}:" in lines for name in ENGINES) and sum(
        1 for ln in lines.splitlines() if "engine " in ln
    ) == len(ENGINES), "one availability line per registered engine"
    parakeet = ENGINES["parakeet"]
    if parakeet.missing_reason() is None:
        real_probe = parakeet.missing_reason
        parakeet.missing_reason = lambda: (
            "python module 'sherpa_onnx' missing — re-run scripts/setup_env.sh"
        )
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                print_startup_diagnostics()
            lines = err.getvalue()
        finally:
            parakeet.missing_reason = real_probe
        assert (
            "engine parakeet: unavailable" in lines
            and "sherpa_onnx" in lines
            and "setup_env.sh" in lines
        ), "missing-sherpa state: parakeet unavailable, fix named"
    else:
        assert "engine parakeet: unavailable" in lines and (
            f"engine parakeet: unavailable ({parakeet.missing_reason()})" in lines
        ), "this venv's parakeet gap is surfaced with its fix"
        assert _vad_import_error_is_runtime_error(), (
            "missing-sherpa venv: vad construction raises the fix message, not a raw ImportError"
        )


def _vad_import_error_is_runtime_error() -> bool:
    from linux_voice_access.vad import StreamVad

    try:
        StreamVad(end_silence_long_s=1.5)
    except RuntimeError:
        return True  # vad.py's own fix-naming guards (model or sherpa import)
    except ImportError:
        return False  # an unguarded import error escaping to the daemon
    return True  # full stack: it built, the guard is inert


def write_live_config_file(text: str) -> Path:
    path = Path(tempfile.mkstemp(suffix=".toml")[1])
    path.write_text(text)
    return path


def test_the_vad_threshold_defaults_to_0_5():
    assert segmentation_vad_threshold(write_live_config_file("")) == 0.5, (
        "vad_threshold defaults to 0.5"
    )


def test_a_configured_vad_threshold_is_honored():
    assert (
        segmentation_vad_threshold(write_live_config_file("[segmentation]\nvad_threshold = 0.3\n"))
        == 0.3
    ), "vad_threshold = 0.3 honored"


def test_a_vad_threshold_outside_the_documented_range_clamps_to_the_nearest_bound():
    assert (
        segmentation_vad_threshold(write_live_config_file("[segmentation]\nvad_threshold = 0.01\n"))
        == 0.1
    ), "vad_threshold below 0.1 clamps up"
    assert (
        segmentation_vad_threshold(write_live_config_file("[segmentation]\nvad_threshold = 0.99\n"))
        == 0.9
    ), "vad_threshold above 0.9 clamps down"


def test_the_vad_threshold_reader_raises_for_a_non_numeric_value():
    try:
        segmentation_vad_threshold(
            write_live_config_file('[segmentation]\nvad_threshold = "0.3"\n')
        )
        raise AssertionError("vad_threshold non-numeric raises")
    except ValueError:
        assert True, "vad_threshold non-numeric raises"


def test_the_stream_vad_hands_the_configured_threshold_to_the_detector_builder():
    import linux_voice_access.vad as vad_mod

    built: list[float] = []
    real_build = vad_mod._build_silero_detector

    def stub_build(threshold: float, *rest) -> FakeDetector:
        built.append(threshold)
        return FakeDetector()

    vad_mod._build_silero_detector = stub_build
    try:
        sv = StreamVad(threshold=0.3)
    finally:
        vad_mod._build_silero_detector = real_build
    assert sv._cfg[0] == 0.3, "StreamVad(threshold=0.3) stores it in _cfg"
    assert built == [0.3], "the stored threshold is the one handed to the detector builder"


def spy_denoise_stage(builds: list[float]):

    class SpyStage(DenoiseStage):
        def __init__(self, agc_target_dbfs: float = -14.0) -> None:
            builds.append(agc_target_dbfs)
            super().__init__(agc_target_dbfs)

    return SpyStage


def test_denoise_settings_default_to_off_and_clamp_the_agc_target_into_range():
    def cfg(text: str) -> Path:
        f = Path(tempfile.mkstemp(suffix=".toml")[1])
        f.write_text(text)
        return f

    none = cfg("")  # missing table -> defaults; missing explicit
    assert denoise_config(none) == (False, -14.0), "denoise defaults to off, target -14.0"
    assert denoise_config(cfg("[denoise]\nenabled = true\n")) == (True, -14.0), (
        "denoise enabled = true honored"
    )
    assert denoise_config(cfg("[denoise]\nagc_target_dbfs = -10.0\n"))[1] == -10.0, (
        "agc_target_dbfs honored in range"
    )
    assert denoise_config(cfg("[denoise]\nagc_target_dbfs = -40.0\n"))[1] == -24.0, (
        "agc_target_dbfs below -24 clamps up"
    )
    assert denoise_config(cfg("[denoise]\nagc_target_dbfs = -2.0\n"))[1] == -6.0, (
        "agc_target_dbfs above -6 clamps down"
    )
    try:
        denoise_config(cfg('[denoise]\nagc_target_dbfs = "-14"\n'))
        raise AssertionError("agc_target_dbfs non-numeric raises")
    except ValueError:
        assert True, "agc_target_dbfs non-numeric raises"


def test_a_session_with_denoise_off_feeds_the_vad_the_recorder_frames_byte_identically():
    builds: list[float] = []
    orig = session_mod.DenoiseStage
    session_mod.DenoiseStage = spy_denoise_stage(builds)
    try:
        frames = [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)]
        sess, p = make_session(frames, ["one", "two"])  # no denoise kwarg: OFF
        sess.press()
        ok = wait_until(lambda: len(p["pastes"]) == 2)
        sess.release()
    finally:
        session_mod.DenoiseStage = orig
    assert not builds, "flag off: no DenoiseStage constructed"
    assert p["vad"].frames_in == frames, (
        "flag off: vad.feed saw the recorder frames byte-identically"
    )
    assert ok and p["pastes"] == ["one ", "two "], "flag off: the session still works end to end"


def test_a_session_with_denoise_on_gives_the_vad_and_gate_only_cleaned_frames_while_the_tee_records_raw():
    frames = [burst(0.4, 300, level=800), silence(0.2), burst(0.3, 500, level=800), silence(0.2)]
    ref = DenoiseStage(-10.0)  # local reference: the exact expected frames
    expected = [ref.feed(np.frombuffer(f, np.int16)).tobytes() for f in frames]

    builds: list[float] = []
    orig = session_mod.DenoiseStage
    session_mod.DenoiseStage = spy_denoise_stage(builds)
    try:
        rec, vad, eng = FakeRec(frames), FakeVad(4800), StubEngine([""])

        class FakeGate:  # counts decodes; never matches -> engine fallback
            def __init__(self) -> None:
                self.calls = 0

            def routing_text(self, samples, speech_s=None) -> str:
                self.calls += 1
                return ""

        gate = FakeGate()
        dbg = DebugLog(enabled=True, root=Path(tempfile.mkdtemp()))
        pastes, logs = [], []
        sess = LiveSession(
            engine=eng,
            paste=pastes.append,
            emit=lambda t: None,
            recorder=lambda: rec,
            stream_vad=lambda: vad,
            gate=gate,
            gate_match=lambda t: False,
            dbg=dbg,
            denoise=True,
            agc_target_dbfs=-10.0,
            log=logs.append,
        )
        sess.press()
        consumed = wait_until(lambda: len(vad.frames_in) == len(frames))
        snap_ok = wait_until(rec.idle)
        sess.wait_frames_settled(5.0)  # the frame lane owns the ring; settled = snapshot-safe
        ring = bytes(sess._raw_ring.buf)
        sess.release()
        sess.press()
        wait_until(lambda: len(builds) == 2, 1.0)
        sess.release()
    finally:
        session_mod.DenoiseStage = orig
    assert consumed and snap_ok, "flag on: every frame was consumed"
    assert vad.frames_in == expected, (
        "flag on: vad received exactly stage.feed(raw) for every frame"
    )
    assert expected != frames, "flag on: cleaned frames differ from the raw ones (not a no-op)"
    assert ring == b"".join(expected) and ring != b"".join(frames), (
        "flag on: the gate ring holds the cleaned frames, not the raw"
    )
    assert builds[:1] == [-10.0], "flag on: the stage got the configured agc_target_dbfs"
    assert builds == [-10.0, -10.0], "a fresh stage is constructed per session (restart)"
    teed = b""
    for chunk in sorted(dbg.root.rglob("chunk-*.wav")):
        with wave.open(str(chunk), "rb") as fh:
            teed += fh.readframes(fh.getnframes())
    assert teed == b"".join(frames), "the debug tee recorded RAW, not cleaned"


def test_the_command_gate_is_armed_with_the_map_phrases_and_degrades_to_none_without_a_vosk_model():
    assert LiveSession.GATE_CTX_S == 0.50, "gate context is 0.50 s"
    seen_engine: list[str] = []
    fake_engine = object()
    inits: list[tuple] = []

    class SpyGate:
        def __init__(self, engine, phrases=(), **kw) -> None:
            inits.append((engine, list(phrases)))

    cmap = types.SimpleNamespace(phrases=lambda: ["page down", "page up"])
    orig_gate, orig_ge = daemon_mod.CommandGate, daemon_mod.get_engine
    daemon_mod.CommandGate = SpyGate

    def fake_get_engine(name, profile):
        seen_engine.append(name)
        return fake_engine

    daemon_mod.get_engine = fake_get_engine
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            gate = make_command_gate(types.SimpleNamespace(), cmap)
    finally:
        daemon_mod.CommandGate = orig_gate
        daemon_mod.get_engine = orig_ge
    assert inits == [(fake_engine, ["page down", "page up"])] and gate is not None, (
        "the gate is armed with the map's phrases"
    )
    assert seen_engine == ["vosk"], "the gate engine is the vosk one"

    def boom(name, profile):
        raise RuntimeError("no vosk model")

    daemon_mod.get_engine = boom
    try:
        with contextlib.redirect_stderr(io.StringIO()) as err:
            degraded = make_command_gate(types.SimpleNamespace(), cmap)
    finally:
        daemon_mod.get_engine = orig_ge
    assert degraded is None and "command gate unavailable" in err.getvalue(), (
        "a missing vosk model degrades to None (router-only, one line)"
    )


def test_a_silent_source_logs_exactly_one_dead_input_line_naming_device_peak_and_seconds():
    orig = session_mod.read_default_capture_source_name
    session_mod.read_default_capture_source_name = lambda: "USB Microphone Analog Stereo"
    try:
        sess, p = make_session([silence(0.05)] * 32, [])  # 1.6 s of nothing
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.1)
        sess.release()
        lines = "\n".join(p["logs"])
        assert sum("DEAD INPUT" in s for s in p["logs"]) == 1, (
            "dead input: silent source logs exactly one DEAD INPUT line"
        )
        assert (
            "peak 0/32767" in lines and "1.6 s" in lines and "USB Microphone Analog Stereo" in lines
        ), "dead input: the line carries peak, seconds and device name"
        assert not p["pastes"] and not p["emitted"], "dead input: the verdict changes no behavior"

        sess, p = make_session([burst(0.4, 300), silence(0.35)] + [silence(0.05)] * 20, ["x"])
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.15)
        sess.release()
        assert not any("DEAD INPUT" in s for s in p["logs"]), (
            "dead input: a session that heard speech never logs it"
        )

        sess, p = make_session([silence(0.05)] * 8, [])  # 0.4 s: too short
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.1)
        sess.release()
        assert not any("DEAD INPUT" in s for s in p["logs"]), (
            "dead input: a sub-second silent arm logs nothing"
        )

        sess, p = make_session([], [])  # dead recorder keeps its own shape
        sess.press()
        time.sleep(0.1)
        sess.release()
        assert not any("DEAD INPUT" in s for s in p["logs"]), (
            "dead input: a zero-frame session does not double-report"
        )
    finally:
        session_mod.read_default_capture_source_name = orig


class _SelfEndingRec:
    """A mic that ends by itself: it delivers the frames it holds, then answers
    None while the session is still open, the way a pw-record that exits
    mid-sweep does. Field-compatible with FakeRec."""

    def __init__(self, frames) -> None:
        self._pending = list(frames)
        self.stopped = False
        self.starts = 0
        self.stops = 0
        self.reads = 0

    def start(self) -> None:
        self.starts += 1

    def next_frame(self) -> bytes | None:
        self.reads += 1
        if self._pending:
            return self._pending.pop(0)
        self.stopped = True
        return None

    def stop(self) -> None:
        self.stopped = True
        self.stops += 1


class _FailingRec(_SelfEndingRec):
    """A mic whose read dies mid-sweep: the frames it holds are delivered,
    then the next read raises instead of answering."""

    def next_frame(self) -> bytes | None:
        if not self._pending:
            raise RuntimeError("pw-record pipe died")
        return super().next_frame()


class _KillRacedRec(_SelfEndingRec):
    """A mic whose stop() closes the file under a blocked read: the read
    wakes with ``read of closed file``, the shape a kill takes in the
    reader."""

    def next_frame(self) -> bytes | None:
        if self.stops:
            raise ValueError("read of closed file")
        return super().next_frame()


def _eof_and_failure_sinks():
    eof = []
    failures = []
    _open_subs.append(events.recorder_eof.subscribe(on_next=lambda evt: eof.append(evt)))
    _open_subs.append(events.mic_failure.subscribe(on_next=lambda evt: failures.append(evt)))
    return eof, failures


def test_a_capture_that_ends_by_itself_verdicts_then_release_still_flushes_its_tail():
    # EOF mid-session, no release involved: the mic stops on its own. The end
    # of the frame stream is what publishes the capture verdict, the sweep
    # stays open, and a later release still flushes the half-spoken tail.
    rec = _SelfEndingRec([burst(0.4), silence(0.1)])
    vad, eng = FakeVad(4800), StubEngine(["tail words"])
    states, pastes, logs = [], [], []
    eof, failures = _eof_and_failure_sinks()
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda _text: None,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    sess.press()
    assert wait_until(lambda: len(eof) == 1, 5.0), "EOF mid-session publishes the verdict"
    assert eof[0].frames == 2 and eof[0].zero_frames is False, "the verdict counts real frames"
    assert not failures, "an orderly end is not a mic failure"
    assert sess.is_open, "a mic that stopped on its own leaves the sweep open"
    assert sess.wait_frames_settled(), "the frame lane is out of the read it was in"
    sess.release()
    assert wait_until(lambda: pastes == ["tail words "], 5.0), (
        "the tail of the open utterance pastes after the EOF"
    )
    assert rec.stops == 0, "release does not re-stop a mic that already ended"
    assert vad.flushes == 1 and vad.closes == 1, "the flush and the vad close still happen"
    events.drain()
    assert states[-1] == "idle" and not sess.is_open, "release ends the sweep"


def test_a_capture_pipe_that_raises_logs_once_and_release_still_delivers_the_tail():
    # Error mid-session: the recorder's read dies (a broken pw-record pipe).
    # The stream ends by error, one log line and one MicFailure say so, the
    # verdict still lands, and release() closes the sweep like any other.
    rec = _FailingRec([burst(0.4)])
    vad, eng = FakeVad(4800), StubEngine(["tail words"])
    states, pastes, logs = [], [], []
    eof, failures = _eof_and_failure_sinks()
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda _text: None,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    sess.press()
    assert wait_until(lambda: len(failures) == 1, 5.0), "a dead pipe reports one mic failure"
    assert wait_until(lambda: len(eof) == 1, 5.0), "the verdict lands on the error end too"
    assert eof[0].frames == 1, "the frames read before the pipe died are counted"
    assert wait_until(
        lambda: sum("live capture stream error" in line for line in logs) == 1, 5.0
    ), "the dead pipe is logged exactly once"
    assert sess.is_open, "a dead pipe leaves the sweep open for release()"
    sess.release()
    assert wait_until(lambda: pastes == ["tail words "], 5.0), (
        "the tail of the open utterance pastes after the failure"
    )
    events.drain()
    assert states[-1] == "idle" and not sess.is_open, "release ends the sweep"
    assert vad.closes == 1, "the vad closes once the frame lane is out"


def test_a_kill_that_races_the_read_logs_the_closed_pipe_without_a_failure():
    # A kill closes the recorder's file under the reader's blocked read: the
    # read wakes with "read of closed file". That error is self-inflicted —
    # the kill already decided the session's end — so the line is logged and
    # no MicFailure is published: the disarmed card must not be replaced by
    # a failure card, and the failure throttle must not be spent.
    rec = _KillRacedRec([burst(0.4), silence(5.0)])
    vad, eng = FakeVad(4800), StubEngine(["tail words"])
    states, pastes, logs = [], [], []
    _eof, failures = _eof_and_failure_sinks()
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda _text: None,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    sess.press()
    assert wait_until(lambda: sess.is_open, 2.0), "the session is up before the kill"
    sess.teardown()
    assert wait_until(
        lambda: sum("live capture stream error" in line for line in logs) == 1, 5.0
    ), "the closed read is still logged once"
    events.drain()
    assert failures == [], "a pipe the daemon killed itself is not a mic failure"
    assert not sess.is_open, "the teardown ended the sweep"


def test_a_release_that_races_the_read_logs_the_closed_pipe_without_a_failure():
    # The b21 shape: a disarm stops the recorder while the reader sits in a
    # blocked read; the read wakes with "read of closed file". Like the kill
    # this is self-inflicted, so the line is logged and no MicFailure is
    # published — the disarmed card must not become a failure card, and the
    # toast throttle must stay unspent for the next REAL failure.
    rec = _KillRacedRec([burst(0.4), silence(5.0)])
    vad, eng = FakeVad(4800), StubEngine(["tail words"])
    states, pastes, logs = [], [], []
    _eof, failures = _eof_and_failure_sinks()
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda _text: None,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
    )
    record_capture_states(states)
    sess.press()
    assert wait_until(lambda: sess.is_open, 2.0), "the session is up before the disarm"
    sess.release()
    assert wait_until(
        lambda: sum("live capture stream error" in line for line in logs) == 1, 5.0
    ), "the closed read is still logged once"
    events.drain()
    assert failures == [], "a pipe the release closed itself is not a mic failure"
    assert not sess.is_open, "the release ended the sweep"


def test_no_live_threads_are_stranded():
    gone = wait_until(
        lambda: (
            not [
                t.name
                for t in threading.enumerate()
                if t.name.startswith("linux-voice-access-live")
            ]
        ),
        10.0,
    )
    assert gone, "no linux-voice-access-live threads stranded"
