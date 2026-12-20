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

import linux_voice_access.tray as tray_mod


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
        tray = tray_mod.Tray("linux-voice-access-test", lambda: None, on_toggle=lambda: "armed")
        assert tray.live, "fake appindicator probe -> live tray"
        items = tray._icon.menu.items
        assert [i.text for i in items] == ["Toggle voice input", "Stop linux-voice-access (kill switch)"], (
            "menu carries BOTH items, 'Toggle voice input' BEFORE the kill"
        )
        assert items[1].default is True and items[0].default is False, (
            "kill item stays default=True, the toggle item does not steal it"
        )
    finally:
        remove_pystray()


def test_a_tray_toggle_click_runs_on_toggle_once_and_a_raising_handler_keeps_the_tray_up():
    install_fake_pystray()
    try:
        calls: list[int] = []
        tray = tray_mod.Tray(
            "linux-voice-access-test", lambda: None, on_toggle=lambda: (calls.append(1), "armed")[1]
        )
        out = capture(lambda: click(tray, 0))
        assert calls == [1], "toggle click runs on_toggle exactly once"
        assert "[tray] toggle: armed" in out, "one '[tray] toggle: <result>' line on stderr"

        def boom() -> str:
            calls.append(2)
            raise RuntimeError("gate exploded")

        tray2 = tray_mod.Tray("linux-voice-access-test2", lambda: None, boom)
        out2 = capture(lambda: click(tray2, 0))
        assert "[tray] toggle raised RuntimeError: gate exploded; tray kept up" in out2, (
            "raising on_toggle -> one visible raised line, no propagation"
        )
        assert calls == [1, 2], "on_toggle fired exactly once even when it raised"
        assert not tray2._stopped and tray2.live, "tray kept up: not stopped, still live"
        capture(lambda: click(tray2, 1))
        assert tray2._stopped and tray2._icon.stopped, (
            "the kill switch still works after a raising toggle"
        )
    finally:
        remove_pystray()


def test_a_tray_without_on_toggle_shows_the_kill_item_only_and_the_kill_stops_the_tray():
    install_fake_pystray()
    try:
        kills: list[int] = []
        tray = tray_mod.Tray("linux-voice-access-test3", lambda: kills.append(1))
        items = tray._icon.menu.items
        assert [i.text for i in items] == ["Stop linux-voice-access (kill switch)"] and items[
            0
        ].default is True, "no on_toggle -> kill-only menu, still default"
        capture(tray._fire_kill)
        assert kills == [1] and tray._stopped, "kill switch fires and stops the tray"
        try:
            tray_mod.Tray("linux-voice-access-test4", lambda: None, on_toggle="nope")
            raise AssertionError("non-callable on_toggle -> TypeError")
        except TypeError:
            assert True, "non-callable on_toggle -> TypeError"
    finally:
        remove_pystray()


def test_the_test_toggle_flag_exits_zero_on_the_fallback_backend_and_prints_the_not_wired_line():
    install_broken_pystray()
    try:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = tray_mod.main(["--test-toggle"])
        out = err.getvalue()
        assert "[tray] state ->" in out, "fallback backend reached (state lines printed)"
        assert rc == 0 and "TOGGLE not wired" in out and "Traceback" not in out, (
            "--test-toggle: rc 0, visible not-wired line, no traceback"
        )
    finally:
        remove_pystray()


def test_set_router_mode_retitles_the_tray_and_later_set_state_keeps_the_mode_suffix():
    install_fake_pystray()
    try:
        tray = tray_mod.Tray("linux-voice-access-test5", lambda: None)
        assert tray._mode == "default", "constructor starts in the daemon's default mode"
        tray.set_state("idle")
        assert (
            "linux-voice-access: idle — not recording" in tray._icon.title
            and "default mode" in tray._icon.title
        ), "idle tooltip keeps its base text AND names 'default mode'"
        tray.set_router_mode("command")
        assert (
            "command mode" in tray._icon.title
            and "linux-voice-access: idle — not recording" in tray._icon.title
        ), "set_router_mode re-titles: names 'command mode', state text kept"
        tray.set_state("rec")
        assert (
            "command mode" in tray._icon.title
            and "linux-voice-access: RECORDING — mic live" in tray._icon.title
        ), "a later set_state keeps the mode suffix on the new state text"
        try:
            tray.set_router_mode("shout")
            raise AssertionError("unknown router mode -> ValueError")
        except ValueError:
            assert True, "unknown router mode -> ValueError"
    finally:
        remove_pystray()
    install_broken_pystray()
    try:
        tray = tray_mod.Tray("linux-voice-access-test6", lambda: None)
        out = capture(lambda: tray.set_router_mode("dictation"))
        assert "[tray] router mode -> dictation" in out, (
            "fallback backend prints the router-mode line"
        )
    finally:
        remove_pystray()


def test_state_images_are_the_megaphone_assets_in_the_right_colors():
    # The pixels ARE the claim: a swapped or wrong-colored asset makes the
    # panel lie about the mic. The height-fill floor guards the one layout
    # bug the panel punishes hardest: an icon drawn small inside a big
    # canvas, because panels scale the WHOLE pixmap to the tray height.
    for state in ("idle", "rec", "think"):
        asset = tray_mod._state_image(state)
        assert asset.height == 44, f"{state}: HiDPI asset height"
        assert asset.width >= asset.height, f"{state}: landscape megaphone"
        box = asset.getbbox()
        fill = (box[3] - box[1]) / asset.height
        assert fill >= 0.9, f"{state}: glyph fills only {fill:.0%} of the canvas"
        mid = asset.getpixel(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))
        assert mid[3] == 255, f"{state}: opaque glyph center"
        if state == "rec":
            assert mid[0] > 180 and mid[1] < 110 and mid[2] < 110, (
                f"listening must be red, got {mid[:3]}"
            )
        elif state == "think":
            assert mid[2] > 180 and mid[0] < 110, f"thinking must be blue, got {mid[:3]}"
        else:
            assert abs(mid[0] - mid[1]) < 12 and abs(mid[1] - mid[2]) < 12, (
                f"idle must be gray, got {mid[:3]}"
            )
            assert mid[0] > 120, f"idle must be visible gray, got {mid[:3]}"
