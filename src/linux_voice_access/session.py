"""session.py — one live capture session: the open mic of a press-to-release sweep.

The session owns the recorder stream, the streaming VAD, the optional denoise
stage, the raw ring the gate slices, rescue state, the shared mic-frame stream
its consumers subscribe to, the ASR workers' subscription, and its debug
record; audio and transcripts through it never persist.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import reactivex as rx
from reactivex import Observable, operators as op
from reactivex.abc import DisposableBase
from reactivex.disposable import CompositeDisposable, Disposable
from reactivex.internal.exceptions import DisposedException
from reactivex.observable.connectableobservable import ConnectableObservable
from reactivex.scheduler import EventLoopScheduler
from reactivex.subject import Subject

from . import decide, events
from .capture import Recorder
from .commandgate import UNK, CommandGate
from .config import (
    DEFAULT_END_SILENCE_LONG_S,
    DEFAULT_END_SILENCE_SHORT_S,
    DEFAULT_LONG_AFTER_S,
    DEFAULT_MIN_SPEECH_DURATION,
    DEFAULT_PREROLL_S,
    DEFAULT_VAD_THRESHOLD,
)
from .debuglog import DebugLog
from .denoise import DenoiseStage
from .grammar import normalize
from .lane import call_lane
from .lockgate import LockGate, delivery_allowed
from .rawring import RawRing
from .rescue import EnergyRescuer, RescueCandidate
from .stt.engines import SAMPLE_RATE, encode_float_to_pcm_int16
from .text import focused_window_class
from .vad import PAD_S, SegmentBounds, StreamVad

# One segment on its way to the ASR workers: (segment floats, context slice
# for the gate or None, rescue candidate or None, raw detector bounds or None).
_SegmentPayload = tuple[list[float], bytes | None, RescueCandidate | None, tuple[int, int] | None]
# Dead-input guard: a session of at least DEAD_INPUT_MIN_S seconds whose every
# frame peaks at or below DEAD_INPUT_PEAK_S16 logs one line: muted and mis-routed
# sources stream 0-1 LSB; the quietest live mic's noise floor measures in the dozens.
DEAD_INPUT_PEAK_S16 = 4
DEAD_INPUT_MIN_S = 1.0
# AGC target of the denoise stage, in dBFS. Clamped -24..-6: quieter than
# -24 boosts a silent mic, louder than -6 pushes speech into the limiter.
DEFAULT_AGC_TARGET_DBFS = -14.0
# Rescue burst threshold, dB above the p20 noise floor. The missed short
# words measured 12-18 dB over the floor; the 4..16 clamp bounds room
# transients (4) and uncaught words (16).
DEFAULT_RESCUE_MIN_SNR_DB = 8.0
# Minimum hold before a closed rescue candidate is offered, in seconds of
# captured audio. The rescuer closes candidates 250 ms before the VAD starts
# its end-silence window, so an immediate offer always wins the suppression
# race. A burst inside an open VAD utterance is never offered: the offer
# veto holds it until the covering emission suppresses it on the overlap
# ring. Clamped 0..2 s; above 2 s the hold eats the 0.3-0.8 s
# command bursts rescue exists to catch.
DEFAULT_RESCUE_OFFER_DELAY_S = 0.5


def _live_lane(name: str) -> EventLoopScheduler:
    """One named lane thread for one session, retired with it. The frame
    plane's source blocks inside capture.next_frame, so it keeps a lane of
    its own rather than queueing behind another session's mic, and every
    handle the plane reads is touched on its lane only."""

    def spawn(loop: Callable[[], None]) -> threading.Thread:
        def run() -> None:
            # A delivery still being drained when the lane is disposed raises
            # out of the loop. That is the teardown finishing, so the thread
            # ends quietly instead of reporting a crash; a handler that raises
            # is something else and still reaches the excepthook.
            with contextlib.suppress(DisposedException):
                loop()

        return threading.Thread(target=run, name=name, daemon=True)

    return EventLoopScheduler(thread_factory=spawn)


def _lane_finished(lane: EventLoopScheduler, timeout_s: float) -> bool:
    """Whether the lane thread has run everything already scheduled on it.
    A blocking source on the lane ends the same way — its action returns when
    the stream does — so a lane that answers has finished the frame it was
    inside. False means the lane is still inside a blocked read."""
    try:
        call_lane(lane, lambda: None, timeout_s)
    except TimeoutError:
        return False
    return True


@dataclass
class _Plane:
    """The session's stream graph: the shared mic-frame stream every consumer
    subscribes to, the two lanes it runs on, and the subscriptions that hold
    the fan-out open. Disposing it is the whole teardown of the plumbing."""

    frames: ConnectableObservable[bytes]
    frames_lane: EventLoopScheduler
    worker_lane: EventLoopScheduler
    subscriptions: CompositeDisposable = field(default_factory=CompositeDisposable)


@dataclass(frozen=True)
class _Found:
    """One segment the streaming detector closed on a frame: its samples and
    the detector's bounds for it."""

    samples: list[float]
    bounds: SegmentBounds | None


@dataclass(frozen=True)
class _FrameTally:
    """The mic-frame fold for a whole session: how much audio arrived and how
    loud the loudest sample of any frame was. The end-of-capture verdicts are
    published from the final value, so the session holds none of it."""

    frames: int = 0
    samples: int = 0
    peak: int = 0

    def with_frame(self, frame: bytes) -> _FrameTally:
        """The tally after one more RAW mic frame. A frame over the
        dead-input threshold settles the verdict, so the sample scan stops
        there and one cheap comparison carries every later frame."""
        peak = self.peak
        if peak <= DEAD_INPUT_PEAK_S16:
            peak = max(
                peak,
                int(np.abs(np.frombuffer(frame, np.int16).astype(np.int32)).max(initial=0)),
            )
        return _FrameTally(self.frames + 1, self.samples + len(frame) // 2, peak)


@dataclass(frozen=True)
class _RescueHold:
    """The energy-rescue fold: the closed candidate being held out of the
    offer race, and what the frame just now settled about it. The offer-delay
    hold is measured in real captured audio, so the frame is the only clock;
    the offer itself travels downstream instead of being fired inside the
    fold."""

    pending: RescueCandidate | None = None
    samples: int = 0
    speech_mode: bool = False
    vetoed: bool = False
    replaced: bool = False
    offered: RescueCandidate | None = None
    offer_samples: int = 0
    offer_speech_mode: bool = False
    offer_vetoed: bool = False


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
    except (OSError, subprocess.TimeoutExpired):
        return ""


class LiveSession:
    DRAIN_TIMEOUT_S = 20.0  # release() waits this long for the segment
    # stream to drain, so pastes finish before the
    # tray flips idle and the toggle door never wedges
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

    # How long release()/teardown() wait for the frame lane to finish the
    # frames it was inside before this thread touches the detector or the
    # raw ring: the recorder's own stop() is what ends the read, and a SIGINT
    # that pw-record ignores turns into a kill inside that grace.
    FRAMES_SETTLE_TIMEOUT_S = 2.0

    def __init__(
        self,
        *,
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
        recorder: Callable[[], Recorder] | None = None,
        stream_vad: Callable[[], StreamVad] | None = None,
        log: Callable[[str], None] | None = None,
        dbg: DebugLog | None = None,
        engine_snapshot: dict[str, object] | None = None,
    ) -> None:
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
        self._dbg = dbg if dbg is not None else DebugLog(enabled=False)
        # The sink joins the bus in DebugLog.__init__ when it is enabled;
        # a disabled fallback sink never attaches, so a --debug-less run
        # keeps the bus inert.
        # The daemon's single LockGate, its poll thread already running;
        # None leaves the guard off. It answers press(), the rescue lane
        # and the guard events only — the mid-session lock is the bus's.
        self._lock_gate = lock_gate
        # A segment whose speech is at least this long (seconds) is
        # transcription-class and never touches the command gate.
        self._long_after_s = float(long_after_s)
        self._cfg_snapshot: dict[str, object] = dict(engine_snapshot or {})
        self._denoise = bool(denoise)
        self._agc_target_dbfs = float(agc_target_dbfs)
        self._segments: Subject[_SegmentPayload] = Subject()
        self._paste_fails = 0
        # the press()-built trio: set together in press(), cleared together
        # in release()/teardown()
        self._rec: Recorder | None = None
        self._vad: StreamVad | None = None
        self._stage: DenoiseStage | None = None  # None unless [denoise]
        # the session's stream graph: the mic-frame plane, the segment stream
        # and the two lanes they run on
        self._plane: _Plane | None = None
        self._segments_sub: DisposableBase | None = None
        self._released = False
        self._killed = False  # teardown set; the worker drops pastes after it
        # command gate session state: a gate engine that raises once stays
        # out of the way for the rest of the session (one log line, not one
        # per segment); the rolling raw copy the gate slices its context
        # from holds the last GATE_RAW_CAP_S of the stream. One RawRing per
        # session, built by press() before the frame plane is armed: the
        # frame lane is its sole writer while the plane runs, the session
        # lane may touch it only once that lane has verifiably finished the
        # scheduled frames (the flush slice), and release/teardown drop the
        # reference — a plane stuck in a blocked read keeps appending to the
        # ring its own session built, never into the next session's.
        self._gate_off = False
        self._raw_ring: RawRing | None = None
        # Rescue session state: the rescuer is built by _arm_frame_plane()
        # when both the flag and the gate are wired; _rescue_emitted is the
        # ring the double-fire suppression reads. Frame-lane-owned; cleared
        # with the audio when a session ends.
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
        """Whether a live session is open right now: the frame plane is
        subscribed. A mic that stopped on its own still counts until release()
        or teardown() closes the session."""
        return self._plane is not None

    def wait_frames_settled(self, timeout_s: float = FRAMES_SETTLE_TIMEOUT_S) -> bool:
        """Whether the frame lane has run everything scheduled on it.

        release() and teardown() wait here before reading a frame-owned
        handle; a caller that snapshots one (the raw ring, the VAD's frame
        count) waits here too, instead of reaching for a thread."""
        plane = self._plane
        return plane is None or _lane_finished(plane.frames_lane, timeout_s)

    def _workers_drained(self, timeout_s: float | None = None) -> bool:
        """Whether the worker lane has run everything the session put on it:
        the last segment, then the end of the stream that closes the
        workers' subscription."""
        plane = self._plane
        return plane is None or _lane_finished(
            plane.worker_lane, self.DRAIN_TIMEOUT_S if timeout_s is None else timeout_s
        )

    def _close_plane(self) -> None:
        """End the session's plumbing: every frame subscription goes, then
        the two lane threads retire. A plane still inside a blocked read
        keeps that read's handles — its own recorder, VAD and ring — to
        itself, and its lane thread ends when the read does."""
        plane = self._plane
        if plane is None:
            return
        plane.subscriptions.dispose()
        plane.frames_lane.dispose()
        plane.worker_lane.dispose()
        self._segments_sub = None
        self._plane = None

    def _publish_state(self, state: str) -> None:
        # The raw capture state: the red/blue "rec"/"think" claims say
        # delivery is live. While the routing gate is closed (asleep) the
        # surfaces overlay it from the activation stream — the mic IS
        # recording, but nothing gets through except the wake phrase.
        events.publish(events.MicArmStateChanged(state=state))

    def press(self) -> bool:
        """Start the recorder stream and a fresh streaming VAD, and arm the
        mic-frame plane and the ASR workers. A second press while live is a
        no-op — and wake is press's twin: with the routing gate closed the
        session is already live, so opening the gate is an activation
        transition, not a session change (run()'s doors publish it).

        Returns whether a session is open when this returns (True also for
        the already-live no-op). A guard-refused press opens nothing and
        arms nothing: the owner re-presses after the unlock. The session
        lane calls this inline; every other thread goes through the lane."""
        if self._plane is not None:
            return True
        if self._lock_gate is not None:
            # The cached poll answer plus one focused-window query — the
            # cheapest check before any hardware or model work.
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            # A refused press has no session dir, so its line lands in
            # orphan-events.jsonl.
            events.publish(
                events.GateDecision(
                    poll=self._lock_gate.is_locked(),
                    wm_class=app,
                    allowed=allowed,
                    reason=reason,
                )
            )
            # The press line is the door's proof of arrival, and it rides
            # the pump: a refused press — the case the orphan file exists
            # for — opens no session dir, so the line lands there with the
            # guard's own row. For a press that opens a session the pump
            # dispatch decides the file (orphan, if it beats the dir open;
            # otherwise the session's own events.jsonl) — the line is in
            # the capture either way, and no ordering wait buys an
            # observation this path makes.
            if not allowed:
                self._log(f"live capture refused — screen locked ({reason})")
                self._emit_locked_debug_event(
                    events.LockAction.REFUSE, reason, "press", wm_class=app
                )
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
            events.publish(events.MicFailure())
            self._publish_state("idle")
            return False
        self._rec, self._vad, self._stage = rec, vad, stage
        self._seg_n = self._done_n = 0
        self._in_speech = False  # the frame plane's VAD-edge mirror for the tray
        self._dbg.context = {}
        if self._dbg.enabled:
            self._sid = self._dbg.open_session("toggle", True, self._cfg_snapshot)
        self._released = False
        self._killed = False
        # A fresh segment stream per session: a late plane from a previous
        # session pushes into the stream ITS session built, never this one's.
        self._segments = Subject()
        ring = RawRing(bytearray(), int(self.GATE_RAW_CAP_S * SAMPLE_RATE), 0)
        self._raw_ring = ring  # the gate's audio copy: a fresh ring for
        # this session, subscribed as its own (a plane of the previous
        # session drains into the ring ITS session built, not this one)
        self._gate_off = False  # a fresh session gets a fresh gate chance
        # _arm_frame_plane builds the session's rescuer
        self._rescuer = None
        self._rescue_emitted.clear()
        self._rescue_delivered.clear()
        self._rescue_fired.clear()
        # The session's red lands before either lane runs: a consumer over a
        # VAD that claims onset on its first frame must never paint another
        # state ahead of the press that opened the session.
        self._publish_state("rec")
        self._plane = self._open_plane(rec)
        self._arm_segment_workers()
        self._arm_frame_plane(ring)
        return True

    def release(self) -> None:
        """The second press: stop the mic, flush the tail of a
        mid-sentence utterance into the segment stream, then let the ASR
        workers finish so every paste lands before the tray flips to idle.
        Bounded by DRAIN_TIMEOUT_S. Closing the routing gate instead of the
        session is the door's decision (an activation transition, not a
        session change); when this runs, it is the full close it always was.
        The session lane calls this inline; every other thread goes through
        the lane."""
        if self._released:  # a stop with no open session
            return
        self._released = True
        rec, vad = self._rec, self._vad
        self._rec, self._vad, self._stage = None, None, None
        if rec is not None and not getattr(rec, "stopped", True):
            # Stopping the recorder is what ends the stream: the blocked read
            # answers None, the frame plane completes on the frame lane, and
            # every consumer is told there is no next frame.
            rec.stop()
        # Wait before touching the vad: sherpa's detector is not thread-safe,
        # and the frame plane may still be inside feed() until its lane has
        # finished the frames it was given.
        frames_out = self.wait_frames_settled()
        tail: list[float] = []
        if vad is not None and frames_out:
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
                gctx = self._gate_slice(self._raw_ring, merged)
            self._segments.on_next(
                (tail, gctx, None, (merged.raw_start, merged.raw_end) if merged else None)
            )
        # Ending the stream is the workers' last delivery: they take
        # everything still queued, then their subscription completes.
        self._segments.on_completed()
        self._raw_ring = None  # the gate's rolling copy goes too (a plane
        # stuck in a blocked read appends only to the ring ITS session built)
        self._rescuer = None  # ... and so is every rescue candidate
        self._rescue_emitted.clear()
        # _rescue_delivered survives teardown on purpose: segments still on
        # the stream drain after this line, and the ledger must still cover
        # the word they share with a just-fired rescue. press() clears it
        # before the next session; it holds sample indices only, no audio.
        drained = self._workers_drained()
        if not drained:
            # Order is still FIFO — a later release or teardown finishes it.
            # Count only: the stream carries audio, never text.
            self._log(f"live drain timeout ({self.DRAIN_TIMEOUT_S:.0f} s)")
        if self._paste_fails:
            self._log(f"live session: {self._paste_fails} paste failure(s)")
        if vad is not None and frames_out:
            vad.close()  # the vad's copy of the raw audio is gone with it
        self._close_debug_session()
        self._publish_state("idle")
        self._close_plane()

    def teardown(self) -> None:
        """Kill switch / Ctrl+C mid-session: stop the mic now, end both
        streams, and let nothing paste after the kill — every segment still
        queued is dropped by the kill flag before it reaches a paste. The
        session lane calls this inline; the daemon's exit schedules it on the
        lane and waits."""
        rec, vad = self._rec, self._vad
        self._rec, self._vad, self._stage = None, None, None
        self._killed = True  # the workers drop even a finished transcript now
        if rec is not None and not getattr(rec, "stopped", True):
            try:
                rec.stop()
            except Exception as e:  # a wedged pw-record must not block shutdown
                self._log(f"live recorder stop failed: {e}")
        frames_out = self.wait_frames_settled()
        self._segments.on_completed()  # the workers' last payload is the last one
        self._workers_drained(timeout_s=2.0)
        self._raw_ring = None  # the gate's rolling copy goes too
        self._rescuer = None  # ... and the rescue ring (raw audio) with it
        self._rescue_emitted.clear()
        if vad is not None and frames_out:
            vad.close()  # only once the frame plane is out (same detector, not shared)
        # a killed session's files still close properly
        self._close_debug_session()
        self._close_plane()

    def _close_debug_session(self) -> None:

        # The close writer owns the ordering this needs: close_session
        # lets the pump finish the session's published rows (file or
        # memory sink records) before its session_close row lands.
        self._dbg.context = {}
        if self._dbg.enabled:
            self._dbg.close_session()
        self._sid = ""

    def _emit_locked_debug_event(
        self, action: events.LockAction, reason: str, route: str, wm_class: str | None = None
    ) -> None:
        events.publish(
            events.Locked(
                action=action,
                reason=reason,
                route=route,
                poll=self._lock_gate.is_locked() if self._lock_gate is not None else None,
                wm_class=wm_class,
            )
        )
        # The guard's own account: the pump dispatches publishes in order,
        # so this Locked row precedes every row the door's later publishes
        # produce — a refusal that never reached the file stays
        # distinguishable from the press never arriving, without a wait.

    def _gate_slice(self, ring: RawRing | None, bounds: SegmentBounds | None) -> bytes | None:
        # Returns None whenever a truthful slice cannot exist: no ring, no
        # bounds, a left edge before session sample 0, or an empty span. The
        # result is a copy: the reader keeps rolling the buffer while the
        # worker's gate call is in flight. Callers: the reader thread (its
        # own ring, per frame) and release()'s flush path, which reaches the
        # ring only after the reader thread is verifiably out.
        if ring is None or bounds is None:
            return None
        ctx = int(self.GATE_CTX_S * SAMPLE_RATE)
        if bounds.padded_start - ctx < 0:
            return None  # context would precede the session start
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
        events.publish(
            events.RescueBurst(
                sid=self._sid,
                start_sample=cand.start_sample,
                stop_sample=cand.stop_sample,
                held_s=round(held_samples / SAMPLE_RATE, 2),
                released_by="utterance" if vetoed else "floor",
            )
        )
        if speech_mode:
            burst_s = (cand.burst_end_sample - cand.burst_start_sample) / SAMPLE_RATE
            self._log(f"live rescue: dropped ({burst_s:.1f} s burst) — speech mode")
            events.publish(
                events.RescueSuppress(
                    sid=self._sid,
                    burst_start=cand.burst_start_sample,
                    burst_end=cand.burst_end_sample,
                    reason="speech_mode",
                )
            )
            return
        pre = int(self.RESCUE_SUPPRESS_PRE_S * SAMPLE_RATE)
        post = int(self.RESCUE_SUPPRESS_POST_S * SAMPLE_RATE)
        for raw_start, raw_end in self._rescue_emitted:
            if cand.burst_start_sample < raw_end + post and cand.burst_end_sample > raw_start - pre:
                events.publish(
                    events.RescueSuppress(
                        sid=self._sid,
                        burst_start=cand.burst_start_sample,
                        burst_end=cand.burst_end_sample,
                        reason="vad_overlap",
                    )
                )
                return
        self._segments.on_next((cand.samples, None, cand, None))

    def _bounds_overlap_delivered_rescue_audio(self, bounds: tuple[int, int]) -> bool:
        # Worker-lane read: the ledger append is ordered before the shared
        # segment reaches the workers.
        return any(bounds[0] < stop and bounds[1] > start for start, stop in self._rescue_delivered)

    def _bounds_contained_in_delivered_rescue_audio(self, bounds: tuple[int, int]) -> bool:

        for start, stop in self._rescue_delivered:
            if bounds[0] >= start and bounds[1] <= stop:
                return True
        return False

    def _open_plane(self, rec: Recorder) -> _Plane:
        """The session's stream graph: a named lane for the blocking mic read,
        a named lane for the ASR workers, and the one shared frame stream every
        consumer subscribes to (op.multicast(Subject()): one subscription to
        the mic feeds the whole fan-out, connected only once every consumer is
        attached)."""
        frames_lane = _live_lane("linux-voice-access-live-reader")
        worker_lane = _live_lane("linux-voice-access-live-worker")

        def pull(observer, _scheduler) -> DisposableBase:
            # The mic, pulled: one RAW frame per capture.next_frame() until
            # the recorder's stream ends (its None answer). The plane's
            # disposal sets the stop flag, so a disposed plane stops at the
            # frame boundary instead of pushing into a fan-out that is already
            # gone; a dead pipe ends the stream as an error. The read blocks,
            # so the subscription runs on the frame lane (op.subscribe_on) and
            # every consumer runs on that lane too.
            stopped = threading.Event()
            try:
                while not stopped.is_set():
                    frame = rec.next_frame()
                    if frame is None:
                        observer.on_completed()
                        break
                    observer.on_next(frame)
            except Exception as error:  # a dead pipe must not die silently
                observer.on_error(error)
            # Disposing the source stops the read: the disposable the docs'
            # Create operator hands back is the cancellation channel.
            return Disposable(stopped.set)

        return _Plane(
            frames=rx.create(pull).pipe(
                op.subscribe_on(frames_lane),
                op.catch(self._capture_stream_failed),
                op.multicast(Subject()),
            ),
            frames_lane=frames_lane,
            worker_lane=worker_lane,
        )

    def _arm_frame_plane(self, ring: RawRing) -> None:
        """Subscribe every consumer of the mic to the shared frame stream, in
        the order one frame's work runs: the WAV tee and the end-of-capture
        fold take the RAW frame, then the cleaned plane (one denoise pass per
        frame feeds both the ring and the VAD), then the rescue hold — so an
        emission that closed on this frame is already on the overlap ring when
        a held candidate is offered.

        Backpressure is the Subject's own: on_next hands each frame to every
        subscriber inline on the publishing thread, so a slow consumer slows
        the next mic read and nothing is ever dropped."""
        plane = self._plane
        vad, stage = self._vad, self._stage
        assert plane is not None and vad is not None  # press() built both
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

        def clean(frame: bytes) -> bytes:
            # From here on the session works on cleaned frames — same length,
            # sample-aligned, so all the bounds and slice math is untouched.
            if stage is None:
                return frame
            return stage.feed(np.frombuffer(frame, np.int16)).tobytes()

        frames = plane.frames
        subs = plane.subscriptions
        # The debug WAV tee: no-op unless the session dir exists; always the
        # RAW mic frame.
        subs.add(frames.subscribe(self._dbg.frame))
        # The dead-input guard and the frame count: one fold over the RAW
        # frames, before any cleaning could lower the evidence, published
        # whole when the stream ends (op.reduce: the final value of a finite
        # stream, on completion).
        subs.add(
            frames.pipe(
                op.reduce(_FrameTally.with_frame, _FrameTally()),
                op.do_action(on_next=self._report_eof),
            ).subscribe()
        )
        cleaned = frames.pipe(op.map(clean), op.share())
        if gate_wired:
            # Frames are 5120-byte s16le and the cap is an even sample count,
            # so every offset in the ring stays byte-aligned.
            subs.add(cleaned.subscribe(ring.append))
        subs.add(cleaned.subscribe(lambda frame: self._feed_vad_segments(vad, frame, gate_wired)))
        if rescuer is not None:
            # Energy rescue takes the same RAW tap as the tee: the denoise
            # stage attenuates short words, so the catcher must never see its
            # output. VAD/ASR stay cleaned.
            subs.add(
                frames.pipe(
                    op.scan(
                        lambda hold, frame: self._rescue_hold_step(hold, frame, rescuer, vad),
                        _RescueHold(),
                    ),
                    op.do_action(on_next=self._note_replaced_candidate),
                    op.filter(lambda hold: hold.offered is not None),
                ).subscribe(self._offer_from_hold)
            )
        # Everything that watches the mic is attached: only now does the
        # connection start the read, so the first frame cannot pass before a
        # consumer exists (the docs' Connectable Observable Operators: publish
        # to subscribers, connect when ready).
        connection = frames.connect()
        assert connection is not None  # connect() hands back its own disposable
        subs.add(connection)

    def _arm_segment_workers(self) -> None:
        """The ASR workers' input is one subscription on the segment stream,
        delivered on the worker lane: op.observe_on puts each delivery on that
        lane's work queue — unbounded, and nothing on it is ever dropped — so
        a blocking engine call never holds the frame lane and segments are
        still taken in emit order. The stream ending completes the
        subscription: nothing has to be delivered to close it."""
        plane = self._plane
        assert plane is not None
        self._segments_sub = self._segments.pipe(op.observe_on(plane.worker_lane)).subscribe(
            on_next=self._handle_segment
        )
        plane.subscriptions.add(self._segments_sub)

    def _capture_stream_failed(
        self, error: Exception, _source: Observable[bytes]
    ) -> Observable[bytes]:
        """A dead pipe, or a consumer that raised inside a frame: one log line
        and one MicFailure for the whole plane, then the stream ends by
        completion, so the end-of-capture verdicts are still published.
        A read the teardown closed out from under is self-inflicted: the
        kill already ended the session, and its card is "Microphone off",
        so the line is logged without the failure. A read the release
        closed out from under is the same self-inflicted race: the disarm
        was requested, not a microphone fault, and spending the toast
        throttle here would swallow the next real failure for
        FAILURE_THROTTLE_S."""
        self._log(f"live capture stream error: {error}")
        if not (self._killed or self._released):
            events.publish(events.MicFailure())
        return rx.empty()

    def _report_eof(self, tally: _FrameTally) -> None:
        """The session's verdict on the capture, read off the fold the frames
        left behind: zero frames is a recorder that died at startup, and a
        session of at least DEAD_INPUT_MIN_S whose loudest frame peaked at
        DEAD_INPUT_PEAK_S16 or below is a muted or mis-routed source —
        otherwise indistinguishable from "the owner said nothing"."""
        events.publish(
            events.RecorderEof(sid=self._sid, frames=tally.frames, zero_frames=tally.frames == 0)
        )
        if tally.frames == 0 and not (self._killed or self._released):
            # Counts only, no audio, no text. A kill or a release that
            # lands before the first read is not a recorder that died at
            # startup.
            self._log(
                "live capture: 0 audio frames — recorder exited before "
                "the first frame; check pw-record startup "
                "(`pw-record --rate=16000 --channels=1` on a file)"
            )
            events.publish(events.MicFailure())
        if (
            tally.peak <= DEAD_INPUT_PEAK_S16
            and tally.frames > 0
            and tally.samples >= DEAD_INPUT_MIN_S * SAMPLE_RATE
        ):
            # One line, counts and device only.
            device = read_default_capture_source_name()
            secs = round(tally.samples / SAMPLE_RATE, 1)
            self._log(
                f"live capture: DEAD INPUT — {tally.frames} frames over "
                f"{secs} s, peak {tally.peak}/32767: the source delivered "
                f"no audio at all"
                + (f" (device: {device})" if device else "")
                + "; check `wpctl status` and the tray mute state"
            )
            events.publish(events.MicFailure())
            events.publish(
                events.DeadInput(
                    sid=self._sid,
                    frames=tally.frames,
                    samples=tally.samples,
                    peak=tally.peak,
                    duration_s=secs,
                    device=device,
                )
            )

    def _feed_vad_segments(self, vad: StreamVad, frame: bytes, gate_wired: bool) -> None:
        """One cleaned frame through the streaming detector: the blue claim on
        the onset edge, then the segments it closed, each published and pushed
        onto the segment stream in the order the detector emitted them."""
        segs = vad.feed(frame)
        # The blue claim starts where speech STARTS, not where it ends: from
        # the frame the detector opens an utterance the panel says "I have
        # your voice" (a rescue burst always lives inside an open utterance).
        # The VAD is read only on the frame lane — its detector is not
        # thread-safe.
        in_utt = getattr(vad, "in_utterance", None)
        in_speech = in_utt() if in_utt is not None else bool(segs)
        if in_speech and not self._in_speech:
            self._in_speech = True
            if not self._killed:
                self._publish_state("think")
        elif not in_speech:
            self._in_speech = False
        bounds = getattr(vad, "bounds_out", ())
        founds = tuple(
            _Found(seg, bounds[segment_index] if segment_index < len(bounds) else None)
            for segment_index, seg in enumerate(segs)
        )
        # One frame's segments go out in the detector's order: publishing and
        # pushing run on the frame lane, inside the frame that closed them, so
        # no segment can overtake the frame that produced it.
        for found in founds:
            self._publish_found(found)
            self._segments.on_next(self._segment_payload(found, gate_wired))

    def _publish_found(self, found: _Found) -> None:
        """The segment's facts first, then the bounds the rescue double-fire
        suppression reads: a candidate held at this moment is suppressed by
        the ring rather than offered."""
        segment_id = f"g{self._seg_n}"
        self._seg_n += 1
        self._emit_segment(segment_id, found.samples, found.bounds)
        if self._rescuer is not None and found.bounds is not None:
            # raw_* and the rescuer's positions share one clock: the stage
            # preserves frame length
            self._rescue_emitted.append((found.bounds.raw_start, found.bounds.raw_end))

    def _segment_payload(self, found: _Found, gate_wired: bool) -> _SegmentPayload:
        # payload: (segment floats, context slice for the gate or None,
        # rescue candidate or None, raw detector bounds or None)
        bounds = found.bounds
        return (
            found.samples,
            self._gate_slice(self._raw_ring, bounds) if gate_wired else None,
            None,
            (bounds.raw_start, bounds.raw_end) if bounds is not None else None,
        )

    def _rescue_hold_step(
        self, hold: _RescueHold, frame: bytes, rescuer: EnergyRescuer, vad: StreamVad
    ) -> _RescueHold:
        # Offer-delay hold: keep one closed candidate until
        # rescue_offer_delay_s of real captured audio has gone by (so any
        # covering emission is already in the ring and _offer_rescue drops
        # it). A new close while one is held replaces it: the later burst is
        # the live one.
        # The offer veto: while the segmentation pipeline owns the live audio,
        # no rescue candidate may fire from it. A dynamic long-window sentence
        # does not emit until speech_end + ~1.5-2.5 s, past any fixed delay,
        # and once it does the overlap ring suppresses the held candidate. The
        # veto holds for the whole utterance, unconditional: dictation owns
        # its audio.
        cand = rescuer.feed(frame)
        pending, samples = hold.pending, hold.samples
        speech_mode, vetoed = hold.speech_mode, hold.vetoed
        replaced = False
        if cand is not None:
            replaced = pending is not None
            pending, samples = cand, 0
            # Freeze the latch the rescuer was in at close: the hold outlives
            # the quiet that unlatches it, so the close-time state travels
            # with the candidate.
            speech_mode = bool(rescuer.in_speech_mode)
            vetoed = False
            # The rescue_burst field list is fixed, so the close position
            # itself stays step-local — held_s spans [here, the offer].
        elif pending is not None:
            # Count only real audio: a zero-length frame must not advance
            # the hold.
            samples += len(frame) // 2
        if pending is None or samples < int(self._rescue_offer_delay_s * SAMPLE_RATE):
            return _RescueHold(pending, samples, speech_mode, vetoed, replaced)
        detector = getattr(vad, "in_utterance", None)
        if callable(detector) and detector():
            # Dictation still owns this audio: keep holding, and record the
            # veto so the offer says which condition released it.
            return _RescueHold(pending, samples, speech_mode, True, replaced)
        return _RescueHold(
            None,
            0,
            False,
            False,
            replaced,
            offered=pending,
            offer_samples=samples,
            offer_speech_mode=speech_mode,
            offer_vetoed=vetoed,
        )

    def _note_replaced_candidate(self, hold: _RescueHold) -> None:
        # The earlier burst is stale live audio: drop it (count only), hold
        # the new candidate.
        if hold.replaced:
            self._log("live rescue: pending candidate replaced")

    def _offer_from_hold(self, hold: _RescueHold) -> None:
        # The frame's emissions were ringed before this step ran, so an
        # emission that closed on any frame inside the hold suppresses the
        # candidate at offer time via the overlap ring.
        assert hold.offered is not None
        self._offer_rescue(
            hold.offered, hold.offer_speech_mode, hold.offer_samples, hold.offer_vetoed
        )

    def _emit_segment(
        self,
        segment_id: str,
        samples: list[float],
        bounds: SegmentBounds | None,
        why: str = "end_silence",
    ) -> None:

        if bounds is None:
            return
        events.publish(events.VadOnset(sid=self._sid, g=segment_id, sample=bounds.raw_start))
        events.publish(
            events.VadOffset(
                sid=self._sid, g=segment_id, sample=bounds.raw_end, emitted=True, why=why
            )
        )
        events.publish(
            events.SegmentEmit(
                sid=self._sid,
                g=segment_id,
                start_sample=bounds.padded_start,
                end_sample=bounds.padded_end,
                pad_applied=int(PAD_S * SAMPLE_RATE),
                # the capture dir only exists for an enabled sink
                file=(
                    self._dbg.segment_file(segment_id, encode_float_to_pcm_int16(samples))
                    if self._dbg.enabled
                    else ""
                ),
            )
        )

    def _handle_segment(self, payload: _SegmentPayload) -> None:
        # Only gate text the predicate matched is ever pasted; a gate engine
        # raise disables the gate for the rest of the session with one line.
        try:
            if self._killed:
                return  # teardown set the kill: nothing is delivered after it
            samples, gctx, cand, bounds = payload
            # Consumed in emit order: the same segment_id the frame plane
            # assigned for these samples.
            segment_id = f"g{self._done_n}"
            self._done_n += 1
            # Re-assert the blue claim: the frame plane already raised it at
            # speech onset (see _feed_vad_segments), but a queued segment can
            # also arrive after a missed edge, and delivery is in progress
            # either way. The finally is what makes the claim safe — every
            # per-segment exit (rescue, routed, engine miss, paste, raise)
            # puts a still-open live session back to red (or keeps blue when
            # the plane is already inside the next utterance), so blue can
            # never stick on the panel. Sessions that ended are idle's job
            # (release()'s own idle publish) or the kill path's exit.
            self._publish_state("think")
            try:
                if cand is not None:
                    # A rescue burst gets the gate decode only: every exit of
                    # _rescue_route is terminal for the candidate, the kill
                    # switch included.
                    self._rescue_route(segment_id, cand)
                    return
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
                        return  # nothing pastes after the kill
                    # segment_route: route "command" only comes back with the
                    # matched map phrase set.
                    assert decision.phrase is not None
                    # so deliver()'s route event carries this segment
                    self._dbg.context = {"sid": self._sid, "g": segment_id}
                    try:
                        self._paste(decision.phrase)  # exact command phrase
                    except (RuntimeError, OSError) as e:
                        self._paste_fails += 1
                        self._log(f"live paste failed: {e}")
                        self._dbg.context = {}
                        self._emit(decision.phrase)
                    return  # routed: never reaches the engine
                if decision.reason == "delivered":
                    self._log(
                        f"live segment {segment_id} skipped (audio already delivered as command)"
                    )
                    # "delivered" is only returned when overlap_delivered
                    # was computed, which requires bounds.
                    assert bounds is not None
                    events.publish(
                        events.SegmentSkip(
                            sid=self._sid,
                            g=segment_id,
                            reason="delivered",
                            start_sample=bounds[0],
                            end_sample=bounds[1],
                        )
                    )
                    return
                if decision.reason == "speech_mode":
                    # segment_route classifies speech mode from a non-None
                    # dur, which requires bounds.
                    assert dur is not None and bounds is not None
                    self._log(
                        f"live segment {segment_id} gate skipped "
                        f"(speech mode, {dur:.2f} s of speech)"
                    )
                    events.publish(
                        events.SegmentSkip(
                            sid=self._sid,
                            g=segment_id,
                            reason="speech_mode",
                            start_sample=bounds[0],
                            end_sample=bounds[1],
                        )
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
                events.publish(
                    events.Transcribe(
                        sid=self._sid,
                        g=segment_id,
                        ms=elapsed_ms,
                        chars=len(text),
                        text=text,
                    )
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
                    return  # the engine heard nothing in this segment
                if self._killed:
                    return  # kill switch: even a finished transcript is dropped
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
                    # Back to red only when the mic is NOT already inside the
                    # next utterance (the frame plane owns the _in_speech
                    # mirror; the workers never touch the VAD).
                    self._publish_state("think" if self._in_speech else "rec")
        except BaseException as e:
            # An uncaught raise ends the workers' subscription while the
            # session stays open — the event names the moment, the re-raise
            # hands the traceback to the lane thread, and the disposal keeps
            # a later segment from reaching a worker that is gone.
            events.publish(events.WorkerDied(sid=self._sid, error=repr(e)))
            if self._segments_sub is not None:
                self._segments_sub.dispose()
            raise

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
                self._emit_locked_debug_event(
                    events.LockAction.BLOCKED, reason, "rescue", wm_class=app
                )
                return False
        self._emit_rescue_decode_debug_event(segment_id, fired=True, phrase=gtxt)
        # The window this command consumed (burst plus its ±0.5 s context)
        # is now owned by the command lane: the VAD's segment for the same
        # word arrives next and gets skipped in _handle_segment
        # instead of pasting a second time.
        self._rescue_delivered.append((cand.start_sample, cand.stop_sample))
        self._rescue_fired.append((cand.start_sample, cand.stop_sample, gtxt))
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
        reason: str = "",
        phrase: str | None = None,
    ) -> None:

        events.publish(
            events.RescueDecode(
                sid=self._sid,
                g=segment_id,
                fired=fired,
                reason=reason,
                phrase=phrase,
            )
        )
