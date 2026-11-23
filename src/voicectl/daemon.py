"""daemon.py — the B2 daemon (HS-76.3, DESIGN.md §Process model): one resident
process that puts speech into the focused app.

    python -m voicectl.daemon                  # profile defaults
    python -m voicectl.daemon --mode toggle    # press to start, press to stop
    kill -TERM <pid>                           # or Ctrl-C: graceful shutdown

One process, threads only: the pynput passive listener owns the key, the STT
engine is warm from startup (DESIGN §4: ~1 s cold load, so no per-utterance
subprocess tax), the tray shows the live capture state, and the kill switch is
the tray button — `wpctl` mutes the mic, one click away (safety invariants).

Per session: Recorder(tmpfs, 15 s cap) -> vad.trim -> engine.transcribe ->
text.paste_text (clipboard save/restore + one synthetic Ctrl+V). The wav is
unlinked as soon as the transcript exists: captured audio never persists, and
neither do transcripts — when pasting works, the text is not printed anywhere
(a systemd journal would keep it). If the paste path is unavailable the daemon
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
import signal
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

from .capture import Recorder, next_wav, tmpfs_dir
from .ptt import MODES, Ptt, ptt_key, ptt_mode
from .stt.engines import ENGINES, SAMPLE_RATE, get_engine, load_profile, pin_threads, rss_mib
from .text import RESTORE_MS, available as paste_available, paste_text
from .vad import Vad

CAP_S = 15.0   # Recorder wall-clock cap, same budget as the VAD segment length
TRAY_NAME = "voicectl"
# PipeWire/WirePlumber alias, not a fixed node id: the mute must follow the mic
# even after a device swap (host-profile.md §Audio).
DEFAULT_AUDIO_SOURCE = "@DEFAULT_AUDIO_SOURCE@"
# Repo root: src/voicectl/daemon.py -> parents[2].
_REPO_ROOT = Path(__file__).resolve().parents[2]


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


def run(args) -> int:
    """Start every resident piece, then wait for a trigger or a signal."""
    profile = load_profile(args.config)
    if args.engine:
        profile.engine = args.engine
    pin_threads(profile)  # before any engine/VAD native lib import (OMP ordering)
    restore_ms = args.restore_ms if args.restore_ms is not None else exec_restore_ms(args.config)

    try:  # warm now, not on the first utterance (DESIGN §4)
        eng = get_engine(profile.engine, profile)
    except Exception as e:
        print(f"voicectl.daemon: cannot start engine {profile.engine!r}: {e}", file=sys.stderr)
        print("voicectl.daemon: models live under $VOICECTL_OFFLOAD; if missing, "
              "run bench/fetch_models.sh", file=sys.stderr)
        return 1
    print(f"voicectl.daemon: engine {eng.name} warm, rss={rss_mib():.0f} MiB, "
          f"{profile.threads} threads", file=sys.stderr)

    try:
        vad = Vad()
    except RuntimeError as e:
        print(f"voicectl.daemon: {e}", file=sys.stderr)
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

    def press() -> None:
        if parts.get("killed"):  # kill switch raced this press (or raced startup)
            print("voicectl.daemon: capture refused — kill switch is active", file=sys.stderr)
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
        rec = session.pop("rec", None)
        if rec is None:  # a stop with no open capture (e.g. the cap already fired)
            set_state("idle")
            return
        wav = rec.stop()
        set_state("think")
        text = ""
        try:
            speech = vad.trim(wav)
            text = eng.transcribe((SAMPLE_RATE, speech))
        except Exception as e:  # one bad utterance must not take the daemon down
            print(f"voicectl.daemon: transcribe failed: {e}", file=sys.stderr)
        finally:
            wav.unlink(missing_ok=True)  # non-persistence invariant
        if not text:
            print("voicectl.daemon: empty transcript — nothing sent", file=sys.stderr)
            set_state("idle")
            return
        if can_paste:
            try:
                paste_text(text, restore_ms=restore_ms)
                print(f"voicectl.daemon: pasted {len(text)} chars "
                      f"(clipboard restored after {restore_ms} ms)", file=sys.stderr)
            except (RuntimeError, OSError) as e:
                print(f"voicectl.daemon: paste failed: {e}", file=sys.stderr)
                emit_transcript(text)
        else:
            emit_transcript(text)  # degraded mode sink — tty-only, see helper
        set_state("idle")

    ptt = Ptt(key=args.key, mode=args.mode, on_press=press, on_release=release)
    parts["ptt"] = ptt
    try:
        ptt.start()
    except Exception as e:  # bad key name, or no X display (headless dev box)
        print(f"voicectl.daemon: no PTT listener ({e.__class__.__name__}: {_flat(e)}) — "
              "running with no trigger; the key needs the X11 session", file=sys.stderr)
    else:
        how = (f"hold {args.key}, release to send" if args.mode == "hold"
               else f"press {args.key} to start, press again to stop")
        print(f"voicectl.daemon: {how}; tray kill switch mutes the mic; Ctrl-C quits",
              file=sys.stderr)
    if parts.get("killed"):  # the kill button beat the listener to it
        ptt.stop()
        stop.set()

    try:
        while not stop.wait(0.2):
            pass
    finally:  # graceful in every exit path: no orphaned recorder, listener or icon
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
                    "paste into the focused app, with a tray indicator and kill switch.")
    ap.add_argument("--config", type=Path, help="profile TOML (default: $VOICECTL_CONFIG, "
                                                "else repo voicectl.toml, else built-in)")
    ap.add_argument("--key", help="trigger key: any pynput Key attribute name "
                                  "(default: [ptt].key, else 'pause')")
    ap.add_argument("--mode", choices=MODES,
                    help="trigger mode: hold (default, [ptt].mode) or toggle")
    ap.add_argument("--engine", choices=sorted(ENGINES),
                    help="engine override (default: profile engine)")
    ap.add_argument("--restore-ms", type=int, metavar="MS",
                    help=f"clipboard restore delay after Ctrl+V (default: [exec].restore_ms, "
                         f"else {RESTORE_MS})")
    args = ap.parse_args(argv)

    try:
        args.key = args.key or ptt_key(args.config)
        args.mode = args.mode or ptt_mode(args.config)
    except ValueError as e:  # [ptt].mode typo
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2
    try:
        return run(args)
    except FileNotFoundError as e:  # an explicit $VOICECTL_CONFIG that does not exist
        print(f"voicectl.daemon: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
