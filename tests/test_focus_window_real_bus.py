#!/usr/bin/env python
"""tests/test_focus_window_real_bus.py — the `switch to <name>` lane against a
REAL session bus: one private dbus-daemon, a scripted KWin stand-in
speaking the real wire types, and the lane driven through the actual
qdbus-qt6 binary via subprocess.run.

WHY this file exists (owner regression 2026-12-23): three bugs passed
"ALL GREEN" against the stub bus in test_focus_window.py because the stub
answered any argv — a missing tool prefix, a missing `--literal` (qdbus'
compact print has no `a{sv}` marker), and QStringList printed with braces
not parentheses. Those are properties of qdbus and the DBus wire, so the
guard can't be a smarter stub: it has to be the real binary and the real
daemon. This test is the coverage for that class — argv shape, --literal
output, variant-map parsing, Properties.Get printing, Run(id, settings).

Skips cleanly when a piece is absent (qdbus binary, dbus-daemon,
dbus-fast); the container and the owner's machine both run it.

Run: <venv>/bin/python -m pytest tests/test_focus_window_real_bus.py
"""

import asyncio
import contextlib
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

with contextlib.suppress(ImportError):
    import dbus_fast  # noqa: F401  (presence gate below)

HAS_DBUS_DAEMON = shutil.which("dbus-daemon") is not None
HAS_QDBUS = any(shutil.which(tool) for tool in ("qdbus-qt6", "qdbus6", "qdbus"))
HAS_DBUS_FAST = "dbus_fast" in sys.modules

pytestmark = pytest.mark.skipif(
    not (HAS_DBUS_DAEMON and HAS_QDBUS and HAS_DBUS_FAST),
    reason="real-bus lane needs dbus-daemon, a qdbus binary and dbus-fast",
)

from linux_voice_access import executors as ex  # noqa: E402

DESKTOP = "real-bus-desktop-1"
WINDOW_ID = "0_{real-bus-uuid}"

CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={path}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow user="*"/>
    <allow own="*"/>
    <allow send_destination="*"/>
    <allow send_interface="*"/>
    <allow receive_sender="*"/>
    <allow receive_interface="*"/>
  </policy>
</busconfig>
"""


class _ScriptedKWin:
    """The three KWin surfaces the focus lane calls, serving the shapes the
    2026-12-23 guest capture showed, and recording what was fired."""

    def __init__(self) -> None:
        self.match_terms: list[str] = []
        self.runs: list[str] = []
        self.error: BaseException | None = None
        self.ready = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()
        assert self.ready.wait(10.0), "the scripted KWin never came up"
        assert self.error is None, f"the scripted KWin died: {self.error!r}"

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(10.0)

    def _serve(self) -> None:
        import traceback

        try:
            asyncio.run(self._serve_async())
        except BaseException as error:
            self.error = error
            sys.stderr.write(traceback.format_exc())
            self.ready.set()

    async def _serve_async(self) -> None:
        from dbus_fast import Variant
        from dbus_fast.aio import MessageBus
        from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method

        outer = self

        def entries(term: str) -> list[tuple]:
            if term != "konsole":
                return []
            return [(WINDOW_ID, "Konsole — ~/src", "utilities-terminal", 30, 0.7, {})]

        class WindowsRunner(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.kde.krunner1")

            @method()
            def Match(self, term: "s") -> "a(sssida{sv})":  # noqa: N802, F722, F821, UP037
                # dbus_fast needs the signature strings quoted - keep them.
                outer.match_terms.append(term)
                return entries(term)

            @method()
            def Run(self, match: "s", settings: "s") -> None:  # noqa: N802, F821, UP037
                outer.runs.append(match)

        class KWin(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.kde.KWin")

            @method()
            def getWindowInfo(self, uuid: "s") -> "a{sv}":  # noqa: N802, F722, F821, UP037
                if uuid not in WINDOW_ID:
                    return {}
                return {
                    "caption": Variant("s", "Konsole — ~/src"),
                    "desktops": Variant("as", [DESKTOP]),
                    "activities": Variant("as", []),
                }

        class VirtualDesktopManager(ServiceInterface):
            def __init__(self) -> None:
                super().__init__("org.kde.KWin.VirtualDesktopManager")
                self._current = DESKTOP

            @dbus_property(access=PropertyAccess.READ)
            def current(self) -> "s":  # noqa: F821, UP037
                return self._current

        bus = await MessageBus().connect()
        bus.export("/WindowsRunner", WindowsRunner())
        bus.export("/KWin", KWin())
        bus.export("/VirtualDesktopManager", VirtualDesktopManager())
        await bus.request_name("org.kde.KWin")

        outer.ready.set()
        while not outer._stop.is_set():
            await asyncio.sleep(0.05)
        bus.disconnect()


def test_focus_raises_a_window_over_the_real_bus(monkeypatch, tmp_path):
    from linux_voice_access import grammar

    busd = tmp_path / "bus"
    tmp_path.joinpath("bus.conf").write_text(CONFIG.format(path=busd), encoding="utf-8")
    daemon = subprocess.Popen(
        ["dbus-daemon", "--config-file", str(tmp_path / "bus.conf"), "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    address = ""
    try:
        assert daemon.stdout is not None
        address = (daemon.stdout.readline() or "").strip()
        assert address.startswith("unix:"), f"dbus-daemon did not print an address: {address!r}"

        kwin = _ScriptedKWin()
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        kwin.start()

        commands = grammar.load_map(ROOT / "grammar" / "commands.toml")
        focus_row = next(
            command for command in commands.commands if command.say == "switch to" and command.action == "focus_window"
        )
        ex.set_app_aliases(commands.commands)
        ex.set_overlay(None)
        ex.set_overlay_allowed(True)
        try:
            ex.run(focus_row, None, runner=subprocess.run, finder=shutil.which, arg="konsole")
        finally:
            ex.dismiss_focus_pick("test end")
            ex.set_app_aliases([])
            kwin.stop()

        assert kwin.runs == [WINDOW_ID], "the lane must activate the one window over the real bus"
        assert kwin.match_terms[:1] == ["konsole"]
    finally:
        daemon.terminate()
        with contextlib.suppress(Exception):
            daemon.wait(5)
        if daemon.returncode is None:
            daemon.kill()
