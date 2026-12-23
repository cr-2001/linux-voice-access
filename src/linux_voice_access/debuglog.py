"""debuglog.py — opt-in debug capture writer: mic audio + engine input + events.

Privacy: the default is off, and off is a total no-op — transcripts and
captured audio are never persisted in a normal run. With ``enabled=True`` (the
daemon's ``--debug`` flag) the owner has asked for the opposite for that run:
the bytes the pipeline actually saw are written under one session directory so
a later analysis pass can line up what the detector fired on with what the
engine heard. Transcript bytes appear only in ``events.jsonl`` — that file is
the single place anything the speaker said is ever written, and it is written
only here. The one other file a session writes (``atspi-<sid>-<g>.jsonl``, the
node dump) holds the application's own element names and paths, never
transcript text.

This module only WRITES; nothing is read back — the analyzer that reads these
files is separate code. The layout below is the contract between the two, and
it is fixed:

    <root>/run-YYYYMMDDTHHMMSS.log        the run's whole stderr — daemon lines AND
                                          helper children's
    <root>/session-YYYYMMDDTHHMMSS/       (root: $LINUX_VOICE_ACCESS_DEBUG_DIR or debug-captures/)
      chunk-000.wav, chunk-001.wav ...    continuous capture, 16 kHz mono s16le
      seg-g3.wav                          exact samples handed to transcribe()
      events.jsonl                        one JSON object per line, flushed each line
      atspi-s3-g7.jsonl                   one named-activation command's tree:
                                          probe --dump-nodes lines, element names only
    <root>/orphan-events.jsonl            same line shape, the press-time events

``orphan-events.jsonl`` exists because the daemon's press decision happens
before any session directory does: a press the screen-lock guard refuses has no
``events.jsonl`` to be written to, and silently dropping it made a wedged
daemon indistinguishable from an unused one. Only the press-time events named
in ``SESSIONLESS`` are recorded there — any other event with no session open is
a stale call from a session that has ended, and stays dropped as before. The
analyzer walks session directories only, so orphans are for ``grep``/``jq``.

Global sample positions are the truth (never seconds, never bytes): chunk N
covers global samples ``[N*CHUNK_SAMPLES, (N+1)*CHUNK_SAMPLES)``, and every
``sample``/``start_sample``/``end_sample`` field refers to that same counter.

Chunk wavs are opened with placeholder RIFF sizes (0xFFFFFFFF) that are
patched on rotation and at session close, so a killed process leaves the chunk
it was writing with wrong sizes and an intact payload — every reader must
tolerate that by finding the ``data`` chunk-id and reading to EOF (tolerating a
truncated final sample). Closed files carry correct sizes, so a plain
``wave.open`` works on them.

Threading: one writer. The live reader thread calls ``frame()``; the same
thread (or the worker, but in practice one at a time) calls ``event()`` and
``segment_file()``. Only line-granular appends are atomic-ish (O_APPEND plus a
flush per line), which is all the contract needs — no lock, because adding one
would serialize the capture path for a debug feature.
"""

from __future__ import annotations

import contextlib
import json
import os
import struct
import sys
import threading
from datetime import datetime, UTC
from pathlib import Path
from typing import BinaryIO, Literal, TextIO

from .stt.engines import SAMPLE_RATE  # lazy-engine module: stdlib-only import

# Repo root: src/linux_voice_access/debuglog.py -> parents[2]; same rule as daemon.py.
_REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_CHUNK_S = 300
# Samples per continuous chunk at the mic rate (5 min by default). Per-instance
# copies of this are ``DebugLog._chunk_samples`` — the rotation boundary tests
# inject small values into (chunk_s is whole seconds, so it cannot express a
# 240-sample chunk).
CHUNK_SAMPLES = DEFAULT_CHUNK_S * SAMPLE_RATE
# Sessionless events land here, in the capture root (see the module contract).
ORPHAN_EVENTS = "orphan-events.jsonl"
# ... and only these events may be recorded that way: the daemon's press
# decision, its spoken-wake equivalent (a wake attempt needs no session
# directory to be refused), and the screen-lock guard's account of them,
# happen before any session directory exists. Any other event with no
# session open is a stale
# call from a finished session, and dropping it is the documented behavior
# the capture tests pin — a leftover sid-carrying line must not start
# appearing beside the sessions it describes.
SESSIONLESS = frozenset({"press", "wake", "locked"})

# The events.jsonl contract: event name -> exactly the extra fields it may
# carry. Unused fields are omitted from the line (e.g. a paste delivery has no
# cmd/action), which is why only the NAMES are enforced, not their presence.
EVENTS: dict[str, tuple[str, ...]] = {
    "session_open": ("sid", "mode", "live", "cfg"),
    "vad_onset": ("sid", "g", "sample"),
    "vad_offset": ("sid", "g", "sample", "emitted", "why"),
    "segment_emit": ("sid", "g", "start_sample", "end_sample", "pad_applied", "file"),
    "recorder_eof": ("sid", "frames", "zero_frames"),
    # dead_input: the recorder delivered frames but every sample sat at
    # digital silence — a muted or mis-routed default source, diagnosable
    # after the fact. Counts, duration, peak and the source name only — no
    # audio, no text.
    "dead_input": ("sid", "frames", "samples", "peak", "duration_s", "device"),
    "transcribe": ("sid", "g", "ms", "chars", "text"),
    # overview: the probe outcome on dictation routes (focused class + the
    # kwin activeEffects list or the probe failure) — no audio, no transcript
    # reason: the paste-gate refusal line's named reason, present only
    # on route=paste_refused — which object verdict stopped the paste
    "deliver": (
        "sid",
        "g",
        "route",
        "cmd",
        "action",
        "target",
        "app",
        "error",
        "overview",
        "reason",
    ),
    # named activation: the window choice and the name resolution must be
    # checkable from events.jsonl alone. app is the focused identity as
    # deliver read it; query is the normalized argument phrase the resolver
    # received (this file already records transcribe.text); verdict is ONE
    # (the route ended with an answer and fired nothing: a focus, or a
    # listing) | AMBIG | NONE | FIRED | REFUSED (destructive-name blocklist
    # or never-permit catalog) | ARMED (a tier-2 name, shown for
    # confirmation, nothing fired) | ERROR; nodes is the elements the
    # resolver could see, walked the nodes the walk touched, ms the walk
    # time, truncated whether the node cap or the time budget cut it; file
    # is the per-command node dump (atspi-<sid>-<g>.jsonl) whose lines are
    # the --dump-nodes line schema; detail is the outcome in the app's own
    # element names. The open lane adds, only when it ran: selection_count
    # (post-selection readback, null = unreadable), key ("Return" or null),
    # open_note (skip reason or null).
    "atspi": (
        "sid",
        "g",
        "app",
        "query",
        "verdict",
        "nodes",
        "walked",
        "ms",
        "truncated",
        "file",
        "detail",
        "selection_count",
        "key",
        "open_note",
    ),
    # confirmation lane: one line per outcome of the one live arm — ARMED /
    # FIRED / FAILED / CANCELLED / CLEARED / EXPIRED / NOT_ARMED — so an
    # action that never happened (or happened late) is explainable from
    # events.jsonl alone. Counts and fixed words only: `outcome` is that
    # verb, `kind` which lane armed it (click | command | paste), `label`
    # the blocklist word it matched or "paste" (an app word, never the
    # speaker's), `app` the focused identity, `chars` the paste length,
    # `error` the surface or revalidation failure. The panel's shown
    # strings are transient and never reach this file.
    "confirm": ("sid", "g", "outcome", "kind", "label", "app", "chars", "error"),
    # screen-lock guard: one line per refusal, so a vanished utterance is
    # explainable from events.jsonl alone. action: "refuse" (a press that
    # never opened a session), "abort" (a live session torn down
    # mid-session), "blocked" (a delivery route stopped before any
    # injection), or "rearm" (the daemon re-opened a refused/aborted
    # voice-detection session on a confirmed unlock — the success line; a
    # refused rearm writes none); reason is the decision token
    # (lockgate.REASONS) for a refusal, omitted for "rearm"; route is the
    # caller (press/live/rescue/command/dictation) — "unlock" for the rearm
    # line; poll is the cached loginctl answer (true/false, null = unknown);
    # wm_class only where that route consulted the focused window. No audio,
    # no transcript.
    "locked": ("sid", "g", "action", "reason", "route", "poll", "wm_class"),
    # press-arrival telemetry: one line per toggle press that reached the
    # daemon
    # with the screen-lock guard wired, allowed OR refused — the only
    # proof of whether a press got there at all. There is no session yet at
    # press time, so this is the event that lands in orphan-events.jsonl.
    "press": ("poll", "wm_class", "allowed", "reason"),
    # wake: the spoken-wake gate decision (VS-35) — same shape as press:
    # the guard reads it made, and a refusal happened with a session open
    # or not, the line must land either way.
    "wake": ("poll", "wm_class", "allowed", "reason"),
    "worker_died": ("sid", "error"),
    # energy rescue: positions and the matched MAP PHRASE only — command
    # text or null, never audio, never user-decoded text
    "rescue_burst": ("sid", "start_sample", "stop_sample", "held_s", "released_by"),
    # reason: "vad_overlap" (an emitted segment claimed the burst) or
    # "speech_mode" (toggle-mode dictation)
    "rescue_suppress": ("sid", "burst_start", "burst_end", "reason"),
    "rescue_decode": ("sid", "g", "fired", "reason", "phrase"),
    # one-utterance-one-command guard: a word-length segment skipped because
    # a rescue already delivered that audio (reason "delivered"); or a
    # transcription-length toggle segment whose GATE branch was skipped and
    # which was transcribed instead (reason "speech_mode")
    "segment_skip": ("sid", "g", "reason", "start_sample", "end_sample"),
    "session_close": ("sid", "frames", "segments"),
}

# RIFF header with placeholder sizes: RIFF size, then the data chunk size, both
# 0xFFFFFFFF until close() patches them. 44 bytes, PCM s16le mono at SAMPLE_RATE.
_HDR = struct.pack(
    "<4sI4s4sIHHIIHH4sI",
    b"RIFF",
    0xFFFFFFFF,
    b"WAVE",
    b"fmt ",
    16,
    1,
    1,
    SAMPLE_RATE,
    SAMPLE_RATE * 2,
    2,
    16,
    b"data",
    0xFFFFFFFF,
)


def resolve_root() -> Path:
    """Where session capture dirs live: $LINUX_VOICE_ACCESS_DEBUG_DIR, else <repo>/debug-captures.
    Never creates anything."""
    env = os.environ.get("LINUX_VOICE_ACCESS_DEBUG_DIR")
    if env:
        return Path(env).expanduser()
    return _REPO_ROOT / "debug-captures"


def _now_iso_ms() -> str:
    """UTC ISO-8601 with milliseconds, e.g. 2026-11-23T12:00:00.482Z. Timestamps
    are informational; sample positions are the truth."""
    now = datetime.now(UTC)
    return f"{now:%Y-%m-%dT%H:%M:%S}.{now.microsecond // 1000:03d}Z"


class _WavWriter:
    # Unbuffered, placeholder sizes until close(): a killed process loses
    # nothing beyond the frame it was inside, which is why the reader tolerates
    # placeholder RIFF sizes. close() patches both size fields.

    def __init__(self, path: Path) -> None:
        self.path = path
        # close() sets None; the idempotent-close guard below reads it.
        self._wav_file: BinaryIO | None = path.open("wb", buffering=0)
        self._wav_file.write(_HDR)
        self._bytes = 0

    def write(self, payload: bytes) -> None:
        # A closed writer takes no frames: the caller rotates to a fresh one.
        assert self._wav_file is not None
        self._wav_file.write(payload)
        self._bytes += len(payload)

    @property
    def samples(self) -> int:
        return self._bytes // 2

    def close(self) -> None:
        if self._wav_file is None:  # idempotent: rotation and close_session can both run
            return
        self._wav_file.seek(4)
        self._wav_file.write(struct.pack("<I", 36 + self._bytes))  # RIFF chunk size
        self._wav_file.seek(40)
        self._wav_file.write(struct.pack("<I", self._bytes))  # data chunk size
        self._wav_file.close()
        self._wav_file = None


class DebugLog:
    """Capture writer for one debug run; see the module contract above.

    ``enabled=False`` (the daemon default) is a total no-op: no path is ever
    touched, every method returns immediately, so a normal run changes nothing.
    Name validation in ``event()`` is the one thing that runs even when
    disabled — a typo in an event name or field is a bug in the caller, and it
    should die at the call site in a test run instead of silently vanishing.

    ``open_session`` starts a session directory and chunk-000; ``frame()`` tees
    raw s16le frames into the chunk stream; ``segment_file()`` writes the exact
    samples handed to the engine; ``close_session`` patches/closes the open
    chunk and resets state so the instance can open the next session.
    ``frame()``/``segment_file()`` outside an open session are ignored rather
    than raising: losing one debug line must never take the capture path (or
    the paste worker) down with it. ``event()`` outside an open session is NOT
    ignored for the press-time events in ``SESSIONLESS``: they go to
    ``<root>/orphan-events.jsonl``, because a press that never started
    anything is exactly the event the owner needs to see. Any other event with
    no session open is a stale call and is dropped. An orphan write that fails
    (read-only root) is reported once on stderr and never raises: the caller
    is a trigger door's thread.
    """

    def __init__(
        self, root: Path | None = None, enabled: bool = False, chunk_s: int = DEFAULT_CHUNK_S
    ) -> None:
        self.enabled = enabled
        self.root = Path(root) if root is not None else resolve_root()
        self._chunk_samples = max(1, int(chunk_s)) * SAMPLE_RATE
        # Session state (all reset by close_session):
        self.sid: str | None = None
        self.dir: Path | None = None
        self.frames = 0  # frames delivered this session
        self.samples_written = 0  # global sample position this session
        self.segments = 0  # segment files written this session
        self._sid_seq = 0  # per-run counter behind sid ("s1", "s2", ...)
        self._pos_in_chunk = 0
        self._chunk_index = 0
        self._chunk: _WavWriter | None = None
        self._events = None
        # Sessionless event line (orphan-events.jsonl): one append handle per
        # DebugLog, opened on the first orphan, kept for the life of the run —
        # these events have no session to close them. Cleared to False once a
        # write fails, so a dead filesystem costs one warning, not one per
        # press.
        # None = not opened yet, False = disabled after a write failure.
        self._orphans: TextIO | Literal[False] | None = None
        # write_text() failure already reported? One stderr line per run, the
        # same courtesy the orphan handle gives a dead filesystem.
        self._text_warned = False
        # start_run_log() state: (path, saved_stderr_fd, pipe_read_fd, file,
        # pump_thread) while the tee is live; None otherwise.
        self._run_log: tuple[Path, int, int, BinaryIO, threading.Thread] | None = None
        # Ambient fields merged into every event before explicit fields
        # (daemon.py sets {"sid","g"} around a deliver call, the only seam
        # where the segment context is not a local). Cleared by the owner.
        self.context: dict[str, object] = {}

    # --- session ----------------------------------------------------------

    def open_session(self, mode: str, live: bool, cfg: dict[str, object]) -> str:
        """Create the session dir + chunk-000 and write session_open. Returns
        the session id ("s1" on the first session of this run) or "" when
        disabled. A second open without a close closes the previous session
        first, so no chunk is ever left unpatched by a caller mistake."""
        if not self.enabled:
            return ""
        if self._chunk is not None:
            self.close_session()
        self._sid_seq += 1
        sid = f"s{self._sid_seq}"
        self.dir = self._session_dir()
        self.dir.mkdir(parents=True)
        self.sid = sid
        self.frames = 0
        self.samples_written = 0
        self.segments = 0
        self._pos_in_chunk = 0
        self._chunk_index = 0
        self._chunk = _WavWriter(self.dir / self._chunk_name())
        self._events = (self.dir / "events.jsonl").open("a", encoding="utf-8")
        self.event("session_open", sid=sid, mode=mode, live=live, cfg=dict(cfg))
        return sid

    def close_session(self) -> None:
        """Write session_close, patch and close the open chunk, reset state."""
        if not self.enabled or self._chunk is None:
            return
        sid, frames, segments = self.sid, self.frames, self.segments
        self.event("session_close", sid=sid, frames=frames, segments=segments)
        self._chunk.close()
        self._chunk = None
        if self._events is not None:
            self._events.close()
            self._events = None
        self.sid = None
        self.dir = None
        self._pos_in_chunk = 0
        self._chunk_index = 0

    def _session_dir(self) -> Path:

        stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%S}"
        base = f"session-{stamp}"
        attempt = 1
        while True:
            candidate_dir = self.root / (base if attempt == 1 else f"{base}-{attempt}")
            if not candidate_dir.exists():
                return candidate_dir
            attempt += 1

    def _chunk_name(self) -> str:
        return f"chunk-{self._chunk_index:03d}.wav"

    # --- run log ----------------------------------------------------------

    def start_run_log(self) -> Path | None:
        """Record everything the run prints to stderr into ``run-<stamp>.log``
        in the capture root — terminal output included, not replaced.

        The session files prove what the pipeline heard and decided, but a
        helper that painted nothing stayed invisible in them: its errors went
        to the terminal and died with the terminal. fd 2 is dup2'd onto a pipe
        whose reader thread copies every chunk to the original fd AND the
        file, so output lands in the log no matter who writes it: Python
        prints, native Qt or EGL warnings, and child processes spawned after
        this call. Call once at startup, before any child is spawned. Returns
        the path, or None when disabled or already running or the root is
        unwritable."""
        if not self.enabled or self._run_log is not None:
            return None
        stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%S}"
        path = self.root / f"run-{stamp}.log"
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            file = path.open("ab")
            keep = os.dup(2)
            read_fd, write_fd = os.pipe()
            os.dup2(write_fd, 2)
            os.close(write_fd)
        except OSError as error:
            sys.stderr.write(
                f"linux_voice_access.debuglog: run log NOT started ({error.__class__.__name__}: {error}) — capture files only this run\n"
            )
            return None
        pump = threading.Thread(target=self._pump_run_log, args=(read_fd, keep, file), daemon=True)
        self._run_log = (path, keep, read_fd, file, pump)
        pump.start()
        return path

    def stop_run_log(self) -> None:
        """Give fd 2 back to its original sink and drain what is already in
        the pipe. Child processes still holding the write end can delay EOF,
        so the drain waits only briefly; the pump then closes its fds."""
        if self._run_log is None:
            return
        _path, keep, _read_fd, _file, pump = self._run_log
        self._run_log = None
        with contextlib.suppress(OSError):
            os.dup2(keep, 2)
        pump.join(timeout=2.0)

    @staticmethod
    def _pump_run_log(read_fd: int, keep: int, file) -> None:

        try:
            while True:
                try:
                    data = os.read(read_fd, 8192)
                except OSError:
                    break
                if not data:
                    break
                with contextlib.suppress(OSError):
                    os.write(keep, data)
                with contextlib.suppress(OSError):
                    file.write(data)
                    file.flush()
        finally:
            for pipe_fd in (read_fd, keep):
                with contextlib.suppress(OSError):
                    os.close(pipe_fd)
            with contextlib.suppress(OSError):
                file.close()

    # --- audio ------------------------------------------------------------

    def frame(self, pcm: bytes) -> None:
        """Tee one recorder frame (raw s16le, whole samples) into the chunk
        stream, rotating to the next chunk at the CHUNK_SAMPLES boundary. A
        frame is never split across chunks: if it would not fit, the current
        chunk is closed (sizes patched) and a new one opened, so chunk N holds
        at most ``_chunk_samples`` samples and the frame stays contiguous.
        ``pcm`` must hold whole samples (even length) — an odd length means the
        caller is no longer feeding s16le, and shifting the sample grid for the
        rest of the session is worse than a loud failure here."""
        if not self.enabled or self._chunk is None:
            return
        if len(pcm) % 2:
            raise ValueError(
                f"frame is {len(pcm)} bytes, not a whole number of "
                f"s16le samples (debug log would desync the grid)"
            )
        sample_count = len(pcm) // 2
        if self._pos_in_chunk + sample_count > self._chunk_samples:
            self._chunk.close()
            self._chunk_index += 1
            # A live chunk always comes with the session dir (open_session).
            assert self.dir is not None
            self._chunk = _WavWriter(self.dir / self._chunk_name())
            self._pos_in_chunk = 0
        self._chunk.write(pcm)
        self._pos_in_chunk += sample_count
        self.samples_written += sample_count
        self.frames += 1

    def segment_file(self, seg_id: str, pcm: bytes) -> str:
        """Write seg-<g>.wav with the exact samples handed to the ASR engine
        (no padding of its own — it is the engine input as it was) and return
        the filename for the segment_emit event. "" when disabled/no session."""
        if not self.enabled or self.dir is None:
            return ""
        name = f"seg-{seg_id}.wav"
        writer = _WavWriter(self.dir / name)
        writer.write(pcm)
        writer.close()
        self.segments += 1
        return name

    # --- extra capture files ----------------------------------------------

    def write_text(self, name: str, text: str) -> str | None:
        """Write one text file into the open session directory and return
        `name` — the value a `file` field carries. None when there is nowhere
        to put it: disabled, or no session open, which is the same sessionless
        drop ``event()`` does.

        The per-command AT-SPI node dump uses this, so the decision (one
        event line) and the tree it was made from (the dump) sit in one
        directory. Never raises: a debug file that cannot be written must not
        cost the owner their command, so an OSError is reported once per run
        on stderr and every later write is skipped quietly."""
        if not self.enabled or self.dir is None:
            return None
        try:
            (self.dir / name).write_text(text, encoding="utf-8")
        except OSError as error:
            if not self._text_warned:
                self._text_warned = True
                sys.stderr.write(
                    f"linux_voice_access.debuglog: cannot write {name} to {self.dir / name} ({error.__class__.__name__}: {error}) — capture files skipped\n"
                )
            return None
        return name

    # --- events -----------------------------------------------------------

    def event(self, event_name: str, **fields) -> None:
        """Append one line to events.jsonl (ts added here) and flush it, so a
        tail -f works and a crash loses at most the line in flight. flush() not
        fsync(): this survives a daemon death, and a per-line fsync would cost
        the capture path a syscall per event for a debug trace. With no session
        open, a press-time event (``SESSIONLESS``) still goes to
        <root>/orphan-events.jsonl (see ``_write_orphan``); any other event
        there is a stale call from a finished session and is dropped."""
        contract = EVENTS.get(event_name)
        if contract is None:
            raise ValueError(
                f"unknown debug event {event_name!r}, contract is: " + ", ".join(sorted(EVENTS))
            )
        extra = sorted(set(fields) - set(contract))
        if extra:
            raise ValueError(
                f"debug event {event_name!r} carries field(s) "
                + ", ".join(extra)
                + f", contract is: {', '.join(contract)}"
            )
        if not self.enabled:
            return
        # Ambient fields join only where the contract allows them — the
        # worker's {"sid","g"} context must not poison a field-less event.
        merged = {
            field_name: field_value
            for field_name, field_value in self.context.items()
            if field_name in contract
        }
        merged.update(fields)
        line = json.dumps({"ts": _now_iso_ms(), "ev": event_name, **merged}, default=str) + "\n"
        if self._events is None:
            # No session open. The press-time guard events still get written
            # (``SESSIONLESS``); anything else is a stale call, dropped as
            # before so a finished session's leftovers stay invisible.
            if event_name in SESSIONLESS:
                self._write_orphan(line)
            return
        self._events.write(line)
        self._events.flush()

    def _write_orphan(self, line: str) -> None:
        # The screen-lock guard's press-time refusal is decided before
        # open_session; dropping it would make "the guard said no" and "the
        # press never reached the daemon" the same invisible thing. Never
        # raises: the caller is the D-Bus service loop thread; a failed
        # write is reported once on stderr and then stops being attempted.
        if self._orphans is False:
            return  # a previous write failed; the warning has been given
        try:
            if self._orphans is None:
                self.root.mkdir(parents=True, exist_ok=True)
                self._orphans = (self.root / ORPHAN_EVENTS).open("a", encoding="utf-8")
            self._orphans.write(line)
            self._orphans.flush()
        except OSError as error:
            self._orphans = False
            sys.stderr.write(
                f"linux_voice_access.debuglog: cannot append to {self.root / ORPHAN_EVENTS} ({error.__class__.__name__}: {error}) — sessionless debug events dropped\n"
            )
