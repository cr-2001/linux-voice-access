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
    """One capture session -> one wav path. pw-record flushes the wav header on
    SIGINT, so stop() yields a readable file; the watchdog uses the same order."""

    def __init__(self, dest: Path, cap_s: float = 15.0, on_cap=None) -> None:
        """on_cap(dest): called on the watchdog thread the moment the hard cap
        ends the capture (the cap is the end of the session — callers should
        process the wav like a release). Never called by stop()."""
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
        self.capped = False

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError(f"already recording to {self.dest}")
        if shutil.which("pw-record") is None:
            raise RuntimeError("pw-record not found — install pipewire-utils "
                               "(PipeWire is the host sound server)")
        self._proc = subprocess.Popen(
            ["pw-record", f"--rate={SAMPLE_RATE}", "--channels=1", str(self.dest)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # threading.Timer sleeps on time.monotonic: wall-clock jumps can't skip
        # the cap. The callback is idempotent, so racing stop() is harmless.
        self._watchdog = threading.Timer(self.cap_s, self._kill, kwargs={"from_cap": True})
        self._watchdog.daemon = True
        self._watchdog.start()

    def stop(self) -> Path:
        """Finalize the capture and return the wav path. Safe after the cap
        already killed pw-record — the (cap_s-long) file is still complete."""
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
        if from_cap:
            self._fire_cap()

    def _fire_cap(self) -> None:
        self.capped = True
        if self._on_cap is not None:
            try:
                self._on_cap(self.dest)
            except Exception as e:  # a raising callback must not die silently
                print(f"voicectl.capture: on_cap raised {e!r}", file=sys.stderr)
