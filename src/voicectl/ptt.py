"""ptt.py — speech-input front door (HS-76.2): arm with the key, talk,
→ text. capture(tmpfs) → vad.trim → stt.get_engine().transcribe().
Two trigger modes; voice detection (mode="toggle") is the default
(owner ruling 2026-11-26) — hold ("push-to-talk") is the alternative.

pynput is a passive X11 (python-xlib/XRecord) listener: no EVIOCGRAB, no key
suppression, no lockout — we only watch for press/release of one key. Default
"pause": the Pause/Break key has no solo action on Plasma/Firefox/Konsole,
while Super/Cmd cannot be a hold key (a held Super triggers the KDE activity
overview). Documented alternates: "ctrl_r" (right Ctrl, also passive-safe)
and F13-F24 — the lanes B5 hardware (pedals/expander) maps to; any pynput
Key attribute name is accepted. If the passive listener ever misbehaves, the
fallback stays a KDE global shortcut invoking this same entry point headless
with --file; no code change needed for it.

X auto-repeats press events while a key is held; the Ptt gate ignores any
press while the key is logically down, so one hold = exactly one press
callback and one release callback. In toggle mode — the default, voice
detection ([ptt] mode = "toggle") — the same gate keeps a held key from
flip-flopping the session: press starts, the next press stops, releases are
ignored apart from clearing the gate.

pynput imports lazily, so `import voicectl.ptt` and `--file` work headless.

Owner demo:
    python -m voicectl.ptt                 # X11 session; voice detection
                                           # (default): press to start, again
                                           # to stop
    python -m voicectl.ptt --mode hold     # push-to-talk: hold while speaking
    python -m voicectl.ptt --file x.wav    # vad+transcribe, no X
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import wave
from pathlib import Path

from .capture import Recorder, next_wav, tmpfs_dir
from .stt.engines import ENGINES, SAMPLE_RATE, Profile, get_engine, load_profile, pin_threads
from .vad import PAD_S, Vad

DEFAULT_KEY = "pause"
# Voice detection (toggle) is the default trigger (owner ruling 2026-11-26);
# "hold" is the push-to-talk alternative.
DEFAULT_MODE = "toggle"
MODES = ("hold", "toggle")
DEFAULT_LIVE = True         # HS-76.5: segment-wise live dictation is the default
DEFAULT_END_SILENCE_S = 1.5  # a segment ends after this much trailing silence
END_SILENCE_RANGE = (0.8, 3.0)  # clamp bounds, see ptt_end_silence_s
DEFAULT_VAD_THRESHOLD = 0.5     # StreamVad's own speech-probability default
VAD_THRESHOLD_RANGE = (0.1, 0.9)  # clamp bounds, see ptt_vad_threshold
DEFAULT_DYNAMIC_END_SILENCE = False  # HS-76.16: off = the static end_silence_s path
DEFAULT_END_SILENCE_SHORT_S = 0.5    # short utterances close this after end-of-speech
END_SILENCE_SHORT_RANGE = (0.3, 1.5)  # clamp bounds, see ptt_dynamic_config
DEFAULT_END_SILENCE_LONG_S = 1.5     # long utterances keep this window (== DEFAULT_END_SILENCE_S)
END_SILENCE_LONG_RANGE = (1.0, 3.0)   # clamp bounds, see ptt_dynamic_config
DEFAULT_LONG_AFTER_S = 2.0            # speech this long counts as an utterance, not a command
LONG_AFTER_RANGE = (0.5, 5.0)         # clamp bounds, see ptt_dynamic_config
DEFAULT_PREROLL_S = 1.0               # HS-76.7: raw audio kept before each segment onset
PREROLL_RANGE = (0.5, 2.0)            # clamp bounds, see ptt_preroll_s
DEFAULT_MIN_SPEECH_DURATION = 0.10    # speech confirmation floor (sherpa's own default is 0.25)
MIN_SPEECH_DURATION_RANGE = (0.05, 0.5)  # clamp bounds, see ptt_min_speech_duration
# Repo root: src/voicectl/ptt.py -> parents[2]; same [stt] TOML can carry [ptt].
_REPO_ROOT = Path(__file__).resolve().parents[2]


class Ptt:
    """Drives one start/stop pair per session, passively.
    mode="toggle" (DEFAULT — voice detection): one press starts, the next
    press stops (see its paragraph below).
    mode="hold" (push-to-talk): hold the key -> on_press fires exactly once; release
    -> on_release exactly once. X auto-repeat sends repeated press events while
    the key is held: a press while logically-down is a no-op until the matching
    release (the recorder must start once per hold, stop() must fire once per
    release).
    mode="toggle": one press starts, the next press stops (on_release fires on
    that second press); key releases are ignored except for clearing the
    repeat gate, so holding the key through auto-repeat cannot flip-flop the
    session. Two flags, not one: `_down` is the X logical key state (the gate),
    `_active` is whether a capture session is open — in toggle mode those come
    apart, since the key is up while you talk. A keyup lost to a focus change
    costs exactly one ignored press (the next keyup re-arms the gate), and the
    recorder's 15 s cap bounds the open mic either way.
    Callback return values (VS-13 round two): an on_press that returns False
    said no — the daemon refused the press (screen-lock guard) and opened
    nothing — so the gate rolls itself back at once (hold: `_held`,
    voice-detection: `_active`) and the next press reaches the daemon instead
    of being dropped as auto-repeat or read as a stop. Returning None (every
    older caller) or True means a session is open. on_release's result is
    ignored.
    Callbacks run on the listener thread: keep them short.
    key: pynput Key attribute name ("pause", "ctrl_r", "f13") or one char."""

    def __init__(self, key: str = DEFAULT_KEY, on_press=None, on_release=None,
                 mode: str = DEFAULT_MODE) -> None:
        if mode not in MODES:
            raise ValueError(f"mode {mode!r} is not one of {', '.join(MODES)}")
        self.key_name = key
        self.mode = mode
        self._on_press = on_press
        self._on_release = on_release
        self._listener = None
        self._held = False    # hold mode: key logically down
        self._down = False    # toggle mode: repeat gate (X logical state)
        self._active = False  # toggle mode: session open between presses

    def start(self) -> None:
        from pynput import keyboard  # lazy: headless import stays clean

        key = getattr(keyboard.Key, self.key_name, None)
        if key is None and len(self.key_name) == 1:
            key = keyboard.KeyCode.from_char(self.key_name)
        if key is None:
            raise ValueError(f"not a pynput key name: {self.key_name!r} "
                             "(try 'pause', 'ctrl_r', 'f13'; single char = printable key)")
        on_press, on_release = self._handlers(key)
        self._listener = keyboard.Listener(on_press=on_press, on_release=on_release,
                                           suppress=False)  # passive: never swallow keys
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
        # A key that was down when the listener died must not leave the gate
        # armed for a later start(); stop() is idempotent.
        self._held = self._down = self._active = False

    def disarm(self) -> None:
        """Release the gate without stopping the listener (VS-13): the
        screen-lock guard can end a session while the key is still logically
        held, and the keyup that would disarm the gate may never arrive —
        the lock screen's keyboard grab swallows it, the same lost keyup that
        forces capture.py's cap watchdog. Left armed, every later press reads
        as auto-repeat and is dropped silently, so dictation would never come
        back after unlocking (owner field report 2026-11-26)."""
        self._held = self._down = self._active = False

    def engage_session(self) -> None:
        """Open the gate to match a session the DAEMON started (VS-13
        auto-resume, owner ruling 2026-11-26): when the guard's unlock
        transition re-opens the voice-detection session, no key was pressed
        for it — left disarmed, the owner's next press would start a SECOND
        session on top of the live one. `_active` says session open, so that
        press is read as the normal stop instead. The mirror of disarm().

        hold mode: a documented no-op. The hold flags (_held) mirror the
        physical key state, and the owner holds no key for a passively
        re-opened session — a hold session cannot exist without a press, so
        there is nothing to engage (hold recovers by the owner pressing
        again, which is exactly how the field worked before auto-resume)."""
        if self.mode == "toggle":
            self._active = True

    def _handlers(self, key: object) -> tuple:
        """The auto-repeat gate, kept out of start() so it can be unit-proven
        with direct callback invocation — no pynput, no X connection needed."""
        if self.mode == "toggle":
            return self._toggle_handlers(key)

        def on_press(k: object) -> None:
            if k == key and not self._held:
                self._held = True
                if self._on_press and self._on_press() is False:
                    # Gate rollback (VS-13 round two): the daemon refused this
                    # press (screen-lock guard), so nothing is open — leaving
                    # the gate armed would read every later press as
                    # auto-repeat and drop it, forever and silently.
                    self._held = False

        def on_release(k: object) -> None:
            if k == key and self._held:
                self._held = False
                if self._on_release:
                    self._on_release()

        return on_press, on_release

    def _toggle_handlers(self, key: object) -> tuple:
        """Press starts the session, the next press stops it (on_release is the
        stop callback). The repeat gate is unchanged in spirit: presses arriving
        while the key is logically down are auto-repeat, not new presses."""
        def on_press(k: object) -> None:
            if k != key or self._down:
                return
            self._down = True
            if self._active:
                self._active = False
                if self._on_release:
                    self._on_release()
            else:
                self._active = True
                if self._on_press and self._on_press() is False:
                    # Gate rollback (VS-13 round two, the owner's wedge — this
                    # is the mode the field host runs): the daemon refused the
                    # start (screen locked), so `_active` must not stay true.
                    # Left true, the NEXT press is taken for a stop and fired
                    # at a session that was never opened: every second press
                    # silent, and nothing in any capture says so.
                    self._active = False
                    # `_down` deliberately stays as it is: it is this physical
                    # hold's auto-repeat gate, and clearing it here would let
                    # X auto-repeat hammer the guard (and the event log) while
                    # the key is held. Its keyup re-arms the gate.

        def on_release(k: object) -> None:
            if k == key:
                self._down = False  # arm the gate for the next real press

        return on_press, on_release


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def _ptt_table(config_path: Path | None = None) -> dict:
    """The [ptt] table of the profile TOML, same search order as load_profile
    (explicit --config, $VOICECTL_CONFIG, repo voicectl.toml, built-in; an
    explicit-but-missing file already failed in load_profile before this is
    consulted)."""
    import tomllib
    cfg = config_path or (Path(os.environ["VOICECTL_CONFIG"])
                          if os.environ.get("VOICECTL_CONFIG") else _REPO_ROOT / "voicectl.toml")
    if not cfg.is_file():
        return {}
    with cfg.open("rb") as fh:
        return tomllib.load(fh).get("ptt", {})


def ptt_key(config_path: Path | None = None) -> str:
    """[ptt] key, DEFAULT_KEY when unset."""
    return str(_ptt_table(config_path).get("key", DEFAULT_KEY))


def ptt_mode(config_path: Path | None = None) -> str:
    """[ptt] mode, DEFAULT_MODE ("toggle") when unset. An unrecognised value is an
    error rather than a silent fallback: which press opens the mic is a safety
    behaviour the owner should have to write down correctly."""
    mode = str(_ptt_table(config_path).get("mode", DEFAULT_MODE))
    if mode not in MODES:
        raise ValueError(f"[ptt].mode {mode!r} is not one of {', '.join(MODES)}")
    return mode


def ptt_live(config_path: Path | None = None) -> bool:
    """[ptt] live (HS-76.5): True by default — each utterance is transcribed and
    pasted the moment the speaker stops, no keypress per sentence. False restores
    the one-clip-per-session path. A non-boolean (say `live = "yes"`) raises at
    startup rather than becoming truthy by accident — which capture pipeline
    runs is a safety behaviour, same rule as a [ptt].mode typo."""
    val = _ptt_table(config_path).get("live", DEFAULT_LIVE)
    if not isinstance(val, bool):
        raise ValueError(f"[ptt].live {val!r} is not a boolean")
    return val


def ptt_end_silence_s(config_path: Path | None = None) -> float:
    """[ptt] end_silence_s: trailing silence that closes a live segment (and so
    sends it to the paste queue). Clamped into END_SILENCE_RANGE: below ~0.8 s a
    conversational pause inside a sentence cuts it in half; the Soniox production
    default max-endpoint-delay of 2000 ms shows where the comfortable upper end
    sits for dictation, and 3.0 s bounds the wait for the last paste. A
    non-numeric value raises rather than guessing — same rule as [ptt].mode."""
    val = _ptt_table(config_path).get("end_silence_s", DEFAULT_END_SILENCE_S)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[ptt].end_silence_s {val!r} is not a number")
    return float(min(max(float(val), END_SILENCE_RANGE[0]), END_SILENCE_RANGE[1]))


def ptt_vad_threshold(config_path: Path | None = None) -> float:
    """[ptt] vad_threshold: the speech probability the streaming VAD needs to
    call a window speech (StreamVad's own default 0.5). Clamped into
    VAD_THRESHOLD_RANGE: a noisy mic drags quiet utterances below 0.5, and they
    never open a segment, so 0.3 is the documented way to recover them; below
    ~0.1 room noise starts looking like speech, above ~0.9 only shouting
    survives — bound the footgun, same rule as [ptt].end_silence_s. A
    non-numeric value raises rather than guessing."""
    val = _ptt_table(config_path).get("vad_threshold", DEFAULT_VAD_THRESHOLD)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[ptt].vad_threshold {val!r} is not a number")
    return float(min(max(float(val), VAD_THRESHOLD_RANGE[0]),
                     VAD_THRESHOLD_RANGE[1]))


def ptt_preroll_s(config_path: Path | None = None) -> float:
    """[ptt] preroll_s (HS-76.7): seconds of raw audio kept before a
    segment's detected onset and handed to the engine with it. The
    confirmation floor is what makes bare words open at all
    ([ptt].min_speech_duration); the preroll guarantees the word head
    survives the slice whatever the detector's back-fill does — measured
    (bench/results/vad-preroll-2026-11-24.md) sherpa's raw_start sits at
    or before the true RMS onset for the median word but lagged up to
    278 ms on a noise-led onset, and its own back-fill is only PAD_S.
    Clamped into PREROLL_RANGE: below ~0.5 s the back-fill stops
    covering clipped word onsets again, above 2.0 s every segment drags
    seconds of dead air into the engine, which helps nothing and wastes
    transcription time — bound the footgun, same rule as
    [ptt].end_silence_s. A non-numeric value raises rather than guessing."""
    val = _ptt_table(config_path).get("preroll_s", DEFAULT_PREROLL_S)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[ptt].preroll_s {val!r} is not a number")
    return float(min(max(float(val), PREROLL_RANGE[0]), PREROLL_RANGE[1]))


def ptt_min_speech_duration(config_path: Path | None = None) -> float:
    """[ptt] min_speech_duration (HS-76.7): the shortest speech burst the
    VAD confirms at all. StreamVad's constructor keeps sherpa's 0.25, but
    the shipped default here is 0.10: measured on 32 bare words cut from
    the command fixtures (bench/results/vad-preroll-2026-11-24.md), the
    0.25 floor drops every word whose above-threshold energy is shorter
    than a quarter second — "down" among them — while 0.10 confirms
    29/32 (all but three sub-threshold-energy raw-capture words no floor
    catches) with zero noise-activation delta over 300 s of the owner's
    quiet-room capture. Clamped into MIN_SPEECH_DURATION_RANGE: below
    ~0.05 s plosive tails and desk noise start opening segments, above
    0.5 s the very commands this exists to save are dropped again. A
    non-numeric value raises rather than guessing."""
    val = _ptt_table(config_path).get("min_speech_duration",
                                      DEFAULT_MIN_SPEECH_DURATION)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"[ptt].min_speech_duration {val!r} is not a number")
    return float(min(max(float(val), MIN_SPEECH_DURATION_RANGE[0]),
                     MIN_SPEECH_DURATION_RANGE[1]))


def ptt_dynamic_config(config_path: Path | None = None
                       ) -> tuple[bool, float, float, float]:
    """[ptt] dynamic end-silence (HS-76.16) as one tuple:
    (dynamic_end_silence, end_silence_short_s, end_silence_long_s, long_after_s).

    dynamic_end_silence: False by default — the static [ptt].end_silence_s
    closes every live segment exactly as before. True switches the live
    segmenter to the two-window policy: speech shorter than long_after_s
    closes end_silence_short_s after end-of-speech (a spoken command lands
    fast), speech at least that long keeps waiting until end_silence_long_s
    of silence so a breath mid-sentence never splits dictation in half.

    Clamps, same bound-the-footgun rule as [ptt].end_silence_s: short into
    END_SILENCE_SHORT_RANGE (below 0.3 s sherpa cannot confirm the close
    and room noise starts ending commands), long into END_SILENCE_LONG_RANGE
    (3.0 s bounds the wait for the last paste of a long utterance, and the
    range starts at 1.0 s — the owner-tuned dictation window must not be
    shrunk below a conversational breath), long_after_s into
    LONG_AFTER_RANGE (below 0.5 s every two-word phrase counts as an
    'utterance' and nothing gets the fast close; above 5 s even full
    sentences keep the fast close and dictation starts splitting).
    A non-boolean or non-numeric value raises rather than guessing — same
    rule as [ptt].mode. short >= long is a contradiction (the fast close
    would fire after the long window had already expired), so it raises at
    startup instead of silently merging nothing."""
    t = _ptt_table(config_path)
    dyn = t.get("dynamic_end_silence", DEFAULT_DYNAMIC_END_SILENCE)
    if not isinstance(dyn, bool):
        raise ValueError(f"[ptt].dynamic_end_silence {dyn!r} is not a boolean")

    def num(key: str, default: float, lo: float, hi: float) -> float:
        val = t.get(key, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValueError(f"[ptt].{key} {val!r} is not a number")
        return float(min(max(float(val), lo), hi))

    short = num("end_silence_short_s", DEFAULT_END_SILENCE_SHORT_S,
                *END_SILENCE_SHORT_RANGE)
    long_s = num("end_silence_long_s", DEFAULT_END_SILENCE_LONG_S,
                 *END_SILENCE_LONG_RANGE)
    after = num("long_after_s", DEFAULT_LONG_AFTER_S, *LONG_AFTER_RANGE)
    if short >= long_s:
        raise ValueError(f"[ptt].end_silence_short_s {short} must stay below "
                         f"[ptt].end_silence_long_s {long_s}")
    return dyn, short, long_s, after


def _load_engines(profile: Profile):
    try:
        return get_engine(profile.engine, profile)
    except Exception as e:
        print(f"voicectl.ptt: cannot start engine {profile.engine!r}: {e}", file=sys.stderr)
        print("voicectl.ptt: models live under $VOICECTL_OFFLOAD; if missing, "
              "run bench/fetch_models.sh", file=sys.stderr)
        return None


def _transcribe(eng, vad: Vad, wav: Path) -> None:
    """One capture -> one printed line, stt/cli.py shape:
    ENGINE RAW_S SPEECH_S TEXT (second duration = vad-trimmed speech)."""
    secs = wav_seconds(wav)
    speech = vad.trim(wav)
    text = eng.transcribe((SAMPLE_RATE, speech))
    print(f"{eng.name} {wav} {secs:.2f} {len(speech) / SAMPLE_RATE:.2f} {text}")


def _run_file(vad: Vad, profile: Profile, args) -> int:
    eng = _load_engines(profile)
    if eng is None:
        return 1
    try:
        secs = wav_seconds(args.file)
        _transcribe(eng, vad, args.file)
    except (FileNotFoundError, wave.Error, ValueError) as e:
        print(f"voicectl.ptt: {args.file}: {e}", file=sys.stderr)
        return 1
    if args.stats:
        print(f"voicectl.ptt: {args.file} raw {secs:.2f} s (vad: pad ±{PAD_S * 1000:.0f} ms)",
              file=sys.stderr)
    return 0


def _run_ptt(vad: Vad, profile: Profile, args) -> int:
    eng = _load_engines(profile)
    if eng is None:
        return 1
    session: dict[str, Recorder] = {}

    def press() -> None:
        try:
            rec = Recorder(next_wav(tmpfs_dir()), cap_s=15.0)
            rec.start()
        except (RuntimeError, ValueError) as e:
            print(f"voicectl.ptt: capture failed: {e}", file=sys.stderr)
            return
        session["rec"] = rec
        print("REC", file=sys.stderr)

    def release() -> None:
        rec = session.pop("rec", None)
        if rec is None:
            return
        wav = rec.stop()
        try:
            _transcribe(eng, vad, wav)
        finally:
            wav.unlink(missing_ok=True)  # audio is non-persistent (safety invariants)

    ptt = Ptt(key=args.key, on_press=press, on_release=release, mode=args.mode)
    try:
        ptt.start()
    except Exception as e:  # bad key name / no X display
        print(f"voicectl.ptt: cannot start passive listener: {e}", file=sys.stderr)
        print("voicectl.ptt: PTT needs an X11 session; headless test: --file SOME.wav",
              file=sys.stderr)
        return 1
    how = (f"hold {args.key} and talk, release to transcribe" if args.mode == "hold"
           else f"press {args.key} to start, press again to stop")
    print(f"ptt: {how} (Ctrl-C quits); passive listener, keys never swallowed",
          file=sys.stderr)
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        rec = session.pop("rec", None)
        if rec is not None:
            rec.stop().unlink(missing_ok=True)  # exit mid-utterance: audio must not linger
        ptt.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.ptt",
        description="Voice dictation: capture -> silero VAD trim -> transcribe. "
                    "Output: ENGINE RAW_S SPEECH_S TEXT.")
    ap.add_argument("--key",
                    help="trigger key: any pynput Key attribute name. Default "
                         "[ptt].key from the profile TOML, else 'pause' — the Pause "
                         "key has no solo action in Plasma/Firefox/Konsole (a held "
                         "Super/Cmd triggers the KDE overview, so it cannot be a hold "
                         "key). Documented alternates: 'ctrl_r', and F13-F24 on "
                         "keyboards/pedals that can emit them (the B5 hardware lanes).")
    ap.add_argument("--mode", choices=MODES,
                    help="toggle (DEFAULT, voice detection): one press starts, "
                         "the next press stops. hold (push-to-talk): key down "
                         "starts, key up stops. Default is [ptt].mode from the "
                         "profile TOML, else 'toggle'.")
    ap.add_argument("--engine", choices=sorted(ENGINES), help="engine override (default: profile engine)")
    ap.add_argument("--config", type=Path, help="profile TOML (default: $VOICECTL_CONFIG, "
                                                "else repo voicectl.toml, else built-in)")
    ap.add_argument("--file", type=Path, metavar="FILE.wav",
                    help="headless: skip PTT, vad+transcribe this wav")
    ap.add_argument("--stats", action="store_true", help="append raw duration + vad settings")
    args = ap.parse_args(argv)

    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    args.key = args.key or ptt_key(args.config)
    try:
        args.mode = args.mode or ptt_mode(args.config)
    except ValueError as e:
        print(f"voicectl.ptt: {e}", file=sys.stderr)
        return 2
    pin_threads(profile)  # before any engine/sherpa import (OMP_NUM_THREADS ordering)
    try:
        vad = Vad()
    except RuntimeError as e:
        print(f"voicectl.ptt: {e}", file=sys.stderr)
        return 1
    return _run_file(vad, profile, args) if args.file else _run_ptt(vad, profile, args)


if __name__ == "__main__":
    raise SystemExit(main())
