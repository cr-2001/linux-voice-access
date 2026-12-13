"""tray.py — honest capture-state tray icon + kill switch (DESIGN invariant
"Tray = honest capture state"; B2). Only set_state() ever changes the icon:
no self-animation, no spinner unless the daemon says so ("think" is a
static ring, never a fake spinner).

Backend ladder, probed in the constructor (never at import time):
1. pystray's appindicator (SNI) backend — the only pystray backend Plasma 6
   draws (its gtk/xorg backends are XEmbed — dropped in Plasma 6; its dummy
   is no tray), so only pystray._appindicator counts as live=True.
2. Pure-python StatusNotifierItem over dbus: SKIPPED. A jeepney-based SNI
   (+dbusmenu for the right-click) is ~150–250 lines and this container has
   no session bus to test against (no dbus-daemon/dbus-run-session, only
   systemd-activated dbus-broker) — that would be unproven code, not a
   fallback. Revisit only if the owner wants to drop the two dnf deps below.
3. Fallback: no-op backend printing "[tray] state -> <state>" to stderr on
   every set_state (and "[tray] router mode -> <mode>" on every
   set_router_mode); .live stays False. A fallback tray has no menu at all —
   the menu items (toggle + kill) exist only on the real appindicator tray.

Verification status — read before trusting a live icon:
- CONTAINER-PROVEN (2026-11-23, no X, no session bus): import clean; demo
  lands on the fallback (live=False) with visible state prints; --test-kill
  fires on_kill; --test-toggle prints the visible not-wired line (the demo
  has no daemon to inject a toggle brain); the live path is unit-proven
  only with an injected fake pystray module (tests/test_tray.py pins the
  menu items and the toggle handler). pystray 0.19.5 `import` fails here
  (gi missing → xorg candidate → Xlib.error.DisplayNameError), which is why
  probing is runtime.
- HOST, NOT YET RUN (owner acceptance): KDE/X11 `python -m voicectl.tray
  --hold 30` → icon in the Plasma tray, right-click → kill item fires on_kill;
  under the daemon, the same right-click carries "Toggle voice input" above
  it (VS-38 — the daemon host drill is the card's AC#3).
- HOST REQUIREMENTS: pip: pystray + pillow (setup_env.sh). The daemon venv
  must also see GObject: `dnf install python3-gobject libappindicator-gtk3`
  (both names + the AppIndicator3-0.1.typelib path verified via dnf
  repoquery 2026-11-23), then either recreate the venv with
  --system-site-packages (setup_env.sh builds it without — owner call) or
  pip PyGObject (needs gcc + cairo/girepository devel headers).

Icons: pystray's GTK-family backends save PIL images (theme-name strings are
not supported there); the theme names below are tooltips + hints for future
native-SNI work only.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from collections.abc import Callable

# state -> (icon-theme name hint, tooltip, rgb)
# Tooltips are claims about the mic; keep them matched to what the daemon
# actually does around each set_state() call. "idle" says NOT recording, not
# "muted": the daemon leaves the source unmuted between sessions (wpctl mute
# is the kill-switch action only); revisit wording if the owner rules for
# mute-outside-sessions per DESIGN. The tooltip the panel shows is this
# base text plus the router-mode suffix — only _tooltip() composes them.
_STATES = {
    "idle": ("microphone-sensitive", "voicectl: idle — not recording", (110, 110, 110)),
    "rec": ("media-record", "voicectl: RECORDING — mic live", (204, 0, 0)),
    "think": ("process-working", "voicectl: thinking — transcribing", (64, 128, 200)),
}

# The router modes the daemon can speak (VS-4.4); set_router_mode() raises
# on anything else — set_state's raise-never-guess rule, same reasoning.
_MODES = ("command", "default", "dictation")


def _tooltip(state: str, mode: str) -> str:
    """The one tooltip compositor: base state claim + " · <mode> mode"
    suffix. Tooltips are mic claims; the suffix adds which router mode is
    routing speech right now, so one hover answers "what is it doing"
    fully. Always shown, "default" included: the VS-4.4 AC asks the tray
    to name the mode, not just flag a departure from it. Both set_state
    and set_router_mode title through here, so a state change and a mode
    change can never disagree about the tooltip."""
    return f"{_STATES[state][1]} · {mode} mode"


def _state_image(state: str):
    """22x22 glyph: filled disc (idle grey / recording red), ring for
    "think". Lazy PIL import: the fallback backend needs no pillow."""
    from PIL import Image, ImageDraw

    _hint, _tip, color = _STATES[state]
    img = Image.new("RGBA", (22, 22), (0, 0, 0, 0))
    box = [2, 2, 20, 20]
    if state == "think":
        ImageDraw.Draw(img).ellipse(box, outline=color, width=4)
    else:
        ImageDraw.Draw(img).ellipse(box, fill=color)
    return img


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
    indicator that shows the state. on_toggle (VS-38) is the daemon's ONE
    shared toggle callable (D-Bus door and menu click run the same
    object); it runs on the same loop thread and a raise there is one
    visible line, never a dead tray.
    """

    def __init__(self, name: str, on_kill: Callable[[], None],
                 on_toggle: Callable[[], object] | None = None) -> None:
        if not callable(on_kill):
            raise TypeError("on_kill must be callable")
        if on_toggle is not None and not callable(on_toggle):
            raise TypeError("on_toggle must be callable or None")
        self._name = name
        self._on_kill = on_kill
        self._on_toggle = on_toggle
        self._lock = threading.Lock()
        self._state = "idle"
        self._mode = "default"  # VS-4.4: the daemon's startup mode, so
        # set_state() titles correctly before the first set_router_mode()
        self._icon = None  # pystray.Icon, set only on the appindicator backend
        self._thread = None
        self._stopped = False
        self.live, why = self._probe_appindicator()
        print(f"[tray] backend: {'appindicator (live)' if self.live else 'fallback (stderr, live=False)'} — {why}",
              file=sys.stderr, flush=True)

    def _probe_appindicator(self) -> tuple[bool, str]:
        """Try the one tray backend Plasma 6 can render. Any failure — no
        pystray, no gi, no Display, no session bus — is a fallback, never an
        exception out of the constructor."""
        try:
            import pystray
            from pystray import Menu, MenuItem
            if pystray.Icon.__module__ != "pystray._appindicator":
                return False, (f"pystray picked {pystray.Icon.__module__}; "
                               "Plasma 6 renders only appindicator (SNI)")
            items = []
            if self._on_toggle is not None:
                # VS-38: the mouse activation door, above the kill switch.
                items.append(MenuItem("Toggle voice input",
                                      self._toggle_menu_action))
            items.append(MenuItem("Stop voicectl (kill switch)",
                                  self._kill_menu_action, default=True))
            self._icon = pystray.Icon(
                self._name,
                icon=_state_image(self._state),
                title=_tooltip(self._state, self._mode),
                menu=Menu(*items),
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
        current = self._state  # honor a set_state() that ran before start()
        mode = self._mode  # ...and a set_router_mode() that did

        def _setup(icon) -> None:
            icon.icon = _state_image(current)
            icon.title = _tooltip(current, mode)
            icon.visible = True

        self._thread = threading.Thread(target=self._icon.run, args=(_setup,),
                                        name=f"{self._name}-tray", daemon=True)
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
                print(f"[tray] set_state({state!r}) ignored: tray stopped",
                      file=sys.stderr, flush=True)
                return
            self._state = state
            if self.live:
                self._icon.icon = _state_image(state)
                self._icon.title = _tooltip(state, self._mode)
            else:
                print(f"[tray] state -> {state}", file=sys.stderr, flush=True)

    def set_router_mode(self, name: str) -> None:
        """The only way the mode suffix changes (VS-4.4): the daemon calls
        this at startup and on every spoken switch. An unknown mode is a
        daemon bug: raise, never name a guessed mode on the panel. Same
        stopped-tray rule as set_state — after stop() a mode change is one
        ignored visible line, never a resurrected icon."""
        if name not in _MODES:
            raise ValueError(f"unknown router mode {name!r} (use {'|'.join(_MODES)})")
        with self._lock:
            if self._stopped:
                print(f"[tray] set_router_mode({name!r}) ignored: tray stopped",
                      file=sys.stderr, flush=True)
                return
            self._mode = name
            if self.live:
                self._icon.title = _tooltip(self._state, name)
            else:
                print(f"[tray] router mode -> {name}",
                      file=sys.stderr, flush=True)

    def stop(self) -> None:
        with self._lock:
            first_stop = not self._stopped
            self._stopped = True
        if not (first_stop and self.live):
            return
        self._icon.stop()  # idempotent on pystray's side; quits its GLib loop
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _kill_menu_action(self, _icon) -> None:
        self._fire_kill()

    def _toggle_menu_action(self, _icon) -> None:
        self._fire_toggle()

    def _fire_toggle(self) -> None:
        """Menu click on "Toggle voice input": run the daemon's ONE shared
        toggle (same object as the D-Bus handler, VS-38) on the tray loop
        thread — press()/release() already tolerate foreign threads — and
        log the reply line. _fire_kill's honesty shape: a raise from the
        toggle is the daemon's bug, so one visible line and the tray (the
        state indicator and the kill switch) stays up."""
        try:
            result = self._on_toggle()
        except Exception as e:
            print(f"[tray] toggle raised {type(e).__name__}: {e}; tray kept up",
                  file=sys.stderr, flush=True)
            return
        print(f"[tray] toggle: {result}", file=sys.stderr, flush=True)

    def _fire_kill(self) -> None:
        try:
            self._on_kill()
        except Exception as e:
            print(f"[tray] on_kill raised {type(e).__name__}: {e}; tray kept up",
                  file=sys.stderr, flush=True)
            return
        self.stop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m voicectl.tray",
        description="tray demo: cycles idle->rec->think->idle (fallback "
                    "backend prints the states to stderr; on the host the "
                    "icon should do the same visibly)")
    ap.add_argument("--test-kill", action="store_true",
                    help="fire the kill path once, as a menu click would")
    ap.add_argument("--test-toggle", action="store_true",
                    help="fire the toggle path once, as a menu click would")
    ap.add_argument("--hold", type=float, default=0.0, metavar="SEC",
                    help="keep the tray up SEC seconds after the cycle "
                         "(host acceptance: watch the panel, right-click)")
    args = ap.parse_args(argv)

    def on_kill() -> None:
        print("[tray] KILL FIRED (demo only — the daemon wires wpctl mute "
              "+ shutdown here)", file=sys.stderr, flush=True)

    tray = Tray("voicectl", on_kill)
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
            print("[tray] TOGGLE not wired — the demo tray has no daemon to "
                  "toggle; the daemon injects the shared brain",
                  file=sys.stderr, flush=True)
        else:
            tray._fire_toggle()
    elif args.hold > 0:
        time.sleep(args.hold)
        tray.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
