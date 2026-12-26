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

Threading: one writer per file. The live reader thread calls ``frame()``
and ``segment_file()``; the ``event()`` calls for pipeline events run on
the event bus's pump thread, which reaches this object through the
writer's bus subscriptions, so every event line carries one global
order. ``open_session``/``close_session`` write the two session lines on
their caller's thread (``close_session`` first lets the pump finish what
the pipeline published), and the overlay display pipe answers
``draw_result`` rows on the pipe's own thread. Only line-granular appends
are atomic-ish (O_APPEND plus a flush per line), which is all the contract
needs — no lock, because adding one would serialize the capture path for
a debug feature.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import struct
import sys
import threading
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, BinaryIO, Literal, Protocol, TextIO

import reactivex as rx
from reactivex import Observable, operators as op
from reactivex.abc import DisposableBase
from reactivex.subject import BehaviorSubject, Subject

from . import events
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


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


# Every bus kind, named by its dataclass type: the line-name vocabulary
# for events.jsonl and the field contract event() validates against.
_KINDS: dict[type[Any], str] = {
    kind: _snake(kind.__name__)
    for kind in vars(events).values()
    if isinstance(kind, type)
    and issubclass(kind, events.DomainEvent)
    and kind is not events.DomainEvent
    and not kind.__name__.startswith("_")
}

# The events.jsonl line contract: name -> exactly the fields it carries.
# session_close is this writer's own lifecycle line, not a bus kind.
EVENTS: dict[str, tuple[str, ...]] = {
    name: tuple(field.name for field in dataclasses.fields(kind)) for kind, name in _KINDS.items()
}
EVENTS["session_close"] = ("sid", "frames", "segments")

# Only these events may be recorded without an open session: the press
# gate's decision and the screen-lock guard's account of it happen before
# any session directory exists. They are named by their kind TYPES — the
# line names and the typed orphan subscription below are derived, so a
# renamed kind cannot quietly orphan its press-time line out of the
# capture. Any other event with no session open is a stale call from a
# finished session, and dropping it is the documented behavior the capture
# tests pin — a leftover sid-carrying line must not start appearing beside
# the sessions it describes.
ORPHAN_KINDS: frozenset[type[events.DomainEvent]] = frozenset((events.GateDecision, events.Locked))
ORPHAN_STREAMS: frozenset[Observable[Any]] = frozenset((events.gate_decision, events.locked))
SESSIONLESS = frozenset(_KINDS[kind] for kind in ORPHAN_KINDS)


class LineWriter(Protocol):
    """What a bus consumer that turns events into lines provides."""

    def event(self, name: str, /, **fields: object) -> None: ...


def _line_fields(evt: events.DomainEvent) -> dict[str, Any]:
    """The kind's field mapping as event() receives it: unset (None) fields
    are omitted. The line schema treats absence as unset — a reader tells
    "no error happened" from a written field by the key's presence. A kind
    may pin fields as always-present (``_line_required``): the atspi trace
    trio rides as an explicit null when the call left it unset, because the
    scenario contract reads the trio's presence as the modern-build marker.
    Producers stamp the ambient sid/g at publish time, so no None here
    shadows them."""
    try:
        fields = dataclasses.asdict(evt)
    except Exception:
        # A field holding a non-copyable handle (a reply slot) rides as a
        # reference; the JSON writer renders it with str().
        fields = {field.name: getattr(evt, field.name) for field in dataclasses.fields(evt)}
    required = getattr(type(evt), "_line_required", ())
    return {
        name: value for name, value in fields.items() if value is not None or name in required
    }


def open_line_writer(
    writer: LineWriter,
    *,
    until: Observable[Any],
    skip_streams: frozenset[Observable[Any]] = frozenset(),
) -> DisposableBase:
    """The bus view shared by every line-writing consumer: merges every
    public stream (in pump order) and hands each event's line name and full
    field mapping to ``writer.event``. State streams skip the replayed
    value a join brings — the log records transitions, never the resting
    state. The writer's lifetime is explicit: the subscription rides until
    ``until`` fires or completes (the writer's own detach edge) and the
    returned ``Disposable`` ends it early. ``skip_streams`` names the
    streams whose lines another, typed subscription owns, so no line is
    ever written twice. A consumer that wants only some kinds composes its
    own ``rx.merge`` from the ``events`` module fields."""

    def deliver(evt: events.DomainEvent) -> None:
        writer.event(_KINDS[type(evt)], **_line_fields(evt))

    return (
        rx.merge(
            *[
                stream.pipe(op.skip(1)) if isinstance(stream, BehaviorSubject) else stream
                for stream in vars(events).values()
                if isinstance(stream, Subject) and stream not in skip_streams
            ]
        )
        .pipe(op.take_until(until))
        .subscribe(on_next=deliver)
    )


def open_orphan_writer(writer: LineWriter, *, until: Observable[Any]) -> DisposableBase:
    """The typed sessionless view: the press gate's decision and the lock
    guard's account are the only events that can arrive while no session
    directory exists, so they ride their own typed subscription instead of
    a name list — renaming a kind renames its stream, and a press line
    cannot silently orphan itself out of the capture. Inside a session the
    same call lands in ``events.jsonl``; outside one, ``writer.event``
    routes it to ``orphan-events.jsonl`` (the drop rule for every other
    kind with no session open is the writer's, unchanged)."""

    def deliver(evt: events.DomainEvent) -> None:
        writer.event(_KINDS[type(evt)], **_line_fields(evt))

    return (
        rx.merge(events.gate_decision, events.locked)
        .pipe(op.take_until(until))
        .subscribe(on_next=deliver)
    )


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
    """UTC ISO-8601 with milliseconds, e.g. ``YYYY-MM-DDThh:mm:ss.SSSZ``. Timestamps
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
        # Ambient fields the daemon's publish wrapper stamps onto events at
        # publish time (daemon.py sets {"sid","g"} around a deliver call, the
        # only seam where the segment context is not a local). Cleared by the
        # owner.
        self.context: dict[str, object] = {}
        # Completes on detach(): the explicit lifecycle edge both bus
        # subscriptions ride. None while disabled (no subscription).
        self._lifecycle: Subject[None] | None = None
        if self.enabled:
            # The bus views: merged kind streams in pump order for the
            # session lines, plus the typed orphan subscription for the
            # two press-time kinds. Both ride the writer's own lifecycle
            # edge — detach() ends them, nothing is held past the run.
            self._lifecycle = Subject()
            open_line_writer(self, until=self._lifecycle, skip_streams=ORPHAN_STREAMS)
            open_orphan_writer(self, until=self._lifecycle)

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
        # The file's anchor row lands by direct delivery on this thread: a
        # pump ride could let a synchronous debug write reach the file
        # first, and every later row of this session is published after
        # this call returns, so the anchor stays first either way.
        events.session_open.on_next(
            events.SessionOpen(sid=sid, mode=mode, live=live, cfg=dict(cfg))
        )
        return sid

    def close_session(self) -> None:
        """Write session_close, patch and close the open chunk, reset state."""
        if not self.enabled or self._chunk is None:
            return
        sid, frames, segments = self.sid, self.frames, self.segments
        # The session_close row is written on this caller's thread while
        # the session's pipeline rows still ride the pump, and the file's
        # tail is a contract no ordering operator can express: every row
        # published for this session must precede the close row in
        # events.jsonl. This bounded wait is that ordering — the pump
        # finishes what the pipeline published, then the close lands.
        events.drain()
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

    def detach(self) -> None:
        """End the bus views: completing the lifecycle edge drops the
        merged writer and the orphan subscription, so nothing on the bus
        holds the writer past the run. Idempotent; the daemon calls it on
        the stop edge."""
        lifecycle, self._lifecycle = self._lifecycle, None
        if lifecycle is not None and not lifecycle.is_stopped:
            lifecycle.on_completed()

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
        caller is not feeding s16le, and shifting the sample grid for the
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
        # Producers stamp the ambient fields at publish time (the daemon's
        # publish wrapper fills them from its context; the session publishes
        # them explicitly). The writer never stamps a second time.
        line = json.dumps({"ts": _now_iso_ms(), "ev": event_name, **fields}, default=str) + "\n"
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
