"""daemon.py — the resident linux-voice-access daemon: one process that puts speech
into the focused app.

    python -m linux_voice_access.daemon     # the desktop shortcut arms/disarms
    kill -TERM <pid>              # or Ctrl-C: graceful shutdown

One press opens a capture stream (pw-record -> pipe, never a file), the
streaming VAD closes each segment after its end-of-speech window, and one
worker thread transcribes and pastes every segment. Exact phrases in
grammar/commands.toml fire their action instead of pasting. With
[activation].hotword_enabled (the default) the daemon starts ASLEEP: the
same pipeline runs, but only a wake phrase ("voice access activate")
opens the routing gate, and a sleep phrase ("voice access deactivate")
closes it again. Captured audio
and transcripts never persist; when the paste path is unavailable the daemon
says so once at startup and prints transcripts to stdout (degraded, not a
crash). SIGINT/SIGTERM stop the recorder, tray, lock poller and the
three session-bus names (identity, activation, status).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from collections.abc import Callable
from typing import TYPE_CHECKING, TypedDict, cast

import numpy as np  # DenoiseStage takes int16 arrays; denoise.py imports
# numpy anyway

from . import executors
from . import activation, atspi, confirm, decide, focusgate, identity, kwinscript, statusbus, toast
from .capture import Recorder
from .commandgate import UNK, CommandGate
from .config import (
    REPO_ROOT,
    DEFAULT_COMMAND_TOASTS,
    DEFAULT_END_SILENCE_LONG_S,
    DEFAULT_END_SILENCE_SHORT_S,
    DEFAULT_LONG_AFTER_S,
    DEFAULT_MIN_SPEECH_DURATION,
    DEFAULT_PREROLL_S,
    DEFAULT_VAD_THRESHOLD,
    load_table,
)
from .debuglog import DebugLog
from .denoise import DenoiseStage
from .grammar import Command, CommandMap, load_map, normalize
from .lockgate import LockGate, delivery_allowed
from .rawring import RawRing
from .rescue import EnergyRescuer, RescueCandidate
from .segmentation import (
    segmentation_min_speech_duration,
    segmentation_preroll_s,
    segmentation_vad_threshold,
    segmentation_windows_config,
)
from .stt.engines import (
    ENGINES,
    SAMPLE_RATE,
    get_engine,
    load_profile,
    encode_float_to_pcm_int16,
    pin_threads,
    rss_mib,
)
from .text import (
    PASTE_KEYS,
    PASTE_KEYS_BY_CLASS,
    RESTORE_MS,
    clipboard_backend_available as paste_available,
    chord_for_app,
    clipboard_tool,
    focused_window_class,
    overview_active,
    parse_chord,
    paste_text,
    probe_status as text_probe_status,
    search_text,
    type_text,
)
from .uinput import VirtualKeyboard
from .vad import PAD_S, SegmentBounds, StreamVad

if TYPE_CHECKING:  # tray.py pulls pystray — stays a lazy runtime import (_start_tray)
    from .tray import Tray

# One queued live segment: (segment floats, context slice for the gate or
# None, rescue candidate or None, raw detector bounds or None); None is the
# worker sentinel.
_SegmentPayload = tuple[list[float], bytes | None, RescueCandidate | None, tuple[int, int] | None]


class _DaemonParts(TypedDict, total=False):
    """The late-bound cross-reference bag main() fills as it constructs: a
    callback may read a key before the line that assigns it exists, so every
    read goes through .get and every key is optional."""

    tray: Tray | None
    live: LiveSession
    killed: bool
    tray_state_ok: bool
    tray_mode_ok: bool


TRAY_NAME = "linux-voice-access"
# PipeWire alias, not a node id: the mute follows the mic across device swaps.
DEFAULT_AUDIO_SOURCE = "@DEFAULT_AUDIO_SOURCE@"
# Dead-input guard: a session of at least DEAD_INPUT_MIN_S seconds whose
# every frame peaks at or below DEAD_INPUT_PEAK_S16 logs one line. Muted and
# mis-routed sources stream 0-1 LSB; the quietest live mic's noise floor
# measures in the dozens.
DEAD_INPUT_PEAK_S16 = 4
DEAD_INPUT_MIN_S = 1.0
# AGC target of the denoise stage, in dBFS. Clamped -24..-6: quieter than
# -24 boosts a silent mic, louder than -6 pushes speech into the limiter.
DEFAULT_AGC_TARGET_DBFS = -14.0
AGC_TARGET_RANGE = (-24.0, -6.0)
# Rescue burst threshold, dB above the p20 noise floor. The missed short
# words measured 12-18 dB over the floor; the 4..16 clamp bounds room
# transients (4) and uncaught words (16).
DEFAULT_RESCUE_MIN_SNR_DB = 8.0
RESCUE_MIN_SNR_RANGE = (4.0, 16.0)
# Minimum hold before a closed rescue candidate is offered, in seconds of
# captured audio. The rescuer closes candidates 250 ms before the VAD starts
# its end-silence window, so an immediate offer always wins the suppression
# race. A burst inside an open VAD utterance is never offered: the offer
# veto holds it until the covering emission suppresses it on the overlap
# ring (VS-113). Clamped 0..2 s; above 2 s the hold eats the 0.3-0.8 s
# command bursts rescue exists to catch.
DEFAULT_RESCUE_OFFER_DELAY_S = 0.5
RESCUE_OFFER_DELAY_RANGE = (0.0, 2.0)
# Debug-event sentinel: a route that never consulted the focused window
# omits wm_class from the "locked" event instead of reporting it as unread.
_WM_NOT_READ = object()


class LiveSession:
    """Segment-wise live dictation: one press opens an unbounded session,
    each VAD segment is transcribed and pasted as the speaker falls silent,
    and the stop press flushes a mid-utterance tail and waits for paste
    order.

    Threading: one reader thread (recorder frames -> StreamVad -> queue) and
    one worker thread (queue -> command gate -> transcribe -> paste). The
    single worker is the order guarantee: pastes land in speech order.
    press()/release() reach the session from the activation doors — the
    D-Bus service loop thread, the tray, the lockgate poll thread — and
    press() tolerates foreign-thread callers.

    Audio cleanup: with denoise=True the reader builds a fresh DenoiseStage
    per session and everything after the debug tee sees the cleaned frames;
    the tee always tees the RAW mic frames.

    Command gate: with gate + gate_match wired, the reader keeps a rolling
    copy of the session audio and enqueues segments with a context slice;
    the worker asks the gate first, and only a matched exact command phrase
    is pasted without the primary engine. A miss or a gate error runs the
    primary engine as before.

    Energy rescue: with energy_rescue=True an EnergyRescuer fed the RAW
    pre-denoise frames completes floor-relative bursts the VAD never
    claimed. Candidates are suppressed when a VAD emission's window overlaps
    them or when a delivered rescue window already consumed the audio or the
    phrase. A candidate is routed through the command gate only; it never
    reaches the transcription engine and never pastes text.

    Screen lock: with a LockGate wired, press() consults the cached poll
    answer before building the recorder and refuses a locked or unknown
    desktop; _read_frames_and_queue_segments() re-reads the cached flag per frame and tears the
    session down when it turns locked. If the guard (and only the guard)
    ended the session, the next confirmed unlock re-opens it through
    rearm_after_unlock().

    Privacy: segment audio lives only in the queue and the gate's bounded
    rolling copy, both discarded on release/teardown; transcripts go to the
    paste seam and are never printed or logged.

    The recorder/stream_vad/paste/emit/log kwargs are test seams; the daemon
    passes the real pipeline.
    """

    DRAIN_TIMEOUT_S = 20.0  # release() waits this long for the queue to
    # empty, so pastes finish before the tray flips
    # idle and the toggle door never wedges
    GATE_CTX_S = 0.50  # continuous audio added around a segment's
    # engine span, in seconds; real audio, never
    # zero padding
    GATE_RAW_CAP_S = 8.0  # rolling audio-copy cap (~256 KB at 16 kHz).
    # The slice's left edge clamps to the ring
    # start, so the full ±ctx window survives while
    # segment + closing-silence + ctx <= cap: at
    # 8.0 s with the shipped 1.5 s long window and
    # 0.5 s ctx that covers segments up to 6.0 s.
    # Longer audio is dictation prose, where the
    # gate cannot fire anyway (match() rejects
    # multi-phrase input).
    RESCUE_SUPPRESS_PRE_S = 0.15  # double-fire guard: a rescue candidate
    # is dropped when an emitted segment's
    # [start-0.15 s, end+0.30 s] window
    # overlaps its burst
    RESCUE_SUPPRESS_POST_S = 0.30
    RESCUE_EMITTED_RING = 16  # recent VAD emission bounds per session

    def __init__(
        self,
        *,
        set_state: Callable[[str], None],
        engine,
        paste: Callable[[str], None],
        emit: Callable[[str], None],
        vad_threshold: float = DEFAULT_VAD_THRESHOLD,
        end_silence_short_s: float = DEFAULT_END_SILENCE_SHORT_S,
        end_silence_long_s: float = DEFAULT_END_SILENCE_LONG_S,
        long_after_s: float = DEFAULT_LONG_AFTER_S,
        preroll_s: float = DEFAULT_PREROLL_S,
        min_speech_duration: float = DEFAULT_MIN_SPEECH_DURATION,
        denoise: bool = False,
        agc_target_dbfs: float = DEFAULT_AGC_TARGET_DBFS,
        gate: CommandGate | None = None,
        gate_match: Callable[[str], bool] | None = None,
        energy_rescue: bool = False,
        rescue_min_snr_db: float = DEFAULT_RESCUE_MIN_SNR_DB,
        rescue_offer_delay_s: float = DEFAULT_RESCUE_OFFER_DELAY_S,
        lock_gate: LockGate | None = None,
        hotword: HotwordGate | None = None,
        recorder: Callable[[], Recorder] | None = None,
        stream_vad: Callable[[], StreamVad] | None = None,
        log: Callable[[str], None] | None = None,
        mic_failure: Callable[[], object] | None = None,  # result ignored
        dbg: DebugLog | None = None,
        engine_snapshot: dict[str, object] | None = None,
    ) -> None:
        self._set_state = set_state
        self._eng = engine
        self._paste = paste
        self._emit = emit
        self._gate = gate
        self._gate_match = gate_match
        self._make_recorder = recorder or (lambda: Recorder.stream())
        self._make_vad = stream_vad or (
            lambda: StreamVad(
                threshold=vad_threshold,
                min_speech_duration=min_speech_duration,
                end_silence_short_s=end_silence_short_s,
                end_silence_long_s=end_silence_long_s,
                long_after_s=long_after_s,
                preroll_s=preroll_s,
            )
        )
        if log is None:

            def _default_log(msg: str) -> None:
                sys.stderr.write(f"linux_voice_access.daemon: {msg}\n")

            log = _default_log
        self._log = log
        # Screen echo of a mic failure, throttled gate-side. It rides the
        # existing failure lanes only and detects nothing of its own.
        self._mic_failure = mic_failure
        self._dbg = dbg if dbg is not None else DebugLog(enabled=False)
        # The daemon's single LockGate, its poll thread already running;
        # None leaves the guard off.
        self._lock_gate = lock_gate
        # The hotword routing state (VS-35), None on hand-built sessions
        # that predate the lane: every read goes through _publish_state /
        # the door methods and treats None as "gate never closes".
        self._hotword = hotword
        # The gate state a NEWLY opened session carries: asleep while the
        # lane is on (daemon startup, release-to-sleep); a door press or
        # wake clears it (a press means listening); the lock-rearm re-press
        # keeps it, so an asleep session killed by the lock reopens asleep.
        self._want_asleep = bool(hotword is not None and hotword.asleep)
        # Rearm intent: True while the screen-lock guard — and only the
        # guard — ended or refused the session, so the next confirmed
        # unlock re-opens it. See rearm_after_unlock().
        self._rearm = False
        # A segment whose speech is at least this long (seconds) is
        # transcription-class and never touches the command gate.
        self._long_after_s = float(long_after_s)
        self._cfg_snapshot: dict[str, object] = dict(engine_snapshot or {})
        self._denoise = bool(denoise)
        self._agc_target_dbfs = float(agc_target_dbfs)
        self._segment_queue: queue.Queue[_SegmentPayload | None] = queue.Queue()
        self._paste_fails = 0
        # the press()-built trio: set together in press(), cleared together
        # in release()/teardown()
        self._rec: Recorder | None = None
        self._vad: StreamVad | None = None
        self._stage: DenoiseStage | None = None  # None unless [denoise]
        # press/release/teardown run on different threads (lock poller
        # re-arms vs the activation door); one session at a time, so a
        # release never observes a half-open press.
        self._session_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._drain = threading.Event()
        self._stop_reader = threading.Event()
        self._released = False
        self._killed = False  # teardown set; the worker drops pastes after it
        # command gate session state: a gate engine that raises once stays
        # out of the way for the rest of the session (one log line, not one
        # per segment); the rolling raw copy the gate slices its context
        # from holds the last GATE_RAW_CAP_S of the stream (s16le bytes from
        # global sample index _raw_base) and only moves under _raw_lock.
        self._gate_off = False
        self._raw_lock = threading.Lock()
        self._raw_buf = bytearray()
        self._raw_base = 0
        # Rescue session state: the rescuer is built by
        # _read_frames_and_queue_segments() when both the flag and the gate
        # are wired; _rescue_emitted is the ring the
        # double-fire suppression reads. Reader-thread-owned; cleared with
        # the audio when a session ends.
        self._energy_rescue = bool(energy_rescue)
        self._rescue_min_snr_db = float(rescue_min_snr_db)
        self._rescue_offer_delay_s = float(rescue_offer_delay_s)
        self._rescuer: EnergyRescuer | None = None
        self._rescue_emitted: deque[tuple[int, int]] = deque(maxlen=self.RESCUE_EMITTED_RING)
        # The delivered-audio ledger: sample ranges of audio a rescue command
        # already consumed. A rescue fires ~0.5 s before the same utterance's
        # segment closes, so the worker drops a word-length segment whose
        # audio was already delivered as a command.
        self._rescue_delivered: deque[tuple[int, int]] = deque(maxlen=self.RESCUE_EMITTED_RING)
        # The fired-phrase ledger: (window, phrase) of every fired rescue, so
        # two bursts of one spoken command do not fire it twice.
        self._rescue_fired: deque[tuple[int, int, str]] = deque(maxlen=self.RESCUE_EMITTED_RING)
        # Debug session state: sid from open_session and the two segment
        # counters (reader emits, worker consumes, same order).
        self._sid = ""
        self._seg_n = 0
        self._done_n = 0
        self._in_speech = False

    @property
    def is_open(self) -> bool:
        """Whether a live session is open right now."""
        return self._reader is not None

    @property
    def asleep(self) -> bool:
        """Whether the routing gate is closed right now (VS-35): the
        capture pipeline may still be live behind it — `is_open and not
        asleep` is the daemon's one "listening" fact."""
        return self._hotword is not None and self._hotword.asleep

    def _publish_state(self, state: str) -> None:
        # The honest capture state for the three mic states: the red/blue
        # "rec"/"think" claims say delivery is live, so while the routing
        # gate is closed both map to "asleep" — the mic IS recording, but
        # nothing gets through except the wake phrase. "idle" and
        # "asleep" pass through unchanged.
        if self.asleep and state in ("rec", "think"):
            state = "asleep"
        self._set_state(state)

    def _report_mic_failure(self) -> None:

        if self._mic_failure is None:
            return
        with contextlib.suppress(Exception):
            self._mic_failure()

    def press(self) -> bool:
        """Start the recorder stream and a fresh streaming VAD, and arm
        both threads. A second press while live is a no-op — except with
        the hotword gate closed (asleep), where it IS the wake: the gate
        opens, no second session.

        Returns whether a session is open when this returns (True also for
        the already-live no-op). A guard-refused press arms the rearm
        intent; any success disarms it."""
        with self._session_lock:
            self._want_asleep = False  # a door press arrives listening
            return self._press_or_wake_locked()

    def wake(self) -> bool:
        """The spoken wake phrase's door (VS-35): the exact path a key
        press takes — gate open while a session is live, a full session
        opened when none is — including the screen-lock refusal. Returns
        whether the gate is open (listening) when this returns."""
        with self._session_lock:
            self._want_asleep = False
            return self._press_or_wake_locked()

    def press_asleep(self) -> bool:
        """Open the session with the routing gate closed: the ASLEEP
        start of a daemon whose [activation].hotword_enabled is true. A
        refusal (locked screen, dead recorder) behaves exactly like a
        refused press; the gate state is left untouched, so a refused
        startup press re-opens asleep on the unlock edge like any other
        guard refusal."""
        with self._session_lock:
            return self._press_or_wake_locked()

    def _press_or_wake_locked(self) -> bool:
        if self._reader is not None:
            self._rearm = False  # the intent is satisfied
            if self.asleep:
                return self._wake_locked()
            return True
        if self._lock_gate is not None:
            # The cached poll answer plus one focused-window query — the
            # cheapest check before any hardware or model work.
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            # A refused press has no session dir, so its line lands in
            # orphan-events.jsonl.
            self._dbg.event(
                "press",
                poll=self._lock_gate.is_locked(),
                wm_class=app,
                allowed=allowed,
                reason=reason,
            )
            if not allowed:
                self._log(f"live capture refused — screen locked ({reason})")
                self._emit_locked_debug_event("refuse", reason, "press", wm_class=app)
                # The daemon re-presses on the unlock edge; the owner should
                # not have to remember to.
                self._rearm = True
                self._publish_state("idle")
                return False
        try:
            rec = self._make_recorder()
            rec.start()
            vad = self._make_vad()  # daemon shares one warm StreamVad instance
            vad.reset()  # ... so per-session state starts here
            # A fresh DenoiseStage per session: its constructor is the
            # per-session reset.
            stage = DenoiseStage(self._agc_target_dbfs) if self._denoise else None
        except (RuntimeError, ValueError, ImportError) as e:
            # ImportError too: a venv that lost sherpa/numpy must refuse
            # this session in the log, not crash the door that called
            # press().
            self._log(f"live capture failed: {e}")
            self._report_mic_failure()
            self._publish_state("idle")
            return False
        self._rec, self._vad, self._stage = rec, vad, stage
        self._seg_n = self._done_n = 0
        self._in_speech = False  # reader's VAD-edge mirror for the tray
        self._dbg.context = {}
        if self._dbg.enabled:
            self._sid = self._dbg.open_session("toggle", True, self._cfg_snapshot)
        self._stop_reader.clear()
        self._drain.clear()
        self._released = False
        self._killed = False
        # leftovers from a teardown'd/late previous session
        self._discard_queued_segments()
        self._discard_raw_audio_copy()  # ... and the gate's audio copy
        self._gate_off = False  # a fresh session gets a fresh gate chance
        # _read_frames_and_queue_segments builds the session's rescuer
        self._rescuer = None
        self._rescue_emitted.clear()
        self._rescue_delivered.clear()
        self._rescue_fired.clear()
        if self._hotword is not None:
            # A freshly opened session carries the gate's intended state:
            # asleep after the daemon's startup press or a
            # release-to-sleep, open after a door press or wake (both
            # clear _want_asleep). The state names itself either way — a
            # lane whose failure mode is silence must say which state it
            # opened in. A previous closed-gate period ends here too: its
            # refusal count must not survive into the new period.
            self._end_asleep_period()
            if self._want_asleep and self._hotword.enabled:
                self._hotword.asleep = True
                self._log(
                    "hotword: asleep — capture stays live, only "
                    '"voice access activate" (or the key) wakes it'
                )
            else:
                self._hotword.asleep = False
        # The session's red lands before either thread exists: a reader
        # over a VAD that claims onset on its first frame must never paint
        # another state ahead of the press that opened the session.
        self._publish_state("rec")
        self._worker = threading.Thread(
            target=self._gate_transcribe_and_paste,
            name="linux-voice-access-live-worker",
            daemon=True,
        )
        self._worker.start()
        self._reader = threading.Thread(
            target=self._read_frames_and_queue_segments,
            name="linux-voice-access-live-reader",
            daemon=True,
        )
        self._reader.start()
        self._rearm = False  # a session is open: the armed state exists
        return True

    def _wake_locked(self) -> bool:
        # A session is open and the routing gate is closed (asleep): the
        # wake door opens the gate on THAT session — same recorder, same
        # threads, never a second one (the wake routes into the arm path a
        # key press uses; AC3). The screen-lock guard runs exactly like it
        # does for a press: a locked desktop is never woken through.
        assert self._hotword is not None  # only the asleep door calls this
        if self._lock_gate is not None:
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            self._dbg.event(
                "wake",
                poll=self._lock_gate.is_locked(),
                wm_class=app,
                allowed=allowed,
                reason=reason,
            )
            if not allowed:
                self._log(f"wake refused — screen locked ({reason}); the gate stays closed")
                self._emit_locked_debug_event("refuse", reason, "wake", wm_class=app)
                return False
        self._end_asleep_period()
        self._hotword.asleep = False
        self._want_asleep = False
        self._log(
            "hotword: listening — the wake phrase opened the gate "
            '(say "voice access deactivate" or press the key to go back to sleep)'
        )
        self._publish_state("rec")
        return True

    def enter_asleep(self) -> None:
        """The spoken sleep phrase's door (VS-35): close the routing gate
        while the recorder, VAD and command gate keep running — only a
        wake phrase gets delivered from here on. With no session open
        there is nothing to sleep; stopping the mic is release()'s job."""
        with self._session_lock:
            if self._reader is None or self._hotword is None:
                return
            self._enter_asleep_locked()

    def _enter_asleep_locked(self) -> None:
        # Caller holds the session lock and has checked reader/hotword.
        assert self._hotword is not None
        self._hotword.take_refusals()  # a fresh closed-gate period
        self._hotword.asleep = True
        self._want_asleep = True
        self._log(
            "hotword: asleep — capture stays live, only "
            '"voice access activate" (or the key) wakes it'
        )
        self._publish_state("asleep")

    def _end_asleep_period(self) -> None:
        # The closed-gate period is over (wake, mic-off, kill or exit):
        # the count must not vanish silently — the first refusal already
        # got its line, so the summary names only the rest.
        if self._hotword is None or not self._hotword.asleep:
            return
        total = self._hotword.take_refusals()
        if total > 1:
            self._log(f"hotword: asleep period ended — {total} utterances refused while closed")

    def release(self) -> None:
        """The second press: stop the stream, flush the tail of a
        mid-sentence utterance into the queue, then let the worker finish so
        every paste lands before the tray flips to idle. Bounded by
        DRAIN_TIMEOUT_S. With the hotword lane on, a disarm does not stop
        the capture: the routing gate closes (listening → asleep) and the
        session keeps running; an utterance in flight at that moment is
        refused like any other closed-gate audio, never pasted late. With
        the lane off this is the full close it always was."""
        with self._session_lock:
            gate = self._hotword
            if gate is not None and gate.enabled and self._reader is not None and not gate.asleep:
                self._enter_asleep_locked()
                return
            self._release_close()

    def _release_close(self) -> None:
        if self._released:  # a stop with no open session
            return
        self._released = True
        # Auto-resume never rearms a session the owner closed by hand.
        self._rearm = False
        self._end_asleep_period()  # a mic-off stop ends a closed-gate period
        rec, vad, worker, reader = self._rec, self._vad, self._worker, self._reader
        self._rec, self._vad, self._stage = None, None, None
        if rec is not None and not getattr(rec, "stopped", True):
            rec.stop()
        self._stop_reader.set()  # reader: finish the frame it is in, then out
        if reader is not None:
            # Join before touching the vad: sherpa's detector is not
            # thread-safe, and feed() may still run until the reader is out.
            reader.join(2.0)
            self._reader = None
        tail: list[float] = []
        if vad is not None and (reader is None or not reader.is_alive()):
            try:
                tail = vad.flush()
            except Exception as e:  # a VAD fault must not block teardown
                self._log(f"live flush failed: {e}")
        elif vad is not None:
            self._log("live reader stuck: mid-sentence tail skipped")
        if tail:
            flushed_bounds = getattr(vad, "bounds_out", ())
            gctx = None
            merged: SegmentBounds | None = None
            if flushed_bounds:  # flush may pop several; the tail merges them
                merged = SegmentBounds(
                    flushed_bounds[0].raw_start,
                    flushed_bounds[-1].raw_end,
                    flushed_bounds[0].padded_start,
                    flushed_bounds[-1].padded_end,
                )
                self._emit_segment(f"g{self._seg_n}", tail, merged, why="flush")
                self._seg_n += 1
                gctx = self._gate_slice(merged)
            self._segment_queue.put(
                (tail, gctx, None, (merged.raw_start, merged.raw_end) if merged else None)
            )
        self._segment_queue.put(None)  # worker final sentinel
        # reader is out; every slice is already enqueued
        self._discard_raw_audio_copy()
        self._rescuer = None  # ... and so is every rescue candidate
        self._rescue_emitted.clear()
        # _rescue_delivered survives teardown on purpose: payloads still in
        # the queue drain after this line, and the ledger must still cover
        # the word they share with a just-fired rescue. press() clears it
        # before the next session; it holds sample indices only, no audio.
        drained = True
        if worker is not None:
            drained = self._drain.wait(self.DRAIN_TIMEOUT_S)
            worker.join(2.0)
        else:
            self._drain.set()  # press never armed a session
        # anything the reader completed after the sentinel
        self._discard_queued_segments()
        if not drained:
            # Order is still FIFO — a later release or teardown finishes it.
            # Count only: the queue holds audio, never text.
            self._log(
                f"live drain timeout ({self.DRAIN_TIMEOUT_S:.0f} s), "
                f"{self._segment_queue.qsize()} segment(s) still queued"
            )
        if self._paste_fails:
            self._log(f"live session: {self._paste_fails} paste failure(s)")
        if vad is not None and (reader is None or not reader.is_alive()):
            vad.close()  # the vad's copy of the raw audio is gone with it
        self._close_debug_session()
        self._publish_state("idle")

    def teardown(self) -> None:
        """Kill switch / Ctrl+C mid-session: stop the mic now, join the
        threads, discard every queued segment and pending transcript;
        nothing pastes after the kill. The lock abort runs this same
        teardown from the reader thread (see the self-join guard below)."""
        with self._session_lock:
            self._teardown_kill()

    def _teardown_kill(self) -> None:
        rec, vad, reader = self._rec, self._vad, self._reader
        self._rec, self._vad, self._stage = None, None, None
        self._killed = True  # the worker drops even a finished transcript now
        # The kill/exit path outranks the rearm intent; the lock abort calls
        # this same teardown as one of its steps, which is why
        # _abort_session_after_screen_lock re-arms the intent after its
        # step loop, not before.
        self._rearm = False
        self._end_asleep_period()  # a killed asleep session's count is named too
        if rec is not None and not getattr(rec, "stopped", True):
            try:
                rec.stop()
            except Exception as e:  # a wedged pw-record must not block shutdown
                self._log(f"live recorder stop failed: {e}")
        self._stop_reader.set()
        if reader is not None and reader is not threading.current_thread():
            # The lock abort calls teardown() from the reader thread;
            # joining the current thread would raise, and that thread has
            # already left its frame loop.
            reader.join(2.0)
        self._discard_queued_segments()
        self._discard_raw_audio_copy()  # the gate's rolling copy goes too
        self._rescuer = None  # ... and the rescue ring (raw audio) with it
        self._rescue_emitted.clear()
        self._segment_queue.put(None)  # wake a worker parked in queue.get for its sentinel
        self._drain.set()
        if self._worker is not None:
            self._worker.join(2.0)
            self._worker = None
        if vad is not None and (reader is None or not reader.is_alive()):
            vad.close()  # only once the reader is out (same detector, not shared)
        # a killed session's files still close properly
        self._close_debug_session()

    def _close_debug_session(self) -> None:

        if self._dbg.enabled and self._sid:
            self._dbg.context = {}
            self._dbg.close_session()
            self._sid = ""

    def _emit_locked_debug_event(
        self, action: str, reason: str, route: str, wm_class: object = _WM_NOT_READ
    ) -> None:

        if not self._dbg.enabled:
            return
        fields: dict[str, object] = {
            "action": action,
            "reason": reason,
            "route": route,
            "poll": (self._lock_gate.is_locked() if self._lock_gate is not None else None),
        }
        if wm_class is not _WM_NOT_READ:
            fields["wm_class"] = wm_class
        self._dbg.event("locked", **fields)

    def _set_kill_flags_on_screen_lock_seen(self) -> None:
        # Set the kill-switch flags the frame the lock was seen, so the worker
        # drops every paste and finished transcript from here on; the rest of
        # the teardown runs once this thread leaves its frame loop.
        self._killed = True
        self._stop_reader.set()
        self._discard_queued_segments()

    def _abort_session_after_screen_lock(self, reason: str) -> None:
        # teardown() skips joining this very thread, and `_reader` must be
        # cleared here because press() treats a non-None reader as "session
        # open". Every step runs even if an earlier one raises: a raise
        # mid-abort used to leave the reader set and the key gate armed.
        self._log(
            "live session aborted — the screen locked mid-session "
            f"({reason}); captured audio discarded, nothing transcribed"
        )
        self._emit_locked_debug_event("abort", reason, "live")

        def stop_recorder() -> None:
            """The mic goes first: this step is the most likely to raise."""
            rec = self._rec
            if rec is not None and not getattr(rec, "stopped", True):
                rec.stop()

        def clear_reader_handle() -> None:
            self._reader = None

        def mark_session_released() -> None:
            # a late release() has nothing left to flush
            self._released = True

        def set_state_idle() -> None:
            self._publish_state("idle")

        for label, step in (
            ("recorder stop", stop_recorder),
            ("teardown", self.teardown),
            ("reader handle", clear_reader_handle),
            ("released flag", mark_session_released),
            ("state idle", set_state_idle),
        ):
            try:
                step()
            except Exception as e:
                self._log(
                    f"lock abort: {label} failed "
                    f"({e.__class__.__name__}: {e}) — continuing with "
                    "the rest of the teardown"
                )
        # Arm the rearm intent after the step loop, because the teardown
        # step itself clears it.
        self._rearm = True

    def rearm_after_unlock(self) -> None:
        """The lockgate.LockGate on_unlock callback: runs on the gate's poll
        thread at a confirmed locked→unlocked transition.

        With the intent armed, the open door runs again through the normal
        path (guard still consulted) WITHOUT touching the gate intent: an
        asleep session the lock killed re-opens asleep, a listening one
        re-opens listening. On success the intent is disarmed. On
        a refusal the intent stays armed and nothing re-fires until the
        next confirmed transition. With nothing armed this is silent."""
        if not self._rearm:
            return
        with self._session_lock:
            opened = self._press_or_wake_locked()
        if opened:
            self._log(
                "live capture re-armed — the screen unlocked; voice "
                "detection is working again (press "
                "once more to stop)"
            )
            self._emit_rearm_debug_event()

    def _emit_rearm_debug_event(self) -> None:
        # action="rearm", route="unlock"; with no session dir open it lands in
        # orphan-events.jsonl like every other sessionless "locked" line.
        if not self._dbg.enabled:
            return
        self._dbg.event(
            "locked",
            action="rearm",
            route="unlock",
            poll=(self._lock_gate.is_locked() if self._lock_gate is not None else None),
        )

    def _discard_queued_segments(self) -> None:

        while True:
            try:
                self._segment_queue.get_nowait()
            except queue.Empty:
                return

    def _discard_raw_audio_copy(self) -> None:

        with self._raw_lock:
            self._raw_buf = bytearray()
            self._raw_base = 0

    def _append_raw(self, frame: bytes) -> None:
        # Frames are 5120-byte s16le and the cap is an even sample count, so
        # every offset in _raw_buf stays byte-aligned.
        cap_samples = int(self.GATE_RAW_CAP_S * SAMPLE_RATE)
        with self._raw_lock:
            ring = RawRing(self._raw_buf, cap_samples, self._raw_base)
            ring.append(frame)
            self._raw_base = ring.start

    def _gate_slice(self, bounds: SegmentBounds | None) -> bytes | None:
        # Returns None whenever a truthful slice cannot exist: no bounds, a
        # left edge before session sample 0, or an empty span. The result is a
        # copy: the reader keeps rolling the buffer while the worker's gate
        # call is in flight.
        if bounds is None:
            return None
        ctx = int(self.GATE_CTX_S * SAMPLE_RATE)
        if bounds.padded_start - ctx < 0:
            return None  # context would precede the session start
        cap_samples = int(self.GATE_RAW_CAP_S * SAMPLE_RATE)
        with self._raw_lock:
            ring = RawRing(self._raw_buf, cap_samples, self._raw_base)
            start = max(bounds.padded_start - ctx, ring.start)
            stop = min(bounds.padded_end + ctx, ring.end)
            if start >= stop:
                return None
            return ring.slice(start, stop)

    def _command_gate_is_active(self) -> bool:

        return self._gate is not None and self._gate_match is not None and not self._gate_off

    def _offer_rescue(self, cand, speech_mode: bool, held_samples: int, vetoed: bool) -> None:
        # speech_mode is the rescuer's latch state frozen at the burst's
        # close: the offer-delay hold always outlives the quiet that
        # unlatches, so reading the live property would resurrect every
        # mid-sentence candidate. A candidate is dropped when an emitted
        # segment's [start-0.15 s, end+0.30 s] window overlaps its burst:
        # the VAD path owns that audio.
        if self._dbg.enabled and self._sid:
            self._dbg.event(
                "rescue_burst",
                sid=self._sid,
                start_sample=cand.start_sample,
                stop_sample=cand.stop_sample,
                held_s=round(held_samples / SAMPLE_RATE, 2),
                released_by="utterance" if vetoed else "floor",
            )
        if speech_mode:
            burst_s = (cand.burst_end_sample - cand.burst_start_sample) / SAMPLE_RATE
            self._log(f"live rescue: dropped ({burst_s:.1f} s burst) — speech mode")
            if self._dbg.enabled and self._sid:
                self._dbg.event(
                    "rescue_suppress",
                    sid=self._sid,
                    burst_start=cand.burst_start_sample,
                    burst_end=cand.burst_end_sample,
                    reason="speech_mode",
                )
            return
        pre = int(self.RESCUE_SUPPRESS_PRE_S * SAMPLE_RATE)
        post = int(self.RESCUE_SUPPRESS_POST_S * SAMPLE_RATE)
        for raw_start, raw_end in self._rescue_emitted:
            if cand.burst_start_sample < raw_end + post and cand.burst_end_sample > raw_start - pre:
                if self._dbg.enabled and self._sid:
                    self._dbg.event(
                        "rescue_suppress",
                        sid=self._sid,
                        burst_start=cand.burst_start_sample,
                        burst_end=cand.burst_end_sample,
                        reason="vad_overlap",
                    )
                return
        self._segment_queue.put((cand.samples, None, cand, None))

    def _bounds_overlap_delivered_rescue_audio(self, bounds: tuple[int, int]) -> bool:
        # Worker-thread read: the ledger append is FIFO-ordered before the
        # shared segment is dequeued.
        return any(bounds[0] < stop and bounds[1] > start for start, stop in self._rescue_delivered)

    def _bounds_contained_in_delivered_rescue_audio(self, bounds: tuple[int, int]) -> bool:

        for start, stop in self._rescue_delivered:
            if bounds[0] >= start and bounds[1] <= stop:
                return True
        return False

    def _read_frames_and_queue_segments(self) -> None:
        # Per-session locals are read here because release() clears the
        # attributes concurrently, and the vad must never be used after
        # release()'s flush — that flush only runs once this thread is out.
        rec, vad = self._rec, self._vad
        # press() assigns the recorder/VAD/stage trio before arming this
        # thread, so both are live for the whole loop.
        assert rec is not None and vad is not None
        stage = self._stage  # None unless [denoise] is on
        frames = 0
        # With the gate unwired the raw copy is never kept at all.
        gate_wired = self._gate is not None and self._gate_match is not None
        # Rescue is a gate consumer (it decodes through the gate only): no
        # gate, no rescuer.
        rescuer = (
            EnergyRescuer(min_snr_db=self._rescue_min_snr_db, speech_mode_s=self._long_after_s)
            if gate_wired and self._energy_rescue
            else None
        )
        self._rescuer = rescuer
        # Offer-delay hold: keep one closed candidate until
        # rescue_offer_delay_s of real captured audio has gone by (so any
        # covering emission is already in the ring and _offer_rescue drops
        # it). A new close while one is held replaces it: the later burst
        # is the live one.
        pending: RescueCandidate | None = None
        pending_samples = 0
        pending_speech = False
        pending_veto = False  # an offer check was vetoed in-utterance
        audio_pos = 0  # samples fed — the clock the hold is
        # measured on (identical audio to
        # pending_samples, not reset at close)
        dead_input = True  # stays True while every frame so far sits
        peak = 0  # at (near) digital silence
        offer_after = int(self._rescue_offer_delay_s * SAMPLE_RATE)
        # Per-frame lock cost is is_locked(): an attribute read under a
        # lock, never a subprocess or an X query. Only a confirmed lock
        # aborts here; an unknown poll still blocks every delivery.
        lock_gate = self._lock_gate
        locked: str | None = None
        try:
            while not self._stop_reader.is_set():
                if lock_gate is not None and lock_gate.is_locked():
                    locked = "locked-poll"
                    self._set_kill_flags_on_screen_lock_seen()
                    break
                frame = rec.next_frame()
                if frame is None:
                    break
                frames += 1
                audio_pos += len(frame) // 2
                self._dbg.frame(frame)  # no-op unless debug mode is on;
                # always the RAW mic frame
                # Dead-input guard: RAW tap, before any cleaning could
                # lower the evidence. Once one frame proves the source
                # alive, the check costs one bool test.
                if dead_input:
                    peak = max(
                        peak,
                        int(np.abs(np.frombuffer(frame, np.int16).astype(np.int32)).max(initial=0)),
                    )
                    if peak > DEAD_INPUT_PEAK_S16:
                        dead_input = False
                # Energy rescue takes the same RAW tap as the tee: the
                # denoise stage attenuates short words, so the catcher must
                # never see its output. VAD/ASR stay cleaned.
                cand = rescuer.feed(frame) if rescuer is not None else None
                if stage is not None:
                    # From here on the session works on cleaned frames —
                    # same length, sample-aligned, so all the bounds and
                    # slice math is untouched.
                    frame = stage.feed(np.frombuffer(frame, np.int16)).tobytes()
                if gate_wired:
                    self._append_raw(frame)
                segs = vad.feed(frame)
                # The blue claim starts where speech STARTS, not where it
                # ends: from the frame the detector opens an utterance the
                # panel says "I have your voice" (a rescue burst always
                # lives inside an open utterance). The VAD is read only on
                # this thread — its detector is not thread-safe.
                in_utt = getattr(vad, "in_utterance", None)
                in_speech = in_utt() if in_utt is not None else bool(segs)
                if in_speech and not self._in_speech:
                    self._in_speech = True
                    if not self._killed:
                        self._publish_state("think")
                elif not in_speech:
                    self._in_speech = False
                bounds = getattr(vad, "bounds_out", ())
                for segment_index, seg in enumerate(segs):
                    segment_id = f"g{self._seg_n}"
                    self._seg_n += 1
                    segment_bounds = bounds[segment_index] if segment_index < len(bounds) else None
                    self._emit_segment(segment_id, seg, segment_bounds)
                    if rescuer is not None and segment_bounds is not None:
                        # raw_* and the rescuer's positions share one
                        # clock: stage.feed preserves frame length
                        self._rescue_emitted.append(
                            (segment_bounds.raw_start, segment_bounds.raw_end)
                        )
                    # payload: (segment floats, context slice for the gate
                    # or None, rescue candidate or None, raw detector bounds
                    # or None)
                    self._segment_queue.put(
                        (
                            seg,
                            self._gate_slice(segment_bounds) if gate_wired else None,
                            None,
                            (segment_bounds.raw_start, segment_bounds.raw_end)
                            if segment_bounds is not None
                            else None,
                        )
                    )
                if rescuer is not None:
                    if cand is not None:
                        if pending is not None:
                            # The earlier burst is stale live audio: drop
                            # it (count only), hold the new candidate.
                            self._log("live rescue: pending candidate replaced")
                        pending, pending_samples = cand, 0
                        # Freeze the latch the rescuer was in at close: the
                        # hold outlives the quiet that unlatches it, so the
                        # close-time ruling must travel with the candidate.
                        pending_speech = bool(rescuer.in_speech_mode)
                        # The rescue_burst contract (debuglog.EVENTS) pins
                        # the event fields, so the close position itself
                        # stays loop-local — held_s spans [here, the offer].
                        pending_veto = False
                    elif pending is not None:
                        # Count only real audio: a zero-length frame must
                        # not advance the hold.
                        pending_samples += len(frame) // 2
                    # The offer veto: while the segmentation pipeline owns
                    # the live audio, no rescue candidate may fire from it.
                    # A dynamic long-window sentence does not emit until
                    # speech_end + ~1.5-2.5 s, past any fixed delay, and
                    # once it does the overlap ring suppresses the held
                    # candidate. VS-113 (owner ruling 2026-12-18): dictation
                    # owns its audio — the earlier speech-class release let
                    # a word-class mishear of mid-utterance speech fire a
                    # command while the user was dictating, so the veto now
                    # holds for the whole utterance, unconditional.
                    vad_utterance = (
                        vad.in_utterance()
                        if callable(getattr(vad, "in_utterance", None))
                        else False
                    )
                    if pending is not None and pending_samples >= offer_after:
                        if vad_utterance:
                            # Record the veto so the offer says which
                            # condition actually released it.
                            pending_veto = True
                        else:
                            # Offer after this frame's emissions were
                            # ringed: an emission that closed on any frame
                            # inside the hold must suppress the candidate
                            # at offer time via the overlap ring.
                            self._offer_rescue(
                                pending, pending_speech, pending_samples, pending_veto
                            )
                            pending = None
        except Exception as e:  # a dead pipe must not die silently
            if not self._stop_reader.is_set():
                self._log(f"live capture stream error: {e}")
                self._report_mic_failure()
        if self._dbg.enabled and self._sid:
            # frames == 0 while still open is the "captured nothing" shape.
            self._dbg.event("recorder_eof", sid=self._sid, frames=frames, zero_frames=frames == 0)
        if frames == 0 and not self._stop_reader.is_set():
            # pw-record died at startup: the session looks live but captures
            # nothing. Counts only, no audio, no text.
            self._log(
                "live capture: 0 audio frames — recorder exited before "
                "the first frame; check pw-record startup "
                "(`pw-record --rate=16000 --channels=1` on a file)"
            )
            self._report_mic_failure()
        if (
            locked is None
            and dead_input
            and frames > 0
            and audio_pos >= DEAD_INPUT_MIN_S * SAMPLE_RATE
        ):
            # Frames arrived but every sample sat at digital silence: a
            # muted or mis-routed default source is otherwise
            # indistinguishable from "the owner said nothing". One line,
            # counts and device only.
            device = read_default_capture_source_name()
            secs = round(audio_pos / SAMPLE_RATE, 1)
            self._log(
                f"live capture: DEAD INPUT — {frames} frames over "
                f"{secs} s, peak {peak}/32767: the source delivered "
                f"no audio at all"
                + (f" (device: {device})" if device else "")
                + "; check `wpctl status` and the tray mute state"
            )
            self._report_mic_failure()
            if self._dbg.enabled and self._sid:
                self._dbg.event(
                    "dead_input",
                    sid=self._sid,
                    frames=frames,
                    samples=audio_pos,
                    peak=peak,
                    duration_s=secs,
                    device=device,
                )
        if locked is not None:
            # The loop ended because the desktop locked: finish the
            # kill-switch-shaped teardown now that this thread is out of the
            # frame loop.
            self._abort_session_after_screen_lock(locked)

    def _emit_segment(
        self,
        segment_id: str,
        samples: list[float],
        bounds: SegmentBounds | None,
        why: str = "end_silence",
    ) -> None:

        if not (self._dbg.enabled and self._sid) or bounds is None:
            return
        self._dbg.event("vad_onset", sid=self._sid, g=segment_id, sample=bounds.raw_start)
        self._dbg.event(
            "vad_offset", sid=self._sid, g=segment_id, sample=bounds.raw_end, emitted=True, why=why
        )
        self._dbg.event(
            "segment_emit",
            sid=self._sid,
            g=segment_id,
            start_sample=bounds.padded_start,
            end_sample=bounds.padded_end,
            pad_applied=int(PAD_S * SAMPLE_RATE),
            file=self._dbg.segment_file(segment_id, encode_float_to_pcm_int16(samples)),
        )

    def _gate_transcribe_and_paste(self) -> None:
        # Only gate text the predicate matched is ever pasted; a gate engine
        # raise disables the gate for the rest of the session with one line.
        try:
            while True:
                payload = self._segment_queue.get()
                if payload is None:
                    break
                samples, gctx, cand, bounds = payload
                # Consumed in emit order: the same segment_id the reader
                # assigned for these samples.
                segment_id = f"g{self._done_n}"
                self._done_n += 1
                # Re-assert the blue claim: the reader already raised it at
                # speech onset (see _read_frames_and_queue_segments), but a
                # queued segment can also arrive after a missed edge, and
                # delivery is in progress either way. The finally is what
                # makes the claim safe — every per-segment exit (rescue,
                # routed, engine miss, paste, raise) puts a still-open live
                # session back to red (or keeps blue when the reader is
                # already inside the next utterance), so blue can never
                # stick on the panel. Sessions that ended are idle's job
                # (release()'s own set_state) or the kill path's exit.
                self._publish_state("think")
                try:
                    if cand is not None:
                        # A rescue burst gets the gate decode only: every exit
                        # of _rescue_route is terminal for the candidate.
                        if self._rescue_route(segment_id, cand):
                            break  # kill switch stopped a routed rescue paste
                        continue
                    dur = (bounds[1] - bounds[0]) / SAMPLE_RATE if bounds is not None else None
                    decision = decide.segment_route(
                        self._gate if self._command_gate_is_active() else None,
                        self._gate_match,
                        gctx,
                        dur,
                        self._long_after_s,
                        overlap_delivered=(
                            dur is not None
                            and bounds is not None
                            and (
                                (
                                    dur <= CommandGate.WORD_SPEECH_MAX_S
                                    and self._bounds_overlap_delivered_rescue_audio(bounds)
                                )
                                or self._bounds_contained_in_delivered_rescue_audio(bounds)
                            )
                        ),
                    )
                    if decision.route == "command":
                        if self._killed:
                            break  # nothing pastes after the kill
                        # segment_route: route "command" only comes back with the
                        # matched map phrase set.
                        assert decision.phrase is not None
                        if self._dbg.enabled and self._sid:
                            # so deliver()'s route event carries this segment
                            self._dbg.context = {"sid": self._sid, "g": segment_id}
                        try:
                            self._paste(decision.phrase)  # exact command phrase
                        except (RuntimeError, OSError) as e:
                            self._paste_fails += 1
                            self._log(f"live paste failed: {e}")
                            self._dbg.context = {}
                            self._emit(decision.phrase)
                        continue  # routed: never reaches the engine
                    if decision.reason == "delivered":
                        self._log(
                            f"live segment {segment_id} skipped (audio already delivered as command)"
                        )
                        if self._dbg.enabled and self._sid:
                            # "delivered" is only returned when overlap_delivered
                            # was computed, which requires bounds.
                            assert bounds is not None
                            self._dbg.event(
                                "segment_skip",
                                sid=self._sid,
                                g=segment_id,
                                reason="delivered",
                                start_sample=bounds[0],
                                end_sample=bounds[1],
                            )
                        continue
                    if decision.reason == "speech_mode":
                        # segment_route classifies speech mode from a non-None
                        # dur, which requires bounds.
                        assert dur is not None and bounds is not None
                        self._log(
                            f"live segment {segment_id} gate skipped "
                            f"(speech mode, {dur:.2f} s of speech)"
                        )
                        if self._dbg.enabled and self._sid:
                            self._dbg.event(
                                "segment_skip",
                                sid=self._sid,
                                g=segment_id,
                                reason="speech_mode",
                                start_sample=bounds[0],
                                end_sample=bounds[1],
                            )
                    elif decision.reason == "gate_disabled":
                        self._gate_off = True
                        self._log(f"command gate disabled ({decision.error})")
                    text = ""
                    failed = False
                    transcribe_start = time.monotonic()
                    try:
                        text = self._eng.transcribe((SAMPLE_RATE, samples))
                    except Exception as e:  # one bad segment must not end the session
                        failed = True
                        self._log(f"live transcribe failed: {e}")
                    elapsed_ms = round((time.monotonic() - transcribe_start) * 1000)
                    if self._dbg.enabled and self._sid:
                        self._dbg.event(
                            "transcribe",
                            sid=self._sid,
                            g=segment_id,
                            ms=elapsed_ms,
                            chars=len(text),
                            text=text,
                        )
                    if not text:
                        if not failed:
                            # Make "heard nothing" visible: an utterance
                            # vanishing silently is the worst failure shape.
                            # Counts and ms only — no audio, no text.
                            self._log(
                                f"live segment: engine heard nothing "
                                f"({len(samples)} samples, {elapsed_ms} ms)"
                            )
                        continue  # the engine heard nothing in this segment
                    if self._killed:
                        break  # kill switch: even a finished transcript is dropped
                    self._dbg.context = {"sid": self._sid, "g": segment_id}
                    try:
                        self._paste(text + " ")  # trailing space joins utterances
                    except (RuntimeError, OSError) as e:
                        self._paste_fails += 1  # counts only, never transcript bytes
                        self._log(f"live paste failed: {e}")
                        self._dbg.context = {}
                        self._emit(text)
                finally:
                    if self._rec is not None and not self._released and not self._killed:
                        # Back to red only when the mic is NOT already inside
                        # the next utterance (the reader thread owns the
                        # _in_speech mirror; the worker never touches the VAD).
                        self._publish_state("think" if self._in_speech else "rec")
        except BaseException as e:
            if self._dbg.enabled and self._sid:
                # An uncaught raise kills this loop while the session stays
                # open — the log must show exactly that moment.
                self._dbg.event("worker_died", sid=self._sid, error=repr(e))
            raise
        finally:
            self._drain.set()

    def _rescue_route(self, segment_id: str, cand: RescueCandidate) -> bool:
        # Unlike a normal segment, a rescue miss never falls through to the
        # transcription engine: this is audio nobody claimed.
        if not self._command_gate_is_active():
            self._log(
                f"live rescue: dropped ({len(cand.samples)} samples) — command gate unavailable"
            )
            self._emit_rescue_decode_debug_event(segment_id, reason="gate_off")
            return False
        # _command_gate_is_active(): both gate seams are wired while a
        # session runs.
        assert self._gate is not None and self._gate_match is not None
        try:
            burst_s = (cand.burst_end_sample - cand.burst_start_sample) / SAMPLE_RATE
            gtxt = self._gate.routing_text(list(cand.samples), burst_s)
        except (RuntimeError, ValueError) as e:
            self._gate_off = True  # permanent per session, like the gate hit
            self._log(f"command gate disabled ({e.__class__.__name__}: {e})")
            self._emit_rescue_decode_debug_event(segment_id, reason="gate_error")
            return False
        if not self._gate_match(gtxt):
            stripped = normalize(str(gtxt)).strip()
            key = " ".join(word for word in stripped.split() if word != UNK)
            self._log(f"live rescue: no command match ({len(cand.samples)} samples)")
            self._emit_rescue_decode_debug_event(
                segment_id, reason="empty" if not stripped else ("unk" if not key else "no_match")
            )
            return False
        if self._killed:
            self._emit_rescue_decode_debug_event(segment_id, reason="killed")
            return True  # kill switch: nothing pastes after the kill
        # One utterance, one command: adjacent bursts can arrive twice
        # with the same phrase in their context — e.g. two bursts of one
        # multi-word command released after the utterance pops. A second
        # window overlapping audio whose same phrase already delivered is
        # a repeat, not a new command.
        for fired_start, fired_stop, fired_phrase in self._rescue_fired:
            if (
                fired_phrase == gtxt
                and cand.start_sample < fired_stop
                and cand.stop_sample > fired_start
            ):
                self._log(
                    "live rescue: dropped (same phrase already delivered from overlapping audio)"
                )
                self._emit_rescue_decode_debug_event(segment_id, reason="dup_phrase")
                return False
        if self._lock_gate is not None:
            # A rescued command injects keystrokes like any other route, so
            # it passes the same decision. It runs after the match so a
            # missed candidate never pays for the focused-window query.
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            if not allowed:
                self._log(f"live rescue: command not sent — screen locked ({reason})")
                self._emit_locked_debug_event("blocked", reason, "rescue", wm_class=app)
                return False
        self._emit_rescue_decode_debug_event(segment_id, fired=True, phrase=gtxt)
        # The window this command consumed (burst plus its ±0.5 s context)
        # is now owned by the command lane: the VAD's segment for the same
        # word arrives next and gets skipped in _gate_transcribe_and_paste
        # instead of pasting a second time.
        self._rescue_delivered.append((cand.start_sample, cand.stop_sample))
        self._rescue_fired.append((cand.start_sample, cand.stop_sample, gtxt))
        if self._dbg.enabled and self._sid:
            # so deliver()'s route event carries this segment
            self._dbg.context = {"sid": self._sid, "g": segment_id}
        try:
            self._paste(gtxt)  # exact command phrase
        except (RuntimeError, OSError) as e:
            self._paste_fails += 1
            self._log(f"live paste failed: {e}")
            self._dbg.context = {}
            self._emit(gtxt)
        return False

    def _emit_rescue_decode_debug_event(
        self,
        segment_id: str,
        *,
        fired: bool = False,
        reason: str | None = None,
        phrase: str | None = None,
    ) -> None:

        if self._dbg.enabled and self._sid:
            self._dbg.event(
                "rescue_decode",
                sid=self._sid,
                g=segment_id,
                fired=fired,
                reason=reason,
                phrase=phrase,
            )


def emit_transcript(text: str) -> None:
    """Degraded-mode sink (no clipboard path). Transcripts are never
    logged, but a systemd user unit sends stdout to the journal: the text
    goes to a real TTY only; under the unit a pointer is logged, never
    bytes."""
    if sys.stdout.isatty():
        print(text)  # noqa: T201 - transcripts reach a real TTY only (privacy: never journalled)
    else:
        sys.stderr.write(
            f"linux_voice_access.daemon: transcript suppressed ({len(text)} chars) — stdout is not a TTY (journal); fix the paste path or run in a terminal\n"
        )


def exec_restore_ms(config_path: Path | None = None) -> int:
    """[exec].restore_ms: milliseconds paste_text waits after the paste
    chord before restoring the previous clipboard (the paste target fetches
    the selection during that window). RESTORE_MS when the key is absent."""
    table = load_table("exec", config_path)
    return int(table.get("restore_ms", RESTORE_MS))


def exec_paste_keys(config_path: Path | None = None) -> tuple[str, dict[str, str]]:
    """[exec].paste_keys + [exec].paste_keys_by_class: the global paste chord
    and per-app overrides keyed by WM_CLASS class, merged over the text
    executor's built-ins (PASTE_KEYS / PASTE_KEYS_BY_CLASS). Every value is
    parse-validated here, so a chord typo fails at startup. Returns
    (chord, overrides)."""
    table = load_table("exec", config_path)
    chord = str(table.get("paste_keys", PASTE_KEYS))
    user = table.get("paste_keys_by_class", {})
    if not isinstance(user, dict):
        raise ValueError('[exec].paste_keys_by_class must be a table of class = "chord" entries')
    overrides = dict(PASTE_KEYS_BY_CLASS)
    for cls, spec in user.items():
        overrides[str(cls).lower()] = str(spec)
    try:
        parse_chord(chord)
    except ValueError as e:
        raise ValueError(f"[exec].paste_keys: {e}") from e
    for cls, spec in overrides.items():
        try:
            parse_chord(spec)
        except ValueError as e:
            raise ValueError(f"[exec].paste_keys_by_class.{cls}: {e}") from e
    return chord, overrides


def exec_paste_gate(config_path: Path | None = None) -> str:
    """[exec].paste_gate: the dictation paste policy — "off" (default: the
    focus gate is never consulted, dictation pastes directly) or "on" (paste
    only on a positive focused-editable verdict, a definite negative refuses
    visibly, an unknown caret arms the confirmation panel). Any other value
    raises ValueError at startup."""
    table = load_table("exec", config_path)
    value = str(table.get("paste_gate", "off")).strip().lower()
    if value not in ("off", "on"):
        raise ValueError(f'[exec].paste_gate must be "on" or "off" (got {value!r})')
    return value


def app_aliases_table(config_path: Path | None = None) -> dict[str, str]:
    """[apps].aliases: the owner's words for installed apps — a table of
    `alias = "app"` strings the `open` and `switch to` ladders resolve
    before the desktop's own names. An empty or absent table is normal."""
    table = load_table("apps", config_path)
    raw = table.get("aliases", {})
    if not isinstance(raw, dict):
        raise ValueError(f"[apps].aliases must be a table of alias = \"app\" strings (got {raw!r})")
    aliases: dict[str, str] = {}
    for alias, name in raw.items():
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError(f"[apps].aliases keys must be non-empty strings (got {alias!r})")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"[apps].aliases values must be non-empty strings (got {name!r})")
        aliases[alias] = name
    return aliases


def exec_paste_gate_allow(config_path: Path | None = None) -> frozenset[str]:
    """[exec].paste_gate_allow: app ids that force-allow the dictation paste
    while paste_gate = on (the escape hatch for roles the built-in ladder
    refuses, e.g. 'terminal'). A listed id pastes whenever the cached focus
    object reports STATE_FOCUSED; a password field refuses before any
    allow-list effect. Ids resolve through identity.table_entry_for_identity, the same way the
    paste-chord tables resolve. Default (key absent): ["org.kde.konsole"].
    A non-list or a non-string entry raises ValueError at startup."""
    table = load_table("exec", config_path)
    raw = table.get("paste_gate_allow", sorted(focusgate.DEFAULT_ALLOW_APPS))
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"[exec].paste_gate_allow must be a list of app-id strings (got {raw!r})")
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                f"[exec].paste_gate_allow must hold only non-empty strings (got {item!r})"
            )
    return frozenset(item.strip() for item in raw)


def exec_confirm(config_path: Path | None = None) -> tuple[bool, float]:
    """[exec].confirm + confirm_timeout_s: the destructive-action
    confirmation lane. confirm is "on" (default) or "off"; on, a tier-2
    destructive action (a blocklisted element name, a map entry flagged
    `confirm = true`, a paste on an unknown caret) is shown on screen and
    fired only by a spoken confirmation; off, that tier fires on first
    contact, while the never-permit catalog stays refused either way.
    confirm_timeout_s is the armed window in seconds (default 10, floor 1).
    An unknown value or a non-number raises ValueError at startup."""
    table = load_table("exec", config_path)
    value = str(table.get("confirm", "on")).strip().lower()
    if value not in ("on", "off"):
        raise ValueError(f'[exec].confirm must be "on" or "off" (got {value!r})')
    raw = table.get("confirm_timeout_s", confirm.DEFAULT_TIMEOUT_S)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"[exec].confirm_timeout_s must be a number of seconds (got {raw!r})")
    return value == "on", max(confirm.MIN_TIMEOUT_S, float(raw))


def delivery_backend(config_path: Path | None = None) -> str:
    """[delivery].backend: how the `keys` executor delivers chords —
    "xdotool" (default, X11) or "uinput" (kernel virtual keyboard, works
    under Wayland, see uinput.py). An unknown value raises ValueError at
    startup."""
    table = load_table("delivery", config_path)
    return executors.validated_delivery_backend(str(table.get("backend", "xdotool")))


def overlay_command_toasts(config_path: Path | None = None) -> bool:
    """[overlay].command_toasts: show each fired command's canonical map
    phrase as an overlay toast — 3 s at top-center of the primary screen,
    drawn by ModeToast.show_segment. False (default): fired commands paint
    nothing on the overlay surface. The mode/mic/startup/failure cards are
    not gated by this key. A non-bool value raises ValueError at
    startup."""
    value = load_table("overlay", config_path).get("command_toasts", DEFAULT_COMMAND_TOASTS)
    if not isinstance(value, bool):
        raise ValueError(f"[overlay].command_toasts must be true or false (got {value!r})")
    return value


def exec_command_map_path(config_path: Path | None = None) -> Path:
    """[exec].command_map: the command-map TOML. Relative values resolve
    against the repo root; the default is grammar/commands.toml, and an
    absent file is the empty map (paste-only daemon)."""
    value = load_table("exec", config_path).get("command_map")
    if value is not None:
        configured_path = Path(str(value)).expanduser()
        if configured_path.is_absolute():
            return configured_path
        return REPO_ROOT / configured_path
    return REPO_ROOT / "grammar" / "commands.toml"


def debug_config(config_path: Path | None = None) -> tuple[bool, int]:
    """[debug].enabled + chunk_s: the debug capture is off unless the TOML
    or --debug turns it on. chunk_s is the continuous-audio WAV rotation
    step in seconds. A non-positive or non-integer chunk_s raises."""
    table = load_table("debug", config_path)
    chunk_s = table.get("chunk_s", 300)
    if not isinstance(chunk_s, int) or chunk_s < 1:
        raise ValueError("[debug].chunk_s must be a positive integer (seconds)")
    return bool(table.get("enabled", False)), int(chunk_s)


def denoise_config(config_path: Path | None = None) -> tuple[bool, float]:
    """[denoise].enabled + agc_target_dbfs: the optional cleanup stage
    (denoise.py) is off unless the TOML turns it on. agc_target_dbfs is the
    AGC loudness target in dBFS (default -14.0), clamped into
    AGC_TARGET_RANGE (-24..-6). A non-numeric value raises."""
    table = load_table("denoise", config_path)
    target = table.get("agc_target_dbfs", DEFAULT_AGC_TARGET_DBFS)
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("[denoise].agc_target_dbfs must be a number (dBFS)")
    return (
        bool(table.get("enabled", False)),
        float(min(max(float(target), AGC_TARGET_RANGE[0]), AGC_TARGET_RANGE[1])),
    )


def activation_hotword_config(config_path: Path | None = None) -> bool:
    """[activation].hotword_enabled: the hotword wake lane (VS-35), default
    ON. On, the daemon starts ASLEEP: capture, VAD and the command gate
    run, but the routing gate in deliver() refuses every command and
    dictation result until one of the wake phrases opens it, and a sleep
    phrase closes it again. Off, the mic stays fully off until the toggle
    key arms it, exactly as before the lane existed; the sleep phrases
    then stop the mic like any other disarm. A non-bool value raises
    ValueError at startup."""
    value = load_table("activation", config_path).get("hotword_enabled", True)
    if not isinstance(value, bool):
        raise ValueError(f"[activation].hotword_enabled must be true or false (got {value!r})")
    return value


def commands_rescue_config(config_path: Path | None = None) -> tuple[bool, float, float]:
    """[commands].energy_rescue + rescue_min_snr_db + rescue_offer_delay_s:
    the energy rescue lane (rescue.py), default ON. rescue_min_snr_db is the
    burst threshold above the rolling p20 noise floor, clamped into
    RESCUE_MIN_SNR_RANGE (4..16 dB). rescue_offer_delay_s is the minimum
    hold before offering a closed candidate, clamped into
    RESCUE_OFFER_DELAY_RANGE (0..2 s, default 0.5). A wrong type raises at
    startup; a boolean is not a number."""
    table = load_table("commands", config_path)
    energy_rescue_on = table.get("energy_rescue", True)
    if not isinstance(energy_rescue_on, bool):
        raise ValueError("[commands].energy_rescue must be a boolean")
    snr = table.get("rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB)
    if isinstance(snr, bool) or not isinstance(snr, (int, float)):
        raise ValueError("[commands].rescue_min_snr_db must be a number (dB)")
    delay = table.get("rescue_offer_delay_s", DEFAULT_RESCUE_OFFER_DELAY_S)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)):
        raise ValueError("[commands].rescue_offer_delay_s must be a number (s)")
    return (
        bool(energy_rescue_on),
        float(min(max(float(snr), RESCUE_MIN_SNR_RANGE[0]), RESCUE_MIN_SNR_RANGE[1])),
        float(min(max(float(delay), RESCUE_OFFER_DELAY_RANGE[0]), RESCUE_OFFER_DELAY_RANGE[1])),
    )


def _atspi_capture(
    dbg, trace: dict[str, object], app: str | None, error: str | None = None
) -> None:
    # Two artifacts, one directory: `atspi-<sid>-<g>.jsonl` (header: what the
    # walk saw and what the resolver did, then one line per interactive
    # element in the `bench/probe_atspi.py --dump-nodes` schema, so the tree
    # replays through `bench/bench_atspi_resolve.py`) and one `atspi` event
    # line naming the file. A dump write that fails leaves `file` out of the
    # event; the line still lands.
    # trace["nodes"] is the atspi walk's dump rows (atspi.py) or absent.
    nodes = cast("list[object]", trace.get("nodes") or [])
    resolution = {
        field_name: trace[field_name]
        for field_name in ("query", "normalized", "alias", "rung", "role_filter", "matches")
        if field_name in trace
    }
    verdict = trace.get("verdict") or "ERROR"
    detail = trace.get("detail") or (error or "no outcome recorded")
    sid = dbg.context.get("sid") or dbg.sid or "s0"
    segment_id = dbg.context.get("g", "-")
    header = {
        "kind": "atspi-dump",
        # ISO-8601 local with offset: the sidecar must be datable on
        # its own across utterances.
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "identity": trace.get("identity"),
        "app": app,
        "candidates": trace.get("candidates", []),
        "picked_frame": trace.get("picked_frame", ""),
        "frames": trace.get("frames", []),
        "pages": trace.get("pages", []),
        "docs": trace.get("docs", []),
        # prune counts what the visibility gate dropped; gate names
        # the signal that judged the walk ("unavailable" with
        # non-zero counts is a bug report, not a clean run).
        "prune": trace.get("prune", {}),
        "gate": trace.get("gate", ""),
        # Which namespace answered the state-constant lookup: without
        # it a capture full of `no-states-fallback` cannot say whether
        # the resolver found nothing or was never asked.
        "states_api": trace.get("states_api", ""),
        "helper_restarts": trace.get("helper_restarts", 0),
        "walked": trace.get("walked", 0),
        "nodes": len(nodes),
        "truncated": trace.get("truncated", False),
        "ms": trace.get("ms", 0),
        "resolution": resolution,
        "verdict": verdict,
        "detail": detail,
    }
    # Each key is conditional so a plain walk's header stays minimal.
    for key in (
        "action",
        "action_index",
        "helper_error",
        "chips_error",
        "title_refreshed",
        "bus_apps",
        "bus_apps_total",
        "role_read_errors",
        # the selection-open lane: which count gated Return, whether
        # the key went, and if not, why
        "selection_count",
        "key",
        "open_note",
        # which nodes carried rects, and what shift moved them into
        # screen space
        "rects",
        "rect_translation",
        # the placed chip payload (num,label,x,y per chip)
        "chips",
        # what each chip numbers (num/role/name per chip)
        "tagged",
    ):
        if key in trace:
            header[key] = trace[key]
    if error:
        header["error"] = error
    lines = [json.dumps(header, default=str)]
    lines += [json.dumps(node, default=str) for node in nodes]
    name = dbg.write_text(f"atspi-{sid}-{segment_id}.jsonl", "\n".join(lines) + "\n")
    fields = {
        "app": app,
        "query": resolution.get("normalized"),
        "verdict": verdict,
        "nodes": len(nodes),
        "walked": trace.get("walked", 0),
        "ms": trace.get("ms", 0),
        "truncated": trace.get("truncated", False),
        "detail": detail,
    }
    # The event line alone must answer whether a selection click opened its
    # row: selection_count is the readback, key the pressed key or null,
    # open_note the skip reason or null.
    for key in ("selection_count", "key", "open_note"):
        if key in trace:
            fields[key] = trace[key]
    if name:
        fields["file"] = name
    dbg.event("atspi", **fields)


# The three router modes, switchable by saying their names from any mode.
# The attribute is `router_mode`, never bare `mode`: the debug
# session_open field and the hint session already use that name.
ROUTER_MODES = ("command", "default", "dictation")


class RouterMode:
    """The daemon's one router-mode state: "command" (a map miss is logged
    only), "default" (hit fires, miss pastes — the mode at every daemon
    start), "dictation" (router off, everything typed literally). A mutable
    holder because deliver, the live command gate and the tray all read the
    same truth, set only by the reserved switch phrases."""

    __slots__ = ("value",)

    def __init__(self, value: str = "default") -> None:
        self.value = value


#: The two hotword targets of the map's reserved hotword entries.
HOTWORD_TARGETS = ("wake", "sleep")


class HotwordGate:
    """The daemon's one hotword routing state (VS-35): `enabled` is
    [activation].hotword_enabled; while `asleep` the capture pipeline
    (recorder, VAD, command gate, worker) runs exactly like a live
    session, but the routing gate in deliver() refuses every command and
    dictation result — only a wake phrase gets through. The LiveSession
    actor flips the state through its press/wake/enter_asleep doors.

    The refusal counter is the log rule: one named line per closed-gate
    period (note_refusal answers True exactly once per period), the rest
    counted only — a per-utterance refusal spam would bury everything
    else on stderr, and the words said never reach the line. take_refusals
    ends a period and returns the count so the holder can name it once."""

    __slots__ = ("asleep", "enabled", "first_logged", "refusals")

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.asleep = enabled  # the daemon starts ASLEEP when the lane is on
        self.refusals = 0
        self.first_logged = False

    def note_refusal(self) -> bool:
        """Count one closed-gate refusal; True means this is the first of
        the current period and the caller logs the named line."""
        self.refusals += 1
        if self.first_logged:
            return False
        self.first_logged = True
        return True

    def take_refusals(self) -> int:
        """End the current closed-gate period: the refusal count so far,
        period state reset for the next close."""
        total = self.refusals
        self.refusals = 0
        self.first_logged = False
        return total


def command_segment_text(phrase: str, arg: str | None) -> str:
    """The segment line for a fired command, shown by the panel caption and
    the command toast: the canonical map phrase, then the spoken argument
    wrapped in the same curly quotes the widget puts around dictated words
    (U+201C/U+201D — the pair plasmoid/contents/ui/main.qml renders for the
    dictation kind), so the dynamic part of the utterance is visible: the
    `open` verb answered with `console` shows the verb and the quoted
    argument instead of the verb alone. A command with no argument —
    `page down`, a mode switch — is the phrase alone; surrounding
    whitespace in the argument is trimmed."""
    spoken = (arg or "").strip()
    if not spoken:
        return phrase
    return f"{phrase} \u201c{spoken}\u201d"


def make_deliver(
    cmap: CommandMap,
    restore_ms: int,
    paste_keys: str,
    paste_keys_by_class: dict[str, str],
    dbg: DebugLog | None = None,
    lock_gate: LockGate | None = None,
    backend: str = "xdotool",
    keyboard: VirtualKeyboard | None = None,
    clipboard: str = "xclip",
    paste_gate: focusgate.FocusGate | None = None,
    confirm_gate: confirm.ConfirmGate | None = None,
    router_mode: RouterMode | None = None,
    on_mode: Callable[[str], None] | None = None,
    on_segment: Callable[[str, str, bool], None] | None = None,
    hotword: HotwordGate | None = None,
    on_hotword: Callable[[str], None] | None = None,
) -> Callable[[str], None]:
    """Route one finished utterance: a mapped phrase fires its action,
    anything else is dictation — pasted as usual, or typed character by
    character while kwin's overview effect is open (its search field takes
    keystrokes, not the paste chord). While the overview is open the Konsole
    launch never fires: the utterance types itself into the overview's
    search field instead. An `action = "insert"` row is dictation carrying
    reviewed map text (punctuation, VS-19): its target is inserted verbatim
    through that same dictation route — paste gate, caret confirmation and
    overview handling included — and executors.run refuses the action, so
    the payload can never arrive by a path the paste gate does not govern.

    A command that matched but failed to execute logs loudly and consumes
    the utterance: no emit-sink fallback and never a paste fallback — a
    failed "page down" must not turn into dictated prose. The raised
    exception therefore only ever means "the paste path failed".

    Router modes: the three mode names are reserved commands, recognized
    from every mode and never passed through as text. "command mode" makes
    misses log-only, "dictation mode" types every other hit literally,
    "default mode" is the behavior above. Without a router_mode holder the
    miss lane is the plain paste route.

    Segment publishing: with on_segment wired, every completed segment is
    published once before its effect runs — a fired command as
    (canonical map phrase, kind "command", confirmed flag), a dictation
    paste attempt as (segment text, kind "dictation", confirmed flag) —
    so the outcome reaches the status surfaces even when the executor or
    the paste fails. The atspi tier publishes when its outcome is known
    (the click executed, or a confirmed click fired by `yes`), because an
    arm is not a completed outcome. Mode switches, refusals and
    confirmation arms publish nothing. The confirmation lane's `yes`
    publishes its stored action too, with the confirmed flag set: the
    status bus keeps the segment, and the surfaces that would name it a
    second time stay silent.

    In debug mode every route lands in the session's events.jsonl; sid/g
    come from dbg.context, set by the caller that owns the segment.

    Screen lock: with a LockGate wired, the utterance is checked against
    the cached screen-lock state and the focused window before anything
    touches X, and the reading is reused below as the app class. A refusal
    is silent-but-logged and consumes the utterance — a transcript must not
    reach the journal either.

    Hotword lane (VS-35): with a HotwordGate wired and `asleep`, the
    routing gate refuses EVERY command and dictation result before any
    effect — only a wake phrase of the map's reserved hotword entries
    gets through, handed to on_hotword("wake") with nothing else routed.
    The first refusal of a closed-gate period logs one named line, the
    rest are counted; neither line ever carries the words said. With the
    gate open (or the lane off) routing is the plain router. A mapped
    `action = "hotword"` phrase reaching the open router — the sleep
    phrase, or a wake phrase said while already listening — is the same
    kind of reserved daemon-owned switch as a mode change: it goes to
    on_hotword with its target and is never executed or pasted.

    backend/keyboard reach executors.run for the `keys` action and drive
    the paste chord and overview typing; `clipboard` carries the startup
    clipboard_tool() decision to paste_text. The defaults keep the X11
    route for hand-built callers.

    Confirmation lane: with a ConfirmGate wired the utterance is offered to
    the gate before the router, so while an arm is live the confirmation
    words are its alone — `yes` fires the stored action (after revalidating
    an AT-SPI element), `no` clears it, any other utterance clears the arm
    and is then routed normally. Outside an armed window the gate answers
    None for everything. A tier-2 action is stored and shown instead of
    executed: a map entry flagged `confirm = true`, an atspi name the
    blocklist claims (`executors` raises `atspi.ConfirmRequiredError`), and a
    dictation paste on an unknown caret verdict.

    Disambiguation dialogue: after the router resolves, a live PICK-mode
    hint session (executors.hint_session) takes precedence over the
    dictation route — see the branch below `match_prefixed`. The chips are
    the prompt: this lane adds no spoken sentence and never echoes what was
    said."""
    if dbg is None:
        dbg = DebugLog(enabled=False)

    # The two things a route can do: both are also the confirmation lane's
    # stored actions, so the direct and the confirmed path cannot drift.
    def run_command(
        cmd: Command, app: str | None, arg: str | None, confirmed: bool = False
    ) -> None:
        """Execute one routed command: the executors call, the atspi debug
        capture, the loud line. `atspi.ConfirmRequiredError` passes through — it
        is the confirmation lane's signal, not a failure. Every other raise
        is reported here and consumed (no paste fallback)."""
        # The target in the loud line comes from text.chord_for_app — the
        # same function executors.run applies — so line and chord cannot
        # disagree about which override fired.
        target = chord_for_app(app, cmd.target, cmd.in_)
        # The argument never reaches a log line or an event: it is
        # transcript content, while cmd.raw/target are reviewed map config.
        # What fired is reported by the executor in element names — the
        # app's words, not the speaker's. Only the atspi lane gets a trace
        # dict, which becomes one event plus one node dump when the command
        # ends. The transient segment line is the owner-approved exception:
        # it shows the argument in quotes on the widget and the toast, with
        # no history kept.
        trace: dict[str, object] | None = {} if (dbg.enabled and cmd.action == "atspi") else None
        # One compose for every publish below: all three sites report the
        # same routed argument, so the widget line cannot depend on which
        # outcome branch ran.
        segment = command_segment_text(cmd.say, arg)
        # Published before the executor runs: a fired command is an outcome
        # even when its action fails, and the text is the canonical map
        # phrase with its quoted argument, never the utterance the speaker
        # said. The atspi tier is the exception: its first answer can be a
        # confirmation arm, and an arm is not a completed outcome. That tier
        # publishes where its outcome is known — in the failure branch and
        # after a successful run, and a confirmed click publishes in
        # arm_click.
        if on_segment is not None and cmd.action != "atspi":
            on_segment(segment, statusbus.KIND_COMMAND, confirmed)
        try:
            executors.run(cmd, app, backend=backend, keyboard=keyboard, arg=arg, trace=trace)
        except atspi.ConfirmRequiredError:
            # No publish: the dialog is this utterance's whole outcome, and
            # the confirmed click publishes its own marked segment.
            if trace is not None:
                _atspi_capture(dbg, trace, app)
            raise
        except Exception as e:  # RuntimeError/ValueError from the executors
            if trace is not None:
                _atspi_capture(dbg, trace, app, error=f"{e.__class__.__name__}: {e}")
            if on_segment is not None and cmd.action == "atspi":
                # For the atspi tier this raise is the outcome: publish it.
                on_segment(segment, statusbus.KIND_COMMAND, confirmed)
            dbg.event(
                "deliver",
                route="command",
                cmd=cmd.raw,
                action=cmd.action,
                target=target,
                app=app,
                error=f"{e.__class__.__name__}: {e}",
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: command {cmd.raw!r} -> {cmd.action} FAILED: {e.__class__.__name__}: {e}\n"
            )
            return
        if on_segment is not None and cmd.action == "atspi":
            # The activation ran: this is the atspi tier's outcome.
            on_segment(segment, statusbus.KIND_COMMAND, confirmed)
        if trace is not None:
            _atspi_capture(dbg, trace, app)
        dbg.event(
            "deliver", route="command", cmd=cmd.raw, action=cmd.action, target=target, app=app
        )
        sys.stderr.write(
            (
                f"linux_voice_access.daemon: command {cmd.raw!r} -> {cmd.action} {target}"
                + (f" (app {app})" if cmd.in_ else "")
            )
            + "\n"
        )

    def run_paste(text: str, app: str | None, confirmed: bool = False) -> None:
        """The dictation paste: clipboard write, chord, restore, event,
        line. A raise means the paste path failed and propagates. With the
        defaults (xclip, no uinput keyboard) paste_text is reached with its
        own defaults."""
        # The paste ATTEMPT is the dictation outcome, published before the
        # clipboard write: whatever the paste does next, the surfaces can
        # already name this segment (decision-41).
        if on_segment is not None:
            on_segment(text, statusbus.KIND_DICTATION, confirmed)
        if (clipboard, keyboard) == ("xclip", None):
            paste_text(
                text,
                restore_ms=restore_ms,
                paste_keys=paste_keys,
                paste_keys_by_class=paste_keys_by_class,
            )
        else:
            paste_text(
                text,
                restore_ms=restore_ms,
                paste_keys=paste_keys,
                paste_keys_by_class=paste_keys_by_class,
                clipboard=clipboard,
                keyboard=keyboard,
            )
        dbg.event("deliver", route="paste", app=app, overview=text_probe_status())
        sys.stderr.write(
            f"linux_voice_access.daemon: pasted {len(text)} chars (clipboard restored after {restore_ms} ms)\n"
        )

    def arm_command(cmd: Command, app: str | None, arg: str | None) -> None:
        """Store and show a `confirm = true` map entry. The confirmation
        re-runs this exact routed command against the app that was focused
        when the phrase was spoken."""
        assert confirm_gate is not None  # deliver() arms only with a live gate
        target = chord_for_app(app, cmd.target, cmd.in_)
        confirm_gate.arm(
            label=cmd.say,
            kind="command",
            app=app or "",
            log_line=f"command {cmd.raw!r} -> {cmd.action} {target}",
            action=f"Run {cmd.raw!r}",
            target=f"{app or '<no focused app>'} — {cmd.action} {target}",
            fire=lambda: run_command(cmd, app, arg, confirmed=True),
        )

    def arm_click(req: atspi.ConfirmRequiredError, app: str | None, cmd: Command) -> None:
        """Store and show a resolved element the blocklist claims. The
        confirmation fires THAT element after re-reading its name and role
        through the stored handle: a confirmation never fires a substitute.
        The routed command rides along so the confirmed segment carries its
        phrase — the same line shape every other fired command shows."""
        assert confirm_gate is not None  # the atspi lane raises ConfirmRequiredError
        # only while the confirmation lane (and so the gate) is enabled
        node = req.node

        def describe_shown_element_change() -> str | None:
            hub = executors.get_hub()
            state = hub.node_state(node) if hub is not None else None
            if state is None:
                return f"the element shown ({node.name!r}) is gone or unreadable"
            name, role = state
            if (name, role) != (node.name, node.role):
                return (
                    f"the element shown is now {name!r} ({role}), was {node.name!r} ({node.role})"
                )
            return None

        def fire_shown_element() -> None:
            # ConfirmGate.fire() ignores the returned line; the loud lane
            # lives inside fire_confirmed itself. The publish comes AFTER
            # the activation — a click that failed to fire has no outcome
            # — and shows the fired phrase with the dialog's own word (the
            # arm's label) quoted, like every other command line.
            executors.fire_confirmed(node, keyboard=keyboard)
            if on_segment is not None:
                on_segment(command_segment_text(cmd.say, req.word), statusbus.KIND_COMMAND, True)

        confirm_gate.arm(
            label=req.word,
            kind="click",
            app=app or "",
            log_line=f"{node.name!r} ({node.role}) [{node.path}]",
            action=f"Click {node.name!r} ({node.role})",
            target=f"{app or '<no focused app>'}",
            revalidate=describe_shown_element_change,
            fire=fire_shown_element,
        )

    def arm_paste(text: str, app: str | None, why: str) -> None:
        """Store and show a dictation paste the paste gate could not place
        (UNKNOWN caret). Counts only: the panel names the app and how many
        characters, never what they are."""
        assert confirm_gate is not None  # deliver() arms only with a live gate
        confirm_gate.arm(
            label="paste",
            kind="paste",
            app=app or "",
            chars=len(text),
            log_line=f"paste {len(text)} chars into {app or '<no focused app>'} (caret unknown)",
            action=f"Paste {len(text)} characters",
            target=f"{app or '<no focused app>'} — {why}",
            fire=lambda: run_paste(text, app, confirmed=True),
        )

    def deliver(text: str) -> None:
        app: str | None = None
        focus_read = False  # one query per utterance, guard and route alike
        locked_reason: str | None = None
        if lock_gate is not None:
            app = focused_window_class()
            focus_read = True
            allowed, reason = delivery_allowed(lock_gate, app)
            if not allowed:
                locked_reason = reason
        if hotword is not None and hotword.asleep and locked_reason is None:
            # ASLEEP (VS-35): capture, VAD and recognition ran for this
            # utterance — the routing gate stops every effect. A wake
            # phrase routes to the daemon's wake door; anything else is
            # refused by name, once per closed-gate period, and counted.
            # The words said reach neither log line nor debug event.
            wake_cmd = cmap.match_command(text)
            if wake_cmd is not None and wake_cmd.action == "hotword" and wake_cmd.target == "wake":
                if on_hotword is not None:
                    on_hotword("wake")
                return
            if hotword.note_refusal():
                sys.stderr.write(
                    (
                        "linux_voice_access.daemon: asleep — utterance refused "
                        "(hotword gate closed; only the wake phrases get through)"
                    )
                    + "\n"
                )
            if dbg.enabled:
                # Counts and gate state only — a refused utterance names
                # nothing but itself being refused.
                dbg.event("deliver", route="asleep_refused", reason="hotword gate closed")
            return
        if confirm_gate is not None and locked_reason is None:
            # With an arm live this utterance belongs to the confirmation
            # lane, which answers for yes, the shown phrase, no, and (by
            # clearing itself) anything else. None means no arm is up.
            outcome = confirm_gate.handle_utterance(text)
            if outcome in (confirm.FIRE, confirm.CANCEL):
                return
        # The routing rules — router modes, the dictation demotion, the
        # console decline, argument capture, the disambiguation dialogue,
        # the command-mode refusal — are decide.utterance_route, the same
        # function the corpus runner imports to grade recorded audio.
        # Everything below is effect: report, state, paste, execute.
        decision = decide.utterance_route(
            text,
            cmap,
            router_mode.value if router_mode is not None else None,
            locked=locked_reason is not None,
            overview_open=overview_active,
            hint_dialogue_open=lambda: (
                (current_hint_session := executors.hint_session()) is not None
                and current_hint_session.mode == executors.PICK_MODE
            ),
            focus_pick_size=focus_pick_count,
        )
        if decision.kind == "blocked":
            if dbg.enabled:
                # "blocked" follows from a lock-guard refusal, which needs
                # the guard: a wired lock_gate.
                assert lock_gate is not None
                dbg.event(
                    "locked",
                    action="blocked",
                    reason=locked_reason,
                    route="command" if cmap.match_command(text) is not None else "dictation",
                    poll=lock_gate.is_locked(),
                    wm_class=app,
                )
            sys.stderr.write(
                f"linux_voice_access.daemon: utterance NOT sent — screen locked ({locked_reason})\n"
            )
            # Fail closed: an arm the speaker cannot confirm in person — or
            # a surface behind the locker — is no arm.
            if confirm_gate is not None:
                confirm_gate.cancel("screen locked")
            return
        if decision.kind == "mode":
            # Reserved switch: recognized from every mode, never passed
            # through as text, and daemon-owned state — no executor, no
            # subprocess (executors.run refuses the action by contract).
            cmd, name = decision.command, decision.mode
            # utterance_route: a "mode" decision always carries the matched
            # map entry that requested the switch.
            assert cmd is not None
            if name not in ROUTER_MODES:
                # A typo'd map row: loud and consumed like any failed
                # command — never a silent fall-through to the prior mode.
                dbg.event(
                    "deliver",
                    route="router_mode",
                    cmd=cmd.raw,
                    target=name,
                    error=f"unknown mode {name!r}",
                )
                sys.stderr.write(
                    f"linux_voice_access.daemon: mode switch to {name!r} FAILED — not a router mode (command|default|dictation)\n"
                )
                return
            if confirm_gate is not None:
                # The mode switch clears an armed destructive command.
                confirm_gate.cancel("router mode switch")
            if router_mode is not None:
                router_mode.value = name
            if on_mode is not None:
                on_mode(name)
            dbg.event("deliver", route="router_mode", cmd=cmd.raw, action="mode", target=name)
            sys.stderr.write(f"linux_voice_access.daemon: router mode -> {name}\n")
            return
        if decision.kind == "hotword":
            # Wake/sleep: daemon-owned capture state (VS-35) — like a mode
            # switch there is no executor and no subprocess (executors.run
            # refuses the action by contract); the on_hotword door runs the
            # same state machine a key press drives.
            cmd, hotword_target = decision.command, decision.hotword
            assert cmd is not None and hotword_target is not None
            if hotword_target not in HOTWORD_TARGETS:
                # A typo'd map row: loud and consumed like any failed
                # command — never a silent fall-through.
                dbg.event(
                    "deliver",
                    route="hotword",
                    cmd=cmd.raw,
                    target=hotword_target,
                    error=f"unknown hotword target {hotword_target!r}",
                )
                sys.stderr.write(
                    f"linux_voice_access.daemon: hotword switch to {hotword_target!r} FAILED"
                    " — not a hotword target (wake|sleep)\n"
                )
                return
            if confirm_gate is not None:
                # The state switch clears an armed destructive command:
                # the utterance after it belongs to the new capture state.
                confirm_gate.cancel("hotword switch")
            if on_hotword is not None:
                on_hotword(hotword_target)
            dbg.event(
                "deliver", route="hotword", cmd=cmd.raw, action="hotword", target=hotword_target
            )
            return
        if decision.demoted is not None:
            # Dictation mode: the router is off — even a reviewed map phrase
            # is words now ("scroll down" types its letters).
            dbg.event(
                "deliver",
                route="router_off",
                cmd=decision.demoted.raw,
                action=decision.demoted.action,
                target=decision.demoted.target,
            )
        if decision.declined is not None:
            # A new Konsole must never open on top of the open overview:
            # decline the match and let the dictation route type the
            # utterance into the overview's search field.
            dbg.event(
                "deliver",
                route="command_declined",
                cmd=decision.declined.raw,
                action=decision.declined.action,
                target=decision.declined.target,
                overview=text_probe_status(),
            )
            sys.stderr.write(
                f"linux_voice_access.daemon: overview open — command {decision.declined.raw!r} declined, dictated to the search field instead\n"
            )
        if decision.hint_dismiss:
            # A number must never fire an element the screen no longer
            # shows: the dialogue's chips come down before anything else
            # routes (names the reason, never the words said).
            executors.dismiss_hint_session("another utterance")
        if decision.kind == "focus_pick":
            # The pick card owns the utterance: cancel retires the card and
            # fires nothing, anything else is swallowed with the card still
            # up. As everywhere in this lane, no line or event carries the
            # words said.
            if decision.focus_pick_cancel:
                executors.dismiss_focus_pick("cancelled")
                dbg.event("deliver", route="focus_pick_cancelled")
            else:
                dbg.event("deliver", route="focus_pick_ignored")
                sys.stderr.write(
                    "linux_voice_access.daemon: focus pick open — neither a shown "
                    "number nor cancel; the card stays\n"
                )
            return
        if decision.kind == "refuse":
            # Command mode: a map miss is logged only — never typed, never
            # pasted, no overview keystroke either. A mis-heard phrase has
            # no path to any app. No line or event carries the words said.
            if not focus_read:
                app = focused_window_class()
            dbg.event("deliver", route="dictate_refused", app=app, reason=decision.reason)
            sys.stderr.write(
                (
                    "linux_voice_access.daemon: utterance NOT dictated — command mode (miss logged only)"
                )
                + "\n"
            )
            return
        cmd = decision.command
        arg = decision.arg  # the argument of an `args = true` command
        overview_is_open = decision.overview_open
        if cmd is None or cmd.action == "insert":
            # An insert row is a reviewed payload, not a subprocess: the
            # glyph replaces the utterance and lands through the exact
            # dictation route below — verbatim, no implicit whitespace,
            # paste gate and caret confirmation governing it like any
            # other pasted text.
            if cmd is not None:
                text = cmd.target
            # One overview probe per dictation (the console decline above
            # reuses its outcome); it and the focused window class land in
            # the debug event, so a field session where text vanished is
            # diagnosable from events.jsonl alone.
            if overview_is_open is None:
                overview_is_open = overview_active()
            if not focus_read:  # the guard above already looked, once
                app = focused_window_class()
            if overview_is_open:
                # The paste chord never reaches the overview's search
                # field, keystrokes do — type instead of paste. The search
                # box gets the NAME: trailing " ." or "," would filter every
                # window title out.
                search = search_text(text)
                if not search:
                    dbg.event(
                        "deliver",
                        route="type",
                        app=app,
                        overview=text_probe_status(),
                        error="pure punctuation — nothing to search",
                    )
                    sys.stderr.write(
                        (
                            "linux_voice_access.daemon: overview dictation was pure punctuation — nothing typed"
                        )
                        + "\n"
                    )
                    return
                if search != text:
                    dbg.event("deliver", route="type_trimmed")
                text = search
                try:
                    type_text(text, keyboard=keyboard)
                except Exception as e:
                    dbg.event(
                        "deliver",
                        route="type",
                        app=app,
                        overview=text_probe_status(),
                        error=f"{e.__class__.__name__}: {e}",
                    )
                    raise
                dbg.event("deliver", route="type", app=app, overview=text_probe_status())
                sys.stderr.write(
                    f"linux_voice_access.daemon: typed {len(text)} chars into the open overview (kwin effect detected)\n"
                )
                return
            # Paste gate ([exec] paste_gate = on): the dictation paste
            # needs a positive focused-editable verdict — a keep-last cache
            # read, never a D-Bus round trip here. Every other answer (no
            # focus event, stale cache, app off the a11y bus, password
            # field, non-editable role, listener down) refuses visibly and
            # touches nothing: no clipboard write, no paste chord. The
            # keys/kde/launch executors are not the paste path and never
            # consult the gate.
            if paste_gate is not None:
                if not focus_read:
                    app = focused_window_class()
                    focus_read = True
                gate_ok, gate_why = paste_gate.paste_allowed(app)
                if not gate_ok:
                    # An UNKNOWN caret arms the same confirmation panel —
                    # the paste shown by app and character count, never
                    # content. A definite verdict (not editable, password)
                    # stays a plain refusal: confirming does not change
                    # what the focused object is.
                    if confirm_gate is not None and focusgate.is_unknown_verdict(gate_why):
                        arm_paste(text, app, gate_why)
                        return
                    dbg.event("deliver", route="paste_refused", app=app, reason=gate_why)
                    sys.stderr.write(
                        f"linux_voice_access.daemon: dictation NOT pasted — paste gate: {gate_why}\n"
                    )
                    return
            run_paste(text, app)
            return
        if not focus_read:  # the guard above already looked, once
            app = focused_window_class()
        if cmd.confirm and confirm_gate is not None:
            # Tier 2 by declaration: the reviewed entry says it is
            # destructive, so the first utterance shows it and the
            # confirmation runs it. With [exec] confirm = off there is no
            # gate and the entry fires as any other command.
            arm_command(cmd, app, arg)
            return
        try:
            run_command(cmd, app, arg)
        except atspi.ConfirmRequiredError as req:
            # Tier 2 by name: the atspi lane resolved the spoken name to
            # one element the blocklist claims and handed it over un-fired.
            arm_click(req, app, cmd)

    return deliver


def _flatten_message_to_one_line(msg: object) -> str:

    return " ".join(str(msg).split())


def mute_capture(alias: str = DEFAULT_AUDIO_SOURCE) -> None:
    """Kill switch, part one: mute the mic. The mic stays muted outside
    active sessions. The target is PipeWire's default *source* — the node
    pw-record captures — and the alias resolves through WirePlumber, so the
    mute keeps working when the default changes."""
    try:
        subprocess.run(["wpctl", "set-mute", alias, "1"], check=False)
    except OSError as e:  # wpctl absent (a container without pipewire)
        sys.stderr.write(f"linux_voice_access.daemon: could not run wpctl to mute capture: {e}\n")


def read_default_capture_source_name() -> str:
    """Human name of the current default capture source for the dead-input
    log; "" on any failure. Only called on the dead path, so the two wpctl
    round trips cost a normal session nothing."""
    try:
        got = subprocess.run(
            ["wpctl", "get-default", "audio.source"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,  # probe on the dead-input path: any failure yields ""
        )
        node = got.stdout.strip().split(":", 1)[0].strip()
        if not node:
            return ""
        info = subprocess.run(
            ["wpctl", "info", node],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,  # same probe lane: a failed read just names nothing
        )
        for line in info.stdout.splitlines():
            line = line.strip()
            if line.startswith(("node.description = ", "media.name = ")):
                _, _, rest = line.partition('"')
                name = rest.split('"', 1)[0]
                if name:
                    return name
        return node  # a numbered id still beats naming nothing
    except OSError, subprocess.TimeoutExpired:
        return ""


def _start_tray(name: str, on_kill, on_toggle=None):

    try:
        from .tray import Tray

        tray = Tray(name, on_kill, on_toggle)
        tray.start()
    except Exception as e:  # missing module, no D-Bus, bad icon theme — degrade once
        sys.stderr.write(
            f"linux_voice_access.daemon: no tray indicator ({e.__class__.__name__}: {_flatten_message_to_one_line(e)}) — capture state prints to stderr instead\n"
        )
        return None
    if not getattr(tray, "live", True):
        sys.stderr.write(
            (
                "linux_voice_access.daemon: tray has no session bus, it is a stderr-only backend — capture state is on stderr"
            )
            + "\n"
        )
    return tray


def print_startup_diagnostics() -> None:
    """Print which interpreter is running and what the engines can load
    here — one line per engine, ready or unavailable with the fix named.
    Metadata only: no audio, no transcripts."""
    sys.stderr.write(
        f"linux_voice_access.daemon: interpreter {sys.executable} (prefix {sys.prefix})\n"
    )
    for name in sorted(ENGINES):
        why = ENGINES[name].missing_reason()
        if why is None:
            sys.stderr.write(f"linux_voice_access.daemon: engine {name}: ready\n")
        else:
            sys.stderr.write(f"linux_voice_access.daemon: engine {name}: unavailable ({why})\n")


def focus_pick_count() -> int:
    """How many candidates the focus pick card shows right now, 0 when no
    card is up — decide's probe for the locked-down pick dialogue."""
    session = executors.focus_pick_session()
    return 0 if session is None else len(session.candidates)


def make_command_gate(profile, cmap: CommandMap) -> CommandGate | None:
    """Warm the vosk command gate armed with the map's phrases, or return
    None after one visible line — never fatal: dictation must survive a
    broken command lane.

    The decoder's vocabulary is the map's phrases (`say` plus every `also`
    alias) + '[unk]', and CommandGate matches its decode against the same
    list. Vosk decides routing only: its text reaches a paste solely as a
    phrase the daemon-side cmap.match predicate re-confirms.

    The gate is armed only when the map has commands — with an empty map
    the predicate can never fire and the +~220 MiB model would buy
    silence."""
    try:
        phrases = cmap.phrases()
        gate = CommandGate(get_engine("vosk", profile), phrases)
        sys.stderr.write(
            f"linux_voice_access.daemon: vosk command gate armed ({len(phrases)}-phrase grammar, +context slice)\n"
        )
        return gate
    except Exception as e:  # model/module missing, native lib failure
        sys.stderr.write(
            f"linux_voice_access.daemon: command gate unavailable ({e}) — router-only\n"
        )
        return None


def make_gate_match(
    cmap: CommandMap, router_mode: RouterMode | None = None
) -> Callable[[str], bool]:
    """The worker's command-lane predicate (LiveSession.gate_match): True
    when the gate's text is a map phrase, which the worker then delivers.

    The console command is declined while the overview is open HERE, not
    only in deliver: a declined gate hit sends the segment on to the
    transcription engine, so the overview's search field receives the
    utterance as heard instead of the gate's phrase-substituted
    near-string. The probe runs only when the matched entry is the console
    launch.

    In dictation mode only the reserved switch phrases route: sending
    everything else to the engine keeps the words as heard. Command mode
    needs no change here — the gate only ever routes hits, and the miss
    refusal lives in deliver."""

    def gate_match(text: str) -> bool:
        cmd = cmap.match_command(text)
        if cmd is None:
            return False
        if cmd.action in ("mode", "hotword"):
            return True  # reserved switches: recognized from every mode,
        # and for hotword (VS-35) the gate match is how a wake phrase
        # reaches deliver() fast while the daemon is asleep.
        if router_mode is not None and router_mode.value == "dictation":
            return False
        return not (decide.opens_new_console(cmd) and overview_active())

    return gate_match


def run(args) -> int:
    """Start every resident piece, then wait for a toggle or a signal."""
    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/VAD native lib import (OMP ordering)
    print_startup_diagnostics()  # before any warm/press path can fail
    # Debug capture: off unless [debug].enabled or --debug. The object
    # always exists; disabled means every call site is a no-op and no
    # directory is created. Built here, before any child process or native
    # warning can print: with --debug the whole run's stderr — daemon lines
    # and helper children's — is also recorded to a run log.
    dbg = DebugLog(
        enabled=getattr(args, "debug", False), chunk_s=getattr(args, "debug_chunk_s", 300)
    )
    if dbg.enabled:
        run_log = dbg.start_run_log()
        note = f"; everything printed here is recorded to {run_log}" if run_log is not None else ""
        sys.stderr.write(
            f"linux_voice_access.daemon: DEBUG capture ON — every session writes full audio + an event log under {dbg.root} until deleted by hand (README: debug mode){note}\n"
        )
    restore_ms = args.restore_ms if args.restore_ms is not None else exec_restore_ms(args.config)
    # main() validates these at startup; getattr keeps hand-built
    # Namespaces (probes, tools) working with the executor's own defaults.
    paste_keys = getattr(args, "paste_keys", PASTE_KEYS)
    paste_keys_by_class = getattr(args, "paste_keys_by_class", PASTE_KEYS_BY_CLASS)
    cmap = getattr(args, "command_map", None)  # main() loads + audits at startup
    if cmap is None:
        cmap = load_map(exec_command_map_path(args.config))
    # Key delivery backend: uinput opens the virtual keyboard once at
    # startup, so a broken device fails startup with the installer-naming
    # message instead of failing the first "page down" mid-dictation. The
    # xdotool default touches no device here. The instance lives for the
    # process lifetime (one fd, written only by the deliver closure).
    backend = getattr(args, "delivery_backend", "xdotool")
    keyboard = None
    if backend == "uinput":
        try:
            keyboard = VirtualKeyboard()
        except RuntimeError as e:
            sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
            return 1
        # This line is the acceptance proof that the keys lane runs on the
        # virtual keyboard.
        sys.stderr.write(
            f"linux_voice_access.daemon: keys backend uinput: virtual keyboard '{keyboard.name}' created on /dev/uinput\n"
        )
    # Clipboard backend: the tool is session-specific — xclip on X11,
    # wl-copy >= 2.2 on Wayland. One decision at startup, one log line, and
    # the same choice threads into paste_text and the availability warning
    # below. The version probe runs only on Wayland. "disabled" is not
    # startup-fatal: keys and overview typing never touch the clipboard,
    # and a dictation paste raises visibly on every attempt.
    session_type = os.environ.get("XDG_SESSION_TYPE")
    wl_version = None
    if (session_type or "").strip().lower() == "wayland":
        try:
            wl_version = subprocess.run(
                ["wl-copy", "--version"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,  # missing/old wl-copy answers non-zero by design
            ).stdout
        except Exception:
            wl_version = None  # no wl-copy to ask: old by definition, gate decides
    clipboard, clip_note = clipboard_tool(session_type, wl_version)
    if clip_note:
        sys.stderr.write(f"linux_voice_access.daemon: clipboard: {clipboard} — {clip_note}\n")
    else:
        sys.stderr.write(f"linux_voice_access.daemon: clipboard: {clipboard} ({session_type})\n")

    # App identity: every per-app key table resolves against the focused
    # window's identity, which the linux-voice-access-identity KWin script pushes
    # over the session bus at load time and on every activation — one
    # mechanism on kwin_x11 and kwin_wayland. The service starts BEFORE
    # the script is loaded: a push with no name owner is silently dropped,
    # so the script's load-time push needs this receiver first. Nothing
    # installs on disk. Identity problems land as one visible line, and
    # the routes fall back to default chords.
    def on_kwin_restart() -> None:
        """KWin (re)started: the pushed identity is stale — clear it. A
        fresh KWin holds no script of ours, so ensure_loaded re-loads it
        and the load-time push re-primes the cache. The paste gate's focus
        cache clears with the identity: after a KWin restart, whatever
        focused before it is a guess until a fresh event lands."""
        identity.clear()
        if paste_gate is not None:
            paste_gate.clear()
        status = kwinscript.ensure_loaded()
        sys.stderr.write(
            f"linux_voice_access.daemon: identity: KWin (re)started — cache cleared, kwinscript {status}\n"
        )

    # Paste gate: [exec] paste_gate = on puts the dictation paste behind a
    # focused-editable verdict; off (the default) never consults it. The
    # listener (focusgate.FocusGate, a dbus-fast loop thread on the
    # accessibility bus) starts BEFORE the identity service so a verdict
    # can be cached from the first focus change on. A failed start() is one
    # visible line and the gate stays wired: on `on`, a listener that
    # cannot listen must refuse every paste by name — the escape hatch is
    # the flag off, never a silent fail-open.
    paste_gate: focusgate.FocusGate | None = None
    if getattr(args, "paste_gate", "off") == "on":
        allow_apps = getattr(args, "paste_gate_allow", frozenset())
        paste_gate = focusgate.FocusGate(allow_apps=allow_apps)
        paste_gate_err = paste_gate.start()
        if paste_gate_err:
            sys.stderr.write(
                f"linux_voice_access.daemon: paste gate: on, listener down ({paste_gate_err}) — dictation will NOT paste until the gate reads a focused editable field\n"
            )
        else:
            sys.stderr.write(
                (
                    "linux_voice_access.daemon: paste gate: on — dictation pastes only into a focused editable text field"
                    + (
                        f" (paste_gate_allow: {', '.join(sorted(allow_apps))})"
                        if allow_apps
                        else ""
                    )
                )
                + "\n"
            )
    else:
        sys.stderr.write(
            (
                "linux_voice_access.daemon: paste gate: off — dictation pastes directly, the focus gate is never consulted (a paste aimed at an unwritable or unknown focus lands wherever the keys go — owner-accepted risk, 2026-12-12)"
            )
            + "\n"
        )

    # Confirmation lane: one gate for the whole daemon, armed by a
    # blocklisted element name, a map entry flagged `confirm = true`, or a
    # paste on an unknown caret. It draws through the overlay helper
    # process (`executors.get_overlay()`, started and restarted lazily) and
    # times the armed window itself, so a helper that dies mid-window costs
    # the arm, never an unshown action. `[exec] confirm = off` builds no
    # gate: the tier-2 names fire on first contact, and the never-permit
    # catalog still refuses.
    confirm_on, confirm_timeout_s = getattr(args, "confirm", (True, confirm.DEFAULT_TIMEOUT_S))
    executors.set_confirm_enabled(confirm_on)
    confirm_gate: confirm.ConfirmGate | None = None
    if confirm_on:

        def _show_confirm_panel(panel: dict[str, object]) -> bool:
            helper = executors.get_overlay()
            return helper.start() and helper.confirm(panel)

        def _hide_confirm_panel() -> bool:
            helper = executors.get_overlay()
            return helper.alive() and helper.confirm_off()

        def _emit_confirm_debug_event(outcome: str, arm: confirm.Arm, error: str | None) -> None:
            dbg.event(
                "confirm",
                outcome=outcome,
                kind=arm.kind,
                label=arm.label,
                app=arm.app or None,
                chars=arm.chars,
                error=error,
            )

        confirm_gate = confirm.ConfirmGate(
            show=_show_confirm_panel,
            hide=_hide_confirm_panel,
            timeout_s=confirm_timeout_s,
            alive=lambda: executors.get_overlay().alive(),
            event=_emit_confirm_debug_event,
            # no log=: the gate's own default is stderr print, the exact
            # sink used here
        )
        sys.stderr.write(
            f'linux_voice_access.daemon: confirm: on — a destructive action arms on screen for {confirm_timeout_s:g}s and fires only on "yes" or the shown phrase (no per-app opt-outs; the never-permit catalog stays refused)\n'
        )
    else:
        sys.stderr.write(
            (
                "linux_voice_access.daemon: confirm: OFF — a blocklisted element name and a confirm=true command fire on first contact (the never-permit catalog still refuses)"
            )
            + "\n"
        )

    # Mode-state toast: the router mode, the mic arm state, the startup card
    # and the microphone-failure lanes name themselves on screen through
    # the same overlay helper as the confirmation panel. The gate owns
    # every hold — the QML card only fades in — and its payloads are fixed
    # strings, so the card reports daemon state, never speech. A helper
    # that cannot draw costs the card, never the route.
    def _show_mode_toast_card(card: dict[str, object]) -> bool:
        helper = executors.get_overlay()
        return helper.start() and helper.show_toast(card)

    def _hide_mode_toast_card() -> bool:
        helper = executors.get_overlay()
        return helper.alive() and helper.hide_toast()

    def _mode_toast_log(message: str) -> None:
        sys.stderr.write((message) + "\n")

    # [overlay].command_toasts gates the command card kind only; every
    # state card shows regardless (decision-41).
    command_toasts = getattr(args, "command_toasts", DEFAULT_COMMAND_TOASTS)
    sys.stderr.write(
        f"linux_voice_access.daemon: overlay: command toasts: on — each fired command "
        f"names its canonical phrase top-center for {toast.COMMAND_HOLD_S:g} s\n"
        if command_toasts
        else (
            "linux_voice_access.daemon: overlay: command toasts: off — fired commands paint "
            "nothing on the overlay surface (the status bus still reports every segment)\n"
        )
    )
    mode_toast = toast.ModeToast(
        show=_show_mode_toast_card,
        hide=_hide_mode_toast_card,
        log=_mode_toast_log,
        command_toasts=command_toasts,
    )

    # Session-bus status API (decision-41): one snapshot, three signals,
    # every caption surface a thin subscriber. The publish points are the
    # set_state funnel, on_mode and on_segment below; the lane swallows
    # its own failures, so a dead bus costs the surfaces, never the route.
    status_svc = statusbus.Service()

    # A hint session is drawn against the window it walked. The identity
    # push landing in identity.push_identity IS the daemon's active-window-change
    # listener, so the hint dismiss rides on it: chips left over from a
    # window that lost focus would otherwise sit clickable-looking over the
    # new one. The exported dbus handlers resolve `process` through the
    # module, so wrapping the name here intercepts every push.
    _identity_push = identity.push_identity

    def _identity_push_dismisses_hints(raw: object) -> None:
        _identity_push(raw)
        executors.dismiss_hint_session("focus change")
        # The focus pick card numbers windows of the desktop it was drawn
        # on; a focus change can mean any of them moved desktops.
        executors.dismiss_focus_pick("focus change")

    identity.push_identity = _identity_push_dismisses_hints

    ident_svc = identity.Service(on_kwin_restart=on_kwin_restart)
    ident_err = ident_svc.start()
    if ident_err:
        sys.stderr.write(f"linux_voice_access.daemon: identity: {ident_err}\n")
        ident_svc = None
    ident_status = kwinscript.ensure_loaded()
    if ident_status.startswith("disabled"):
        sys.stderr.write(
            f"linux_voice_access.daemon: identity: {ident_status} — per-app keys unavailable, default chords until KWin is reachable\n"
        )
    else:
        # The load's push of the current window already primed the cache —
        # a daemon restart needs no separate refresh step.
        sys.stderr.write(f"linux_voice_access.daemon: identity: kwinscript {ident_status}\n")
    # Named activation: one stateless AtspiHub for the process, installed
    # as the singleton the `atspi` executor reads. Startup does two things:
    # write org.a11y.Status IsEnabled=true once (nothing else on this box
    # turns the accessibility trees on, and browsers must launch after it)
    # and report readiness once, so an unusable lane is one visible line
    # instead of a failure per utterance. Both go through the AT-SPI child
    # process (linux_voice_access/atspi_host.py), which owns pyatspi: libatspi
    # aborts, so it lives somewhere the daemon can lose and restart.
    # Constructing the hub imports no AT-SPI library and never raises.
    atspi_hub = atspi.AtspiHub(config_path=args.config, title_refresher=kwinscript.refresh_title)
    executors.set_hub(atspi_hub)
    # Stack gate: the hint overlay maps a Wayland layer-shell surface, so
    # on X11 `show numbers`/`show names` raise the not-available sentence
    # and `hide_numbers` stays a silent no-op. Same XDG_SESSION_TYPE read
    # as the clipboard decision above.
    executors.set_overlay_allowed((session_type or "").strip().lower() == "wayland")
    # The owner's app vocabulary: the config's [apps].aliases plus any
    # `open <words>` launch rows the map still carries. Both `open` and
    # `switch to` resolve an alias word through this table.
    executors.set_app_aliases(cmap.commands, getattr(args, "app_aliases", None))
    # Stack gate: KWin's "Window Restore" action is kwin_wayland-only, and
    # on X11 the live invokeShortcut is a silent exit-0 no-op. On X11 the
    # `restore` phrase must name the refusal, never fire a shortcut KWin
    # does not know.
    executors.set_wayland_only_allowed((session_type or "").strip().lower() == "wayland")
    try:
        atspi_hub.ensure_enabled()
    except Exception as e:  # the hub guards this itself; belt-and-braces
        sys.stderr.write(
            f"linux_voice_access.daemon: atspi: enablement raised ({e.__class__.__name__}: {e}) — named activation will report this per command\n"
        )
    atspi_ok, atspi_why = executors.available("atspi")
    sys.stderr.write(
        (
            "linux_voice_access.daemon: atspi: named activation ready (click / focus on / show numbers / show names / hide numbers)"
            if atspi_ok
            else f"linux_voice_access.daemon: atspi: unavailable — {atspi_why}"
        )
        + "\n"
    )
    dbg_cfg: dict[str, object] = {
        "engine": profile.engine,
        "threads": profile.threads,
        # A debug session is unreadable without knowing which
        # segmentation windows produced it; getattr keeps hand-built
        # Namespaces on the shipped defaults.
        "end_silence_short_s": getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
        "end_silence_long_s": getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
        "long_after_s": getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
        # preroll + confirmation floor shape every segment slice
        "preroll_s": getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        "min_speech_duration": getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
        # which rescue policy produced this capture
        "energy_rescue": getattr(args, "energy_rescue", True),
        "rescue_min_snr_db": getattr(args, "rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB),
    }
    stop = threading.Event()
    parts: _DaemonParts = {}  # tray/live cross-reference after construction

    # The one router-mode state, mutated only by the reserved switch
    # phrases in deliver; the live gate and the tray read it. Every daemon
    # start begins at "default".
    router_mode = RouterMode()

    # The one hotword routing state ([activation].hotword_enabled, VS-35):
    # with the lane on, the daemon starts ASLEEP — LiveSession carries the
    # live capture, HotwordGate carries the closed gate, and deliver() is
    # the routing gate only the wake phrases pass. Every door (key, tray,
    # D-Bus, spoken wake) drives the same LiveSession methods, so there is
    # one truth and never a second session.
    hotword = HotwordGate(getattr(args, "hotword_enabled", True))

    def set_router_mode(name: str) -> None:
        """Tray indication of the router mode. Mirrors set_state's
        degradation rule: a raising tray method is asked once; without a
        working tray the mode lives on stderr."""
        if parts.get("tray_mode_ok", True):
            tray = parts.get("tray")
            setter = getattr(tray, "set_router_mode", None)
            if setter is not None:
                try:
                    setter(name)
                    return
                except Exception as e:
                    parts["tray_mode_ok"] = False
                    sys.stderr.write(
                        f"linux_voice_access.daemon: tray set_router_mode({name!r}) failed ({e}) — router mode on stderr only\n"
                    )
        sys.stderr.write(f"linux_voice_access.daemon: router mode: {name}\n")

    def rearm_on_unlock() -> None:
        """The lock guard's confirmed locked→unlocked edge hands off to the
        live session's rearm intent. Late-bound through parts, so the
        poller never sees a half-built daemon. The stop event outranks the
        intent: a stop already in flight must not open a session the exit
        path will not tear down."""
        if stop.is_set():
            return
        sess = parts.get("live")
        if sess is not None:
            sess.rearm_after_unlock()

    def on_hotword(name: str) -> None:
        """The spoken wake/sleep phrases (VS-35), late-bound through parts
        like rearm_on_unlock: deliver recognized the reserved entry, and
        this door runs the SAME state machine a key press drives — wake is
        press's twin (gate open, or the full arm when none is), sleep
        closes the gate while capture stays live. With the lane off, the
        sleep phrase disarms to mic_off like any other disarm and the wake
        phrase arms like a key press does. The mic card rides the
        transition, never the arrival."""
        sess = parts.get("live")
        if sess is None:
            return
        was_listening = sess.is_open and not sess.asleep
        if name == "wake":
            if sess.wake() and not was_listening:
                mode_toast.show_mic_state(armed=True)
            return
        # "sleep"
        if hotword.enabled:
            sess.enter_asleep()
            if was_listening:
                mode_toast.show_mic_asleep()
        elif was_listening:
            sess.release()
            mode_toast.show_mic_state(armed=False)

    # Screen-lock guard: logind's LockedHint, polled on its own thread
    # (started below, once the pipeline is known to come up). Every press,
    # live frame and delivery route reads only the cached answer, so no
    # subprocess ever runs on the audio or injection path. No config key: a
    # locked screen never takes input. on_unlock is the auto-resume edge.
    lock = LockGate(on_unlock=rearm_on_unlock)

    def on_mode(name: str) -> None:
        """One router-mode switch, three surfaces: the tray indication,
        the toast card and the status bus. The startup call below does NOT
        come through here — GetStatus answers with the mode a late surface
        joined at, and the ready card is never swallowed by the mode-holder
        wiring."""
        set_router_mode(name)
        mode_toast.show_mode_switch(name)
        status_svc.mode_changed(name)

    def on_segment(text: str, kind: str, confirmed: bool) -> None:
        """One finished segment, both consumers (decision-41): the status
        bus publishes the outcome, and the toast lane shows commands only
        when [overlay].command_toasts is on — a dictation segment never
        paints. A segment the confirmation lane fired on `yes` skips the
        toast: its dialog already named it. Neither call raises and neither
        logs the text."""
        status_svc.segment_shown(text, kind)
        if not confirmed:
            mode_toast.show_segment(text, kind)

    deliver = make_deliver(
        cmap,
        restore_ms,
        paste_keys,
        paste_keys_by_class,
        dbg,
        lock_gate=lock,
        backend=backend,
        keyboard=keyboard,
        clipboard=clipboard,
        paste_gate=paste_gate,
        confirm_gate=confirm_gate,
        router_mode=router_mode,
        on_mode=on_mode,
        on_segment=on_segment,
        hotword=hotword,
        on_hotword=on_hotword,
    )

    try:  # warm now, not on the first utterance
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        sys.stderr.write(
            f"linux_voice_access.daemon: cannot start engine {profile.engine!r}: {e}\n"
        )
        sys.stderr.write(
            (
                "linux_voice_access.daemon: models root = models_dir in linux-voice-access.toml"
                " (default <repo>/models); stage weights with scripts/fetch_models.sh"
            )
            + "\n"
        )
        return 1
    sys.stderr.write(
        f"linux_voice_access.daemon: engine {eng.name} warm, rss={rss_mib():.0f} MiB, {profile.threads} threads\n"
    )

    # vad.py loads the silero model in the constructor (lazy sherpa
    # import), so the streaming segmenter must be built here, before any
    # press. The getattrs keep hand-built Namespaces (probes, tools) on the
    # shipped defaults.
    try:
        stream_vad = StreamVad(
            threshold=getattr(args, "vad_threshold", DEFAULT_VAD_THRESHOLD),
            min_speech_duration=getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
            end_silence_short_s=getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
            end_silence_long_s=getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
            long_after_s=getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
            preroll_s=getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        )
    except (RuntimeError, ValueError, ImportError) as e:
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        sys.stderr.write(
            (
                "linux_voice_access.daemon: the VAD needs the sherpa-onnx package and the silero model in the interpreter above — re-run scripts/setup_env.sh and scripts/fetch_models.sh"
            )
            + "\n"
        )
        return 1

    can_paste, why = paste_available(clipboard)  # the ONE startup decision
    if not can_paste:
        sys.stderr.write(
            f"linux_voice_access.daemon: cannot paste ({why}) — transcripts will print to stdout instead of landing in the focused app\n"
        )

    lock.start()  # start the poller only once the pieces that can deliver
    # exist, so no early return above leaves a thread behind
    for sig in (signal.SIGINT, signal.SIGTERM):  # main thread, before the threads start
        signal.signal(sig, lambda *_: stop.set())

    def set_state(state: str) -> None:
        """Honest capture state (safety invariant): tray when it works,
        stderr otherwise. A tray that throws once stops being asked again —
        only for state updates: its kill button stays wired. The honest
        tray write lands first; the status bus publishes the transition
        after it (decision-41). The bus lane swallows its own failures,
        so it can cost neither the tray nor the route."""
        delivered = False
        if parts.get("tray_state_ok", True):
            tray = parts.get("tray")
            if tray is not None:
                try:
                    tray.set_state(state)
                    delivered = True
                except Exception as e:
                    parts["tray_state_ok"] = False
                    sys.stderr.write(
                        f"linux_voice_access.daemon: tray set_state({state!r}) failed ({e}) — using stderr for capture state\n"
                    )
        if not delivered:
            sys.stderr.write(f"state: {state}\n")
        status_svc.capture_state_changed(state)

    def on_kill() -> None:
        """The tray kill switch. Runs on the tray thread: mute first, then
        stop listening, then wake the main loop — nothing here touches X or
        ASR."""
        mute_capture()
        parts["killed"] = True  # also refuses a capture already being started
        if confirm_gate is not None:
            # The kill switch outranks a live arm: nothing fires after the
            # owner muted the mic, and the panel comes down with it.
            confirm_gate.cancel("kill switch")
        sys.stderr.write(
            f"linux_voice_access.daemon: KILLED — capture muted; unmute with `wpctl set-mute {DEFAULT_AUDIO_SOURCE} 0`\n"
        )
        stop.set()

    # The tray starts here, where the press()/release() closures exist:
    # its toggle menu item is fed the same wrapper the D-Bus door gets.
    #
    # Live dictation state machine: one object for the process, driven by
    # the toggle brain below. The StreamVad built at startup is shared
    # (warm detector, reset() per press); a raising paste in degraded mode
    # routes the worker to the emit sink.
    def paste_refused(text: str) -> None:
        raise RuntimeError(why)

    paste_transcript = deliver if can_paste else paste_refused

    # The vosk command gate is armed only when the map has commands;
    # cmap.match stays the confirmation predicate on the matched phrase.
    gate = None
    gate_match = None
    if cmap.commands:
        gate = make_command_gate(profile, cmap)
        if gate is not None:
            gate_match = make_gate_match(cmap, router_mode)
    live = LiveSession(
        set_state=set_state,
        engine=eng,
        paste=paste_transcript,
        emit=emit_transcript,
        vad_threshold=getattr(args, "vad_threshold", DEFAULT_VAD_THRESHOLD),
        end_silence_short_s=getattr(args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
        end_silence_long_s=getattr(args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
        long_after_s=getattr(args, "long_after_s", DEFAULT_LONG_AFTER_S),
        preroll_s=getattr(args, "preroll_s", DEFAULT_PREROLL_S),
        min_speech_duration=getattr(args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
        denoise=getattr(args, "denoise_enabled", False),
        agc_target_dbfs=getattr(args, "denoise_agc_dbfs", DEFAULT_AGC_TARGET_DBFS),
        gate=gate,
        gate_match=gate_match,
        # Rescue arms with the gate (it decodes through it);
        # getattr defaults keep hand-built Namespaces on the
        # shipped config.
        energy_rescue=getattr(args, "energy_rescue", True),
        rescue_min_snr_db=getattr(args, "rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB),
        rescue_offer_delay_s=getattr(args, "rescue_offer_delay_s", DEFAULT_RESCUE_OFFER_DELAY_S),
        # The same gate object deliver() has: press, the
        # live frame loop and the rescue lane all read one
        # cached screen-lock state.
        lock_gate=lock,
        # The same gate object deliver() has: the doors, the worker's
        # state publication and the routing refusal read one gate.
        hotword=hotword,
        # The microphone-failure lanes echo onto the toast
        # surface too; the log lines stay where they were.
        mic_failure=mode_toast.show_mic_failure,
        stream_vad=lambda: stream_vad,
        dbg=dbg,
        engine_snapshot=dbg_cfg,
    )
    parts["live"] = live  # auto-resume late-binding: a rearm edge before
    # this line reads None and stays silent

    # The ASLEEP start (VS-35): with the lane on, capture, VAD and the
    # command gate come up now, the routing gate closed, so the only thing
    # that can arm delivery is a wake phrase or the key. A refusal (locked
    # screen, dead mic) already printed its own named line; the toggle key
    # stays fully working either way.
    if hotword.enabled and live.press_asleep():
        sys.stderr.write(
            "linux_voice_access.daemon: hotword: asleep — capture live, only "
            '"voice access activate" gets through; say "voice access deactivate" '
            "or press the key to stop listening; "
            "[activation].hotword_enabled = false turns the lane off\n"
        )

    def press() -> bool:
        """Returns whether a session is open afterwards, so a refused
        press reports the refusal. While asleep this IS the wake: the
        gate opens on the live session, no second one."""
        if parts.get("killed"):  # kill switch raced this press (or raced startup)
            sys.stderr.write(
                ("linux_voice_access.daemon: capture refused — kill switch is active") + "\n"
            )
            return False
        # The mic cards ride LISTENING transitions (VS-35): waking from
        # asleep shows "Listening" like arming does, and a no-op shows
        # nothing.
        was_listening = live.is_open and not live.asleep
        opened = live.press()
        now_listening = live.is_open and not live.asleep
        if now_listening and not was_listening:
            mode_toast.show_mic_state(armed=True)
        return opened

    def release() -> None:
        was_listening = live.is_open and not live.asleep
        live.release()
        if was_listening and not (live.is_open and not live.asleep):
            # Asleep keeps the mic live, so it gets its own card — the
            # muted "Microphone off" card would claim a stopped mic.
            if live.asleep:
                mode_toast.show_mic_asleep()
            else:
                mode_toast.show_mic_state(armed=False)

    # The one toggle brain, fed to every door. The decision reads reality
    # (session_open), never a per-door bit, so a menu click after a
    # shortcut press — or the reverse — arms/disarms honestly in both
    # directions. It closes over the press/release closures, which is
    # also where the tray starts.
    def session_open() -> bool:
        # "listening", not "a recorder runs" (VS-35): while the daemon is
        # asleep the next toggle must WAKE (press), not disarm (release).
        return live.is_open and not live.asleep

    toggle = activation.make_toggle(press, release, session_open)
    tray = _start_tray(TRAY_NAME, on_kill, toggle)
    parts["tray"] = tray
    set_router_mode(router_mode.value)  # tray shows the mode from its first paint

    # The startup card, once the mode is resolved and every trigger door
    # can reach the press/release closures the card reports. Its show call
    # starts the overlay helper lazily, and `muted` follows whether the
    # mic really runs at startup — with the hotword lane on, the daemon is
    # asleep (not listening) but NOT muted (VS-35).
    mode_toast.show_ready(armed=live.is_open)

    # Bound activation: org.linuxvoiceaccess.Activation.Toggle on the session
    # bus. It must come after the press/release closures exist because they
    # ARE the handler — so the lock-guard refusal, tray state and
    # press debug events apply by construction. A Toggle lands on the
    # service loop thread; press() tolerates foreign-thread callers.
    # Nothing here is startup-fatal: one visible line, and the tray
    # toggle still works. It serves the same toggle the tray
    # menu click runs.
    act_svc = activation.Service(on_toggle=toggle)
    act_err = act_svc.start()
    if act_err:
        sys.stderr.write(f"linux_voice_access.daemon: activation: {act_err}\n")
        act_svc = None
    else:
        sys.stderr.write(
            f"linux_voice_access.daemon: activation: Toggle ready — `{activation.QDBUS_COMMAND}` (Fedora binary qdbus-qt6) or `python -m linux_voice_access.daemon toggle` arms or disarms\n"
        )
    # The status bus starts last, like the activation door: the publish
    # points above already close over status_svc, and nothing here is
    # startup-fatal — one visible line and capture runs without caption
    # subscribers. The service logs its own registration line on success.
    status_err = status_svc.start()
    if status_err:
        sys.stderr.write(f"linux_voice_access.daemon: status: {status_err}\n")
    sys.stderr.write(
        "linux_voice_access.daemon: the desktop shortcut or the tray arms live dictation — "
        "each utterance pastes when you stop speaking, toggle again to end; "
        "tray kill switch mutes the mic; Ctrl-C quits\n"
    )
    if parts.get("killed"):  # the kill button beat the doors to it
        stop.set()

    try:
        while not stop.wait(0.2):
            pass
    finally:  # graceful in every exit path: no orphaned recorder or icon
        live.teardown()  # open session at exit/kill: mic off, threads joined,
        # queued audio and pastes discarded
        if tray is not None:
            tray.stop()
        lock.stop()  # the lock poller is a resident piece like the rest
        if ident_svc is not None:  # the bus name goes back cleanly, so the
            ident_svc.stop()  # next daemon instance can own it
        if paste_gate is not None:  # the a11y-bus listener thread
            paste_gate.stop()
        if act_svc is not None:  # same for the activation name
            act_svc.stop()
        status_svc.stop()  # the status name goes back too (idempotent)
        if keyboard is not None:  # the uinput device goes with the daemon
            keyboard.close()
        eng = None  # last reference; the process exits next and frees the model
        sys.stderr.write(("linux_voice_access.daemon: stopped") + "\n")
        dbg.stop_run_log()  # last: the line above belongs in the log too
    return 0


def kwinscript_cli(command: str) -> int:
    """Human-facing output for the install-kwin-script /
    uninstall-kwin-script subcommands. install = the same manual
    ensure_loaded the daemon runs at startup; uninstall = unloadScript
    only, because linux-voice-access installs nothing on disk. Exit 0 on
    loaded/unloaded, 1 when disabled."""
    if command == "install-kwin-script":
        status = kwinscript.ensure_loaded()
        print(  # noqa: T201 - subcommand answer is the CLI product output
            f"linux_voice_access.daemon: kwinscript {status} — loaded from "
            f"{kwinscript.ASSETS_DIR / 'main.js'}; nothing is installed "
            "on disk"
        )
    else:
        status = kwinscript.uninstall()
        print(f"linux_voice_access.daemon: kwinscript {status}")  # noqa: T201 - subcommand answer
    return 1 if status.startswith("disabled") else 0


def identity_probe_cli() -> int:
    """identity-probe: prove the KWin push path end to end from a
    terminal — which app KWin currently reports, and that a loaded
    script's push reaches org.linuxvoiceaccess.Identity. The probe must own the
    name (a push with no owner lands nowhere), so a name conflict with a
    running daemon exits 2 with the reason. An empty id part in the
    payload is a real answer: no active window."""
    got = threading.Event()

    def on_probe(payload) -> None:  # loop thread; Event.set is thread-safe
        got.set()

    identity.clear_probe()
    svc = identity.Service(on_probe=on_probe)
    err = svc.start()
    if err:
        sys.stderr.write(f"linux_voice_access.daemon: identity-probe: {err}\n")
        if "already owned" in err:
            sys.stderr.write(
                (
                    "linux_voice_access.daemon: identity-probe: a linux-voice-access daemon is running — identity-probe needs the bus name; stop the daemon or probe from its logs"
                )
                + "\n"
            )
        return 2
    status = kwinscript.refresh_push(probe=True)
    svc.stop()
    if status.startswith("disabled"):
        sys.stderr.write(f"linux_voice_access.daemon: identity-probe: {status}\n")
        return 1
    if not got.wait(1.0):
        sys.stderr.write(
            (
                "linux_voice_access.daemon: identity-probe: no push received (script load/run failed or KWin absent)"
            )
            + "\n"
        )
        return 1
    payload = identity.probe_result() or ""
    uuid, _, ident = payload.partition("\t")
    if not ident:
        sys.stderr.write(("linux_voice_access.daemon: probe: no active window") + "\n")
    else:
        sys.stderr.write(f"linux_voice_access.daemon: probe: uuid={uuid} identity={ident}\n")
    return 0


def toggle_cli() -> int:
    """toggle: one org.linuxvoiceaccess.Activation.Toggle() round trip against the
    running daemon, printed — the KDE global shortcut's CLI twin. Exit 0
    when the daemon answered (armed, disarmed and a screen-lock refusal
    are all real answers), 2 with one visible line when nothing answers.
    This path never loads a model."""
    code, line = activation.client_toggle()
    if code == 0:
        print(f"toggle: {line}")  # noqa: T201 - client answer on stdout (scriptable)
    else:
        sys.stderr.write(f"linux_voice_access.daemon: toggle: {line}\n")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m linux_voice_access.daemon",
        description="linux-voice-access daemon: shortcut- or tray-toggled capture -> VAD "
        "-> ASR -> paste into the focused app, with a tray "
        "indicator and kill switch. Each utterance is pasted "
        "the moment you stop speaking.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="profile TOML (default: $LINUX_VOICE_ACCESS_CONFIG, else repo linux-voice-access.toml, else built-in)",
    )
    parser.add_argument(
        "--engine", choices=sorted(ENGINES), help="engine override (default: profile engine)"
    )
    parser.add_argument(
        "--restore-ms",
        type=int,
        metavar="MS",
        help=f"clipboard restore delay after the paste chord "
        f"(default: [exec].restore_ms, else {RESTORE_MS})",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="debug capture (HS-76.8): every session writes full "
        "session audio + a timestamped event log under "
        "debug-captures/ until deleted by hand "
        "(default: [debug].enabled, root overridable via "
        "LINUX_VOICE_ACCESS_DEBUG_DIR)",
    )
    # Identity-script maintenance: the daemon loads the linux-voice-access-identity
    # KWin script fresh from the repo at every startup and installs nothing
    # on disk, so install-kwin-script is a manual re-load,
    # uninstall-kwin-script an unload, and identity-probe the end-to-end
    # check of the push path.
    sub = parser.add_subparsers(dest="command")
    sub.add_parser(
        "install-kwin-script",
        help="load the linux-voice-access-identity KWin script from the "
        "repo into the running KWin (the daemon runs this "
        "itself at startup; nothing is installed on disk)",
    )
    sub.add_parser(
        "uninstall-kwin-script",
        help="unload the linux-voice-access-identity KWin script from the "
        "running KWin (linux-voice-access installs nothing on disk)",
    )
    sub.add_parser(
        "identity-probe",
        help="one-shot identity check: inject a push of the "
        "current window through the loaded script and print "
        "what KWin reports (needs the bus name: stop the "
        "daemon first)",
    )
    # Bound activation: the client half of org.linuxvoiceaccess.Activation. The
    # KDE global shortcut stores the raw qdbus line; this subcommand is the
    # same call with a human line, for scripts and the test suite.
    sub.add_parser(
        "toggle",
        help="ask the running daemon to arm/disarm: one "
        "org.linuxvoiceaccess.Activation.Toggle() call, prints "
        "'toggle: armed' / 'toggle: disarmed' / "
        "'toggle: refused: screen locked' (exit 2 with a "
        "visible line when no daemon answers)",
    )
    args = parser.parse_args(argv)

    if args.command in ("install-kwin-script", "uninstall-kwin-script"):
        return kwinscript_cli(args.command)
    if args.command == "identity-probe":
        return identity_probe_cli()
    if args.command == "toggle":
        return toggle_cli()

    try:
        args.vad_threshold = segmentation_vad_threshold(args.config)
        args.preroll_s = segmentation_preroll_s(args.config)
        args.min_speech_duration = segmentation_min_speech_duration(args.config)
        (
            args.end_silence_short_s,
            args.end_silence_long_s,
            args.long_after_s,
        ) = segmentation_windows_config(args.config)
        args.denoise_enabled, args.denoise_agc_dbfs = denoise_config(args.config)
        args.energy_rescue, args.rescue_min_snr_db, args.rescue_offer_delay_s = (
            commands_rescue_config(args.config)
        )
        args.paste_keys, args.paste_keys_by_class = exec_paste_keys(args.config)
        args.paste_gate = exec_paste_gate(args.config)
        args.paste_gate_allow = exec_paste_gate_allow(args.config)
        args.app_aliases = app_aliases_table(args.config)
        args.confirm = exec_confirm(args.config)
        args.delivery_backend = delivery_backend(args.config)
        args.command_toasts = overlay_command_toasts(args.config)
        args.hotword_enabled = activation_hotword_config(args.config)
        atspi.atspi_config(args.config)  # validate [atspi] — the hub reads
        # the same table at startup; a typo'd blocklist entry exits 2 here,
        # never silently stops blocking mid-session.
        args.command_map = load_map(exec_command_map_path(args.config))
        dbg_on, args.debug_chunk_s = debug_config(args.config)
        args.debug = args.debug or dbg_on
    except (ValueError, FileNotFoundError) as e:
        # a [segmentation]/[exec] typo, a map failing schema/audit, or the
        # config
        # file itself: an explicit/$LINUX_VOICE_ACCESS_CONFIG path that does not
        # exist fails in the first reader now (config.load_table rule)
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        return 2
    try:
        return run(args)
    except FileNotFoundError as e:  # run()'s own load_profile + late reads
        sys.stderr.write(f"linux_voice_access.daemon: {e}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
