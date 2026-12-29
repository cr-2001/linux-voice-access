#!/usr/bin/env python


from __future__ import annotations

import difflib
import json
import sys
import tempfile
import threading
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np
import pytest

from linux_voice_access.commandgate import CommandGate
from linux_voice_access.daemon import (
    DEFAULT_RESCUE_MIN_SNR_DB,
    RESCUE_MIN_SNR_RANGE,
    DEFAULT_RESCUE_OFFER_DELAY_S,
    RESCUE_OFFER_DELAY_RANGE,
    commands_rescue_config,
)
from linux_voice_access.session import LiveSession
import reactivex as rx
from linux_voice_access.debuglog import EVENTS, open_line_writer
from linux_voice_access.grammar import load_map, normalize
from linux_voice_access.rescue import EnergyRescuer, FRAME_SAMPLES
from linux_voice_access.stt.engines import SAMPLE_RATE, decode_pcm_int16_to_float
from linux_voice_access.vad import SegmentBounds

from _support import FakeRec, take_block, wait_until

SR = SAMPLE_RATE
FIXDIR = Path(__file__).resolve().parent / "audio" / "short-words"
NOISY_TAKE = "page-downs-noisy-session"
REPO = Path(__file__).resolve().parents[1]


RNG = np.random.default_rng(20261124)


def frames(noise_amp: float, burst: list[int], loud_amp: float) -> list[bytes]:
    out = []
    for i in range(burst[-1] + 20 if burst else 20):
        amp = loud_amp if i in burst else noise_amp
        x = RNG.normal(0.0, amp, FRAME_SAMPLES)
        out.append(np.clip(x, -32768, 32767).astype("<i2").tobytes())
    return out


def wav_frames(path: Path) -> list[bytes]:
    with wave.open(str(path), "rb") as fh:
        assert fh.getnchannels() == 1 and fh.getsampwidth() == 2 and fh.getframerate() == SR, (
            f"{path}: want mono 16 kHz s16le"
        )
        data = fh.readframes(fh.getnframes())
    n = FRAME_SAMPLES * 2
    return [data[i : i + n] for i in range(0, len(data), n)]


def zero_frames(count: int) -> list[bytes]:
    return [bytes(2 * FRAME_SAMPLES)] * count


def test_the_rescuer_opens_a_burst_at_floor_plus_snr_and_emits_one_candidate_when_it_closes():
    r = EnergyRescuer()
    fr = frames(40, [14, 15], 3000)
    out = [r.feed(f) for f in fr]
    cands = [c for c in out if c is not None]
    assert len(cands) == 1, "one candidate per burst close"
    if not cands:
        return
    c = cands[0]
    assert (
        c.burst_start_sample == 14 * FRAME_SAMPLES and c.burst_end_sample == 16 * FRAME_SAMPLES
    ), "burst positions on the frame clock"
    assert (
        c.start_sample == 14 * FRAME_SAMPLES - int(0.5 * SR)
        and c.stop_sample <= 16 * FRAME_SAMPLES + int(0.5 * SR)
        and len(c.samples) == c.stop_sample - c.start_sample
    ), "candidate = burst + 0.5 s context both sides (ring-clamped)"
    assert len(c.samples) > 4 * FRAME_SAMPLES and max(abs(s) for s in c.samples) > 0.05, (
        "candidate audio is RAW (not zeros, not the burst alone)"
    )
    assert r.warm and r.floor_db is not None and r.floor_db < -40, "warm/floor probes"


def test_a_loud_burst_during_the_warmup_window_never_opens_a_burst_or_yields_a_candidate():
    r = EnergyRescuer()
    fr = frames(40, [3, 4, 5], 3000)  # burst at frames 3-5 = 0.48 s < 2 s
    out = [r.feed(f) for f in fr]
    assert not any(c is not None for c in out) and not r._open, (
        "warmup burst yields no candidate and never opened a burst"
    )


def test_a_burst_longer_than_the_cap_is_dropped_counted_once_and_the_rescuer_keeps_working():
    r = EnergyRescuer()
    fr = frames(40, list(range(14, 34)), 3000)  # 20 frames = 3.2 s loud
    out = [r.feed(f) for f in fr]
    assert not any(c for c in out), "capped burst returns no candidate"
    assert r.capped == 1, "capped burst counted once"
    after = [
        r.feed(f)
        for f in (
            frames(40, [0], 3000)[0],
            frames(40, [0], 3000)[0],
            *[frames(40, [13], 3000)[0]] * 3,
        )
    ]
    assert any(c is not None for c in after), "rescuer catches the next short burst after a cap"


def test_the_energy_floor_rises_with_the_room_so_a_weak_word_no_longer_clears_it():
    r = EnergyRescuer()
    q = frames(40, [], 0)[0]  # quiet room frame (-57.5 dBFS)
    weak = frames(400, [], 0)[0]  # "word" frame, -38 dBFS
    loud_room = frames(800, [], 0)[0]  # the room getting loud: -32.8 dBFS
    loud = frames(4000, [], 0)[0]  # "word" frame, -18 dBFS

    def burst_and_close(word):
        outs = [r.feed(f) for f in (word, word, q, q)]
        return any(c is not None for c in outs)

    for _ in range(20):
        r.feed(q)
    fired_quiet = burst_and_close(weak)  # floor -58: weak clears it
    for _ in range(180):  # loud room fills the window
        r.feed(loud_room)
    fired_weak_after = burst_and_close(weak)  # same level is now BELOW floor
    fired_loud_after = burst_and_close(loud)  # clearly above floor+8
    assert fired_quiet, "quiet floor catches a weak word"
    assert not fired_weak_after, "loud floor rejects the same weak level"
    assert fired_loud_after, "loud floor still catches a clearly louder word"
    r3 = EnergyRescuer()
    for _ in range(16):
        r3.feed(q)
    word = frames(1000, [], 0)[0]
    outs = [r3.feed(f) for f in (word, word, q, word, word, q, q)]
    assert sum(c is not None for c in outs) == 1, (
        "gap shorter than close_ms merges into ONE candidate"
    )
    r3.reset()
    assert r3.floor_db is None and not r3.warm and len(r3._ring) == 0, (
        "reset clears floor/warm/ring"
    )


def test_feeding_an_odd_number_of_bytes_raises_because_sixteen_bit_frames_are_two_bytes():
    r = EnergyRescuer()
    try:
        r.feed(b"\x00\x01\x02")
        ok = False
    except ValueError:
        ok = True
    assert ok, "odd byte count raises (s16le frames only)"


def test_loud_frames_spanning_two_seconds_latch_speech_mode_and_continuous_quiet_unlatches_it():
    r = EnergyRescuer()
    q = frames(40, [], 0)[0]
    loud = frames(40, [0], 3000)[0]
    assert not r.in_speech_mode, "off during warmup"
    for _ in range(14):
        r.feed(q)
    assert not r.in_speech_mode, "off while quiet"
    for f in [loud] * 7 + [q] * 2 + [loud] * 7 + [q] * 2 + [loud] * 7:
        r.feed(f)
    assert r.in_speech_mode, "merged run >= 2.0 s latches speech mode"
    for _ in range(8):
        r.feed(q)
    assert not r.in_speech_mode, "1.28 s of continuous quiet unlatches"
    r2 = EnergyRescuer()
    for f in [q] * 14 + [loud] * 8 + [q] * 4 + [loud] * 8:
        r2.feed(f)
    assert not r2.in_speech_mode, "two short runs across a >0.4 s gap never latch"
    for off in (0.0, None):
        r3 = EnergyRescuer(speech_mode_s=off)
        for f in [q] * 14 + [loud] * 20:  # 3.2 s continuous loud
            r3.feed(f)
        assert not r3.in_speech_mode, f"speech_mode_s={off!r}: never latches"
    r.reset()
    assert not r.in_speech_mode, "reset clears speech mode"


PHRASES = ("page down", "page up", "down", "up", "play", "pause", "show overview", "open konsole")


class ScriptVad:
    def __init__(self, emissions: dict[int, SegmentBounds], utterance_frames=()) -> None:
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
    def __init__(self) -> None:
        self.sizes: list[int] = []

    def transcribe(self, source) -> str:
        self.sizes.append(len(source[1]))
        return ""


class ScriptGate:
    def __init__(self, texts=()) -> None:
        self._texts = iter(texts)
        self.audio_n: list[int] = []
        self.raise_exc: Exception | None = None

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.audio_n.append(len(slice))
        if self.raise_exc is not None:
            raise self.raise_exc
        return next(self._texts, "")


def rescue_frames() -> list[bytes]:
    return frames(40, [14, 15], 3000)


class DbgSpy:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self.enabled = True
        self.context: dict = {}
        self._bus = open_line_writer(self, until=rx.never())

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


def run_rescue_session(
    frames,
    *,
    gate_texts=(),
    vad_emissions=None,
    energy_rescue=True,
    gate=None,
    engine=None,
    long_after_s=2.0,
    utterance_frames=(),
    rescue_offer_delay_s=1.0,
    dbg=None,
    vad_cls=ScriptVad,
    gate_match=None,
):
    rec = FakeRec(frames)
    vad = vad_cls(vad_emissions or {}, utterance_frames)
    eng = engine or SpyEngine()
    g = gate or ScriptGate(gate_texts)
    pastes, emitted, logs = [], [], []
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=emitted.append,
        gate=g,
        gate_match=gate_match or (lambda t: normalize(t) in PHRASES),
        energy_rescue=energy_rescue,
        rescue_offer_delay_s=rescue_offer_delay_s,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=logs.append,
        long_after_s=long_after_s,
        dbg=dbg,
    )
    sess.press()
    return {
        "sess": sess,
        "rec": rec,
        "vad": vad,
        "eng": eng,
        "gate": g,
        "pastes": pastes,
        "emitted": emitted,
        "logs": logs,
        "dbg": dbg,
    }


def drive_and_release(p) -> None:
    wait_until(p["rec"].idle)
    p["sess"].release()


def test_a_rescued_candidate_decodes_through_the_gate_once_and_pastes_the_map_phrase_without_touching_the_engine():
    p = run_rescue_session(rescue_frames(), gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), "rescuer never built"
    drive_and_release(p)
    assert p["gate"].audio_n and len(p["gate"].audio_n) == 1, (
        "candidate decoded by the gate exactly once"
    )
    assert p["gate"].audio_n and p["gate"].audio_n[0] > 3 * FRAME_SAMPLES, (
        "gate heard the RAW candidate with context (longer than the burst)"
    )
    assert p["pastes"] == ["up"], "match pastes the map phrase exactly once"
    assert p["eng"].sizes == [], "rescue NEVER reaches the transcription engine"
    assert not p["logs"], "no logs on the happy path"


def test_a_rescue_non_match_pastes_nothing_logs_once_and_is_never_transcribed():
    for text in ("[unk]", "", "page up down"):
        p = run_rescue_session(rescue_frames(), gate_texts=[text])
        drive_and_release(p)
        assert (
            not p["pastes"] and not p["emitted"] and p["eng"].sizes == [] and p["gate"].audio_n
        ), f"non-match {text!r}: zero pastes zero transcribes"
        ok_log = any("no command match" in s for s in p["logs"])
        assert ok_log, f"non-match {text!r}: count-only log line"


def test_a_raising_gate_on_a_rescue_candidate_drops_it_disables_the_gate_and_never_transcribes():
    g = ScriptGate()
    g.raise_exc = RuntimeError("vosk died")
    p = run_rescue_session(rescue_frames(), gate=g)
    drive_and_release(p)
    assert not p["pastes"] and p["eng"].sizes == [], "gate raise on rescue: no paste no transcribe"
    assert p["sess"]._gate_off, "gate raise on rescue: gate disabled for the session"
    assert any("command gate disabled" in s for s in p["logs"]), "gate raise on rescue: logged"


def test_a_candidate_covered_by_a_vad_emission_never_reaches_the_gate():
    b = SegmentBounds(raw_start=35000, raw_end=41500, padded_start=0, padded_end=41500)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"], vad_emissions={15: b})
    drive_and_release(p)
    assert p["gate"].audio_n == [], "VAD-overlapping candidate: gate never called"
    assert p["pastes"] == [], "VAD-overlapping candidate: no rescue paste"
    b_far = SegmentBounds(raw_start=2560, raw_end=5120, padded_start=0, padded_end=5120)
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"], vad_emissions={5: b_far})
    drive_and_release(p2)
    assert p2["gate"].audio_n and p2["pastes"] == ["up"], (
        "non-overlapping emission: candidate still decoded and pasted"
    )


def test_holding_the_candidate_for_the_offer_delay_lets_the_vad_segment_win_the_race():
    b = SegmentBounds(raw_start=35000, raw_end=41500, padded_start=0, padded_end=41500)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"], vad_emissions={22: b})
    drive_and_release(p)
    assert p["gate"].audio_n == [], "covering emission inside the hold: gate never called"
    assert p["pastes"] == [], "covering emission inside the hold: zero pastes"
    p2 = run_rescue_session(
        rescue_frames(), gate_texts=["up"], vad_emissions={22: b}, rescue_offer_delay_s=0.0
    )
    drive_and_release(p2)
    assert p2["gate"].audio_n and p2["pastes"] == ["up"], (
        "zero-delay control: the old race fires the command"
    )


def test_a_burst_the_vad_never_claims_is_offered_when_the_hold_expires_and_pastes_once():
    p = run_rescue_session(rescue_frames()[:26], gate_texts=["up"], dbg=DbgSpy())
    drive_and_release(p)
    assert len(p["gate"].audio_n) == 1, "true miss: gate ran exactly once after the hold"
    assert p["pastes"] == ["up"], "true miss: one paste 'up'"
    assert p["eng"].sizes == [], "true miss: rescue audio never transcribed"
    evs = p["dbg"].rescue_bursts()
    assert len(evs) == 1, "true miss: one rescue_burst event"
    assert evs and evs[0]["held_s"] >= 1.0 and evs[0]["released_by"] == "floor", (
        "true miss: held_s >= 1.0 of audio, released_by floor"
    )


def test_a_newer_burst_inside_the_hold_replaces_the_pending_candidate_and_only_the_newer_is_offered():
    p = run_rescue_session(frames(40, [14, 15, 20, 21], 3000), gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), "rescuer never built"
    drive_and_release(p)
    assert len(p["gate"].audio_n) == 1, "replaced candidate: exactly one gate decode"
    assert sum("pending candidate replaced" in s for s in p["logs"]) == 1, (
        "replaced candidate: one count-only replacement log line"
    )
    assert p["pastes"] == ["up"], "replaced candidate: the second burst still fires once"


def test_the_rescue_offer_waits_until_the_pipeline_releases_a_held_utterance():
    b = SegmentBounds(raw_start=35000, raw_end=41500, padded_start=0, padded_end=41500)
    p = run_rescue_session(
        rescue_frames(),
        gate_texts=["up"],
        vad_emissions={26: b},
        utterance_frames=set(range(17, 26)),
        dbg=DbgSpy(),
    )
    drive_and_release(p)
    assert p["gate"].audio_n == [] and p["pastes"] == [], (
        "held utterance defers the offer to the covering emission"
    )
    evs = p["dbg"].rescue_bursts()
    assert len(evs) == 1 and evs[0]["released_by"] == "utterance", (
        "utterance release: one rescue_burst, released_by utterance"
    )
    assert evs and evs[0]["held_s"] >= 1.44, "utterance release: held_s clearly > 1.0 floor"
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"], utterance_frames=set())
    drive_and_release(p2)
    assert len(p2["gate"].audio_n) == 1 and p2["pastes"] == ["up"], (
        "no in-utterance frames: floor alone governs, fires once"
    )


def test_a_transcription_class_seam_on_the_vad_double_never_unlocks_an_offer():

    class SeamVad(ScriptVad):
        def open_speech_s(self) -> float:
            return 999.0  # the removed seam's transcription-class reading

    held_bounds = SegmentBounds(raw_start=35000, raw_end=41500, padded_start=0, padded_end=41500)
    parts = run_rescue_session(
        rescue_frames(),
        gate_texts=["up"],
        vad_emissions={26: held_bounds},
        utterance_frames=set(range(17, 26)),
        dbg=DbgSpy(),
        vad_cls=SeamVad,
    )
    drive_and_release(parts)
    assert parts["gate"].audio_n == [] and parts["pastes"] == [], (
        "the seam reading must not unlock an early offer"
    )
    bursts = parts["dbg"].rescue_bursts()
    assert len(bursts) == 1 and bursts[0]["held_s"] >= 1.44, (
        "veto still governs: one late offer, held far past the floor"
    )


def test_the_session_builds_no_rescuer_when_energy_rescue_is_off_or_no_gate_is_wired():
    p = run_rescue_session(rescue_frames(), gate_texts=["up"], energy_rescue=False)
    assert wait_until(p["rec"].idle, 5.0)
    assert p["sess"]._rescuer is None, "flag off: no rescuer constructed"
    drive_and_release(p)
    assert p["gate"].audio_n == [] and p["pastes"] == [], (
        "flag off: gate never called, nothing pasted"
    )
    rec = FakeRec(rescue_frames())
    vad = ScriptVad({})
    eng = SpyEngine()
    pastes: list[str] = []
    sess = LiveSession(
        engine=eng,
        paste=pastes.append,
        emit=lambda t: None,
        energy_rescue=True,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=lambda m: None,
    )
    sess.press()
    assert wait_until(rec.idle, 5.0)
    assert sess._rescuer is None, "flag on but gate unwired: still no rescuer constructed"
    sess.release()
    assert not pastes and eng.sizes == [], (
        "flag on but gate unwired: nothing pasted, nothing transcribed into a paste"
    )


def test_commands_rescue_config_ships_defaults_clamps_ranges_and_raises_on_a_non_numeric_value():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)

        def cfg(text: str) -> Path:
            p = d / f"cfg{len(list(d.iterdir()))}.toml"
            p.write_text(text, encoding="utf-8")
            return p

        assert commands_rescue_config(cfg("x = 1\n")) == (
            True,
            8.0,
            DEFAULT_RESCUE_OFFER_DELAY_S,
        ), "absent table: defaults (True, 8.0, 0.5)"
        assert commands_rescue_config(cfg("[commands]\nenergy_rescue = false\n")) == (
            False,
            8.0,
            DEFAULT_RESCUE_OFFER_DELAY_S,
        ), "explicit off honoured"
        on, snr, _ = commands_rescue_config(cfg("[commands]\nrescue_min_snr_db = 20\n"))
        assert on and snr == RESCUE_MIN_SNR_RANGE[1], "rescue_min_snr_db clamped to range top"
        _, snr, _ = commands_rescue_config(cfg("[commands]\nrescue_min_snr_db = 1\n"))
        assert snr == RESCUE_MIN_SNR_RANGE[0], "rescue_min_snr_db clamped to range bottom"
        _, snr, _ = commands_rescue_config(cfg("[commands]\nrescue_min_snr_db = 6\n"))
        assert snr == 6.0, "in-range value passes through"
        _, _, delay = commands_rescue_config(cfg("[commands]\nrescue_offer_delay_s = 0.4\n"))
        assert delay == 0.4, "rescue_offer_delay_s in-range value passes through"
        _, _, delay = commands_rescue_config(cfg("[commands]\nrescue_offer_delay_s = 5\n"))
        assert delay == RESCUE_OFFER_DELAY_RANGE[1], "rescue_offer_delay_s clamped to range top"
        _, _, delay = commands_rescue_config(cfg("[commands]\nrescue_offer_delay_s = -1\n"))
        assert delay == RESCUE_OFFER_DELAY_RANGE[0], "rescue_offer_delay_s clamped to range bottom"
        assert DEFAULT_RESCUE_OFFER_DELAY_S == 0.5, (
            "rescue_offer_delay_s default is the audited 0.5 s"
        )
        for bad, why in (
            ('[commands]\nenergy_rescue = "yes"\n', "string energy_rescue"),
            ("[commands]\nenergy_rescue = 1\n", "int energy_rescue"),
            ("[commands]\nrescue_min_snr_db = true\n", "bool rescue_min_snr_db"),
            ('[commands]\nrescue_min_snr_db = "8"\n', "string rescue_min_snr_db"),
            ("[commands]\nrescue_offer_delay_s = true\n", "bool rescue_offer_delay_s"),
            ('[commands]\nrescue_offer_delay_s = "0.5"\n', "string rescue_offer_delay_s"),
        ):
            try:
                commands_rescue_config(cfg(bad))
                ok = False
            except ValueError:
                ok = True
            assert ok, f"type-raise on {why}"
    assert DEFAULT_RESCUE_MIN_SNR_DB == 8.0, "module default constant is the shipped trial value"


def test_the_word_segment_matching_delivered_rescue_audio_is_skipped_without_a_second_paste_or_transcription():
    b_word = SegmentBounds(raw_start=36000, raw_end=41000, padded_start=0, padded_end=41000)
    p = run_rescue_session(rescue_frames(), gate_texts=["up"], vad_emissions={26: b_word})
    drive_and_release(p)
    assert p["pastes"] == ["up"], "word segment over delivered audio: one paste total"
    assert p["eng"].sizes == [], "word segment over delivered audio: never transcribed"
    assert any("already delivered" in s for s in p["logs"]), (
        "word segment over delivered audio: skipped with a log line"
    )
    b_sentence = SegmentBounds(
        raw_start=27840, raw_end=49840, padded_start=0, padded_end=49840
    )  # 1.375 s > the word cap
    p2 = run_rescue_session(rescue_frames(), gate_texts=["up"], vad_emissions={26: b_sentence})
    drive_and_release(p2)
    assert len(p2["eng"].sizes) == 1 and p2["pastes"] == ["up"], (
        "long segment over delivered audio: transcribed, not skipped"
    )


def test_a_single_word_map_phrase_fires_only_on_word_length_speech_decoded_as_that_word_alone():
    gate = CommandGate(object(), PHRASES)
    assert gate.matched_map_phrase("down", 0.5) == "down", "word 'down' from 0.5 s speech matches"
    assert gate.matched_map_phrase("down", 3.0) is None, (
        "word 'down' from 3 s speech does NOT match"
    )
    assert gate.matched_map_phrase("down") == "down", (
        "word match needs no duration evidence to fire"
    )
    assert gate.matched_map_phrase("[unk] down", 0.5) is None, (
        "'[unk] down' is a sentence, not a word"
    )
    assert gate.matched_map_phrase("down [unk]", 0.5) is None, (
        "'down [unk]' is a sentence, not a word"
    )
    assert gate.matched_map_phrase("down down", 0.5) is None, (
        "'down down' matches neither word once nor twice"
    )
    assert gate.matched_map_phrase("up", 1.3) == "up", "word at exactly the cap still fires"
    assert gate.matched_map_phrase("up", 1.31) is None, "word over the cap is rejected"
    assert gate.matched_map_phrase("page down", 3.0) == "page down", (
        "multi-word 'page down' ignores the word cap"
    )
    assert gate.matched_map_phrase("page dwn", 3.0) == "page down", (
        "multi-word fuzzy semantics unchanged ('page dwn')"
    )


def test_the_navigation_aliases_fire_only_on_their_own_words_not_on_sentences_that_contain_them():
    shipped = load_map(REPO / "grammar" / "commands.toml")
    gate = CommandGate(object(), shipped.phrases())
    assert gate.matched_map_phrase("back", 0.5) == "back", "'back' alone from 0.5 s fires"
    assert gate.matched_map_phrase("go back to the beginning", 3.0) is None, (
        "'go back to the beginning' (3.0 s) does not fire"
    )
    assert gate.matched_map_phrase("talk me back to it", 4.0) is None, (
        "'talk me back to it' (4.0 s) does not fire"
    )
    assert gate.matched_map_phrase("[unk] back [unk]", 0.5) is None, (
        "'[unk] back [unk]' is a sentence, not a word or an alias"
    )
    assert gate.matched_map_phrase("[unk] forward [unk]", 0.5) is None, (
        "'[unk] forward [unk]' same guard ('forward' vs 'go forward' 0.824)"
    )
    assert gate.matched_map_phrase("[unk] go back [unk]", 0.9) == "go back", (
        "'[unk] go back [unk]' still fires — genuine 2-word decode keeps the alias's fuzzy lane"
    )
    assert gate.matched_map_phrase("home") == "home", "'home' alone fires with no duration evidence"
    assert gate.matched_map_phrase("home stretch", 2.0) is None, (
        "'home stretch' (2.0 s) does not fire"
    )
    assert gate.matched_map_phrase("take me home", 2.0) is None, (
        "'take me home' (2.0 s) does not fire"
    )
    assert (
        gate.matched_map_phrase("end", 0.5) == "end"
        and gate.matched_map_phrase("the end of the meeting", 3.0) is None
    ), "'end' alone fires; 'the end of the meeting' (3.0 s) does not"
    assert gate.matched_map_phrase("in case of emergency cancel the", 4.0) is None, (
        "HS-76.13 guard sentence ('...cancel the...') does not fire"
    )
    assert gate.matched_map_phrase("go back", 1.5) == "go back", (
        "2-word alias own decode hits exact ('go back', 1.5 s)"
    )
    assert gate.matched_map_phrase("reload", 0.5) == "reload", "'reload' alone from 0.5 s fires"
    assert gate.matched_map_phrase("reload the page", 2.0) is None, (
        "'reload the page' (2.0 s) does not fire"
    )
    assert gate.matched_map_phrase("unk go back", 0.9) == "go back", (
        "MEASURED: 'unk go back' (0.9 s) fires 'go back'"
    )


def speech_mode_frames() -> list[bytes]:
    return frames(40, [*range(14, 34), 36, 37, 48, 49], 3000)


def test_a_candidate_caught_while_in_speech_mode_never_reaches_the_gate():
    p = run_rescue_session(speech_mode_frames(), gate_texts=["up"])
    assert wait_until(lambda: p["sess"]._rescuer is not None, 5.0), "rescuer never built"
    rescuer = p["sess"]._rescuer  # release() privacy-clears the attribute
    assert wait_until(p["rec"].idle, 5.0)
    assert rescuer.capped == 1, "loud stretch closed one capped burst (no candidate)"
    assert not rescuer.in_speech_mode, "speech run unlatched after the quiet tail"
    drive_and_release(p)
    assert len(p["gate"].audio_n) == 1, "speech-mode burst: gate ran for the control burst only"
    assert p["pastes"] == ["up"], "speech-mode burst: the only paste is the control command"
    assert sum("speech mode" in s for s in p["logs"]) == 1, (
        "speech-mode suppression: one count-only log line"
    )


def test_a_segment_at_least_as_long_as_the_long_floor_skips_the_worker_gate_and_transcribes():
    b = SegmentBounds(raw_start=16000, raw_end=50000, padded_start=16000, padded_end=50000)
    p = run_rescue_session(frames(40, [], 0), gate_texts=["open konsole"], vad_emissions={19: b})
    drive_and_release(p)
    assert p["gate"].audio_n == [], "toggle 2.125 s segment: gate never called"
    assert not p["pastes"] and not p["emitted"], (
        "toggle 2.125 s segment: nothing routed as a command"
    )
    assert p["eng"].sizes == [FRAME_SAMPLES], "toggle 2.125 s segment: engine transcribed it once"
    assert sum("speech mode" in s for s in p["logs"]) == 1, (
        "toggle gate skip: one count-only log line"
    )


def vosk_engine():
    from linux_voice_access.stt.engines import get_engine

    return get_engine("vosk")


def run_stack_rescue(wav: Path, eng):
    """One clip through the full production stack (the same run_take
    test_gate drives), watching the rescue lane: returns (delivered
    commands, texts heard, RescueDecode events fired or refused)."""
    import test_gate
    from linux_voice_access import events

    collected = []
    sub = events.rescue_decode.subscribe(collected.append)
    try:
        cmds, heard = test_gate.run_stack_clip(wav)
    finally:
        sub.dispose()
    return cmds, heard, collected


def test_the_real_vosk_decode_of_the_noise_floor_minute_matches_no_map_phrase(eng):
    # Full production stack: the minute of noise floor framed through the
    # session with the energy rescue and the real vosk gate armed. The
    # rescue lane may still open bursts, but no decode may match a phrase.
    cmds, _heard, decodes = run_stack_rescue(FIXDIR / "silence-01.wav", eng)
    assert not any(getattr(decode, "fired", False) for decode in decodes), (
        "noise floor: no rescue decode fired "
        f"({[getattr(decode, 'phrase', None) for decode in decodes]!r})"
    )
    assert cmds == [], f"noise floor: the stack delivered nothing, got {cmds!r}"


def test_the_real_vosk_rescuer_and_gate_fire_up_on_every_up_word_fixture(eng):
    expected = json.loads((FIXDIR / "expected.json").read_text())
    names = sorted(n for n, want in expected.items() if want == "up")
    from linux_voice_access import daemon
    from linux_voice_access.grammar import load_map

    cmap = load_map(REPO / "grammar" / "commands.toml")
    assert {"up", "down"} <= set(cmap.phrases()), "live map carries the HS-76.18 single words"
    from linux_voice_access.commandgate import CommandGate

    gate = CommandGate(eng, cmap.phrases())
    for name in names:
        # Full production stack: the clip framed through LiveSession - the
        # session's own energy rescue, the real vosk gate, the live match
        # rule - exactly as the manifest scores tracked clips.
        parts = run_rescue_session(
            zero_frames(16) + wav_frames(FIXDIR / name) + zero_frames(24),
            gate=gate,
            gate_match=daemon.make_gate_match(cmap),
        )
        drive_and_release(parts)
        assert parts["pastes"] == ["up"], (
            f"{name}: session rescue + real vosk gate fired 'up' once "
            f"(pastes={parts['pastes']!r})"
        )
    assert len(names) == 3, f"three up fixtures on the board (found {names})"


def test_a_page_down_burst_already_claimed_by_the_vad_is_never_decoded_by_the_rescue():
    fr = frames(40, list(range(14, 20)), 3000)  # 6 loud frames = 0.96 s
    lo, hi = 14 * FRAME_SAMPLES, 20 * FRAME_SAMPLES
    b = SegmentBounds(raw_start=lo - 800, raw_end=hi + 2400, padded_start=0, padded_end=hi)
    p = run_rescue_session(fr, gate_texts=["page down"], vad_emissions={19: b})
    drive_and_release(p)
    assert p["gate"].audio_n == [], "'page down' claimed by VAD: rescue gate never called"
    assert p["pastes"] == [], "'page down' claimed by VAD: zero rescue pastes"
    p2 = run_rescue_session(fr, gate_texts=["page down"])
    drive_and_release(p2)
    assert p2["pastes"] == ["page down"], "uncalled burst: rescue decodes and pastes 'page down'"


def test_the_real_noisy_page_down_fixture_matches_page_down_not_the_single_word_down(eng):
    # Full production stack on the n00 block of the noisy session take
    # (its 2 s of session context included): whatever the gate and rescue
    # lane decode, they must never route the single word 'down' — the
    # crosstalk this fixture proved once at component level. A total miss
    # is the sidecar's recorded known_gap (model gap, never a skip).
    with tempfile.TemporaryDirectory() as tmp_dir:
        slice_wav = Path(tmp_dir) / "n00.wav"
        with wave.open(str(slice_wav), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(SR)
            writer.writeframes(take_block(NOISY_TAKE, "n00.wav"))
        cmds, heard, decodes = run_stack_rescue(slice_wav, eng)
    assert "down" not in cmds, f"n00: stack delivered {cmds!r}, 'down' crosstalk"
    fired = [
        getattr(decode, "phrase", None)
        for decode in decodes
        if getattr(decode, "fired", False)
    ]
    assert all(phrase == "page down" for phrase in fired), f"n00: rescue fired {fired!r}"
    key = normalize(" ".join(heard))
    r_pd = difflib.SequenceMatcher(None, key, "page down").ratio()
    r_dn = difflib.SequenceMatcher(None, key, "down").ratio()
    print(
        f"  crosstalk report: heard={key!r} "
        f"ratio('page down')={r_pd:.3f} ratio('down')={r_dn:.3f}"
    )
    if not fired and not cmds:
        import test_gate

        gap = test_gate.take_known_gap(NOISY_TAKE, "n00.wav")
        assert gap, "n00: no fire without a recorded known_gap"


@pytest.fixture
def eng():
    return vosk_engine()


def test_no_live_threads_are_stranded():
    live_threads = [
        t.name for t in threading.enumerate() if t.name.startswith("linux-voice-access-live")
    ]
    assert not live_threads, "no linux-voice-access-live threads stranded"
