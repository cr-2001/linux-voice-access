#!/usr/bin/env python
"""The live dictation chain: state machine, recorder stream, VAD pad math.

Run: python tests/test_live.py (synthetic PCM; real-sherpa sections
print SKIP without sherpa or the model).
"""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl import daemon as daemon_mod
from voicectl.capture import FRAME_S, Recorder, _drain_wav_header
from voicectl.daemon import (LiveSession, denoise_config, make_command_gate,
                             print_startup_diagnostics)
from voicectl.debuglog import DebugLog
from voicectl.denoise import DenoiseStage
from voicectl.ptt import Ptt, ptt_end_silence_s, ptt_live, ptt_vad_threshold
from voicectl.stt.engines import ENGINES, SAMPLE_RATE, decode_pcm_int16_to_float, encode_float_to_pcm_int16
from voicectl.vad import PAD_S, WINDOW, StreamVad, Vad

from _support import FakeRec, FakeVad, check, summary, wait_until  # noqa: E402


# ----------------------------------------------------------- synthetic audio

def burst(dur_s: float, freq: float = 440.0, level: int = 12000) -> bytes:
    """Sine 'speech': loud enough for the fake VAD's amplitude rule."""
    n = int(dur_s * SAMPLE_RATE)
    return array.array("h", (int(level * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
                             for i in range(n))).tobytes()


def silence(dur_s: float) -> bytes:
    return bytes(2 * int(dur_s * SAMPLE_RATE))


def chunked(data: bytes, n: int) -> list[bytes]:
    return [data[i:i + n] for i in range(0, len(data), n)]


# ------------------------------------------------------------------- fakes

class StubEngine:
    """transcribe((sr, samples)) -> the next scripted text; optional gate so
    a test can hold the worker inside transcribe() (kill-switch proof)."""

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


def make_session(frames, texts, end_n: int = 4800, paste=None, gate=None,
                 entered=None):
    """One LiveSession over fakes; returns (session, parts dict)."""
    rec, vad, eng = FakeRec(frames), FakeVad(end_n), StubEngine(texts, gate, entered)
    states, pastes, emitted, logs = [], [], [], []
    sess = LiveSession(set_state=states.append, engine=eng,
                       paste=paste if paste is not None else pastes.append,
                       emit=emitted.append, end_silence_s=end_n / SAMPLE_RATE,
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=logs.append)
    return sess, {"rec": rec, "vad": vad, "eng": eng, "states": states,
                  "pastes": pastes, "emitted": emitted, "logs": logs}


# ------------------------------------------------- LiveSession end-to-end

def test_live_pastes_without_release_in_order():
    sess, p = make_session(
        [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)],
        ["one", "two"])
    sess.press()
    check("press -> state rec", p["states"][-1] == "rec")
    check("press resets the stream vad", p["vad"].resets == 1)
    ok = wait_until(lambda: len(p["pastes"]) == 2)
    check("segments paste WITHOUT release, after the end silence", ok)
    check("trailing space joins utterances", p["pastes"] == ["one ", "two "])
    check("state stays rec while live", p["states"][-1] == "rec")
    sess.release()
    check("release ends at idle", p["states"][-1] == "idle")
    check("engine saw 16 kHz samples", p["eng"].rates == [SAMPLE_RATE, SAMPLE_RATE])
    check("vad closed on release", p["vad"].closes == 1)


def test_release_flushes_mid_utterance_tail():
    sess, p = make_session([burst(0.4, 300)], ["tail"])
    sess.press()
    ok = wait_until(p["rec"].idle)
    check("frames consumed while the session is open", ok)
    time.sleep(0.1)  # settle: below the end silence nothing may paste
    check("no paste before the end silence closes the segment", not p["pastes"])
    sess.release()  # synchronous drain: the tail paste must have landed
    check("release flushes a mid-utterance tail, pasted before return",
          p["pastes"] == ["tail "])
    check("flush ran exactly once", p["vad"].flushes == 1)
    check("recorder stopped on release", p["rec"].stopped and p["rec"].stops == 1)


def test_three_utterances_paste_in_speech_order_and_the_release_tail_lands_last():
    frames = [burst(0.3, 300), silence(0.35)] * 3 + [burst(0.3, 700)]
    sess, p = make_session(frames, ["a", "b", "c", "tail"])
    sess.press()
    check("three utterances paste in speech order",
          wait_until(lambda: len(p["pastes"]) == 3)
          and p["pastes"] == ["a ", "b ", "c "])
    sess.release()
    check("whole session reads joined, in order",
          "".join(p["pastes"]) == "a b c tail ")


def session_with_a_failing_paste(text: str = "secret words"):
    """A live session over fakes whose paste sink raises, as a clipboard
    without a DISPLAY does; the emit sink stays the fallback."""
    def failing_paste(pasted: str) -> None:
        raise RuntimeError("xclip: no DISPLAY")
    return make_session([burst(0.4, 300), silence(0.35)], [text],
                        paste=failing_paste)


def test_an_empty_engine_result_reaches_neither_the_paste_nor_the_emit_sink():
    sess, p = make_session([burst(0.4, 300), silence(0.35)], [""])
    sess.press()
    wait_until(p["rec"].idle)
    time.sleep(0.15)
    sess.release()
    check("empty engine result pastes nothing", not p["pastes"] and not p["emitted"])


def test_a_failing_paste_falls_back_to_the_emit_sink_with_the_whole_transcript():
    sess, p = session_with_a_failing_paste()
    sess.press()
    ok = wait_until(lambda: bool(p["emitted"]))
    sess.release()
    check("paste failure falls back to the emit sink",
          ok and p["emitted"] == ["secret words"])


def test_a_failed_paste_is_logged_as_counts_only():
    sess, p = session_with_a_failing_paste()
    sess.press()
    wait_until(lambda: bool(p["emitted"]))
    sess.release()
    check("paste failures are logged count-only",
          any("live paste failed" in s for s in p["logs"])
          and any("1 paste failure(s)" in s for s in p["logs"]))


def test_a_failed_paste_leaves_no_transcript_bytes_in_any_log_line():
    sess, p = session_with_a_failing_paste()
    sess.press()
    wait_until(lambda: bool(p["emitted"]))
    sess.release()
    lines = "\n".join(p["logs"])
    check("no transcript bytes in any log line", "secret words" not in lines)


def test_kill_teardown_discards_everything():
    gate, entered = threading.Event(), threading.Event()
    sess, p = make_session([burst(0.4, 300), silence(0.35)], ["ghost"],
                           gate=gate, entered=entered)
    sess.press()
    reached = wait_until(entered.is_set)  # worker parked inside transcribe()
    check("worker reached transcribe() before the kill", reached)
    sess.teardown()
    gate.set()  # let the parked transcribe finish — it must not paste now
    gone = wait_until(lambda: not [t for t in threading.enumerate()
                                   if t.name.startswith("voicectl-live")], 3.0)
    check("kill switch: threads gone, recorder stopped, nothing pasted",
          gone and p["rec"].stopped and not p["pastes"] and not p["emitted"])


def test_a_failing_recorder_or_vad_factory_refuses_press_and_the_next_press_works():
    boom = {"fail": True}

    def recorder():
        if boom["fail"]:
            raise RuntimeError("no tmpfs capture dir")
        return FakeRec()
    vad = FakeVad(4800)
    states, logs, pastes = [], [], []
    sess = LiveSession(set_state=states.append, engine=StubEngine([]),
                       paste=pastes.append, emit=lambda t: None,
                       end_silence_s=0.3, recorder=recorder,
                       stream_vad=lambda: vad, log=logs.append)
    sess.press()
    check("failed press logs once and lands idle",
          any("live capture failed" in s for s in logs) and states[-1] == "idle")
    sess.release()  # stop with no open session: quiet, stays idle
    check("release after a failed press is a no-op", states[-1] == "idle")
    boom["fail"] = False
    sess.press()
    check("session works after a failed press", states[-1] == "rec")
    sess.release()
    check("...and ends idle", states[-1] == "idle")

    # A ModuleNotFoundError from the VAD factory (the venv lost sherpa)
    # must refuse that session, naming the module in the log, not die on
    # the pynput listener thread.
    def bad_vad():
        raise ModuleNotFoundError("No module named 'sherpa_onnx'")
    states2, logs2 = [], []
    sess2 = LiveSession(set_state=states2.append, engine=StubEngine([]),
                        paste=pastes.append, emit=lambda t: None,
                        end_silence_s=0.3, recorder=lambda: FakeRec(),
                        stream_vad=bad_vad, log=logs2.append)
    sess2.press()
    check("VAD factory ImportError: press refused, module named, state idle",
          any("live capture failed" in s and "sherpa_onnx" in s for s in logs2)
          and states2[-1] == "idle")
    sess2.release()  # no session open: must not raise, stays idle
    check("release after a VAD-fault press stays idle", states2[-1] == "idle")

    # A recorder whose pipe hits EOF before the first frame (pw-record
    # dying at startup) must not die silently: the session would look
    # live while capturing nothing. One honest log line, counts only.
    dead = FakeRec()
    dead.stopped = True  # frame() -> None immediately: closed pipe
    states3, logs3 = [], []
    sess3 = LiveSession(set_state=states3.append, engine=StubEngine([]),
                        paste=pastes.append, emit=lambda t: None,
                        end_silence_s=0.3, recorder=lambda: dead,
                        stream_vad=lambda: FakeVad(4800), log=logs3.append)
    sess3.press()
    surfaced = wait_until(lambda: any("0 audio frames" in s for s in logs3))
    sess3.teardown()
    check("recorder dead before the first frame: surfaced in the log", surfaced)


# --------------------------------------------- Recorder stream transport

def wavish(pcm: bytes) -> bytes:
    """A pw-record-shaped wav stream: RIFF/WAVE + fmt(16) + data headers."""
    return (b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVE"
            + b"fmt " + (16).to_bytes(4, "little") + bytes(16)
            + b"data" + len(pcm).to_bytes(4, "little") + pcm)


def fake_stream_recorder(payload: bytes, frame_n: int) -> Recorder:
    """A started stream Recorder over a real temp wav (no pw-record here):
    exercises the real frame()/header-drain/poll-tail/EOF code. The file is
    already complete and the fake writer has exited (poll() != None), so
    frame() drains it to EOF exactly as it would after pw-record's death."""
    fd, name = tempfile.mkstemp(prefix="vc-live-test-", suffix=".wav")
    with open(fd, "wb") as f:
        f.write(payload)
    rec = object.__new__(Recorder)
    rec.stream_mode, rec._first_frame, rec._odd = True, True, b""
    rec.frame_n, rec.stopped = frame_n, False
    rec._wav = Path(name)
    rec._fh = open(name, "rb")
    Path(name).unlink()  # leave nothing behind: the open fd still reads it
    rec._proc = types.SimpleNamespace(poll=lambda: 0)
    return rec


def test_stream_mode_spawns_pw_record_onto_a_temp_wav_that_stop_unlinks():
    """Stream mode spawns pw-record onto a REAL temp .wav: libsndfile
    refuses its wav format over a pipe ("this file format does not support
    pipe write"), and "-" means a different format per pipewire version.
    The fake Popen records whether the target existed as a regular file at
    spawn time, and stop() must unlink it — no session wav may outlive the
    session."""
    from pathlib import Path
    import voicectl.capture as cap
    real_popen = cap.subprocess.Popen
    captured: list = []
    seen: list = []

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
    cap.shutil.which = lambda name: "/usr/bin/pw-record" if name == "pw-record" else real_which(name)
    rec = cap.Recorder.stream()
    try:
        rec.start()
    finally:
        cap.subprocess.Popen = real_popen
        cap.shutil.which = real_which
    argv = captured[-1]
    target = Path(argv[-1])
    check("stream spawn target is a temp vc-live-*.wav",
          target.name.startswith("vc-live-") and target.suffix == ".wav")
    check("stream spawn target exists as a regular file at spawn", seen[-1])
    check("stream spawn pins pw-record + rate + channels",
          argv[0] == "pw-record" and "--rate=16000" in argv and "--channels=1" in argv)
    rec.stop()
    check("stop() unlinks the session wav", not target.exists())


def pcm_payload() -> bytes:
    """A 3000-byte deterministic PCM body, not a multiple of any frame."""
    return bytes((index * 7) % 256 for index in range(3000))


def drained_frames(rec: Recorder) -> list[bytes]:
    """Every frame frame() hands out until it reports EOF."""
    frames: list[bytes] = []
    while (frame := rec.next_frame()) is not None:
        frames.append(frame)
    return frames


def test_the_stream_recorder_absorbs_the_wav_header_and_delivers_every_pcm_byte():
    """The stream transport's contract: pw-record writes a wav header into
    the temp file, frame() must swallow it and hand out exactly the PCM."""
    raw = pcm_payload()
    rec = fake_stream_recorder(wavish(raw), 1024)
    got = b"".join(drained_frames(rec))
    check("wav header absorbed, all pcm bytes through", got == raw)


def test_reaching_the_end_of_the_file_marks_the_stream_recorder_stopped():
    raw = pcm_payload()
    rec = fake_stream_recorder(wavish(raw), 1024)
    drained_frames(rec)
    check("EOF marks the stream stopped", rec.stopped)


def test_a_raw_stream_without_a_wav_header_passes_through_untouched():
    raw = pcm_payload()
    rec = fake_stream_recorder(raw, 1024)  # no header: raw stream passes through
    check("raw stream passes untouched",
          b"".join(drained_frames(rec)) == raw)


def test_an_odd_frame_size_holds_back_the_half_sample_and_keeps_every_frame_even():
    raw = pcm_payload()
    rec = fake_stream_recorder(raw, 999)  # odd frame: samples never split
    sizes = [len(frame) for frame in drained_frames(rec)]
    check("odd reads carry the half sample, frames stay even",
          all(size % 2 == 0 for size in sizes) and sum(sizes) == len(raw))


def test_drain_wav_header_returns_nothing_after_a_wav_header():
    check("_drain_wav_header returns nothing after a wav header",
          _drain_wav_header(io.BytesIO(wavish(pcm_payload()))) == b"")


def test_drain_wav_header_hands_non_wav_bytes_back_as_data():
    check("_drain_wav_header hands non-wav bytes back as data",
          _drain_wav_header(io.BytesIO(pcm_payload())) == pcm_payload()[:12])


def test_a_file_mode_recorder_refuses_next_frame():
    file_mode = object.__new__(Recorder)
    file_mode.stream_mode = False
    try:
        file_mode.next_frame()
        check("file-mode Recorder refuses frame()", False)
    except RuntimeError:
        check("file-mode Recorder refuses frame()", True)


def test_stream_start_reaches_the_pw_record_lookup():
    # both start paths run, in order, headless (pw-record absent -> RuntimeError):
    try:
        Recorder.stream().start()
        check("stream start reaches the pw-record lookup", False)
    except RuntimeError as error:
        check("stream start reaches the pw-record lookup",
              "pw-record" in str(error))


def test_a_tmpfs_file_destination_constructs_and_still_reaches_the_pw_record_lookup():
    from voicectl.capture import _filesystem_type
    tmpfs_like = [d for d in ("/dev/shm",) if _filesystem_type(Path(d)) == "tmpfs"]
    if tmpfs_like:  # a tmpfs dest must construct, then fail at pw-record
        rec = Recorder(Path(tmpfs_like[0]) / "voicectl-test-session-0001.wav")
        try:
            rec.start()
            check("file-mode start untouched (pw-record lookup runs)", False)
        except RuntimeError as error:
            check("file-mode start untouched (pw-record lookup runs)",
                  "pw-record" in str(error))


def test_file_mode_keeps_its_tmpfs_guard_on_non_tmpfs_dests():
    from voicectl.capture import _filesystem_type
    check("file mode keeps its tmpfs guard on non-tmpfs dests",
          _filesystem_type(Path("/tmp")) == "tmpfs"
          or _raises_valueerror_on_file_dest())


def _grow_writer(fd, payload: bytes, live: dict) -> None:
    """A pw-record-shaped writer for the tail fake: append the wav in
    flush-sized chunks with real sleeps between, then exit — the growing FILE
    is what frame() polls, not a pipe."""
    with open(fd, "wb") as f:
        for i in range(0, len(payload), 300):
            f.write(payload[i:i + 300])
            f.flush()
            time.sleep(0.03)
    live["alive"] = False


def test_the_recorder_rereads_the_growing_wav_to_completion_and_marks_eof_when_the_writer_exits():
    """The tail design's core promise, beyond the static-bytes fake: frame()
    must block and re-read a wav that GROWS while the writer is still alive
    (a read-once implementation would silently return a truncated stream),
    then mark EOF once the writer exits."""
    raw = bytes((i * 11) % 256 for i in range(2500))
    payload = wavish(raw)
    fd, name = tempfile.mkstemp(prefix="vc-live-test-", suffix=".wav")
    live = {"alive": True}
    writer = threading.Thread(target=_grow_writer, args=(fd, payload, live),
                              daemon=True)
    writer.start()
    rec = object.__new__(Recorder)
    rec.stream_mode, rec._first_frame, rec._odd = True, True, b""
    rec.frame_n, rec.stopped = 512, False
    rec._wav = Path(name)
    rec._fh = open(name, "rb")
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
    check("growing wav: frames complete, in order, header absorbed",
          bool(got) and b"".join(got) == raw)
    check("growing wav: frames stay even and frame_n-bounded",
          all(len(f) % 2 == 0 and len(f) <= 512 for f in got))
    check("growing wav: writer exit marks EOF stopped", rec.stopped)


def _raises_valueerror_on_file_dest() -> bool:
    try:
        Recorder(Path("/tmp/voicectl-test.wav"))
    except ValueError:
        return True
    return False


# --------------------------------------------------- StreamVad pad/index math

class FakeDetector:
    """Mimics sherpa's queue: one fixed segment once enough samples were fed
    (exactly once — no spamming), another after flush(); the same
    front/empty/pop/accept_waveform shape as the real detector."""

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
            self.queue.append(types.SimpleNamespace(start=8000,
                                                    samples=[0.0] * 8000))

    def flush(self) -> None:
        self.flushed += 1
        self.queue.append(types.SimpleNamespace(start=self.total - 1000,
                                                samples=[0.0] * 1000))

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
    sv.end_silence_s = 0.8
    sv.dynamic_end_silence = False  # the hold machine stays off here
    sv._cfg = (0.5, 0.25, 15.0)
    sv._det = FakeDetector()
    sv._built_end = 0.8
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    sv.preroll_s = 0.0  # preroll OFF here — plain PAD_S slicing must
    sv._preroll_n = 0   # stay byte-identical
    sv._ring_cap = 0
    sv._ring, sv._ring_start, sv._fed = bytearray(), 0, 0
    raw = bytes((i * 11) % 256 for i in range(60000))  # 30 s of deterministic "pcm"
    segs: list[list[float]] = []
    for frame in chunked(raw, int(FRAME_S * SAMPLE_RATE) * 2):
        segs.extend(sv.feed(frame))
    check("segment popped exactly once", len(segs) == 1)
    pad = int(PAD_S * SAMPLE_RATE)
    lo, hi = 8000 - pad, min(sv._det.total, 8000 + 8000 + pad)
    check("segment audio = [start-PAD, end+PAD] of the raw stream (Vad.trim rule)",
          segs[0] == decode_pcm_int16_to_float(raw[2 * lo:2 * hi]))
    check("consumed raw advanced to the segment end", sv._consumed == hi)
    check("audio older than the padding horizon dropped",
          len(sv._raw) == len(raw) - 2 * hi)  # minus what no pop has claimed
    tail = sv.flush()
    check("flush returns the remaining tail",
          len(tail) > 0 and sv._det.flushed == 1 and sv._consumed == len(raw) // 2)
    # indexing must stay correct after the trim advanced the raw window:
    # a next-session segment partially before the horizon clamps to it
    raw2 = bytes((i * 13) % 256 for i in range(10000))  # 5 s
    sv._det.queue.append(types.SimpleNamespace(start=sv._consumed + 2000,
                                               samples=[0.0] * 1000))
    seg = sv.feed(raw2)
    check("post-trim segment still indexes the stream, pad clamped to kept raw",
          len(seg) == 1 and seg[0] == decode_pcm_int16_to_float(raw2))

    # Session start: onset within PAD_S of sample 0 — the user is already
    # talking as they press. There is no captured audio before sample 0 to
    # back-fill the pad with, so the segment must start exactly at sample 0
    # and must not be dropped or offset by the missing pad. Regression guard
    # for the _pop index arithmetic (the max(_consumed, ...) term already
    # keeps lo >= 0; this proves that bound end to end).
    sv2 = object.__new__(StreamVad)
    sv2.end_silence_s = 0.8
    sv2.dynamic_end_silence = False
    sv2._cfg = (0.5, 0.25, 15.0)
    sv2._built_end = 0.8
    sv2._det = FakeDetector()
    sv2._det._armed = False  # this check owns the queue: onset < pad
    sv2._det.queue.append(types.SimpleNamespace(start=1000, samples=[0.0] * 4000))
    sv2._raw, sv2._consumed, sv2._part = bytearray(), 0, b""
    sv2.preroll_s, sv2._preroll_n, sv2._ring_cap = 0.0, 0, 0
    sv2._ring, sv2._ring_start, sv2._fed = bytearray(), 0, 0
    head = bytes((i * 5) % 256 for i in range(2560))  # one 80 ms frame
    segs = sv2.feed(head)
    check("segment with onset < PAD_S is never dropped", len(segs) == 1)
    check("session-start pad clamps to sample 0, never wraps the window",
          len(segs) == 1 and segs[0] == decode_pcm_int16_to_float(head))


# ------------------------------------ real-stack sections (skip if no sherpa)

def real_stack() -> tuple[bytes, bytes] | None:
    """(u01, u02) s16le bodies when this venv has sherpa_onnx + the silero
    model + tests/audio/corpus — else None, with the SKIP reason printed."""
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        print("SKIP real-stack checks: sherpa_onnx not importable here "
              "(re-run scripts/setup_env.sh)")
        return None
    from voicectl.stt.engines import resolve_offload
    model = resolve_offload() / "models/silero_vad.onnx"
    corpus = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus"
    wavs = [corpus / "u01.wav", corpus / "u02.wav"]
    if not model.is_file() or not all(w.is_file() for w in wavs):
        print("SKIP real-stack checks: silero model or tests/audio/corpus missing")
        return None
    import wave
    out = []
    for w in wavs:
        with wave.open(str(w), "rb") as h:
            out.append(h.readframes(h.getnframes()))
    return tuple(out)


def test_real_sherpa_pops_both_corpus_utterances_during_feed_and_flush_returns_the_mid_utterance_tail():
    """The production contract on the real stack: StreamVad(end_silence_s=1.5)
    fed recorder-shaped 160 ms s16le byte frames of corpus speech must
    (a) pop each utterance DURING feed — no flush, no keypress; speech onset
    detection triggers transcription — (b) cover at least as much leading
    speech as batch Vad.trim() of the same wav (first word not clipped),
    (c) close ~end_silence after the last word, (d) return a mid-utterance
    tail from flush(). Counts and durations only — never transcript bytes."""
    stack = real_stack()
    if stack is None:
        return
    u1, u2 = stack
    sr = SAMPLE_RATE
    frame_n = int(FRAME_S * sr) * 2          # exactly Recorder.next_frame()'s shape
    gap = bytes(int(2.0 * sr) * 2)           # > end_silence: closes utterance 1
    trail = bytes(int(2.5 * sr) * 2)
    end_sil = 1.5

    def run(sv: StreamVad, data: bytes) -> tuple[list[tuple[int, list[float]]], list[float]]:
        """One session on a reset()-ed instance (what press() does): returns
        [(samples_fed_at_pop, segment)] plus the final flush() tail."""
        sv.reset()
        pops, fed = [], 0
        for i in range(0, len(data), frame_n):
            fr = data[i:i + frame_n]
            fed += len(fr) // 2
            for seg in sv.feed(fr):
                pops.append((fed, seg))
        return pops, sv.flush()

    stream = u1 + gap + u2 + trail
    sv = StreamVad(end_silence_s=end_sil)
    pops, tail = run(sv, stream)
    check("real sherpa: both corpus utterances pop DURING feed (no flush/keypress)",
          len(pops) == 2 and not tail)
    if len(pops) != 2:
        return
    # anchors: sherpa's segment ends within PAD_S of each file's last voiced
    # frame, so the pop fires ~end_silence after the file end (both wavs speak
    # to within 20 ms of their end — verified on this
    u1_end = len(u1) // 2
    u2_end = (len(u1) + len(gap) + len(u2)) // 2
    lo_s, hi_s = (end_sil - 0.6) * sr, (end_sil + 0.6) * sr
    check("real sherpa: end-of-speech pop fires ~end_silence after the last word",
          all(lo_s <= p[0] - e <= hi_s for p, e in zip(pops, (u1_end, u2_end))))
    base = Vad()
    corpus = Path(__file__).resolve().parents[1] / "tests" / "audio" / "corpus"
    offs = (0, (len(u1) + len(gap)) // 2)   # each wav's stream-absolute sample 0
    for (fed_at, seg), wav_name, wav_bytes, off in zip(pops, ("u01.wav", "u02.wav"),
                                                       (u1, u2), offs):
        trimmed = base.trim(corpus / wav_name)
        # Locate each clip's first WINDOW samples in the raw audio (float ->
        # int16 round-trips exactly) and compare start/end, NOT bytes: silero
        # carries hidden state, so the threshold crossing can move up to one
        # 32 ms window between the batch and the streaming context. What must
        # never happen: the live segment starting later or ending earlier than
        # trim's by more than that one window (first/last word clipped).
        live_at = stream.find(encode_float_to_pcm_int16(seg[:WINDOW])) // 2
        trim_at = off + wav_bytes.find(encode_float_to_pcm_int16(trimmed[:WINDOW])) // 2
        check(f"real sherpa: live segment brackets trim()'s audio within one "
              f"detection window ({wav_name})",
              live_at >= 0 and trim_at >= 0
              and live_at <= trim_at + WINDOW
              and live_at + len(seg) >= trim_at + len(trimmed) - WINDOW)
    # end-of-silence drives the close, not the stream end: shrinking it moves
    # the first pop earlier by (roughly) that much
    fast_pops, _ = run(StreamVad(end_silence_s=0.8), stream)
    check("real sherpa: shorter end_silence closes the first segment sooner",
          len(fast_pops) == 2 and fast_pops[0][0] <= pops[0][0] - int(0.6 * sr))
    # release mid-sentence: the tail comes out of flush(), not a pop
    # (u02 carries ~1 s of leading silence — cut at 2.5 s for a ~1.5 s spoken tail)
    pops3, tail3 = run(sv, u1 + gap + u2[:int(2.5 * sr) * 2])
    check("real sherpa: flush returns the mid-utterance tail",
          len(pops3) == 1 and len(tail3) >= int(1.3 * sr))
    # the daemon shares one instance: after reset() it must still segment
    check("real sherpa: reused instance pops again after reset() (daemon shares one)",
          len(run(sv, u2 + trail)[0]) == 1)


def test_a_corpus_utterance_pastes_while_the_session_is_still_open_with_the_real_vad():
    """The whole daemon live chain in one process: Recorder-shaped byte
    frames -> reader thread -> REAL StreamVad -> queue -> worker -> paste.
    A corpus utterance followed by >1.5 s of silence must land as a paste
    while the session is still OPEN (no release), and the engine must
    receive one real padded segment."""
    stack = real_stack()
    if stack is None:
        return
    u1, _ = stack
    sr = SAMPLE_RATE
    frame_n = int(FRAME_S * sr) * 2
    frames = [u1[i:i + frame_n] for i in range(0, len(u1), frame_n)]
    gap = bytes(int(2.0 * sr) * 2)
    frames += [gap[i:i + frame_n] for i in range(0, len(gap), frame_n)]
    eng = StubEngine(["alpha"])
    states, pastes = [], []
    sess = LiveSession(set_state=states.append, engine=eng, paste=pastes.append,
                       emit=lambda t: None, end_silence_s=1.5,
                       recorder=lambda: FakeRec(frames),
                       stream_vad=lambda: StreamVad(end_silence_s=1.5))
    sess.press()
    landed = wait_until(lambda: bool(pastes), timeout=30.0)
    check("pipeline: real VAD segment pastes while the session is open",
          landed and states[-1] == "rec")
    sess.release()
    check("pipeline: engine got one real 16 kHz segment, not an empty frame",
          eng.rates == [16000] and len(eng.sizes) == 1
          and eng.sizes[0] > int(4.5 * sr))
    check("pipeline: paste carries the joining trailing space",
          pastes == ["alpha "])


def test_startup_diagnostics_names_the_running_interpreter_and_every_engines_availability_with_its_fix():
    """Startup names the interpreter + venv root and every engine's
    availability with its fix, before any warm path can fail: a rebuilt
    venv changes the stack under the same start command, and the output
    has to say which python is in play. Metadata only; no audio, no
    transcripts."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        print_startup_diagnostics()
    lines = err.getvalue()
    check("diagnostics name the interpreter and the venv root",
          f"interpreter {sys.executable}" in lines and f"prefix {sys.prefix}" in lines)
    check("one availability line per registered engine",
          all(f"engine {name}:" in lines for name in ENGINES)
          and sum(1 for ln in lines.splitlines() if "engine " in ln) == len(ENGINES))
    parakeet = ENGINES["parakeet"]
    if parakeet.missing_reason() is None:
        # full stack here: render the host's broken-venv state by simulating
        # the sherpa import loss, then restore the probe
        real_probe = parakeet.missing_reason
        parakeet.missing_reason = lambda: ("python module 'sherpa_onnx' missing — "
                                           "re-run scripts/setup_env.sh")
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                print_startup_diagnostics()
            lines = err.getvalue()
        finally:
            parakeet.missing_reason = real_probe
        check("missing-sherpa state: parakeet unavailable, fix named",
              "engine parakeet: unavailable" in lines and "sherpa_onnx" in lines
              and "setup_env.sh" in lines)
    else:
        # sherpa-less venv (host .venv today): the real line must be there
        check("this venv's parakeet gap is surfaced with its fix",
              "engine parakeet: unavailable" in lines
              and ("sherpa_onnx" in lines or "setup_env.sh" in lines))
        check("missing-sherpa venv: vad construction raises the fix message, not a "
              "raw ImportError", _vad_import_error_is_runtime_error())


def _vad_import_error_is_runtime_error() -> bool:
    """On a sherpa-less venv, StreamVad() must raise RuntimeError naming the
    remedy (the daemon's press/startup gates catch that shape); on a full
    stack the import guard is inert, so the check passes vacuously."""
    from voicectl.vad import StreamVad as SV
    try:
        SV(end_silence_s=1.5)
    except RuntimeError:
        return True  # vad.py's own fix-naming guards (model or sherpa import)
    except ImportError:
        return False  # an unguarded import error escaping to the daemon
    return True  # full stack: it built, the guard is inert


# ---------------------------------------------------------- [ptt] live config

def write_live_ptt_config(text: str) -> Path:
    """A real .toml file on disk holding exactly this text."""
    path = Path(tempfile.mkstemp(suffix=".toml")[1])
    path.write_text(text)
    return path


def test_the_live_ptt_readers_default_to_live_on_and_end_silence_1_5_without_a_ptt_table():
    # An explicit-but-missing config file raises (pinned in
    # test_config_single_source.py); the defaults are proven on a file
    # without the table.
    no_table = write_live_ptt_config("")
    check("[ptt] live defaults to True", ptt_live(no_table) is True)
    check("end_silence_s defaults to 1.5", ptt_end_silence_s(no_table) == 1.5)


def test_a_ptt_table_with_live_true_is_honored():
    check("live = true honored",
          ptt_live(write_live_ptt_config("[ptt]\nlive = true\n")) is True)


def test_the_live_reader_raises_for_live_false_because_batch_mode_is_retired():
    try:
        ptt_live(write_live_ptt_config("[ptt]\nlive = false\n"))
        check("live = false raises (batch mode retired)", False)
    except ValueError:
        check("live = false raises (batch mode retired)", True)


def test_the_live_reader_raises_for_a_non_boolean_value():
    try:
        ptt_live(write_live_ptt_config('[ptt]\nlive = "yes"\n'))
        check("live non-boolean raises", False)
    except ValueError:
        check("live non-boolean raises", True)


def test_an_end_silence_outside_the_documented_range_clamps_to_the_nearest_bound():
    check("end_silence_s below 0.8 clamps up",
          ptt_end_silence_s(write_live_ptt_config(
              "[ptt]\nend_silence_s = 0.2\n")) == 0.8)
    check("end_silence_s above 3.0 clamps down",
          ptt_end_silence_s(write_live_ptt_config(
              "[ptt]\nend_silence_s = 9.0\n")) == 3.0)


def test_an_end_silence_inside_the_documented_range_passes_unchanged():
    check("end_silence_s in range passes",
          ptt_end_silence_s(write_live_ptt_config(
              "[ptt]\nend_silence_s = 2.25\n")) == 2.25)


def test_the_end_silence_reader_raises_for_a_non_numeric_value():
    try:
        ptt_end_silence_s(write_live_ptt_config('[ptt]\nend_silence_s = "1.5"\n'))
        check("end_silence_s non-numeric raises", False)
    except ValueError:
        check("end_silence_s non-numeric raises", True)


def test_the_vad_threshold_defaults_to_0_5():
    check("vad_threshold defaults to 0.5",
          ptt_vad_threshold(write_live_ptt_config("")) == 0.5)


def test_a_configured_vad_threshold_is_honored():
    check("vad_threshold = 0.3 honored",
          ptt_vad_threshold(write_live_ptt_config(
              "[ptt]\nvad_threshold = 0.3\n")) == 0.3)


def test_a_vad_threshold_outside_the_documented_range_clamps_to_the_nearest_bound():
    check("vad_threshold below 0.1 clamps up",
          ptt_vad_threshold(write_live_ptt_config(
              "[ptt]\nvad_threshold = 0.01\n")) == 0.1)
    check("vad_threshold above 0.9 clamps down",
          ptt_vad_threshold(write_live_ptt_config(
              "[ptt]\nvad_threshold = 0.99\n")) == 0.9)


def test_the_vad_threshold_reader_raises_for_a_non_numeric_value():
    try:
        ptt_vad_threshold(write_live_ptt_config('[ptt]\nvad_threshold = "0.3"\n'))
        check("vad_threshold non-numeric raises", False)
    except ValueError:
        check("vad_threshold non-numeric raises", True)


def test_the_stream_vad_hands_the_configured_threshold_to_the_detector_builder():
    # The configured value must reach the live segmenter. Stubbed builder:
    # this check owns the constructor, so no sherpa/model load is involved
    # (sherpa_onnx may already be imported by the real-stack sections).
    import voicectl.vad as vad_mod
    built: list[float] = []
    real_build = vad_mod._build_silero_detector

    def stub_build(threshold: float, *rest) -> FakeDetector:
        built.append(threshold)
        return FakeDetector()

    vad_mod._build_silero_detector = stub_build
    try:
        sv = StreamVad(1.5, threshold=0.3)
    finally:
        vad_mod._build_silero_detector = real_build
    check("StreamVad(threshold=0.3) stores it in _cfg", sv._cfg[0] == 0.3)
    check("the stored threshold is the one handed to the detector builder",
          built == [0.3])


# --------------------------------- [denoise] + armed gate seams

def spy_denoise_stage(builds: list[float]):
    """A DenoiseStage subclass that records every construction target. The
    real DSP still runs (a subclass keeps the frame comparisons honest);
    assigning it to daemon_mod.DenoiseStage catches every construction the
    reader does, because press() resolves the class through the module."""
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
                    # file raises (see test_config_single_source.py)
    check("denoise defaults to off, target -14.0",
          denoise_config(none) == (False, -14.0))
    check("denoise enabled = true honored",
          denoise_config(cfg("[denoise]\nenabled = true\n")) == (True, -14.0))
    check("agc_target_dbfs honored in range",
          denoise_config(cfg("[denoise]\nagc_target_dbfs = -10.0\n"))[1] == -10.0)
    check("agc_target_dbfs below -24 clamps up",
          denoise_config(cfg("[denoise]\nagc_target_dbfs = -40.0\n"))[1] == -24.0)
    check("agc_target_dbfs above -6 clamps down",
          denoise_config(cfg("[denoise]\nagc_target_dbfs = -2.0\n"))[1] == -6.0)
    try:
        denoise_config(cfg('[denoise]\nagc_target_dbfs = "-14"\n'))
        check("agc_target_dbfs non-numeric raises", False)
    except ValueError:
        check("agc_target_dbfs non-numeric raises", True)


def test_a_session_with_denoise_off_feeds_the_vad_the_recorder_frames_byte_identically():
    builds: list[float] = []
    orig = daemon_mod.DenoiseStage
    daemon_mod.DenoiseStage = spy_denoise_stage(builds)
    try:
        frames = [burst(0.4, 300), silence(0.35), burst(0.4, 500), silence(0.35)]
        sess, p = make_session(frames, ["one", "two"])  # no denoise kwarg: OFF
        sess.press()
        ok = wait_until(lambda: len(p["pastes"]) == 2)
        sess.release()
    finally:
        daemon_mod.DenoiseStage = orig
    check("flag off: no DenoiseStage constructed", not builds)
    check("flag off: vad.feed saw the recorder frames byte-identically",
          p["vad"].frames_in == frames)
    check("flag off: the session still works end to end",
          ok and p["pastes"] == ["one ", "two "])


def test_a_session_with_denoise_on_gives_the_vad_and_gate_only_cleaned_frames_while_the_tee_records_raw():
    # quiet 'speech' (below the fake VAD's loud rule) + silence: the AGC's
    # +12 dB attack gain makes the cleaned frames measurably NOT the raw
    # ones, so every equality below has teeth.
    frames = [burst(0.4, 300, level=800), silence(0.2),
              burst(0.3, 500, level=800), silence(0.2)]
    ref = DenoiseStage(-10.0)  # local reference: the exact expected frames
    expected = [ref.feed(np.frombuffer(f, np.int16)).tobytes() for f in frames]

    builds: list[float] = []
    orig = daemon_mod.DenoiseStage
    daemon_mod.DenoiseStage = spy_denoise_stage(builds)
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
        states, pastes, logs = [], [], []
        sess = LiveSession(set_state=states.append, engine=eng,
                           paste=pastes.append, emit=lambda t: None,
                           end_silence_s=0.3, recorder=lambda: rec,
                           stream_vad=lambda: vad, gate=gate,
                           gate_match=lambda t: False, dbg=dbg,
                           denoise=True, agc_target_dbfs=-10.0,
                           log=logs.append)
        sess.press()
        consumed = wait_until(lambda: len(vad.frames_in) == len(frames))
        snap_ok = wait_until(rec.idle)
        with sess._raw_lock:
            ring = bytes(sess._raw_buf)
        # restart the session on the same object: constructor-per-session
        sess.release()
        sess.press()
        wait_until(lambda: len(builds) == 2, 1.0)
        sess.release()
    finally:
        daemon_mod.DenoiseStage = orig
    check("flag on: every frame was consumed", consumed and snap_ok)
    check("flag on: vad received exactly stage.feed(raw) for every frame",
          vad.frames_in == expected)
    check("flag on: cleaned frames differ from the raw ones (not a no-op)",
          expected != frames)
    check("flag on: the gate ring holds the cleaned frames, not the raw",
          ring == b"".join(expected) and ring != b"".join(frames))
    check("flag on: the stage got the configured agc_target_dbfs",
          builds[:1] == [-10.0])
    check("a fresh stage is constructed per session (restart)",
          builds == [-10.0, -10.0])
    teed = b""
    for chunk in sorted(dbg.root.rglob("chunk-*.wav")):
        with wave.open(str(chunk), "rb") as fh:
            teed += fh.readframes(fh.getnframes())
    check("the debug tee recorded RAW, not cleaned", teed == b"".join(frames))


def test_the_command_gate_is_armed_with_the_map_phrases_and_degrades_to_none_without_a_vosk_model():
    check("gate context is 0.50 s", LiveSession.GATE_CTX_S == 0.50)
    seen_engine: list[str] = []
    fake_engine = object()
    inits: list[tuple] = []

    class SpyGate:
        def __init__(self, engine, phrases=(), **kw) -> None:
            inits.append((engine, list(phrases)))

    cmap = types.SimpleNamespace(
        phrases=lambda: ["page down", "page up"])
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
    check("the gate is armed with the map's phrases",
          inits == [(fake_engine, ["page down", "page up"])] and gate is not None)
    check("the gate engine is the vosk one", seen_engine == ["vosk"])

    def boom(name, profile):
        raise RuntimeError("no vosk model")
    daemon_mod.get_engine = boom
    try:
        with contextlib.redirect_stderr(io.StringIO()) as err:
            degraded = make_command_gate(types.SimpleNamespace(), cmap)
    finally:
        daemon_mod.get_engine = orig_ge
    check("a missing vosk model degrades to None (router-only, one line)",
          degraded is None and "command gate unavailable" in err.getvalue())


# ------------------------------------- recorder file mode + pynput gate

def test_a_silent_source_logs_exactly_one_dead_input_line_naming_device_peak_and_seconds():
    # The recorder streams frames but the source delivers only digital
    # silence: one diagnostic line names it; every other shape stays
    # silent about it. The wpctl probe is patched for determinism.
    orig = daemon_mod.read_default_capture_source_name
    daemon_mod.read_default_capture_source_name = lambda: "USB Microphone Analog Stereo"
    try:
        sess, p = make_session([silence(0.05)] * 32, [])  # 1.6 s of nothing
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.1)
        sess.release()
        lines = "\n".join(p["logs"])
        check("dead input: silent source logs exactly one DEAD INPUT line",
              sum("DEAD INPUT" in s for s in p["logs"]) == 1)
        check("dead input: the line carries peak, seconds and device name",
              "peak 0/32767" in lines and "1.6 s" in lines
              and "USB Microphone Analog Stereo" in lines)
        check("dead input: the verdict changes no behavior",
              not p["pastes"] and not p["emitted"])

        sess, p = make_session([burst(0.4, 300), silence(0.35)]
                               + [silence(0.05)] * 20, ["x"])
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.15)
        sess.release()
        check("dead input: a session that heard speech never logs it",
              not any("DEAD INPUT" in s for s in p["logs"]))

        sess, p = make_session([silence(0.05)] * 8, [])  # 0.4 s: too short
        sess.press()
        wait_until(p["rec"].idle)
        time.sleep(0.1)
        sess.release()
        check("dead input: a sub-second silent arm logs nothing",
              not any("DEAD INPUT" in s for s in p["logs"]))

        sess, p = make_session([], [])  # dead recorder keeps its own shape
        sess.press()
        time.sleep(0.1)
        sess.release()
        check("dead input: a zero-frame session does not double-report",
              not any("DEAD INPUT" in s for s in p["logs"]))
    finally:
        daemon_mod.read_default_capture_source_name = orig


def test_the_single_mode_ptt_gate_ignores_key_auto_repeat_while_logically_down():
    events: list[str] = []
    t = Ptt(key="pause", on_press=lambda: events.append("press"),
            on_release=lambda: events.append("release"))
    on_press, on_release = t._press_release_callbacks("pause")
    on_press("pause")
    on_press("pause")  # auto-repeat while logically down: ignored
    on_release("pause")
    on_press("pause")
    check("the single-mode gate behaves as before", events == ["press", "release"])


for test in (test_live_pastes_without_release_in_order,
             test_release_flushes_mid_utterance_tail,
             test_three_utterances_paste_in_speech_order_and_the_release_tail_lands_last,
             test_an_empty_engine_result_reaches_neither_the_paste_nor_the_emit_sink,
             test_a_failing_paste_falls_back_to_the_emit_sink_with_the_whole_transcript,
             test_a_failed_paste_is_logged_as_counts_only,
             test_a_failed_paste_leaves_no_transcript_bytes_in_any_log_line,
             test_kill_teardown_discards_everything,
             test_a_failing_recorder_or_vad_factory_refuses_press_and_the_next_press_works,
             test_stream_mode_spawns_pw_record_onto_a_temp_wav_that_stop_unlinks,
             test_the_stream_recorder_absorbs_the_wav_header_and_delivers_every_pcm_byte,
             test_reaching_the_end_of_the_file_marks_the_stream_recorder_stopped,
             test_a_raw_stream_without_a_wav_header_passes_through_untouched,
             test_an_odd_frame_size_holds_back_the_half_sample_and_keeps_every_frame_even,
             test_drain_wav_header_returns_nothing_after_a_wav_header,
             test_drain_wav_header_hands_non_wav_bytes_back_as_data,
             test_a_file_mode_recorder_refuses_next_frame,
             test_stream_start_reaches_the_pw_record_lookup,
             test_a_tmpfs_file_destination_constructs_and_still_reaches_the_pw_record_lookup,
             test_file_mode_keeps_its_tmpfs_guard_on_non_tmpfs_dests,
             test_the_recorder_rereads_the_growing_wav_to_completion_and_marks_eof_when_the_writer_exits,
             test_stream_vad_padding_matches_trim,
             test_real_sherpa_pops_both_corpus_utterances_during_feed_and_flush_returns_the_mid_utterance_tail,
             test_a_corpus_utterance_pastes_while_the_session_is_still_open_with_the_real_vad,
             test_startup_diagnostics_names_the_running_interpreter_and_every_engines_availability_with_its_fix,
             test_the_live_ptt_readers_default_to_live_on_and_end_silence_1_5_without_a_ptt_table,
             test_a_ptt_table_with_live_true_is_honored,
             test_the_live_reader_raises_for_live_false_because_batch_mode_is_retired,
             test_the_live_reader_raises_for_a_non_boolean_value,
             test_an_end_silence_outside_the_documented_range_clamps_to_the_nearest_bound,
             test_an_end_silence_inside_the_documented_range_passes_unchanged,
             test_the_end_silence_reader_raises_for_a_non_numeric_value,
             test_the_vad_threshold_defaults_to_0_5,
             test_a_configured_vad_threshold_is_honored,
             test_a_vad_threshold_outside_the_documented_range_clamps_to_the_nearest_bound,
             test_the_vad_threshold_reader_raises_for_a_non_numeric_value,
             test_the_stream_vad_hands_the_configured_threshold_to_the_detector_builder,
             test_denoise_settings_default_to_off_and_clamp_the_agc_target_into_range,
             test_a_session_with_denoise_off_feeds_the_vad_the_recorder_frames_byte_identically,
             test_a_session_with_denoise_on_gives_the_vad_and_gate_only_cleaned_frames_while_the_tee_records_raw,
             test_the_command_gate_is_armed_with_the_map_phrases_and_degrades_to_none_without_a_vosk_model,
             test_a_silent_source_logs_exactly_one_dead_input_line_naming_device_peak_and_seconds,
             test_the_single_mode_ptt_gate_ignores_key_auto_repeat_while_logically_down):
    print(f"--- {test.__name__}")
    test()

live_threads = [t.name for t in threading.enumerate()
                if t.name.startswith("voicectl-live")]
check("no voicectl-live threads stranded", not live_threads)

print()
summary()
