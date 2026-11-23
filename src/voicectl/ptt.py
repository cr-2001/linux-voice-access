"""ptt.py — press-to-talk front door (HS-76.2): hold a key, talk, release
→ text. capture(tmpfs) → vad.trim → stt.get_engine().transcribe().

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
callback and one release callback.

pynput imports lazily, so `import voicectl.ptt` and `--file` work headless.

Owner demo:
    python -m voicectl.ptt                 # needs an X11 session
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
# Repo root: src/voicectl/ptt.py -> parents[2]; same [stt] TOML can carry [ptt].
_REPO_ROOT = Path(__file__).resolve().parents[2]


class Ptt:
    """Hold key -> on_press fires exactly once; release -> on_release exactly
    once. X auto-repeat sends repeated press events while the key is held: a
    press while logically-down is a no-op until the matching release (the
    recorder must start once per hold, stop() must fire once per release).
    Callbacks run on the listener thread: keep them short.
    key: pynput Key attribute name ("pause", "ctrl_r", "f13") or one char."""

    def __init__(self, key: str = DEFAULT_KEY, on_press=None, on_release=None) -> None:
        self.key_name = key
        self._on_press = on_press
        self._on_release = on_release
        self._listener = None
        self._held = False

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

    def _handlers(self, key: object) -> tuple:
        """The auto-repeat gate, kept out of start() so it can be unit-proven
        with direct callback invocation — no pynput, no X connection needed."""
        def on_press(k: object) -> None:
            if k == key and not self._held:
                self._held = True
                if self._on_press:
                    self._on_press()

        def on_release(k: object) -> None:
            if k == key and self._held:
                self._held = False
                if self._on_release:
                    self._on_release()

        return on_press, on_release


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def ptt_key(config_path: Path | None = None) -> str:
    """[ptt] key from the profile TOML, same search order as load_profile
    (explicit --config, $VOICECTL_CONFIG, repo voicectl.toml, built-in; an
    explicit-but-missing file already failed in load_profile before this is
    consulted)."""
    import tomllib
    cfg = config_path or (Path(os.environ["VOICECTL_CONFIG"])
                          if os.environ.get("VOICECTL_CONFIG") else _REPO_ROOT / "voicectl.toml")
    if not cfg.is_file():
        return DEFAULT_KEY
    with cfg.open("rb") as fh:
        return str(tomllib.load(fh).get("ptt", {}).get("key", DEFAULT_KEY))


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

    ptt = Ptt(key=args.key, on_press=press, on_release=release)
    try:
        ptt.start()
    except Exception as e:  # bad key name / no X display
        print(f"voicectl.ptt: cannot start passive listener: {e}", file=sys.stderr)
        print("voicectl.ptt: PTT needs an X11 session; headless test: --file SOME.wav",
              file=sys.stderr)
        return 1
    print(f"ptt: hold {args.key} and talk, release to transcribe (Ctrl-C quits); "
          "passive listener, keys never swallowed", file=sys.stderr)
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        rec = session.pop("rec", None)
        if rec is not None:
            rec.stop()
        ptt.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.ptt",
        description="Press-to-talk: capture -> silero VAD trim -> transcribe. "
                    "Output: ENGINE RAW_S SPEECH_S TEXT.")
    ap.add_argument("--key",
                    help="hold-to-talk key: any pynput Key attribute name. Default "
                         "[ptt].key from the profile TOML, else 'pause' — the Pause "
                         "key has no solo action in Plasma/Firefox/Konsole (a held "
                         "Super/Cmd triggers the KDE overview, so it cannot be a hold "
                         "key). Documented alternates: 'ctrl_r', and F13-F24 on "
                         "keyboards/pedals that can emit them (the B5 hardware lanes).")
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
    pin_threads(profile)  # before any engine/sherpa import (OMP_NUM_THREADS ordering)
    try:
        vad = Vad()
    except RuntimeError as e:
        print(f"voicectl.ptt: {e}", file=sys.stderr)
        return 1
    return _run_file(vad, profile, args) if args.file else _run_ptt(vad, profile, args)


if __name__ == "__main__":
    raise SystemExit(main())
