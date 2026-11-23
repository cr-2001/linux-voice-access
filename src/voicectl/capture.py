"""capture.py — press-to-talk capture to tmpfs (HS-76.2, DESIGN.md pipeline 2).

One `pw-record` child per session writes a 16 kHz mono s16le wav on tmpfs; the
device is held only while recording, and captured audio never reaches disk
(safety invariants). start() spawns, stop() finalizes and returns the path.
cap_s is a hard wall-clock limit — a lost keyup (X11 focus change eats keyup
events) may keep the mic open, so a monotonic watchdog kills after it.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

from .stt.engines import SAMPLE_RATE

_GRACE_S = 2.0  # SIGINT -> wait -> SIGKILL grace for a stubborn pw-record
FRAME_S = 0.16  # live-mode frame: 160 ms = 2560 samples s16le = 5120 bytes


def _drain_wav_header(fh) -> bytes:
    """Consume a RIFF/WAVE header from a binary stream positioned at its start;
    return any leading bytes that are PCM data after all. The stream spawn asks
    pw-record for raw s16le by extension (`.raw` → no wav container, host has
    pipewire ≥ 1.0), but a pw-record that insists on a header (pipewire tools
    write wav to stdout for "-") is absorbed here instead of delivering 44 bytes
    of RIFF as a click to the ASR. A stream that starts with raw PCM (no RIFF
    magic) is passed through untouched — degrades to working, not to garbage."""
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
    """One capture session: a wav path (file mode) or a pipe of s16le frames
    (stream mode, HS-76.5 live dictation). pw-record flushes the wav header on
    SIGINT, so stop() yields a readable file; the watchdog uses the same order.
    Stream mode never touches the filesystem: the audio goes pw-record -> pipe
    -> the caller's reader thread, so there is nothing to unlink and nothing
    that could outlive the process — no cap watchdog (session length is
    unbounded; per-segment force-end is the VAD's max_speech_duration)."""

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
        self.stopped = False
        self.capped = False

    @classmethod
    def stream(cls, frame_s: float = FRAME_S) -> "Recorder":
        """Live session recorder: pw-record -> stdout pipe, no file anywhere
        (HS-76.5). Read with frame() on one dedicated thread; end with stop()."""
        return cls(None, frame_s=frame_s)

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError(f"already recording to {self.dest or 'stdout pipe'}")
        if shutil.which("pw-record") is None:
            raise RuntimeError("pw-record not found — install pipewire-utils "
                               "(PipeWire is the host sound server)")
        if self.stream_mode:
            # s16le mono 16 kHz raw on stdout: pw-record picks the format from
            # the path extension (wav only for ".wav" or "-"), so the
            # extension-less /dev/stdout gets raw PCM. (/dev/stdout.raw was
            # tried first and is DEAD on any real host: files in /dev are not
            # user-creatable, pw-record exited at spawn, the pipe EOF'd to zero
            # frames and nothing was ever detected — 2026-11-23.) The
            # wav-header drain in _drain_wav_header stays as defense for
            # builds that default to wav.
            self._proc = subprocess.Popen(
                ["pw-record", f"--rate={SAMPLE_RATE}", "--channels=1",
                 "/dev/stdout"],
                stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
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
        blocking. Always an even byte count: a pipe read that ends mid-sample
        carries its last byte into the next frame, so the vad never sees half a
        sample (a half sample left at EOF is dropped — there is no next frame).
        None at end of stream — stop() (or a dead pw-record) closed the pipe;
        a short final chunk is returned before that."""
        if not self.stream_mode:
            raise RuntimeError("frame() is stream-mode only")
        proc = self._proc  # local: stop() may clear the attribute mid-frame
        if proc is None or proc.stdout is None:
            return None
        if self._first_frame:  # absorb a wav header if pw-record wrote one
            self._first_frame = False
            self._odd = _drain_wav_header(proc.stdout)
        chunk = proc.stdout.read(self.frame_n)
        if not chunk:  # EOF: close out; a stranded half sample would never join
            self._odd = b""
            self.stopped = True
            return None
        data = self._odd + chunk
        self._odd = b""
        if len(data) % 2:
            data, self._odd = data[:-1], data[-1:]
        return data

    def stop(self) -> Path | None:
        """File mode: finalize the capture and return the wav path; safe after
        the cap already killed pw-record — the (cap_s-long) file is still
        complete. Stream mode: end the stream (None) — pw-record gets SIGINT,
        the stdout pipe is closed, and a frame() blocked on the read returns.
        One stop per session, like file mode."""
        if self._proc is None:
            raise RuntimeError("not recording")
        self._kill()
        self._proc = None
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
            # Close the read end last: a reader blocked in frame() must wake
            # (EOF), and any samples pw-record flushed before dying are still
            # in the pipe buffer for that final read.
            self.stopped = True
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
        if from_cap:
            self._fire_cap()

    def _fire_cap(self) -> None:
        self.capped = True
        if self._on_cap is not None:
            try:
                self._on_cap(self.dest)
            except Exception as e:  # a raising callback must not die silently
                print(f"voicectl.capture: on_cap raised {e!r}", file=sys.stderr)
