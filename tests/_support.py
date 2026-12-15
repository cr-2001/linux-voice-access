"""tests/_support.py — the harness every unit suite shares (VS-105).

WHAT: the PASS/FAIL `check()` line, the end-of-run `summary()`, the
`wait_until()` polling helper, and the two recorder/VAD doubles that a third
of the suites used to copy (VS-97 finding T2).

Run: suites import it plainly (`from _support import check, summary`):
`python tests/test_x.py` puts tests/ first on sys.path, so no package is
needed — tests/ stays without an __init__.py and the no-framework rule of
scripts/run_tests.sh holds.

Import purity: nothing here pulls the engine registry (numpy) at import time,
so a suite that only needs check() pays nothing extra. `pcm_float` is imported
inside FakeVad, the one place that turns PCM bytes into segment floats.
"""
from __future__ import annotations

import array
import time

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    """Print one check line and collect the name on failure for summary()."""
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def summary() -> None:
    """Close a suite: list every failed check and exit 1, else pass."""
    if FAILS:
        print(f"FAILED: {len(FAILS)} check(s):")
        for name in FAILS:
            print(f"  - {name}")
        raise SystemExit(1)
    print("ALL CHECKS PASSED")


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
    """Stands in for Recorder.stream(): frame() pops queued frames; while the
    session is open an empty queue yields b"" (what a silent live mic gives),
    after stop() it yields None (what a closed pipe gives). `starts`/`stops`
    count the seam calls, `idle()` says the queue ran dry, and `on_frame`,
    when given, runs on every frame() so a suite can advance the gate in the
    middle of a session (tests/test_lockgate.py)."""

    def __init__(self, frames=(), on_frame=None) -> None:
        self._q = list(frames)
        self.on_frame = on_frame
        self.stopped = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def frame(self) -> bytes | None:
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
    """Stands in for StreamVad WITHOUT bounds_out — segments still pop, but
    the daemon cannot slice a context, which is what keeps the gate seam
    unused in the suites that assert the gate stays out (tests/test_gate.py).

    A segment opens on a loud frame and closes once trailing silence reaches
    end_n samples: sherpa's min_silence rule in five lines. flush() closes an
    open segment at once. reset/feed/flush/close are counted, and every
    non-empty frame fed is kept byte-exact in frames_in (which shape did the
    reader hand over to the VAD?)."""

    def __init__(self, end_n: int) -> None:
        from voicectl.stt.engines import pcm_float  # numpy; lazy on purpose
        self._pcm_float = pcm_float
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
            return [self._pcm_float(bytes(self._cur))]
        return []

    def flush(self) -> list[float]:
        self.flushes += 1
        if self._open:
            self._open = False
            return self._pcm_float(bytes(self._cur))
        return []

    def close(self) -> None:
        self.closes += 1
