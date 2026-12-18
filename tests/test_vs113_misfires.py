#!/usr/bin/env python
"""tests/test_vs113_misfires.py — the dictation-misfire capture suite (VS-113).

Three owner debug runs from 2026-12-18 (tests/audio/vs113-dictation-misfires/)
captured eight mid-dictation command misfires: rescue candidates whose burst
windows sit inside an open VAD utterance reached the gate and fired map
phrases ("show numbers" x4, "hit enter", "go forward", "previous tab",
"save"). The owner ruling (2026-12-18): dictation owns its audio — no rescue
candidate may fire while a VAD utterance holds, until that utterance's
emission suppresses it on the overlap ring.

Two layers, both deterministic and model-free:

1. Detector truth: the recorded raw capture replayed through the production
   EnergyRescuer reproduces the day's burst windows sample-exact — the
   fixtures and the harness are trustworthy.
2. Session rule: each capture replayed through LiveSession with a scripted
   VAD that owns audio over the RECORDED utterance spans and emits the
   RECORDED segments. Every misfire window gets a gate that would answer a
   map phrase, and none of them may fire. The scripted VAD still carries the
   deleted open_speech_s seam answering transcription-class: a revived
   speech-class release would unlock the offers and turn this suite red.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from _support import FakeRec, wait_until
from linux_voice_access.daemon import LiveSession
from linux_voice_access.grammar import normalize
from linux_voice_access.rescue import FRAME_SAMPLES, EnergyRescuer
from linux_voice_access.stt.engines import decode_pcm_int16_to_float
from linux_voice_access.vad import SegmentBounds

FIXROOT = Path(__file__).resolve().parent / "audio" / "vs113-dictation-misfires"
# The three 2026-12-18 debug runs are organic sessions (full audio plus
# transcript events): owner-local, never tracked, per the tests/audio
# tracking rule. The replay suite runs where they exist and says so when
# they do not.
SESSIONS = sorted(
    child.name for child in FIXROOT.iterdir() if child.is_dir()
) if FIXROOT.is_dir() else []

pytestmark = pytest.mark.skipif(
    not SESSIONS,
    reason=(
        "capture fixtures under tests/audio/vs113-dictation-misfires/ are "
        "owner-local (tests/audio/README.md organic-session rule)"
    ),
)
# The rescue slice carries 0.5 s of context around the burst, so the slice
# window can bleed across an utterance border that the burst itself never
# crossed. Classify a candidate as in-utterance only when its burst core —
# slice start + the leading context, through the slice end (the trailing
# context is clipped at the ring edge when the burst closes) — overlaps
# the utterance span by more than 2 frames.
BURST_CORE_HEAD_SAMPLES = 8000
IN_UTTERANCE_MARGIN_SAMPLES = 2 * FRAME_SAMPLES


def wav_frames(path: Path) -> list[bytes]:
    with wave.open(str(path), "rb") as wave_file:
        assert wave_file.getframerate() == 16000 and wave_file.getnchannels() == 1
        data = wave_file.readframes(wave_file.getnframes())
    frame_bytes = 2 * FRAME_SAMPLES
    return [
        data[cut : cut + frame_bytes] for cut in range(0, len(data), frame_bytes)
    ]


def parse_session(session_dir: Path) -> dict:
    """Recorded truth from one events.jsonl: utterance spans (onset/offset
    per g) joined with their emitted segment bounds, every offered burst
    window, and the eight (start_sample, stop_sample) windows that fired."""
    evs = [
        json.loads(line)
        for line in (session_dir / "events.jsonl").read_text().splitlines()
        if line.strip()
    ]
    spans: dict[str, dict] = {}
    for e in evs:
        if e["ev"] == "vad_onset":
            spans.setdefault(e["g"], {})["on"] = e["sample"]
        elif e["ev"] == "vad_offset":
            spans.setdefault(e["g"], {})["off"] = e["sample"]
    utterances = []
    for e in evs:
        if e["ev"] == "segment_emit":
            span = spans.get(e["g"], {})
            if "on" in span and "off" in span:
                utterances.append(
                    {
                        "on": span["on"],
                        "off": span["off"],
                        "padded_start": e["start_sample"],
                        "padded_end": e["end_sample"],
                        "pad": e.get("pad_applied", 0),
                    }
                )
    bursts = [
        (e["start_sample"], e["stop_sample"])
        for e in evs
        if e["ev"] == "rescue_burst"
    ]
    fired = []
    last_burst = None
    for e in evs:
        if e["ev"] == "rescue_burst":
            last_burst = (e["start_sample"], e["stop_sample"])
        elif e["ev"] == "rescue_decode" and e["fired"] and last_burst:
            fired.append(last_burst)
    return {"utterances": utterances, "bursts": bursts, "fired": fired}


class DictationVad:
    """ScriptVad-shaped VAD that owns audio exactly where the recording's
    VAD did, and emits the recorded segments at their pop frames. Carries
    the deleted open_speech_s seam, always answering transcription-class:
    nothing may read it, and nothing does — its presence must never unlock
    a rescue offer (the VS-113 ruling)."""

    def __init__(self, emissions: dict[int, SegmentBounds], utterance_frames) -> None:
        self.emissions = emissions
        self.bounds_out: list[SegmentBounds] = []
        self._utterance = set(utterance_frames)
        self._last = -1
        self._frame_index = 0

    def open_speech_s(self) -> float:
        return 999.0  # decoy of the removed seam: every utterance reads
        # as long past long_after_s, the exact reading the removed
        # speech-class release used to release on.

    def reset(self) -> None:
        self.bounds_out = []
        self._last = -1

    def in_utterance(self) -> bool:
        return self._last in self._utterance

    def feed(self, frame: bytes) -> list[list[float]]:
        if not frame:
            return []
        self.bounds_out = []
        frame_at = self._frame_index
        self._frame_index += 1
        self._last = frame_at
        bounds = self.emissions.get(frame_at)
        if bounds is None:
            return []
        self.bounds_out = [bounds]
        return [decode_pcm_int16_to_float(frame)]

    def flush(self) -> list[float]:
        self.bounds_out = []
        return []

    def close(self) -> None:
        pass


class AlwaysGate:
    """Gate seam that answers the map phrase 'up' to every decode: if a
    misfire window ever reaches the gate, it fires and the assertions see
    it as a fired rescue_decode paired to that window."""

    def __init__(self) -> None:
        self.audio_n: list[int] = []

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.audio_n.append(len(slice))
        return "up"


class DbgSpy:
    """DebugLog-shaped event sink validating the debuglog.EVENTS contract."""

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

    def segment_file(self, segment_id: str, pcm: bytes) -> str:
        return f"seg-{segment_id}.wav"

    def event(self, name: str, **fields) -> None:
        from linux_voice_access.debuglog import EVENTS

        assert name in EVENTS, name
        assert set(fields) <= set(EVENTS[name]), (name, sorted(EVENTS[name]))
        self.events.append((name, fields))


def scripted_vad_inputs(frames: int, utterances: list[dict]) -> tuple[dict, set]:
    """Emissions keyed by pop frame (the frame holding the recorded offset
    sample) and the in-utterance frame set = every frame the recorded VAD
    owned, through that frame's emission pop."""
    emissions: dict[int, SegmentBounds] = {}
    utterance_frames: set[int] = set()
    for utt in utterances:
        pop = min(utt["off"] // FRAME_SAMPLES, frames - 1)
        assert pop not in emissions, "two recorded emissions map to one frame"
        emissions[pop] = SegmentBounds(
            raw_start=utt["on"],
            raw_end=utt["off"],
            padded_start=utt["padded_start"],
            padded_end=utt["padded_end"],
            preroll_applied=utt["pad"],
        )
        utterance_frames.update(range(utt["on"] // FRAME_SAMPLES, pop + 1))
    return emissions, utterance_frames


def run_replay(frames: list[bytes], emissions, utterance_frames) -> dict:
    """One LiveSession over the captured frames with the scripted VAD. The
    offer hold is pinned at 0.0 s so every pre-floor release window the old
    speech-class path used is exercised too."""
    rec = FakeRec(frames)
    vad = DictationVad(emissions, utterance_frames)
    spy = DbgSpy()
    gate = AlwaysGate()
    pastes: list[str] = []
    sess = LiveSession(
        set_state=lambda _state: None,
        engine=type(
            "SilentEngine", (), {"transcribe": lambda self, _src: ""}
        )(),
        paste=pastes.append,
        emit=lambda _state: None,
        end_silence_s=1.5,
        gate=gate,
        gate_match=lambda text: normalize(text) == "up",
        energy_rescue=True,
        rescue_offer_delay_s=0.0,
        recorder=lambda: rec,
        stream_vad=lambda: vad,
        log=lambda _state: None,
        long_after_s=2.0,
        dbg=spy,
    )
    sess.press()
    assert wait_until(rec.idle, timeout=60.0), "capture replay drains"
    sess.release()
    return {"spy": spy, "gate": gate, "pastes": pastes}


def decode_pairs(spy: DbgSpy):
    """(rescue_burst fields, rescue_decode fields) in offer order: each
    decode follows its offer, with a possible rescue_suppress between."""
    pairs = []
    last_burst = None
    for event, fields in spy.events:
        if event == "rescue_burst":
            last_burst = fields
        elif event == "rescue_decode" and last_burst is not None:
            pairs.append((last_burst, fields))
    return pairs


# ---------------------------------------------------------------- layer 1


def test_the_production_rescuer_replays_every_recorded_burst_window_sample_exact():
    """Fixture integrity: the captured raw stream through the production
    detector reproduces the day's offered burst windows exactly, so layer 2
    exercises the same candidates that misfired on the host."""
    for name in SESSIONS:
        session_dir = FIXROOT / name
        truth = parse_session(session_dir)
        rescuer = EnergyRescuer(min_snr_db=8.0, speech_mode_s=2.0)
        closed = set()
        for frame in wav_frames(session_dir / "chunk-000.wav"):
            cand = rescuer.feed(frame)
            if cand is not None:
                closed.add((cand.start_sample, cand.stop_sample))
        for window in truth["bursts"]:
            assert window in closed, f"{name}: recorded burst {window} not replayed"
        assert truth["fired"], f"{name}: no fired windows parsed"


# ---------------------------------------------------------------- layer 2


def test_no_recorded_misfire_window_fires_when_the_vad_holds_its_utterance():
    """The VS-113 regression, replayed per session: with the VAD owning
    audio exactly as recorded and the gate ready to answer a map phrase,
    no burst that sits inside a recorded utterance may reach a fired
    decode. This covers all eight windows that fired on the host and every
    other in-utterance candidate the captures show."""
    for name in SESSIONS:
        session_dir = FIXROOT / name
        truth = parse_session(session_dir)
        frames = wav_frames(session_dir / "chunk-000.wav")
        emissions, utterance_frames = scripted_vad_inputs(len(frames), truth["utterances"])
        parts = run_replay(frames, emissions, utterance_frames)
        for burst, decode in decode_pairs(parts["spy"]):
            window = (burst["start_sample"], burst["stop_sample"])
            if not decode["fired"]:
                continue
            inside = any(
                utt["on"] <= window[0] and window[1] <= utt["off"] + 4 * FRAME_SAMPLES
                for utt in truth["utterances"]
            )
            assert not inside, (
                f"{name}: fired decode {decode['phrase']!r} on in-utterance "
                f"window {window}"
            )


def test_every_in_utterance_offer_is_suppressed_at_the_offer_gate():
    """Reader-thread events keep strict order, worker events interleave:
    assert on the reader stream alone. Every rescue offer whose window
    overlaps a recorded utterance span must be suppressed inside the same
    offer call — the rescue_suppress event follows its rescue_burst with no
    other reader event between. Candidates the veto never released are
    already safe: they never reached the gate at all."""
    reader_events = ("rescue_burst", "rescue_suppress")
    for name in SESSIONS:
        session_dir = FIXROOT / name
        truth = parse_session(session_dir)
        frames = wav_frames(session_dir / "chunk-000.wav")
        emissions, utterance_frames = scripted_vad_inputs(len(frames), truth["utterances"])
        parts = run_replay(frames, emissions, utterance_frames)
        stream = [
            (event, fields)
            for event, fields in parts["spy"].events
            if event in reader_events
        ]
        checked = 0
        for index, (event, fields) in enumerate(stream):
            if event != "rescue_burst":
                continue
            window = (fields["start_sample"], fields["stop_sample"])
            burst_start = window[0] + BURST_CORE_HEAD_SAMPLES
            inside = any(
                min(window[1], utt["off"]) - max(burst_start, utt["on"])
                > IN_UTTERANCE_MARGIN_SAMPLES
                for utt in truth["utterances"]
            )
            if not inside:
                continue
            checked += 1
            following = stream[index + 1] if index + 1 < len(stream) else None
            assert following is not None and following[0] == "rescue_suppress", (
                f"{name}: in-utterance offer {window} was not suppressed at "
                f"the gate (next reader event: {following})"
            )
        assert checked, f"{name}: replay offered no in-utterance candidate at all"


def test_the_same_captures_still_offer_rescue_candidates_when_no_utterance_holds():
    """Over-suppression control: replay each capture with the scripted VAD
    claiming nothing — the rescue lane must decode and fire on the real
    audio, proving the suppression above is the utterance veto at work and
    not a dead lane."""
    for name in SESSIONS:
        session_dir = FIXROOT / name
        frames = wav_frames(session_dir / "chunk-000.wav")
        truth = parse_session(session_dir)
        emissions, _ = scripted_vad_inputs(len(frames), truth["utterances"])
        parts = run_replay(frames, emissions, utterance_frames=set())
        fired = [
            decode
            for _burst, decode in decode_pairs(parts["spy"])
            if decode["fired"]
        ]
        assert fired, f"{name}: rescue lane fired nothing without utterance veto"
