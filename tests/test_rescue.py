#!/usr/bin/env python
"""tests/test_rescue.py — energy-rescue lane proof.

The live VAD misses isolated 100-200 ms words ("up") entirely (probe
silero never fires even at threshold 0.1), while the same windows
decoded by the vosk restricted-grammar gate hit 11/11. The lane under test:
a floor-relative EnergyRescuer on the RAW pre-denoise frames feeds only
VAD-unclaimed, VAD-overlap-free bursts to the command gate; a map-phrase
match routes the command EXACTLY like a normal gate hit, every miss is
dropped without ever reaching the transcription engine.

Sections:
  a. EnergyRescuer state machine on synthetic audio (open/close/warmup/cap,
     floor tracking on ramped noise, merge rule, reset).
  b. LiveSession wiring over fakes (fake recorder/VAD/gate): candidate ->
     gate-only decode -> one paste of 'up'; non-match -> zero pastes AND
     zero transcribes; VAD overlap -> suppressed; disabled or gate-less ->
     no rescuer constructed; the offer delay ([commands].rescue_offer_delay_s,
     held at 1.0 s by the test helper wherever frame arithmetic depends on
     it) makes the VAD win the race to the queue, a pending hold is replaced
     by a newer close, and a true miss still fires after the hold.
  c. Real vosk: the 4 missed-'up' fixtures (debug-captures/session-
     20261124T203048, VAD-uncclaimed windows at 4.08/8.91/15.33/29.07 s)
     through the rescuer -> CommandGate with the LIVE 8-phrase map ->
     match 'up' 4/4; the session's own noise-floor minute -> no match.
  d. Double-fire guard: a 'page down' fixture the VAD claimed is
     suppressed (fake bounds, zero rescue decodes), and its standalone
     rescue decode matches 'page down', not 'down' — crosstalk ratios
     printed, nothing tuned.

Plain script: PASS/FAIL lines, exit 1 on failure (tests/test_preroll.py
shape). Real-vosk sections skip with a printed reason when the model or
module is absent; the synthetic ones never need it.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from voicectl.commandgate import CommandGate
from voicectl.daemon import (DEFAULT_RESCUE_MIN_SNR_DB, RESCUE_MIN_SNR_RANGE,
                             DEFAULT_RESCUE_OFFER_DELAY_S,
                             RESCUE_OFFER_DELAY_RANGE,
                             LiveSession, commands_rescue_config)
from voicectl.debuglog import EVENTS
from voicectl.grammar import load_map, normalize
from voicectl.rescue import EnergyRescuer, FRAME_SAMPLES
from voicectl.stt.engines import SAMPLE_RATE, decode_pcm_int16_to_float
from voicectl.vad import SegmentBounds

from _support import FakeRec, check, summary, wait_until  # noqa: E402

SR = SAMPLE_RATE
FIXDIR = Path(__file__).resolve().parent / "audio" / "short-words"
NOISY_FIX = Path(__file__).resolve().parent / "audio" \
    / "pagedown-noisy-raw" / "n00.wav"
REPO = Path(__file__).resolve().parents[1]


# ----------------------------------------------------- synthetic frame audio

RNG = np.random.default_rng(20261124)


def frames(noise_amp: float, burst: list[int], loud_amp: float) -> list[bytes]:
    """Recorder-shaped 160 ms s16le frames (20 long): room noise everywhere,
    loud noise on the frame indices in `burst` (empty list = all quiet)."""
    out = []
    for i in range(burst[-1] + 20 if burst else 20):
        amp = loud_amp if i in burst else noise_amp
        x = RNG.normal(0.0, amp, FRAME_SAMPLES)
        out.append(np.clip(x, -32768, 32767).astype("<i2").tobytes())
    return out


def wav_frames(path: Path) -> list[bytes]:
    with wave.open(str(path), "rb") as fh:
        assert fh.getnchannels() == 1 and fh.getsampwidth() == 2 \
            and fh.getframerate() == SR, f"{path}: want mono 16 kHz s16le"
        data = fh.readframes(fh.getnframes())
    n = FRAME_SAMPLES * 2
    return [data[i:i + n] for i in range(0, len(data), n)]


def zero_frames(count: int) -> list[bytes]:
    return [bytes(2 * FRAME_SAMPLES)] * count


# ------------------------------------------------------------ (a) state machine

def test_the_rescuer_opens_a_burst_at_floor_plus_snr_and_emits_one_candidate_when_it_closes():
    """Burst opens on the first frame >= floor + min_snr, closes after
    close_ms (2 frames at defaults) of sub-floor frames; the candidate
    carries context beyond the burst and honest positions."""
    r = EnergyRescuer()
    fr = frames(40, [14, 15], 3000)
    out = [r.feed(f) for f in fr]
    cands = [c for c in out if c is not None]
    check("one candidate per burst close", len(cands) == 1)
    if not cands:
        return
    c = cands[0]
    # frame 14..15 loud -> burst [35840, 40960); close on frame 17
    check("burst positions on the frame clock",
          c.burst_start_sample == 14 * FRAME_SAMPLES
          and c.burst_end_sample == 16 * FRAME_SAMPLES)
    check("candidate = burst + 0.5 s context both sides (ring-clamped)",
          c.start_sample == 14 * FRAME_SAMPLES - int(0.5 * SR)
          and c.stop_sample <= 16 * FRAME_SAMPLES + int(0.5 * SR)
          and len(c.samples) == c.stop_sample - c.start_sample)
    check("candidate audio is RAW (not zeros, not the burst alone)",
          len(c.samples) > 4 * FRAME_SAMPLES
          and max(abs(s) for s in c.samples) > 0.05)
    check("warm/floor probes", r.warm and r.floor_db is not None
          and r.floor_db < -40)


def test_a_loud_burst_during_the_warmup_window_never_opens_a_burst_or_yields_a_candidate():
    """The first ~2 s only seed the floor: a loud burst inside warmup never
    opens a burst and never yields a candidate."""
    r = EnergyRescuer()
    fr = frames(40, [3, 4, 5], 3000)  # burst at frames 3-5 = 0.48 s < 2 s
    out = [r.feed(f) for f in fr]
    check("warmup burst yields no candidate and never opened a burst",
          not any(c is not None for c in out) and not r._open)


def test_a_burst_longer_than_the_cap_is_dropped_counted_once_and_the_rescuer_keeps_working():
    """A burst over the 2.5 s cap is dictation-shaped: no candidate, one
    count, and the rescuer keeps working after."""
    r = EnergyRescuer()
    fr = frames(40, list(range(14, 34)), 3000)  # 20 frames = 3.2 s loud
    out = [r.feed(f) for f in fr]
    check("capped burst returns no candidate", not any(c for c in out))
    check("capped burst counted once", r.capped == 1)
    after = [r.feed(f) for f in (frames(40, [0], 3000)[0],
                                 frames(40, [0], 3000)[0]) + tuple(
                                 [frames(40, [13], 3000)[0]] * 3)]
    check("rescuer catches the next short burst after a cap",
          any(c is not None for c in after))


def test_the_energy_floor_rises_with_the_room_so_a_weak_word_no_longer_clears_it():
    """Floor = p20 of the rolling window: after the room gets loud, the same
    absolute word level no longer clears floor+8, a clearly-louder word
    still does; and a gap shorter than close_ms keeps one burst."""
    r = EnergyRescuer()
    q = frames(40, [], 0)[0]            # quiet room frame (-57.5 dBFS)
    weak = frames(400, [], 0)[0]        # "word" frame, -38 dBFS
    loud_room = frames(800, [], 0)[0]   # the room getting loud: -32.8 dBFS
    loud = frames(4000, [], 0)[0]       # "word" frame, -18 dBFS

    def burst_and_close(word):
        outs = [r.feed(f) for f in (word, word, q, q)]
        return any(c is not None for c in outs)

    for _ in range(20):
        r.feed(q)
    fired_quiet = burst_and_close(weak)          # floor -58: weak clears it
    for _ in range(180):                         # loud room fills the window
        r.feed(loud_room)
    fired_weak_after = burst_and_close(weak)     # same level is now BELOW floor
    fired_loud_after = burst_and_close(loud)     # clearly above floor+8
    check("quiet floor catches a weak word", fired_quiet)
    check("loud floor rejects the same weak level", not fired_weak_after)
    check("loud floor still catches a clearly louder word", fired_loud_after)
    # merge rule: 1-frame gap (< close 2 frames) stays one burst
    r3 = EnergyRescuer()
    for _ in range(16):
        r3.feed(q)
    l = frames(1000, [], 0)[0]
    outs = [r3.feed(f) for f in (l, l, q, l, l, q, q)]
    check("gap shorter than close_ms merges into ONE candidate",
          sum(c is not None for c in outs) == 1)
    r3.reset()
    check("reset clears floor/warm/ring", r3.floor_db is None
          and not r3.warm and len(r3._ring) == 0)


def test_feeding_an_odd_number_of_bytes_raises_because_sixteen_bit_frames_are_two_bytes():
    r = EnergyRescuer()
    try:
        r.feed(b"\x00\x01\x02")
        ok = False
    except ValueError:
        ok = True
    check("odd byte count raises (s16le frames only)", ok)


def test_loud_frames_spanning_two_seconds_latch_speech_mode_and_continuous_quiet_unlatches_it():
    """Speech-mode latch: loud frames merged
    across gaps < 0.4 s that span >= 2.0 s latch in_speech_mode; >= 1.0 s
    of continuous quiet unlatches; two short runs across a longer gap,
    a disabled latch (0.0/None) and a reset never latch."""
    r = EnergyRescuer()
    q = frames(40, [], 0)[0]
    l = frames(40, [0], 3000)[0]
    check("off during warmup", not r.in_speech_mode)
    for _ in range(14):
        r.feed(q)
    check("off while quiet", not r.in_speech_mode)
    # ~3.4 s run: 7 loud, 0.32 s gap, 7 loud, 0.32 s gap, 7 loud
    for f in [l] * 7 + [q] * 2 + [l] * 7 + [q] * 2 + [l] * 7:
        r.feed(f)
    check("merged run >= 2.0 s latches speech mode", r.in_speech_mode)
    for _ in range(8):
        r.feed(q)
    check("1.28 s of continuous quiet unlatches", not r.in_speech_mode)
    # two 1.28 s runs separated by 0.64 s (> 0.4 s): never latches
    r2 = EnergyRescuer()
    for f in [q] * 14 + [l] * 8 + [q] * 4 + [l] * 8:
        r2.feed(f)
    check("two short runs across a >0.4 s gap never latch",
          not r2.in_speech_mode)
    # feature off: 0.0 and None both mean never latches
    for off in (0.0, None):
        r3 = EnergyRescuer(speech_mode_s=off)
        for f in [q] * 14 + [l] * 20:  # 3.2 s continuous loud
            r3.feed(f)
        check(f"speech_mode_s={off!r}: never latches", not r3.in_speech_mode)
    # reset() is the full clear
    r.reset()
    check("reset clears speech mode", not r.in_speech_mode)


# --------------------------------------------------- (b) LiveSession over fakes

PHRASES = ("page down", "page up", "down", "up", "play", "pause",
           "show overview", "open console")


class ScriptVad:
    """StreamVad stand-in with bounds_out. Emission at a given NON-EMPTY
    feed index returns the current frame as 'speech' with hand-set bounds —
    enough to exercise the overlap suppression; no sherpa, no audio truth.

    utterance_frames mirrors StreamVad.in_utterance for the offer gate:
    in_utterance() is True while the newest NON-EMPTY feed index sits in
    the set. The daemon reads it once per iteration, at the bottom of the
    loop AFTER that frame's feed()/emissions, so a frame in the set
    vetoes the offer on that frame's check — the set spells out exactly
    which frames the pipeline is 'still holding the audio' on."""

    def __init__(self, emissions: dict[int, SegmentBounds],
                 utterance_frames=()) -> None:
        self.emissions = emissions
        self.bounds_out: list[SegmentBounds] = []
        self._utterance = set(utterance_frames)
        self._last = -1
        self._n = 0

    def reset(self) -> None:
        self.bounds_out = []
        self._last = -1

    def in_utterance(self) -> bool:
        return self._last in self._utterance

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        self.bounds_out = []
        i = self._n
        self._n += 1
        self._last = i
        b = self.emissions.get(i)
        if b is None:
            return []
        self.bounds_out = [b]
        return [decode_pcm_int16_to_float(frame)]

    def flush(self) -> list[float]:
        self.bounds_out = []
        return []

    def close(self) -> None:
        pass


class SpyEngine:
    """Primary (parakeet) engine: records every call; rescue must make that
    list EMPTY."""

    def __init__(self) -> None:
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        self.sizes.append(len(source[1]))
        return ""


class ScriptGate:
    """CommandGate seam: scripted text() answers, records audio lengths."""

    def __init__(self, texts=()) -> None:
        self._texts = iter(texts)
        self.audio_n: list[int] = []
        self.raise_exc: Exception | None = None

    def routing_text(self, slice: list[float],
             speech_s: float | None = None) -> str:
        self.audio_n.append(len(slice))
        if self.raise_exc is not None:
            raise self.raise_exc
        return next(self._texts, "")


def rescue_frames() -> list[bytes]:
    """14 quiet warmup frames (floor seeded, warm at 13), loud burst on
    frames 14-15, quiet tail: one candidate closes at frame 17."""
    return frames(40, [14, 15], 3000)


class DbgSpy:
    """DebugLog-shaped event sink for the offer-gate tests: enabled=True
    so the daemon's debug branches run and open_session hands back the
    sid they require; every event(ev, **fields) call is recorded against
    the REAL debuglog.EVENTS contract (unknown field = assertion failure,
    so the test also proves rescue_burst's new fields are contractual)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.enabled = True
        self.context: dict = {}

    def open_session(self, mode: str, live: bool, cfg) -> str:
        return "s1"

    def close_session(self) -> None:
        pass

    def frame(self, frame: bytes) -> None:
        pass

    def segment_file(self, g: str, pcm: bytes) -> str:
        return f"seg-{g}.wav"

    def event(self, ev: str, **fields) -> None:
        assert ev in EVENTS, ev
        assert set(fields) <= set(EVENTS[ev]), (ev, sorted(fields))
        self.events.append((ev, fields))

    def rescue_bursts(self) -> list[dict]:
        return [f for e, f in self.events if e == "rescue_burst"]


def run_rescue_session(frames, *, gate_texts=(), vad_emissions=None,
                       energy_rescue=True, gate=None, engine=None,
                       long_after_s=2.0, utterance_frames=(),
                       rescue_offer_delay_s=1.0, dbg=None):
    # The helper pins the offer hold at 1.0 s — every frame-arithmetic
    # fixture below was written against that hold. The production default
    # is [commands].rescue_offer_delay_s (0.5 s, audit); the
    # accessor + board cover that wiring, individual tests opt out via the
    # kwarg when the hold value IS the contract (e.g. the 0.0 control).
    rec = FakeRec(frames)
    vad = ScriptVad(vad_emissions or {}, utterance_frames)
    eng = engine or SpyEngine()
    g = gate or ScriptGate(gate_texts)
    states, pastes, emitted, logs = [], [], [], []
    sess = LiveSession(set_state=states.append, engine=eng,
                       paste=pastes.append, emit=emitted.append,
                       end_silence_s=1.5,
                       gate=g, gate_match=lambda t: normalize(t) in PHRASES,
                       energy_rescue=energy_rescue,
                       rescue_offer_delay_s=rescue_offer_delay_s,
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=logs.append, long_after_s=long_after_s,
                       dbg=dbg)
    sess.press()
    return {"sess": sess, "rec": rec, "vad": vad, "eng": eng, "gate": g,
            "states": states, "pastes": pastes, "emitted": emitted,
            "logs": logs, "dbg": dbg}


def drive_and_release(p) -> None:
    wait_until(p["rec"].idle)
    p["sess"].release()


def test_a_rescued_candidate_decodes_through_the_gate_once_and_pastes_the_map_phrase_without_touching_the_engine():
    """The promise: a burst the VAD never claimed reaches the gate ONCE,
    and a map-phrase decode pastes exactly once with the matched phrase —
    the primary engine never sees this audio."""
    p = run_rescue_session(rescue_frames(), gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), \
        "rescuer never built"
    drive_and_release(p)
    check("candidate decoded by the gate exactly once",
          p["gate"].audio_n and len(p["gate"].audio_n) == 1)
    check("gate heard the RAW candidate with context (longer than the burst)",
          p["gate"].audio_n and p["gate"].audio_n[0] > 3 * FRAME_SAMPLES)
    check("match pastes the map phrase exactly once", p["pastes"] == ["up"])
    check("rescue NEVER reaches the transcription engine", p["eng"].sizes == [])
    check("no logs on the happy path", not p["logs"])


def test_a_rescue_non_match_pastes_nothing_logs_once_and_is_never_transcribed():
    """Every miss shape (decode outside the map) is dropped silently: no
    paste, no emit, and — the lane's defining rule — NO transcription."""
    for text in ("[unk]", "", "page up down"):
        p = run_rescue_session(rescue_frames(), gate_texts=[text])
        drive_and_release(p)
        check(f"non-match {text!r}: zero pastes zero transcribes",
              not p["pastes"] and not p["emitted"]
              and p["eng"].sizes == [] and p["gate"].audio_n)
        ok_log = any("no command match" in s for s in p["logs"])
        check(f"non-match {text!r}: count-only log line", ok_log)


def test_a_raising_gate_on_a_rescue_candidate_drops_it_disables_the_gate_and_never_transcribes():
    """A raising gate on a rescue candidate: log, drop, gate disabled —
    and the candidate NEVER falls through to transcription."""
    g = ScriptGate()
    g.raise_exc = RuntimeError("vosk died")
    p = run_rescue_session(rescue_frames(), gate=g)
    drive_and_release(p)
    check("gate raise on rescue: no paste no transcribe",
          not p["pastes"] and p["eng"].sizes == [])
    check("gate raise on rescue: gate disabled for the session",
          p["sess"]._gate_off)
    check("gate raise on rescue: logged", any(
        "command gate disabled" in s for s in p["logs"]))


def test_a_candidate_covered_by_a_vad_emission_never_reaches_the_gate():
    """Double-fire guard: a segment the VAD emitted with bounds covering
    the burst window means the gate NEVER runs for the candidate."""
    # burst lives on frames 14-15 = [35840, 40960); emit a VAD segment on
    # feed 15 with bounds covering it (lo=0 keeps _gate_slice None, so a
    # gate call can ONLY come from the rescue path)
    b = SegmentBounds(raw_start=35000, raw_end=41500, lo=0, hi=41500)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"],
                           vad_emissions={15: b})
    drive_and_release(p)
    check("VAD-overlapping candidate: gate never called",
          p["gate"].audio_n == [])
    check("VAD-overlapping candidate: no rescue paste", p["pastes"] == [])
    # control: same frames, emission far away -> NOT suppressed
    b_far = SegmentBounds(raw_start=2560, raw_end=5120, lo=0, hi=5120)
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"],
                            vad_emissions={5: b_far})
    drive_and_release(p2)
    check("non-overlapping emission: candidate still decoded and pasted",
          p2["gate"].audio_n and p2["pastes"] == ["up"])


def test_holding_the_candidate_for_the_offer_delay_lets_the_vad_segment_win_the_race():
    """The session-20261124T223653 regression: the rescuer closes ~250 ms
    before the detector even starts its end-silence window, so the old
    immediate offer beat the sentence's segment to the worker on EVERY
    word utterance. Now the reader HOLDS the closed candidate for the
    configured offer delay (helper-pinned 1.0 s here — offer lands at frame
    24: close 17 + 7 frames of real audio) — the frame-22 emission, bounds
    covering the burst, is
    ringed first and the existing overlap ring drops the candidate at
    offer time: the gate never runs, nothing pastes."""
    b = SegmentBounds(raw_start=35000, raw_end=41500, lo=0, hi=41500)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"],
                           vad_emissions={22: b})
    drive_and_release(p)
    check("covering emission inside the hold: gate never called",
          p["gate"].audio_n == [])
    check("covering emission inside the hold: zero pastes",
          p["pastes"] == [])
    # sanity, the delay is the whole story: with the hold switched off the
    # frame-17 offer beats the frame-22 emission (ring empty) and the
    # command fires — exactly the live bug. The control passes the 0.0 s
    # hold straight to the constructor; nothing global is touched.
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"],
                            vad_emissions={22: b}, rescue_offer_delay_s=0.0)
    drive_and_release(p2)
    check("zero-delay control: the old race fires the command",
          p2["gate"].audio_n and p2["pastes"] == ["up"])


def test_a_burst_the_vad_never_claims_is_offered_when_the_hold_expires_and_pastes_once():
    """The rescue's reason to exist survives the hold: a burst the VAD
    never claims is offered when the hold expires. 8 real trailing
    frames (>= the helper-pinned 1.0 s hold, frame-quantized) carry the hold
    past the end of the stream, so the offer lands BEFORE release() —
    gate once, one paste 'up', never transcribed."""
    # burst 14-15 closes at frame 17; frames 18..25 = 8 real frames of
    # hold, offer at frame 24, two frames before the stream runs out
    p = run_rescue_session(rescue_frames()[:26], gate_texts=["up"],
                           dbg=DbgSpy())
    drive_and_release(p)
    check("true miss: gate ran exactly once after the hold",
          len(p["gate"].audio_n) == 1)
    check("true miss: one paste 'up'", p["pastes"] == ["up"])
    check("true miss: rescue audio never transcribed",
          p["eng"].sizes == [])
    # the hold as events.jsonl sees it: exactly one rescue_burst, held at
    # least the 1.0 s floor of AUDIO, released by the floor (no VAD in
    # this test ever vetoed an offer check)
    evs = p["dbg"].rescue_bursts()
    check("true miss: one rescue_burst event", len(evs) == 1)
    check("true miss: held_s >= 1.0 of audio, released_by floor",
          evs and evs[0]["held_s"] >= 1.0
          and evs[0]["released_by"] == "floor")


def test_a_newer_burst_inside_the_hold_replaces_the_pending_candidate_and_only_the_newer_is_offered():
    """Two bursts 0.64 s apart (close 17, close 23): the second closes
    inside the first's 1.0 s hold, so the pending candidate is dropped
    with one count-only log line and only the NEWER candidate is ever
    offered — exactly one gate decode."""
    p = run_rescue_session(frames(40, [14, 15, 20, 21], 3000),
                           gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), \
        "rescuer never built"
    drive_and_release(p)
    check("replaced candidate: exactly one gate decode",
          len(p["gate"].audio_n) == 1)
    check("replaced candidate: one count-only replacement log line",
          sum("pending candidate replaced" in s for s in p["logs"]) == 1)
    check("replaced candidate: the second burst still fires once",
          p["pastes"] == ["up"])


def test_the_rescue_offer_waits_until_the_pipeline_releases_a_held_utterance():
    """The replay regression (session-20261124T223653 through the real
    pipeline): a dynamic long-window sentence emits only at speech_end +
    ~1.5-2.5 s, so the 1.0 s floor expires (frame 24) while the pipeline
    still HOLDS the segment — in_utterance() True on frames 17..25. The
    offer gate refuses until the pipeline releases: the covering emission
    lands at frame 26, gets ringed, and the offer that iteration is
    suppressed — gate never runs. Control: the same frames with the
    pipeline never in utterance — offer at frame 24, no emission, 'up'
    fires exactly once."""
    b = SegmentBounds(raw_start=35000, raw_end=41500, lo=0, hi=41500)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"],
                           vad_emissions={26: b},
                           utterance_frames=set(range(17, 26)),
                           dbg=DbgSpy())
    drive_and_release(p)
    check("held utterance defers the offer to the covering emission",
          p["gate"].audio_n == [] and p["pastes"] == [])
    # the hold as events.jsonl sees it: the offer DID happen at frame 26
    # (then the ring dropped the candidate — no paste), and its event
    # says so: released by the utterance veto, held well past the floor
    # across the veto window (rounding to whole frames, so compare with a
    # margin, never exactly)
    evs = p["dbg"].rescue_bursts()
    check("utterance release: one rescue_burst, released_by utterance",
          len(evs) == 1 and evs[0]["released_by"] == "utterance")
    check("utterance release: held_s clearly > 1.0 floor",
          evs and evs[0]["held_s"] >= 1.44)
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"],
                            utterance_frames=set())
    drive_and_release(p2)
    check("no in-utterance frames: floor alone governs, fires once",
          len(p2["gate"].audio_n) == 1 and p2["pastes"] == ["up"])


def test_the_session_builds_no_rescuer_when_energy_rescue_is_off_or_no_gate_is_wired():
    """energy_rescue=False, or the flag on with no gate wired (the rescue
    decodes THROUGH the gate — without it there is nothing to decode
    into): no rescuer object is ever constructed, and nothing is caught."""
    p = run_rescue_session(rescue_frames(), gate_texts=["up"],
                           energy_rescue=False)
    assert wait_until(p["rec"].idle, 5.0)
    check("flag off: no rescuer constructed", p["sess"]._rescuer is None)
    drive_and_release(p)
    check("flag off: gate never called, nothing pasted",
          p["gate"].audio_n == [] and p["pastes"] == [])
    # flag ON, gate seam absent (the daemon's no-map shape):
    rec = FakeRec(rescue_frames())
    vad = ScriptVad({})
    eng = SpyEngine()
    pastes: list[str] = []
    sess = LiveSession(set_state=lambda s: None, engine=eng,
                       paste=pastes.append, emit=lambda t: None,
                       energy_rescue=True,
                       recorder=lambda: rec, stream_vad=lambda: vad,
                       log=lambda m: None)
    sess.press()
    assert wait_until(rec.idle, 5.0)
    check("flag on but gate unwired: still no rescuer constructed",
          sess._rescuer is None)
    sess.release()
    check("flag on but gate unwired: nothing pasted, nothing transcribed "
          "into a paste", not pastes and eng.sizes == [])


def test_commands_rescue_config_ships_defaults_clamps_ranges_and_raises_on_a_non_numeric_value():
    """[commands] energy_rescue/rescue_min_snr_db ptt-style: default ON
    trial, type-raise (bool is not a number), clamp 4..16."""
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)

        def cfg(text: str) -> Path:
            p = d / f"cfg{len(list(d.iterdir()))}.toml"
            p.write_text(text, encoding="utf-8")
            return p

        check("absent table: defaults (True, 8.0, 0.5)",
              commands_rescue_config(cfg("x = 1\n"))
              == (True, 8.0, DEFAULT_RESCUE_OFFER_DELAY_S))
        check("explicit off honoured",
              commands_rescue_config(cfg('[commands]\nenergy_rescue = false\n'))
              == (False, 8.0, DEFAULT_RESCUE_OFFER_DELAY_S))
        on, snr, _ = commands_rescue_config(
            cfg('[commands]\nrescue_min_snr_db = 20\n'))
        check("rescue_min_snr_db clamped to range top",
              on and snr == RESCUE_MIN_SNR_RANGE[1])
        _, snr, _ = commands_rescue_config(
            cfg('[commands]\nrescue_min_snr_db = 1\n'))
        check("rescue_min_snr_db clamped to range bottom",
              snr == RESCUE_MIN_SNR_RANGE[0])
        _, snr, _ = commands_rescue_config(
            cfg('[commands]\nrescue_min_snr_db = 6\n'))
        check("in-range value passes through", snr == 6.0)
        _, _, delay = commands_rescue_config(
            cfg('[commands]\nrescue_offer_delay_s = 0.4\n'))
        check("rescue_offer_delay_s in-range value passes through",
              delay == 0.4)
        _, _, delay = commands_rescue_config(
            cfg('[commands]\nrescue_offer_delay_s = 5\n'))
        check("rescue_offer_delay_s clamped to range top",
              delay == RESCUE_OFFER_DELAY_RANGE[1])
        _, _, delay = commands_rescue_config(
            cfg('[commands]\nrescue_offer_delay_s = -1\n'))
        check("rescue_offer_delay_s clamped to range bottom",
              delay == RESCUE_OFFER_DELAY_RANGE[0])
        check("rescue_offer_delay_s default is the audited 0.5 s",
              DEFAULT_RESCUE_OFFER_DELAY_S == 0.5)
        for bad, why in (('[commands]\nenergy_rescue = "yes"\n',
                          "string energy_rescue"),
                         ('[commands]\nenergy_rescue = 1\n',
                          "int energy_rescue"),
                         ('[commands]\nrescue_min_snr_db = true\n',
                          "bool rescue_min_snr_db"),
                         ('[commands]\nrescue_min_snr_db = "8"\n',
                          "string rescue_min_snr_db"),
                         ('[commands]\nrescue_offer_delay_s = true\n',
                          "bool rescue_offer_delay_s"),
                         ('[commands]\nrescue_offer_delay_s = "0.5"\n',
                          "string rescue_offer_delay_s")):
            try:
                commands_rescue_config(cfg(bad))
                ok = False
            except ValueError:
                ok = True
            check(f"type-raise on {why}", ok)
    check("module default constant is the shipped trial value",
          DEFAULT_RESCUE_MIN_SNR_DB == 8.0)


def test_the_word_segment_matching_delivered_rescue_audio_is_skipped_without_a_second_paste_or_transcription():
    """One utterance, one command (the double-fire regression, owner field
    log): rescue fires 'up' for a burst, the VAD segment for the
    SAME word-length audio (bounds inside the candidate window) must be
    skipped outright — no second paste, no transcription of the word.
    Control: an OVERLAPPING but longer segment (> WORD_SPEECH_MAX_S — a
    sentence that merely contains the word) is NOT skipped: it transcribes
    like any other segment."""
    b_word = SegmentBounds(raw_start=36000, raw_end=41000, lo=0, hi=41000)
    # emitted at frame 26, AFTER the held candidate is offered (frame 24:
    # close 17 + 1.0 s hold, frame-quantized). An emission INSIDE the hold
    # now suppresses the candidate at offer time — that is the new race
    # (t_rescue_offer_delay_lets_vad_win); this test is the delivered-
    # LEDGER path, which only decides segments that arrive after the
    # command was already delivered, so its emission must trail the offer
    p = run_rescue_session(rescue_frames(), gate_texts=["up"],
                           vad_emissions={26: b_word})
    drive_and_release(p)
    check("word segment over delivered audio: one paste total",
          p["pastes"] == ["up"])
    check("word segment over delivered audio: never transcribed",
          p["eng"].sizes == [])
    check("word segment over delivered audio: skipped with a log line",
          any("already delivered" in s for s in p["logs"]))
    b_sentence = SegmentBounds(raw_start=27840, raw_end=49840,
                               lo=0, hi=49840)  # 1.375 s > the word cap
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"],
                            vad_emissions={26: b_sentence})
    drive_and_release(p2)
    check("long segment over delivered audio: transcribed, not skipped",
          len(p2["eng"].sizes) == 1 and p2["pastes"] == ["up"])


def test_a_single_word_map_phrase_fires_only_on_word_length_speech_decoded_as_that_word_alone():
    """Single-word map phrases are strict (CommandGate.WORD_SPEECH_MAX_S):
    the decode must BE the word alone, from word-length speech. Multi-word
    phrases keep the tuned fuzzy semantics untouched. match() is pure —
    the engine object is never touched here."""
    gate = CommandGate(object(), PHRASES)
    check("word 'down' from 0.5 s speech matches",
          gate.matched_map_phrase("down", 0.5) == "down")
    check("word 'down' from 3 s speech does NOT match",
          gate.matched_map_phrase("down", 3.0) is None)
    check("word match needs no duration evidence to fire",
          gate.matched_map_phrase("down") == "down")
    check("'[unk] down' is a sentence, not a word",
          gate.matched_map_phrase("[unk] down", 0.5) is None)
    check("'down [unk]' is a sentence, not a word",
          gate.matched_map_phrase("down [unk]", 0.5) is None)
    check("'down down' matches neither word once nor twice",
          gate.matched_map_phrase("down down", 0.5) is None)
    check("word at exactly the cap still fires",
          gate.matched_map_phrase("up", 1.3) == "up")
    check("word over the cap is rejected",
          gate.matched_map_phrase("up", 1.31) is None)
    check("multi-word 'page down' ignores the word cap",
          gate.matched_map_phrase("page down", 3.0) == "page down")
    check("multi-word fuzzy semantics unchanged ('page dwn')",
          gate.matched_map_phrase("page dwn", 3.0) == "page down")


def test_the_navigation_aliases_fire_only_on_their_own_words_not_on_sentences_that_contain_them():
    """/13/14/15 AC#3 — the dictation-collision guard for the five
    navigation entries and the page-reload entry, CommandGate armed with the
    REAL shipped 17-phrase map (same pure match() shape as
    t_word_match_rules; no engine touched).
    The owner's bare-word ruling leans entirely on this boundary: whole
    utterance or dictation. The sentence defense for the 2-word aliases in
    toggle mode sits underneath this: segments >= 2.0 s never reach the
    worker gate and the rescue offer waits for utterance release — pinned
    mechanically by t_speech_mode_skips_worker_gate and
    t_rescue_offer_waits_for_utterance_release above."""
    shipped = load_map(REPO / "grammar" / "commands.toml")
    gate = CommandGate(object(), shipped.phrases())
    check("'back' alone from 0.5 s fires", gate.matched_map_phrase("back", 0.5) == "back")
    check("'go back to the beginning' (3.0 s) does not fire",
          gate.matched_map_phrase("go back to the beginning", 3.0) is None)
    check("'talk me back to it' (4.0 s) does not fire",
          gate.matched_map_phrase("talk me back to it", 4.0) is None)
    # Without the word_key guard in commandgate.match(), '[unk] back [unk]'
    # fuzzy-steals the 2-word alias 'go back' (ratio 0.727 >= 0.7, and the
    # fuzzy lane has no word cap) — the single-word attractor hijack class
    # AC#3 names. Pinned None.
    check("'[unk] back [unk]' is a sentence, not a word or an alias",
          gate.matched_map_phrase("[unk] back [unk]", 0.5) is None)
    check("'[unk] forward [unk]' same guard ('forward' vs 'go forward' 0.824)",
          gate.matched_map_phrase("[unk] forward [unk]", 0.5) is None)
    check("'[unk] go back [unk]' still fires — genuine 2-word decode keeps "
          "the alias's fuzzy lane", gate.matched_map_phrase("[unk] go back [unk]", 0.9)
          == "go back")
    check("'home' alone fires with no duration evidence",
          gate.matched_map_phrase("home") == "home")
    check("'home stretch' (2.0 s) does not fire",
          gate.matched_map_phrase("home stretch", 2.0) is None)
    check("'take me home' (2.0 s) does not fire",
          gate.matched_map_phrase("take me home", 2.0) is None)
    check("'end' alone fires; 'the end of the meeting' (3.0 s) does not",
          gate.matched_map_phrase("end", 0.5) == "end"
          and gate.matched_map_phrase("the end of the meeting", 3.0) is None)
    check("HS-76.13 guard sentence ('...cancel the...') does not fire",
          gate.matched_map_phrase("in case of emergency cancel the", 4.0) is None)
    check("2-word alias own decode hits exact ('go back', 1.5 s)",
          gate.matched_map_phrase("go back", 1.5) == "go back")
    # 'reload'/'refresh' are single-word attractors too: the same guard that
    # keeps 'home' out of 'take me home' keeps them out of page-talk.
    check("'reload' alone from 0.5 s fires",
          gate.matched_map_phrase("reload", 0.5) == "reload")
    check("'reload the page' (2.0 s) does not fire",
          gate.matched_map_phrase("reload the page", 2.0) is None)
    # MEASURED, pinned as measured: report, do not tune.
    # [unk] is stripped from the fuzzy key, so one unknown sound before a
    # fully-heard phrase leaves the key phrase-shaped ('go back', ratio
    # 1.0) and the alias fires; the word_key guard does not apply because
    # the key is not a single word.
    check("MEASURED: 'unk go back' (0.9 s) fires 'go back'",
          gate.matched_map_phrase("unk go back", 0.9) == "go back")


def speech_mode_frames() -> list[bytes]:
    """Toggle speech-mode fixture: 14 quiet warmup frames, a 3.2 s loud
    stretch on frames 14-33 (> 2 s: latches speech mode; > 2.5 s cap: the
    burst closes on frames 34-35 capped, no candidate), a burst on 36-37
    riding the still-latched run (closes on 39, must be suppressed), 8
    quiet frames 40-47 (>= 1.0 s: unlatches), an isolated burst on 48-49
    (closes on 51, must fire normally), quiet tail."""
    return frames(40, list(range(14, 34)) + [36, 37, 48, 49], 3000)


def test_a_candidate_caught_while_in_speech_mode_never_reaches_the_gate():
    """Wiring: a candidate the rescuer caught while in
    speech mode NEVER reaches the gate and pastes nothing — the live bug's
    mid-sentence "open console" — while the control burst after the quiet
    unlatch fires normally (the delivered-audio ledger and the 1.3 s word
    rule sit under this, unchanged)."""
    p = run_rescue_session(speech_mode_frames(), gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), \
        "rescuer never built"
    rescuer = p["sess"]._rescuer  # release() privacy-clears the attribute
    assert wait_until(p["rec"].idle, 5.0)
    check("loud stretch closed one capped burst (no candidate)",
          rescuer.capped == 1)
    check("speech run unlatched after the quiet tail",
          not rescuer.in_speech_mode)
    drive_and_release(p)
    check("speech-mode burst: gate ran for the control burst only",
          len(p["gate"].audio_n) == 1)
    check("speech-mode burst: the only paste is the control command",
          p["pastes"] == ["up"])
    check("speech-mode suppression: one count-only log line",
          sum("speech mode" in s for s in p["logs"]) == 1)


def test_a_segment_at_least_as_long_as_the_long_floor_skips_the_worker_gate_and_transcribes():
    """Worker gate skip: a VAD segment whose raw speech
    spans >= long_after_s never runs the gate — the scripted "open
    console" decode cannot route the sentence, and the engine transcribes
    it once (the sentence survives). Normal-length segments routing through
    the gate is covered by t_rescue_candidate_pastes_command_once."""
    b = SegmentBounds(raw_start=16000, raw_end=50000, lo=16000, hi=50000)
    # 2.125 s span > 2.0 s long_after_s; lo-ctx >= 0 so the gate slice
    # exists — a gate call could only be skipped, never slice-starved
    p = run_rescue_session(frames(40, [], 0), gate_texts=["open console"],
                           vad_emissions={19: b})
    drive_and_release(p)
    check("toggle 2.125 s segment: gate never called",
          p["gate"].audio_n == [])
    check("toggle 2.125 s segment: nothing routed as a command",
          not p["pastes"] and not p["emitted"])
    check("toggle 2.125 s segment: engine transcribed it once",
          p["eng"].sizes == [FRAME_SAMPLES])
    check("toggle gate skip: one count-only log line",
          sum("speech mode" in s for s in p["logs"]) == 1)


# ------------------------------------------------------------- (c) real vosk

def vosk_engine():
    """The resident vosk engine, or None with the SKIP reason printed."""
    from voicectl.stt.engines import get_engine
    try:
        return get_engine("vosk")
    except Exception as e:
        print(f"SKIP real-vosk sections: {e}")
        return None


def rescuer_candidate_for(path: Path) -> list:
    """Drive one fixture wav through a fresh rescuer: 2.5 s of leading
    zeros seed the floor (any real audio then clears floor+8), then the
    wav, then silence frames close the burst. Returns all candidates."""
    r = EnergyRescuer()
    out = []
    for f in zero_frames(16) + wav_frames(path) + zero_frames(4):
        c = r.feed(f)
        if c is not None:
            out.append(c)
    return out


def test_the_real_vosk_rescuer_and_gate_fire_up_on_every_up_word_fixture(eng):
    """The measured promise end to end: every fixture window -> rescuer
    candidate -> CommandGate over the LIVE 8-phrase map (restricted
    decode_restricted on the vosk engine) -> match 'up', 4/4."""
    expected = json.loads((FIXDIR / "expected.json").read_text())
    names = sorted(n for n, want in expected.items() if want == "up")
    from voicectl.grammar import load_map
    cmap = load_map(REPO / "grammar" / "commands.toml")
    check("live map carries the HS-76.18 single words",
          {"up", "down"} <= set(cmap.phrases()))
    gate = CommandGate(eng, cmap.phrases())
    hits = 0
    for name in names:
        cands = rescuer_candidate_for(FIXDIR / name)
        texts = [gate.routing_text(c.samples) for c in cands]
        matches = [gate.matched_map_phrase(t) for t in texts]
        hit = "up" in matches
        hits += hit
        check(f"{name}: candidate decoded to a matched 'up' "
              f"(decodes={texts!r})", hit and len(cands) == 1)
    check(f"rescuer + gate fires 'up' on {len(names)}/{len(names)} fixtures",
          hits == len(names) == 4)


def test_the_real_vosk_decode_of_the_noise_floor_minute_matches_no_map_phrase(eng):
    """The session's own noise floor minute: whatever the rescuer makes of
    it, the gate decode ('[unk]' or '') matches NO map phrase — a quiet
    room cannot fire 'up'."""
    from voicectl.grammar import load_map
    cmap = load_map(REPO / "grammar" / "commands.toml")
    gate = CommandGate(eng, cmap.phrases())
    cands = rescuer_candidate_for(FIXDIR / "silence-01.wav")
    texts = [gate.routing_text(c.samples) for c in cands]
    fired = [gate.matched_map_phrase(t) for t in texts]
    check(f"noise floor: no match ({texts!r})", not any(fired))


# ------------------------------------------------------ (d) double-fire guard

def test_a_page_down_burst_already_claimed_by_the_vad_is_never_decoded_by_the_rescue():
    """The 'page down' case: same burst frames, VAD emission claiming them
    (fake bounds) -> rescue never decodes; control without emission ->
    rescue decodes and pastes 'page down'."""
    fr = frames(40, list(range(14, 20)), 3000)  # 6 loud frames = 0.96 s
    lo, hi = 14 * FRAME_SAMPLES, 20 * FRAME_SAMPLES
    b = SegmentBounds(raw_start=lo - 800, raw_end=hi + 2400, lo=0, hi=hi)
    p = run_rescue_session(fr, gate_texts=["page down"], vad_emissions={19: b})
    drive_and_release(p)
    check("'page down' claimed by VAD: rescue gate never called",
          p["gate"].audio_n == [])
    check("'page down' claimed by VAD: zero rescue pastes", p["pastes"] == [])
    p2 = run_rescue_session(fr, gate_texts=["page down"])
    drive_and_release(p2)
    check("uncalled burst: rescue decodes and pastes 'page down'",
          p2["pastes"] == ["page down"])


def test_the_real_noisy_page_down_fixture_matches_page_down_not_the_single_word_down(eng):
    """Crosstalk report, nothing tuned: the real noisy 'page down' fixture
    through the rescuer -> gate must match 'page down', NOT the new single
    word 'down'; the ratios are printed for the record."""
    import difflib
    from voicectl.grammar import load_map
    cmap = load_map(REPO / "grammar" / "commands.toml")
    gate = CommandGate(eng, cmap.phrases())
    cands = rescuer_candidate_for(NOISY_FIX)
    check("noisy 'page down' fixture produces a rescue candidate",
          len(cands) >= 1)
    if not cands:
        return
    text = gate.routing_text(cands[0].samples)
    key = " ".join(w for w in normalize(text).split() if w != "unk")
    r_pd = difflib.SequenceMatcher(None, key, "page down").ratio()
    r_dn = difflib.SequenceMatcher(None, key, "down").ratio()
    print(f"  crosstalk report: decode={text!r} "
          f"ratio('page down')={r_pd:.3f} ratio('down')={r_dn:.3f}")
    check("standalone rescue decode matches 'page down', not 'down'",
          gate.matched_map_phrase(text) == "page down")


VOSK = vosk_engine()

for case in (test_the_rescuer_opens_a_burst_at_floor_plus_snr_and_emits_one_candidate_when_it_closes,
             test_a_loud_burst_during_the_warmup_window_never_opens_a_burst_or_yields_a_candidate,
             test_a_burst_longer_than_the_cap_is_dropped_counted_once_and_the_rescuer_keeps_working,
             test_the_energy_floor_rises_with_the_room_so_a_weak_word_no_longer_clears_it,
             test_feeding_an_odd_number_of_bytes_raises_because_sixteen_bit_frames_are_two_bytes,
             test_loud_frames_spanning_two_seconds_latch_speech_mode_and_continuous_quiet_unlatches_it,
             test_a_rescued_candidate_decodes_through_the_gate_once_and_pastes_the_map_phrase_without_touching_the_engine,
             test_a_rescue_non_match_pastes_nothing_logs_once_and_is_never_transcribed,
             test_a_raising_gate_on_a_rescue_candidate_drops_it_disables_the_gate_and_never_transcribes,
             test_a_candidate_covered_by_a_vad_emission_never_reaches_the_gate,
             test_holding_the_candidate_for_the_offer_delay_lets_the_vad_segment_win_the_race,
             test_a_burst_the_vad_never_claims_is_offered_when_the_hold_expires_and_pastes_once,
             test_a_newer_burst_inside_the_hold_replaces_the_pending_candidate_and_only_the_newer_is_offered,
             test_the_rescue_offer_waits_until_the_pipeline_releases_a_held_utterance,
             test_a_candidate_caught_while_in_speech_mode_never_reaches_the_gate,
             test_a_segment_at_least_as_long_as_the_long_floor_skips_the_worker_gate_and_transcribes,
             test_the_session_builds_no_rescuer_when_energy_rescue_is_off_or_no_gate_is_wired,
             test_commands_rescue_config_ships_defaults_clamps_ranges_and_raises_on_a_non_numeric_value,
             test_a_page_down_burst_already_claimed_by_the_vad_is_never_decoded_by_the_rescue,
             test_the_word_segment_matching_delivered_rescue_audio_is_skipped_without_a_second_paste_or_transcription,
             test_a_single_word_map_phrase_fires_only_on_word_length_speech_decoded_as_that_word_alone,
             test_the_navigation_aliases_fire_only_on_their_own_words_not_on_sentences_that_contain_them):
    print(f"--- {case.__name__}")
    case()
for case in (test_the_real_vosk_rescuer_and_gate_fire_up_on_every_up_word_fixture,
             test_the_real_vosk_decode_of_the_noise_floor_minute_matches_no_map_phrase,
             test_the_real_noisy_page_down_fixture_matches_page_down_not_the_single_word_down):
    print(f"--- {case.__name__}")
    if VOSK is not None:
        case(VOSK)
    else:
        print("SKIP (no vosk engine)")

live_threads = [t.name for t in threading.enumerate()
                if t.name.startswith("voicectl-live")]
check("no voicectl-live threads stranded", not live_threads)

print()
summary()
