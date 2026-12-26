"""tray.py — honest capture-state tray icon + kill switch. The icon changes
only on the tray's own lane, and only because a published state said so:
no self-animation, no spinner ("think" is a static ring, never a fake
spinner).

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
   every painted state (and "[tray] router mode -> <mode>" on every mode
   switch); .live stays False. A fallback tray has no menu at all —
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

import contextlib
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from reactivex import operators as op
from reactivex.abc import DisposableBase, SchedulerBase
from reactivex.disposable import CompositeDisposable

from . import events
from .lane import call_lane, named_lane

if TYPE_CHECKING:
    from pystray._appindicator import Icon as _PystrayIcon

TRAY_REPLY_TIMEOUT_S = 7.0

# state -> (icon-theme name hint, tooltip); the pixels come from
# assets/tray-<state>.png. Tooltips are claims about the mic; keep them
# matched to what the published state means while it is shown.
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
    "asleep": (
        "microphone-sensitivity-low",
        "linux-voice-access: asleep — mic live, only the wake phrase is answered",
    ),
}


def _tooltip(state: str, mode: str) -> str:

    return f"{_STATES[state][1]} · {mode} mode"


_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


def _state_image(state: str):
    # Lazy PIL import: the fallback backend needs no pillow.
    from PIL import Image

    return Image.open(_ASSETS_DIR / f"tray-{state}.png").convert("RGBA")


class Tray:
    def __init__(
        self,
        name: str,
        on_kill: Callable[[], None],
        on_toggle: Callable[[], object] | None = None,
        scheduler: SchedulerBase | None = None,
    ) -> None:
        if not callable(on_kill):
            raise TypeError("on_kill must be callable")
        if on_toggle is not None and not callable(on_toggle):
            raise TypeError("on_toggle must be callable or None")
        self._name = name
        self._on_kill = on_kill
        self._on_toggle = on_toggle
        self._lane = scheduler if scheduler is not None else named_lane("linux-voice-access-tray")
        self._state = "idle"
        self._mode = "default"  # the startup pair: the icon is honest before
        # the first published state or mode switch reaches it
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
                MenuItem(
                    "Stop linux-voice-access (kill switch)", self._kill_menu_action, default=True
                )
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
        current = self._state  # the icon comes up on the resting pair
        mode = self._mode  # the constructor chose, never a stale guess

        def _setup(icon) -> None:
            icon.icon = _state_image(current)
            icon.title = _tooltip(current, mode)
            icon.visible = True

        self._thread = threading.Thread(
            target=self._icon.run, args=(_setup,), name=f"{self._name}-tray", daemon=True
        )
        self._thread.start()

    def open_consumer(self) -> DisposableBase:
        """Wire the icon to the bus: the displayed capture state paints the
        face and the tooltip, a router-mode switch retitles the tooltip. Both
        rows hop onto the tray's lane, so the pystray write runs on the thread
        that owns the icon handle and the dispatching thread never waits for
        the panel. The rows end with the stop request, so teardown carries no
        subscription bookkeeping."""
        return CompositeDisposable(
            events.displayed_capture_state.pipe(
                op.take_until(events.stopping),
                op.observe_on(self._lane),
            ).subscribe(on_next=self._state_on_lane),
            events.router_mode_switches.pipe(
                op.take_until(events.stopping),
                op.observe_on(self._lane),
            ).subscribe(on_next=lambda event: self._mode_on_lane(event.mode)),
        )

    def _state_on_lane(self, state: str) -> None:
        """Paint one capture state: the icon's face and its tooltip, with the
        router mode the lane last saw. The icon subscription dispatches here,
        so nothing in this step may raise: an unknown state or a refusing
        panel names itself and the icon keeps the last honest state, and a
        raise would take down the lane every other tray step runs on."""
        if state not in _STATES:
            sys.stderr.write(
                f"[tray] unknown state {state!r} (use {'|'.join(_STATES)}) — icon kept\n"
            )
            sys.stderr.flush()
            return
        if self._stopped:
            sys.stderr.write(f"[tray] state {state!r} ignored: tray stopped\n")
            sys.stderr.flush()
            return
        self._state = state
        if self.live:
            # live is True only when _probe_appindicator() built the icon.
            assert self._icon is not None
            try:
                self._icon.icon = _state_image(state)
                self._icon.title = _tooltip(state, self._mode)
            except Exception as e:
                sys.stderr.write(f"[tray] state {state!r} not drawn ({type(e).__name__}: {e})\n")
                sys.stderr.flush()
        else:
            sys.stderr.write(f"[tray] state -> {state}\n")
            sys.stderr.flush()

    def _mode_on_lane(self, name: str) -> None:
        """Retitle the tooltip with the router mode. Same lane rule and the
        same never-guess, never-raise rule as the state step: an unknown mode
        names itself and the tooltip keeps the mode it had. After stop() a
        mode change is one ignored visible line, never a resurrected icon."""
        if name not in events.ROUTER_MODES:
            sys.stderr.write(
                f"[tray] unknown router mode {name!r} (use "
                f"{'|'.join(events.ROUTER_MODES)}) — tooltip kept\n"
            )
            sys.stderr.flush()
            return
        if self._stopped:
            sys.stderr.write(f"[tray] router mode {name!r} ignored: tray stopped\n")
            sys.stderr.flush()
            return
        self._mode = name
        if self.live:
            # live is True only when _probe_appindicator() built the icon.
            assert self._icon is not None
            try:
                self._icon.title = _tooltip(self._state, name)
            except Exception as e:
                sys.stderr.write(
                    f"[tray] router mode {name!r} not drawn ({type(e).__name__}: {e})\n"
                )
                sys.stderr.flush()
        else:
            sys.stderr.write(f"[tray] router mode -> {name}\n")
            sys.stderr.flush()

    def stop(self) -> None:
        """Take the icon down on the lane. The tray's own GLib loop thread
        calls this from the kill menu, and the lane step joins that thread
        after icon.stop() — so that caller schedules and returns; every
        other caller waits. A lane that never answers must not wedge the
        daemon's exit: the wait is bounded and its timeout is silence
        (the process is on its way out; the broker drops the name)."""
        if threading.current_thread() is self._thread:
            self._lane.schedule(lambda *_args: self._stopped_on_lane())
            return
        with contextlib.suppress(TimeoutError):
            call_lane(self._lane, self._stopped_on_lane, TRAY_REPLY_TIMEOUT_S)

    def _stopped_on_lane(self) -> None:
        # Lane thread: the only writer of _stopped, so the first-stop latch
        # is the lane's own step — no lock.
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
