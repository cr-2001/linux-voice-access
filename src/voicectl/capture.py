"""capture.py — press-to-talk capture (HS-76.2, DESIGN.md pipeline 2).

One `pw-record` child per session writes a 16 kHz mono s16le wav: in file mode
into the tmpfs session dir (captured audio never reaches disk), in live/stream
mode into a plain temp wav that frame() tails as it grows (owner ruling
2026-11-23: no tmpfs guard for the live path). start() spawns, stop()
finalizes (and for stream mode unlinks).
cap_s is a hard wall-clock limit — a lost keyup (X11 focus change eats keyup
events) may keep the mic open, so a monotonic watchdog kills after it.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .stt.engines import SAMPLE_RATE

_GRACE_S = 2.0  # SIGINT -> wait -> SIGKILL grace for a stubborn pw-record
FRAME_S = 0.16  # live-mode frame: 160 ms = 2560 samples s16le = 5120 bytes
_POLL_S = 0.02  # stream frame(): wait-for-file-growth poll step; bounds the
                # latency added on top of pw-record's own write-flush cadence
                # (bench/verify_capture.py measures that cadence on the host)


def _drain_wav_header(fh) -> bytes:
    """Consume a RIFF/WAVE header from a binary stream positioned at its start;
    return any leading bytes that are PCM data after all. Stream mode tails the
    session wav from its first byte, so the 44-byte container header pw-record
    writes there is absorbed here instead of delivered to the ASR as a click.
    A stream that starts with raw PCM (no RIFF magic) is passed through
    untouched — degrades to working, not to garbage."""
    head = fh.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return head
    for _ in range(8):  # real files: one fmt + one data chunk; cap the walk
        chunk = fh.read(8)
        if len(chunk) < 8:
            return b""
        size = int.from_bytes(chunk[4:8], "little")
        if chunk[:4] == b"data":
            return b""  # everything after the data chunk header is PCM
        fh.read(size + size % 2)  # chunks are word-padded; unknown chunk: skip
    return b""


def _fs_type(path: Path) -> str:
    """fstype of the longest /proc/mounts mount-point prefix containing path
    ("" when nothing matched). Symlinks are resolved first so a link out of
    tmpfs cannot smuggle a write onto disk."""
    text = os.path.realpath(str(path))
    best_len, best_type = -1, ""
    for line in Path("/proc/mounts").read_text().splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        mount, fstype = fields[1], fields[2]
        if text == mount or text.startswith(mount.rstrip("/") + "/"):
            if len(mount) > best_len:
                best_len, best_type = len(mount), fstype
    return best_type


def tmpfs_dir() -> Path:
    """Capture scratch dir, mode 0700: $XDG_RUNTIME_DIR/voicectl — tmpfs on the
    Fedora host. Explicit fallbacks, first tmpfs wins: $XDG_RUNTIME_DIR,
    /run/user/<uid> (the XDG default), /tmp. RuntimeError when none is tmpfs —
    in this dev container /tmp is overlayfs, so refusal there is correct: a wav
    hitting disk would break the non-persistence invariant."""
    candidates: list[Path] = []
    env = os.environ.get("XDG_RUNTIME_DIR")
    if env:
        candidates.append(Path(env))
    candidates += [Path(f"/run/user/{os.getuid()}"), Path("/tmp")]
    for base in candidates:
        if _fs_type(base) == "tmpfs":
            d = base / "voicectl"
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            return d
    tried = ", ".join(f"{c} ({_fs_type(c) or 'not mounted'})" for c in candidates)
    raise RuntimeError(f"no tmpfs capture dir among {tried} — on the host "
                       "$XDG_RUNTIME_DIR is tmpfs; in a container mount one, "
                       "e.g. a tmpfs at $XDG_RUNTIME_DIR")


def next_wav(directory: Path) -> Path:
    """First unused session-NNNN.wav under directory; never overwrite an earlier
    take (pw-record would truncate it mid-VAD of the previous session)."""
    n = 0
    while True:
        n += 1
        p = directory / f"session-{n:04d}.wav"
        if not p.exists():
            return p


class Recorder:
    """One capture session: a wav path (file mode) or a temp session wav
    tailed as it grows (stream mode, HS-76.5 live dictation). pw-record
    flushes the wav header on SIGINT, so stop() yields a readable file; the
    watchdog uses the same order. Stream mode spawns pw-record EXACTLY like
    the already host-proven file mode (a real .wav path — pipes died on the
    host: libsndfile refuses wav-to-pipe) and frame() tails the file's data
    section while it grows; stop() SIGINTs pw-record and unlinks the wav.
    No cap watchdog in stream mode (session length is unbounded; per-segment
    force-end is the VAD's max_speech_duration)."""

    def __init__(self, dest: Path | None = None, cap_s: float = 15.0, on_cap=None,
                 frame_s: float = FRAME_S) -> None:
        """on_cap(dest): called on the watchdog thread the moment the hard cap
        ends the capture (the cap is the end of the session — callers should
        process the wav like a release). Never called by stop().
        dest=None (or Recorder.stream(...)) selects stream mode: cap_s and
        on_cap are file-mode-only — frame_s is the frame length frame()
        blocks for."""
        self.stream_mode = dest is None
        self.frame_n = max(1, int(round(frame_s * SAMPLE_RATE))) * 2  # s16le bytes
        if self.stream_mode:
            self.dest = None
        else:
            dest = Path(dest)
            fs = _fs_type(dest)
            if fs != "tmpfs":
                raise ValueError(f"capture dest {dest} is on filesystem {fs or 'unknown'!r}, "
                                 "not tmpfs (/proc/mounts tmpfs check — captured audio "
                                 "must never hit disk)")
            self.dest = dest
        self.cap_s = cap_s
        self._proc: subprocess.Popen | None = None
        self._watchdog: threading.Timer | None = None
        self._on_cap = on_cap
        self._first_frame = True
        self._odd = b""
        self._wav: Path | None = None   # stream mode: live temp wav being tailed
        self._fh = None                 # stream mode: read handle on _wav
        self.stopped = False
        self.capped = False

    @classmethod
    def stream(cls, frame_s: float = FRAME_S) -> "Recorder":
        """Live session recorder: pw-record -> temp .wav (default temp dir,
        honoring TMPDIR) -> frame() tails it (HS-76.5). Read with frame() on
        one dedicated thread; end with stop() — stop() unlinks the wav."""
        return cls(None, frame_s=frame_s)

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError(f"already recording to {self.dest or 'stdout pipe'}")
        if shutil.which("pw-record") is None:
            raise RuntimeError("pw-record not found — install pipewire-utils "
                               "(PipeWire is the host sound server)")
        if self.stream_mode:
            # Live capture = a plain temp .wav, written by the very pw-record
            # file-mode call that has worked on the host since B1 (libsndfile
            # picks the format from the ".wav" extension). Pipe designs died
            # on the host twice: "/dev/stdout" made libsndfile pick wav for a
            # pipe it rejects ("this file format does not support pipe
            # write"), and "-" means a different format per pipewire version.
            # mkstemp only fixes the name; pw-record truncates and owns the
            # write. frame() tails it; stop() unlinks. No tmpfs guard here
            # (owner ruling 2026-11-23) — the default temp dir is fine.
            fd, name = tempfile.mkstemp(prefix="vc-live-", suffix=".wav")
            os.close(fd)
            self._wav = Path(name)
            try:
                self._proc = subprocess.Popen(
                    ["pw-record", f"--rate={SAMPLE_RATE}", "--channels=1", name],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._fh = open(self._wav, "rb")
            except OSError:
                self._wav.unlink(missing_ok=True)
                self._wav = None
                raise
            return
        self._proc = subprocess.Popen(
            ["pw-record", f"--rate={SAMPLE_RATE}", "--channels=1", str(self.dest)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # threading.Timer sleeps on time.monotonic: wall-clock jumps can't skip
        # the cap. The callback is idempotent, so racing stop() is harmless.
        self._watchdog = threading.Timer(self.cap_s, self._kill, kwargs={"from_cap": True})
        self._watchdog.daemon = True
        self._watchdog.start()

    def frame(self) -> bytes | None:
        """Stream mode only: the next frame_s of s16le capture (~frame_n bytes),
        blocking until the tail of the growing session wav has advanced that
        far. Growth granularity is pw-record/sndfile's write-flush cadence; a
        poll every _POLL_S bounds the latency added on top of it, and
        bench/verify_capture.py measures the real number on the host. Always
        an even byte count: a short read that ends mid-sample carries its last
        byte into the next frame, so the vad never sees half a sample (a half
        sample left at EOF is dropped — there is no next frame).
        None at end of stream — stop() (or a dead pw-record) ended the file
        and the remainder drained; a short final chunk is returned before that."""
        if not self.stream_mode:
            raise RuntimeError("frame() is stream-mode only")
        fh = self._fh      # locals: stop() may clear the attributes mid-frame
        proc = self._proc
        if fh is None or proc is None:
            return None
        while self._first_frame:  # pw-record's wav header (RIFF/fmt/data, 44
            avail = self._avail(fh)  # B for s16le mono) lands in one buffered
            if avail >= 44 or proc.poll() is not None:  # write; drain only a
                self._odd = _drain_wav_header(fh)       # complete header, never
                self._first_frame = False               # a half-seen RIFF magic
            else:
                time.sleep(_POLL_S)
        while len(self._odd) < self.frame_n:
            try:
                chunk = fh.read(self.frame_n - len(self._odd))
            except (OSError, ValueError):  # stop() closed the handle mid-read
                chunk = b""
            if chunk:
                self._odd += chunk
                continue
            if proc.poll() is not None:
                tail = fh.read(self.frame_n - len(self._odd))  # one final read
                if tail:                     # after exit everything it wrote is
                    self._odd += tail        # visible; then the stream ends
                    continue
                break
            time.sleep(_POLL_S)
        if not self._odd:
            self.stopped = True
            return None
        data, self._odd = self._odd, b""
        if len(data) % 2:
            data, self._odd = data[:-1], data[-1:]
        return data

    @staticmethod
    def _avail(fh) -> int:
        """Bytes between the handle's position and the file's current size."""
        return max(0, os.fstat(fh.fileno()).st_size - fh.tell())

    def stop(self) -> Path | None:
        """File mode: finalize the capture and return the wav path; safe after
        the cap already killed pw-record — the (cap_s-long) file is still
        complete. Stream mode: end the stream (None) — pw-record gets SIGINT,
        a frame() blocked in its poll loop sees the exit, drains the last
        flushed bytes (the unlinked-but-open file stays readable), and the
        session wav is closed and unlinked here.
        One stop per session, like file mode."""
        if self._proc is None:
            raise RuntimeError("not recording")
        self._kill()
        self._proc = None
        if self.stream_mode:
            fh, self._fh = self._fh, None
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            wav, self._wav = self._wav, None
            if wav is not None:
                try:
                    wav.unlink()
                except FileNotFoundError:
                    pass
        return self.dest

    def _kill(self, from_cap: bool = False) -> None:
        if self._watchdog is not None:
            self._watchdog.cancel()
            self._watchdog = None
        proc = self._proc
        if proc is None or proc.poll() is not None:
            if from_cap and self._on_cap:      # stop() raced us: file still final
                self._fire_cap()
            return
        try:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=_GRACE_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=_GRACE_S)
        except ProcessLookupError:  # died between poll() and send_signal()
            pass
        if self.stream_mode:
            # The reader's read end is a regular file, not a pipe: a frame()
            # blocked in its poll loop wakes because pw-record has exited
            # (poll() != None) and drains whatever was flushed before death.
            # stop() closes the handle and unlinks; a frame() racing stop()
            # treats the closed handle as end of stream.
            self.stopped = True
        if from_cap:
            self._fire_cap()

    def _fire_cap(self) -> None:
        self.capped = True
        if self._on_cap is not None:
            try:
                self._on_cap(self.dest)
            except Exception as e:  # a raising callback must not die silently
                print(f"voicectl.capture: on_cap raised {e!r}", file=sys.stderr)
