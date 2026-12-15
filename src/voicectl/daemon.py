"""daemon.py — the B2 daemon (HS-76.3, DESIGN.md §Process model): one resident
process that puts speech into the focused app.

    python -m voicectl.daemon                  # profile defaults (voice
                                               # detection: press once to arm,
                                               # press again to disarm)
    kill -TERM <pid>                           # or Ctrl-C: graceful shutdown

One process, threads only: a trigger owns the key — the pynput passive
listener (X11), or no listener at all when [ptt].source = "shortcut"
(VS-33, Wayland-ready) hands the key to a KDE global shortcut that calls
activation.py's org.voicectl.Activation.Toggle() on the session bus,
whose handler is these same press/release closures — so arm/disarm is
one code path whatever rings the bell. That service starts under both
sources (README: bound shortcut activation). The STT
engine is warm from startup (DESIGN §4: ~1 s cold load, so no per-utterance
subprocess tax), the tray shows the live capture state, and the kill switch is
the tray button — `wpctl` mutes the mic, one click away (safety invariants).

Per session, live mode ([ptt] live = true, the default, HS-76.5): one press
opens an unbounded capture stream (pw-record -> pipe, never a file) and the
streaming VAD closes each utterance after end_silence_s of trailing silence;
one worker thread transcribes and pastes every segment the moment it
completes — a whole multi-sentence dictation in a single toggle session, with
a keypress only at the start and the end. live = false keeps the original
path byte-identically: Recorder(tmpfs, 15 s cap) -> vad.trim ->
engine.transcribe -> deliver (HS-76.3 command router: an exact phrase in the
audited grammar/commands.toml fires its keys/kde/launch action; anything else
goes to text.paste_text — clipboard save/restore + the per-app paste chord).
The wav is unlinked as soon as the transcript exists: captured audio
and transcripts never persist — when pasting works, the text is not printed
anywhere (a systemd journal would keep it). If the paste path is unavailable
the daemon
says so once at startup and prints transcripts to stdout instead: degraded,
visible, not a crash. Same for a missing tray backend or listener (dev
containers, ssh): one clear stderr line each, no traceback.

Screen lock (VS-13) never sees an injection. lockgate.LockGate polls logind's
LockedHint once a second on its own thread, and every press, every live audio
frame and every delivery route reads only that cached answer (plus the focused
window's WM_CLASS): locked or unknown refuses the press, aborts a live session
like the kill switch does, and stops an utterance before any keystroke,
paste chord or clipboard write.

Auto-resume (VS-13 round three, owner ruling 2026-11-26): the armed
voice-detection session is the owner's resting state, so when this
guard ends it — or refuses its (re)start at press time — the DAEMON re-opens
it: the gate's poll thread reports the confirmed locked→unlocked transition to
LiveSession.rearm_after_unlock, which presses again through the normal path
and re-arms the key gate (Ptt.engage_session) so the next press is the normal
stop. A stop the owner made, or the kill switch, never rearms.

Shutdown (SIGINT or SIGTERM) stops the recorder, the listener (if the
source built one), the tray, the lock poller and the two session-bus
names (identity, activation).
Measured in-container: that cleanup runs to the end, and once the engine is
warm the process is still reported as killed by the signal (exit 130 / 143),
because the engine's native libraries re-arm the default disposition. Nothing
is left running, and systemd reads a SIGTERM stop as clean.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np  # frame bytes -> DenoiseStage int16 arrays; denoise.py
                    # (imported below) is a numpy module anyway

from . import executors
from . import (activation, atspi, confirm, decide, focusgate, identity,
               kwinscript, toast)
from .capture import Recorder, next_wav, tmpfs_dir
from .commandgate import UNK, CommandGate
# One search order, one table reader, and the shipped [ptt] defaults
# (VS-103); the [denoise]/[commands] clamp constants live below.
from .config import (REPO_ROOT, DEFAULT_DYNAMIC_END_SILENCE,
                     DEFAULT_END_SILENCE_LONG_S, DEFAULT_END_SILENCE_S,
                     DEFAULT_END_SILENCE_SHORT_S, DEFAULT_LONG_AFTER_S,
                     DEFAULT_MIN_SPEECH_DURATION, DEFAULT_PREROLL_S,
                     DEFAULT_VAD_THRESHOLD, load_table)
from .debuglog import DebugLog
from .denoise import DenoiseStage
from .grammar import Command, CommandMap, load_map, normalize
from .lockgate import LockGate, delivery_allowed
from .rawring import RawRing
from .rescue import EnergyRescuer, RescueCandidate
from .ptt import (Ptt, ptt_dynamic_config, ptt_end_silence_s, ptt_key,
                  ptt_live, ptt_min_speech_duration, ptt_mode, ptt_preroll_s,
                  ptt_vad_threshold)
from .stt.engines import (ENGINES, SAMPLE_RATE, get_engine, load_profile,
                          pcm_int16, pin_threads, rss_mib)
from .text import (PASTE_KEYS, PASTE_KEYS_BY_CLASS, RESTORE_MS,
                   available as paste_available, chord_for_app,
                   clipboard_tool,
                   focused_window_class,
                   overview_active, parse_chord, paste_text,
                   probe_status as text_probe_status, search_text, type_text)
from .uinput import VirtualKeyboard
from .vad import PAD_S, SegmentBounds, StreamVad, Vad

CAP_S = 15.0   # non-live: Recorder wall-clock cap, same budget as the VAD
               # segment length. Live (HS-76.5): session length is unbounded —
               # the same 15 s budget becomes the per-segment force-end
               # (StreamVad max_speech_duration), bounding ASR latency instead
               # of the mic.
TRAY_NAME = "voicectl"
# PipeWire/WirePlumber alias, not a fixed node id: the mute must follow the mic
# even after a device swap (host-profile.md §Audio).
DEFAULT_AUDIO_SOURCE = "@DEFAULT_AUDIO_SOURCE@"
# dead-input guard (VS-53, owner ruling 2026-11-28): a session whose every
# frame sits at or below this |sample| peak gets ONE log line — muted and
# mis-routed sources stream digital silence (0-1 LSB), while the quietest
# live mic's noise floor measures in the dozens. Judge only sessions that
# captured at least this much audio: a shorter arm proves nothing.
DEAD_INPUT_PEAK_S16 = 4
DEAD_INPUT_MIN_S = 1.0
# [denoise] table (HS-76.11): the AGC target of the cleanup stage, in dBFS.
# Default -14 (denoise.py's own default — the bench AGC target was -20 and
# the owner-approved production value is -14). Clamped -24..-6: quieter than
# -24 is a silent-mic boost, louder than -6 pushes speech into the limiter.
DEFAULT_AGC_TARGET_DBFS = -14.0
AGC_TARGET_RANGE = (-24.0, -6.0)
# [commands] energy rescue (HS-76.18): the floor-relative burst catcher in
# rescue.py, fed with the RAW pre-denoise frames (the denoise stage
# attenuates short words — HS-76.17 — so the catcher must not see its
# output). rescue_min_snr_db is the burst threshold above the p20 noise
# floor, in dB: the missed 'up' words measured 12-18 dB over the floor, and
# the clamp 4..16 bounds both failure shapes (4 catches room transients,
# 16 stops catching the words). Trial default: ON.
DEFAULT_RESCUE_MIN_SNR_DB = 8.0
RESCUE_MIN_SNR_RANGE = (4.0, 16.0)
# [commands].rescue_offer_delay_s (HS-76.19, re-ruled by the VS-3.19 audit
# 2026-12-14): the MINIMUM hold before a closed rescue candidate is offered.
# The rescuer closes 250 ms before the detector even starts its end-silence
# window, so an immediate offer always wins a race the VAD must win — the
# emitted-bounds ring can only suppress a candidate the segment reached
# BEFORE. The hold waits in REAL captured audio, then the ring does the
# suppression. VS-100 exception: while the open detector utterance already
# holds >= long_after_s of speech its emission is transcription-class —
# gate-skipped by decide.segment_route — so for a word-class burst inside
# it neither the floor nor the veto protects anything, and the offer goes
# out at once (see _read). Audit fact at the old 1.0 s default: 163/168
# corpus offers sat out the whole timer while the in_utterance veto had
# already released — the veto (plus the VS-100 release) is what prevents
# double-fires, the fixed floor only added latency. Default 0.5 s (the 0.5,
# 0.4 and 0.0 boards are entry-identical); clamped 0..2 s: 0 is the veto-
# only regime (clean on the corpus), and above 2 s the hold starts eating
# the 0.3-0.8 s command-cadence bursts rescue exists to catch.
DEFAULT_RESCUE_OFFER_DELAY_S = 0.5
RESCUE_OFFER_DELAY_RANGE = (0.0, 2.0)
# debug-event sentinel (VS-13): a route that never consulted the focused window
# omits wm_class from the "locked" event instead of reporting it as unread.
_WM_NOT_READ = object()


class LiveSession:
    """Segment-wise live dictation (HS-76.5): press opens an unbounded session
    and each VAD segment is transcribed and pasted the moment the speaker
    falls silent — no keypress per utterance, so one armed session can carry
    a whole paragraph. The stop press only flushes
    a mid-utterance tail and waits for paste order.

    Threading: one reader thread (recorder frames -> StreamVad -> queue) and
    one worker thread (queue -> [command gate] -> transcribe -> paste). The
    single worker is the order guarantee: pastes land in speech order, and
    each transcript stays in the clipboard for restore_ms before the next one
    replaces it — paste_text owns that window and returns after restoring.
    The trailing space on every paste joins utterances in the target app; it
    is written only when the paste itself is attempted, never fabricated on a
    failure path.

    Audio cleanup (HS-76.11, [denoise]): with denoise=True the reader builds
    a fresh DenoiseStage (agc_target_dbfs) per session — its constructor is
    the per-session reset — and everything after the debug tee sees the
    cleaned frames: the VAD, the gate's rolling copy, and therefore the gate
    slice. The tee itself always tees the RAW mic frames (it is evidence of
    what the mic delivered). denoise=False (the default) never touches the
    class at all: frame path byte-identical to the pre-HS-76.11 one.

    Command gate (commandgate.py): with gate + gate_match both wired, the
    reader also keeps a rolling copy of the session frame audio (~2 s; the
    cleaned frames when denoise is on) and enqueues every segment with its
    ±0.50 s continuous context slice; the
    worker asks the gate for text first, and a match against the injected
    predicate pastes (the router fires the command) and skips the primary
    engine for that segment. A miss — or a gate that raises, which disables
    it for the session with one log line — means the primary engine runs
    exactly as before. The gate's transcript reaches paste only when the
    predicate matched it, i.e. only ever an exact command phrase. Both
    kwargs None (the default, what every existing test passes): zero
    behavior change, no raw buffer is kept and segments queue bare.

    Energy rescue (HS-76.18, [commands] energy_rescue, trial default ON):
    the live VAD misses isolated 100-200 ms words entirely (probe
    HS-76.7), and the denoise stage attenuates them further (HS-76.17), so
    an EnergyRescuer is fed the RAW pre-denoise frames (the same tap as the
    debug tee) and completes floor-relative bursts the VAD never claimed.
    Each candidate is first suppressed if a VAD emission's window overlaps
    its burst (a session-local ring of recent segment bounds; double-fire
    guard), else queued as a third payload shape; the worker then runs the
    command gate on the candidate's raw audio ONLY — a match routes exactly
    like a normal gate hit, a miss/empty/'[unk]'/gate-error drops the
    candidate with a count-only debug event and NEVER falls through to the
    transcription engine. VS-100 speech-class release: while the open
    detector utterance has held at least long_after_s of speech, that
    utterance can only ever emit a gate-skipped (transcription-class)
    segment, so a word-class burst inside it is offered immediately
    instead of waiting behind the veto and the offer floor — an emission
    fully contained in a delivered rescue window is then skipped even
    past the word cap, and a same-phrase repeat of delivered audio is
    dropped worker-side. Rescue never pastes text and never persists
    audio; energy_rescue=False (or no gate wired) builds no rescuer and
    keeps the frame path byte-identical.

    Screen-lock guard (VS-13, lockgate.py, daemon-side only — no config key):
    with a LockGate wired, press() consults the cached poll answer plus one
    focused-window query BEFORE building the recorder and refuses a locked or
    unknown desktop; _read() re-reads the cached flag per frame (a lock
    comparison, never a subprocess) and tears the session down like the kill
    switch when it turns locked — audio discarded, nothing transcribed or
    pasted, and the PTT auto-repeat gate disarmed (the daemon's ptt_disarm
    seam: an abort ends the session with the key held, and its keyup
    may never arrive, so only an explicit disarm keeps the next press alive);
    _rescue_route refuses a matched command before it injects anything.
    The paste/keys routes of a normal utterance are guarded in make_deliver,
    which is what this class's paste seam is wired to in production. Refusals
    land in the debug capture as the "locked" event, and every press that
    reaches this method lands there as the "press" event — allowed or refused —
    with no session open to hold either one, which is why debuglog writes such
    lines to orphan-events.jsonl. press() returns whether a session is open
    afterwards, so the key gate can roll itself back on a refusal (round two: a
    refused press in voice-detection mode otherwise turns the next press into a
    stop for a session that was never started). lock_gate=None (the
    default, what every existing test passes): no guard, zero behavior change.

    Auto-resume (VS-13 round three, owner ruling 2026-11-26 — "when I
    successfully unlock the computer, the voice dictation should be working
    again"): the armed session IS the owner's resting state,
    so the guard ending it is the DAEMON's job to repair. _locked_abort and a
    guard-refused press arm the rearm intent (_rearm); the owner's stop and
    the kill switch/teardown disarm it (the abort re-arms after its teardown
    step). The daemon wires the gate's on_unlock to rearm_after_unlock(): on
    a confirmed locked→unlocked transition press() runs again through the
    normal path — guard still consulted, tray state still honest — and
    success engages the voice-detection gate through the ptt_engage seam
    (mirror of ptt_disarm) so the owner's next press is the normal stop; a
    refusal keeps the intent for the next confirmed transition. ptt_engage=None
    (like the other seams): the session rearms, the key gate is untouched.

    Privacy invariants: segment audio is float PCM held only in a queue the
    worker empties as segments arrive (one closes every end_silence_s at the
    latest, and force-ends at 15 s), released as it is consumed; the gate's
    rolling audio copy is capped at ~2 s, guarded by a lock, and discarded
    with the queue on release/teardown; transcripts go to paste_text (or the
    degraded tty sink) and are never printed or logged — failures log counts
    and exception text, never bytes.

    press()/release() pair the existing ptt callbacks (pynput delivers them
    serially on its listener thread, so they never overlap). teardown() is
    the kill-switch/exit path: mic off now, threads
    out, queued audio and pending transcripts discarded.

    Constructor seams (recorder/stream_vad factories, paste, emit, log) let
    tests drive the whole state machine without pw-record, sherpa or X — the
    daemon passes the real pipeline, matching the tray.py injected-fake
    testing pattern.
    """

    DRAIN_TIMEOUT_S = 20.0  # release() waits this long for the queue to empty:
                            # paste order completes before the tray flips idle,
                            # and the pynput listener thread never wedges forever
    GATE_CTX_S = 0.50       # gate context: continuous samples added around a
                            # segment's engine span (tests/bench/results/
                            # gate-tune-2026-11-24.md: 0.5 s passes 14/14
                            # noisy + 10/10 quiet fixtures; real adjacent
                            # audio, never zero padding)
    GATE_RAW_CAP_S = 8.0    # rolling audio-copy cap (~256 KB at 16 kHz):
                            # the gate reads at most ctx around a just-popped
                            # segment, so older audio is dropped every frame.
                            # Geometry: the left edge clamps to the ring start
                            # (never zero padding), so the full ±ctx window
                            # survives while segment + end_silence + ctx <=
                            # cap. With cap 8.0 and the shipped 1.5 s end
                            # silence that covers every segment up to 6.0 s —
                            # past that it is dictation prose, where a tail
                            # slice is fine because the gate cannot fire
                            # multi-phrase audio anyway (match() rejects it).
                            # (2026-11-24: the shipped 2.0 s cap truncated the
                            # left context of EVERY command segment — the
                            # tuning fixtures carry ±0.5 s, so the gate was
                            # decoding live tails while tested on full
                            # windows; tests/test_gate.py geometry pins.)
    RESCUE_SUPPRESS_PRE_S = 0.15   # HS-76.18 double-fire guard: a rescue
                                   # candidate is dropped when any emitted
                                   # segment's [raw_start−0.15 s,
                                   # raw_end+0.30 s] window overlaps its
                                   # burst — the detector heard it, so the
                                   # VAD path owns that audio (gate slice
                                   # with ±0.5 s ctx already covers it)
    RESCUE_SUPPRESS_POST_S = 0.30
    RESCUE_EMITTED_RING = 16       # session-local recent-emission bounds

    def __init__(self, *, set_state: Callable[[str], None],
                 engine, paste: Callable[[str], None],
                 emit: Callable[[str], None],
                 end_silence_s: float = DEFAULT_END_SILENCE_S,
                 vad_threshold: float = DEFAULT_VAD_THRESHOLD,
                 dynamic_end_silence: bool = DEFAULT_DYNAMIC_END_SILENCE,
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
                 ptt_disarm: Callable[[], None] | None = None,
                 ptt_engage: Callable[[], None] | None = None,
                 recorder: Callable[[], object] | None = None,
                 stream_vad: Callable[[], object] | None = None,
                 log: Callable[[str], None] | None = None,
                 mic_failure: Callable[[], None] | None = None,
                 dbg: DebugLog | None = None,
                 engine_snapshot: dict | None = None) -> None:
        self._set_state = set_state
        self._eng = engine
        self._paste = paste
        self._emit = emit
        self._gate = gate
        self._gate_match = gate_match
        self._make_recorder = recorder or (lambda: Recorder.stream())
        self._make_vad = stream_vad or (lambda: StreamVad(
            end_silence_s, threshold=vad_threshold,
            min_speech_duration=min_speech_duration,
            dynamic_end_silence=dynamic_end_silence,
            end_silence_short_s=end_silence_short_s,
            end_silence_long_s=end_silence_long_s,
            long_after_s=long_after_s,
            preroll_s=preroll_s))
        self._log = log or (lambda msg: print(f"voicectl.daemon: {msg}",
                                              file=sys.stderr))
        # VS-88: the screen echo of a mic failure (ModeToast.mic_failure,
        # throttled gate-side). It rides the EXISTING failure lanes only —
        # press refused, stream error, zero frames, dead input — and never
        # detects anything of its own.
        self._mic_failure = mic_failure
        self._dbg = dbg if dbg is not None else DebugLog(enabled=False)
        # screen-lock guard (VS-13): the daemon's single LockGate, its poll
        # thread already running; None leaves the guard off, like the other
        # test seams.
        self._lock_gate = lock_gate
        # VS-13 recovery seam: aborting a session while the PTT
        # key is still logically held means that key's keyup may never reach
        # the listener (the locker's grab swallows it) — the daemon wires the
        # Ptt gate's disarm here so the next press after unlocking is not
        # dropped as auto-repeat. None (like the other test seams): no PTT
        # wired.
        self._ptt_disarm = ptt_disarm
        # auto-resume (VS-13 round three, owner ruling 2026-11-26): the
        # mirror seam — after the daemon re-opens the session on the unlock
        # transition, the voice-detection gate must be told a session is
        # open, or the owner's next press starts a second one. None: no PTT
        # wired, the session still rearms, the key gate stays what it is.
        self._ptt_engage = ptt_engage
        # rearm intent: True while the guard — and only
        # the guard — ended or refused the owner's armed session, so the next
        # confirmed unlock re-opens it. See rearm_after_unlock().
        self._rearm = False
        # speech-mode gate skip (owner ruling 2026-11-24): the same live
        # long_after_s the dynamic end-silence machine holds — a segment
        # whose speech is at least this long is
        # transcription-class and never touches the command gate.
        self._long_after_s = float(long_after_s)
        self._cfg_snapshot = dict(engine_snapshot or {})
        self._denoise = bool(denoise)
        self._agc_target_dbfs = float(agc_target_dbfs)
        self._q: queue.Queue = queue.Queue()
        self._paste_fails = 0
        self._rec = None
        self._vad = None
        self._stage = None  # per-session DenoiseStage, None unless [denoise]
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
        # energy rescue (HS-76.18) session state: the rescuer is built by
        # _read() when both the flag and the gate are wired (it decodes
        # through the gate, so no gate means no rescue); _rescue_emitted is
        # the ring of recent VAD emission bounds (raw_start, raw_end) the
        # double-fire suppression reads. Reader-thread-owned; cleared with
        # the audio when a session ends.
        self._energy_rescue = bool(energy_rescue)
        self._rescue_min_snr_db = float(rescue_min_snr_db)
        self._rescue_offer_delay_s = float(rescue_offer_delay_s)
        self._rescuer: EnergyRescuer | None = None
        self._rescue_emitted: deque[tuple[int, int]] = deque(
            maxlen=self.RESCUE_EMITTED_RING)
        # the delivered-audio ledger (HS-76.18 double-fire bug, owner field
        # log 2026-11-24): sample ranges of audio a rescue command already
        # consumed. The overlap guard above only suppresses rescues for
        # segments the VAD ALREADY emitted — but a rescue fires ~0.5 s
        # before the same utterance's segment closes, so the segment always
        # won the second paste. The ledger is the other direction: the
        # worker drops a word-length segment whose audio was already
        # delivered as a command (gate and transcribe both skipped).
        self._rescue_delivered: deque[tuple[int, int]] = deque(
            maxlen=self.RESCUE_EMITTED_RING)
        # the fired-phrase ledger (VS-100): (window, phrase) of every fired
        # rescue; _rescue_route drops a later same-phrase candidate whose
        # window overlaps one of these (two bursts of one spoken command
        # must not fire it twice)
        self._rescue_fired: deque[tuple[int, int, str]] = deque(
            maxlen=self.RESCUE_EMITTED_RING)
        # debug-mode (HS-76.8) session state: sid from open_session, the two
        # segment counters (reader emits, worker consumes — same order, so
        # the same g numbers), set to "" when the capture is closed.
        self._sid = ""
        self._seg_n = 0
        self._done_n = 0

    @property
    def is_open(self) -> bool:
        """VS-38: whether a live session is open RIGHT NOW — the single
        toggle brain's reality. `self._reader is not None` is exactly the
        gate press() uses for its already-open no-op, and every self-end
        path clears it (release()'s join, the lock abort's clear_reader),
        so a door reading this can never drift from the session."""
        return self._reader is not None

    def _report_mic_failure(self) -> None:
        """VS-88: the screen's turn to name a microphone failure. Called
        only from the lanes that already log one; a raising surface must
        not cost the capture lane that is reporting it."""
        if self._mic_failure is None:
            return
        try:
            self._mic_failure()
        except Exception:  # noqa: BLE001 - courtesy surface, see above
            pass

    def press(self) -> bool:
        """ptt on_press: start the recorder stream + a fresh streaming VAD
        and arm both threads. A second press while live (auto-repeat raced
        past the ptt gate) is a no-op — the session is already open.

        Returns whether a session is open when this returns (True also for the
        already-live no-op): the Ptt gate rolls back on False (VS-13), so
        returning False is what keeps a refused press from arming the gate
        against a session that does not exist.

        Auto-resume bookkeeping (VS-13 round three): a refused press
        ARMS the rearm intent — the owner meant this session to be open, the
        guard said no; the daemon re-presses on the unlock edge. Any success
        (including the already-live no-op) DISARMS it: the armed state the
        intent asks for exists."""
        if self._reader is not None:
            self._rearm = False  # a session IS open: the intent is satisfied
            return True
        if self._lock_gate is not None:
            # screen-lock guard (VS-13), the cheapest check before any hardware
            # or model work: the cached poll answer + ONE focused-window query.
            # A refusal here captured nothing, so there is nothing to discard.
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            # Press-arrival telemetry (VS-13 round two): one line per press
            # that got this far, allowed or refused. A refusal has no session
            # to write it, so it lands in orphan-events.jsonl — which is the
            # only reason a wedged daemon will ever explain itself.
            self._dbg.event("press", poll=self._lock_gate.is_locked(),
                            wm_class=app, allowed=allowed, reason=reason)
            if not allowed:
                self._log(f"live capture refused — screen locked ({reason})")
                self._locked_event("refuse", reason, "press", wm_class=app)
                # The owner's (re)start at press time, refused: the armed
                # state they asked for must come back by itself (the daemon
                # re-presses on the unlock edge), NOT by another press they
                # should not have to remember.
                self._rearm = True
                self._set_state("idle")
                return False
        try:
            rec = self._make_recorder()
            rec.start()
            vad = self._make_vad()  # daemon shares one warm StreamVad instance
            vad.reset()            # ... so per-session state starts here
            # audio cleanup (HS-76.11): a fresh DenoiseStage per session —
            # its constructor is the per-session reset (floor memory and
            # AGC/limiter state included). denoise off: nothing built.
            stage = (DenoiseStage(self._agc_target_dbfs)
                     if self._denoise else None)
        except (RuntimeError, ValueError, ImportError) as e:
            # ImportError too: a venv that lost sherpa/numpy must refuse this
            # session with the module name in the log, not die on the pynput
            # listener thread.
            self._log(f"live capture failed: {e}")
            self._report_mic_failure()
            self._set_state("idle")
            return False
        self._rec, self._vad, self._stage = rec, vad, stage
        self._seg_n = self._done_n = 0
        self._dbg.context = {}
        if self._dbg.enabled:
            self._sid = self._dbg.open_session("toggle", True, self._cfg_snapshot)
        self._stop_reader.clear()
        self._drain.clear()
        self._released = False
        self._killed = False
        self._discard_queue()  # leftovers from a teardown'd/late previous session
        self._discard_raw()    # ... and the gate's audio copy
        self._gate_off = False  # a fresh session gets a fresh gate chance
        self._rescuer = None   # _read builds the session's rescuer (if wired)
        self._rescue_emitted.clear()
        self._rescue_delivered.clear()
        self._rescue_fired.clear()
        self._worker = threading.Thread(target=self._work, name="voicectl-live-worker",
                                        daemon=True)
        self._worker.start()
        self._reader = threading.Thread(target=self._read, name="voicectl-live-reader",
                                        daemon=True)
        self._reader.start()
        self._rearm = False  # a session is open: the armed state exists
        self._set_state("rec")
        return True

    def release(self) -> None:
        """ptt on_release (the second press): stop the
        stream, flush the tail of a mid-sentence utterance into the queue,
        then let the worker finish so every paste has landed before the tray
        flips to idle — the order guarantee, bounded by DRAIN_TIMEOUT_S."""
        if self._released:  # a stop with no open session (press failed earlier)
            return
        self._released = True
        # The owner's stop is final: clear any rearm intent — auto-resume
        # serves the session the GUARD ended or refused, never one the owner
        # closed by hand (and the abort's mark_released keeps this line off a
        # late keyup echo of an already-aborted session).
        self._rearm = False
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
            # safe now: this thread is the vad's only user left
            try:
                tail = vad.flush()
            except Exception as e:  # a VAD fault must not block the teardown
                self._log(f"live flush failed: {e}")
        elif vad is not None:
            self._log("live reader stuck: mid-sentence tail skipped")
        if tail:
            fb = getattr(vad, "bounds_out", ())
            gctx = None
            if fb:  # flush may pop several; the tail merges them (trim rule)
                merged = SegmentBounds(fb[0].raw_start, fb[-1].raw_end,
                                       fb[0].lo, fb[-1].hi)
                self._emit_segment(f"g{self._seg_n}", tail, merged, why="flush")
                self._seg_n += 1
                gctx = self._gate_slice(merged)
            self._q.put((tail, gctx, None,
                         (merged.raw_start, merged.raw_end) if fb
                         else None))
        self._q.put(None)  # worker final sentinel
        self._discard_raw()  # reader is out; every slice is already enqueued
        self._rescuer = None  # ... and so is every rescue candidate: drop the
        self._rescue_emitted.clear()  # raw ring with the session
        # _rescue_delivered survives teardown on purpose: payloads still in
        # the queue drain after this line, and the ledger must still cover
        # the word they share with a just-fired rescue. press() clears it
        # before the next session's worker starts (it holds sample indices
        # only — no audio).
        drained = True
        if worker is not None:
            drained = self._drain.wait(self.DRAIN_TIMEOUT_S)
            worker.join(2.0)
        else:
            self._drain.set()  # press never armed a session — nothing to drain
        self._discard_queue()  # anything the reader completed after the sentinel
        if not drained:
            # Order is still FIFO — a later release or teardown finishes it.
            # Count only: the queue holds audio, never text.
            self._log(f"live drain timeout ({self.DRAIN_TIMEOUT_S:.0f} s), "
                      f"{self._q.qsize()} segment(s) still queued")
        if self._paste_fails:
            self._log(f"live session: {self._paste_fails} paste failure(s)")
        if vad is not None and (reader is None or not reader.is_alive()):
            vad.close()  # the vad's copy of the raw audio is gone with it
        self._close_dbg_session()
        self._set_state("idle")

    def teardown(self) -> None:
        """Kill switch / Ctrl+C mid-session: stop the mic now, join the
        threads, discard every queued segment and any pending transcript —
        audio and text must not linger, and nothing pastes after the kill.
        Also the VS-13 lock abort's teardown, which runs on the reader thread
        (see the self-join guard below)."""
        rec, vad, reader = self._rec, self._vad, self._reader
        self._rec, self._vad, self._stage = None, None, None
        self._killed = True  # the worker drops even a finished transcript now
        # The kill switch / exit path outranks the rearm intent: a muted or
        # stopping daemon must not hold a session open to re-open. The lock
        # abort calls this SAME teardown as one of its steps, which is why
        # _locked_abort re-arms the intent AFTER its step loop, not before.
        self._rearm = False
        if rec is not None and not getattr(rec, "stopped", True):
            try:
                rec.stop()
            except Exception as e:  # a wedged pw-record must not block shutdown
                self._log(f"live recorder stop failed: {e}")
        self._stop_reader.set()
        if reader is not None and reader is not threading.current_thread():
            # VS-13: the mid-session lock abort calls teardown() FROM the reader
            # thread; joining the current thread would raise, and that thread
            # has already left its frame loop, so there is nothing to wait for.
            reader.join(2.0)
        self._discard_queue()
        self._discard_raw()  # the gate's rolling copy goes too — audio must not linger
        self._rescuer = None  # ... and the rescue ring (raw audio) with it
        self._rescue_emitted.clear()
        self._q.put(None)  # wake a worker parked in queue.get for its sentinel
        self._drain.set()
        if self._worker is not None:
            self._worker.join(2.0)
            self._worker = None
        if vad is not None and (reader is None or not reader.is_alive()):
            vad.close()  # only once the reader is out (same detector, not shared)
        self._close_dbg_session()  # a killed session's files still get closed
                                    # properly — the tee is evidence too

    def _close_dbg_session(self) -> None:
        """End the debug capture (HS-76.8) if one is open: session_close
        event, open chunk patched. The disabled default does nothing."""
        if self._dbg.enabled and self._sid:
            self._dbg.context = {}
            self._dbg.close_session()
            self._sid = ""

    def _locked_event(self, action: str, reason: str, route: str,
                      wm_class: object = _WM_NOT_READ) -> None:
        """Debug-mode (VS-13) record of one screen-lock refusal: the decision
        token, which route refused, what logind last answered (`poll`, null =
        unknown) and, only where that route actually looked, the focused window
        class. No audio, no transcript; a disabled capture is a no-op."""
        if not self._dbg.enabled:
            return
        fields: dict = {
            "action": action, "reason": reason, "route": route,
            "poll": (self._lock_gate.is_locked()
                     if self._lock_gate is not None else None)}
        if wm_class is not _WM_NOT_READ:
            fields["wm_class"] = wm_class
        self._dbg.event("locked", **fields)

    def _lock_guard_stop(self) -> None:
        """Reader-thread half of the VS-13 mid-session abort: the kill-switch
        flags go on the frame the lock was seen, so the worker drops every
        paste and every finished transcript from here on, and the queued audio
        is dropped with them. The rest of the teardown runs once this thread is
        out of its frame loop (_locked_abort)."""
        self._killed = True
        self._stop_reader.set()
        self._discard_queue()

    def _locked_abort(self, reason: str) -> None:
        """VS-13, reader thread, the second half of a mid-session lock: end the
        session the way the kill switch does — recorder stopped, threads joined,
        queued audio and any pending transcript discarded — then put the capture
        state back to idle so the tray stops claiming a live mic.

        teardown() skips joining this very thread (it is the caller), and
        `_reader` is cleared here because the daemon's press() gate treats a
        non-None reader as "session open": without it the owner could never
        dictate again after unlocking. Nothing transcribes and nothing pastes —
        _killed was set the frame the lock was seen.

        Every step runs even if an earlier one raises (round two, same owner
        field report): one raise mid-abort used to leave the reader handle set
        AND the key gate armed, which is a permanent wedge with no log line —
        strictly worse than the bug the abort exists to fix. A step that fails
        is logged with its name; the session is still ended as far as it can be."""
        self._log("live session aborted — the screen locked mid-session "
                  f"({reason}); captured audio discarded, nothing transcribed")
        self._locked_event("abort", reason, "live")

        def stop_recorder() -> None:
            """The mic goes first: this is the step most likely to raise (a
            pw-record that stopped reading its pipe)."""
            rec = self._rec
            if rec is not None and not getattr(rec, "stopped", True):
                rec.stop()

        def clear_reader() -> None:
            # press()'s "session open" gate
            self._reader = None

        def mark_released() -> None:
            # a late release() has nothing left to flush
            self._released = True

        def disarm_ptt() -> None:
            # the keyup that normally disarms the PTT auto-repeat gate may
            # never arrive (the locker's grab swallows it): an armed gate
            # drops every later press as auto-repeat, so without this the
            # owner could never dictate again after unlocking.
            if self._ptt_disarm is not None:
                self._ptt_disarm()

        def set_idle() -> None:
            self._set_state("idle")

        for label, step in (("recorder stop", stop_recorder),
                            ("teardown", self.teardown),
                            ("reader handle", clear_reader),
                            ("released flag", mark_released),
                            ("ptt disarm", disarm_ptt),
                            ("state idle", set_idle)):
            try:
                step()
            except Exception as e:
                self._log(f"lock abort: {label} failed "
                          f"({e.__class__.__name__}: {e}) — continuing with "
                          "the rest of the teardown")
        # auto-resume (owner ruling 2026-11-26): the guard ended the
        # owner's resting state, so the daemon owns getting it back —
        # arm the intent AFTER the step loop, because the teardown step
        # itself (the kill switch's path too) clears it. Even after a
        # raising step the session is closed, so re-arming is right.
        self._rearm = True

    def rearm_after_unlock(self) -> None:
        """VS-13 auto-resume handler (owner ruling 2026-11-26), the
        lockgate.LockGate on_unlock callback: runs on the gate's poll thread
        at a CONFIRMED locked→unlocked transition.

        Retry semantics, exactly: the poll edge fires once per transition.
        With the intent armed, press() runs again through the normal path —
        guard consulted (a re-lock blip or a positive-locker window still
        refuses), recorder/VAD/threads rebuilt, tray state flipped to rec.
        On success the intent disarms (inside press), the Ptt engage seam
        re-arms the voice-detection gate so the owner's NEXT press is the
        normal stop, and the rearm gets its debug line. On a refusal the
        intent STAYS armed (press's refusal path re-sets it) and nothing
        re-fires until the next confirmed transition — a clear-and-retry-once
        would drop the owner's resting state on one unlucky poll.

        With nothing armed this is silent: a session the owner stopped or
        the kill switch ended must never come back."""
        if not self._rearm:
            return
        if self.press():
            self._log("live capture re-armed — the screen unlocked; voice "
                      "detection is working again (press "
                      "once more to stop)")
            # The gate must match the session the DAEMON opened: left
            # disarmed, the owner's next press would start a SECOND session.
            if self._ptt_engage is not None:
                self._ptt_engage()
            self._rearm_event()

    def _rearm_event(self) -> None:
        """The auto-resume's debug line (VS-13 round three): the "locked"
        event reused with action="rearm", route="unlock" — the success story
        matching the abort/refuse lines; poll is the guard's fresh unlocked
        answer, and wm_class is the press event's job. A refused rearm
        writes no such line (its press/refuse lines already tell it), and a
        rearm whose press finds the session already open (the already-live
        no-op) lands this line wherever DebugLog routes it — with no session
        dir open that is orphan-events.jsonl, like every other sessionless
        "locked" line."""
        if not self._dbg.enabled:
            return
        self._dbg.event("locked", action="rearm", route="unlock",
                        poll=(self._lock_gate.is_locked()
                              if self._lock_gate is not None else None))

    def _discard_queue(self) -> None:
        """Drop queued segment audio (safety invariant: nothing audio-shaped
        outlives a session)."""
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def _discard_raw(self) -> None:
        """Drop the gate's rolling raw copy (same safety invariant; runs on
        the release/teardown/press threads, never racing the reader's append
        — both sides hold _raw_lock)."""
        with self._raw_lock:
            self._raw_buf = bytearray()
            self._raw_base = 0

    def _append_raw(self, frame: bytes) -> None:
        """Reader side of the rolling audio copy: append one session frame —
        the cleaned one when [denoise] is on, the recorder frame otherwise —
        keep the last GATE_RAW_CAP_S seconds, advance the global position of
        _raw_buf[0]. Frames are 5120-byte s16le (Recorder.frame), the cap is
        an even sample count, so every offset stays byte-aligned."""
        cap_samples = int(self.GATE_RAW_CAP_S * SAMPLE_RATE)
        with self._raw_lock:
            ring = RawRing(self._raw_buf, cap_samples, self._raw_base)
            ring.append(frame)
            self._raw_base = ring.start

    def _gate_slice(self, b: SegmentBounds | None) -> bytes | None:
        """The continuous context slice for one segment: raw samples
        [b.lo - GATE_CTX_S, b.hi + GATE_CTX_S) in session-absolute positions,
        clamped to the rolling buffer. None whenever a truthful slice cannot
        exist: no bounds (test-double VAD), the left edge before session
        sample 0 (audio that predates the press cannot be sliced, and zero
        padding is measured worse than nothing — tuning variant b vs c), or
        an empty span. The result is a copy: the reader keeps rolling the
        buffer while the worker's gate call is in flight."""
        if b is None:
            return None
        ctx = int(self.GATE_CTX_S * SAMPLE_RATE)
        if b.lo - ctx < 0:
            return None  # context would precede the session start
        cap_samples = int(self.GATE_RAW_CAP_S * SAMPLE_RATE)
        with self._raw_lock:
            ring = RawRing(self._raw_buf, cap_samples, self._raw_base)
            start = max(b.lo - ctx, ring.start)
            stop = min(b.hi + ctx, ring.end)
            if start >= stop:
                return None
            return ring.slice(start, stop)

    def _gate_on(self) -> bool:
        """The gate runs only when both seams are wired and its engine has
        not raised this session (the disable is permanent per session)."""
        return (self._gate is not None and self._gate_match is not None
                and not self._gate_off)

    def _offer_rescue(self, cand, speech_mode: bool, held_samples: int,
                      vetoed: bool) -> None:
        """Speech-mode gate + double-fire guard + enqueue for one completed
        rescue burst (HS-76.18, reader thread): first drop the candidate
        when speech_mode says the rescuer was in speech mode at the burst's
        CLOSE (owner ruling 2026-11-24: the burst rode a transcription-length
        loud run, and the command lane does not accept
        commands while the user dictates). The flag is the close-time latch
        state frozen by _read: the offer-delay hold (close + 1.0 s of audio)
        always outlives the quiet that ends the latch (last loud frame +
        1.0 s), so reading .in_speech_mode at offer time would resurrect
        every mid-sentence candidate; the burst's own context was decided
        when it closed.
        Then drop it if any emitted segment's [raw_start−0.15 s,
        raw_end+0.30 s] window overlaps its burst — the detector claimed
        that audio and its gate slice already carries ±0.5 s of context, so
        the VAD path owns it — else queue the candidate's raw samples with
        the rescue flag set. The debug events carry sample positions and a
        reason token only, never audio. rescue_burst additionally records
        the hold: held_s is the AUDIO seconds the candidate sat in the
        reader's pending slot before this offer — measured at the first
        frame eligible to release it, so the round-up to a whole frame is
        the expected quantization — and released_by is "utterance" when an
        in-utterance veto happened during the hold, "floor" when only the
        RESCUE_OFFER_DELAY_S (config: [commands].rescue_offer_delay_s)
        minimum expired. rescue_burst fires at the
        offer itself — before the guards below — because "the reader
        handed this burst over, held this long, released by this
        condition" is the auditable fact; when a guard then drops the
        candidate the rescue_suppress event is the outcome."""
        if self._dbg.enabled and self._sid:
            self._dbg.event("rescue_burst", sid=self._sid,
                            start_sample=cand.start_sample,
                            stop_sample=cand.stop_sample,
                            held_s=round(held_samples / SAMPLE_RATE, 2),
                            released_by="utterance" if vetoed else "floor")
        if speech_mode:
            burst_s = ((cand.burst_end_sample - cand.burst_start_sample)
                       / SAMPLE_RATE)
            self._log(f"live rescue: dropped ({burst_s:.1f} s burst) "
                      "— speech mode")
            if self._dbg.enabled and self._sid:
                self._dbg.event("rescue_suppress", sid=self._sid,
                                burst_start=cand.burst_start_sample,
                                burst_end=cand.burst_end_sample,
                                reason="speech_mode")
            return
        pre = int(self.RESCUE_SUPPRESS_PRE_S * SAMPLE_RATE)
        post = int(self.RESCUE_SUPPRESS_POST_S * SAMPLE_RATE)
        for raw_start, raw_end in self._rescue_emitted:
            if (cand.burst_start_sample < raw_end + post
                    and cand.burst_end_sample > raw_start - pre):
                if self._dbg.enabled and self._sid:
                    self._dbg.event("rescue_suppress", sid=self._sid,
                                    burst_start=cand.burst_start_sample,
                                    burst_end=cand.burst_end_sample,
                                    reason="vad_overlap")
                return
        self._q.put((cand.samples, None, cand, None))

    def _overlaps_delivered(self, bounds: tuple[int, int]) -> bool:
        """True when [bounds[0], bounds[1]) overlaps audio a rescue command
        already delivered (the ledger). Worker-thread read; the rescue
        append is ordered before the shared segment is dequeued (FIFO: the
        burst's candidate is queued ~0.5 s before the utterance's segment),
        and a race only ever costs the second paste this check exists to
        prevent, never audio or correctness."""
        for start, stop in self._rescue_delivered:
            if bounds[0] < stop and bounds[1] > start:
                return True
        return False

    def _contained_delivered(self, bounds: tuple[int, int]) -> bool:
        """True when one delivered rescue window fully contains the
        segment's audio (VS-100): a burst released inside a speech-class
        utterance delivered exactly the command this emission spans, and
        spans past the word cap would re-route it a second time — the
        one-utterance-one-command ruling applies to the whole emitted
        span whenever that span is nothing but the delivered window plus
        its padding (a real sentence is larger than any word window)."""
        for start, stop in self._rescue_delivered:
            if bounds[0] >= start and bounds[1] <= stop:
                return True
        return False

    def _open_speech_s(self, vad) -> float:
        """StreamVad.open_speech_s through the same duck-type guard as
        in_utterance: a double without the measure returns GUARDED
        (-1.0 — a span that cannot be measured never claims speech
        class; inf would PASS a >= comparison), which keeps the
        speech-class release off and the offer rules at their shipped
        behaviour. A raising measure is treated the same way."""
        fn = getattr(vad, "open_speech_s", None)
        if not callable(fn):
            return -1.0
        try:
            return max(-1.0, float(fn()))
        except Exception:  # noqa: BLE001 - guard lane, deaf not blind here
            return -1.0

    def _speech_class(self, vad, cand) -> bool:
        """The reader's speech-class release test for one held candidate
        (VS-102 single home; _read calls it only when a candidate exists
        and a detector utterance is open). Word-class bursts only
        (WORD_SPEECH_MAX_S - the gate's own cap): a longer burst is a
        dictation fragment whose decode spans the run, and the same-audio
        double the detector's speech measure could hide (its
        trailing-silence wait over-reads the span) is caught worker-side
        by the delivered-containment skip. Test doubles without
        open_speech_s: the accessor returns -1.0 - release off, shipped
        rules byte-identical. The threshold half compares through the
        shared transcription-class predicate: that call must stay the
        only comparison of open speech against long_after_s."""
        return ((cand.burst_end_sample - cand.burst_start_sample)
                <= int(CommandGate.WORD_SPEECH_MAX_S * SAMPLE_RATE)
                and decide.is_transcription_class(self._open_speech_s(vad),
                                                  self._long_after_s))

    def _read(self) -> None:
        """Reader thread: recorder frame -> StreamVad -> queue. stop() closes
        the pipe, the next frame() returns None, the loop ends. Per-session
        locals: release() clears the attributes concurrently, and the vad must
        never be used after release()'s flush — that flush only runs once this
        thread is out (it joins us first). One rescue candidate at a time is
        held back for rescue_offer_delay_s of captured audio before it is
        offered (see the pending slot below); a hold still open at loop end —
        release/teardown/EOF — is discarded with the session: it was never
        offered. A frame whose cached lock flag is set ends the loop for good
        and tears the session down (VS-13)."""
        rec, vad = self._rec, self._vad
        stage = self._stage  # None unless [denoise] is on — then the frame
                             # path below is byte-identical to the old one
        frames = 0
        # with the gate unwired the raw copy is never kept at all: the
        # no-gate session touches no extra audio, exactly as before
        gate_wired = self._gate is not None and self._gate_match is not None
        # rescue is a gate consumer (it decodes through the gate only), so
        # it arms together with it — no gate, no rescuer, no behavior change
        # (owner ruling 2026-11-24): a segment whose speech reaches
        # long_after_s is transcription-class and never touches the command
        # gate.
        rescuer = (EnergyRescuer(
                       min_snr_db=self._rescue_min_snr_db,
                       speech_mode_s=self._long_after_s)
                   if gate_wired and self._energy_rescue else None)
        self._rescuer = rescuer
        # rescue offer delay (HS-76.19, [commands].rescue_offer_delay_s):
        # the rescuer closes 250 ms before the detector even starts its
        # end-silence window, so an immediate offer always wins a race
        # the VAD must win — the emitted-bounds ring can only suppress a
        # candidate the segment reached BEFORE. Hold the closed candidate
        # here until
        # rescue_offer_delay_s of REAL captured audio has gone by
        # (pending_samples counts samples of the frames actually fed, so
        # the hold is frame-length independent and wall-clock exact on a
        # live recorder), then offer it: any covering emission is already
        # in the ring and _offer_rescue drops it — no new decision logic.
        # A new close while one is held replaces it (the later burst is the
        # live one), and a hold still open when the loop ends dies with the
        # session, never offered.
        pending: RescueCandidate | None = None
        pending_samples = 0
        pending_speech = False
        pending_close_pos = 0  # audio position (samples) at the close frame
        pending_veto = False   # an offer check was vetoed in-utterance
        audio_pos = 0          # the reader's audio position: samples fed,
                               # end of the frame being processed — the
                               # clock the hold is measured on (identical
                               # audio to pending_samples, just not reset
                               # at close)
        dead_input = True      # VS-53: stays True while every captured
        peak = 0               # frame so far sits at (near) digital
                               # silence; the first loud frame clears it
        offer_after = int(self._rescue_offer_delay_s * SAMPLE_RATE)
        # screen-lock guard (VS-13): `lock_gate.is_locked()` is the whole
        # per-frame cost — an attribute read under a lock, never a subprocess
        # or an X query. `locked` carries the decision token out of the loop,
        # where the session is torn down once this thread stops reading. Only a
        # confirmed lock aborts: an unknown poll still blocks every delivery,
        # and the next confirmed reading decides.
        lock_gate = self._lock_gate
        locked: str | None = None
        try:
            while not self._stop_reader.is_set():
                if lock_gate is not None and lock_gate.is_locked():
                    locked = "locked-poll"
                    self._lock_guard_stop()
                    break
                frame = rec.frame()
                if frame is None:
                    break
                frames += 1
                audio_pos += len(frame) // 2
                self._dbg.frame(frame)  # no-op unless debug mode is on;
                                        # always the RAW mic frame — the tee
                                        # is evidence of what the mic gave
                # dead-input guard (VS-53): RAW tap again, before any
                # cleaning could lower the evidence. Once one frame proves
                # the source alive, the check costs one bool test for the
                # rest of the session.
                if dead_input:
                    peak = max(peak, int(np.abs(np.frombuffer(
                        frame, np.int16).astype(np.int32)).max(initial=0)))
                    if peak > DEAD_INPUT_PEAK_S16:
                        dead_input = False
                # energy rescue (HS-76.18): same RAW tap as the tee — the
                # denoise stage attenuates short words (HS-76.17), so the
                # catcher must never see its output. VAD/ASR stay cleaned.
                cand = rescuer.feed(frame) if rescuer is not None else None
                if stage is not None:
                    # audio cleanup (HS-76.11): from here on the session
                    # works on cleaned frames — VAD and the gate's rolling
                    # copy. Same length, sample-aligned, so all the bounds
                    # and slice math is untouched.
                    frame = stage.feed(np.frombuffer(frame,
                                                     np.int16)).tobytes()
                if gate_wired:
                    self._append_raw(frame)
                segs = vad.feed(frame)
                bounds = getattr(vad, "bounds_out", ())
                for i, seg in enumerate(segs):
                    g = f"g{self._seg_n}"
                    self._seg_n += 1
                    b = bounds[i] if i < len(bounds) else None
                    self._emit_segment(g, seg, b)
                    if rescuer is not None and b is not None:
                        # raw_* and the rescuer's positions share one clock:
                        # stage.feed preserves frame length, so cleaned and
                        # raw sample indices coincide (HS-76.18 suppression)
                        self._rescue_emitted.append((b.raw_start, b.raw_end))
                    # payload: (segment floats, continuous ±0.50 s context
                    # slice for the gate — None when there is no gate or no
                    # truthful slice, rescue candidate — always None here,
                    # the third shape is enqueued by _offer_rescue, raw
                    # detector bounds for the delivered-ledger check)
                    self._q.put((seg, self._gate_slice(b) if gate_wired
                                 else None, None,
                                 (b.raw_start, b.raw_end) if b is not None
                                 else None))
                if rescuer is not None:
                    if cand is not None:
                        if pending is not None:
                            # a second burst closed inside the hold window:
                            # the earlier one is stale live audio, drop it
                            # (count only) and hold the new candidate
                            self._log("live rescue: pending candidate "
                                      "replaced")
                        pending, pending_samples = cand, 0
                        # freeze the latch the rescuer was in when the
                        # burst closed: the hold expires ~0.5 s after the
                        # quiet that ends the latch (SPEECH_MODE_END_S is
                        # measured from the last loud frame), so the live
                        # property would have unlatched by offer time —
                        # the burst rode a sentence when it closed, and
                        # that ruling travels with it through the hold
                        pending_speech = bool(rescuer.in_speech_mode)
                        # the hold starts at this frame's audio end; the
                        # rescue_burst contract (debuglog.EVENTS) pins the
                        # event fields, so the close position itself stays
                        # loop-local — held_s spans [here, the offer]
                        pending_close_pos = audio_pos
                        pending_veto = False
                    elif pending is not None:
                        # count only REAL audio here: a zero-length frame
                        # must not advance the hold
                        pending_samples += len(frame) // 2
                    # the segmentation pipeline still owning the live audio
                    # vetoes the offer for good: a dynamic long-window
                    # sentence does not emit until speech_end + ~1.5-2.5 s,
                    # past any fixed delay (session-20261124T223653 replay
                    # — 'open console' offered at burst_close+1.0 s beat
                    # the HELD segment's emission again). Test doubles
                    # without in_utterance: never in utterance, the plain
                    # floor governs.
                    vad_utterance = (vad.in_utterance()
                                     if callable(getattr(vad, "in_utterance",
                                                         None))
                                     else False)
                    # VS-100 speech-class release: once the OPEN detector
                    # utterance has held at least long_after_s of speech,
                    # its eventual emission can never reach the command
                    # gate (decide.segment_route skips segments whose
                    # speech is that long — speech_mode), so no covering
                    # emission can double-route this burst's audio and
                    # neither the veto nor the offer floor protects
                    # anything: offer now, back to back, so every command
                    # of a run-on burst train fires. The word-class bound
                    # and the double-slice guard are _speech_class.
                    speech_class = (pending is not None and vad_utterance
                                    and self._speech_class(vad, pending))
                    if speech_class:
                        self._offer_rescue(pending, pending_speech,
                                           pending_samples, True)
                        pending = None
                    elif (pending is not None
                            and pending_samples >= offer_after):
                        if vad_utterance:
                            # the floor is met and the pipeline still owns
                            # the audio — record the veto so the offer
                            # says which condition actually released it
                            pending_veto = True
                        else:
                            # offer AFTER this frame's emissions were
                            # ringed, the old immediate-offer rule widened
                            # to the hold: an emission that closed on the
                            # last held frame (or any frame inside the
                            # hold) must suppress the candidate at offer
                            # time via the overlap ring
                            self._offer_rescue(pending, pending_speech,
                                               pending_samples, pending_veto)
                            pending = None
        except Exception as e:  # a dead pipe must not die silently
            if not self._stop_reader.is_set():
                self._log(f"live capture stream error: {e}")
                self._report_mic_failure()
        if self._dbg.enabled and self._sid:
            # recorder_eof carries the frames truth for this session:
            # frames == 0 while still open is the "captured nothing" shape.
            self._dbg.event("recorder_eof", sid=self._sid, frames=frames,
                            zero_frames=frames == 0)
        if frames == 0 and not self._stop_reader.is_set():
            # The pipe reached EOF before a single frame while the session is
            # still open: pw-record died at startup and the session looks
            # live but captures nothing — the owner-facing shape of "speech
            # beginning never detected". Counts only, no audio, no text.
            self._log("live capture: 0 audio frames — recorder exited before "
                      "the first frame; check pw-record startup "
                      "(`pw-record --rate=16000 --channels=1` on a file)")
            self._report_mic_failure()
        if (locked is None and dead_input and frames > 0
                and audio_pos >= DEAD_INPUT_MIN_S * SAMPLE_RATE):
            # VS-53 (owner ruling 2026-11-28, voxtype input_guard donor):
            # the recorder delivered frames but the source delivered
            # nothing — every sample at digital silence. A muted or
            # mis-routed default source is otherwise indistinguishable
            # from "the owner said nothing". One line, counts and device
            # only, no behavior change.
            device = default_source_name()
            secs = round(audio_pos / SAMPLE_RATE, 1)
            self._log(f"live capture: DEAD INPUT — {frames} frames over "
                      f"{secs} s, peak {peak}/32767: the source delivered "
                      f"no audio at all"
                      + (f" (device: {device})" if device else "")
                      + "; check `wpctl status` and the tray mute state")
            self._report_mic_failure()
            if self._dbg.enabled and self._sid:
                self._dbg.event("dead_input", sid=self._sid, frames=frames,
                                samples=audio_pos, peak=peak,
                                duration_s=secs, device=device)
        if locked is not None:
            # VS-13: the loop ended because the desktop locked, not because the
            # owner released the key — finish the kill-switch-shaped teardown
            # now that this thread is out of the frame loop.
            self._locked_abort(locked)

    def _emit_segment(self, g: str, samples: list[float],
                      b: SegmentBounds | None, why: str = "end_silence") -> None:
        """Debug-mode (HS-76.8) record of one completed segment: the VAD
        transition pair plus the exact engine-input audio as seg-<g>.wav —
        the "it heard it, why wrong" ground truth next to the continuous
        "why didn't it hear" tee. No bounds means a test-double VAD: there
        is nothing position-shaped to report, so the events are skipped
        (the frame tee already keeps the audio truth)."""
        if not (self._dbg.enabled and self._sid) or b is None:
            return
        self._dbg.event("vad_onset", sid=self._sid, g=g, sample=b.raw_start)
        self._dbg.event("vad_offset", sid=self._sid, g=g, sample=b.raw_end,
                        emitted=True, why=why)
        self._dbg.event("segment_emit", sid=self._sid, g=g,
                        start_sample=b.lo, end_sample=b.hi,
                        pad_applied=int(PAD_S * SAMPLE_RATE),
                        file=self._dbg.segment_file(g, pcm_int16(samples)))

    def _work(self) -> None:
        """Worker thread (the only one): queue -> [command gate] -> transcribe
        -> paste. None is the session's final sentinel; paste failures log
        count-only lines like the non-live path — a raising paste (degraded
        mode) falls back to the emit sink.

        Gate semantics: an engine raise (RuntimeError/ValueError) disables
        the gate for the rest of the session with ONE log line and the
        segment continues on the primary engine — a broken gate may slow a
        session down, never cost it a transcript. A gate text that the
        predicate matched is pasted as-is (the router re-matches it and
        fires the action); anything else the gate ever said is dropped
        right here and can never reach a paste."""
        try:
            while True:
                payload = self._q.get()
                if payload is None:
                    break
                samples, gctx, cand, bounds = payload  # segment floats + gate
                g = f"g{self._done_n}"  # consumed in emit order: the same g
                self._done_n += 1       # the reader assigned for these samples
                if cand is not None:
                    # energy rescue (HS-76.18): a raw-stream burst the VAD
                    # never claimed — gate decode ONLY, and every exit of
                    # _rescue_route is terminal for the candidate: it never
                    # reaches the transcription engine below.
                    if self._rescue_route(g, cand):
                        break  # kill switch stopped a routed rescue paste
                    continue
                dur = ((bounds[1] - bounds[0]) / SAMPLE_RATE
                       if bounds is not None else None)
                decision = decide.segment_route(
                    self._gate if self._gate_on() else None,
                    self._gate_match, gctx, dur, self._long_after_s,
                    overlap_delivered=(
                        dur is not None
                        and ((dur <= CommandGate.WORD_SPEECH_MAX_S
                              and self._overlaps_delivered(bounds))
                             or self._contained_delivered(bounds))))
                if decision.route == "command":
                    if self._killed:
                        # kill switch: nothing pastes after the kill
                        break
                    if self._dbg.enabled and self._sid:
                        # so deliver()'s route event carries this segment
                        self._dbg.context = {"sid": self._sid, "g": g}
                    try:
                        self._paste(decision.phrase)  # exact command phrase
                    except (RuntimeError, OSError) as e:
                        self._paste_fails += 1
                        self._log(f"live paste failed: {e}")
                        self._dbg.context = {}
                        self._emit(decision.phrase)
                    # routed: this segment never reaches the engine
                    continue
                if decision.reason == "delivered":
                    self._log(f"live segment {g} skipped "
                              f"(audio already delivered as command)")
                    if self._dbg.enabled and self._sid:
                        self._dbg.event("segment_skip", sid=self._sid, g=g,
                                        reason="delivered",
                                        start_sample=bounds[0],
                                        end_sample=bounds[1])
                    continue
                if decision.reason == "speech_mode":
                    self._log(f"live segment {g} gate skipped "
                              f"(speech mode, {dur:.2f} s of speech)")
                    if self._dbg.enabled and self._sid:
                        self._dbg.event("segment_skip", sid=self._sid,
                                        g=g, reason="speech_mode",
                                        start_sample=bounds[0],
                                        end_sample=bounds[1])
                elif decision.reason == "gate_disabled":
                    self._gate_off = True
                    self._log(f"command gate disabled ({decision.error})")
                text = ""
                failed = False
                t0 = time.monotonic()
                try:
                    text = self._eng.transcribe((SAMPLE_RATE, samples))
                except Exception as e:  # one bad segment must not end the session
                    failed = True
                    self._log(f"live transcribe failed: {e}")
                ms = round((time.monotonic() - t0) * 1000)
                if self._dbg.enabled and self._sid:
                    self._dbg.event("transcribe", sid=self._sid, g=g,
                                    ms=ms, chars=len(text), text=text)
                if not text:
                    if not failed:
                        # "heard nothing" made visible (owner 2026-11-23: the
                        # worst failure shape is an utterance vanishing
                        # silently). Counts and ms only — no audio, no text.
                        self._log(f"live segment: engine heard nothing "
                                  f"({len(samples)} samples, {ms} ms)")
                    continue  # the engine heard nothing in this segment
                if self._killed:
                    break  # kill switch: even a finished transcript is dropped
                self._dbg.context = {"sid": self._sid, "g": g}
                try:
                    self._paste(text + " ")  # trailing space joins utterances
                except (RuntimeError, OSError) as e:
                    self._paste_fails += 1  # counts only, never transcript bytes
                    self._log(f"live paste failed: {e}")
                    self._dbg.context = {}
                    self._emit(text)
        except BaseException as e:
            if self._dbg.enabled and self._sid:
                # The "goes silent mid-session" shape: an uncaught raise
                # kills this loop while the session stays open — the log
                # must show exactly that moment.
                self._dbg.event("worker_died", sid=self._sid, error=repr(e))
            raise
        finally:
            self._drain.set()

    def _rescue_route(self, g: str, cand) -> bool:
        """Worker side of one rescue candidate (HS-76.18): decode the raw
        burst through the command gate and nothing else. Returns True when
        the kill switch stopped a routed paste (the caller breaks the loop,
        exactly like a normal gate hit does).

        Every miss exit — gate unavailable, gate raise, empty/'[unk]'/
        no-match decode — logs a count-only line and a fired=false debug
        event and swallows the candidate. Unlike a normal segment, a
        rescue miss NEVER falls through to the transcription engine (this
        is audio nobody claimed: the gate decode is all it ever gets), and
        a gate raise disables the gate for the session like the normal
        path does — one log line, no per-candidate spam. A match routes
        EXACTLY like a normal gate hit: the matched MAP PHRASE is pasted
        (the router fires the command), the kill switch is honored, a
        failing paste falls back to the emit sink. A locked screen refuses the
        command like every other route (VS-13), and the delivered ledger stays
        untouched: nothing consumed that audio. The debug event carries
        that phrase on a hit — command text, never user audio content."""
        if not self._gate_on():
            self._log(f"live rescue: dropped ({len(cand.samples)} samples) "
                      "— command gate unavailable")
            self._rescue_event(g, reason="gate_off")
            return False
        try:
            burst_s = ((cand.burst_end_sample - cand.burst_start_sample)
                       / SAMPLE_RATE)
            gtxt = self._gate.text(list(cand.samples), burst_s)
        except (RuntimeError, ValueError) as e:
            self._gate_off = True  # permanent per session, like the gate hit
            self._log(f"command gate disabled "
                      f"({e.__class__.__name__}: {e})")
            self._rescue_event(g, reason="gate_error")
            return False
        if not self._gate_match(gtxt):
            stripped = normalize(str(gtxt)).strip()
            key = " ".join(w for w in stripped.split() if w != UNK)
            self._log(f"live rescue: no command match "
                      f"({len(cand.samples)} samples)")
            self._rescue_event(g, reason="empty" if not stripped
                               else ("unk" if not key else "no_match"))
            return False
        if self._killed:
            self._rescue_event(g, reason="killed")
            return True  # kill switch: nothing pastes after the kill
        # one-utterance-one-command between bursts (VS-100): the speech-
        # class release offers bursts back to back, so a multi-word
        # command spoken as two energy bursts can arrive twice — the
        # second window overlapping audio whose SAME phrase already
        # delivered is that command's repeat, not a new command.
        for fired_start, fired_stop, fired_phrase in self._rescue_fired:
            if (fired_phrase == gtxt
                    and cand.start_sample < fired_stop
                    and cand.stop_sample > fired_start):
                self._log("live rescue: dropped (same phrase already "
                          "delivered from overlapping audio)")
                self._rescue_event(g, reason="dup_phrase")
                return False
        if self._lock_gate is not None:
            # screen-lock guard (VS-13): a rescued command injects keystrokes
            # like any other route, so it passes the same decision. It runs
            # here — once the match has confirmed a command — so a missed
            # candidate never pays for the focused-window query.
            app = focused_window_class()
            allowed, reason = delivery_allowed(self._lock_gate, app)
            if not allowed:
                self._log(f"live rescue: command not sent — screen locked "
                          f"({reason})")
                self._locked_event("blocked", reason, "rescue", wm_class=app)
                return False
        self._rescue_event(g, fired=True, phrase=gtxt)
        # delivered ledger (see _rescue_delivered): the window this command
        # consumed — burst plus its ±0.5 s context — is now owned by the
        # command lane. The VAD's segment for the same word arrives next
        # and gets skipped in _work instead of pasting a second time.
        self._rescue_delivered.append((cand.start_sample, cand.stop_sample))
        self._rescue_fired.append((cand.start_sample, cand.stop_sample, gtxt))
        if self._dbg.enabled and self._sid:
            # so deliver()'s route event carries this segment
            self._dbg.context = {"sid": self._sid, "g": g}
        try:
            self._paste(gtxt)  # exact command phrase
        except (RuntimeError, OSError) as e:
            self._paste_fails += 1
            self._log(f"live paste failed: {e}")
            self._dbg.context = {}
            self._emit(gtxt)
        return False

    def _rescue_event(self, g: str, *, fired: bool = False,
                      reason: str | None = None,
                      phrase: str | None = None) -> None:
        """Debug-mode (HS-76.8) record of one rescue decode decision: fired
        plus the matched MAP PHRASE (command text, not user audio), or
        not-fired plus a reason token. Never audio, never transcript bytes;
        a disabled capture is a no-op."""
        if self._dbg.enabled and self._sid:
            self._dbg.event("rescue_decode", sid=self._sid, g=g,
                            fired=fired, reason=reason, phrase=phrase)


def emit_transcript(text: str) -> None:
    """Degraded-mode sink (no clipboard path). DESIGN.md invariant: transcripts
    are non-logged — but a systemd user unit sends stdout to the journal. So the
    text goes to a real TTY only; under the unit we log a pointer, never bytes."""
    if sys.stdout.isatty():
        print(text)
    else:
        print(f"voicectl.daemon: transcript suppressed ({len(text)} chars) — "
              "stdout is not a TTY (journal); fix the paste path or run in a terminal",
              file=sys.stderr)


def exec_restore_ms(config_path: Path | None = None) -> int:
    """[exec] restore_ms: how long paste_text waits after Ctrl+V before putting
    the previous clipboard back (the paste target fetches the selection during
    that window). RESTORE_MS (the executor's own default) when the key is absent."""
    table = load_table("exec", config_path)
    return int(table.get("restore_ms", RESTORE_MS))


def exec_paste_keys(config_path: Path | None = None) -> tuple[str, dict[str, str]]:
    """[exec] paste_keys + [exec].paste_keys_by_class: the global paste chord
    and per-app overrides keyed by WM_CLASS class, merged over the text
    executor's built-ins (PASTE_KEYS / PASTE_KEYS_BY_CLASS). Every value is
    parse-validated here — a chord typo fails at startup like a [ptt] one,
    not silently mid-dictation. Returns (chord, overrides)."""
    table = load_table("exec", config_path)
    chord = str(table.get("paste_keys", PASTE_KEYS))
    user = table.get("paste_keys_by_class", {})
    if not isinstance(user, dict):
        raise ValueError("[exec].paste_keys_by_class must be a table of "
                         'class = "chord" entries')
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
    """[exec] paste_gate (VS-7, decision-18; values per VS-82, owner ruling
    2026-12-12): the dictation paste policy — "off" (default: the focus gate
    is never consulted, dictation pastes directly) or "on" (the full VS-7/
    VS-68 lane: paste ONLY on a positive focused-editable verdict, a definite
    negative refuses visibly, an UNKNOWN caret arms the confirmation panel).
    Recorded risk of the default: a dictation aimed at an app whose focus
    reads unwritable or unknown pastes wherever the keys land — accepted by
    the owner knowingly. "block" — the word shipped before VS-82 — stays
    accepted as a synonym of "on": an installed host config that opted into
    the gate must keep starting after the update. An unknown value raises at
    startup, the same fail-loud rule as a [ptt].mode typo: a security gate
    silently ignored is a security gate not working."""
    table = load_table("exec", config_path)
    value = str(table.get("paste_gate", "off")).strip().lower()
    if value == "block":  # the pre-VS-82 word for "on" (VS-7, decision-18)
        value = "on"
    if value not in ("off", "on"):
        raise ValueError("[exec].paste_gate must be \"on\" or \"off\" "
                         f"(got {value!r})")
    return value


def exec_paste_gate_allow(config_path: Path | None = None) -> frozenset[str]:
    """[exec] paste_gate_allow (owner ruling 2026-12-08): list of app ids
    that force-allow the dictation paste while paste_gate = on — the
    escape hatch for the roles the built-in ladder refuses (role
    'terminal'). A listed id pastes whenever the cached focus object
    reports STATE_FOCUSED (a password field refuses BEFORE any allow-list
    effect). Ids resolve through identity.match — exact lower-cased id,
    then reverse-DNS short name — the same resolution the paste-chord
    tables use, so "org.kde.konsole" hits on both stacks. DEFAULT (key
    absent) = ["org.kde.konsole"]: konsole ships allowed, the stopgap
    until a better terminal mechanism is designed. A non-list or a
    non-string entry raises at startup, the same fail-loud rule as a
    [ptt].mode typo."""
    table = load_table("exec", config_path)
    raw = table.get("paste_gate_allow",
                    sorted(focusgate.DEFAULT_ALLOW_APPS))
    if not isinstance(raw, (list, tuple)):
        raise ValueError("[exec].paste_gate_allow must be a list of app-id "
                         f"strings (got {raw!r})")
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("[exec].paste_gate_allow must hold only "
                             f"non-empty strings (got {item!r})")
    return frozenset(item.strip() for item in raw)


def exec_confirm(config_path: Path | None = None) -> tuple[bool, float]:
    """[exec] confirm + confirm_timeout_s (VS-68, decision-23): the
    destructive-action confirmation lane. `confirm` is "on" (default) or
    "off"; on, a tier-2 destructive action (a blocklisted element name, a map
    entry flagged `confirm = true`, a paste on an UNKNOWN caret) is shown on
    screen and fired only by a spoken confirmation; off, that tier fires on
    first contact — the deliberate content of the opt-out, and the never-permit
    catalog stays refused either way. `confirm_timeout_s` is the armed window in
    seconds (default 10, floor 1: a window nobody can answer inside is a typo).
    An unknown value or a non-number raises at startup, the same fail-loud rule
    as a [ptt].mode typo — a safety gate silently ignored is a gate not
    working."""
    table = load_table("exec", config_path)
    value = str(table.get("confirm", "on")).strip().lower()
    if value not in ("on", "off"):
        raise ValueError("[exec].confirm must be \"on\" or \"off\" "
                         f"(got {value!r})")
    raw = table.get("confirm_timeout_s", confirm.DEFAULT_TIMEOUT_S)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("[exec].confirm_timeout_s must be a number of seconds "
                         f"(got {raw!r})")
    return value == "on", max(confirm.MIN_TIMEOUT_S, float(raw))


def delivery_backend(config_path: Path | None = None) -> str:
    """[delivery].backend (VS-14): how the `keys` executor delivers chords
    — "xdotool" (the default, X11) or "uinput" (kernel virtual keyboard,
    works under Wayland, see uinput.py). An unknown value raises at startup,
    the same fail-loud rule as a [ptt].mode typo: which backend injects the
    keys must never be silently ignored."""
    table = load_table("delivery", config_path)
    return executors.delivery_backend(str(table.get("backend", "xdotool")))


def exec_command_map_path(config_path: Path | None = None) -> Path:
    """[exec].command_map: the command-map TOML (HS-76.3). Relative values
    resolve against the repo root; the default is grammar/commands.toml —
    and an absent file is the empty map: commands off, paste-only daemon."""
    value = load_table("exec", config_path).get("command_map")
    if value is not None:
        p = Path(str(value)).expanduser()
        return p if p.is_absolute() else REPO_ROOT / p
    return REPO_ROOT / "grammar" / "commands.toml"


def debug_config(config_path: Path | None = None) -> tuple[bool, int]:
    """[debug] enabled + chunk_s (HS-76.8): the debug capture is off unless
    the TOML or --debug turns it on. chunk_s is the continuous-audio WAV
    rotation step in seconds — small enough that a crash loses at most one
    open chunk, big enough that a session is a handful of files."""
    table = load_table("debug", config_path)
    chunk_s = table.get("chunk_s", 300)
    if not isinstance(chunk_s, int) or chunk_s < 1:
        raise ValueError("[debug].chunk_s must be a positive integer (seconds)")
    return bool(table.get("enabled", False)), int(chunk_s)


def denoise_config(config_path: Path | None = None) -> tuple[bool, float]:
    """[denoise] enabled + agc_target_dbfs (HS-76.11): the optional cleanup
    stage (noise-floor gate + ratio-preserving AGC, denoise.py) is off unless
    the TOML turns it on — flag default OFF means today's byte-identical
    frame path. agc_target_dbfs is the AGC loudness target in dBFS
    (default -14.0). Clamped into AGC_TARGET_RANGE (-24..-6) — same
    bound-the-footgun rule as [ptt].vad_threshold: below -24 the stage
    boosts a silent mic into noise, above -6 speech lands in the limiter.
    A non-numeric value raises rather than guessing."""
    table = load_table("denoise", config_path)
    target = table.get("agc_target_dbfs", DEFAULT_AGC_TARGET_DBFS)
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("[denoise].agc_target_dbfs must be a number (dBFS)")
    return (bool(table.get("enabled", False)),
            float(min(max(float(target), AGC_TARGET_RANGE[0]),
                      AGC_TARGET_RANGE[1])))


def commands_rescue_config(
        config_path: Path | None = None) -> tuple[bool, float, float]:
    """[commands] energy_rescue + rescue_min_snr_db (HS-76.18): the trial
    energy catcher (rescue.py) that runs the command gate on raw-stream
    bursts the VAD never claimed. Default ON (trial ruling) — set
    energy_rescue = false for the byte-identical pre-rescue behavior.
    rescue_min_snr_db is the burst threshold above the rolling p20 noise
    floor, clamped into RESCUE_MIN_SNR_RANGE (4..16 dB).
    rescue_offer_delay_s is the minimum hold before offering a closed
    candidate, clamped into RESCUE_OFFER_DELAY_RANGE (0..2 s, default 0.5 —
    the VS-3.19 audit halved the fixed 1.0 s once held_s/released_by showed
    the veto, not the floor, is what releases offers). Validation follows
    the [ptt] style: a wrong type raises at startup, and a boolean is not a
    number."""
    table = load_table("commands", config_path)
    on = table.get("energy_rescue", True)
    if not isinstance(on, bool):
        raise ValueError("[commands].energy_rescue must be a boolean")
    snr = table.get("rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB)
    if isinstance(snr, bool) or not isinstance(snr, (int, float)):
        raise ValueError("[commands].rescue_min_snr_db must be a number (dB)")
    delay = table.get("rescue_offer_delay_s", DEFAULT_RESCUE_OFFER_DELAY_S)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)):
        raise ValueError("[commands].rescue_offer_delay_s must be a number (s)")
    return (bool(on),
            float(min(max(float(snr), RESCUE_MIN_SNR_RANGE[0]),
                      RESCUE_MIN_SNR_RANGE[1])),
            float(min(max(float(delay), RESCUE_OFFER_DELAY_RANGE[0]),
                      RESCUE_OFFER_DELAY_RANGE[1])))


def _atspi_capture(dbg, trace: dict, app: str | None,
                   error: str | None = None) -> None:
    """Land one named-activation command in the debug capture (VS-24, owner
    ruling 2026-11-28: the whole decision must be reconstructable from the
    capture, not from a bench run). Called only when debug mode is on, with
    the dict `executors._run_atspi` filled.

    Two artifacts, one directory. `atspi-<sid>-<g>.jsonl`: a header line with
    what the walk saw (the bus applications that matched the focused identity,
    their states, which one won and why, the window that was picked) and what
    the resolver did (query, normalization, alias, rung, matches), then one
    line per interactive element in the `bench/probe_atspi.py --dump-nodes`
    schema — so the very tree this decision was made from replays through
    `bench/bench_atspi_resolve.py`. The header self-dates (`ts`, ISO-8601 with
    offset) because the fade experiment times tree staleness across utterances,
    and carries `docs`: which page each walked window shows, per
    `AtspiHub.interactive`'s trace. And one `atspi` event line: the counts,
    the verdict, and the file name. A dump write that fails leaves `file` out
    of the event; the line itself still lands (`DebugLog.write_text` never
    raises). Element names are the app's words; the argument is transcript
    content and stays on the debug surface, never in the journal."""
    nodes = trace.get("nodes") or []
    resolution = {k: trace[k] for k in ("query", "normalized", "alias", "rung",
                                        "role_filter", "matches")
                  if k in trace}
    verdict = trace.get("verdict") or "ERROR"
    detail = trace.get("detail") or (error or "no outcome recorded")
    sid = dbg.context.get("sid") or dbg.sid or "s0"
    g = dbg.context.get("g", "-")
    header = {"kind": "atspi-dump",
              # ISO-8601 local with offset: the sidecar has to be datable on
              # its own — the fade experiment measures a tree going stale
              # between two utterances, and both files are in the session.
              "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
              "identity": trace.get("identity"),
              "app": app, "candidates": trace.get("candidates", []),
              "picked_frame": trace.get("picked_frame", ""),
              "frames": trace.get("frames", []),
              "pages": trace.get("pages", []),
              "docs": trace.get("docs", []),
              # VS-47: the visibility gate must show it is working OR failing —
              # prune counts what it dropped and gate names the signal that
              # judged this walk ("unavailable" with non-zero counts is a bug
              # report, not a clean run).
              "prune": trace.get("prune", {}), "gate": trace.get("gate", ""),
              # Which namespace answered the state-constant lookup, or
              # "unknown": without it a capture full of `no-states-fallback`
              # cannot say whether the resolver found nothing or was never
              # asked (VS-45).
              "states_api": trace.get("states_api", ""),
              "helper_restarts": trace.get("helper_restarts", 0),
              "walked": trace.get("walked", 0), "nodes": len(nodes),
              "truncated": trace.get("truncated", False),
              "ms": trace.get("ms", 0), "resolution": resolution,
              "verdict": verdict, "detail": detail}
    # bus_apps: the whole bus as seen, only when nothing matched (VS-49) —
    # conditional like the others, so a matched walk's header stays minimal.
    for key in ("action", "action_index", "helper_error", "chips_error",
                "title_refreshed", "bus_apps", "bus_apps_total",
                "role_read_errors",
                # VS-25.1: the open lane — which count gated Return, whether
                # the key went, and if not, why.
                "selection_count", "key", "open_note",
                # VS-8: the rect space must be datable from the capture —
                # which nodes carried rects, and what shift (if any) moved
                # them into screen space. Absent on a host capture meant
                # the fix's own evidence was thrown away (2026-12-09).
                "rects", "rect_translation",
                # The placed chip payload (num,label,x,y per chip): the
                # capture must be able to say where the chips went.
                "chips",
                # VS-78: what each chip numbers (num/role/name per chip,
                # chip order) — the capture-side answer to "which number
                # is my tab".
                "tagged"):
        if key in trace:
            header[key] = trace[key]
    if error:
        header["error"] = error
    lines = [json.dumps(header, default=str)]
    lines += [json.dumps(n, default=str) for n in nodes]
    name = dbg.write_text(f"atspi-{sid}-{g}.jsonl", "\n".join(lines) + "\n")
    fields = {"app": app, "query": resolution.get("normalized"),
              "verdict": verdict, "nodes": len(nodes),
              "walked": trace.get("walked", 0), "ms": trace.get("ms", 0),
              "truncated": trace.get("truncated", False), "detail": detail}
    # VS-25.1: the atspi event line alone must answer whether a selection
    # click opened its row: selection_count is what the readback said,
    # key names the pressed key ("Return") or null, open_note the skip
    # reason or null. Conditional, like the header copy: a click that
    # never entered the open lane adds no keys.
    for key in ("selection_count", "key", "open_note"):
        if key in trace:
            fields[key] = trace[key]
    if name:
        fields["file"] = name
    dbg.event("atspi", **fields)


# VS-4.4 (owner ruling 2026-12-13, Windows Voice Access parity): the three
# router modes, switchable by saying their names from any mode. Deliberately
# spelled `router_mode`, never bare `mode` — [ptt].mode, the debug
# session_open field, and the hint session are already taken names.
ROUTER_MODES = ("command", "default", "dictation")


class RouterMode:
    """The daemon's one router-mode state: "command" (a map miss is logged
    only), "default" (hit fires, miss pastes — today's shipped behavior and
    the mode at every daemon start), "dictation" (router off, everything
    typed literally). A mutable holder because deliver, the live command
    gate and the tray all read the same truth, set only by the reserved
    switch phrases."""

    __slots__ = ("value",)

    def __init__(self, value: str = "default") -> None:
        self.value = value


def make_deliver(cmap: CommandMap, restore_ms: int, paste_keys: str,
                 paste_keys_by_class: dict[str, str],
                 dbg: DebugLog | None = None,
                 lock_gate: LockGate | None = None,
                 backend: str = "xdotool",
                 keyboard: VirtualKeyboard | None = None,
                 clipboard: str = "xclip",
                 paste_gate: focusgate.FocusGate | None = None,
                 confirm_gate: confirm.ConfirmGate | None = None,
                 router_mode: RouterMode | None = None,
                 on_mode: Callable[[str], None] | None = None
                 ) -> Callable[[str], None]:
    """Route one finished utterance (DESIGN.md pipeline 5): a mapped phrase
    fires its action, anything else is dictation — pasted as usual, or typed
    character by character while kwin's overview effect is open (its search
    field takes keystrokes, not the paste chord). The pre-router behavior,
    reached whenever the map misses (which is normal: an empty map matches
    nothing). One exception (ruling 2026-11-25): while the overview is open
    the Konsole launch never fires — the utterance takes the dictation route
    and types itself into the overview's search field.

    A command that matched but failed to execute logs loudly and consumes
    the utterance: no emit-sink fallback (the raised-then-emitted path is
    for paste failures) and never a paste fallback either — a failed
    "page down" must not silently turn into dictated prose. The raised
    exception therefore only ever means "the paste path failed".

    Router modes (VS-4.4): the three mode names are reserved commands,
    recognized from every mode and never passed through as text.
    "command mode" turns the miss lane into a log-only refusal, "dictation
    mode" turns every OTHER hit into a miss (typed literally, like any
    dictation), "default mode" is the behavior described above — and the
    mode at every daemon start. Without a router_mode holder the miss lane
    is exactly the pre-VS-4.4 route, which is what every existing caller
    and test gets.

    In debug mode every route lands in the session's events.jsonl (HS-76.8);
    sid/g come from dbg.context, set by the caller that owns the segment.

    Screen-lock guard (VS-13): with a LockGate wired, the utterance is checked
    against the cached screen-lock state and the focused window BEFORE anything
    touches X — no key injection, no paste chord, no clipboard write — and the
    reading is reused below as the app class, so a guarded utterance costs one
    focus query, not two. Refusing is silent-but-logged and consumes the
    utterance: like a failed command there is no emit-sink fallback, because a
    transcript must not reach the journal either. lock_gate=None (the default,
    what every existing test passes) leaves the route unguarded.

    Key delivery (VS-14): backend/keyboard are passed straight to
    executors.run for the `keys` action; the defaults keep the xdotool
    path, so hand-built callers need no change. Clipboard and injection
    (VS-32): the startup clipboard_tool() decision arrives as `clipboard`
    and reaches paste_text; `keyboard` also drives the paste chord and the
    overview typing when present. Both defaults keep the X11 route exactly
    as before for hand-built callers.

    Confirmation lane (VS-68, decision-23): with a ConfirmGate wired the
    utterance is offered to the gate BEFORE the router, so while an arm is
    live the confirmation words are its alone — `yes` fires the STORED action
    (after revalidating an AT-SPI element), `no` clears it, and any other
    utterance clears the arm and is then routed normally. Outside an armed
    window the gate answers None for everything: those words stay prose and
    nothing in the map resolves them. A tier-2 action is stored and shown
    instead of executed — a map entry flagged `confirm = true`, an atspi name
    the blocklist claims (`executors` raises `atspi.ConfirmRequired` with the
    resolved element), and a dictation paste on an UNKNOWN caret verdict.
    `confirm_gate=None` (what every existing caller passes, and what
    `[exec] confirm = off` produces) leaves these routes as they were.

    Disambiguation dialogue (VS-58): after the router has resolved the
    utterance, a live PICK-mode hint session (executors.hint_session) takes
    precedence over the dictation route — see the branch below `match_prefixed`
    for what counts as an answer and what counts as "another utterance". The
    chips themselves are the prompt, so this lane adds no spoken sentence and
    never echoes what was said."""
    if dbg is None:
        dbg = DebugLog(enabled=False)

    # -- the two things a route can do (VS-68: both are also the confirmation
    # lane's stored actions, so the direct and the confirmed path cannot
    # drift apart) ----------------------------------------------------------
    def run_command(cmd: Command, app: str | None, arg: str | None) -> None:
        """Execute one routed command: the executors call, the atspi debug
        capture, the loud line. `atspi.ConfirmRequired` passes through — that
        is the confirmation lane's signal, not a failure. Every other raise is
        reported here and consumed (no paste fallback, as always)."""
        # The target shown in the loud line is resolved by text.chord_for_app
        # — the VERY function executors.run applies to the keystroke (map
        # `in` table, exact lower-cased identity then the reverse-DNS short
        # name), so line and chord cannot disagree (b17 x11 repro 2026-12-11:
        # KWin pushes 'org.kde.konsole' on both stacks; an exact-only match
        # printed the default while the executor fired the override).
        target = chord_for_app(app, cmd.target, cmd.in_)
        # The argument never reaches a log line or an event: it is transcript
        # content (AGENTS.md #3), while cmd.raw/target are reviewed map
        # config. What got fired is reported by the executor, in element
        # names — the app's words, not the speaker's. Debug mode is the one
        # surface the owner asked to be able to reconstruct an atspi decision
        # from (ruling 2026-11-28), so the atspi lane alone gets a trace dict,
        # which becomes one event plus one node dump when the command ends.
        trace: dict | None = {} if (dbg.enabled
                                    and cmd.action == "atspi") else None
        try:
            executors.run(cmd, app, backend=backend, keyboard=keyboard,
                          arg=arg, trace=trace)
        except atspi.ConfirmRequired:
            if trace is not None:
                _atspi_capture(dbg, trace, app)
            raise
        except Exception as e:  # RuntimeError/ValueError from the executors
            if trace is not None:
                _atspi_capture(dbg, trace, app,
                               error=f"{e.__class__.__name__}: {e}")
            dbg.event("deliver", route="command", cmd=cmd.raw,
                      action=cmd.action, target=target, app=app,
                      error=f"{e.__class__.__name__}: {e}")
            print(f"voicectl.daemon: command {cmd.raw!r} -> {cmd.action} "
                  f"FAILED: {e.__class__.__name__}: {e}", file=sys.stderr)
            return
        if trace is not None:
            _atspi_capture(dbg, trace, app)
        dbg.event("deliver", route="command", cmd=cmd.raw, action=cmd.action,
                  target=target, app=app)
        print(f"voicectl.daemon: command {cmd.raw!r} -> {cmd.action} {target}"
              + (f" (app {app})" if cmd.in_ else ""), file=sys.stderr)

    def run_paste(text: str, app: str | None) -> None:
        """The dictation paste exactly as the pre-VS-68 route ran it: clipboard
        write, chord, restore, event, line. A raise means the paste path
        failed, and it propagates as it always did. VS-32 threading, one
        exception: with both defaults (xclip, no uinput keyboard) paste_text is
        reached with exactly the pre-VS-32 kwargs — the existing overview suite
        pins that call byte-identically, and the callee's own defaults are the
        very same values, so nothing is lost by not restating them."""
        vs32 = {} if (clipboard, keyboard) == ("xclip", None) else {
            "clipboard": clipboard, "keyboard": keyboard}
        paste_text(text, restore_ms=restore_ms, paste_keys=paste_keys,
                   paste_keys_by_class=paste_keys_by_class, **vs32)
        dbg.event("deliver", route="paste", app=app,
                  overview=text_probe_status())
        print(f"voicectl.daemon: pasted {len(text)} chars "
              f"(clipboard restored after {restore_ms} ms)", file=sys.stderr)

    # -- the arm paths (VS-68, decision-23) ----------------------------------
    def arm_command(cmd: Command, app: str | None, arg: str | None) -> None:
        """Store and show a `confirm = true` map entry. The confirmation
        re-runs this exact routed command against the app that was focused
        when the phrase was spoken."""
        target = chord_for_app(app, cmd.target, cmd.in_)
        confirm_gate.arm(label=cmd.say, kind="command", app=app or "",
                 log_line=f"command {cmd.raw!r} -> {cmd.action} {target}",
                 action=f"Run {cmd.raw!r}",
                 target=f"{app or '<no focused app>'} — {cmd.action} "
                        f"{target}",
                 fire=lambda: run_command(cmd, app, arg))

    def arm_click(req: atspi.ConfirmRequired, app: str | None) -> None:
        """Store and show a resolved element the blocklist claims. The
        confirmation fires THAT element after re-reading its name and role
        through the stored handle: a confirmation never fires a substitute."""
        node = req.node

        def revalidate() -> str | None:
            hub = executors.get_hub()
            state = hub.node_state(node) if hub is not None else None
            if state is None:
                return (f"the element shown ({node.name!r}) is gone or "
                        "unreadable")
            name, role = state
            if (name, role) != (node.name, node.role):
                return (f"the element shown is now {name!r} ({role}), was "
                        f"{node.name!r} ({node.role})")
            return None

        confirm_gate.arm(label=req.word, kind="click", app=app or "",
                 log_line=f"{node.name!r} ({node.role}) [{node.path}]",
                 action=f"Click {node.name!r} ({node.role})",
                 target=f"{app or '<no focused app>'}",
                 revalidate=revalidate,
                 fire=lambda: executors.fire_confirmed(node,
                                                       keyboard=keyboard))

    def arm_paste(text: str, app: str | None, why: str) -> None:
        """Store and show a dictation paste the paste gate could not place
        (UNKNOWN caret). Counts only: the panel names the app and how many
        characters, never what they are."""
        confirm_gate.arm(label="paste", kind="paste", app=app or "",
                 chars=len(text),
                 log_line=f"paste {len(text)} chars into "
                          f"{app or '<no focused app>'} (caret unknown)",
                 action=f"Paste {len(text)} characters",
                 target=f"{app or '<no focused app>'} — {why}",
                 fire=lambda: run_paste(text, app))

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
        if confirm_gate is not None and locked_reason is None:
            # VS-68 before the router: with an arm live this utterance belongs
            # to the confirmation lane, which answers for YES, the shown
            # phrase, NO, and (by clearing itself) anything else. A None here
            # is the normal answer — no arm is up, so the confirmation words
            # resolve to nothing and the utterance routes as always.
            outcome = confirm_gate.handle(text)
            if outcome in (confirm.FIRE, confirm.CANCEL):
                return
        # The routing rules — router modes, the dictation demotion, the
        # console decline, argument capture, the disambiguation dialogue,
        # the command-mode refusal — are decide.utterance_route, the same
        # function the corpus runner imports to grade recorded audio.
        # Everything below is effect: report, state, paste, execute.
        decision = decide.utterance_route(
            text, cmap,
            router_mode.value if router_mode is not None else None,
            locked=locked_reason is not None,
            overview_open=overview_active,
            hint_dialogue_open=lambda: (
                (s := executors.hint_session()) is not None
                and s.mode == executors.PICK_MODE))
        if decision.kind == "blocked":
            if dbg.enabled:
                dbg.event("locked", action="blocked", reason=locked_reason,
                          route="command" if cmap.match(text) is not None
                          else "dictation",
                          poll=lock_gate.is_locked(), wm_class=app)
            print(f"voicectl.daemon: utterance NOT sent — screen locked "
                  f"({locked_reason})", file=sys.stderr)
            # Fail closed (VS-68): an arm the speaker cannot confirm in
            # person — or a surface behind the locker — is no arm.
            if confirm_gate is not None:
                confirm_gate.cancel("screen locked")
            return
        if decision.kind == "mode":
            # VS-4.4 reserved switch: recognized from every mode and never
            # passed through as text (decide routes it before any demotion,
            # so the names keep working where the router is otherwise off).
            # Daemon-owned state: no executor, no subprocess (executors.run
            # refuses the action by contract).
            cmd, name = decision.command, decision.mode
            if name not in ROUTER_MODES:
                # A typo'd map row: loud and consumed like any failed
                # command — never a silent fall-through to the prior mode.
                dbg.event("deliver", route="router_mode", cmd=cmd.raw,
                          target=name, error=f"unknown mode {name!r}")
                print(f"voicectl.daemon: mode switch to {name!r} FAILED — "
                      "not a router mode (command|default|dictation)",
                      file=sys.stderr)
                return
            if confirm_gate is not None:
                # An armed destructive command must not survive the speaker
                # moving the ground under it: the mode switch takes the arm
                # down (decision-23's "anything else clears" rule, named).
                confirm_gate.cancel("router mode switch")
            if router_mode is not None:
                router_mode.value = name
            if on_mode is not None:
                on_mode(name)
            dbg.event("deliver", route="router_mode", cmd=cmd.raw,
                      action="mode", target=name)
            print(f"voicectl.daemon: router mode -> {name}", file=sys.stderr)
            return
        if decision.demoted is not None:
            # Dictation mode: the router is off — even a reviewed map phrase
            # is words now ("scroll down" types its letters).
            dbg.event("deliver", route="router_off",
                      cmd=decision.demoted.raw,
                      action=decision.demoted.action,
                      target=decision.demoted.target)
        if decision.declined is not None:
            # Ruling 2026-11-25: a new Konsole must never open on top of the
            # open overview — decline the match and let the dictation route
            # below type the utterance into the overview's search field.
            dbg.event("deliver", route="command_declined",
                      cmd=decision.declined.raw,
                      action=decision.declined.action,
                      target=decision.declined.target,
                      overview=text_probe_status())
            print(f"voicectl.daemon: overview open — command "
                  f"{decision.declined.raw!r} declined, dictated to the "
                  "search field instead", file=sys.stderr)
        if decision.hint_dismiss:
            # A number must never fire an element the screen no longer
            # shows: the dialogue's chips come down before anything else
            # routes (names the reason, never the words said).
            executors.dismiss_hint_session("another utterance")
        if decision.kind == "refuse":
            # Command mode (VS-4.4): a map miss is LOGGED ONLY — never
            # typed, never pasted, and no overview keystroke either. The
            # hands-free-browsing safety mode: a mis-heard phrase has no
            # path to any app. The utterance is consumed, and no line or
            # event carries the words said (AGENTS.md #3).
            if not focus_read:
                app = focused_window_class()
            dbg.event("deliver", route="dictate_refused", app=app,
                      reason=decision.reason)
            print("voicectl.daemon: utterance NOT dictated — command "
                  "mode (miss logged only)", file=sys.stderr)
            return
        cmd = decision.command
        arg = decision.arg    # the argument of an `args = true` command
        ov = decision.overview_open
        if cmd is None:
            # One overview probe per dictation (the console decline above
            # reuses its outcome); it and the focused window class land in
            # the debug event, so a field session where text vanished is
            # diagnosable from events.jsonl alone.
            if ov is None:
                ov = overview_active()
            if not focus_read:  # the guard above already looked, once
                app = focused_window_class()
            if ov:
                # kwin's overview is open: the paste chord never reaches its
                # search field, keystrokes do — type instead of paste. The
                # search box gets the NAME: trailing " ." or "," from the
                # transcript would filter every window title out.
                search = search_text(text)
                if not search:
                    dbg.event("deliver", route="type", app=app,
                              overview=text_probe_status(),
                              error="pure punctuation — nothing to search")
                    print("voicectl.daemon: overview dictation was pure "
                          "punctuation — nothing typed", file=sys.stderr)
                    return
                if search != text:
                    dbg.event("deliver", route="type_trimmed")
                text = search
                try:
                    type_text(text, keyboard=keyboard)
                except Exception as e:
                    dbg.event("deliver", route="type", app=app,
                              overview=text_probe_status(),
                              error=f"{e.__class__.__name__}: {e}")
                    raise
                dbg.event("deliver", route="type", app=app,
                          overview=text_probe_status())
                print(f"voicectl.daemon: typed {len(text)} chars into the open "
                      "overview (kwin effect detected)", file=sys.stderr)
                return
            # Paste gate (VS-7, decision-18; VS-82 default off): with the
            # gate wired ([exec] paste_gate = on) the dictation paste needs a
            # POSITIVE focused-editable verdict — a keep-last cache read,
            # never a D-Bus round trip here. Every other answer (no focus
            # event, stale cache, app off the a11y bus, password field,
            # non-editable role, listener down) refuses: one visible stderr
            # line naming the reason, the utterance consumed, and NOTHING
            # touched — no clipboard write, no paste chord (the
            # save/restore invariant stays intact because nothing fires).
            # The command routes above and the overview typing below never
            # consult the gate: keys/kde/launch executors are not the paste
            # path (ruling 2026-12-08).
            if paste_gate is not None:
                if not focus_read:
                    app = focused_window_class()
                    focus_read = True
                gate_ok, gate_why = paste_gate.check(app)
                if not gate_ok:
                    # The ask tier (VS-68 AC #5, decision-23 #6): an UNKNOWN
                    # caret is the one refusal worth asking about, so it arms
                    # the same confirmation panel — the paste shown by app and
                    # character COUNT, never content. A definite verdict (not
                    # editable, password) stays the refusal above: confirming
                    # does not change what the focused object is.
                    if (confirm_gate is not None
                            and focusgate.is_unknown_verdict(gate_why)):
                        arm_paste(text, app, gate_why)
                        return
                    dbg.event("deliver", route="paste_refused", app=app,
                              reason=gate_why)
                    print(f"voicectl.daemon: dictation NOT pasted — paste "
                          f"gate: {gate_why}", file=sys.stderr)
                    return
            run_paste(text, app)
            return
        if not focus_read:  # the guard above already looked, once
            app = focused_window_class()
        if cmd.confirm and confirm_gate is not None:
            # Tier 2 by declaration (decision-23 #1): the reviewed entry says
            # it is destructive, so the first utterance shows it and the
            # confirmation runs it. With [exec] confirm = off there is no gate
            # and the entry fires as any other command.
            arm_command(cmd, app, arg)
            return
        try:
            run_command(cmd, app, arg)
        except atspi.ConfirmRequired as req:
            # Tier 2 by name: the atspi lane resolved the spoken name to ONE
            # element the blocklist claims and handed it over un-fired.
            arm_click(req, app)

    return deliver


def _flat(msg: object) -> str:
    """One log line per warning: pynput's X diagnostic spans several lines, and a
    multi-line entry buries every line after its own first."""
    return " ".join(str(msg).split())


def mute_capture(alias: str = DEFAULT_AUDIO_SOURCE) -> None:
    """Kill switch, part one: mute the mic (safety invariant — the mic is muted
    outside active sessions, and the switch is one hotkey away).

    The target is PipeWire's default *source* because that is the node
    pw-record captures: host-profile.md §Audio says the default source is the
    owner's `USB Microphone Analog Stereo` STT mic. The onboard ALC897 source
    is already muted, and the ALC897 output carries Firefox/mpv — muting that
    would silence the desktop while leaving the mic live. The alias resolves
    through WirePlumber, so the mute keeps working if the default changes."""
    try:
        subprocess.run(["wpctl", "set-mute", alias, "1"], check=False)
    except OSError as e:  # wpctl absent (a container without pipewire)
        print(f"voicectl.daemon: could not run wpctl to mute capture: {e}", file=sys.stderr)


def default_source_name() -> str:
    """Human name of the current default capture source for the dead-input
    log (VS-53) — "" on any failure: a container without pipewire must not
    turn one diagnostic into two. Only ever called on the dead path, so the
    two wpctl round trips cost a normal session nothing."""
    try:
        got = subprocess.run(["wpctl", "get-default", "audio.source"],
                             capture_output=True, text=True, timeout=1.0)
        node = got.stdout.strip().split(":", 1)[0].strip()
        if not node:
            return ""
        info = subprocess.run(["wpctl", "info", node], capture_output=True,
                              text=True, timeout=1.0)
        for line in info.stdout.splitlines():
            line = line.strip()
            if line.startswith(("node.description = ", "media.name = ")):
                _, _, rest = line.partition('"')
                name = rest.split('"', 1)[0]
                if name:
                    return name
        return node  # a numbered id still beats naming nothing
    except (OSError, subprocess.TimeoutExpired):  # wpctl absent (a container
        return ""                               # without pipewire) or hung


def _start_tray(name: str, on_kill, on_toggle=None):
    """The tray (Tray(name, on_kill, on_toggle) with start()/set_state()/
    stop()). Imported and started here, lazily and guarded: a tray library
    or a session bus can be missing (dev container, ssh) and an indicator
    that cannot draw must not take the dictation pipeline down with it.
    on_toggle (VS-38) is the daemon's shared sync_toggle — the menu's
    "Toggle voice input" item runs it on the tray loop thread."""
    try:
        from .tray import Tray
        tray = Tray(name, on_kill, on_toggle)
        tray.start()
    except Exception as e:  # missing module, no D-Bus, bad icon theme — degrade once
        print(f"voicectl.daemon: no tray indicator ({e.__class__.__name__}: {_flat(e)}) — "
              "capture state prints to stderr instead", file=sys.stderr)
        return None
    if not getattr(tray, "live", True):
        print("voicectl.daemon: tray has no session bus, it is a stderr-only backend — "
              "capture state is on stderr", file=sys.stderr)
    return tray


def startup_diagnostics() -> None:
    """Which interpreter is running and what the engines can actually load here —
    one line per engine, ready or unavailable with the fix named. Owner host
    2026-11-22: a venv rebuild silently dropped the whole engine stack under the
    same start command and nothing in the output said which python was in play.
    Metadata only (names, paths, import presence): no audio, no transcripts."""
    print(f"voicectl.daemon: interpreter {sys.executable} (prefix {sys.prefix})",
          file=sys.stderr)
    for name in sorted(ENGINES):
        why = ENGINES[name].missing_reason()
        if why is None:
            print(f"voicectl.daemon: engine {name}: ready", file=sys.stderr)
        else:
            print(f"voicectl.daemon: engine {name}: unavailable ({why})",
                  file=sys.stderr)


def make_command_gate(profile, cmap: CommandMap) -> CommandGate | None:
    """Warm the vosk command gate (README §Commands) armed with the map's
    phrases, or return None after one visible line — never fatal: dictation
    must survive a broken command lane.

    The phrases arm the restricted grammar: the decoder's vocabulary is the
    map's phrases (`say` plus every `also` alias) + '[unk]', and CommandGate
    then matches its decode against the same list with difflib >= 0.7
    (tests/bench/results/gate-tune-2026-11-24.md: noisy 14/14, quiet 10/10,
    guards 0/2, 25.3 ms mean decode). Vosk decides ROUTING only — its text
    reaches a paste solely as a phrase the daemon-side cmap.match predicate
    re-confirms, so which phrases are legal stays the map's business.

    Arm only when the map has commands — with an empty map the predicate
    can never fire and the +~220 MiB model would buy silence. Warm at
    startup like the primary engine (~0.2 s cold); a missing model or
    native failure degrades to router-only."""
    try:
        phrases = cmap.phrases()
        gate = CommandGate(get_engine("vosk", profile), phrases)
        print(f"voicectl.daemon: vosk command gate armed "
              f"({len(phrases)}-phrase grammar, +context slice)",
              file=sys.stderr)
        return gate
    except Exception as e:  # model/module missing, native lib failure
        print(f"voicectl.daemon: command gate unavailable ({e}) — "
              "router-only", file=sys.stderr)
        return None


def make_gate_match(cmap: CommandMap,
                    router_mode: RouterMode | None = None
                    ) -> Callable[[str], bool]:
    """The worker's command-lane predicate (LiveSession.gate_match): True
    when the gate's text is a map phrase, which the worker then delivers.

    The console command is declined while the overview is open (ruling
    2026-11-25) HERE, not only in deliver: a declined gate hit sends the
    segment on to the transcription engine, so the overview's search field
    receives the utterance as heard ("console") instead of the gate's
    phrase-substituted near-string ("open console", which the gate returns
    for any decode it scores onto the map phrase). The probe runs only when
    the matched entry is the console launch, so no other command pays for
    it.

    Router modes (VS-4.4): in dictation mode only the reserved switch
    phrases route — sending everything else to the engine keeps the words
    as heard ("scrolled down" pastes as "scrolled down", not the gate's
    phrase-substituted "scroll down"). Command mode needs no change here:
    the gate only ever routes HITS, and the miss refusal lives in deliver."""
    def gate_match(text: str) -> bool:
        cmd = cmap.match(text)
        if cmd is None:
            return False
        if cmd.action == "mode":
            return True  # reserved switch: recognized from every mode
        if router_mode is not None and router_mode.value == "dictation":
            return False
        if decide.opens_new_console(cmd) and overview_active():
            return False
        return True
    return gate_match


def build_trigger(args, press, release) -> Ptt | None:
    """VS-33 AC#2 (the double-toggle hazard): build the physical key
    listener, or none at all when [ptt].source = "shortcut" says the
    desktop owns the key and org.voicectl.Activation.Toggle is the only
    trigger. Not constructing the Ptt at all — rather than constructing it
    and skipping start() — is the point: while the object exists, any later
    refactor can start it again and one press flips twice. The default
    getattr keeps hand-built Namespaces on today's behaviour, like every
    other args read here. A pure constructor (pynput stays lazy inside
    Ptt.start), so tests/test_activation.py pins both branches headless."""
    if getattr(args, "ptt_source", activation.DEFAULT_SOURCE) == "shortcut":
        return None
    return Ptt(key=args.key, on_press=press, on_release=release)


def build_synced_toggle(toggle, get_ptt):
    """VS-38: wrap the ONE toggle brain so every non-physical toggle (D-Bus
    Toggle, tray menu click) leaves the physical door honest: after an ARM
    the Ptt gate gets engage_session() — the owner's next key press is the
    normal stop, not a second start — after DISARM/REFUSE it gets disarm()
    — a later press is never swallowed as auto-repeat. The VS-13
    lock-guard seams run the same two calls for the same reason. No
    try/except around the calls: engage_session/disarm are pure flag
    assignments (ptt.Ptt), raise-free by construction; a raising toggle()
    instead propagates to each door's own catcher (Service -> error: line,
    tray handler -> visible line), and skipping the gate sync there is
    right — with no definite result there is nothing to sync it TO.
    get_ptt() -> Ptt | None is the parts["ptt"] read: None under
    [ptt].source "shortcut" (no listener to sync), like the VS-13 seams.
    run() wires the returned callable into BOTH doors, so the physical
    gate's state after any mouse-driven toggle is a tested behaviour, not
    a hope (tests/test_activation.py drives this seam headless)."""
    def sync_toggle() -> str:
        result = toggle()
        ptt = get_ptt()
        if ptt is not None:
            if result == activation.ARMED:
                ptt.engage_session()
            else:  # DISARMED or REFUSED: the gate must not sit armed
                ptt.disarm()
        return result

    return sync_toggle


def run(args) -> int:
    """Start every resident piece, then wait for a trigger or a signal."""
    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/VAD native lib import (OMP ordering)
    startup_diagnostics()  # before any warm/press path can fail
    # Debug capture (HS-76.8): off unless [debug].enabled or --debug. The
    # object always exists; disabled means every call site is a no-op and
    # no directory is ever created. Built here, before any child process or
    # native warning can print: with --debug the whole run's stderr — daemon
    # lines AND helper children's — is also recorded to a run log (VS-8:
    # the overlay's ReferenceError was terminal-only and invisible to the
    # capture that was meant to explain it).
    dbg = DebugLog(enabled=getattr(args, "debug", False),
                   chunk_s=getattr(args, "debug_chunk_s", 300))
    if dbg.enabled:
        run_log = dbg.start_run_log()
        note = (f"; everything printed here is recorded to {run_log}"
                if run_log is not None else "")
        print(f"voicectl.daemon: DEBUG capture ON — every session writes full "
              f"audio + an event log under {dbg.root} until deleted by hand "
              f"(README: debug mode){note}", file=sys.stderr)
    restore_ms = args.restore_ms if args.restore_ms is not None else exec_restore_ms(args.config)
    # main() validates these at startup; getattr keeps hand-built Namespaces
    # (probes, tools) working with the executor's own defaults.
    paste_keys = getattr(args, "paste_keys", PASTE_KEYS)
    paste_keys_by_class = getattr(args, "paste_keys_by_class", PASTE_KEYS_BY_CLASS)
    cmap = getattr(args, "command_map", None)  # main() loads + audits at startup
    if cmap is None:
        cmap = load_map(exec_command_map_path(args.config))
    # Key delivery backend (VS-14): uinput opens the virtual keyboard once at
    # startup, so a broken device — module not loaded, udev rule never run —
    # fails startup with the installer-naming message instead of failing the
    # first "page down" mid-dictation. The default xdotool path touches no
    # device here, so X11-only daemons stay untouched. The instance lives for
    # the process lifetime (one fd, written only by the deliver closure).
    backend = getattr(args, "delivery_backend", "xdotool")
    keyboard = None
    if backend == "uinput":
        try:
            keyboard = VirtualKeyboard()
        except RuntimeError as e:
            print(f"voicectl.daemon: {e}", file=sys.stderr)
            return 1
        # Success is logged too: this line is the acceptance proof that the
        # keys lane runs on the virtual keyboard (and that a uinput-aware
        # daemon build is what really started).
        print(f"voicectl.daemon: keys backend uinput: virtual keyboard "
              f"'{keyboard.name}' created on /dev/uinput", file=sys.stderr)
    # Clipboard backend (VS-32): dictation writes the transcript to the
    # clipboard before the paste chord, and the tool is session-specific —
    # xclip on X11, wl-copy >= 2.2 on Wayland. One decision at startup, one
    # log line, and the same choice threads into paste_text and into the
    # availability warning below: the two views of the clipboard must not
    # diverge. The version probe runs only on Wayland. "disabled" is not
    # startup-fatal: keys and the overview typing route never touch the
    # clipboard, and a dictation paste raises visibly, naming the package,
    # on every attempt.
    session_type = os.environ.get("XDG_SESSION_TYPE")
    wl_version = None
    if (session_type or "").strip().lower() == "wayland":
        try:
            wl_version = subprocess.run(["wl-copy", "--version"],
                                        capture_output=True, text=True,
                                        timeout=2.0).stdout
        except Exception:
            wl_version = None  # no wl-copy to ask: old by definition, gate decides
    clipboard, clip_note = clipboard_tool(session_type, wl_version)
    if clip_note:
        print(f"voicectl.daemon: clipboard: {clipboard} — {clip_note}",
              file=sys.stderr)
    else:
        print(f"voicectl.daemon: clipboard: {clipboard} ({session_type})",
              file=sys.stderr)
    # App identity (VS-36 v3): every per-app key table (paste chords,
    # per-app command targets) resolves against the focused window's
    # identity, and that identity ARRIVES ON ITS OWN: the voicectl-identity
    # KWin script pushes it over the session bus at load time and on every
    # activation — one mechanism on kwin_x11 and kwin_wayland. The service
    # is started BEFORE the script is loaded: a push with no name owner is
    # silently dropped, so the just-loaded script's load-time push needs
    # this receiver to exist first. Nothing installs on disk — the script
    # loads fresh from the repo every start and KWin is never reconfigured
    # (kwinscript module docstring; owner rulings 2026-11-26/27). Nothing
    # here is startup-fatal: identity problems land as one visible line,
    # and the routes fall back to default chords.
    def on_kwin_restart() -> None:
        """KWin (re)started (NameOwnerChanged): the pushed identity is
        stale — clear it. Fresh KWin holds no script of ours (nothing
        persists on disk), so ensure_loaded re-loads it — and the run's
        load-time push re-primes the cache. The paste gate's focus cache
        clears with the identity (decision-18): after a KWin restart,
        whatever focused before it is a guess until a fresh event lands."""
        identity.clear()
        if paste_gate is not None:
            paste_gate.clear()
        status = kwinscript.ensure_loaded()
        print(f"voicectl.daemon: identity: KWin (re)started — cache "
              f"cleared, kwinscript {status}", file=sys.stderr)

    # Paste gate (VS-7, decision-18; mode values per VS-82): [exec]
    # paste_gate = on puts the dictation paste behind a focused-editable
    # verdict; off — the default since the owner ruling of 2026-12-12 —
    # never consults it, dictation pastes directly. The listener
    # (focusgate.FocusGate — a dbus-fast loop thread on the accessibility
    # bus, the same process shape as the identity service below) starts
    # BEFORE the identity service so a verdict can be cached from the first
    # focus change on. start() failing is ONE visible line, and the gate
    # stays wired: on `on`, a listener that cannot listen must refuse
    # every paste by name — the escape hatch is the flag off, never a
    # silent fail-open.
    paste_gate: focusgate.FocusGate | None = None
    if getattr(args, "paste_gate", "off") == "on":
        allow_apps = getattr(args, "paste_gate_allow", frozenset())
        paste_gate = focusgate.FocusGate(allow_apps=allow_apps)
        paste_gate_err = paste_gate.start()
        if paste_gate_err:
            print(f"voicectl.daemon: paste gate: on, listener down "
                  f"({paste_gate_err}) — dictation will NOT paste until "
                  "the gate reads a focused editable field", file=sys.stderr)
        else:
            print("voicectl.daemon: paste gate: on — dictation pastes "
                  "only into a focused editable text field"
                  + (f" (paste_gate_allow: {', '.join(sorted(allow_apps))})"
                     if allow_apps else ""), file=sys.stderr)
    else:
        print("voicectl.daemon: paste gate: off — dictation pastes "
              "directly, the focus gate is never consulted (a paste aimed "
              "at an unwritable or unknown focus lands wherever the keys "
              "go — owner-accepted risk, 2026-12-12)", file=sys.stderr)

    # Confirmation lane (VS-68, decision-23): one gate for the whole daemon,
    # armed by a blocklisted element name, a map entry flagged `confirm = true`
    # or a paste on an UNKNOWN caret. It draws through the overlay helper
    # process (`executors.get_overlay()`, which starts and restarts it lazily)
    # and times the armed window itself, so a helper that dies mid-window costs
    # the arm, never an unshown action. `[exec] confirm = off` builds no gate
    # at all: the tier-2 names then fire on first contact, which is exactly what
    # the opt-out means, and the never-permit catalog still refuses.
    confirm_on, confirm_timeout_s = getattr(args, "confirm", (True,
                                                             confirm.DEFAULT_TIMEOUT_S))
    executors.set_confirm_enabled(confirm_on)
    confirm_gate: confirm.ConfirmGate | None = None
    if confirm_on:
        def _confirm_show(p: dict) -> bool:
            helper = executors.get_overlay()
            return helper.start() and helper.confirm(p)

        def _confirm_hide() -> bool:
            helper = executors.get_overlay()
            return helper.alive() and helper.confirm_off()

        def _confirm_event(outcome: str, arm: confirm.Arm,
                           error: str | None) -> None:
            dbg.event("confirm", outcome=outcome, kind=arm.kind,
                      label=arm.label, app=arm.app or None,
                      chars=arm.chars, error=error)

        confirm_gate = confirm.ConfirmGate(
            show=_confirm_show, hide=_confirm_hide,
            timeout_s=confirm_timeout_s,
            alive=lambda: executors.get_overlay().alive(),
            event=_confirm_event,
            log=lambda m: print(m, file=sys.stderr))
        print(f"voicectl.daemon: confirm: on — a destructive action arms on "
              f"screen for {confirm_timeout_s:g}s and fires only on \"yes\" or "
              "the shown phrase (no per-app opt-outs; the never-permit catalog "
              "stays refused)", file=sys.stderr)
    else:
        print("voicectl.daemon: confirm: OFF — a blocklisted element name and "
              "a confirm=true command fire on first contact (the "
              "never-permit catalog still refuses)", file=sys.stderr)

    # Mode-state toast (VS-88): the router mode, the mic arm state, the
    # startup card and the microphone-failure lanes name themselves on
    # screen through the same overlay helper as the confirmation panel
    # (`executors.get_overlay()`, lazily started by the show itself). The
    # gate owns every hold — the QML card only fades in — and its payloads
    # are fixed strings, so the card reports daemon state, never speech. A
    # helper that cannot draw costs the card, never the route
    # (fire-and-forget, one quiet miss line until a draw lands).
    def _toast_show(card: dict) -> bool:
        helper = executors.get_overlay()
        return helper.start() and helper.show_toast(card)

    def _toast_hide() -> bool:
        helper = executors.get_overlay()
        return helper.alive() and helper.hide_toast()

    mode_toast = toast.ModeToast(
        show=_toast_show, hide=_toast_hide,
        log=lambda m: print(m, file=sys.stderr))

    # VS-8: a hint session is drawn against the window it walked. The KWin
    # script pushes the identity on every activation, and that push landing
    # in identity.process IS the daemon's active-window-change listener, so
    # the hint dismiss rides on it: chips left over from a window that lost
    # focus would otherwise sit clickable-looking over the new one. The
    # exported dbus handlers resolve `process` through the module when a
    # push arrives, so wrapping the name here intercepts every push without
    # identity.py growing a callback.
    _identity_push = identity.process

    def _identity_push_dismisses_hints(raw: object) -> None:
        _identity_push(raw)
        executors.dismiss_hint_session("focus change")

    identity.process = _identity_push_dismisses_hints

    ident_svc = identity.Service(on_kwin_restart=on_kwin_restart)
    ident_err = ident_svc.start()
    if ident_err:
        print(f"voicectl.daemon: identity: {ident_err}", file=sys.stderr)
        ident_svc = None
    ident_status = kwinscript.ensure_loaded()
    if ident_status.startswith("disabled"):
        print(f"voicectl.daemon: identity: {ident_status} — per-app keys "
              "unavailable, default chords until KWin is reachable",
              file=sys.stderr)
    else:
        # The load's push of the current window already primed the cache —
        # a daemon restart needs no separate refresh step.
        print(f"voicectl.daemon: identity: kwinscript {ident_status}",
              file=sys.stderr)
    # Named activation (VS-24): one stateless AtspiHub for the process,
    # installed as the singleton the `atspi` executor reads. Startup does two
    # things and nothing else: write org.a11y.Status IsEnabled=true once (on
    # this box's at-spi2 2.58.9 NOTHING else turns the accessibility trees on
    # — bench/ATSPI-PROBE.md ruling 1, and browsers must launch after it) and
    # report readiness once, so an unusable lane is one visible line instead
    # of a failure per utterance. Both go through the AT-SPI child process
    # (voicectl/atspi_host.py), which is what owns pyatspi: libatspi aborts
    # this box, so it lives somewhere the daemon can lose and restart.
    # Constructing the hub imports no AT-SPI library and never raises; a
    # missing client or a dead a11y bus costs the named-activation commands,
    # never the daemon.
    atspi_hub = atspi.AtspiHub(config_path=args.config,
                               title_refresher=kwinscript.refresh_title)
    executors.set_hub(atspi_hub)
    # VS-8 stack gate (AGENTS.md #7): the hint overlay maps a Wayland
    # layer-shell surface, so on X11 `show numbers`/`show names` raise the
    # not-available sentence and `hide_numbers` stays a silent no-op. The
    # same startup XDG_SESSION_TYPE read as the clipboard_tool decision above.
    executors.set_overlay_allowed(
        (session_type or "").strip().lower() == "wayland")
    # VS-16 stack gate (same rule, same read): KWin's "Window Restore"
    # action is kwin_wayland-only — the [kwin] section carries it on the
    # wayland guest and not at all on the x11 guest, where the live
    # invokeShortcut is a silent exit-0 no-op. On X11 the `restore` phrase
    # must name the refusal, never fire a shortcut KWin does not know.
    executors.set_wayland_only_allowed(
        (session_type or "").strip().lower() == "wayland")
    try:
        atspi_hub.ensure_enabled()
    except Exception as e:  # the hub guards this itself; belt-and-braces
        print(f"voicectl.daemon: atspi: enablement raised "
              f"({e.__class__.__name__}: {e}) — named activation will report "
              "this per command", file=sys.stderr)
    atspi_ok, atspi_why = executors.available("atspi")
    print("voicectl.daemon: atspi: named activation ready (click / focus on / "
          "what can I click / show numbers / show names / hide numbers)"
          if atspi_ok
          else f"voicectl.daemon: atspi: unavailable — {atspi_why}",
          file=sys.stderr)
    # (dbg was built — and its run log started — at the top of run(), so
    # every startup line below is in the run log too.)
    dbg_cfg = {"engine": profile.engine, "mode": "toggle", "live": args.live,
               "end_silence_s": args.end_silence_s, "threads": profile.threads,
               # HS-76.16: a debug session is unreadable without knowing which
               # end-silence policy produced it; getattr keeps hand-built
               # Namespaces on the shipped defaults, like the reads below.
               "dynamic_end_silence": getattr(
                   args, "dynamic_end_silence", DEFAULT_DYNAMIC_END_SILENCE),
               "end_silence_short_s": getattr(
                   args, "end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S),
               "end_silence_long_s": getattr(
                   args, "end_silence_long_s", DEFAULT_END_SILENCE_LONG_S),
               "long_after_s": getattr(args, "long_after_s",
                                       DEFAULT_LONG_AFTER_S),
               # HS-76.7: preroll + confirmation floor shape every segment
               # slice; same getattr pattern as the block above.
               "preroll_s": getattr(args, "preroll_s", DEFAULT_PREROLL_S),
               "min_speech_duration": getattr(
                   args, "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION),
               # HS-76.18: which rescue policy produced this capture
               "energy_rescue": getattr(args, "energy_rescue", True),
               "rescue_min_snr_db": getattr(args, "rescue_min_snr_db",
                                            DEFAULT_RESCUE_MIN_SNR_DB)}
    stop = threading.Event()
    parts: dict[str, object] = {}  # tray/ptt/live cross-reference after construction

    # VS-4.4: the one router-mode state, mutated only by the reserved switch
    # phrases in deliver; the live gate and the tray read it. Startup value is
    # "default" — every daemon start begins at today's behavior (AC #5).
    router_mode = RouterMode()

    def set_router_mode(name: str) -> None:
        """Tray indication of the router mode (VS-4.4 AC #5). Mirrors
        set_state's degradation rule: a raising tray method is asked once;
        without a working tray the mode lives on stderr."""
        if parts.get("tray_mode_ok", True):
            tray = parts.get("tray")
            setter = getattr(tray, "set_router_mode", None)
            if setter is not None:
                try:
                    setter(name)
                    return
                except Exception as e:
                    parts["tray_mode_ok"] = False
                    print(f"voicectl.daemon: tray set_router_mode({name!r}) "
                          f"failed ({e}) — router mode on stderr only",
                          file=sys.stderr)
        print(f"voicectl.daemon: router mode: {name}", file=sys.stderr)

    def rearm_on_unlock() -> None:
        """VS-13 auto-resume wiring (owner ruling 2026-11-26): the guard's
        confirmed locked→unlocked edge hands off to the live session's rearm
        intent. Late-bound through parts like the ptt seams, so the poller can
        never see a half-built daemon; live=False mode has no parts["live"]
        and stays silent; a stop already in flight — Ctrl-C/SIGTERM or the
        tray kill switch — must not open a session the exit path will not
        tear down, so the stop event outranks the intent."""
        if stop.is_set():
            return
        sess = parts.get("live")
        if sess is not None:
            sess.rearm_after_unlock()

    # screen-lock guard (VS-13): logind's LockedHint, polled on its own thread
    # (started below, once the pipeline is known to come up). Every press, live
    # frame and delivery route reads only the cached answer, so no subprocess
    # ever runs on the audio or injection path. No config key: a locked screen
    # never takes input, that is the whole rule. on_unlock is the auto-resume
    # edge, and the poller never dies on a handler that raises (see lockgate).
    lock = LockGate(on_unlock=rearm_on_unlock)

    def on_mode(name: str) -> None:
        """One router-mode switch, both surfaces: the tray indication
        (VS-4.4) and the VS-88 toast card. The startup call below does NOT
        come through here, so the ready card is never swallowed by the
        mode-holder wiring — only a real switch replaces it."""
        set_router_mode(name)
        mode_toast.mode(name)

    deliver = make_deliver(cmap, restore_ms, paste_keys, paste_keys_by_class,
                           dbg, lock_gate=lock, backend=backend,
                           keyboard=keyboard, clipboard=clipboard,
                           paste_gate=paste_gate, confirm_gate=confirm_gate,
                           router_mode=router_mode, on_mode=on_mode)

    try:  # warm now, not on the first utterance (DESIGN §4)
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        print(f"voicectl.daemon: cannot start engine {profile.engine!r}: {e}", file=sys.stderr)
        print("voicectl.daemon: models live under $VOICECTL_OFFLOAD; if missing, "
              "run scripts/fetch_models.sh", file=sys.stderr)
        return 1
    print(f"voicectl.daemon: engine {eng.name} warm, rss={rss_mib():.0f} MiB, "
          f"{profile.threads} threads", file=sys.stderr)

    # vad.py loads the silero model in the constructor (lazy sherpa import),
    # so the pipeline in use must be built here, before any press: live mode
    # gets the streaming segmenter, live = false the untouched batch trim.
    try:
        if args.live:
            # HS-76.5; the threshold getattr keeps hand-built Namespaces
            # (probes, tools) on the shipped defaults, like the reads above.
            # HS-76.16: same getattr pattern for the dynamic end-silence
            # block — off by default, so a hand-built Namespace reproduces
            # the static behavior without knowing the feature exists.
            stream_vad = StreamVad(args.end_silence_s,
                                   threshold=getattr(args, "vad_threshold",
                                                     DEFAULT_VAD_THRESHOLD),
                                   min_speech_duration=getattr(
                                       args, "min_speech_duration",
                                       DEFAULT_MIN_SPEECH_DURATION),
                                   dynamic_end_silence=getattr(
                                       args, "dynamic_end_silence",
                                       DEFAULT_DYNAMIC_END_SILENCE),
                                   end_silence_short_s=getattr(
                                       args, "end_silence_short_s",
                                       DEFAULT_END_SILENCE_SHORT_S),
                                   end_silence_long_s=getattr(
                                       args, "end_silence_long_s",
                                       DEFAULT_END_SILENCE_LONG_S),
                                   long_after_s=getattr(args, "long_after_s",
                                                        DEFAULT_LONG_AFTER_S),
                                   preroll_s=getattr(args, "preroll_s",
                                                     DEFAULT_PREROLL_S))
            vad = None
        else:
            stream_vad = None
            vad = Vad()
    except (RuntimeError, ValueError, ImportError) as e:
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        print("voicectl.daemon: the VAD needs the sherpa-onnx package and the "
              "silero model in the interpreter above — re-run scripts/setup_env.sh "
              "and scripts/fetch_models.sh", file=sys.stderr)
        return 1

    can_paste, why = paste_available(clipboard)  # the ONE startup decision
    if not can_paste:
        print(f"voicectl.daemon: cannot paste ({why}) — transcripts will print to stdout "
              "instead of landing in the focused app", file=sys.stderr)

    lock.start()  # the guard's poller: with the pieces that can deliver, so no
                  # early return above (engine/VAD unavailable) leaves a thread
    for sig in (signal.SIGINT, signal.SIGTERM):  # main thread, before the threads start
        signal.signal(sig, lambda *_: stop.set())

    session: dict[str, Recorder] = {}

    def set_state(state: str) -> None:
        """Honest capture state (safety invariant): tray when it works, stderr
        otherwise. A tray that throws once stops being asked again — but only
        for state updates: its kill button stays wired, and shutdown still
        stops it."""
        if parts.get("tray_state_ok", True):
            tray = parts.get("tray")
            if tray is not None:
                try:
                    tray.set_state(state)
                    return
                except Exception as e:
                    parts["tray_state_ok"] = False
                    print(f"voicectl.daemon: tray set_state({state!r}) failed ({e}) — "
                          "using stderr for capture state", file=sys.stderr)
        print(f"state: {state}", file=sys.stderr)

    def on_kill() -> None:
        """The tray kill switch. Runs on the tray thread: mute first, then stop
        listening, then wake the main loop — nothing here touches X or ASR."""
        mute_capture()
        parts["killed"] = True  # also refuses a capture already being started
        if confirm_gate is not None:
            # VS-68: a kill switch outranks a live arm — nothing fires after
            # the owner has muted the mic, and the panel comes down with it.
            confirm_gate.cancel("kill switch")
        print("voicectl.daemon: KILLED — capture muted, listener stopped; unmute with "
              f"`wpctl set-mute {DEFAULT_AUDIO_SOURCE} 0`", file=sys.stderr)
        ptt = parts.get("ptt")
        if ptt is not None:
            ptt.stop()
        stop.set()

    # VS-38: the tray starts further down, where the press()/release()
    # closures exist — its toggle menu item is fed the same wrapper the
    # D-Bus door gets. set_state() reads parts["tray"] at call time, so
    # nothing before that point needs it.
    #
    # Live dictation state machine (HS-76.5): one object for the process,
    # driven by the ptt callbacks below. The StreamVad built at startup is
    # shared (warm detector, reset() per press); a raising paste in degraded
    # mode routes the worker to the emit sink, like the non-live path does.
    do_paste = deliver if can_paste else None
    if do_paste is None:
        def do_paste(text: str) -> None:
            raise RuntimeError(why)
    # vosk command gate (README §Commands; make_command_gate, evidence
    # tests/bench/results/gate-tune-2026-11-24.md): armed only when the map has
    # commands. Vosk decides ROUTING only, and cmap.match stays the
    # confirmation predicate on the matched phrase (defense in depth) —
    # except the console command while the overview is open (make_gate_match,
    # ruling 2026-11-25).
    gate = None
    gate_match = None
    if args.live and cmap.commands:
        gate = make_command_gate(profile, cmap)
        if gate is not None:
            gate_match = make_gate_match(cmap, router_mode)
    live = (LiveSession(set_state=set_state, engine=eng, paste=do_paste,
                        emit=emit_transcript, end_silence_s=args.end_silence_s,
                        vad_threshold=getattr(args, "vad_threshold",
                                              DEFAULT_VAD_THRESHOLD),
                        dynamic_end_silence=getattr(
                            args, "dynamic_end_silence",
                            DEFAULT_DYNAMIC_END_SILENCE),
                        end_silence_short_s=getattr(
                            args, "end_silence_short_s",
                            DEFAULT_END_SILENCE_SHORT_S),
                        end_silence_long_s=getattr(
                            args, "end_silence_long_s",
                            DEFAULT_END_SILENCE_LONG_S),
                        long_after_s=getattr(args, "long_after_s",
                                             DEFAULT_LONG_AFTER_S),
                        preroll_s=getattr(args, "preroll_s",
                                          DEFAULT_PREROLL_S),
                        min_speech_duration=getattr(
                            args, "min_speech_duration",
                            DEFAULT_MIN_SPEECH_DURATION),
                        denoise=getattr(args, "denoise_enabled", False),
                        agc_target_dbfs=getattr(args, "denoise_agc_dbfs",
                                                DEFAULT_AGC_TARGET_DBFS),
                        gate=gate, gate_match=gate_match,
                        # HS-76.18 trial: rescue arms with the gate (it
                        # decodes through it); getattr defaults keep
                        # hand-built Namespaces on the shipped trial config
                        energy_rescue=getattr(args, "energy_rescue", True),
                        rescue_min_snr_db=getattr(args, "rescue_min_snr_db",
                                                  DEFAULT_RESCUE_MIN_SNR_DB),
                        rescue_offer_delay_s=getattr(
                            args, "rescue_offer_delay_s",
                            DEFAULT_RESCUE_OFFER_DELAY_S),
                        # VS-13 recovery: the same gate object deliver() has, so press,
                        # the live frame loop and the rescue lane all read one
                        # cached screen-lock state.
                        lock_gate=lock,
                        # VS-88: the microphone-failure lanes (press refused,
                        # stream error, zero frames, dead input) echo onto
                        # the toast surface too — throttled gate-side, the
                        # log lines stay exactly where they were.
                        mic_failure=mode_toast.mic_failure,
                        # VS-13 recovery: the mid-session abort releases the PTT
                        # auto-repeat gate — the aborted session's keyup may
                        # never reach the listener (locker grab), and an armed
                        # gate would silently drop every press after the
                        # unlock (owner field report 2026-11-26). VS-33:
                        # parts["ptt"] is None under [ptt].source "shortcut"
                        # (no listener to disarm) — the seams no-op there.
                        ptt_disarm=lambda: (p := parts.get("ptt")) and p.disarm(),
                        # VS-13 auto-resume: the mirror seam — once the unlock
                        # edge re-opens the toggle session, the voice-detection
                        # gate is told a session is open, so the owner's next
                        # press is the normal stop, not a second start.
                        ptt_engage=lambda: (p := parts.get("ptt")) and p.engage_session(),
                        stream_vad=lambda: stream_vad,
                        dbg=dbg, engine_snapshot=dbg_cfg)
            if args.live else None)
    parts["live"] = live  # the auto-resume late-binding: rearm_on_unlock
                          # reads this (None in non-live mode → stays silent)

    def press() -> bool:
        """Returns whether a session is open afterwards (VS-13): the Ptt gate
        rolls itself back on False, so a refused press must report the
        refusal."""
        if parts.get("killed"):  # kill switch raced this press (or raced startup)
            print("voicectl.daemon: capture refused — kill switch is active", file=sys.stderr)
            return False
        if live is not None:
            # VS-88: the "Listening" card rides the transition into an open
            # session, not every press — the ptt gate rolls auto-repeats
            # back, and an already-live no-op re-shows nothing.
            was_open = live.is_open
            opened = live.press()
            if opened and not was_open:
                mode_toast.mic(armed=True)
            return opened
        try:
            rec = Recorder(next_wav(tmpfs_dir()), cap_s=CAP_S,
                           on_cap=lambda _dest: release())
            rec.start()
        except (RuntimeError, ValueError) as e:
            print(f"voicectl.daemon: capture failed: {e}", file=sys.stderr)
            mode_toast.mic_failure()
            set_state("idle")
            return False
        session["rec"] = rec
        set_state("rec")
        mode_toast.mic(armed=True)
        return True

    def release() -> None:
        if live is not None:
            was_open = live.is_open
            live.release()
            if was_open:
                mode_toast.mic(armed=False)
            return
        rec = session.pop("rec", None)
        if rec is None:  # a stop with no open capture (e.g. the cap already fired)
            set_state("idle")
            return
        wav = rec.stop()
        # VS-88: the mic went closed with the recorder — the card says so
        # now, not when the transcript finishes.
        mode_toast.mic(armed=False)
        set_state("think")
        text = ""
        sid = ""
        if dbg.enabled:  # HS-76.8: the whole clip becomes one debug session
            sid = dbg.open_session("toggle", False, dbg_cfg)
            dbg.context = {"sid": sid, "g": "g0"}

        def close_dbg() -> None:
            if dbg.enabled and sid:
                dbg.context = {}
                dbg.close_session()

        try:
            if dbg.enabled:
                # tee the raw capture first: a failed transcribe must still
                # leave its audio on disk
                with wave.open(str(wav), "rb") as fh:
                    dbg.frame(fh.readframes(fh.getnframes()))
            t0 = time.monotonic()
            speech = vad.trim(wav)
            text = eng.transcribe((SAMPLE_RATE, speech))
            if dbg.enabled:
                dbg.event("transcribe", sid=sid, g="g0",
                          ms=round((time.monotonic() - t0) * 1000),
                          chars=len(text), text=text)
                dbg.event("segment_emit", sid=sid, g="g0", pad_applied=0,
                          file=dbg.segment_file("g0", pcm_int16(speech)))
        except Exception as e:  # one bad utterance must not take the daemon down
            print(f"voicectl.daemon: transcribe failed: {e}", file=sys.stderr)
        finally:
            wav.unlink(missing_ok=True)  # non-persistence invariant
        if not text:
            print("voicectl.daemon: empty transcript — nothing sent", file=sys.stderr)
            close_dbg()
            set_state("idle")
            return
        if can_paste:
            try:
                deliver(text)  # command map first, dictation paste on a miss
            except (RuntimeError, OSError) as e:  # paste path only: commands self-log in deliver
                print(f"voicectl.daemon: paste failed: {e}", file=sys.stderr)
                emit_transcript(text)
        else:
            emit_transcript(text)  # degraded mode sink — tty-only, see helper
        close_dbg()
        set_state("idle")

    # VS-38: the ONE toggle brain, fed to BOTH mouse doors. The decision
    # reads reality (session_open), never a per-door bit, and the wrapper
    # syncs the physical Ptt gate after every non-physical toggle, so a
    # menu click after a key press — or the reverse — arms/disarms honestly
    # in both directions. session_open splits live/non-live exactly like
    # press()/release() above. All of this is built HERE because it closes
    # over those closures — which is also where the tray now starts: its
    # menu toggle item and the D-Bus handler below receive the very same
    # sync_toggle object.
    def session_open() -> bool:
        if live is not None:
            return live.is_open
        return "rec" in session

    toggle = activation.make_toggle(press, release, session_open)
    sync_toggle = build_synced_toggle(toggle, lambda: parts.get("ptt"))
    tray = _start_tray(TRAY_NAME, on_kill, sync_toggle)
    parts["tray"] = tray
    set_router_mode(router_mode.value)  # tray shows the mode from its first paint

    # VS-88: the startup card, once the mode is resolved and every trigger
    # door can reach the press/release closures the card reports. Its show
    # call starts the overlay helper lazily (like a confirmation arm), and
    # `muted` follows the armed state the daemon really has at startup.
    mode_toast.ready(armed=session_open())

    # Bound activation (VS-33): org.voicectl.Activation.Toggle on the
    # session bus, started under BOTH sources — the `toggle` CLI and the
    # KDE global shortcut are how a Wayland session arms the daemon at all,
    # and unlike the identity receiver there is no load-order constraint
    # here (nothing pushes unprompted), but it must come after the press/
    # release closures exist because they ARE the handler: the same
    # closures the pynput listener drives, so lockgate refusal fail-closed,
    # tray state and press/locked debug events apply by construction
    # (AC#1). A Toggle lands on the service loop thread — press() already
    # tolerates foreign-thread callers (the lockgate poll thread rearms
    # through it). Nothing here is startup-fatal: one visible line, and the
    # other trigger still works. Since VS-38 it serves sync_toggle — the
    # same object the tray menu click runs, so both mouse doors share one
    # brain and one gate sync, and the tray can start at the same point.
    act_svc = activation.Service(on_toggle=sync_toggle)
    act_err = act_svc.start()
    if act_err:
        print(f"voicectl.daemon: activation: {act_err}", file=sys.stderr)
        act_svc = None
    else:
        print(f"voicectl.daemon: activation: Toggle ready — "
              f"`{activation.QDBUS_COMMAND}` (Fedora binary qdbus-qt6) or "
              "`python -m voicectl.daemon toggle` arms or disarms",
              file=sys.stderr)
    # The trigger itself (VS-33 AC#2): [ptt].source "shortcut" builds no
    # listener at all, so one desktop key press is exactly one Toggle and
    # can never flip twice; "listener" keeps everything as today.
    ptt = build_trigger(args, press, release)
    parts["ptt"] = ptt
    if ptt is not None:
        try:
            ptt.start()
        except Exception as e:  # bad key name, or no X display (headless dev box)
            print(f"voicectl.daemon: no PTT listener ({e.__class__.__name__}: {_flat(e)}) — "
                  "running with no trigger; the key needs the X11 session", file=sys.stderr)
        else:
            if args.live:
                how = (f"press {args.key} to start live dictation — each utterance "
                       "pastes when you stop speaking, press again to end")
            else:
                how = f"press {args.key} to start, press again to stop"
            print(f"voicectl.daemon: {how}; tray kill switch mutes the mic; Ctrl-C quits",
                  file=sys.stderr)
    else:
        print("voicectl.daemon: trigger: [ptt].source = shortcut — no key "
              f"listener; arm/disarm via the desktop shortcut (`{activation.QDBUS_COMMAND}`)",
              file=sys.stderr)
    if parts.get("killed"):  # the kill button beat the listener to it
        if ptt is not None:
            ptt.stop()
        stop.set()

    try:
        while not stop.wait(0.2):
            pass
    finally:  # graceful in every exit path: no orphaned recorder, listener or icon
        if live is not None:  # live session open at exit/kill: mic off, threads
            live.teardown()   # joined, queued audio and pastes discarded
        rec = session.pop("rec", None)
        if rec is not None:
            rec.stop().unlink(missing_ok=True)  # mid-utterance exit: audio must not linger
        if ptt is not None:  # VS-33: "shortcut" source has no listener
            ptt.stop()
        if tray is not None:
            tray.stop()
        lock.stop()  # VS-13: the lock poller is a resident piece like the rest
        if ident_svc is not None:  # VS-36: the bus name goes back cleanly,
            ident_svc.stop()       # so the next daemon instance can own it
        if paste_gate is not None:  # VS-7: the a11y-bus listener thread
            paste_gate.stop()
        if act_svc is not None:    # VS-33: same for the activation name
            act_svc.stop()
        if keyboard is not None:  # VS-14: the uinput device goes with the daemon
            keyboard.close()
        eng = None  # last reference; the process exits next and frees the model
        print("voicectl.daemon: stopped", file=sys.stderr)
        dbg.stop_run_log()  # last: the line above belongs in the log too
    return 0


def kwinscript_cli(command: str) -> int:
    """Human-facing output for the install-kwin-script / uninstall-kwin-script
    subcommands (VS-36 v3). install = the same manual ensure_loaded the
    daemon runs at startup; uninstall = unloadScript only, because
    voicectl installs nothing on disk (owner ruling 2026-11-27).
    Exit 0 on loaded/unloaded, 1 when disabled."""
    if command == "install-kwin-script":
        status = kwinscript.ensure_loaded()
        print(f"voicectl.daemon: kwinscript {status} — loaded from "
              f"{kwinscript.ASSETS_DIR / 'main.js'}; nothing is installed "
              "on disk")
    else:
        status = kwinscript.uninstall()
        print(f"voicectl.daemon: kwinscript {status}")
    return 1 if status.startswith("disabled") else 0


def identity_probe_cli() -> int:
    """identity-probe (VS-36 v3): prove the KWin push path end to end from
    a terminal — which app KWin currently reports, and that a loaded
    script's push reaches org.voicectl.Identity. The probe MUST own the
    name (a push with no owner lands nowhere, and with the daemon's owner
    in place it would die invisibly in the daemon's cache), so a name
    conflict with a running daemon exits 2 with the reason. refresh_push
    does the injection and waits; the payload is the Probe receipt
    ("uuid\\tid"), so an empty id part is a real answer: no active
    window."""
    got = threading.Event()

    def on_probe(payload) -> None:  # loop thread; Event.set is thread-safe
        got.set()

    identity.clear_probe()
    svc = identity.Service(on_probe=on_probe)
    err = svc.start()
    if err:
        print(f"voicectl.daemon: identity-probe: {err}", file=sys.stderr)
        if "already owned" in err:
            print("voicectl.daemon: identity-probe: a voicectl daemon is "
                  "running — identity-probe needs the bus name; stop the "
                  "daemon or probe from its logs", file=sys.stderr)
        return 2
    status = kwinscript.refresh_push(probe=True)
    svc.stop()
    if status.startswith("disabled"):
        print(f"voicectl.daemon: identity-probe: {status}", file=sys.stderr)
        return 1
    if not got.wait(1.0):
        print("voicectl.daemon: identity-probe: no push received "
              "(script load/run failed or KWin absent)", file=sys.stderr)
        return 1
    payload = identity.probe_result() or ""
    uuid, _, ident = payload.partition("\t")
    if not ident:
        print("voicectl.daemon: probe: no active window", file=sys.stderr)
    else:
        print(f"voicectl.daemon: probe: uuid={uuid} identity={ident}",
              file=sys.stderr)
    return 0


def toggle_cli() -> int:
    """toggle (VS-33): one org.voicectl.Activation.Toggle() round trip
    against the running daemon, printed — the KDE global shortcut's CLI
    twin for scripts, tests and hands. Exit discipline as in
    identity-probe: 0 when the daemon answered (armed, disarmed and a
    screen-lock refusal are all real answers), 2 with one visible line
    when there is nothing to answer to (no bus, no name, timeout). No
    config, no engine: this path never loads a model."""
    code, line = activation.client_toggle()
    if code == 0:
        print(f"toggle: {line}")
    else:
        print(f"voicectl.daemon: toggle: {line}", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.daemon",
        description="voicectl daemon (B2): key-triggered capture -> VAD -> ASR -> "
                    "paste into the focused app, with a tray indicator and kill "
                    "switch. By default (live, HS-76.5) each utterance is pasted "
                    "the moment you stop speaking.")
    ap.add_argument("--config", type=Path, help="profile TOML (default: $VOICECTL_CONFIG, "
                                                "else repo voicectl.toml, else built-in)")
    ap.add_argument("--key", help="trigger key: any pynput Key attribute name "
                                  "(default: [ptt].key, else 'pause')")
    ap.add_argument("--no-live", action="store_true",
                    help="dictate one clip per session: capture until the stop press, "
                         "then a single paste (the pre-HS-76.5 path). The "
                         "default is segment-wise live dictation, pasting each "
                         "utterance on its end silence ([ptt] live)")
    ap.add_argument("--engine", choices=sorted(ENGINES),
                    help="engine override (default: profile engine)")
    ap.add_argument("--restore-ms", type=int, metavar="MS",
                    help=f"clipboard restore delay after the paste chord "
                         f"(default: [exec].restore_ms, else {RESTORE_MS})")
    ap.add_argument("--debug", action="store_true",
                    help="debug capture (HS-76.8): every session writes full "
                         "session audio + a timestamped event log under "
                         "debug-captures/ until deleted by hand "
                         "(default: [debug].enabled, root overridable via "
                         "VOICECTL_DEBUG_DIR)")
    # Identity-script maintenance (VS-36 v3): the daemon loads the
    # voicectl-identity KWin script fresh from the repo at every startup
    # and installs nothing on disk, so install-kwin-script is a manual
    # re-load, uninstall-kwin-script an unload, and identity-probe the
    # end-to-end check of the push path.
    sub = ap.add_subparsers(dest="command")
    sub.add_parser("install-kwin-script",
                   help="load the voicectl-identity KWin script from the "
                        "repo into the running KWin (the daemon runs this "
                        "itself at startup; nothing is installed on disk)")
    sub.add_parser("uninstall-kwin-script",
                   help="unload the voicectl-identity KWin script from the "
                        "running KWin (voicectl installs nothing on disk)")
    sub.add_parser("identity-probe",
                   help="one-shot identity check: inject a push of the "
                        "current window through the loaded script and print "
                        "what KWin reports (needs the bus name: stop the "
                        "daemon first)")
    # Bound activation (VS-33): the client half of org.voicectl.Activation.
    # The KDE global shortcut stores the raw qdbus line (README: bound
    # shortcut activation); this subcommand is the same call with a human
    # line, for scripts and the test suite.
    sub.add_parser("toggle",
                   help="ask the running daemon to arm/disarm: one "
                        "org.voicectl.Activation.Toggle() call, prints "
                        "'toggle: armed' / 'toggle: disarmed' / "
                        "'toggle: refused: screen locked' (exit 2 with a "
                        "visible line when no daemon answers)")
    args = ap.parse_args(argv)

    if args.command in ("install-kwin-script", "uninstall-kwin-script"):
        return kwinscript_cli(args.command)
    if args.command == "identity-probe":
        return identity_probe_cli()
    if args.command == "toggle":
        return toggle_cli()

    try:
        args.key = args.key or ptt_key(args.config)
        ptt_mode(args.config)  # validate [ptt].mode even though only one exists
        # VS-33: which trigger arms the mic — pynput listener (default) or
        # the bound D-Bus shortcut (no listener built at all). An invalid
        # value fails here with the same exit-2 path as the mode typo.
        args.ptt_source = activation.ptt_source(args.config)
        args.live = not args.no_live and ptt_live(args.config)
        args.end_silence_s = ptt_end_silence_s(args.config)
        args.vad_threshold = ptt_vad_threshold(args.config)
        args.preroll_s = ptt_preroll_s(args.config)
        args.min_speech_duration = ptt_min_speech_duration(args.config)
        (args.dynamic_end_silence, args.end_silence_short_s,
         args.end_silence_long_s, args.long_after_s) = ptt_dynamic_config(args.config)
        args.denoise_enabled, args.denoise_agc_dbfs = denoise_config(args.config)
        args.energy_rescue, args.rescue_min_snr_db, args.rescue_offer_delay_s = \
            commands_rescue_config(args.config)
        args.paste_keys, args.paste_keys_by_class = exec_paste_keys(args.config)
        args.paste_gate = exec_paste_gate(args.config)
        args.paste_gate_allow = exec_paste_gate_allow(args.config)
        args.confirm = exec_confirm(args.config)
        args.delivery_backend = delivery_backend(args.config)
        atspi.atspi_config(args.config)  # validate [atspi] — the hub reads
        # the same table at startup; a typo'd blocklist entry exits 2 here,
        # never silently stops blocking mid-session.
        args.command_map = load_map(exec_command_map_path(args.config))
        dbg_on, args.debug_chunk_s = debug_config(args.config)
        args.debug = args.debug or dbg_on
    except (ValueError, FileNotFoundError) as e:
        # a [ptt]/[exec] typo, a map failing schema/audit, or the config
        # file itself: an explicit/$VOICECTL_CONFIG path that does not
        # exist fails in the first reader now (config.load_table rule)
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2
    try:
        return run(args)
    except FileNotFoundError as e:  # run()'s own load_profile + late reads
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
