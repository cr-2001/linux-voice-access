"""rawring.py — the bounded retained copy of the raw s16le stream.

One home for the mechanics the detection layers each repeated:
extend, drop-oldest past capacity, slice by session-absolute sample
position. Callers keep their storage and every rule above the mechanics:
vad's consumed-pointer duplication guard, the daemon's raw-lock
discipline, the rescuer's candidate-window clamps and None contract.
Feeds are whole s16le frames, so every offset stays sample-aligned.
"""
from __future__ import annotations


class RawRing:
    """A bounded raw-byte window addressed in session-absolute samples.

    Built around the caller's bytearray for the length of one call, so
    each site's threads, reset paths and tests keep reaching the same
    buffer. append() extends and drops the oldest past capacity;
    slice(from_sample, to_sample) answers in the same absolute
    coordinates, clamped to what is retained, b"" for empty or rolled-past
    spans - each caller
    layers its own "no truthful slice" decision on top.
    """

    def __init__(self, buf: bytearray, capacity_samples: int,
                 start: int = 0) -> None:
        self.buf = buf
        self.capacity = capacity_samples  # samples; the drop-oldest bound
        self.start = start                # absolute index of buf[0:2]
        self.fed = start + len(buf) // 2  # absolute index of the newest

    @property
    def end(self) -> int:
        """Exclusive absolute sample index one past the newest byte."""
        return self.start + len(self.buf) // 2

    def append(self, data: bytes) -> None:
        """One s16le chunk in; keep the newest capacity samples."""
        self.fed += len(data) // 2
        self.buf.extend(data)
        over = len(self.buf) - 2 * self.capacity
        if over > 0:
            del self.buf[:over]
        self.start = self.fed - len(self.buf) // 2

    def slice(self, from_sample: int, to_sample: int) -> bytes:
        clamped_from = max(from_sample, self.start)
        clamped_to = min(to_sample, self.end)
        if clamped_from >= clamped_to:
            return b""
        return bytes(self.buf[(clamped_from - self.start) * 2:(clamped_to - self.start) * 2])
