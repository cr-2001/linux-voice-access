"""daemon.py — the B2 daemon (HS-76.3, DESIGN.md §Process model): one resident
process that puts speech into the focused app.

    python -m voicectl.daemon                  # profile defaults
    python -m voicectl.daemon --mode toggle    # press to start, press to stop
    kill -TERM <pid>                           # or Ctrl-C: graceful shutdown

One process, threads only: the pynput passive listener owns the key, the STT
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

Shutdown (SIGINT or SIGTERM) stops the recorder, the listener and the tray.
Measured in-container: that cleanup runs to the end, and once the engine is
warm the process is still reported as killed by the signal (exit 130 / 143),
because the engine's native libraries re-arm the default disposition. Nothing
is left running, and systemd reads a SIGTERM stop as clean.
"""
from __future__ import annotations

import argparse
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import tomllib
import wave
from collections import deque
from pathlib import Path
from typing import Callable

import numpy as np  # frame bytes -> DenoiseStage int16 arrays; denoise.py
                    # (imported below) is a numpy module anyway

from . import executors
from .capture import Recorder, next_wav, tmpfs_dir
from .commandgate import UNK, CommandGate
from .debuglog import DebugLog
from .denoise import DenoiseStage
from .grammar import Command, CommandMap, load_map, normalize, resolve_target
from .rescue import EnergyRescuer, RescueCandidate
from .ptt import (MODES, Ptt, ptt_dynamic_config, ptt_end_silence_s, ptt_key,
                  ptt_live, ptt_min_speech_duration, ptt_mode, ptt_preroll_s,
                  ptt_vad_threshold)
from .stt.engines import (ENGINES, SAMPLE_RATE, get_engine, load_profile,
                          pcm_float, pcm_int16, pin_threads, rss_mib)
from .text import (PASTE_KEYS, PASTE_KEYS_BY_CLASS, RESTORE_MS,
                   available as paste_available, focused_window_class,
                   overview_active, parse_chord, paste_text,
                   probe_status as text_probe_status, search_text, type_text)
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
# Repo root: src/voicectl/daemon.py -> parents[2].
_REPO_ROOT = Path(__file__).resolve().parents[2]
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


class LiveSession:
    """Segment-wise live dictation (HS-76.5): press opens an unbounded session
    and each VAD segment is transcribed and pasted the moment the speaker
    falls silent — no keypress per utterance, so one toggle session can carry
    a whole paragraph. The stop press (or the hold-mode release) only flushes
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
    transcription engine. Rescue never pastes text and never persists
    audio; energy_rescue=False (or no gate wired) builds no rescuer and
    keeps the frame path byte-identical.

    Privacy invariants: segment audio is float PCM held only in a queue the
    worker empties as segments arrive (one closes every end_silence_s at the
    latest, and force-ends at 15 s), released as it is consumed; the gate's
    rolling audio copy is capped at ~2 s, guarded by a lock, and discarded
    with the queue on release/teardown; transcripts go to paste_text (or the
    degraded tty sink) and are never printed or logged — failures log counts
    and exception text, never bytes.

    press()/release() pair the existing ptt callbacks (hold and toggle both
    work; pynput delivers them serially on its listener thread, so they never
    overlap). teardown() is the kill-switch/exit path: mic off now, threads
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
                            # segment's engine span (bench/results/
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
    RESCUE_OFFER_DELAY_S = 1.0     # HS-76.19 MINIMUM hold before offering a
                                   # closed rescue candidate — never before
                                   # the segmentation pipeline releases the
                                   # audio either (StreamVad.in_utterance,
                                   # the replay of this session proved a
                                   # fixed delay alone loses to a dynamic
                                   # long-window hold). Forensics: the
                                   # rescue beat the VAD's covering segment
                                   # to the worker by ~250 ms on EVERY one
                                   # of the 12 word utterances — the
                                   # rescuer closes after 250 ms sub-floor,
                                   # the detector only after 500 ms, and
                                   # word segments emit burst-end +
                                   # ~0.5-0.7 s — so mid-sentence bursts
                                   # reached the gate before the segment
                                   # that should suppress them could exist.
                                   # Held in real captured audio
                                   # (frame-quantized by actual frame
                                   # length), then offered: the emitted-
                                   # bounds ring does the suppression.

    def __init__(self, *, set_state: Callable[[str], None],
                 engine, paste: Callable[[str], None],
                 emit: Callable[[str], None],
                 end_silence_s: float = 1.5,
                 vad_threshold: float = 0.5,
                 dynamic_end_silence: bool = False,
                 end_silence_short_s: float = 0.5,
                 end_silence_long_s: float = 1.5,
                 long_after_s: float = 2.0,
                 preroll_s: float = 1.0,
                 min_speech_duration: float = 0.25,
                 denoise: bool = False,
                 agc_target_dbfs: float = DEFAULT_AGC_TARGET_DBFS,
                 gate: CommandGate | None = None,
                 gate_match: Callable[[str], bool] | None = None,
                 energy_rescue: bool = False,
                 rescue_min_snr_db: float = DEFAULT_RESCUE_MIN_SNR_DB,
                 recorder: Callable[[], object] | None = None,
                 stream_vad: Callable[[], object] | None = None,
                 log: Callable[[str], None] | None = None,
                 dbg: DebugLog | None = None,
                 mode: str = "hold",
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
        self._dbg = dbg if dbg is not None else DebugLog(enabled=False)
        self._mode = mode
        # speech-mode gate skip (owner ruling 2026-11-24): the same live
        # long_after_s the dynamic end-silence machine holds — in toggle
        # mode a segment whose speech is at least this long is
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
        # debug-mode (HS-76.8) session state: sid from open_session, the two
        # segment counters (reader emits, worker consumes — same order, so
        # the same g numbers), set to "" when the capture is closed.
        self._sid = ""
        self._seg_n = 0
        self._done_n = 0

    def press(self) -> None:
        """ptt on_press: start the recorder stream + a fresh streaming VAD
        and arm both threads. A second press while live (auto-repeat raced
        past the ptt gate) is a no-op — the session is already open."""
        if self._reader is not None:
            return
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
            self._set_state("idle")
            return
        self._rec, self._vad, self._stage = rec, vad, stage
        self._seg_n = self._done_n = 0
        self._dbg.context = {}
        if self._dbg.enabled:
            self._sid = self._dbg.open_session(self._mode, True, self._cfg_snapshot)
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
        self._worker = threading.Thread(target=self._work, name="voicectl-live-worker",
                                        daemon=True)
        self._worker.start()
        self._reader = threading.Thread(target=self._read, name="voicectl-live-reader",
                                        daemon=True)
        self._reader.start()
        self._set_state("rec")

    def release(self) -> None:
        """ptt on_release (hold: key up; toggle: the second press): stop the
        stream, flush the tail of a mid-sentence utterance into the queue,
        then let the worker finish so every paste has landed before the tray
        flips to idle — the order guarantee, bounded by DRAIN_TIMEOUT_S."""
        if self._released:  # a stop with no open session (press failed earlier)
            return
        self._released = True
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
        audio and text must not linger, and nothing pastes after the kill."""
        rec, vad, reader = self._rec, self._vad, self._reader
        self._rec, self._vad, self._stage = None, None, None
        self._killed = True  # the worker drops even a finished transcript now
        if rec is not None and not getattr(rec, "stopped", True):
            try:
                rec.stop()
            except Exception as e:  # a wedged pw-record must not block shutdown
                self._log(f"live recorder stop failed: {e}")
        self._stop_reader.set()
        if reader is not None:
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
        cap_bytes = int(self.GATE_RAW_CAP_S * SAMPLE_RATE) * 2
        with self._raw_lock:
            self._raw_buf.extend(frame)
            over = len(self._raw_buf) - cap_bytes
            if over > 0:
                del self._raw_buf[:over]
                self._raw_base += over // 2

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
        with self._raw_lock:
            start = max(b.lo - ctx, self._raw_base)
            stop = min(b.hi + ctx, self._raw_base + len(self._raw_buf) // 2)
            if start >= stop:
                return None
            return bytes(self._raw_buf[(start - self._raw_base) * 2:
                                       (stop - self._raw_base) * 2])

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
        loud run, and in toggle mode the command lane does not accept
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
        RESCUE_OFFER_DELAY_S minimum expired. rescue_burst fires at the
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

    def _read(self) -> None:
        """Reader thread: recorder frame -> StreamVad -> queue. stop() closes
        the pipe, the next frame() returns None, the loop ends. Per-session
        locals: release() clears the attributes concurrently, and the vad must
        never be used after release()'s flush — that flush only runs once this
        thread is out (it joins us first). One rescue candidate at a time is
        held back for RESCUE_OFFER_DELAY_S of captured audio before it is
        offered (see the pending slot below); a hold still open at loop end —
        release/teardown/EOF — is discarded with the session: it was never
        offered."""
        rec, vad = self._rec, self._vad
        stage = self._stage  # None unless [denoise] is on — then the frame
                             # path below is byte-identical to the old one
        frames = 0
        # with the gate unwired the raw copy is never kept at all: the
        # no-gate session touches no extra audio, exactly as before
        gate_wired = self._gate is not None and self._gate_match is not None
        # rescue is a gate consumer (it decodes through the gate only), so
        # it arms together with it — no gate, no rescuer, no behavior change
        # (owner ruling 2026-11-24): the speech-mode latch is a toggle-mode
        # concept (hold sessions already bound a command to one press), so
        # outside toggle the feature stays off — speech_mode_s 0.0.
        rescuer = (EnergyRescuer(
                       min_snr_db=self._rescue_min_snr_db,
                       speech_mode_s=(self._long_after_s
                                      if self._mode == "toggle" else 0.0))
                   if gate_wired and self._energy_rescue else None)
        self._rescuer = rescuer
        # rescue offer delay (HS-76.19, RESCUE_OFFER_DELAY_S): the rescuer
        # closes 250 ms before the detector even starts its end-silence
        # window, so an immediate offer always wins a race the VAD must
        # win — the emitted-bounds ring can only suppress a candidate the
        # segment reached BEFORE. Hold the closed candidate here until
        # RESCUE_OFFER_DELAY_S of REAL captured audio has gone by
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
        offer_after = int(self.RESCUE_OFFER_DELAY_S * SAMPLE_RATE)
        try:
            while not self._stop_reader.is_set():
                frame = rec.frame()
                if frame is None:
                    break
                frames += 1
                audio_pos += len(frame) // 2
                self._dbg.frame(frame)  # no-op unless debug mode is on;
                                        # always the RAW mic frame — the tee
                                        # is evidence of what the mic gave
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
                    if (pending is not None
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
                if (dur is not None and dur <= CommandGate.WORD_SPEECH_MAX_S
                        and self._overlaps_delivered(bounds)):
                    # one utterance, one command: a rescue already consumed
                    # this exact audio (the same word the VAD closed on), so
                    # neither the gate re-match nor a text paste may follow.
                    self._log(f"live segment {g} skipped "
                              f"(audio already delivered as command)")
                    if self._dbg.enabled and self._sid:
                        self._dbg.event("segment_skip", sid=self._sid, g=g,
                                        reason="delivered",
                                        start_sample=bounds[0],
                                        end_sample=bounds[1])
                    continue
                if gctx is not None and self._gate_on():
                    if (self._mode == "toggle" and dur is not None
                            and dur >= self._long_after_s):
                        # speech mode (owner ruling 2026-11-24): the
                        # end-silence machine already classified this much
                        # speech as transcription-class — in toggle mode
                        # the command lane does not accept it. A
                        # mid-sentence phrase whose restricted decode
                        # contains a map phrase must never route the whole
                        # segment (the live double-fire bug); the sentence
                        # is transcribed instead.
                        self._log(f"live segment {g} gate skipped "
                                  f"(speech mode, {dur:.2f} s of speech)")
                        if self._dbg.enabled and self._sid:
                            self._dbg.event("segment_skip", sid=self._sid,
                                            g=g, reason="speech_mode",
                                            start_sample=bounds[0],
                                            end_sample=bounds[1])
                    else:
                        try:
                            gtxt = self._gate.text(pcm_float(gctx), dur)
                        except (RuntimeError, ValueError) as e:
                            self._gate_off = True
                            self._log(f"command gate disabled "
                                      f"({e.__class__.__name__}: {e})")
                        else:
                            if self._gate_match(gtxt):
                                if self._killed:
                                    # kill switch: nothing pastes after the kill
                                    break
                                if self._dbg.enabled and self._sid:
                                    # so deliver()'s route event carries this segment
                                    self._dbg.context = {"sid": self._sid,
                                                         "g": g}
                                try:
                                    self._paste(gtxt)  # exact command phrase
                                except (RuntimeError, OSError) as e:
                                    self._paste_fails += 1
                                    self._log(f"live paste failed: {e}")
                                    self._dbg.context = {}
                                    self._emit(gtxt)
                                # routed: this segment never reaches the engine
                                continue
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
        failing paste falls back to the emit sink. The debug event carries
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
        self._rescue_event(g, fired=True, phrase=gtxt)
        # delivered ledger (see _rescue_delivered): the window this command
        # consumed — burst plus its ±0.5 s context — is now owned by the
        # command lane. The VAD's segment for the same word arrives next
        # and gets skipped in _work instead of pasting a second time.
        self._rescue_delivered.append((cand.start_sample, cand.stop_sample))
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


def _config_path(config_path: Path | None) -> Path:
    """Config file for the non-[stt] tables, same search order as load_profile."""
    if config_path is not None:
        return config_path
    env = os.environ.get("VOICECTL_CONFIG")
    return Path(env) if env else _REPO_ROOT / "voicectl.toml"


def exec_restore_ms(config_path: Path | None = None) -> int:
    """[exec] restore_ms: how long paste_text waits after Ctrl+V before putting
    the previous clipboard back (the paste target fetches the selection during
    that window). RESTORE_MS (the executor's own default) when the key is absent."""
    cfg = _config_path(config_path)
    if not cfg.is_file():
        return RESTORE_MS
    with cfg.open("rb") as fh:
        table = tomllib.load(fh).get("exec", {})
    return int(table.get("restore_ms", RESTORE_MS))


def exec_paste_keys(config_path: Path | None = None) -> tuple[str, dict[str, str]]:
    """[exec] paste_keys + [exec].paste_keys_by_class: the global paste chord
    and per-app overrides keyed by WM_CLASS class, merged over the text
    executor's built-ins (PASTE_KEYS / PASTE_KEYS_BY_CLASS). Every value is
    parse-validated here — a chord typo fails at startup like a [ptt] one,
    not silently mid-dictation. Returns (chord, overrides)."""
    cfg = _config_path(config_path)
    table: dict = {}
    if cfg.is_file():
        with cfg.open("rb") as fh:
            table = tomllib.load(fh).get("exec", {})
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


def exec_command_map_path(config_path: Path | None = None) -> Path:
    """[exec].command_map: the command-map TOML (HS-76.3). Relative values
    resolve against the repo root; the default is grammar/commands.toml —
    and an absent file is the empty map: commands off, paste-only daemon."""
    cfg = _config_path(config_path)
    if cfg.is_file():
        with cfg.open("rb") as fh:
            value = tomllib.load(fh).get("exec", {}).get("command_map")
        if value is not None:
            p = Path(str(value)).expanduser()
            return p if p.is_absolute() else _REPO_ROOT / p
    return _REPO_ROOT / "grammar" / "commands.toml"


def debug_config(config_path: Path | None = None) -> tuple[bool, int]:
    """[debug] enabled + chunk_s (HS-76.8): the debug capture is off unless
    the TOML or --debug turns it on. chunk_s is the continuous-audio WAV
    rotation step in seconds — small enough that a crash loses at most one
    open chunk, big enough that a session is a handful of files."""
    cfg = _config_path(config_path)
    table: dict = {}
    if cfg.is_file():
        with cfg.open("rb") as fh:
            table = tomllib.load(fh).get("debug", {})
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
    cfg = _config_path(config_path)
    table: dict = {}
    if cfg.is_file():
        with cfg.open("rb") as fh:
            table = tomllib.load(fh).get("denoise", {})
    target = table.get("agc_target_dbfs", DEFAULT_AGC_TARGET_DBFS)
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("[denoise].agc_target_dbfs must be a number (dBFS)")
    return (bool(table.get("enabled", False)),
            float(min(max(float(target), AGC_TARGET_RANGE[0]),
                      AGC_TARGET_RANGE[1])))


def commands_rescue_config(config_path: Path | None = None) -> tuple[bool, float]:
    """[commands] energy_rescue + rescue_min_snr_db (HS-76.18): the trial
    energy catcher (rescue.py) that runs the command gate on raw-stream
    bursts the VAD never claimed. Default ON (trial ruling) — set
    energy_rescue = false for the byte-identical pre-rescue behavior.
    rescue_min_snr_db is the burst threshold above the rolling p20 noise
    floor, clamped into RESCUE_MIN_SNR_RANGE (4..16 dB). Validation follows
    the [ptt] style: a wrong type raises at startup, and a boolean is not a
    number."""
    cfg = _config_path(config_path)
    table: dict = {}
    if cfg.is_file():
        with cfg.open("rb") as fh:
            table = tomllib.load(fh).get("commands", {})
    on = table.get("energy_rescue", True)
    if not isinstance(on, bool):
        raise ValueError("[commands].energy_rescue must be a boolean")
    snr = table.get("rescue_min_snr_db", DEFAULT_RESCUE_MIN_SNR_DB)
    if isinstance(snr, bool) or not isinstance(snr, (int, float)):
        raise ValueError("[commands].rescue_min_snr_db must be a number (dB)")
    return bool(on), float(min(max(float(snr), RESCUE_MIN_SNR_RANGE[0]),
                               RESCUE_MIN_SNR_RANGE[1]))


# The one command suppressed while the overview is open (owner ruling
# 2026-11-25): field bug — "console" said to narrow the overview search was
# fuzzy-matched by the command gate (difflib 0.737 >= FUZZY_RATIO 0.7) onto
# the map phrase "open console"; the router launched a new Konsole and the
# overview died. Keyed on action+target, not on the phrase: map entries have
# no ids, a phrase rename must not silently rearm the launch, and every
# alias of the entry inherits the decline through the Command it matches.
_CONSOLE_LAUNCH = ("launch", "konsole")


def _opens_new_console(cmd: Command) -> bool:
    """True for the map entry that launches a Konsole window. Every other
    command — the overview toggle above all, and navigation — fires normally
    while the overview is open (ruling 2026-11-25)."""
    return (cmd.action, cmd.target) == _CONSOLE_LAUNCH


def make_deliver(cmap: CommandMap, restore_ms: int, paste_keys: str,
                 paste_keys_by_class: dict[str, str],
                 dbg: DebugLog | None = None) -> Callable[[str], None]:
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

    In debug mode every route lands in the session's events.jsonl (HS-76.8);
    sid/g come from dbg.context, set by the caller that owns the segment."""
    if dbg is None:
        dbg = DebugLog(enabled=False)

    def deliver(text: str) -> None:
        cmd = cmap.match(text)
        ov: bool | None = None
        if cmd is not None and _opens_new_console(cmd):
            # Ruling 2026-11-25: a new Konsole must never open on top of the
            # open overview — decline the match and let the dictation route
            # below type the utterance into the overview's search field. The
            # probe runs for this one command only; every other command
            # (overview toggle, navigation, ...) never pays for it.
            ov = overview_active()
            if ov:
                dbg.event("deliver", route="command_declined", cmd=cmd.raw,
                          action=cmd.action, target=cmd.target,
                          overview=text_probe_status())
                print(f"voicectl.daemon: overview open — command {cmd.raw!r} "
                      "declined, dictated to the search field instead",
                      file=sys.stderr)
                cmd = None
        if cmd is None:
            # One overview probe per dictation (the console decline above
            # reuses its outcome); it and the focused window class land in
            # the debug event, so a field session where text vanished is
            # diagnosable from events.jsonl alone.
            if ov is None:
                ov = overview_active()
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
                    type_text(text)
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
            paste_text(text, restore_ms=restore_ms, paste_keys=paste_keys,
                       paste_keys_by_class=paste_keys_by_class)
            dbg.event("deliver", route="paste", app=app,
                      overview=text_probe_status())
            print(f"voicectl.daemon: pasted {len(text)} chars "
                  f"(clipboard restored after {restore_ms} ms)", file=sys.stderr)
            return
        app = focused_window_class()
        target = resolve_target(cmd, app)
        try:
            executors.run(cmd, app)
        except Exception as e:  # RuntimeError/ValueError from the executors
            dbg.event("deliver", route="command", cmd=cmd.raw, action=cmd.action,
                      target=target, app=app,
                      error=f"{e.__class__.__name__}: {e}")
            print(f"voicectl.daemon: command {cmd.raw!r} -> {cmd.action} "
                  f"FAILED: {e.__class__.__name__}: {e}", file=sys.stderr)
            return
        dbg.event("deliver", route="command", cmd=cmd.raw, action=cmd.action,
                  target=target, app=app)
        print(f"voicectl.daemon: command {cmd.raw!r} -> {cmd.action} {target}"
              + (f" (app {app})" if cmd.in_ else ""), file=sys.stderr)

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


def _start_tray(name: str, on_kill):
    """The tray (Tray(name, on_kill) with start()/set_state()/stop()). Imported
    and started here, lazily and guarded: a tray library or a session bus can be
    missing (dev container, ssh) and an indicator that cannot draw must not take
    the dictation pipeline down with it."""
    try:
        from .tray import Tray
        tray = Tray(name, on_kill)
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
    (bench/results/gate-tune-2026-11-24.md: noisy 14/14, quiet 10/10,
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


def make_gate_match(cmap: CommandMap) -> Callable[[str], bool]:
    """The worker's command-lane predicate (LiveSession.gate_match): True
    when the gate's text is a map phrase, which the worker then delivers.

    The console command is declined while the overview is open (ruling
    2026-11-25) HERE, not only in deliver: a declined gate hit sends the
    segment on to the transcription engine, so the overview's search field
    receives the utterance as heard ("console") instead of the gate's
    phrase-substituted near-string ("open console", which the gate returns
    for any decode it scores onto the map phrase). The probe runs only when
    the matched entry is the console launch, so no other command pays for
    it."""
    def gate_match(text: str) -> bool:
        cmd = cmap.match(text)
        if cmd is not None and _opens_new_console(cmd) and overview_active():
            return False
        return cmd is not None
    return gate_match


def run(args) -> int:
    """Start every resident piece, then wait for a trigger or a signal."""
    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/VAD native lib import (OMP ordering)
    startup_diagnostics()  # before any warm/press path can fail
    restore_ms = args.restore_ms if args.restore_ms is not None else exec_restore_ms(args.config)
    # main() validates these at startup; getattr keeps hand-built Namespaces
    # (probes, tools) working with the executor's own defaults.
    paste_keys = getattr(args, "paste_keys", PASTE_KEYS)
    paste_keys_by_class = getattr(args, "paste_keys_by_class", PASTE_KEYS_BY_CLASS)
    cmap = getattr(args, "command_map", None)  # main() loads + audits at startup
    if cmap is None:
        cmap = load_map(exec_command_map_path(args.config))
    # Debug capture (HS-76.8): off unless [debug].enabled or --debug. The
    # object always exists; disabled means every call site is a no-op and
    # no directory is ever created.
    dbg = DebugLog(enabled=getattr(args, "debug", False),
                   chunk_s=getattr(args, "debug_chunk_s", 300))
    if dbg.enabled:
        print(f"voicectl.daemon: DEBUG capture ON — every session writes full "
              f"audio + an event log under {dbg.root} until deleted by hand "
              "(README: debug mode)", file=sys.stderr)
    dbg_cfg = {"engine": profile.engine, "mode": args.mode, "live": args.live,
               "end_silence_s": args.end_silence_s, "threads": profile.threads,
               # HS-76.16: a debug session is unreadable without knowing which
               # end-silence policy produced it; getattr keeps hand-built
               # Namespaces on the StreamVad defaults, like the reads below.
               "dynamic_end_silence": getattr(args, "dynamic_end_silence", False),
               "end_silence_short_s": getattr(args, "end_silence_short_s", 0.5),
               "end_silence_long_s": getattr(args, "end_silence_long_s", 1.5),
               "long_after_s": getattr(args, "long_after_s", 2.0),
               # HS-76.7: preroll + confirmation floor shape every segment
               # slice; same getattr pattern as the block above.
               "preroll_s": getattr(args, "preroll_s", 1.0),
               "min_speech_duration": getattr(args, "min_speech_duration", 0.25),
               # HS-76.18: which rescue policy produced this capture
               "energy_rescue": getattr(args, "energy_rescue", True),
               "rescue_min_snr_db": getattr(args, "rescue_min_snr_db",
                                            DEFAULT_RESCUE_MIN_SNR_DB)}
    deliver = make_deliver(cmap, restore_ms, paste_keys, paste_keys_by_class,
                           dbg)

    try:  # warm now, not on the first utterance (DESIGN §4)
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        print(f"voicectl.daemon: cannot start engine {profile.engine!r}: {e}", file=sys.stderr)
        print("voicectl.daemon: models live under $VOICECTL_OFFLOAD; if missing, "
              "run bench/fetch_models.sh", file=sys.stderr)
        return 1
    print(f"voicectl.daemon: engine {eng.name} warm, rss={rss_mib():.0f} MiB, "
          f"{profile.threads} threads", file=sys.stderr)

    # vad.py loads the silero model in the constructor (lazy sherpa import),
    # so the pipeline in use must be built here, before any press: live mode
    # gets the streaming segmenter, live = false the untouched batch trim.
    try:
        if args.live:
            # HS-76.5; the threshold getattr keeps hand-built Namespaces
            # (probes, tools) on the StreamVad default, like the reads above.
            # HS-76.16: same getattr pattern for the dynamic end-silence
            # block — off by default, so a hand-built Namespace reproduces
            # the static behavior without knowing the feature exists.
            stream_vad = StreamVad(args.end_silence_s,
                                   threshold=getattr(args, "vad_threshold", 0.5),
                                   min_speech_duration=getattr(args, "min_speech_duration", 0.25),
                                   dynamic_end_silence=getattr(args, "dynamic_end_silence", False),
                                   end_silence_short_s=getattr(args, "end_silence_short_s", 0.5),
                                   end_silence_long_s=getattr(args, "end_silence_long_s", 1.5),
                                   long_after_s=getattr(args, "long_after_s", 2.0),
                                   preroll_s=getattr(args, "preroll_s", 1.0))
            vad = None
        else:
            stream_vad = None
            vad = Vad()
    except (RuntimeError, ValueError, ImportError) as e:
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        print("voicectl.daemon: the VAD needs the sherpa-onnx package and the "
              "silero model in the interpreter above — re-run bench/setup_env.sh "
              "and bench/fetch_models.sh", file=sys.stderr)
        return 1

    can_paste, why = paste_available()
    if not can_paste:
        print(f"voicectl.daemon: cannot paste ({why}) — transcripts will print to stdout "
              "instead of landing in the focused app", file=sys.stderr)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):  # main thread, before the threads start
        signal.signal(sig, lambda *_: stop.set())

    session: dict[str, Recorder] = {}
    parts: dict[str, object] = {}  # tray/ptt cross-reference after construction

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
        print("voicectl.daemon: KILLED — capture muted, listener stopped; unmute with "
              f"`wpctl set-mute {DEFAULT_AUDIO_SOURCE} 0`", file=sys.stderr)
        ptt = parts.get("ptt")
        if ptt is not None:
            ptt.stop()
        stop.set()

    tray = _start_tray(TRAY_NAME, on_kill)
    parts["tray"] = tray

    # Live dictation state machine (HS-76.5): one object for the process,
    # driven by the ptt callbacks below. The StreamVad built at startup is
    # shared (warm detector, reset() per press); a raising paste in degraded
    # mode routes the worker to the emit sink, like the non-live path does.
    do_paste = deliver if can_paste else None
    if do_paste is None:
        def do_paste(text: str) -> None:
            raise RuntimeError(why)
    # vosk command gate (README §Commands; make_command_gate, evidence
    # bench/results/gate-tune-2026-11-24.md): armed only when the map has
    # commands. Vosk decides ROUTING only, and cmap.match stays the
    # confirmation predicate on the matched phrase (defense in depth) —
    # except the console command while the overview is open (make_gate_match,
    # ruling 2026-11-25).
    gate = None
    gate_match = None
    if args.live and cmap.commands:
        gate = make_command_gate(profile, cmap)
        if gate is not None:
            gate_match = make_gate_match(cmap)
    live = (LiveSession(set_state=set_state, engine=eng, paste=do_paste,
                        emit=emit_transcript, end_silence_s=args.end_silence_s,
                        vad_threshold=getattr(args, "vad_threshold", 0.5),
                        dynamic_end_silence=getattr(args, "dynamic_end_silence", False),
                        end_silence_short_s=getattr(args, "end_silence_short_s", 0.5),
                        end_silence_long_s=getattr(args, "end_silence_long_s", 1.5),
                        long_after_s=getattr(args, "long_after_s", 2.0),
                        preroll_s=getattr(args, "preroll_s", 1.0),
                        min_speech_duration=getattr(args, "min_speech_duration", 0.25),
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
                        stream_vad=lambda: stream_vad,
                        dbg=dbg, mode=args.mode, engine_snapshot=dbg_cfg)
            if args.live else None)

    def press() -> None:
        if parts.get("killed"):  # kill switch raced this press (or raced startup)
            print("voicectl.daemon: capture refused — kill switch is active", file=sys.stderr)
            return
        if live is not None:
            live.press()
            return
        try:
            rec = Recorder(next_wav(tmpfs_dir()), cap_s=CAP_S,
                           on_cap=lambda _dest: release())
            rec.start()
        except (RuntimeError, ValueError) as e:
            print(f"voicectl.daemon: capture failed: {e}", file=sys.stderr)
            set_state("idle")
            return
        session["rec"] = rec
        set_state("rec")

    def release() -> None:
        if live is not None:
            live.release()
            return
        rec = session.pop("rec", None)
        if rec is None:  # a stop with no open capture (e.g. the cap already fired)
            set_state("idle")
            return
        wav = rec.stop()
        set_state("think")
        text = ""
        sid = ""
        if dbg.enabled:  # HS-76.8: the whole clip becomes one debug session
            sid = dbg.open_session(args.mode, False, dbg_cfg)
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

    ptt = Ptt(key=args.key, mode=args.mode, on_press=press, on_release=release)
    parts["ptt"] = ptt
    try:
        ptt.start()
    except Exception as e:  # bad key name, or no X display (headless dev box)
        print(f"voicectl.daemon: no PTT listener ({e.__class__.__name__}: {_flat(e)}) — "
              "running with no trigger; the key needs the X11 session", file=sys.stderr)
    else:
        if args.live and args.mode == "hold":
            how = (f"hold {args.key} and talk — each utterance pastes when you "
                   "stop speaking, release ends the session")
        elif args.live:
            how = (f"press {args.key} to start live dictation — each utterance "
                   "pastes when you stop speaking, press again to end")
        elif args.mode == "hold":
            how = f"hold {args.key}, release to send"
        else:
            how = f"press {args.key} to start, press again to stop"
        print(f"voicectl.daemon: {how}; tray kill switch mutes the mic; Ctrl-C quits",
              file=sys.stderr)
    if parts.get("killed"):  # the kill button beat the listener to it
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
        ptt.stop()
        if tray is not None:
            tray.stop()
        eng = None  # last reference; the process exits next and frees the model
        print("voicectl.daemon: stopped", file=sys.stderr)
    return 0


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
    ap.add_argument("--mode", choices=MODES,
                    help="trigger mode: hold (default, [ptt].mode) or toggle")
    ap.add_argument("--no-live", action="store_true",
                    help="dictate one clip per session: capture until release, "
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
    args = ap.parse_args(argv)

    try:
        args.key = args.key or ptt_key(args.config)
        args.mode = args.mode or ptt_mode(args.config)
        args.live = not args.no_live and ptt_live(args.config)
        args.end_silence_s = ptt_end_silence_s(args.config)
        args.vad_threshold = ptt_vad_threshold(args.config)
        args.preroll_s = ptt_preroll_s(args.config)
        args.min_speech_duration = ptt_min_speech_duration(args.config)
        (args.dynamic_end_silence, args.end_silence_short_s,
         args.end_silence_long_s, args.long_after_s) = ptt_dynamic_config(args.config)
        args.denoise_enabled, args.denoise_agc_dbfs = denoise_config(args.config)
        args.energy_rescue, args.rescue_min_snr_db = \
            commands_rescue_config(args.config)
        args.paste_keys, args.paste_keys_by_class = exec_paste_keys(args.config)
        args.command_map = load_map(exec_command_map_path(args.config))
        dbg_on, args.debug_chunk_s = debug_config(args.config)
        args.debug = args.debug or dbg_on
    except ValueError as e:  # a [ptt]/[exec] typo, or a map failing schema/audit
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2
    try:
        return run(args)
    except FileNotFoundError as e:  # an explicit $VOICECTL_CONFIG that does not exist
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
