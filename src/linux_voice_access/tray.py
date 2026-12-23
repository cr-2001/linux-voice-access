"""tray.py — honest capture-state tray icon + kill switch. Only set_state()
ever changes the icon:
no self-animation, no spinner unless the daemon says so ("think" is a
static ring, never a fake spinner).

Backend ladder, probed in the constructor (never at import time):
1. pystray's appindicator (SNI) backend — the only pystray backend Plasma 6
   draws (its gtk/xorg backends are XEmbed — dropped in Plasma 6; its dummy
   is no tray), so only pystray._appindicator counts as live=True.
   Probing must be runtime: pystray's import itself fails without GObject.
2. Pure-python StatusNotifierItem over dbus: SKIPPED. A jeepney-based SNI
   (+dbusmenu for the right-click) is ~150-250 lines and the dev container
   has no session bus to test against — that would be unproven code, not a
   fallback.
3. Fallback: no-op backend printing "[tray] state -> <state>" to stderr on
   every set_state (and "[tray] router mode -> <mode>" on every
   set_router_mode); .live stays False. A fallback tray has no menu at all —
   the menu items (toggle + kill) exist only on the real appindicator tray.

Host requirements for a live icon: pip pystray + pillow (setup_env.sh), and
the daemon venv must also see GObject: `dnf install python3-gobject
libappindicator-gtk3`, then either recreate the venv with
--system-site-packages (setup_env.sh builds it without) or pip PyGObject
(needs gcc + cairo/girepository devel headers).

Icons: pystray's GTK-family backends save PIL images (theme-name strings are
not supported there); the theme names below are tooltips + hints for future
native-SNI work only. The per-state images are PNGs 44 px tall under this
package's assets/, width following the artwork, cropped tight so the glyph
fills the panel height (panels scale the whole pixmap). Source SVG and the
regeneration command: docs/assets/tray-megaphone.svg.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from pystray._appindicator import Icon as _PystrayIcon

# state -> (icon-theme name hint, tooltip); the pixels come from
# assets/tray-<state>.png. Tooltips are claims about the mic; keep them
# matched to what the daemon actually does around each set_state() call.
# "idle" says NOT recording, not "muted": the daemon leaves the source
# unmuted between sessions (wpctl mute is the kill-switch action only).
# "think" claims processing only while a segment is inside
# transcribe/delivery (the worker's try/finally), never while stuck.
# The tooltip the panel shows is this base text plus the router-mode
# suffix — only _tooltip() composes them.
_STATES = {
    "idle": ("microphone-sensitive", "linux-voice-access: idle — not recording"),
    "rec": ("media-record", "linux-voice-access: RECORDING — mic live"),
    "think": ("process-working", "linux-voice-access: thinking — transcribing"),
    # asleep (VS-35): the mic IS live — capture, VAD and the command gate
    # run — but the routing gate is closed, so nothing gets transcribed
    # out or executed except the wake phrase. The tooltip must not read
    # like idle: a silent asleep mic and a stopped idle mic are different
    # promises about what the microphone is doing right now.
    "asleep": (
        "microphone-sensitivity-low",
        "linux-voice-access: asleep — mic live, only the wake phrase is answered",
    ),
}

# The router modes the daemon can speak; set_router_mode() raises
# on anything else — set_state's raise-never-guess rule, same reasoning.
_MODES = ("command", "default", "dictation")


def _tooltip(state: str, mode: str) -> str:

    return f"{_STATES[state][1]} · {mode} mode"


_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _state_image(state: str):
    # Lazy PIL import: the fallback backend needs no pillow.
    from PIL import Image

    return Image.open(_ASSETS_DIR / f"tray-{state}.png").convert("RGBA")


class Tray:
    """Tray(name, on_kill, on_toggle=None): a tray icon that never lies
    about capture state, plus its context menu — the optional "Toggle
    voice input" item and the kill switch as the default item (appindicator
    menus open on either button — Plasma has no default-activate for SNI
    icons).

    The constructor never fails: without GObject/session bus it lands on the
    stderr fallback (.live == False). on_kill runs on the tray's loop thread
    (the daemon wires `wpctl` mute + shutdown there); the tray stops itself
    only if on_kill returns — a failing kill switch must not delete the one
    indicator that shows the state. on_toggle is the daemon's ONE
    shared toggle callable (D-Bus door and menu click run the same
    object); it runs on the same loop thread and a raise there is one
    visible line, never a dead tray.
    """

    def __init__(
        self, name: str, on_kill: Callable[[], None], on_toggle: Callable[[], object] | None = None
    ) -> None:
        if not callable(on_kill):
            raise TypeError("on_kill must be callable")
        if on_toggle is not None and not callable(on_toggle):
            raise TypeError("on_toggle must be callable or None")
        self._name = name
        self._on_kill = on_kill
        self._on_toggle = on_toggle
        self._lock = threading.Lock()
        self._state = "idle"
        self._mode = "default"  # the daemon's startup mode, so
        # set_state() titles correctly before the first set_router_mode()
        # pystray.Icon, set only when _probe_appindicator() returns True
        self._icon: _PystrayIcon | None = None
        self._thread = None
        self._stopped = False
        self.live, why = self._probe_appindicator()
        sys.stderr.write(
            f"[tray] backend: {('appindicator (live)' if self.live else 'fallback (stderr, live=False)')} — {why}\n"
        )
        sys.stderr.flush()

    def _probe_appindicator(self) -> tuple[bool, str]:

        try:
            import pystray
            from pystray import Menu, MenuItem

            if pystray.Icon.__module__ != "pystray._appindicator":
                return False, (
                    f"pystray picked {pystray.Icon.__module__}; "
                    "Plasma 6 renders only appindicator (SNI)"
                )
            items = []
            if self._on_toggle is not None:
                # The mouse activation door, above the kill switch.
                items.append(MenuItem("Toggle voice input", self._toggle_menu_action))
            items.append(
                MenuItem("Stop linux-voice-access (kill switch)", self._kill_menu_action, default=True)
            )
            # pystray binds the name `Icon` from whichever backend imports,
            # so its static type is a union of all backend classes; the
            # __module__ check above admits only the appindicator one.
            self._icon = cast(
                "_PystrayIcon",
                pystray.Icon(
                    self._name,
                    icon=_state_image(self._state),
                    title=_tooltip(self._state, self._mode),
                    menu=Menu(*items),
                ),
            )
            return True, "pystray appindicator/SNI icon constructed"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    def start(self) -> None:
        """Non-blocking: the pystray run loop goes on a daemon thread (run()
        would demand the main thread, but the GTK loop it drives is happy
        off-main; pystray's own construction-time refresh callbacks queue
        onto it via GLib.idle_add). Fallback: nothing to run, stays a no-op."""
        if not self.live:
            return
        # live is True only when _probe_appindicator() constructed the icon.
        assert self._icon is not None
        current = self._state  # honor a set_state() that ran before start()
        mode = self._mode  # ...and a set_router_mode() that did

        def _setup(icon) -> None:
            icon.icon = _state_image(current)
            icon.title = _tooltip(current, mode)
            icon.visible = True

        self._thread = threading.Thread(
            target=self._icon.run, args=(_setup,), name=f"{self._name}-tray", daemon=True
        )
        self._thread.start()

    def set_state(self, state: str) -> None:
        """The only way the icon changes. An unknown state is a daemon bug:
        raise, never draw a guessed state. The tooltip goes through
        _tooltip() with the current router mode, so the state claim and
        the mode claim are always composed in one place."""
        if state not in _STATES:
            raise ValueError(f"unknown tray state {state!r} (use {'|'.join(_STATES)})")
        with self._lock:
            if self._stopped:
                sys.stderr.write(f"[tray] set_state({state!r}) ignored: tray stopped\n")
                sys.stderr.flush()
                return
            self._state = state
            if self.live:
                # live is True only when _probe_appindicator() built the icon.
                assert self._icon is not None
                self._icon.icon = _state_image(state)
                self._icon.title = _tooltip(state, self._mode)
            else:
                sys.stderr.write(f"[tray] state -> {state}\n")
                sys.stderr.flush()

    def set_router_mode(self, name: str) -> None:
        """The only way the mode suffix changes: the daemon calls
        this at startup and on every spoken switch. An unknown mode is a
        daemon bug: raise, never name a guessed mode on the panel. Same
        stopped-tray rule as set_state — after stop() a mode change is one
        ignored visible line, never a resurrected icon."""
        if name not in _MODES:
            raise ValueError(f"unknown router mode {name!r} (use {'|'.join(_MODES)})")
        with self._lock:
            if self._stopped:
                sys.stderr.write(f"[tray] set_router_mode({name!r}) ignored: tray stopped\n")
                sys.stderr.flush()
                return
            self._mode = name
            if self.live:
                # live is True only when _probe_appindicator() built the icon.
                assert self._icon is not None
                self._icon.title = _tooltip(self._state, name)
            else:
                sys.stderr.write(f"[tray] router mode -> {name}\n")
                sys.stderr.flush()

    def stop(self) -> None:
        with self._lock:
            first_stop = not self._stopped
            self._stopped = True
        if not (first_stop and self.live):
            return
        # live is True only when _probe_appindicator() built the icon.
        assert self._icon is not None
        self._icon.stop()  # idempotent on pystray's side; quits its GLib loop
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _kill_menu_action(self, _icon) -> None:
        self._fire_kill()

    def _toggle_menu_action(self, _icon) -> None:
        self._fire_toggle()

    def _fire_toggle(self) -> None:
        # The menu item that reaches this is added only when a toggle handler
        # was given, so a None handler here is a wiring bug.
        assert self._on_toggle is not None
        try:
            result = self._on_toggle()
        except Exception as e:
            sys.stderr.write(f"[tray] toggle raised {type(e).__name__}: {e}; tray kept up\n")
            sys.stderr.flush()
            return
        sys.stderr.write(f"[tray] toggle: {result}\n")
        sys.stderr.flush()

    def _fire_kill(self) -> None:
        try:
            self._on_kill()
        except Exception as e:
            sys.stderr.write(f"[tray] on_kill raised {type(e).__name__}: {e}; tray kept up\n")
            sys.stderr.flush()
            return
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m linux_voice_access.tray",
        description="tray demo: cycles idle->rec->think->idle (fallback "
        "backend prints the states to stderr; on the host the "
        "icon should do the same visibly)",
    )
    parser.add_argument(
        "--test-kill", action="store_true", help="fire the kill path once, as a menu click would"
    )
    parser.add_argument(
        "--test-toggle",
        action="store_true",
        help="fire the toggle path once, as a menu click would",
    )
    parser.add_argument(
        "--hold",
        type=float,
        default=0.0,
        metavar="SEC",
        help="keep the tray up SEC seconds after the cycle "
        "(host acceptance: watch the panel, right-click)",
    )
    args = parser.parse_args(argv)

    def on_kill() -> None:
        sys.stderr.write(
            ("[tray] KILL FIRED (demo only — the daemon wires wpctl mute + shutdown here)") + "\n"
        )
        sys.stderr.flush()

    tray = Tray("linux-voice-access", on_kill)
    tray.start()
    for state in ("idle", "rec", "think", "idle"):
        tray.set_state(state)
        time.sleep(0.5)
    if args.test_kill:
        tray._fire_kill()
    elif args.test_toggle:
        # The demo has no daemon behind the tray, so there is no shared
        # toggle brain to inject: with no on_toggle there is no menu item
        # either — the visible line says so instead of a traceback.
        if tray._on_toggle is None:
            sys.stderr.write(
                (
                    "[tray] TOGGLE not wired — the demo tray has no daemon to toggle; the daemon injects the shared brain"
                )
                + "\n"
            )
            sys.stderr.flush()
        else:
            tray._fire_toggle()
    elif args.hold > 0:
        time.sleep(args.hold)
        tray.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
