#!/usr/bin/env python
"""Tray menu, toggle handler, kill switch, and router mode over a fake pystray.

Run: python tests/test_tray.py (headless: no session bus needed).
"""
from __future__ import annotations

import contextlib
import io
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.tray as tray_mod

from _support import check, summary  # noqa: E402


# --- the injected fake pystray ----------------------------------------------

class FakeMenuItem:
    def __init__(self, text, action=None, default=False, **kw):
        self.text = text
        self.action = action
        self.default = default


class FakeMenu:
    def __init__(self, *items, **kw):
        self.items = list(items)


class FakeIcon:
    """Records the constructor kwargs (the menu is what the tests read).
    run() executes the setup callback and returns, so Tray.start()'s thread
    finishes at once."""

    def __init__(self, name, icon=None, title=None, menu=None, **kw):
        self.name = name
        self.icon = icon
        self.title = title
        self.menu = menu
        self.visible = False
        self.stopped = False

    def run(self, setup=None, **kw):
        if setup is not None:
            setup(self)

    def stop(self):
        self.stopped = True


# tray's backend probe accepts only the appindicator backend, which pystray
# selects by module, so the fake Icon claims that module.
FakeIcon.__module__ = "pystray._appindicator"


def install_fake_pystray() -> None:
    mod = types.ModuleType("pystray")
    mod.Icon = FakeIcon
    mod.Menu = FakeMenu
    mod.MenuItem = FakeMenuItem
    sys.modules["pystray"] = mod


def install_broken_pystray() -> None:
    """None in sys.modules makes `import pystray` raise ImportError, forcing
    the fallback backend on any box."""
    sys.modules["pystray"] = None


def remove_pystray() -> None:
    sys.modules.pop("pystray", None)


def click(tray, index: int) -> None:
    """What the tray toolkit's click callback does: invoke the menu item's
    action with the Icon instance."""
    tray._icon.menu.items[index].action(tray._icon)


def capture(fn) -> str:
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        fn()
    return err.getvalue()


def test_the_tray_menu_lists_toggle_before_kill_and_keeps_kill_as_the_default_item():
    install_fake_pystray()
    try:
        tray = tray_mod.Tray("voicectl-test", lambda: None,
                             on_toggle=lambda: "armed")
        check("fake appindicator probe -> live tray", tray.live)
        items = tray._icon.menu.items
        check("menu carries BOTH items, 'Toggle voice input' BEFORE the kill",
              [i.text for i in items]
              == ["Toggle voice input", "Stop voicectl (kill switch)"])
        check("kill item stays default=True, the toggle item does not steal it",
              items[1].default is True and items[0].default is False)
    finally:
        remove_pystray()


def test_a_tray_toggle_click_runs_on_toggle_once_and_a_raising_handler_keeps_the_tray_up():
    install_fake_pystray()
    try:
        calls: list[int] = []
        tray = tray_mod.Tray("voicectl-test", lambda: None,
                             on_toggle=lambda: (calls.append(1), "armed")[1])
        out = capture(lambda: click(tray, 0))
        check("toggle click runs on_toggle exactly once", calls == [1])
        check("one '[tray] toggle: <result>' line on stderr",
              "[tray] toggle: armed" in out)
        def boom() -> str:
            calls.append(2)
            raise RuntimeError("gate exploded")

        tray2 = tray_mod.Tray("voicectl-test2", lambda: None, boom)
        out2 = capture(lambda: click(tray2, 0))
        check("raising on_toggle -> one visible raised line, no propagation",
              "[tray] toggle raised RuntimeError: gate exploded; tray kept up"
              in out2)
        check("on_toggle fired exactly once even when it raised",
              calls == [1, 2])
        check("tray kept up: not stopped, still live",
              not tray2._stopped and tray2.live)
        capture(lambda: click(tray2, 1))
        check("the kill switch still works after a raising toggle",
              tray2._stopped and tray2._icon.stopped)
    finally:
        remove_pystray()


def test_a_tray_without_on_toggle_shows_the_kill_item_only_and_the_kill_stops_the_tray():
    install_fake_pystray()
    try:
        kills: list[int] = []
        tray = tray_mod.Tray("voicectl-test3", lambda: kills.append(1))
        items = tray._icon.menu.items
        check("no on_toggle -> kill-only menu, still default",
              [i.text for i in items] == ["Stop voicectl (kill switch)"]
              and items[0].default is True)
        capture(tray._fire_kill)
        check("kill switch fires and stops the tray",
              kills == [1] and tray._stopped)
        try:
            tray_mod.Tray("voicectl-test4", lambda: None, on_toggle="nope")
            check("non-callable on_toggle -> TypeError", False)
        except TypeError:
            check("non-callable on_toggle -> TypeError", True)
    finally:
        remove_pystray()


def test_the_test_toggle_flag_exits_zero_on_the_fallback_backend_and_prints_the_not_wired_line():
    install_broken_pystray()
    try:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = tray_mod.main(["--test-toggle"])
        out = err.getvalue()
        check("fallback backend reached (state lines printed)",
              "[tray] state ->" in out)
        check("--test-toggle: rc 0, visible not-wired line, no traceback",
              rc == 0 and "TOGGLE not wired" in out and "Traceback" not in out)
    finally:
        remove_pystray()


def test_set_router_mode_retitles_the_tray_and_later_set_state_keeps_the_mode_suffix():
    install_fake_pystray()
    try:
        tray = tray_mod.Tray("voicectl-test5", lambda: None)
        check("constructor starts in the daemon's default mode",
              tray._mode == "default")
        tray.set_state("idle")
        check("idle tooltip keeps its base text AND names 'default mode'",
              "voicectl: idle — not recording" in tray._icon.title
              and "default mode" in tray._icon.title)
        tray.set_router_mode("command")
        check("set_router_mode re-titles: names 'command mode', state text kept",
              "command mode" in tray._icon.title
              and "voicectl: idle — not recording" in tray._icon.title)
        tray.set_state("rec")
        check("a later set_state keeps the mode suffix on the new state text",
              "command mode" in tray._icon.title
              and "voicectl: RECORDING — mic live" in tray._icon.title)
        try:
            tray.set_router_mode("shout")
            check("unknown router mode -> ValueError", False)
        except ValueError:
            check("unknown router mode -> ValueError", True)
    finally:
        remove_pystray()
    install_broken_pystray()
    try:
        tray = tray_mod.Tray("voicectl-test6", lambda: None)
        out = capture(lambda: tray.set_router_mode("dictation"))
        check("fallback backend prints the router-mode line",
              "[tray] router mode -> dictation" in out)
    finally:
        remove_pystray()


for test in (test_the_tray_menu_lists_toggle_before_kill_and_keeps_kill_as_the_default_item,
             test_a_tray_toggle_click_runs_on_toggle_once_and_a_raising_handler_keeps_the_tray_up,
             test_a_tray_without_on_toggle_shows_the_kill_item_only_and_the_kill_stops_the_tray,
             test_the_test_toggle_flag_exits_zero_on_the_fallback_backend_and_prints_the_not_wired_line,
             test_set_router_mode_retitles_the_tray_and_later_set_state_keeps_the_mode_suffix):
    print(f"--- {test.__name__}")
    test()

print()
summary()
