#!/usr/bin/env python
"""tests/test_confirm.py —: the destructive-action confirmation lane.

Run:  <venv>/bin/python tests/test_confirm.py   (plain script, no framework)

What is proven here is the safety contract of the lane, headless and with no
desktop to click:

  A. the tier ladder (atspi.name_tier): which element names arm, which are
     refused outright by the never-permit catalog, and where the boundary
     between the two sits (catalog first, word-bounded, config extras arm);
  B. `[exec] confirm` / `confirm_timeout_s` validation (startup failures, not
     silent defaults), and the flag's meaning: off fires tier 2 directly;
  C. the gate itself (`confirm.ConfirmGate`): the panel it shows, the two
     accepted spoken forms, YES/NO inert outside an armed window, the one-shot
     nonce under a burst, timer expiry, a surface that dies, cancellation by
     another utterance, and the stored-action revalidation that refuses to fire
     a substitute;
  D. the route inside `daemon.make_deliver`: the gate is consulted BEFORE the
     router, a `confirm = true` map entry and a blocklisted atspi name arm
     instead of firing, the paste gate's UNKNOWN verdict asks while a definite
     verdict refuses, the catalog refuses even with the flag off, and the
     shipped map's own destructive rows (`close window` `quit` and
     `close tab` get the same treatment on the audited bytes;
  E. the debug-capture line (a real DebugLog write, the counts-only event).

Privacy is checked, not assumed: the shown strings never appear in a log line
or a debug event, and a paste arm carries a character COUNT, never content.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon
from linux_voice_access import executors
from linux_voice_access import atspi, confirm, events, focusgate
from linux_voice_access.debuglog import DebugLog
from linux_voice_access.grammar import load_map
from linux_voice_access.overlay_helper import OverlayHelper
from reactivex.disposable import BooleanDisposable
from reactivex.scheduler.scheduler import Scheduler


def raises(exc, call, *args, **kwargs) -> bool:
    try:
        call(*args, **kwargs)
    except exc:
        return True
    except Exception:
        return False
    return False


# --- seams ------------------------------------------------------------------
class FakeTimer:
    """The timer seam: no thread, and the test decides when the window
    closes. A lane schedules its timer pending, so started is set at
    creation."""

    created: ClassVar[list[FakeTimer]] = []

    def __init__(self, interval, action) -> None:
        self.interval = interval
        self.action = action
        self.cancelled = False
        self.started = True
        FakeTimer.created.append(self)

    def dispose(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        if not self.cancelled:
            self.action()


class FakeLane(Scheduler):
    """The timer lane seam: schedule_relative hands back the FakeTimer the
    test fires or the gate disposes. The Scheduler base carries the time
    conversions reactivex' timer observable asks a scheduler for."""

    @property
    def now(self) -> datetime:
        return datetime.now(UTC)

    def schedule(self, action, state=None) -> BooleanDisposable:
        action(self, state)
        return BooleanDisposable()

    def schedule_relative(self, duetime, action, state=None) -> FakeTimer:
        return FakeTimer(duetime, lambda *_args: action(self, state))

    def schedule_absolute(self, duetime, action, state=None) -> FakeTimer:
        delay = max(0.0, (duetime - self.now).total_seconds())
        return self.schedule_relative(delay, action, state)


class Surface:
    """The overlay helper seam: records the panels it was shown, answers
    draw/clear, and can be made dead or refusing."""

    def __init__(self, *, alive=True, draws=True) -> None:
        self.shown: list[dict] = []
        self.cleared = 0
        self.alive_flag = alive
        self.draws = draws

    def show(self, panel) -> bool:
        if self.draws:
            # Drawing is what brings the surface up: the production `show`
            # callable is `helper.start() and helper.confirm(panel)`, so a
            # surface that was never started is still armable.
            self.alive_flag = True
            self.shown.append(panel)
        return self.draws

    def hide(self) -> bool:
        self.cleared += 1
        return True

    def alive(self) -> bool:
        return self.alive_flag


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def gate(
    *,
    timeout_s: float = 10.0,
    surface: Surface | None = None,
    alive=None,
    events: list | None = None,
    clock: Clock | None = None,
):
    """One gate on the seams above; (gate, surface, clock, timers)."""
    FakeTimer.created = []
    surface = surface or Surface()
    clock = clock or Clock()
    g = confirm.ConfirmGate(
        show=surface.show,
        hide=surface.hide,
        timeout_s=timeout_s,
        alive=alive or surface.alive,
        log=lambda m: LOGS.append(m),
        event=(events.append if isinstance(events, list) else events),
        clock=clock,
        timer_lane=FakeLane(),
    )
    return g, surface, clock


LOGS: list[str] = []


def logs_of(*verbs: str) -> list[str]:
    return [
        line
        for line in LOGS
        if any(f"linux_voice_access.confirm: {verb}" in line for verb in verbs)
    ]


def reset_logs() -> None:
    LOGS.clear()


def arm_click(
    g: confirm.ConfirmGate,
    *,
    label="close",
    name="Close",
    role="push button",
    fire=None,
    revalidate=None,
    app="org.kde.dolphin",
):
    """One armed destructive click, the way deliver arms it."""
    calls: list[int] = []
    g.arm(
        label=label,
        kind="click",
        app=app,
        log_line=f"{name!r} ({role})",
        action=f"Click {name!r} ({role})",
        target=app,
        fire=fire or (lambda: calls.append(1)),
        revalidate=revalidate,
    )
    return calls


# --- A. the tier ladder ------------------------------------------------------
def test_the_tier_ladder_arms_blocklisted_names_keeps_catalog_words_never_permitted_and_leaves_ordinary_names_safe():
    danger = atspi.build_dangerous_blocklist()
    for name, word in (
        ("Close", "close"),
        ("Delete", "delete"),
        ("Remove", "remove"),
        ("Trash", "trash"),
        ("Quit", "quit"),
        ("Kill process", "kill"),
        ("Clear", "clear"),
        ("Discard", "discard"),
        ("Revert", "revert"),
        ("Cancel", "cancel"),
        ("Close window", "close"),
    ):
        tier, hit = atspi.name_tier(name, danger)
        assert tier == atspi.TIER_ARM and hit.lower() == word, f"tier=arm for {name!r}"
    for name, word in (
        ("Empty Trash", "empty trash"),
        ("Format…", "format"),
        ("Format Disk", "format"),
        ("Shutdown", "shutdown"),
        ("Restart", "restart"),
        ("Reboot", "reboot"),
        ("Log Out", "log out"),
        ("Log out of session", "log out"),
        ("Logoff", "logoff"),
        ("Erase", "erase"),
        ("Force Quit", "force"),
    ):
        tier, hit = atspi.name_tier(name, danger)
        assert tier == atspi.TIER_NEVER and hit.lower() == word, (
            f"tier=never for {name!r} (catalog wins over the blocklist)"
        )
    for name in ("Save", "New Tab", "OK", "", "Print", "Home"):
        assert atspi.name_tier(name, danger) == (atspi.TIER_SAFE, ""), f"tier=safe for {name!r}"
    # the boundary is word-bounded: a name that only CONTAINS a block word is
    # ordinary (and "closed" is not "close").
    for name in (
        "Closed captions",
        "Enclose",
        "Cleared recently",
        "Browse",
        "Discarded drafts folder",
    ):  # 'discarded' is not 'discard'
        tier, _ = atspi.name_tier(name, danger)
        assert tier == atspi.TIER_SAFE, f"word boundary keeps {name!r} safe"
    # catalog first: these match BOTH lists, and the catalog decides
    for name in ("Empty Trash", "Force Quit", "Format and restart"):
        assert atspi.build_dangerous_blocklist().search(name)
        assert atspi.name_tier(name, danger)[0] == atspi.TIER_NEVER, (
            f"{name!r} is in both lists and stays never-permit"
        )
    answer_without_blocklist = atspi.name_tier("Close", None)
    assert answer_without_blocklist == (atspi.TIER_SAFE, ""), (
        "no blocklist at all answers safe (nothing to claim)"
    )


def test_hub_tier_uses_config():
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / "linux-voice-access.toml"
        cfg.write_text('[atspi]\nextra_destructive = ["nuke", "wipe disk"]\n', encoding="utf-8")
        hub = atspi.AtspiHub(object(), config_path=cfg)
        assert (
            tuple(x.lower() for x in hub.name_tier("Nuke everything")) == (atspi.TIER_ARM, "nuke")
            and hub.name_tier("Wipe disk 1")[0] == atspi.TIER_ARM
        ), "[atspi].extra_destructive words arm with the matched word"
        assert hub.name_tier("nuke")[0] == atspi.TIER_ARM, (
            "config words never enter the catalog — an extra word still arms"
        )
        assert tuple(x.lower() for x in hub.name_tier("Format")) == (atspi.TIER_NEVER, "format"), (
            "a built-in catalog word keeps the hub refusing"
        )


def test_dangerous_guard_still_applies_to_actions():
    """The ACTION-name half of the guard is unchanged by: a node whose
    only actions are destructive still raises, and the confirmed re-fire does
    not bypass that half."""
    node = atspi.UINode("Weird thing", "push button", ("Delete",), "menu", object())

    class ActionOnly:
        def name(self, n):
            return node.name

        def role(self, n):
            return node.role

        def do_action(self, n, idx):
            raise AssertionError("must not fire")

        def states(self, n):
            return frozenset()

    hub = atspi.AtspiHub(ActionOnly())
    assert raises(atspi.DestructiveActionError, hub.activate, node, bypass_name_guard=True), (
        "an action-name refusal survives the confirmation lane"
    )
    assert hub.node_state(node) == ("Weird thing", "push button"), (
        "node_state answers the live name/role of a stored handle"
    )
    dead = atspi.UINode("Gone", "push button", ("Press",), "menu", None)
    assert hub.node_state(dead) is None, "a synthetic node has no live state (never a guess)"


# --- B. config --------------------------------------------------------------
def test_the_confirm_config_defaults_to_on_and_fails_at_startup_on_illegal_values():
    def read(text: str | None):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "linux-voice-access.toml"
            # single search-order semantics: an explicit-but-missing
            # file raises (test_config_single_source.py); the built-in
            # defaults are proven on an empty config.
            path.write_text(text if text is not None else "", encoding="utf-8")
            return daemon.exec_confirm(path)

    assert read(None) == (True, 10.0), "empty config: on, 10 s"
    assert read("[debug]\nenabled = true\n") == (True, 10.0), "[exec] absent: on, 10 s"
    assert read('[exec]\nconfirm = "off"\n')[0] is False, 'confirm = "off" → off'
    assert read('[exec]\nconfirm = " ON "\n')[0] is True, 'confirm = " ON " is case/space tolerant'
    for bad in ('confirm = "yes"', 'confirm = "ask"', "confirm = 1"):
        assert raises(ValueError, read, f"[exec]\n{bad}\n"), f"{bad} fails at startup"
    assert read("[exec]\nconfirm_timeout_s = 3\n") == (True, 3.0), "confirm_timeout_s reads"
    assert read("[exec]\nconfirm_timeout_s = 0\n") == (True, 1.0), (
        "a 0 window is floored to 1 s (nobody can answer a 0 s window)"
    )
    for bad in ('confirm_timeout_s = "ten"', "confirm_timeout_s = true", "confirm_timeout_s = [5]"):
        assert raises(ValueError, read, f"[exec]\n{bad}\n"), f"{bad} fails at startup"


# --- C. the gate ------------------------------------------------------------
def test_arming_draws_one_panel_naming_the_action_target_countdown_and_gestures():
    reset_logs()
    g, surface, _clock = gate()
    calls = arm_click(g)
    assert len(surface.shown) == 1 and calls == [], (
        "arming draws exactly one panel and fires nothing"
    )
    p = surface.shown[0]
    assert (
        p["title"] == "Confirm"
        and p["action"] == "Click 'Close' (push button)"
        and p["target"] == "org.kde.dolphin"
        and p["seconds"] == 10
    ), "the panel names the action, the target, the countdown"
    assert p["gesture"] == 'say YES  or  "confirm close"' and p["cancel"] == "say NO to cancel", (
        "the panel shows BOTH confirmation gestures"
    )
    armed = logs_of("ARMED")
    assert (
        len(armed) == 1
        and "ARMED" in armed[0]
        and "YES" in armed[0]
        and "confirm close" in armed[0]
        and "10s" in armed[0]
    ), "the arm line names the gesture pair and the window"
    assert g.active and g.remaining_s() == 10.0, (
        "an arm is active and its window is the configured one"
    )


def test_yes_and_the_shown_phrase_each_fire_the_stored_action_exactly_once():
    for word, spoken in (
        ("yes", "yes"),
        ("phrase", "confirm close"),
        ("case", "YES"),
        ("punctuation", "Yes!"),
        ("spaces", "  confirm   CLOSE  "),
    ):
        reset_logs()
        g, surface, _clock = gate()
        calls = arm_click(g)
        out = g.handle_utterance(spoken)
        assert out == confirm.FIRE and calls == [1] and surface.cleared == 1, (
            f"{word}: {spoken!r} fires the stored action once"
        )
    # A click arm labels the action with the blocklist word AS THE ELEMENT
    # SPELLS it (konsole's `Close Window` arms the label 'Close', measured
    # , while the answer arrives as transcribed text: the
    # shown phrase must be compared through normalize() too, or the panel
    # shows a phrase nobody can answer.
    reset_logs()
    g, surface, _clock = gate()
    calls = arm_click(g, label="Close")
    out = g.handle_utterance("confirm close")
    assert out == confirm.FIRE and calls == [1] and surface.cleared == 1, (
        "shown-phrase: a capitalised element word stays answerable"
    )


def test_no_cancels_an_arm_and_any_other_utterance_clears_it_and_is_then_routed_normally():
    reset_logs()
    g, surface, _clock = gate()
    calls = arm_click(g)
    out = g.handle_utterance("no")
    assert (
        out == confirm.CANCEL
        and calls == []
        and not g.active
        and surface.cleared == 1
        and logs_of("CANCELLED")
    ), "no clears the arm, fires nothing and consumes the word"
    reset_logs()
    g, surface, _clock = gate()
    calls = arm_click(g)
    out = g.handle_utterance("show numbers")
    assert out == confirm.CLEARED and calls == [] and not g.active and logs_of("CANCELLED"), (
        "any other utterance clears the arm and is then routed normally"
    )
    reset_logs()
    g, surface, _clock = gate()
    g.handle_utterance("yes")
    assert g.handle_utterance("yes") is None and surface.shown == [], (
        "unarmed, YES resolves to NOTHING (the gate answers None)"
    )
    assert g.handle_utterance("no") is None, "unarmed, NO resolves to NOTHING"
    assert g.handle_utterance("confirm close") is None, (
        "unarmed, the shown phrase resolves to NOTHING"
    )


def test_a_burst_of_confirmation_words_spends_the_nonce_and_fires_exactly_once():
    reset_logs()
    g, surface, _clock = gate()
    calls = arm_click(g)
    first = g.handle_utterance("yes")
    second = g.handle_utterance("yes")
    third = g.handle_utterance("confirm close")
    assert first == confirm.FIRE and second is None and third is None and calls == [1], (
        "a YES burst spends the nonce once: one fire, then nothing"
    )
    assert len(surface.shown) == 1, "the burst never re-shows the panel"


def test_an_unanswered_confirmation_window_expires_and_a_late_yes_never_fires():
    reset_logs()
    g, surface, _clock = gate(timeout_s=10.0)
    calls = arm_click(g)
    timer = FakeTimer.created[-1]
    assert timer.started and timer.interval == 10.0, (
        "arming starts one timeout source for the window"
    )
    timer.fire()
    assert not g.active and calls == [] and surface.cleared == 1, (
        "the timeout closing the window clears the arm and hides the panel"
    )
    assert logs_of("EXPIRED") and "10s" in logs_of("EXPIRED")[0], (
        "an unanswered window logs EXPIRED with the timeout"
    )
    timer.fire()
    assert len(logs_of("EXPIRED")) == 1, "the timeout answers once: expiry fires exactly once"
    assert g.handle_utterance("yes") is None, "after expiry YES is just a word again"
    reset_logs()
    g, surface, _clock = gate(timeout_s=10.0)
    calls = arm_click(g)
    timer = FakeTimer.created[-1]
    assert g.handle_utterance("no") == confirm.CANCEL and timer.cancelled, (
        "a cancel before the expiry cancels the single timeout source"
    )
    timer.fire()
    assert logs_of("EXPIRED") == [] and calls == [] and surface.cleared == 1, (
        "the cancelled source fires nothing and no expiry ever names the arm"
    )


def test_rearming_replaces_the_pending_arm_so_only_the_newest_action_can_fire():
    reset_logs()
    g, _surface, _clock = gate()
    first_calls = arm_click(g, name="Close")
    old_timer = FakeTimer.created[-1]
    second_calls = arm_click(g, label="quit", name="Quit")
    new_timer = FakeTimer.created[-1]
    assert g.active and old_timer.cancelled and not new_timer.cancelled, (
        "re-arming replaces the arm and starts its own timer"
    )
    out = g.handle_utterance("yes")
    assert out == confirm.FIRE and second_calls == [1] and first_calls == [], (
        "the confirmation fires the NEWEST arm only"
    )
    old_timer.fire()
    new_timer.fire()
    assert logs_of("EXPIRED") == [], "a late timer of a replaced arm does nothing"


def test_a_surface_that_cannot_be_brought_up_or_dies_mid_window_never_fires_the_action():
    reset_logs()
    # The VM's own shape: nobody has started the helper
    # yet, so `alive()` says False, and the first arm must still come up —
    # the show callable is what starts the process.
    lazy = Surface(alive=False)
    g, _s, _clock = gate(surface=lazy)
    calls = arm_click(g)
    assert g.active and lazy.shown != [] and not logs_of("NOT ARMED"), (
        "a not-yet-started surface is started by the arm, not refused"
    )
    reset_logs()
    g, _s, _clock = gate(surface=Surface(draws=False, alive=False))
    calls = arm_click(g)
    assert calls == [] and not g.active and logs_of("NOT ARMED"), (
        "a surface that cannot be brought up arms NOTHING"
    )
    reset_logs()
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    calls = arm_click(g)
    surface.alive_flag = False  # the helper died mid-window
    out = g.handle_utterance("yes")
    assert out == confirm.FIRE and calls == [] and logs_of("EXPIRED"), (
        "a surface that died mid-window fails closed: nothing fires"
    )
    reset_logs()
    refusing = Surface(draws=False)
    g, _s, _clock = gate(surface=refusing)
    calls = arm_click(g)
    assert calls == [] and not g.active and logs_of("NOT ARMED"), (
        "a surface that refuses to draw arms nothing (fail closed)"
    )


# --- the shipped panel path: arm -> DisplayOp -> pipe -> DrawResult ---------


class _AnsweringStdout:
    """One canned answer line; no fileno, so the client takes its
    instant-readline path."""

    def __init__(self, answer: str) -> None:
        self._lines = [answer]

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class _SilentStdout:
    """A real fd nobody writes: the client's select() waits its full
    timeout and calls it dead — the hung-helper shape."""

    def __init__(self) -> None:
        read_fd, self._keep_write = os.pipe()
        self._file = os.fdopen(read_fd, encoding="utf-8")

    def fileno(self) -> int:
        return self._file.fileno()

    def readline(self) -> str:
        return ""


class _PipeProc:
    """A fake overlay child for the display pipe: records the JSON lines
    it is sent and answers per the mode — ok, refusal, or silence."""

    def __init__(self, mode: str) -> None:
        self.lines: list[str] = []
        self.stdin = _PipeStdin(self)
        if mode == "silent":
            self.stdout = _SilentStdout()
        else:
            answer = '{"ok":false,"error":"no surface"}\n' if mode == "refuse" else '{"ok":true}\n'
            self.stdout = _AnsweringStdout(answer)

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class _PipeStdin:
    def __init__(self, owner: _PipeProc) -> None:
        self.owner = owner

    def write(self, chunk: str) -> None:
        for line in chunk.splitlines():
            if line.strip():
                self.owner.lines.append(line.strip())

    def flush(self) -> None:
        pass


def _pipe_gate(mode: str):
    """A ConfirmGate whose show/hide ride the real display pipe over a
    fake helper, exactly the daemon's wiring."""
    procs: list[_PipeProc] = []

    def popener(argv, **kwargs):
        proc = _PipeProc(mode)
        procs.append(proc)
        return proc

    helper = OverlayHelper(python="py", script="s.py", popener=popener, timeout=0.3)
    executors.set_overlay(helper)
    gate = confirm.ConfirmGate(
        show=lambda panel: executors.overlay_draw(events.OverlayOp.SHOW_CONFIRM, panel).accepted,
        hide=lambda: executors.overlay_draw(events.OverlayOp.HIDE_CONFIRM).accepted,
        timeout_s=10.0,
        alive=helper.alive,
        log=lambda msg: LOGS.append(msg),
        event=lambda *_args: None,
        clock=Clock(),
        timer_lane=FakeLane(),
    )
    return gate, procs


def test_the_display_pipe_arms_the_panel_only_on_its_own_draw_result():
    """The arm publishes a DisplayOp, one subscriber feeds the helper's
    stdin, and the gate follows the DrawResult keyed to that request:
    an ok answer arms and the line on stdin is the byte-compatible helper
    protocol; a refusal and a helper that stops answering are NOT_ARMED,
    same fail-closed rule as a refused stdin ack."""
    try:
        reset_logs()
        gate, procs = _pipe_gate("ok")
        calls = arm_click(gate)
        assert gate.active and calls == [], "the accepted DrawResult arms"
        sent = json.loads(procs[0].lines[0])
        assert sent["op"] == "confirm" and set(sent["panel"]) == {
            "title",
            "action",
            "target",
            "gesture",
            "cancel",
            "seconds",
        }, "the stdin line is the helper protocol's confirm request, unchanged"
        assert not logs_of("NOT ARMED")

        reset_logs()
        gate, _procs = _pipe_gate("refuse")
        calls = arm_click(gate)
        assert calls == [] and not gate.active and logs_of("NOT ARMED"), (
            "an accepted:false DrawResult is NOT ARMED (fail closed)"
        )

        reset_logs()
        gate, _procs = _pipe_gate("silent")
        calls = arm_click(gate)
        assert calls == [] and not gate.active and logs_of("NOT ARMED"), (
            "no DrawResult inside the helper's timeout is NOT ARMED too"
        )
    finally:
        executors.set_overlay(None)


def test_an_element_that_vanished_or_changed_identity_never_fires_a_substitute():
    reset_logs()
    g, _s, _clock = gate()
    calls = arm_click(g, revalidate=lambda: None)
    assert g.handle_utterance("yes") == confirm.FIRE and calls == [1], "a revalidated element fires"
    reset_logs()
    g, _s, _clock = gate()
    calls = arm_click(g, revalidate=lambda: "the element shown is gone")
    out = g.handle_utterance("yes")
    assert (
        out == confirm.FIRE
        and calls == []
        and logs_of("EXPIRED")
        and "substitute" in logs_of("EXPIRED")[0]
    ), "a gone element expires the arm and fires NOTHING"
    reset_logs()
    g, _s, _clock = gate()
    calls = arm_click(g, revalidate=lambda: "it is now 'Delete' (menu item)")
    out = g.handle_utterance("confirm close")
    assert out == confirm.FIRE and calls == [] and logs_of("EXPIRED"), (
        "a renamed or re-roled element never fires either"
    )


def test_a_stored_action_that_raises_is_reported_in_the_log_not_swallowed():
    reset_logs()

    def boom():
        raise RuntimeError("element defunct")

    g, _s, _clock = gate()
    g.arm(
        label="close",
        kind="click",
        log_line="'Close' (push button)",
        action="Click 'Close'",
        target="app",
        fire=boom,
    )
    out = g.handle_utterance("yes")
    assert out == confirm.FIRE and logs_of("FIRE") and "defunct" in logs_of("FIRE")[0], (
        "a stored action that raises is reported, not swallowed"
    )


def test_events_are_counts_only():
    events: list[tuple] = []
    reset_logs()
    g, _s, _clock = gate(events=lambda *a: events.append(a))
    text = "the private thing the speaker said"
    g.arm(
        label="paste",
        kind="paste",
        app="org.kde.konsole",
        chars=len(text),
        log_line=f"paste {len(text)} chars into org.kde.konsole (caret unknown)",
        action="Paste 39 characters",
        target="org.kde.konsole — no focus event yet",
        fire=lambda: None,
    )
    g.handle_utterance("yes")
    outcomes = [e[0] for e in events]
    assert outcomes == ["ARMED", "FIRED"], "the lane writes one event per transition"
    kinds = [(e[1].kind, e[1].label, e[1].chars) for e in events]
    assert kinds == [("paste", "paste", len(text))] * 2, "events carry kind/label/counts"
    assert all("private" not in line for line in LOGS) and all(
        "private" not in json.dumps([str(e) for e in events]) for _ in [0]
    ), "no log line and no event carries the shown text or the transcript"


# --- D. the route through deliver ------------------------------------------
class StubGate:
    """A FocusGate seam for the paste lane: answers (ok, reason)."""

    def __init__(self, ok=False, reason=focusgate.REASON_NO_EVENT) -> None:
        self.ok = ok
        self.reason = reason
        self.asks: list[str | None] = []

    def paste_allowed(self, app=None):
        self.asks.append(app)
        return self.ok, self.reason


class StubLock:
    """A LockGate seam: always locked, one reason."""

    def is_locked(self):
        return True


def map_with(*entries) -> Path:
    """Write a reviewed map + its audit file and load it (the audit chain has
    to stay real: load_map refuses bytes it cannot match)."""
    d = Path(tempfile.mkdtemp())
    body = "version = 1\n"
    for entry in entries:
        body += "\n[[command]]\n" + entry
    path = d / "commands.toml"
    path.write_text(body, encoding="utf-8")
    import hashlib

    (d / "SHA256SUMS").write_text(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  commands.toml\n", encoding="utf-8"
    )
    return load_map(path)


def deliver_case(*, cmap=None, gate_obj=None, paste_gate=None, lock_gate=None, keyboard=None):
    """One make_deliver with the seams a desktop would provide."""
    return daemon.make_deliver(
        cmap or map_with(),
        750,
        "ctrl+v",
        {},
        keyboard=keyboard,
        paste_gate=paste_gate,
        confirm_gate=gate_obj,
        lock_gate=lock_gate,
    )


@contextlib.contextmanager
def patched(**attrs):
    """Set module attributes (executors.run, daemon.paste_text, ...) and put
    the originals back."""
    saved = {}
    for name, value in attrs.items():
        module, attr = name.rsplit(".", 1)
        obj = sys.modules[module] if module in sys.modules else eval(module)
        saved[(obj, attr)] = getattr(obj, attr)
        setattr(obj, attr, value)
    try:
        yield
    finally:
        for (obj, attr), value in saved.items():
            setattr(obj, attr, value)


def test_a_confirm_true_command_row_arms_the_lane_and_yes_runs_the_stored_row():
    cmap = map_with(
        'say = "close window"\naction = "keys"\ntarget = "ctrl+w"\nconfirm = true\n',
        'say = "yes"\naction = "kde"\ntarget = "kwin/Overview"\n',
        'say = "page down"\naction = "keys"\ntarget = "Next"\n',
    )
    run_calls = []
    pasted = []

    def fake_run(cmd, app, **kwargs):
        run_calls.append((cmd.say, app, kwargs.get("arg")))

    def fake_paste(text, **kwargs):
        pasted.append(text)

    executors.set_confirm_enabled(True)
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    deliver = deliver_case(cmap=cmap, gate_obj=g)
    err = io.StringIO()

    def say(*phrases):
        with (
            patched(
                **{
                    "linux_voice_access.executors.run": fake_run,
                    "linux_voice_access.daemon.paste_text": fake_paste,
                }
            ),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                deliver(phrase)

    say("close window")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["gesture"] == 'say YES  or  "confirm close window"'
    ), "a confirm=true entry never fires on the first utterance"
    say("yes")
    assert run_calls == [("close window", None, None)], (
        "the confirmation runs the STORED command row, same app and arg"
    )
    run_calls.clear()
    say("close window", "confirm close window")
    assert run_calls == [("close window", None, None)], (
        "the shown phrase is the longer accepted form"
    )
    run_calls.clear()
    say("close window", "page down")
    assert run_calls == [("page down", None, None)] and not g.active and pasted == [], (
        "another utterance clears the arm and is then routed as usual"
    )
    run_calls.clear()
    no_gate = deliver_case(cmap=cmap, gate_obj=None)

    def say_off(*phrases):
        with (
            patched(
                **{
                    "linux_voice_access.executors.run": fake_run,
                    "linux_voice_access.daemon.paste_text": fake_paste,
                }
            ),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                no_gate(phrase)

    say_off("close window")
    assert run_calls == [("close window", None, None)], (
        "[exec] confirm = off (no gate): the flagged entry fires directly"
    )
    # Precedence: the gate is consulted BEFORE the router, so an armed "yes"
    # is a confirmation even when the map also owns the word. With no arm it
    # is an ordinary command — the vocabulary resolves to nothing else.
    run_calls.clear()
    g2, _s2, _c2 = gate()
    armed_deliver = deliver_case(cmap=cmap, gate_obj=g2)

    def say_armed(*phrases):
        with (
            patched(
                **{
                    "linux_voice_access.executors.run": fake_run,
                    "linux_voice_access.daemon.paste_text": fake_paste,
                }
            ),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                armed_deliver(phrase)

    say_armed("close window", "yes")
    assert run_calls == [("close window", None, None)], (
        "while armed, the map's own 'yes' phrase loses to the gate"
    )
    run_calls.clear()
    say_armed("yes")
    assert run_calls == [("yes", None, None)], (
        "outside an arm the same words reach the router unchanged"
    )


def test_the_shipped_close_window_row_arms_until_yes_and_fires_directly_with_the_lane_off():
    # the shipped map's `close window` row through the same route the
    # synthetic one above gets — but on the audited shipped bytes, so the pin
    # is the real row (kde / kwin/Window Close, guest-on
    # both stacks) and not a stand-in. Lane on: first utterance arms, the
    # confirmation runs the stored row, `no` leaves nothing executed; lane
    # off (no gate): the row fires on first contact.
    shipped = Path(__file__).resolve().parents[1] / "grammar" / "commands.toml"
    with contextlib.redirect_stderr(io.StringIO()):
        cmap = load_map(shipped)
    run_calls = []

    def fake_run(cmd, app, **kwargs):
        run_calls.append((cmd.say, cmd.action, cmd.target, app))

    executors.set_confirm_enabled(True)
    reset_logs()
    surface = Surface()
    g, _s, _c = gate(surface=surface)
    deliver = deliver_case(cmap=cmap, gate_obj=g)
    err = io.StringIO()

    def say(*phrases, dl=None):
        with (
            patched(**{"linux_voice_access.executors.run": fake_run}),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                (dl or deliver)(phrase)

    say("close window")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["action"] == "Run 'close window'"
        and surface.shown[0]["gesture"] == 'say YES  or  "confirm close window"'
    ), "shipped close window arms the lane and runs nothing"
    assert any(
        "ARMED command 'close window' -> kde kwin/Window Close" in line for line in logs_of("ARMED")
    ), "the ARMED line names the row and the exact close target"
    say("yes")
    assert run_calls == [("close window", "kde", "kwin/Window Close", None)], (
        "the confirmation runs the shipped kde close row"
    )
    assert any(
        "FIRED command 'close window' -> kde kwin/Window Close" in line for line in logs_of("FIRED")
    ), "the FIRED line repeats the same action identity"
    run_calls.clear()
    surface.shown.clear()
    say("close the window")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["action"] == "Run 'close window'"
    ), "the shipped alias arms the same row"
    say("no")
    assert run_calls == [] and not g.active, "no leaves the window alone (nothing ran, arm gone)"
    run_calls.clear()
    say("close this window")
    assert run_calls == [] and g.active, "the second alias arms too"

    def clear_it() -> str:
        with (
            patched(**{"linux_voice_access.executors.run": fake_run}),
            contextlib.redirect_stderr(err),
        ):
            return g.handle_utterance("anything else entirely")

    cleared = clear_it()
    assert cleared == confirm.CLEARED and run_calls == [] and not g.active, (
        "another utterance clears the armed close row, nothing fires"
    )
    no_gate = deliver_case(cmap=cmap, gate_obj=None)
    say("close window", dl=no_gate)
    assert run_calls == [("close window", "kde", "kwin/Window Close", None)], (
        "[exec] confirm = off (no gate): the shipped row fires directly"
    )


def test_the_shipped_close_tab_row_arms_with_the_app_resolved_chord_and_fires_directly_with_the_lane_off():
    # the shipped map's `close tab` row through the same route as
    # the synthetic case above, on the audited shipped bytes. The focused
    # app seam says konsole, so the ARMED line must carry the row's
    # RESOLVED chord (konsole's measured Ctrl+Shift+W, not the browser
    # default Ctrl+w — the resolver pin in test_grammar proves the map
    # side, this proves the route arms with the resolved identity), the
    # stored run gets the entry plus the app class, and no gate means the
    # row fires on first contact.
    shipped = Path(__file__).resolve().parents[1] / "grammar" / "commands.toml"
    with contextlib.redirect_stderr(io.StringIO()):
        cmap = load_map(shipped)
    run_calls = []

    def fake_run(cmd, app, **kwargs):
        run_calls.append((cmd.say, cmd.action, cmd.target, app))

    executors.set_confirm_enabled(True)
    reset_logs()
    surface = Surface()
    g, _s, _c = gate(surface=surface)
    deliver = deliver_case(cmap=cmap, gate_obj=g)
    err = io.StringIO()
    seams = {
        "linux_voice_access.executors.run": fake_run,
        "linux_voice_access.daemon.focused_window_class": lambda: "konsole",
    }

    def say(*phrases, dl=None):
        with patched(**seams), contextlib.redirect_stderr(err):
            for phrase in phrases:
                (dl or deliver)(phrase)

    say("close tab")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["action"] == "Run 'close tab'"
        and surface.shown[0]["gesture"] == 'say YES  or  "confirm close tab"'
    ), "shipped close tab arms the lane and runs nothing"
    assert any(
        "ARMED command 'close tab' -> keys Ctrl+Shift+w" in line for line in logs_of("ARMED")
    ), "the ARMED line names the row and the konsole-resolved chord"
    say("yes")
    assert run_calls == [("close tab", "keys", "Ctrl+w", "konsole")], (
        "the confirmation runs the shipped keys row against konsole"
    )
    assert any(
        "FIRED command 'close tab' -> keys Ctrl+Shift+w" in line for line in logs_of("FIRED")
    ), "the FIRED line repeats the resolved action identity"
    run_calls.clear()
    surface.shown.clear()
    say("close the tab")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["action"] == "Run 'close tab'"
    ), "the shipped alias arms the same row"
    say("no")
    assert run_calls == [] and not g.active, "no leaves the tabs alone (nothing ran, arm gone)"
    no_gate = deliver_case(cmap=cmap, gate_obj=None)
    say("close tab", dl=no_gate)
    assert run_calls == [("close tab", "keys", "Ctrl+w", "konsole")], (
        "[exec] confirm = off (no gate): the shipped row fires directly"
    )


def test_the_shipped_quit_row_arms_as_a_command_while_the_blocklist_still_claims_its_words_as_names():
    # the shipped `quit` row on the audited bytes. Two shadow
    # facts ride this route check: the route arms it as a COMMAND row (the
    # ARMED line carries the command identity, never an element name —
    # the click lane's dangerous-word list cannot swallow a whole-
    # utterance map phrase), and that same list still claims the new
    # phrases' words as ELEMENT NAMES, so `click quit` keeps arming the
    # click tier exactly as before the map rows existed.
    shipped = Path(__file__).resolve().parents[1] / "grammar" / "commands.toml"
    with contextlib.redirect_stderr(io.StringIO()):
        cmap = load_map(shipped)
    run_calls = []

    def fake_run(cmd, app, **kwargs):
        run_calls.append((cmd.say, cmd.action, cmd.target, app))

    executors.set_confirm_enabled(True)
    reset_logs()
    surface = Surface()
    g, _s, _c = gate(surface=surface)
    deliver = deliver_case(cmap=cmap, gate_obj=g)
    err = io.StringIO()

    def say(*phrases, dl=None):
        with (
            patched(**{"linux_voice_access.executors.run": fake_run}),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                (dl or deliver)(phrase)

    say("quit")
    assert (
        run_calls == []
        and len(surface.shown) == 1
        and surface.shown[0]["action"] == "Run 'quit'"
        and surface.shown[0]["gesture"] == 'say YES  or  "confirm quit"'
    ), "shipped quit arms the lane and runs nothing"
    assert any(
        "ARMED command 'quit' -> kde kwin/Window Close" in line for line in logs_of("ARMED")
    ), "the ARMED line names the row and the exact close target"
    assert any("ARMED command " in line for line in logs_of("ARMED")), (
        "the lane armed a COMMAND, not a click — the blocklist had no say"
    )
    say("confirm quit")
    assert run_calls == [("quit", "kde", "kwin/Window Close", None)], (
        "the shown phrase fires the shipped kde quit row"
    )
    assert any(
        "FIRED command 'quit' -> kde kwin/Window Close" in line for line in logs_of("FIRED")
    ), "the FIRED line repeats the same action identity"
    run_calls.clear()
    surface.shown.clear()
    say("quit app")
    assert (
        run_calls == [] and len(surface.shown) == 1 and surface.shown[0]["action"] == "Run 'quit'"
    ), "the shipped alias arms the same row"
    say("no")
    assert run_calls == [] and not g.active, "no leaves the app alone (nothing ran, arm gone)"
    say("exit app")
    assert run_calls == [] and g.active, "the second alias arms too"
    assert (
        g.handle_utterance("anything else entirely") == confirm.CLEARED
        and run_calls == []
        and not g.active
    ), "another utterance clears the armed quit row, nothing fires"
    no_gate = deliver_case(cmap=cmap, gate_obj=None)
    say("quit", dl=no_gate)
    assert run_calls == [("quit", "kde", "kwin/Window Close", None)], (
        "[exec] confirm = off (no gate): the shipped row fires directly"
    )
    danger = atspi.build_dangerous_blocklist()
    assert (
        atspi.name_tier("quit", danger) == (atspi.TIER_ARM, "quit")
        and atspi.name_tier("close tab", danger)[0] == atspi.TIER_ARM
        and atspi.name_tier("close tab", danger)[1] == "close"
    ), "the click lane's blocklist still claims the new words as names"


def test_clicking_a_blocklisted_element_name_arms_the_panel_without_firing():
    hub = FakeNameHub(close_button_node(), tier=(atspi.TIER_ARM, "close"))
    route = click_route(hub)
    route.say("click close")
    assert (
        route.fired == []
        and len(route.surface.shown) == 1
        and route.surface.shown[0]["action"] == "Click 'Close' (push button)"
        and hub.activate_calls == []
    ), "a blocklisted name arms instead of firing"


def test_yes_on_an_armed_blocklisted_click_fires_the_stored_element_through_the_hub():
    hub = FakeNameHub(close_button_node(), tier=(atspi.TIER_ARM, "close"))
    route = click_route(hub)
    route.say("click close")
    route.say("yes")
    assert route.fired == ["Close"], "YES fires the stored element through the hub"


def test_an_element_that_vanished_between_arm_and_yes_fires_nothing():
    hub = FakeNameHub(close_button_node(), tier=(atspi.TIER_ARM, "close"))
    route = click_route(hub)
    hub.states = {"Close": None}
    route.say("click close", "yes")
    assert route.fired == [], "an element that vanished between arm and YES fires nothing"


def test_a_renamed_element_between_arm_and_yes_fires_no_substitute():
    hub = FakeNameHub(close_button_node(), tier=(atspi.TIER_ARM, "close"))
    route = click_route(hub)
    hub.states = {"Close": ("Delete", "menu item")}
    route.say("click close", "yes")
    assert route.fired == [], "a renamed element fires nothing either (no substitute)"


def test_the_never_permit_catalog_refuses_a_click_even_with_the_lane_off():
    never_hub = FakeNameHub(
        atspi.UINode("Format", "push button", ("Press",), "menu", object()),
        tier=(atspi.TIER_NEVER, "format"),
    )
    route = click_route(never_hub, lane_on=False, with_gate=False)
    route.say("click format")
    assert (
        route.fired == [] and never_hub.activate_calls == [] and "FAILED" in route.err.getvalue()
    ), "the catalog refuses with confirm=off (AC #3)"


def test_the_lane_off_route_fires_a_blocklisted_name_directly_bypassing_the_guard():
    # confirm=off fires tier 2 on first contact, through the guard-bypassed
    # hub path (pinned in test_executors for the flag itself)
    arm_hub = FakeNameHub(close_button_node(), tier=(atspi.TIER_ARM, "close"))
    route = click_route(arm_hub, lane_on=False, with_gate=False)
    route.say("click close")
    assert (
        route.fired == [] and arm_hub.activate_calls == ["Close"] and arm_hub.bypassed == [True]
    ), "confirm=off fires a tier-2 name directly (no panel, no arm)"
    executors.set_confirm_enabled(True)


class FakeNameHub:
    """The hub surface _run_atspi uses, with the tier and the revalidation
    reads answered for one node."""

    def __init__(self, node, tier=(atspi.TIER_SAFE, "")) -> None:
        self.node = node
        self.tier = tier
        self.reason = ""
        self.aliases = {}
        self.activate_calls: list[str] = []
        self.bypassed: list[bool] = []
        self.states: dict[str, tuple[str, str] | None] = {}

    @property
    def capture_state(self):
        return SimpleNamespace(value=atspi.AtspiValid(atspi.AtspiSnapshot(nodes=(self.node,))))

    def name_tier(self, name):
        return self.tier

    def node_state(self, node):
        return self.states.get(node.name, (node.name, node.role))

    def activate(self, node, verb=None, tab_qualified=False, *, bypass_name_guard=False):
        self.activate_calls.append(node.name)
        self.bypassed.append(bypass_name_guard)
        return "Press"


# The route needs the reviewed `click` verb (an `args = true` entry), which
# is what makes "click close" an atspi command at all.
CLICK_COMMAND_TOML = 'say = "click"\naction = "atspi"\ntarget = "click"\nargs = true\n'


def close_button_node() -> atspi.UINode:
    return atspi.UINode("Close", "push button", ("Press",), "tool bar", object())


def click_route(hub, *, lane_on: bool = True, with_gate: bool = True):
    """One `click <name>` deliver route on the hub + gate seams: installs
    the hub and the confirm flag, and says phrases through it, recording
    every fired element name in route.fired, the drawn panels in
    route.surface.shown and the refusals in route.err."""
    executors.set_hub(hub)
    executors.set_confirm_enabled(lane_on)
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    deliver = deliver_case(cmap=map_with(CLICK_COMMAND_TOML), gate_obj=g if with_gate else None)
    fired: list[str] = []
    err = io.StringIO()

    def say(*phrases: str) -> None:
        with (
            patched(
                **{
                    "linux_voice_access.executors.fire_confirmed": lambda n, **kw: fired.append(
                        n.name
                    )
                }
            ),
            contextlib.redirect_stderr(err),
        ):
            for phrase in phrases:
                deliver(phrase)

    return SimpleNamespace(hub=hub, fired=fired, surface=surface, err=err, say=say)


def test_a_paste_the_focus_gate_cannot_judge_asks_for_confirmation_while_a_definite_verdict_refuses_plainly():
    pasted: list[str] = []
    executors.set_confirm_enabled(True)

    def fake_paste(text, **kwargs):
        pasted.append(text)

    secret = "the meeting notes about the merger"
    for reason, asks in (
        (focusgate.REASON_NO_EVENT, True),
        (focusgate.REASON_QUERY, True),
        (f"{focusgate.REASON_NOT_EDITABLE} (role 'text')", False),
        (focusgate.REASON_PASSWORD, False),
    ):
        pasted.clear()
        reset_logs()
        surface = Surface()
        g, _s, _clock = gate(surface=surface)
        pg = StubGate(ok=False, reason=reason)
        deliver = deliver_case(gate_obj=g, paste_gate=pg)
        err = io.StringIO()
        with (
            patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
            contextlib.redirect_stderr(err),
        ):
            deliver(secret)
        if asks:
            assert (
                pasted == []
                and len(surface.shown) == 1
                and surface.shown[0]["action"] == f"Paste {len(secret)} characters"
                and secret not in json.dumps(surface.shown[0])
            ), f"paste gate reason {reason.split(' ')[0]}… arms a confirmation and pastes nothing"
            with (
                patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
                contextlib.redirect_stderr(err),
            ):
                deliver("yes")
            assert pasted == [secret], "YES pastes once"
            pasted.clear()
            with (
                patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
                contextlib.redirect_stderr(err),
            ):
                deliver(secret)
                deliver("no")
            assert pasted == [], "NO never pastes"
        else:
            assert pasted == [] and surface.shown == [] and "NOT pasted" in err.getvalue(), (
                f"the definite verdict {reason.split(' ')[0]}… keeps the plain refusal (no panel)"
            )
    # the arm line is counts only
    reset_logs()
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    deliver = deliver_case(gate_obj=g, paste_gate=StubGate(ok=False, reason=focusgate.REASON_STALE))
    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver(secret)
    assert (
        logs_of("ARMED")
        and str(len(secret)) in logs_of("ARMED")[0]
        and secret not in "\n".join(LOGS)
    ), "the arm log names the app and the character count, never content"
    # an allowed paste is untouched by the lane
    pasted.clear()
    g2, s2, _c = gate()
    ok_gate = deliver_case(gate_obj=g2, paste_gate=StubGate(ok=True, reason=""))
    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        ok_gate(secret)
    assert pasted == [secret] and s2.shown == [], "a positively-editable caret pastes with no panel"


def test_paste_gate_off_skips_the_lane():
    """default: with paste_gate off the daemon wires no gate at this
    seam, so the dictation paste fires directly — no refusal, no panel, no
    ARMED line: the paste never reaches the confirmation lane."""
    executors.set_confirm_enabled(True)
    pasted: list[str] = []

    def fake_paste(text, **kwargs):
        pasted.append(text)

    reset_logs()
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    secret = "the quarterly figures for the board"
    deliver = deliver_case(gate_obj=g, paste_gate=None)
    err = io.StringIO()
    with (
        patched(**{"linux_voice_access.daemon.paste_text": fake_paste}),
        contextlib.redirect_stderr(err),
    ):
        deliver(secret)
    assert pasted == [secret], "gate off pastes once, directly"
    assert surface.shown == [] and not logs_of("ARMED"), (
        "the confirmation lane never sees a gate-off paste"
    )
    assert "paste gate" not in err.getvalue(), "no gate line on stderr"


def test_locked_screen_drops_the_arm():
    reset_logs()
    surface = Surface()
    g, _s, _clock = gate(surface=surface)
    calls = arm_click(g)
    deliver = deliver_case(gate_obj=g, lock_gate=StubLock())
    with (
        patched(**{"linux_voice_access.daemon.focused_window_class": lambda: None}),
        patched(
            **{
                "linux_voice_access.daemon.delivery_allowed": lambda gate, app: (
                    False,
                    "screen locked",
                )
            }
        ),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        deliver("yes")
    assert calls == [] and not g.active and logs_of("CANCELLED"), (
        "a locked screen never fires an arm and drops it"
    )


# --- E. the debug-capture line ----------------------------------------------
def test_the_lane_writes_count_only_outcome_events_into_the_debug_capture():
    with tempfile.TemporaryDirectory() as d:
        dbg = DebugLog(enabled=True, root=Path(d))
        sid = dbg.open_session("confirm", live=True, cfg={})
        dbg_dir = dbg.dir
        g, _s, _clock = gate(
            events=lambda outcome, arm, error: dbg.event(
                "confirm",
                outcome=outcome,
                kind=arm.kind,
                label=arm.label,
                app=arm.app or None,
                chars=arm.chars,
                error=error,
            )
        )
        dbg.context = {"sid": sid, "g": "c1"}
        arm_click(g, app="org.kde.dolphin")
        g.handle_utterance("no")
        dbg.context = {}
        dbg.close_session()
        lines = [
            json.loads(line)
            for line in (dbg_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        conf = [e for e in lines if e.get("ev") == "confirm"]
        assert [e["outcome"] for e in conf] == ["ARMED", "CANCELLED"], (
            "the lane writes its outcomes to events.jsonl"
        )
        assert all(
            e["kind"] == "click"
            and e["label"] == "close"
            and e["app"] == "org.kde.dolphin"
            and "Click 'Close'" not in json.dumps(e)
            for e in conf
        ), "the event carries kind/label/app and no shown text"
        assert raises(
            Exception, dbg.event, "confirm", sid=sid, g="c1", outcome="ARMED", panel="Close"
        ), "an unknown confirm field is still refused (whitelist is real)"
