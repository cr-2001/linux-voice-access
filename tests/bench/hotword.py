#!/usr/bin/env python3


from __future__ import annotations

import argparse
import array
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "4")  # AGENTS.md host rule: off the LLM server

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import Seams  # noqa: E402 - shared stubs for deliver's effect edges
from linux_voice_access import daemon, events  # noqa: E402
from reactivex import operators as op  # noqa: E402
from linux_voice_access.daemon import (  # noqa: E402
    make_deliver,
    make_gate_match,
)
from linux_voice_access.session import LiveSession  # noqa: E402
from linux_voice_access.debuglog import DebugLog  # noqa: E402
from linux_voice_access.denoise import FRAME  # noqa: E402
from linux_voice_access.grammar import load_map, normalize  # noqa: E402
from linux_voice_access.segmentation import (  # noqa: E402
    segmentation_min_speech_duration,
    segmentation_preroll_s,
    segmentation_vad_threshold,
    segmentation_windows_config,
)
from linux_voice_access.stt.engines import SAMPLE_RATE, get_engine, load_profile  # noqa: E402

RAW = REPO / "tests/bench/results/raw/hotword-wavs"

WAKE_PHRASE = "voice access activate"
SLEEP_PHRASES = (
    "voice access deactivate",
    "deactivate voice access",
    "turn off voice access",
    "voice access turn off",
)
NEAR_MISS_PHRASES = (
    "voice activation",
    "voice access",
    "access activate",
    "activate",
    "voice",
    "access voice activate",
    "voice access activated",
    "voice accesses activate",
    "turn on my voice access",
    "deactivate my account",
    "turn off the heater",
    "this is a voice memo",
    "the access is active",
    "a very close act",
)
CORPUS_COMMANDS = ("page down", "enter", "escape", "reload", "switch window", "show overview")
SENTENCES = (
    "the weather is nice today",
    "i will call you back in five minutes",
    "this is the first common sentence",
    "this is the second common sentence",
    "this is the third common sentence",
    "this is the fourth common sentence",
    "this is the fifth common sentence",
    "this is the sixth common sentence",
    "this is the seventh common sentence",
    "this is the eighth common sentence",
    "the quick brown fox jumps over the lazy dog",
    "can you pass the salt please",
    "i left my keys on the kitchen table",
    "the train arrives at half past nine",
    "she read a book about the ocean",
    "he plays the guitar every weekend",
    "my computer needs a restart soon",
    "the cat is sleeping on the warm sofa",
    "we should water the plants outside",
    "today the store closes earlier than usual",
    "a long walk clears the mind",
    "please write the report before friday",
    "the coffee in the next street is better",
    "i forgot to bring my umbrella this morning",
    "music from the room next door keeps playing",
    "the meeting moved to the bigger office",
    "he bought two apples and a loaf of bread",
    "the river freezes over in winter",
    "her sister lives in another city now",
    "this engine should never wake anything",
    "counting numbers one two three four five",
    "counting numbers six seven eight nine ten",
    "the white board needs cleaning again",
    "someone left the window open all night",
    "our flight departs tomorrow at dawn",
    "the new bridge opens next spring",
    "a quiet evening with tea and nothing else",
    "remember to lock the door tonight",
    "the printer ran out of paper again",
    "summer always arrives faster than expected",
    "his answer was short and honest",
    "the market closes at eight sharp",
    "we watched the sunset from the hill",
    "a small dog barked at the mail carrier",
    "the phone battery dies by noon",
    "fresh bread smells wonderful in the morning",
    "the library stays open until late on thursday",
    "rain began just after the parade ended",
    "her voice carried across the empty hall",
    "the elevator is out of order today",
    "they planted fifty new trees downtown",
    "an old clock ticks in the hallway",
    "the bus was late for the second time",
    "nothing important happened the rest of the day",
    "he fixed the shelf with two screws",
    "the soup needs a little more salt",
    "winter mornings here are dark and still",
    "a note on the door said be back soon",
    "the film started ten minutes late",
    "two friends argued about a football match",
    "she painted the fence a pale blue color",
    "the road home winds through the pines",
    "a strange noise woke us near midnight",
    "the oven timer rang twice",
    "his handwriting improves every year",
    "the garden smells of wet soil and mint",
    "we ran out of time before the last slide",
    "a single lamp lit the whole studio",
    "the letter arrived without a return address",
    "voices echoed in the stairwell downstairs",
)


def run_checked(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"{cmd[0]} failed: {proc.stderr[:400]}")


def ensure_wav16k(src: Path, out: Path) -> None:
    with wave.open(str(src), "rb") as reader:
        same = (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (
            SAMPLE_RATE,
            1,
            2,
        )
    if same and src != out:
        out.write_bytes(src.read_bytes())
        return
    run_checked(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-sample_fmt",
            "s16",
            str(out),
        ]
    )


def pad_silence(path: Path, seconds: float) -> None:
    with wave.open(str(path), "rb") as reader:
        rate, pcm = reader.getframerate(), reader.readframes(reader.getnframes())
    quiet = bytes(int(seconds * rate) * 2)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(quiet + pcm + quiet)


def synthesize(regen: bool = False) -> dict:
    RAW.mkdir(parents=True, exist_ok=True)
    planned: list[tuple[str, float | None, str]] = [
        (f"silence-{take_index + 1:02d}", 30.0, "") for take_index in range(12)
    ]
    planned += [
        (f"sent-{word_index + 1:02d}", None, sentence)
        for word_index, sentence in enumerate(SENTENCES)
    ]
    planned += [
        (f"sleep-{word_index + 1:02d}", None, phrase)
        for word_index, phrase in enumerate(SLEEP_PHRASES)
    ]
    planned += [
        (f"near-{word_index + 1:02d}", None, phrase)
        for word_index, phrase in enumerate(NEAR_MISS_PHRASES)
    ]
    planned += [
        (f"cmd-{word_index + 1:02d}", None, phrase)
        for word_index, phrase in enumerate(CORPUS_COMMANDS)
    ]
    durations: dict[str, float] = {}
    for name, silence_s, speech in planned:
        out = RAW / f"{name}.wav"
        if not out.exists() or regen:
            if silence_s is not None:
                run_checked(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"anullsrc=r={SAMPLE_RATE}:cl=mono",
                        "-t",
                        str(silence_s),
                        "-c:a",
                        "pcm_s16le",
                        str(out),
                    ]
                )
            else:
                scratch = Path(tempfile.mkstemp(suffix=".wav")[1])
                try:
                    run_checked(
                        [
                            "espeak-ng",
                            "-s",
                            "155",
                            speech,
                            "-w",
                            str(scratch),
                        ]
                    )
                    ensure_wav16k(scratch, out)
                    pad_silence(out, 0.3)
                finally:
                    scratch.unlink(missing_ok=True)
        with wave.open(str(out), "rb") as reader:
            durations[name] = round(reader.getnframes() / reader.getframerate(), 2)
    wake = RAW / "wake-phrase.wav"
    if not wake.exists() or regen:
        scratch = Path(tempfile.mkstemp(suffix=".wav")[1])
        try:
            run_checked(["espeak-ng", "-s", "155", WAKE_PHRASE, "-w", str(scratch)])
            ensure_wav16k(scratch, wake)
            pad_silence(wake, 0.3)
        finally:
            scratch.unlink(missing_ok=True)
    with wave.open(str(wake), "rb") as reader:
        durations["wake-phrase"] = round(reader.getnframes() / reader.getframerate(), 2)
    return durations


class StreamMic:
    def __init__(self, pcm: bytes, frame_samples: int = FRAME, pace: bool = False) -> None:
        self._frames = [
            pcm[begin : begin + frame_samples * 2]
            for begin in range(0, len(pcm), frame_samples * 2)
        ]
        self.stopped = False
        self._pace = frame_samples / SAMPLE_RATE if pace else 0.0
        self.last_audio_t: float | None = None

    def start(self) -> None:
        pass

    def next_frame(self) -> bytes | None:
        if self._frames:
            frame = self._frames.pop(0)
            if self._pace:
                time.sleep(self._pace)
            if any(frame):  # audio ended means the last frame with energy
                self.last_audio_t = time.monotonic()
            return frame
        if self.stopped:
            return None
        time.sleep(0.0005)  # a real mic never delivers an empty spin
        return b""

    def stop(self) -> None:
        self.stopped = True

    def idle(self) -> bool:
        return not self._frames


class TimedProxy:
    def __init__(self, inner: object, method: str, cmap: object, phrases: tuple[str, ...]) -> None:
        self._inner = inner
        self._method = method
        self._cmap = cmap
        self._phrases = phrases
        self.calls: list[dict] = []

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def _call(self, *args, **kwargs):
        started = time.perf_counter()
        result = getattr(self._inner, self._method)(*args, **kwargs)
        text = str(result)
        hit = any(phrase in normalize(text) for phrase in self._phrases)
        self.calls.append(
            {
                "method": self._method,
                "dur_s": round(time.perf_counter() - started, 4),
                "hotword_match": hit,
            }
        )
        return result


def proc_self_sample() -> tuple[float, float, float]:
    with open("/proc/self/stat", encoding="utf-8") as stat_file:
        fields = stat_file.read().rsplit(") ", 1)[1].split()
    ticks = int(fields[11]) + int(fields[12])  # utime + stime, all threads
    resident = peak = 0.0
    with open("/proc/self/status", encoding="utf-8") as status_file:
        for line in status_file:
            if line.startswith("VmRSS:"):
                resident = float(line.split()[1]) / 1024.0
            elif line.startswith("VmHWM:"):
                peak = float(line.split()[1]) / 1024.0
    return ticks / os.sysconf("SC_CLK_TCK"), resident, peak


def idle_child(seconds: int) -> int:
    cmap = load_map(daemon.exec_command_map_path(None))
    profile = load_profile()
    gate = daemon.make_command_gate(profile, cmap)
    engine = get_engine(profile.engine, profile)
    print(
        f"[idle-child] dictation={engine.name} gate={'vosk' if gate else 'none'} "
        f"models={engine is not None}",
        file=sys.stderr,
    )
    noise_generator = random.Random(20261223)
    hiss = array.array(
        "h",
        (noise_generator.randint(-180, 180) for _ in range(int(3 * seconds * SAMPLE_RATE))),
    )
    silence_pcm = hiss.tobytes()
    log_lines: list[str] = []

    def measure(label: str) -> dict:
        start_cpu, start_rss, _ = proc_self_sample()
        wall_start = time.perf_counter()
        time.sleep(seconds)
        end_cpu, end_rss, high_water = proc_self_sample()
        window = time.perf_counter() - wall_start
        return {
            "label": label,
            "wall_s": round(window, 1),
            "cpu_s": round(end_cpu - start_cpu, 2),
            "cpu_percent": round(100.0 * (end_cpu - start_cpu) / window, 2),
            "rss_start_mib": round(start_rss, 1),
            "rss_end_mib": round(end_rss, 1),
            "peak_mib": round(high_water, 1),
        }

    def new_mic() -> StreamMic:
        return StreamMic(silence_pcm, pace=True)

    results = []
    results.append(measure("disarmed"))
    mic = new_mic()
    short, long_s, after = segmentation_windows_config()
    denoise_on, agc = daemon.denoise_config()
    rescue_on, snr, delay_s = daemon.commands_rescue_config()

    session = LiveSession(
        engine=engine,
        paste=lambda text: None,
        emit=lambda text: None,
        vad_threshold=segmentation_vad_threshold(),
        end_silence_short_s=short,
        end_silence_long_s=long_s,
        long_after_s=after,
        preroll_s=segmentation_preroll_s(),
        min_speech_duration=segmentation_min_speech_duration(),
        denoise=denoise_on,
        agc_target_dbfs=agc,
        gate=gate,
        gate_match=make_gate_match(cmap),
        energy_rescue=rescue_on,
        rescue_min_snr_db=snr,
        rescue_offer_delay_s=delay_s,
        recorder=lambda: mic,
        log=log_lines.append,
    )
    assert session.press() is True, "session refused in the idle child"
    events.publish(events.ActivationChanged(value="on"))
    events.publish(events.ActivationChanged(value="asleep"))
    events.drain()
    assert events.activation_changed.value.value == "asleep", (
        "the idle child must measure the asleep state"
    )
    results.append(measure("asleep"))
    events.publish(events.ActivationChanged(value="on"))
    events.drain()
    assert session.is_open and events.activation_changed.value.value == "on"
    results.append(measure("listening"))
    session.teardown()
    print(json.dumps({"phases": results, "engine": engine.name, "log_tail": log_lines[-3:]}))
    return 0


def measure_idle(seconds: int) -> dict:
    cmd = [sys.executable, str(Path(__file__)), "--idle-child", str(seconds)]
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    tail = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    if proc.returncode != 0 or not tail:
        raise SystemExit(f"idle child failed ({proc.returncode}): {proc.stderr[-500:]}")
    return json.loads(tail[-1])


def open_asleep_session(cmap, profile, gate, engine, dbg, door_log: list[tuple[str, float]]):

    mic = StreamMic(b"", pace=True)
    short, long_s, after = segmentation_windows_config()
    denoise_on, agc = daemon.denoise_config()
    rescue_on, snr, delay_s = daemon.commands_rescue_config()

    deliver = make_deliver(
        cmap,
        750,
        "ctrl+v",
        {},
        dbg,

    )
    session = LiveSession(
        engine=engine,
        paste=deliver,
        emit=lambda text: None,
        vad_threshold=segmentation_vad_threshold(),
        end_silence_short_s=short,
        end_silence_long_s=long_s,
        long_after_s=after,
        preroll_s=segmentation_preroll_s(),
        min_speech_duration=segmentation_min_speech_duration(),
        denoise=denoise_on,
        agc_target_dbfs=agc,
        gate=gate,
        gate_match=make_gate_match(cmap),
        energy_rescue=rescue_on,
        rescue_min_snr_db=snr,
        rescue_offer_delay_s=delay_s,
        recorder=lambda: mic,
        log=lambda message: None,
        dbg=dbg,
    )
    assert session.press() is True, "session refused"
    events.publish(events.ActivationChanged(value="on"))
    events.publish(events.ActivationChanged(value="asleep"))
    events.drain()  # the seed dispatches before the door recorder subscribes

    def _door(pair) -> None:
        _was, now = pair
        if now.value == "on":
            door_log.append(("wake", time.monotonic()))
        elif now.value == "asleep":
            door_log.append(("sleep", time.monotonic()))

    door_sub = events.activation_changed.pipe(op.distinct_until_changed(), op.pairwise()).subscribe(
        _door
    )
    return session, mic, door_sub


def read_wav(path: Path) -> bytes:
    with wave.open(str(path), "rb") as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (
            SAMPLE_RATE,
            1,
            2,
        ), f"{path.name} must be 16 kHz mono s16le"
        return reader.readframes(reader.getnframes())


class LaneCounts:
    def __init__(self) -> None:
        self.segments = 0
        self.pastes = 0
        self.runs = 0
        self.refused = 0
        self._subscriptions = (
            events.segment_emit.subscribe(self._segment),
            events.deliver.subscribe(self._deliver),
        )

    def dispose(self) -> None:
        for subscription in self._subscriptions:
            subscription.dispose()

    def _segment(self, event) -> None:
        self.segments += 1

    def _deliver(self, event) -> None:
        route = event.route
        if route is events.DeliveryRoute.PASTE:
            self.pastes += 1
        elif route is events.DeliveryRoute.COMMAND:
            self.runs += 1
        elif route is events.DeliveryRoute.ASLEEP_REFUSED:
            self.refused += 1


class RefusalFold:
    def __init__(self) -> None:
        self.count = 0  # refusals this take, all periods
        self.named = 0  # named first-refusal lines printed
        self.summaries = 0  # period-end summary lines printed
        self._period = 0  # refusals in the currently open period
        self._first_logged = False
        self._subs = (
            events.deliver.subscribe(self._deliver),
            events.activation_changed.pipe(op.distinct_until_changed(), op.pairwise()).subscribe(
                self._transition
            ),
        )

    def dispose(self) -> None:
        for subscription in self._subs:
            subscription.dispose()

    def _deliver(self, event) -> None:
        if event.route is not events.DeliveryRoute.ASLEEP_REFUSED:
            return
        self.count += 1
        self._period += 1
        if not self._first_logged:
            self._first_logged = True
            self.named += 1
            print(
                "[fold] asleep — utterance refused "
                "(hotword gate closed; only the wake phrases get through)"
            )

    def _transition(self, pair) -> None:
        _was, now = pair
        if now.value == "asleep":
            self._first_logged = False  # a fresh closed period
        else:
            self.close()

    def close(self) -> None:
        if self._period > 1:
            self.summaries += 1
            print(f"[fold] asleep period ended — {self._period} utterances refused while closed")
        self._period = 0
        self._first_logged = False


def measure_latency(cmap, profile, gate, engine, rounds: int) -> dict:
    wake_wav = RAW / "wake-phrase.wav"
    wake_pcm = read_wav(wake_wav)
    tail_silence = bytes(2 * int(4.0 * SAMPLE_RATE))
    with tempfile.TemporaryDirectory(prefix="vc-hot-latency-") as tmp:
        dbg = DebugLog(root=Path(tmp), enabled=True)
        rows = []
        for round_index in range(rounds):
            doors: list[tuple[str, float]] = []
            timed_gate = TimedProxy(gate, "routing_text", cmap, (WAKE_PHRASE, *SLEEP_PHRASES))
            timed_engine = TimedProxy(engine, "transcribe", cmap, (WAKE_PHRASE, *SLEEP_PHRASES))
            session, mic, door_sub = open_asleep_session(
                cmap, profile, timed_gate, timed_engine, dbg, doors
            )
            counts = LaneCounts()
            with Seams():
                joined = wake_pcm + tail_silence
                mic._frames = [
                    joined[begin : begin + FRAME * 2] for begin in range(0, len(joined), FRAME * 2)
                ]
                deadline = time.monotonic() + 30.0
                while not doors and time.monotonic() < deadline:
                    time.sleep(0.005)
                door_t = doors[0][1] if doors else None
                session.teardown()
            events.drain()
            counts.dispose()
            door_sub.dispose()
            if door_t is None:
                rows.append({"round": round_index + 1, "woke": False})
                continue
            anchor = mic.last_audio_t
            assert anchor is not None
            decodes = [
                call for call in timed_gate.calls + timed_engine.calls if call["hotword_match"]
            ]
            rows.append(
                {
                    "round": round_index + 1,
                    "woke": True,
                    "audio_end_to_door_s": round(door_t - anchor, 3),
                    "decode_lane": decodes[-1]["method"] if decodes else None,
                    "decode_dur_s": decodes[-1]["dur_s"] if decodes else None,
                    "pastes": counts.pastes,
                    "runs": counts.runs,
                }
            )
            print(
                f"[latency] round {round_index + 1}: "
                f"{rows[-1]['audio_end_to_door_s']} s via "
                f"{rows[-1]['decode_lane']} ({rows[-1]['decode_dur_s']} s decode)"
            )
        woke = [row["audio_end_to_door_s"] for row in rows if row["woke"]]
        return {
            "rounds": rounds,
            "rows": rows,
            "woke": len(woke),
            "min_s": min(woke) if woke else None,
            "median_s": round(statistics.median(woke), 3) if woke else None,
            "max_s": max(woke) if woke else None,
        }


def measure_false_wakes(cmap, profile, gate, engine) -> dict:
    takes = sorted(RAW.glob("*.wav"))
    takes = [path for path in takes if path.name != "wake-phrase.wav"]
    total_s = 0.0
    wakes = 0
    sleep_doors = 0
    pastes = 0
    runs = 0
    refusals = 0
    segments = 0
    rows = []
    dbg = DebugLog(enabled=False)
    for wav in takes:
        pcm = read_wav(wav)
        total_s += len(pcm) / 2 / SAMPLE_RATE
        doors: list[tuple[str, float]] = []
        session, mic, door_sub = open_asleep_session(cmap, profile, gate, engine, dbg, doors)
        counts = LaneCounts()
        fold = RefusalFold()
        with Seams():
            mic._frames = [
                pcm[begin : begin + FRAME * 2] for begin in range(0, len(pcm), FRAME * 2)
            ]
            mic._pace = 0.0  # throughput run, not latency: stream as fast as the reader eats
            while not mic.idle():
                time.sleep(0.002)
            session.release()  # synchronous drain: the tail lands first
            session.teardown()
        events.drain()
        fold.close()  # the take ends asleep: settle an open period
        fold.dispose()
        counts.dispose()
        door_sub.dispose()
        if counts.segments > 0:
            assert fold.count >= counts.segments, (
                f"{wav.name}: {counts.segments} segments heard at the closed gate, "
                f"but the bus carried only {fold.count} refusal facts — the fold can "
                "no longer name the period (every heard utterance must publish "
                "Deliver(route=ASLEEP_REFUSED))"
            )
        wakes += len([door for door, _ in doors if door == "wake"])
        sleep_doors += len([door for door, _ in doors if door == "sleep"])
        pastes += counts.pastes
        runs += counts.runs
        refusals += counts.refused
        segments += counts.segments
        rows.append(
            {
                "take": wav.name,
                "audio_s": round(len(pcm) / 2 / SAMPLE_RATE, 2),
                "segments": counts.segments,
                "refused": counts.refused,
                "fold_refused": fold.count,
                "fold_named": fold.named,
                "fold_summaries": fold.summaries,
                "wake_doors": len([door for door, _ in doors if door == "wake"]),
                "sleep_doors": len([door for door, _ in doors if door == "sleep"]),
                "pastes": counts.pastes,
                "runs": counts.runs,
            }
        )
        row = rows[-1]
        print(
            f"[false] {row['take']}: {row['audio_s']} s audio, {counts.segments} segments, "
            f"{counts.refused} refused, {row['wake_doors']} wake doors "
            f"(fold: {fold.named} named, {fold.summaries} summaries)"
        )
    heard = sum(1 for row in rows if row["segments"] > 0 or row["refused"] > 0)
    verdict = wakes == 0 and sleep_doors == 0 and pastes == 0 and runs == 0
    return {
        "takes": len(takes),
        "takes_heard": heard,
        "audio_minutes": round(total_s / 60.0, 2),
        "segments": segments,
        "refused": refusals,
        "wake_doors": wakes,
        "sleep_doors": sleep_doors,
        "pastes": pastes,
        "runs": runs,
        "zero_false_wakes": verdict,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--idle-seconds", type=int, default=45)
    parser.add_argument("--latency-rounds", type=int, default=5)
    parser.add_argument("--regen-corpus", action="store_true")
    parser.add_argument("--skip-idle", action="store_true")
    parser.add_argument("--idle-child", type=int, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.idle_child is not None:
        return idle_child(args.idle_child)

    durations = synthesize(regen=args.regen_corpus)
    corpus_s = sum(value for name, value in durations.items() if name != "wake-phrase")
    print(f"[bench] corpus: {len(durations) - 1} wavs, {corpus_s / 60.0:.1f} min audio")

    cmap = load_map(daemon.exec_command_map_path(None))
    profile = load_profile()
    gate = daemon.make_command_gate(profile, cmap)
    engine = get_engine(profile.engine, profile)
    print(f"[bench] engines warm: dictation={engine.name} gate={'vosk' if gate else 'none'}")

    report = {"engine": engine.name, "corpus": durations}
    if not args.skip_idle:
        report["idle"] = measure_idle(args.idle_seconds)
        for phase in report["idle"]["phases"]:
            print(
                f"[idle] {phase['label']}: cpu {phase['cpu_percent']}% "
                f"(rss {phase['rss_start_mib']} -> {phase['rss_end_mib']} MiB, "
                f"peak {phase['peak_mib']})"
            )
    report["wake_latency"] = measure_latency(cmap, profile, gate, engine, args.latency_rounds)
    report["false_wakes"] = measure_false_wakes(cmap, profile, gate, engine)
    print(json.dumps(report))
    if not report["false_wakes"]["zero_false_wakes"]:
        print("[bench] FAIL: the asleep lane opened a door or fired an effect", file=sys.stderr)
        return 1
    print("[bench] PASS: zero false wakes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
