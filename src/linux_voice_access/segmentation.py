"""segmentation.py — the [segmentation] readers and the offline transcribe lane.

The readers hand the daemon the shipped segmentation values: the speech
probability the streaming VAD needs, the preroll ring, the speech
confirmation floor, and the two closing windows. Defaults and clamp
bounds live in config.py; this module keeps the readers' validation and
clamping.

Owner demo (offline):

    python -m linux_voice_access.segmentation x.wav   # vad+transcribe, no mic

needs the profile TOML (or its built-in defaults) and the staged model
weights (scripts/fetch_models.sh). Output line: ENGINE RAW_S SPEECH_S TEXT.
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

from .config import (
    DEFAULT_END_SILENCE_LONG_S,
    DEFAULT_END_SILENCE_SHORT_S,
    DEFAULT_LONG_AFTER_S,
    DEFAULT_MIN_SPEECH_DURATION,
    DEFAULT_PREROLL_S,
    DEFAULT_VAD_THRESHOLD,
    END_SILENCE_LONG_RANGE,
    END_SILENCE_SHORT_RANGE,
    LONG_AFTER_RANGE,
    MIN_SPEECH_DURATION_RANGE,
    PREROLL_RANGE,
    VAD_THRESHOLD_RANGE,
    load_table,
)
from .stt.engines import (
    ENGINES,
    SAMPLE_RATE,
    Profile,
    get_engine,
    load_profile,
    pin_threads,
    wav_seconds,
)
from .vad import PAD_S, Vad


def _segmentation_table(config_path: Path | None = None) -> dict[str, object]:

    return load_table("segmentation", config_path)


def segmentation_vad_threshold(config_path: Path | None = None) -> float:
    """[segmentation] vad_threshold: the speech probability the streaming VAD
    needs to call a window speech (StreamVad's own default 0.5). Clamped
    into VAD_THRESHOLD_RANGE: a noisy mic drags quiet utterances below 0.5,
    and they never open a segment, so 0.3 is the documented way to recover
    them; below ~0.1 room noise starts looking like speech, above ~0.9 only
    shouting survives — bound the footgun. A non-numeric value raises
    rather than guessing."""
    val = _segmentation_table(config_path).get("vad_threshold", DEFAULT_VAD_THRESHOLD)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[segmentation].vad_threshold {val!r} is not a number")
    return float(min(max(float(val), VAD_THRESHOLD_RANGE[0]), VAD_THRESHOLD_RANGE[1]))


def segmentation_preroll_s(config_path: Path | None = None) -> float:
    """[segmentation] preroll_s: seconds of raw audio kept before a segment's
    detected onset and handed to the engine with it. The confirmation floor
    is what makes bare words open at all
    ([segmentation].min_speech_duration); the preroll
    guarantees the word head survives the slice whatever the detector's
    back-fill does: sherpa's raw_start sits at or before the true RMS onset
    for the median word but lags up to 278 ms on a noise-led onset, and its
    own back-fill is only PAD_S.
    Clamped into PREROLL_RANGE: below ~0.5 s the back-fill stops
    covering clipped word onsets again, above 2.0 s every segment drags
    seconds of dead air into the engine, which helps nothing and wastes
    transcription time — bound the footgun. A non-numeric value raises
    rather than guessing."""
    val = _segmentation_table(config_path).get("preroll_s", DEFAULT_PREROLL_S)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[segmentation].preroll_s {val!r} is not a number")
    return float(min(max(float(val), PREROLL_RANGE[0]), PREROLL_RANGE[1]))


def segmentation_min_speech_duration(config_path: Path | None = None) -> float:
    """[segmentation] min_speech_duration: the shortest speech burst the VAD
    confirms at all. StreamVad's constructor keeps sherpa's 0.25, but the
    shipped default here is 0.10: measured on 32 bare words cut from the
    command fixtures, the 0.25 floor drops every word whose
    above-threshold energy is shorter than a quarter second — "down" among
    them — while 0.10 confirms 29/32 (all but three sub-threshold-energy
    raw-capture words no floor catches) with zero noise-activation delta
    over 300 s of quiet-room capture. Clamped into
    MIN_SPEECH_DURATION_RANGE: below ~0.05 s plosive tails and desk noise
    start opening segments, above 0.5 s the very commands this exists to
    save are dropped again. A non-numeric value raises rather than
    guessing."""
    val = _segmentation_table(config_path).get(
        "min_speech_duration", DEFAULT_MIN_SPEECH_DURATION
    )
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[segmentation].min_speech_duration {val!r} is not a number")
    return float(
        min(
            max(float(val), MIN_SPEECH_DURATION_RANGE[0]),
            MIN_SPEECH_DURATION_RANGE[1],
        )
    )


def segmentation_windows_config(
    config_path: Path | None = None,
) -> tuple[float, float, float]:
    """[segmentation] closing windows as one tuple:
    (end_silence_short_s, end_silence_long_s, long_after_s).

    The segmenter holds speech at least long_after_s long after a pause:
    a breath mid-sentence never splits dictation in half, and the held
    span waits out end_silence_long_s of silence before it emits. Speech
    shorter than that closes end_silence_short_s after its end, so a
    spoken command lands fast.

    Clamps, the same bound-the-footgun rule as every other knob: short
    into END_SILENCE_SHORT_RANGE (below 0.3 s sherpa cannot confirm the
    close and room noise starts ending commands), long into
    END_SILENCE_LONG_RANGE (3.0 s bounds the wait for the last paste of a
    long utterance, and the range starts at 1.0 s — the tuned dictation
    window must not be shrunk below a conversational breath), long_after_s
    into LONG_AFTER_RANGE (below 0.5 s every two-word phrase counts as an
    'utterance' and nothing gets the fast close; above 5 s even full
    sentences keep the fast close and dictation starts splitting).
    A non-numeric value raises rather than guessing. short >= long is a
    contradiction (the fast close would fire after the long window had
    already expired), so it raises at startup instead of silently merging
    nothing."""
    table = _segmentation_table(config_path)

    def num(key: str, default: float, min_allowed: float, max_allowed: float) -> float:
        val = table.get(key, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"[segmentation].{key} {val!r} is not a number")
        return float(min(max(float(val), min_allowed), max_allowed))

    short = num("end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S, *END_SILENCE_SHORT_RANGE)
    long_s = num("end_silence_long_s", DEFAULT_END_SILENCE_LONG_S, *END_SILENCE_LONG_RANGE)
    after = num("long_after_s", DEFAULT_LONG_AFTER_S, *LONG_AFTER_RANGE)
    if short >= long_s:
        raise ValueError(
            "[segmentation].end_silence_short_s "
            f"{short} must stay below [segmentation].end_silence_long_s {long_s}"
        )
    return short, long_s, after


def _load_engines(profile: Profile):
    try:
        return get_engine(profile.engine, profile)
    except Exception as e:
        sys.stderr.write(
            f"linux_voice_access.segmentation: cannot start engine {profile.engine!r}: {e}\n"
        )
        sys.stderr.write(
            (
                "linux_voice_access.segmentation: models root = models_dir in"
                " linux-voice-access.toml (default <repo>/models); stage weights with"
                " scripts/fetch_models.sh"
            )
            + "\n"
        )
        return None


def _transcribe(eng, vad: Vad, wav: Path) -> None:

    secs = wav_seconds(wav)
    speech = vad.trim(wav)
    text = eng.transcribe((SAMPLE_RATE, speech))
    print(f"{eng.name} {wav} {secs:.2f} {len(speech) / SAMPLE_RATE:.2f} {text}")  # noqa: T201 - offline mode result line is the product output


def _run_file(vad: Vad, profile: Profile, args) -> int:
    eng = _load_engines(profile)
    if eng is None:
        return 1
    try:
        secs = wav_seconds(args.file)
        _transcribe(eng, vad, args.file)
    except (FileNotFoundError, wave.Error, ValueError) as e:
        sys.stderr.write(f"linux_voice_access.segmentation: {args.file}: {e}\n")
        return 1
    if args.stats:
        sys.stderr.write(
            f"linux_voice_access.segmentation: {args.file} raw {secs:.2f} s (vad: pad ±{PAD_S * 1000:.0f} ms)\n"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m linux_voice_access.segmentation",
        description="Offline transcribe: vad.trim -> engine.transcribe. "
        "Output: ENGINE RAW_S SPEECH_S TEXT.",
    )
    parser.add_argument(
        "file", type=Path, metavar="FILE.wav", help="vad+transcribe this wav"
    )
    parser.add_argument(
        "--engine", choices=sorted(ENGINES), help="engine override (default: profile engine)"
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="profile TOML (default: $LINUX_VOICE_ACCESS_CONFIG, else repo linux-voice-access.toml, else built-in)",
    )
    parser.add_argument("--stats", action="store_true", help="append raw duration + vad settings")
    args = parser.parse_args(argv)

    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/sherpa import (OMP_NUM_THREADS ordering)
    try:
        vad = Vad()
    except RuntimeError as e:
        sys.stderr.write(f"linux_voice_access.segmentation: {e}\n")
        return 1
    return _run_file(vad, profile, args)


if __name__ == "__main__":
    raise SystemExit(main())
