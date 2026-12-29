"""Shared unit-suite helpers: wait_until(), loud(), the doubles, and the
spliced-take slicers.

Import with `from _support import wait_until, loud, FakeRec, FakeVad`; nothing
here pulls the numpy-backed engine registry at import time. Assertions live in
the test functions themselves under pytest.
"""

from __future__ import annotations

import array
import time
from pathlib import Path


def wait_until(pred, timeout: float = 5.0, poll: float = 0.005) -> bool:
    """Poll pred() every `poll` seconds until it is true or `timeout` passes.

    The deadline itself gets one last sample, so a condition that lands
    exactly at the end of the window still counts as reached.
    """
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(poll)
    return pred()


def loud(frame: bytes) -> bool:
    """The amplitude rule behind FakeVad: a frame with a sample over 2000."""
    return bool(frame) and max(abs(x) for x in array.array("h", frame)) > 2000


class FakeRec:
    """Stand-in for Recorder.stream(): frame() pops a queued frame, returns
    b"" while the session is open and the queue is empty, and None after
    stop(). starts/stops count the seam calls; on_frame, when set, runs on
    every frame() so a suite can advance state mid-session."""

    def __init__(self, frames=(), on_frame=None) -> None:
        self._q = list(frames)
        self.on_frame = on_frame
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def next_frame(self) -> bytes | None:
        if self.on_frame is not None:
            self.on_frame()
        if self._q:
            return self._q.pop(0)
        return None if self.stopped else b""

    def stop(self) -> None:
        self.stopped = True
        self.stops += 1

    def idle(self) -> bool:
        return not self._q


class FakeVad:
    """Stand-in for StreamVad WITHOUT bounds_out: segments pop, but the
    daemon cannot slice a context, which keeps the gate seam unused.

    A segment opens on a loud frame and closes once trailing silence reaches
    end_n samples (sherpa's min_silence rule); flush() closes an open
    segment at once. reset/feed/flush/close are counted and every non-empty
    fed frame is kept byte-exact in frames_in."""

    def __init__(self, end_n: int) -> None:
        from linux_voice_access.stt.engines import decode_pcm_int16_to_float  # numpy; lazy on purpose

        self._pcm_as_float = decode_pcm_int16_to_float
        self.end_n = end_n
        self._open = False
        self._cur = bytearray()
        self._sil = 0
        self.resets = 0
        self.flushes = 0
        self.closes = 0
        self.frames_in: list[bytes] = []

    def reset(self) -> None:
        self._open = False
        self._cur = bytearray()
        self._sil = 0
        self.resets += 1

    def in_utterance(self) -> bool:
        return self._open

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        self.frames_in.append(bytes(frame))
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
            return [self._pcm_as_float(bytes(self._cur))]
        return []

    def flush(self) -> list[float]:
        self.flushes += 1
        if self._open:
            self._open = False
            return self._pcm_as_float(bytes(self._cur))
        return []

    def close(self) -> None:
        self.closes += 1


TAKES = Path(__file__).resolve().parent / "audio" / "recordings" / "takes"


def take_clips(take_name: str) -> list[str]:
    """The spliced take's block source-clip names in timeline order, read
    from its paired sidecar (tests/audio/recordings/takes/)."""
    import tomllib

    doc = tomllib.loads((TAKES / f"{take_name}.toml").read_text())
    return [block["clip"] for block in doc["expected"]]


def take_block(take_name: str, clip_name: str) -> bytes:
    """One utterance block of a spliced take WAV as raw s16 mono bytes:
    the sidecar's block window, so the utterance carries its 2 s of
    session context on each side."""
    import tomllib
    import wave

    doc = tomllib.loads((TAKES / f"{take_name}.toml").read_text())
    block = next(e for e in doc["expected"] if e["clip"] == clip_name)
    with wave.open(str(TAKES / f"{take_name}.wav"), "rb") as reader:
        assert reader.getnchannels() == 1 and reader.getsampwidth() == 2, (
            f"{take_name}: s16 mono"
        )
        start = int(block["start_s"] * reader.getframerate())
        end = int(block["end_s"] * reader.getframerate())
        reader.setpos(start)
        return reader.readframes(end - start)


def take_utterance(take_name: str, clip_name: str) -> bytes:
    """One utterance of a spliced take as raw s16 mono bytes, starting at
    the sidecar's onset_s (the leading session-context pad trimmed off,
    the trailing pad kept): speech-first audio for chains that must not
    add silence."""
    import tomllib
    import wave

    doc = tomllib.loads((TAKES / f"{take_name}.toml").read_text())
    block = next(e for e in doc["expected"] if e["clip"] == clip_name)
    with wave.open(str(TAKES / f"{take_name}.wav"), "rb") as reader:
        onset_bytes = int(block["onset_s"] * reader.getframerate()) * reader.getsampwidth()
    return take_block(take_name, clip_name)[onset_bytes:]
