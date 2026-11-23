#!/usr/bin/env python
"""tests/test_live.py — HS-76.5 live segment-wise dictation, synthetic proof.

Run:  .venv/bin/python tests/test_live.py   (plain script, no framework,
matching the bench style — the repo venv is enough: no sherpa, no mic, no X)

The container has no microphone, no pw-record and no sherpa_onnx, so the real
VAD/recorder cannot run here; a fake-VAD unit proof is the contract fallback.
What is exercised is the real production code — the LiveSession state machine
(reader thread -> StreamVad -> queue -> worker -> paste), Recorder.frame()'s
stream transport (header drain, odd-byte carry, EOF), and StreamVad._pop()'s
pad/index arithmetic — driven by synthetic s16le 16 kHz PCM (sine bursts for
"speech", zeros for silence) and fakes only where hardware would be.

Proven:
  1. a segment pastes WITHOUT a release, right after its end-silence,
  2. pastes land in speech order, each with the joining trailing space,
  3. release flushes a mid-utterance tail before returning,
  4. an empty engine result pastes nothing; a paste failure falls back to the
     emit sink with count-only logs and never logs transcript bytes,
  5. teardown kills the stream, discards queued audio, and nothing pastes,
  6. Recorder frame transport: wav header absorbed, raw stream passed, odd
     byte carried, EOF -> None, file mode refuses frame(),
  7. StreamVad padding math matches Vad.trim's rule on the raw stream,
  8. [ptt] live / end_silence_s parse with the documented defaults and clamp,
  9. the non-live path is untouched: file-mode guards, the pre-HS-76.5
     Recorder/press gates behave exactly as before.
"""
from __future__ import annotations

import array
import io
import math
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voicectl.capture import FRAME_S, Recorder, _drain_wav_header
from voicectl.daemon import LiveSession
from voicectl.ptt import Ptt, ptt_end_silence_s, ptt_live
from voicectl.stt.engines import SAMPLE_RATE, pcm_float
from voicectl.vad import PAD_S, StreamVad

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def wait_until(pred, timeout: float = 5.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.005)
    return False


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

def loud(frame: bytes) -> bool:
    return bool(frame) and max(abs(x) for x in array.array("h", frame)) > 2000


class FakeRec:
    """Stands in for Recorder.stream(): frame() pops queued frames; while the
    session is open an empty queue yields b"" (what a silent live mic gives),
    after stop() it yields None (what a closed pipe gives)."""

    def __init__(self, frames=()) -> None:
        self._q = list(frames)
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def frame(self) -> bytes | None:
        if self._q:
            return self._q.pop(0)
        return None if self.stopped else b""

    def stop(self) -> None:
        self.stopped = True
        self.stops += 1

    def idle(self) -> bool:
        return not self._q


class FakeVad:
    """Stands in for StreamVad: a segment opens on a loud frame and closes
    once trailing silence reaches end_n samples — sherpa's min_silence rule
    in five lines. flush() closes an open segment at once."""

    def __init__(self, end_n: int) -> None:
        self.end_n = end_n
        self._open = False
        self._cur = bytearray()
        self._sil = 0
        self.resets = 0
        self.flushes = 0
        self.closes = 0

    def reset(self) -> None:
        self._open = False
        self._cur = bytearray()
        self._sil = 0
        self.resets += 1

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        if loud(frame):
            if not self._open:
                self._open, self._cur = True, bytearray()
            self._cur.extend(frame)
            self._sil = 0
            return []
        if not self._open:
            return []
        self._sil += len(frame) // 2
        if self._sil >= self.end_n:
            self._open = False
            return [pcm_float(bytes(self._cur))]
        return []

    def flush(self) -> list[float]:
        self.flushes += 1
        if self._open:
            self._open = False
            return pcm_float(bytes(self._cur))
        return []

    def close(self) -> None:
        self.closes += 1


class StubEngine:
    """transcribe((sr, samples)) -> the next scripted text; optional gate so
    a test can hold the worker inside transcribe() (kill-switch proof)."""

    def __init__(self, texts, gate=None, entered=None) -> None:
        self._texts = iter(texts)
        self._gate = gate
        self._entered = entered
        self.rates: list[int] = []

    def transcribe(self, source) -> str:
        sr, samples = source
        self.rates.append(sr)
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

def t_live_pastes_without_release_in_order():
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


def t_release_flushes_mid_utterance_tail():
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


def t_order_across_three_utterances():
    frames = [burst(0.3, 300), silence(0.35)] * 3 + [burst(0.3, 700)]
    sess, p = make_session(frames, ["a", "b", "c", "tail"])
    sess.press()
    check("three utterances paste in speech order",
          wait_until(lambda: len(p["pastes"]) == 3)
          and p["pastes"] == ["a ", "b ", "c "])
    sess.release()
    check("whole session reads joined, in order",
          "".join(p["pastes"]) == "a b c tail ")


def t_empty_segment_and_paste_failure():
    sess, p = make_session([burst(0.4, 300), silence(0.35)], [""])
    sess.press()
    wait_until(p["rec"].idle)
    time.sleep(0.15)
    sess.release()
    check("empty engine result pastes nothing", not p["pastes"] and not p["emitted"])

    def bad_paste(text: str) -> None:
        raise RuntimeError("xclip: no DISPLAY")
    sess, p = make_session([burst(0.4, 300), silence(0.35)], ["secret words"],
                           paste=bad_paste)
    sess.press()
    ok = wait_until(lambda: bool(p["emitted"]))
    sess.release()
    check("paste failure falls back to the emit sink",
          ok and p["emitted"] == ["secret words"])
    lines = "\n".join(p["logs"])
    check("paste failures are logged count-only",
          any("live paste failed" in s for s in p["logs"])
          and any("1 paste failure(s)" in s for s in p["logs"]))
    check("no transcript bytes in any log line", "secret words" not in lines)


def t_kill_teardown_discards_everything():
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


def t_press_failure_then_recovery():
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


# --------------------------------------------- Recorder stream transport

def wavish(pcm: bytes) -> bytes:
    """A pw-record-shaped wav stream: RIFF/WAVE + fmt(16) + data headers."""
    return (b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVE"
            + b"fmt " + (16).to_bytes(4, "little") + bytes(16)
            + b"data" + len(pcm).to_bytes(4, "little") + pcm)


def fake_stream_recorder(payload: bytes, frame_n: int) -> Recorder:
    """A started stream Recorder over a BytesIO 'pipe' (no pw-record here):
    exercises the real frame()/header-drain/EOF code."""
    rec = object.__new__(Recorder)
    rec.stream_mode, rec._first_frame, rec._odd = True, True, b""
    rec.frame_n, rec.stopped = frame_n, False
    rec._proc = types.SimpleNamespace(stdout=io.BytesIO(payload))
    return rec


def t_recorder_frame_transport():
    raw = bytes((i * 7) % 256 for i in range(3000))
    rec = fake_stream_recorder(wavish(raw), 1024)
    got = b"".join(iter(lambda: rec.frame(), None))
    check("wav header absorbed, all pcm bytes through", got == raw)
    check("EOF marks the stream stopped", rec.stopped)
    rec = fake_stream_recorder(raw, 1024)  # no header: raw stream passes through
    check("raw stream passes untouched",
          b"".join(iter(lambda: rec.frame(), None)) == raw)
    rec = fake_stream_recorder(raw, 999)  # odd frame: samples never split
    sizes = [len(f) for f in iter(lambda: rec.frame(), None)]
    check("odd reads carry the half sample, frames stay even",
          all(s % 2 == 0 for s in sizes) and sum(sizes) == len(raw))
    check("_drain_wav_header returns nothing after a wav header",
          _drain_wav_header(io.BytesIO(wavish(raw))) == b"")
    check("_drain_wav_header hands non-wav bytes back as data",
          _drain_wav_header(io.BytesIO(raw)) == raw[:12])
    fm = object.__new__(Recorder)
    fm.stream_mode = False
    try:
        fm.frame()
        check("file-mode Recorder refuses frame()", False)
    except RuntimeError:
        check("file-mode Recorder refuses frame()", True)
    # both start paths run, in order, headless (pw-record absent -> RuntimeError):
    try:
        Recorder.stream().start()
        check("stream start reaches the pw-record lookup", False)
    except RuntimeError as e:
        check("stream start reaches the pw-record lookup", "pw-record" in str(e))
    from voicectl.capture import _fs_type
    tmpfs_like = [d for d in ("/dev/shm",) if _fs_type(Path(d)) == "tmpfs"]
    if tmpfs_like:  # a tmpfs dest must construct, then fail at pw-record
        r = Recorder(Path(tmpfs_like[0]) / "voicectl-test-session-0001.wav")
        try:
            r.start()
            check("file-mode start untouched (pw-record lookup runs)", False)
        except RuntimeError as e:
            check("file-mode start untouched (pw-record lookup runs)",
                  "pw-record" in str(e))
    check("file mode keeps its tmpfs guard on non-tmpfs dests",
          _fs_type(Path("/tmp")) == "tmpfs"
          or _raises_valueerror_on_file_dest())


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


def t_stream_vad_padding_matches_trim():
    sv = object.__new__(StreamVad)  # no sherpa here: the _pop math is the subject
    sv.end_silence_s = 0.8
    sv._cfg = (0.5, 0.25, 15.0)
    sv._det = FakeDetector()
    sv._built_end = 0.8
    sv._raw, sv._consumed, sv._part = bytearray(), 0, b""
    raw = bytes((i * 11) % 256 for i in range(60000))  # 30 s of deterministic "pcm"
    segs: list[list[float]] = []
    for frame in chunked(raw, int(FRAME_S * SAMPLE_RATE) * 2):
        segs.extend(sv.feed(frame))
    check("segment popped exactly once", len(segs) == 1)
    pad = int(PAD_S * SAMPLE_RATE)
    lo, hi = 8000 - pad, min(sv._det.total, 8000 + 8000 + pad)
    check("segment audio = [start-PAD, end+PAD] of the raw stream (Vad.trim rule)",
          segs[0] == pcm_float(raw[2 * lo:2 * hi]))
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
          len(seg) == 1 and seg[0] == pcm_float(raw2))


# ---------------------------------------------------------- [ptt] live config

def t_live_config():
    def cfg(text: str) -> Path:
        f = Path(tempfile.mkstemp(suffix=".toml")[1])
        f.write_text(text)
        return f
    none = Path(tempfile.mkdtemp()) / "absent.toml"
    check("[ptt] live defaults to True", ptt_live(none) is True)
    check("end_silence_s defaults to 1.5", ptt_end_silence_s(none) == 1.5)
    check("live = false honored", ptt_live(cfg("[ptt]\nlive = false\n")) is False)
    check("end_silence_s below 0.8 clamps up",
          ptt_end_silence_s(cfg("[ptt]\nend_silence_s = 0.2\n")) == 0.8)
    check("end_silence_s above 3.0 clamps down",
          ptt_end_silence_s(cfg("[ptt]\nend_silence_s = 9.0\n")) == 3.0)
    check("end_silence_s in range passes",
          ptt_end_silence_s(cfg("[ptt]\nend_silence_s = 2.25\n")) == 2.25)
    try:
        ptt_live(cfg('[ptt]\nlive = "yes"\n'))
        check("live non-boolean raises", False)
    except ValueError:
        check("live non-boolean raises", True)
    try:
        ptt_end_silence_s(cfg('[ptt]\nend_silence_s = "1.5"\n'))
        check("end_silence_s non-numeric raises", False)
    except ValueError:
        check("end_silence_s non-numeric raises", True)


# -------------------------------------------- non-live pynput gates intact

def t_ptt_gates_unchanged():
    events: list[str] = []
    p = Ptt(key="pause", on_press=lambda: events.append("press"),
            on_release=lambda: events.append("release"), mode="hold")
    on_press, on_release = p._handlers("pause")
    on_press("pause")
    on_press("pause")  # auto-repeat: one press callback
    on_release("pause")
    on_release("pause")  # duplicate release: one release callback
    check("hold mode gate unchanged", events == ["press", "release"])
    events.clear()
    t = Ptt(key="pause", on_press=lambda: events.append("press"),
            on_release=lambda: events.append("release"), mode="toggle")
    on_press, on_release = t._handlers("pause")
    on_press("pause")
    on_press("pause")  # auto-repeat while logically down: ignored
    on_release("pause")
    on_press("pause")
    check("toggle mode gate unchanged", events == ["press", "release"])


for test in (t_live_pastes_without_release_in_order,
             t_release_flushes_mid_utterance_tail,
             t_order_across_three_utterances,
             t_empty_segment_and_paste_failure,
             t_kill_teardown_discards_everything,
             t_press_failure_then_recovery,
             t_recorder_frame_transport,
             t_stream_vad_padding_matches_trim,
             t_live_config,
             t_ptt_gates_unchanged):
    print(f"--- {test.__name__}")
    test()

live_threads = [t.name for t in threading.enumerate()
                if t.name.startswith("voicectl-live")]
check("no voicectl-live threads stranded", not live_threads)

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
