#!/usr/bin/env python
"""Tray menu, toggle handler, kill switch, and router mode over a fake pystray.

Run: python tests/test_tray.py (headless: no session bus needed).
"""

from __future__ import annotations

import contextlib
import io
import sys
import threading
import types
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linux_voice_access.tray as tray_mod
from linux_voice_access import events
from linux_voice_access.lane import call_lane
import pytest
from reactivex.disposable import BooleanDisposable


class FakeTimer:
    """The timer seam of a lane: nothing waits, and the test fires it."""

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action

    def dispose(self) -> None:
        pass

    def fire(self) -> None:
        self.action()


class FakeLane:
    """The lane seam: schedule runs the action inline, so a bus publish
    reaches the icon inside the pump's own dispatch and the test asserts
    after `events.drain()` without waiting."""

    def schedule(self, action, state=None) -> BooleanDisposable:
        action(self, state)
        return BooleanDisposable()

    def schedule_relative(self, duetime, action, state=None) -> FakeTimer:
        return FakeTimer(duetime, lambda *_args: action(self, state))


# Bus subscriptions the tests open, disposed after each one even when an
# assert fails: a leaked subscription would join the next test's bus traffic.
_open_subs: list = []


@pytest.fixture(autouse=True)
def _dispose_bus_subs():
    yield
    while _open_subs:
        _open_subs.pop().dispose()
    events.drain()


def seed_resting_bus() -> None:
    """The icon reads the capture state through the routing gate, so a test
    starts from the pair a daemon start seeds: mic at rest, gate open."""
    events.publish(events.ActivationChanged(value="off"))
    events.publish(events.MicArmStateChanged(state="idle"))
    events.drain()


def settle(tray) -> None:
    """Wait for the pump and for the tray lane behind it, so the icon holds
    what the last publish said."""
    events.drain()
    with contextlib.suppress(TimeoutError):
        call_lane(tray._lane, lambda: None, tray_mod.TRAY_REPLY_TIMEOUT_S)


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
    """Records the constructor kwargs (the menu is what the tests read) and
    the thread every face write lands on. run() executes the setup callback
    and returns, so Tray.start()'s thread finishes at once."""

    painted: ClassVar[list[tuple[str, str]]] = []

    def __init__(self, name, icon=None, title=None, menu=None, **kw):
        self.name = name
        self._icon = icon
        self._title = title
        self.menu = menu
        self.visible = False
        self.stopped = False

    @property
    def icon(self):
        return self._icon

    @icon.setter
    def icon(self, value) -> None:
        FakeIcon.painted.append(("icon", threading.current_thread().name))
        self._icon = value

    @property
    def title(self):
        return self._title

    @title.setter
    def title(self, value) -> None:
        FakeIcon.painted.append(("title", threading.current_thread().name))
        self._title = value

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
        assert [i.text for i in items] == [
            "Toggle voice input",
            "Stop linux-voice-access (kill switch)",
        ], "menu carries BOTH items, 'Toggle voice input' BEFORE the kill"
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


def test_the_icon_subscription_paints_the_state_and_the_mode_switch_keeps_its_suffix():
    install_fake_pystray()
    try:
        seed_resting_bus()
        tray = tray_mod.Tray("linux-voice-access-test5", lambda: None, scheduler=FakeLane())
        _open_subs.append(tray.open_consumer())
        assert tray._mode == "default", "constructor starts in the daemon's default mode"
        events.publish(events.MicArmStateChanged(state="idle"))
        events.drain()
        assert (
            "linux-voice-access: idle — not recording" in tray._icon.title
            and "default mode" in tray._icon.title
        ), "idle tooltip keeps its base text AND names 'default mode'"
        events.publish(events.RouterModeChanged(mode="command"))
        events.drain()
        assert (
            "command mode" in tray._icon.title
            and "linux-voice-access: idle — not recording" in tray._icon.title
        ), "a mode switch re-titles: names 'command mode', state text kept"
        events.publish(events.MicArmStateChanged(state="rec"))
        events.drain()
        assert (
            "command mode" in tray._icon.title
            and "linux-voice-access: RECORDING — mic live" in tray._icon.title
        ), "a later state keeps the mode suffix on the new state text"
        events.publish(events.ActivationChanged(value="asleep"))
        events.drain()
        assert "asleep — mic live" in tray._icon.title and "RECORDING" not in tray._icon.title, (
            "with the routing gate closed the recording claim paints asleep, not red"
        )
    finally:
        remove_pystray()


def test_an_unknown_mode_names_itself_and_the_tooltip_keeps_the_mode_it_had():
    install_fake_pystray()
    try:
        seed_resting_bus()
        tray = tray_mod.Tray("linux-voice-access-test5b", lambda: None, scheduler=FakeLane())
        _open_subs.append(tray.open_consumer())
        events.publish(events.MicArmStateChanged(state="rec"))
        events.drain()
        title = tray._icon.title
        out = capture(
            lambda: (
                events.publish(events.RouterModeChanged(mode="shout")),
                events.drain(),
            )
        )
        assert "unknown router mode 'shout'" in out, "an invented mode names itself"
        assert tray._mode == "default" and tray._icon.title == title, (
            "the tooltip keeps the mode and the text it had: never a guessed name"
        )
    finally:
        remove_pystray()


def test_the_icon_face_is_written_on_the_tray_lane_and_never_on_the_pump():
    install_fake_pystray()
    try:
        FakeIcon.painted.clear()
        seed_resting_bus()
        tray = tray_mod.Tray("linux-voice-access-test5c", lambda: None)  # its own lane
        _open_subs.append(tray.open_consumer())
        events.publish(events.MicArmStateChanged(state="rec"))
        events.publish(events.RouterModeChanged(mode="command"))
        settle(tray)
        assert FakeIcon.painted, "the subscription wrote the face"
        assert {thread for _member, thread in FakeIcon.painted} == {"linux-voice-access-tray"}, (
            f"every face write ran on the tray lane, got {FakeIcon.painted}"
        )
    finally:
        remove_pystray()


def test_the_fallback_backend_prints_every_state_and_mode_switch_it_is_handed():
    install_broken_pystray()
    try:
        seed_resting_bus()
        tray = tray_mod.Tray("linux-voice-access-test6", lambda: None, scheduler=FakeLane())
        _open_subs.append(tray.open_consumer())
        out = capture(
            lambda: (
                events.publish(events.MicArmStateChanged(state="rec")),
                events.publish(events.RouterModeChanged(mode="dictation")),
                events.drain(),
            )
        )
        assert "[tray] state -> rec" in out, "fallback backend prints the state line"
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
