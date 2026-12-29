#!/usr/bin/env python


from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from _support import FakeRec, wait_until
from linux_voice_access.session import LiveSession
import reactivex as rx
from linux_voice_access.debuglog import open_line_writer
from linux_voice_access.grammar import normalize
from linux_voice_access.rescue import FRAME_SAMPLES
from linux_voice_access.stt.engines import decode_pcm_int16_to_float
from linux_voice_access.vad import SegmentBounds

FIXROOT = Path(__file__).resolve().parent / "audio" / "vs113-dictation-misfires"
SESSIONS = (
    sorted(child.name for child in FIXROOT.iterdir() if child.is_dir()) if FIXROOT.is_dir() else []
)

pytestmark = pytest.mark.skipif(
    not SESSIONS,
    reason=(
        "capture fixtures under tests/audio/vs113-dictation-misfires/ are "
        "owner-local (tests/audio/README.md organic-session rule)"
    ),
)
BURST_CORE_HEAD_SAMPLES = 8000
IN_UTTERANCE_MARGIN_SAMPLES = 2 * FRAME_SAMPLES


def wav_frames(path: Path) -> list[bytes]:
    with wave.open(str(path), "rb") as wave_file:
        assert wave_file.getframerate() == 16000 and wave_file.getnchannels() == 1
        data = wave_file.readframes(wave_file.getnframes())
    frame_bytes = 2 * FRAME_SAMPLES
    return [data[cut : cut + frame_bytes] for cut in range(0, len(data), frame_bytes)]


def parse_session(session_dir: Path) -> dict:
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
    bursts = [(e["start_sample"], e["stop_sample"]) for e in evs if e["ev"] == "rescue_burst"]
    fired = []
    last_burst = None
    for e in evs:
        if e["ev"] == "rescue_burst":
            last_burst = (e["start_sample"], e["stop_sample"])
        elif e["ev"] == "rescue_decode" and e["fired"] and last_burst:
            fired.append(last_burst)
    return {"utterances": utterances, "bursts": bursts, "fired": fired}


class DictationVad:
    def __init__(self, emissions: dict[int, SegmentBounds], utterance_frames) -> None:
        self.emissions = emissions
        self.bounds_out: list[SegmentBounds] = []
        self._utterance = set(utterance_frames)
        self._last = -1
        self._frame_index = 0

    def open_speech_s(self) -> float:
        return 999.0  # decoy of the removed seam: every utterance reads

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
    def __init__(self) -> None:
        self.audio_n: list[int] = []

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
        self.audio_n.append(len(slice))
        return "up"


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

    def segment_file(self, segment_id: str, pcm: bytes) -> str:
        return f"seg-{segment_id}.wav"

    def event(self, name: str, **fields) -> None:
        from linux_voice_access.debuglog import EVENTS

        assert name in EVENTS, name
        assert set(fields) <= set(EVENTS[name]), (name, sorted(EVENTS[name]))
        self.events.append((name, fields))


def scripted_vad_inputs(frames: int, utterances: list[dict]) -> tuple[dict, set]:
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
    rec = FakeRec(frames)
    vad = DictationVad(emissions, utterance_frames)
    spy = DbgSpy()
    gate = AlwaysGate()
    pastes: list[str] = []
    sess = LiveSession(
        engine=type("SilentEngine", (), {"transcribe": lambda self, _src: ""})(),
        paste=pastes.append,
        emit=lambda _state: None,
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
    pairs = []
    last_burst = None
    for event, fields in spy.events:
        if event == "rescue_burst":
            last_burst = fields
        elif event == "rescue_decode" and last_burst is not None:
            pairs.append((last_burst, fields))
    return pairs


def test_the_production_rescuer_replays_every_recorded_burst_window_sample_exact():
    for name in SESSIONS:
        session_dir = FIXROOT / name
        truth = parse_session(session_dir)
        frames = wav_frames(session_dir / "chunk-000.wav")
        # The session's own rescue lane (same EnergyRescuer, same clock): a
        # silent scripted VAD so nothing vetoes, and the recorded chunk's
        # frames feed the reader exactly as the daemon's mic did.
        parts = run_replay(frames, {}, set())
        closed = {
            (fields["start_sample"], fields["stop_sample"])
            for name, fields in parts["spy"].events
            if name == "rescue_burst"
        }
        for window in truth["bursts"]:
            assert window in closed, f"{name}: recorded burst {window} not replayed"
        assert truth["fired"], f"{name}: no fired windows parsed"


def test_no_recorded_misfire_window_fires_when_the_vad_holds_its_utterance():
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
                f"{name}: fired decode {decode['phrase']!r} on in-utterance window {window}"
            )


def test_every_in_utterance_offer_is_suppressed_at_the_offer_gate():
    reader_events = ("rescue_burst", "rescue_suppress")
    for name in SESSIONS:
        session_dir = FIXROOT / name
        truth = parse_session(session_dir)
        frames = wav_frames(session_dir / "chunk-000.wav")
        emissions, utterance_frames = scripted_vad_inputs(len(frames), truth["utterances"])
        parts = run_replay(frames, emissions, utterance_frames)
        stream = [
            (event, fields) for event, fields in parts["spy"].events if event in reader_events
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
    for name in SESSIONS:
        session_dir = FIXROOT / name
        frames = wav_frames(session_dir / "chunk-000.wav")
        truth = parse_session(session_dir)
        emissions, _ = scripted_vad_inputs(len(frames), truth["utterances"])
        parts = run_replay(frames, emissions, utterance_frames=set())
        fired = [decode for _burst, decode in decode_pairs(parts["spy"]) if decode["fired"]]
        assert fired, f"{name}: rescue lane fired nothing without utterance veto"
