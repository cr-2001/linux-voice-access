#!/usr/bin/env python
"""tests/test_executors.py — keys/kde/launch/move_window/geometry executors
and the atspi click policy (Return-to-open), headless proof.

Executors are the tail of the router pipeline (DESIGN.md pipeline 7). The
runner/finder seams let this test prove exact argv, per-app target overrides,
the kde fallback order and the failure messages without an X session, without
execing anything, and without any binary present. The geometry lane
is pinned against a fixed 1920x1080 fixture screen read through the same
seam, so its rect arithmetic is deterministic.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import sys
import types
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import linux_voice_access.executors as ex
from linux_voice_access import atspi


def raises_msg(exc: type, fn, *a, **kw) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        fn(*a, **kw)
    except exc as e:
        return str(e)
    return None


class Cmd:
    """Duck-typed routed command, exactly the shape grammar.py will hand us."""

    def __init__(self, action: str, target: str, in_: dict[str, str] | None = None):
        self.action = action
        self.target = target
        self.in_ = in_ if in_ is not None else {}


class FakeRunner:
    """Records every (argv, kwargs) call; returns returncode 0 unless
    configured with a nonzero code or an exception to raise."""

    def __init__(self, returncode: int = 0, error: Exception | None = None, stderr: bytes = b""):
        self.calls: list[tuple[list[str], dict]] = []
        self.returncode = returncode
        self.error = error
        self.stderr = stderr

    def __call__(self, argv, timeout=None, capture_output=False):
        self.calls.append((list(argv), {"timeout": timeout, "capture_output": capture_output}))
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(returncode=self.returncode, stdout=b"", stderr=self.stderr)


class FakeFinder:
    """shutil.which stand-in: present names resolve, anything else is None.
    .queries proves exactly which binaries a call probed."""

    def __init__(self, present):
        self.present = set(present)
        self.queries: list[str] = []

    def __call__(self, name: str) -> str | None:
        self.queries.append(name)
        return f"/usr/bin/{name}" if name in self.present else None


class FakeKeyboard:
    """VirtualKeyboard stand-in: records every chord handed to
    send(); the uinput keys path must touch nothing else."""

    def __init__(self):
        self.sent: list[str] = []

    def send_chord(self, target: str) -> None:
        self.sent.append(target)


ALL = ("xdotool", "kdotool", "qdbus-qt6", "qdbus6", "qdbus", "systemd-run", "kscreen-doctor")

# --- 1. keys argv ------------------------------------------------------------


def test_a_keys_action_shells_out_once_to_xdotool_key_with_a_timeout():
    r = FakeRunner()
    out = ex.run(Cmd("keys", "Shift+Prior"), None, runner=r, finder=FakeFinder(ALL))
    assert out is None, "clean keys run returns None"
    assert r.calls == [
        (["xdotool", "key", "Shift+Prior"], {"timeout": ex._RUN_TIMEOUT_S, "capture_output": True})
    ], "keys argv is [xdotool key target]"
    assert r.calls[0][1]["timeout"] > 0 and r.calls[0][1]["capture_output"], (
        "runner guarded by timeout and captured output"
    )


# --- 2. launch argv (shlex split, never a shell) ------------------------------


def test_a_launch_target_is_shlex_split_into_a_systemd_run_argv_and_needs_no_binary_probe():
    r = FakeRunner()
    f = FakeFinder(())
    ex.run(Cmd("launch", "open my app"), None, runner=r, finder=f)
    assert r.calls[0][0] == ["systemd-run", "--user", "--collect", "--", "open", "my", "app"], (
        "launch target shlex-splits to argv"
    )
    assert f.queries == [], "launch needs no binary probe (systemd-run always present)"
    r2 = FakeRunner()
    ex.run(Cmd("launch", "bash -c 'echo hi there'"), None, runner=r2, finder=FakeFinder(()))
    assert r2.calls[0][0] == [
        "systemd-run",
        "--user",
        "--collect",
        "--",
        "bash",
        "-c",
        "echo hi there",
    ], "quoted words survive shlex as single argv entries"


# --- 3. per-app target overrides ----------------------------------------------


def test_a_per_app_override_replaces_the_target_for_that_class_only_and_other_classes_keep_the_global_target():
    def argv_of(cmd, app, action="keys"):
        r = FakeRunner()
        ex.run(cmd, app, runner=r, finder=FakeFinder(ALL))
        return r.calls[0][0]

    cmd = Cmd("keys", "Prior", {"konsole": "Shift+Next"})
    assert argv_of(cmd, "Konsole") == ["xdotool", "key", "Shift+Next"], (
        "known class uses its override (case-insensitive class)"
    )
    assert argv_of(cmd, "firefox") == ["xdotool", "key", "Prior"], (
        "unknown class keeps the global target"
    )
    assert argv_of(cmd, None) == ["xdotool", "key", "Prior"], "no app class keeps the global target"
    kde = Cmd("kde", "kwin/Overview", {"plasmashell": "kwin/Grid View"})
    assert argv_of(kde, "plasmashell") == [
        "qdbus-qt6",
        "org.kde.kglobalaccel",
        "/component/kwin",
        "org.kde.kglobalaccel.Component.invokeShortcut",
        "Grid View",
    ], "kde resolves overrides too"
    launch = Cmd("launch", "firefox", {"konsole": "xterm"})
    assert argv_of(launch, "konsole")[-2:] == ["--", "xterm"], "launch resolves overrides too"


# --- 4. kde tool chain and target contract --------------------------------------

# The invokeShortcut argv every kde shortcut row must exec: the service, the
# kwin component object, the Component member, then the internal name.
KWIN_INVOKE_SHORTCUT = [
    "org.kde.kglobalaccel",
    "/component/kwin",
    "org.kde.kglobalaccel.Component.invokeShortcut",
]


def kde_shortcut_argv(present, target="kwin/Overview"):
    """The argv the kde executor execs for `target` when `present` names the
    binaries on PATH; a refusal raises before any exec."""
    runner = FakeRunner()
    ex.run(Cmd("kde", target), None, runner=runner, finder=FakeFinder(present))
    return runner.calls[0][0]


def test_a_kde_shortcut_picks_qdbus_qt6_then_qdbus6_then_qdbus():
    assert kde_shortcut_argv(ALL) == ["qdbus-qt6", *KWIN_INVOKE_SHORTCUT, "Overview"], (
        "qdbus-qt6 (the Fedora binary name) preferred even when kdotool "
        "is present (kdotool has no shortcut command and must never be "
        "tried for shortcuts)"
    )
    assert kde_shortcut_argv(("kdotool", "qdbus6", "qdbus")) == [
        "qdbus6",
        *KWIN_INVOKE_SHORTCUT,
        "Overview",
    ], "no qdbus-qt6 -> qdbus6 invokeShortcut"
    assert kde_shortcut_argv(("kdotool", "qdbus")) == [
        "qdbus",
        *KWIN_INVOKE_SHORTCUT,
        "Overview",
    ], "no qdbus6 -> qdbus invokeShortcut"


def test_a_kde_shortcut_raises_naming_qdbus_and_dnf_when_no_qdbus_is_installed():
    assert _raises(RuntimeError, Cmd("kde", "kwin/Overview"), ("kdotool",)), (
        "kdotool alone is NOT a kde shortcut tool -> RuntimeError naming "
        "qdbus + dnf, nothing exec'd"
    )
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("kde", "kwin/Overview"),
        None,
        runner=FakeRunner(),
        finder=FakeFinder(()),
    )
    assert msg is not None and "qdbus" in msg and "dnf" in msg, (
        "no kde tool at all -> RuntimeError naming qdbus + dnf"
    )


def test_available_kde_is_false_and_names_qdbus_with_no_shortcut_tool():
    ok, why = ex.available("kde", finder=FakeFinder(()))
    assert not ok and "qdbus" in why, "available(kde) false when none present, names qdbus"


def test_a_kde_shortcut_target_that_breaks_the_component_contract_raises_before_exec():
    for bad in ("overview", "/Overview", "kwin/", ""):
        msg = raises_msg(
            ValueError, ex.run, Cmd("kde", bad), None, runner=FakeRunner(), finder=FakeFinder(ALL)
        )
        assert msg is not None and "<component>/<shortcut name>" in msg, (
            f"kde target {bad!r} rejected before exec with the exact component/name contract"
        )


def test_each_pinned_kwin_shortcut_row_fires_its_internal_name_verbatim():
    # shortcut rows, pinned by name: the snap family, maximize,
    # restore and minimize all ride the one invokeShortcut argv shape —
    # component kwin plus the internal name the guests' [kwin] section
    # carries (both stacks). A window action with
    # nothing active is KWin's business: kglobalacceld answers every
    # invokeShortcut with exit 0 (unknown names included), so the lane
    # has no window state to check — the loud no-window failure lives in
    # the geometry lane (t_geometry) where the executor itself resolves
    # the active window. The screen moves are the one exception:
    # they act on the active window and would be silent drops, so the
    # executor gates them (t_kde_screen_moves).
    for name in (
        "Window Quick Tile Left",
        "Window Quick Tile Top Right",
        "Window Maximize",
        "Window Minimize",
    ):
        assert kde_shortcut_argv(ALL, f"kwin/{name}") == [
            "qdbus-qt6",
            *KWIN_INVOKE_SHORTCUT,
            name,
        ], f"shortcut row fires invokeShortcut kwin/{name!r} verbatim"


# --- 4b. kde screen moves gate on an active window --------------------


def test_a_kde_screen_move_refuses_loudly_before_the_dbus_call_when_no_window_is_active():
    kga = [
        "org.kde.kglobalaccel",
        "/component/kwin",
        "org.kde.kglobalaccel.Component.invokeShortcut",
    ]
    # The two pinned rows (AC#2): component kwin, the internal names the
    # guests' [kwin] section carries (both stacks).
    for shortcut in ("Window to Next Screen", "Window to Previous Screen"):
        r = FakeRunner()
        ex.run(
            Cmd("kde", f"kwin/{shortcut}"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=lambda: "77",
        )
        assert r.calls == [
            (["qdbus-qt6", *kga, shortcut], {"timeout": ex._RUN_TIMEOUT_S, "capture_output": True})
        ], f"screen move fires invokeShortcut {shortcut!r} verbatim"
    # Nothing active: refuse loudly, before any D-Bus call (a fired
    # shortcut with no window exits 0 and moves nothing — silence).
    for shortcut in ("Window to Next Screen", "Window to Previous Screen"):
        r = FakeRunner()
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("kde", f"kwin/{shortcut}"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=lambda: None,
        )
        assert (
            msg is not None
            and "no active window" in msg
            and "getactivewindow" in msg
            and r.calls == []
        ), f"no active window -> loud {shortcut!r} refusal naming getactivewindow, nothing execed"
    # No wired seam: the live kdotool read is the gate (the pattern
    # move_window/geometry use); an empty answer refuses after that one read.
    r = FakeRunner()
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("kde", "kwin/Window to Next Screen"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
    )
    assert (
        msg is not None
        and "no active window" in msg
        and r.calls
        == [
            (["kdotool", "getactivewindow"], {"timeout": ex._RUN_TIMEOUT_S, "capture_output": True})
        ]
    ), "no focus seam -> the live getactivewindow read gates the call"
    # The gate is per-target: every other kde action fires with an active
    # window or without one, exactly as before.
    r = FakeRunner()
    ex.run(Cmd("kde", "kwin/Overview"), None, runner=r, finder=FakeFinder(ALL), focus=lambda: None)
    assert r.calls[0][0][-1] == "Overview", "plain kde actions ignore the active-window gate"


def _raises(exc: type, cmd, present) -> bool:
    r = FakeRunner()
    try:
        ex.run(cmd, None, runner=r, finder=FakeFinder(present))
    except exc:
        return r.calls == []
    return False


# --- 5. failure honesty ----------------------------------------------------------


def test_a_nonzero_exit_or_vanished_binary_raises_naming_the_tool_the_code_and_the_dnf_package():
    r = FakeRunner(returncode=3)
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("keys", "Shift+Prior"), None, runner=r, finder=FakeFinder(ALL)
    )
    assert msg is not None and "xdotool" in msg and "3" in msg and "Shift+Prior" in msg, (
        "nonzero exit -> RuntimeError naming tool, target, code"
    )

    r = FakeRunner(returncode=1, stderr=b"No such method 'invokeShortcut'\n")
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("kde", "kwin/Overview"), None, runner=r, finder=FakeFinder(ALL)
    )
    assert (
        msg is not None
        and "qdbus-qt6" in msg
        and "'kwin/Overview'" in msg
        and "exited 1" in msg
        and "No such method" in msg
    ), (
        "kde nonzero exit names qdbus-qt6, target, code and quotes the "
        "tool's stderr (the only name-typo vs dead-bus diagnostic)"
    )

    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("keys", "Prior"),
        None,
        runner=FakeRunner(error=FileNotFoundError("xdotool")),
        finder=FakeFinder(ALL),
    )
    assert msg is not None and "dnf install xdotool" in msg, (
        "vanished binary -> RuntimeError names the dnf package"
    )

    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("launch", "xterm"),
        None,
        runner=FakeRunner(error=FileNotFoundError("systemd-run")),
        finder=FakeFinder(()),
    )
    assert msg is not None and "dnf" in msg and "systemd" in msg, (
        "vanished systemd-run -> RuntimeError names systemd"
    )

    r = FakeRunner()
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("keys", "Prior"), None, runner=r, finder=FakeFinder(("kdotool",))
    )
    assert msg is not None and "dnf" in msg and r.calls == [], (
        "missing xdotool -> RuntimeError before exec, names dnf"
    )


# --- 6. unknown action -------------------------------------------------------------


def test_an_action_that_is_not_in_the_contract_raises_value_error_from_run_and_available():
    msg = raises_msg(
        ValueError,
        ex.run,
        Cmd("teleport", "now"),
        None,
        runner=FakeRunner(),
        finder=FakeFinder(ALL),
    )
    assert msg is not None, "run(unknown action) -> ValueError"
    assert raises_msg(ValueError, ex.available, "teleport") is not None, (
        "available(unknown action) -> ValueError"
    )


# --- 7. available() with a fake finder -----------------------------------------------


def test_available_names_the_tools_each_action_lacks_and_calls_launch_always_available():
    assert ex.available("keys", finder=FakeFinder(("xdotool",))) == (True, ""), (
        "keys ok with xdotool present"
    )
    ok, why = ex.available("keys", finder=FakeFinder(()))
    assert not ok and "xdotool" in why and "dnf" in why, "keys false without xdotool, why names dnf"
    assert _queries_after(ex.available, "keys") == ["xdotool"], (
        "keys availability probes only xdotool"
    )
    assert ex.available("kde", finder=FakeFinder(("qdbus6",))) == (True, ""), (
        "kde ok on qdbus6 alone"
    )
    assert ex.available("kde", finder=FakeFinder(("qdbus-qt6",))) == (True, ""), (
        "kde ok on qdbus-qt6 alone (the name Fedora actually installs)"
    )
    assert ex.available("launch", finder=FakeFinder(())) == (True, ""), (
        "launch always ok, even with nothing installed"
    )


def _queries_after(fn, *args, present=ALL):
    f = FakeFinder(present)
    fn(*args, finder=f)
    return f.queries


# --- 8. import purity -----------------------------------------------------------------


def test_the_executors_module_reimports_without_a_display_or_a_binary_probe():
    saved = os.environ.pop("DISPLAY", None)
    try:
        # The reload reruns the module body, so the live display-pipe
        # subscription (registered on the shared bus) must close first:
        # otherwise the pre-reload feeder and the post-reload one would
        # both answer every later DisplayOp.
        if ex._overlay_pipe is not None:
            ex._overlay_pipe.dispose()
        importlib.reload(ex)  # cold re-import: no X import, no binary probe
        ok, why = True, ""
    except Exception as e:  # the reload raising IS the failure
        ok, why = False, f": {e}"
    finally:
        if saved is not None:
            os.environ["DISPLAY"] = saved
    assert ok, "module re-imports with no DISPLAY (no X, no binary probes)" + why


# --- 9. key delivery backends ------------------------------------------------


def test_the_uinput_backend_sends_resolved_keys_without_execing_and_reports_an_unwired_keyboard():
    kb, r, f = FakeKeyboard(), FakeRunner(), FakeFinder(ALL)
    ex.run(Cmd("keys", "Prior"), None, runner=r, finder=f, backend="uinput", keyboard=kb)
    assert kb.sent == ["Prior"], "uinput keys path sends the resolved target once"
    assert r.calls == [] and f.queries == [], "uinput keys path execs nothing and probes no binary"
    kb = FakeKeyboard()
    ex.run(
        Cmd("keys", "Prior", {"konsole": "Shift+Next"}),
        "Konsole",
        runner=FakeRunner(),
        finder=FakeFinder(()),
        backend="uinput",
        keyboard=kb,
    )
    assert kb.sent == ["Shift+Next"], "per-app `in` override resolves before a uinput send too"
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("keys", "Prior"),
        None,
        runner=FakeRunner(),
        finder=FakeFinder(()),
        backend="uinput",
    )
    assert msg is not None and "keyboard" in msg and "dnf" not in msg, (
        "uinput keys without a keyboard -> RuntimeError naming the wiring bug (never a dnf message)"
    )

    r = FakeRunner()
    ex.run(Cmd("keys", "Shift+Prior"), None, runner=r, finder=FakeFinder(ALL))
    assert r.calls[0][0] == ["xdotool", "key", "Shift+Prior"], (
        "default backend keeps the xdotool argv path exactly"
    )
    r = FakeRunner()
    ex.run(Cmd("kde", "kwin/Overview"), None, runner=r, finder=FakeFinder(ALL), backend="uinput")
    assert r.calls[0][0] == [
        "qdbus-qt6",
        "org.kde.kglobalaccel",
        "/component/kwin",
        "org.kde.kglobalaccel.Component.invokeShortcut",
        "Overview",
    ], "kde path is backend-independent: same qdbus-qt6 argv"

    def bad_run():
        ex.run(
            Cmd("keys", "Prior"),
            None,
            runner=FakeRunner(),
            finder=FakeFinder(ALL),
            backend="wayland",
        )

    def bad_available():
        ex.available("keys", finder=FakeFinder(ALL), backend="wayland")

    for name, call in (("run", bad_run), ("available", bad_available)):
        msg = raises_msg(ValueError, call)
        assert (
            msg is not None and "xdotool" in msg and "uinput" in msg and "[delivery].backend" in msg
        ), f"{name} rejects a typo'd backend naming BACKENDS + [delivery].backend"

    ok, why = ex.available(
        "keys", finder=FakeFinder(()), backend="uinput", access=lambda path, mode: True
    )
    assert ok and why == "", "keys+uinput ready when /dev/uinput is writable, no binary needed"
    ok, why = ex.available(
        "keys", finder=FakeFinder(ALL), backend="uinput", access=lambda path, mode: False
    )
    assert not ok and "install-uinput-rule.sh" in why, (
        "keys+uinput false when device not writable, why names the installer script"
    )


# --- 10. move_window -----------------------------------------------------


def test_move_window_applies_the_desktop_number_with_the_opaque_window_id_and_refuses_bad_numbers_or_missing_windows():
    window_id = "{1b2a3c4d-0000-0000-0000-000000000003}"
    asked: list[str] = []

    def focus():
        asked.append("focus")
        return window_id

    # The id is opaque: kdotool's space is KWin's internalId, and the
    # executor must pass whatever the focus helper answers through verbatim.
    r = FakeRunner()
    f = FakeFinder(ALL)
    ex.run(Cmd("move_window", "3"), None, runner=r, finder=f, focus=focus)
    assert r.calls == [
        (
            ["kdotool", "set_desktop_for_window", window_id, "3"],
            {"timeout": ex._RUN_TIMEOUT_S, "capture_output": True},
        )
    ], (
        "move argv is [kdotool set_desktop_for_window <id> <n>] "
        "— spoken three is argv three, id verbatim"
    )
    assert f.queries == ["kdotool"] and asked == ["focus"], (
        "move_window probes only kdotool and asks focus once"
    )

    # No focus injected: the id comes from kdotool itself, one argv-only
    # subprocess through the same runner (KWin's internalId is the only id
    # kdotool's window actions match, so the id must come from kdotool).
    seen: list[list[str]] = []

    def live_runner(argv, timeout=None, capture_output=False):
        seen.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout=b"{id-active}\n", stderr=b"")

    ex.run(Cmd("move_window", "1"), None, runner=live_runner, finder=FakeFinder(ALL))
    assert seen == [
        ["kdotool", "getactivewindow"],
        ["kdotool", "set_desktop_for_window", "{id-active}", "1"],
    ], "without focus the id is read live with kdotool getactivewindow first, then applied"

    # Out-of-range / unparseable N: ValueError per the router contract
    # (loud, consumed, no paste fallback) BEFORE anything is asked or exec'd.
    asked.clear()
    for bad in ("11", "0", "banana"):
        r = FakeRunner()
        msg = raises_msg(
            ValueError,
            ex.run,
            Cmd("move_window", bad),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=focus,
        )
        assert msg is not None and "1..10" in msg and r.calls == [] and asked == [], (
            f"move_window target {bad!r} rejected with the 1..10 contract, "
            "focus untouched, nothing exec'd"
        )

    # No active window id: RuntimeError, nothing exec'd (both the injected
    # answer and the live read — the default FakeRunner answers stdout=b"",
    # which is exactly how a live kdotool with nothing active lands).
    r = FakeRunner()
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("move_window", "2"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=lambda: None,
    )
    assert msg is not None and "active window" in msg and r.calls == [], (
        "focus answers None -> RuntimeError naming the active window, nothing exec'd"
    )
    r = FakeRunner()
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("move_window", "2"), None, runner=r, finder=FakeFinder(ALL)
    )
    assert (
        msg is not None
        and "active window" in msg
        and [c[0] for c in r.calls] == [["kdotool", "getactivewindow"]]
    ), "live id read empty -> RuntimeError, the id read is the only subprocess attempted"

    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("move_window", "2"),
        None,
        runner=FakeRunner(error=FileNotFoundError("kdotool")),
        finder=FakeFinder(ALL),
    )
    assert msg is not None and "dnf install kdotool" in msg, (
        "vanished kdotool during the id read -> RuntimeError naming the dnf package"
    )

    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("move_window", "2"),
        None,
        runner=FakeRunner(),
        finder=FakeFinder(("xdotool",)),
        focus=focus,
    )
    assert msg is not None and "dnf" in msg and asked == [], (
        "missing kdotool -> RuntimeError naming dnf before exec, focus not even consulted"
    )

    r = FakeRunner(returncode=1, stderr=b"ERROR: Invalid desktop number 11\n")
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("move_window", "4"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert (
        msg is not None
        and "kdotool" in msg
        and "'4'" in msg
        and "exited 1" in msg
        and "Invalid desktop number" in msg
    ), "kdotool nonzero exit names kdotool, the target, the code and quotes the tool's stderr"

    assert ex.available("move_window", finder=FakeFinder(("kdotool",))) == (True, ""), (
        "move_window ok with kdotool present"
    )
    ok, why = ex.available("move_window", finder=FakeFinder(()))
    assert not ok and "kdotool" in why and "dnf" in why, (
        "available(move_window) false without kdotool, why names dnf"
    )
    assert _queries_after(ex.available, "move_window") == ["kdotool"], (
        "move_window availability probes only kdotool"
    )


# --- 11. the atspi selection click and its gated Return --------------


class PolicyHub:
    """The hub surface the open lane uses: activate answers with the
    Selection pseudo-action (or the blocklist raises), selection_state
    answers the count readback, focus answers the focus gate — and every
    call is recorded, so a check can pin what was NEVER called."""

    def __init__(self, node, count=1, focus_ok=True, fire="Selection"):
        self.node = node
        self.reason = ""
        self.aliases = {}
        self.count = count
        self.focus_ok = focus_ok
        self.fire = fire
        self.activated: list[str] = []
        self.flags: list[bool] = []
        self.bypassed: list[bool] = []
        self.count_calls: list[str] = []
        self.focus_calls: list[str] = []

    @property
    def capture_state(self):
        return types.SimpleNamespace(
            value=atspi.AtspiValid(atspi.AtspiSnapshot(nodes=(self.node,)))
        )

    def name_tier(self, name):
        """The real classification, with the built-in blocklist (this hub
        adds no `extra_destructive` words)."""
        return atspi.name_tier(name, atspi.build_dangerous_blocklist())

    def activate(self, node, verb=None, tab_qualified=False, *, bypass_name_guard=False):
        if self.fire == "refuse":
            raise atspi.DestructiveActionError(node.name, "action 'Delete'")
        self.activated.append(node.name)
        self.flags.append(tab_qualified)
        self.bypassed.append(bypass_name_guard)
        return self.fire

    def selection_state(self, node):
        self.count_calls.append(node.name)
        return self.count

    def focus(self, node):
        self.focus_calls.append(node.name)
        return self.focus_ok


class BreakingKeyboard:
    """A keyboard whose press raises — the lane must report it, not die."""

    def send_chord(self, target):
        raise RuntimeError("device destroyed")


def open_lane(
    count=1, focus_ok=True, keyboard=True, fire="Selection", role="list item", name="photo.jpg"
):
    """One `click <name>` through the REAL executor onto a hub with the
    given open-lane answers; (exception or None, stderr, trace, hub, kb).
    keyboard=True wires a FakeKeyboard, False passes keyboard=None (the
    xdotool delivery backend), anything else is the object handed to run."""
    node = atspi.UINode(name, role, (), "layered pane", object())
    hub = PolicyHub(node, count=count, focus_ok=focus_ok, fire=fire)
    kb = FakeKeyboard() if keyboard is True else (None if keyboard is False else keyboard)
    trace = {}
    err = io.StringIO()
    exc = None
    with contextlib.redirect_stderr(err):
        try:
            ex.run(Cmd("atspi", "click"), "dolphin", hub=hub, arg=name, trace=trace, keyboard=kb)
        except Exception as e:
            exc = e
    return exc, err.getvalue(), trace, hub, kb


class CapturingHub:
    """A hub answering one fixed capture value — VALID(held tree) or
    PENDING — and counting reads. The seam cannot walk at all: that is the
    point of the check, the leg must ask nothing of the producer."""

    def __init__(self, node, pending=False):
        self.node = node
        self.pending = pending
        self.reads = 0
        self.activated: list[str] = []
        self.reason = ""

    aliases: ClassVar[dict] = {}

    @property
    def capture_state(self):
        self.reads += 1
        if self.pending:
            return types.SimpleNamespace(value=atspi.AtspiPending())
        return types.SimpleNamespace(
            value=atspi.AtspiValid(atspi.AtspiSnapshot(nodes=(self.node,)))
        )

    def name_tier(self, name):
        return atspi.TIER_SAFE, ""

    def activate(self, node, verb=None, tab_qualified=False, *, bypass_name_guard=False):
        self.activated.append(node.name)
        return "Press"


def test_an_atspi_leg_issued_while_pending_cancels_and_a_valid_leg_uses_the_published_snapshot():
    """The executor side of the capture contract: PENDING — a change with
    no walk after it — cancels the command outright with the spoken
    refusal named in the error and the trace's verdict fields; VALID acts
    on the published snapshot, and the read itself spends nothing."""
    node = atspi.UINode("photo.jpg", "list item", (), "layered pane", object())
    pending_hub = CapturingHub(node, pending=True)
    trace = {}
    exc = None
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            ex.run(Cmd("atspi", "click"), "dolphin", hub=pending_hub, arg="photo.jpg", trace=trace)
        except Exception as e:
            exc = e
    assert exc is not None and "screen is still changing" in str(exc), (
        "a command issued while PENDING is cancelled with its sentence"
    )
    assert (
        trace["verdict"] == "ERROR"
        and trace["detail"] == "capture pending"
        and trace["capture_valid"] is False
    ), "the refusal lands on the trace with the module's verdict fields"
    assert pending_hub.reads == 1 and pending_hub.activated == [], (
        "the leg read once and fired nothing"
    )
    valid_hub = CapturingHub(node)
    trace = {}
    with contextlib.redirect_stderr(io.StringIO()):
        ex.run(Cmd("atspi", "click"), "dolphin", hub=valid_hub, arg="photo.jpg", trace=trace)
    assert valid_hub.activated == ["photo.jpg"], (
        "the same leg while VALID fires against the published snapshot"
    )
    assert trace["capture_valid"] is True and "capture_age_ms" in trace, (
        "the capture names the snapshot it acted on and its age"
    )
    assert valid_hub.reads == 1, "one pure read: the read triggered no walk"


def test_a_selection_click_presses_return_only_with_one_row_selected_and_otherwise_skips_with_its_reason():
    """(the Return lane "will not fire unless you're
    certain that only one item is selected"): a selection click on a LIST
    ROW presses Return only on count == 1 + a focusable row + a wired
    keyboard; every other case skips with its reason on the line and in
    the trace, and the blocklist still refuses before any of it."""
    exc, log, tr, hub, kb = open_lane()
    assert exc is None and kb.sent == ["Return"] and hub.focus_calls == ["photo.jpg"], (
        "count 1 + focusable + keyboard: Return pressed exactly once"
    )
    assert (
        "clicked 'photo.jpg' (list item) via Selection [layered pane]; opened with Return" in log
    ), "the clicked line extends with the opening"
    assert (
        tr["selection_count"] == 1
        and tr["key"] == "Return"
        and tr["open_note"] is None
        and tr["verdict"] == "FIRED"
        and tr["action"] == "Selection"
    ), "the trace records the firing: count, key, no note, FIRED"

    exc, log, tr, hub, kb = open_lane(count=2)
    assert (
        exc is None
        and kb.sent == []
        and hub.focus_calls == []
        and "; open skipped: 2 items selected" in log
    ), "two selected: no key, the exact skip reason on the line"
    assert (
        tr["selection_count"] == 2
        and tr["key"] is None
        and tr["open_note"] == "2 items selected"
        and tr["verdict"] == "FIRED"
    ), "the trace says 2, no key, the reason — and FIRED anyway"

    exc, log, tr, hub, kb = open_lane(count=None)
    assert (
        exc is None
        and kb.sent == []
        and hub.focus_calls == []
        and "; open skipped: selection count unreadable" in log
    ), "an unreadable count BLOCKS the key — never a guessed 1"
    assert tr["selection_count"] is None and tr["open_note"] == "selection count unreadable", (
        "the trace keeps the null, not a stand-in number"
    )

    exc, log, tr, hub, kb = open_lane(focus_ok=False)
    assert (
        exc is None
        and kb.sent == []
        and hub.focus_calls == ["photo.jpg"]
        and "; open skipped: row not focusable" in log
    ), "a row the toolkit will not focus never gets the key"
    assert tr["key"] is None and tr["open_note"] == "row not focusable", (
        "the trace names the focus gate"
    )

    exc, log, tr, hub, kb = open_lane(keyboard=False)
    assert (
        exc is None and hub.activated == ["photo.jpg"] and "; open skipped: no keyboard" in log
    ), "no keyboard wired: the selection still fires, the key skips"
    assert tr["open_note"] == "no keyboard" and tr["key"] is None and tr["verdict"] == "FIRED", (
        "the trace names the missing keyboard"
    )

    exc, log, tr, hub, kb = open_lane(keyboard=BreakingKeyboard())
    assert (
        exc is None
        and "; open skipped: keyboard raised RuntimeError: device destroyed" in log
        and tr["verdict"] == "FIRED"
    ), "a keyboard that raises is a reported skip, not a crash"

    exc, log, tr, hub, kb = open_lane(role="page tab")
    assert (
        exc is None
        and hub.count_calls == []
        and kb.sent == []
        and "; open" not in log
        and "; opened" not in log
    ), "a page tab never reaches the readback or the key"
    assert not {"selection_count", "key", "open_note"} & set(tr), (
        "and the trace carries no open-lane keys at all"
    )

    exc, log, tr, hub, kb = open_lane(role="table cell")
    assert exc is None and hub.count_calls == [] and kb.sent == [], (
        "a table cell never reaches them either (Enter edits cells)"
    )

    exc, log, tr, hub, kb = open_lane(fire="Press")
    assert (
        exc is None
        and hub.count_calls == []
        and kb.sent == []
        and "; opened" not in log
        and tr["verdict"] == "FIRED"
    ), "a real Action click is untouched by the open lane"

    exc, log, tr, hub, kb = open_lane(fire="refuse")
    assert (
        isinstance(exc, atspi.DestructiveActionError)
        and hub.count_calls == []
        and hub.focus_calls == []
        and kb.sent == []
        and not {"key", "open_note"} & set(tr)
        and tr["verdict"] == "REFUSED"
    ), (
        "the blocklist still preempts everything: refuse raises before "
        "the readback, the focus or the key"
    )


def test_the_word_tab_in_a_click_argument_qualifies_the_hub_call_and_a_bare_blocklisted_tab_arms_confirmation():
    #: the skip flag rides the PHRASE —
    # the tab role word in the spoken argument sets it, a bare name does
    # not; the hub then decides the exemption on flag + page-tab role.
    # changes what a BARE name does with a blocklisted
    # tab: it no longer reaches the hub at all — it arms the confirmation
    # lane, and with the flag off the hub is asked with the NAME guard
    # bypassed (the tier decision already happened here).
    def run(arg, confirm_on=True):
        node = atspi.UINode("Close to the Edge", "page tab", ("switch",), "t", object())
        hub = PolicyHub(node)
        ex.set_confirm_enabled(confirm_on)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                ex.run(Cmd("atspi", "click"), "firefox", hub=hub, arg=arg, trace={})
        except atspi.ConfirmRequiredError:
            return "armed"
        finally:
            ex.set_confirm_enabled(True)
        return hub.flags, hub.bypassed

    assert run("tab edge") == ([True], [False]), (
        "VS-46: 'click tab <name>' reaches the hub flag-qualified"
    )
    assert run("edge") == "armed", (
        "VS-68: bare 'click <name>' on a blocklisted tab arms, hub untouched"
    )
    assert run("edge", confirm_on=False) == ([False], [True]), (
        "VS-68: confirm=off fires the same click with the NAME guard "
        "bypassed and the tab flag untouched"
    )


# --- 13. geometry: thirds/center arithmetic, exact argv ----------------

# The window ids the geometry fixtures name in every kdotool read, and the
# focus seams that report each one active.
GEOMETRY_WINDOW_ID = "{1b2a3c4d-0000-0000-0000-000000000003}"
GEOMETRY_FRACTIONAL_WINDOW_ID = "{ec89107a-8093-40ce-a399-d379566ca31d}"


def geometry_window_is_active() -> str:
    """The focus seam: the 1920x1080 fixture's window is the active window."""
    return GEOMETRY_WINDOW_ID


def geometry_fractional_window_is_active() -> str:
    """The focus seam: the fractional-scale fixture's window is active."""
    return GEOMETRY_FRACTIONAL_WINDOW_ID


@contextlib.contextmanager
def zeroed_geometry_settle():
    """Zero the read-back settle sleeps so the verify loop's polling shows up
    as argv, not as wall time."""
    saved = ex._GEOMETRY_SETTLE_S
    ex._GEOMETRY_SETTLE_S = 0.0
    try:
        yield
    finally:
        ex._GEOMETRY_SETTLE_S = saved


# The one enabled output of the fixture: 1920x1080 at the origin, in
# kscreen-doctor -o's block format (tab-indented fields, "Geometry:"
# carrying the origin pair — the real guest output shape).
SCREEN_ONE = b"Output: 1 HDMI-1\n\tenabled\n\tconnected\n\tGeometry: 0,0 1920x1080\n\tScale: 1\n"
# The fixture window: 800x468 (kdotool getwindowgeometry's real shape).
WINDOW_SIZE = (
    b"Window {1b2a3c4d-0000-0000-0000-000000000003}\n  Position: 240,143\n  Geometry: 800x468\n"
)
# The host's fractional-scaling read, VERBATIM from the failing daemon
# stderr (debug-captures/run-20261211T001414.log): at a
# fractional Wayland scale kdotool prints decimal sizes and positions, so
# the size line is "1846.4x1676" and the position "842.8192954738197,0".
# kdotool can also answer float noise — "600x380.0000000000001" — which
# the fractional pilot read back off the wayland guest.
WINDOW_FRACTIONAL = (
    b"Window {ec89107a-8093-40ce-a399-d379566ca31d}\n"
    b"  Position: 842.8192954738197,0\n"
    b"  Geometry: 1846.4x1676\n"
)
# The same condition on the screen read: a 3840x2160 output at a scale of
# 1.25 reports the LOGICAL rect, and kscreen-doctor keeps that integral
# (guest: 1280x800 at 1.25 -> "Geometry: 0,0
# 1024x640" + "Scale: 1.25"). The window above fits this rect the way the
# host's window fit its own screen.
SCREEN_SCALE125 = (
    b"Output: 1 DP-1\n\tenabled\n\tconnected\n\tGeometry: 0,0 3072x1728\n\tScale: 1.25\n"
)


def _writes(seen: list[list[str]]) -> list[list[str]]:
    """Only the write argvs of a recorded geometry run. The read-backs
    belong to the verify loop; pinning them into every placement check
    would bury the ordering these checks are about."""
    return [
        a for a in seen if len(a) > 1 and a[0] == "kdotool" and a[1] in ("windowsize", "windowmove")
    ]


def geom_runner(
    screen=SCREEN_ONE,
    window=WINDOW_SIZE,
    active=b"{id-live}\n",
    window_rc=0,
    screen_rc=0,
    move_rc=0,
    size_rc=0,
    write_err=b"",
    drop_move_times: int = 0,
    drop_size_times: int = 0,
    nudge: int = 0,
    blank_read_times: int = 0,
):
    """A runner that answers the geometry chain and records every argv:
    getactivewindow -> active, getwindowgeometry -> the window's CURRENT
    frame, kscreen-doctor -> screen, windowmove/windowsize -> applied to
    that frame, exit move_rc / size_rc. The frame is what makes the lane's
    read-back testable: the reads answer what the writes asked for, except
    the first `drop_move_times` moves and `drop_size_times` resizes, which
    are recorded and ignored — the KWin race the executor now verifies
    against (a windowmove issued in the same burst
    as a windowsize is sometimes dropped with exit 0). `nudge` shifts every
    applied axis by that many px, the way a compositor's own rounding puts
    the read a px or two off the request. `blank_read_times` answers that
    many of the reads after the first with NOTHING — the empty stdout kdotool
    itself produced mid-placement on the guest, 2026-12-11."""
    seen: list[list[str]] = []
    try:
        state = list(ex._window_frame_from_geometry_output(window.decode()))
    except RuntimeError:  # an unparseable fixture never reaches a read-back
        state = [0, 0, 0, 0]
    head = window.split(b"\n", 1)[0]  # the "Window {id}" line
    reads = [0]
    dropped = [drop_move_times, drop_size_times, blank_read_times]

    def frame_out() -> bytes:
        return (
            head
            + b"\n  Position: "
            + f"{state[0]},{state[1]}".encode()
            + b"\n  Geometry: "
            + f"{state[2]}x{state[3]}".encode()
            + b"\n"
        )

    def r(argv, timeout=None, capture_output=False):
        seen.append(list(argv))
        joined = " ".join(argv)
        if "getactivewindow" in joined:
            return types.SimpleNamespace(returncode=0, stdout=active, stderr=b"")
        if "getwindowgeometry" in joined:
            # The first read is the fixture verbatim (that is the read the
            # arithmetic is built from); later ones are the applied state,
            # and the first `blank_read_times` of those come back empty.
            reads[0] += 1
            if reads[0] > 1 and dropped[2] > 0:
                dropped[2] -= 1
                out = b""
            else:
                out = window if reads[0] == 1 else frame_out()
            return types.SimpleNamespace(returncode=window_rc, stdout=out, stderr=write_err)
        if "kscreen-doctor" in joined:
            return types.SimpleNamespace(returncode=screen_rc, stdout=screen, stderr=b"")
        if argv[1] == "windowmove":
            if dropped[0] > 0:
                dropped[0] -= 1
            else:
                state[0] = int(argv[3]) + nudge
                state[1] = int(argv[4]) + nudge
            rc = move_rc
        else:
            if dropped[1] > 0:
                dropped[1] -= 1
            else:
                state[2] = int(argv[3]) + nudge
                state[3] = int(argv[4]) + nudge
            rc = size_rc
        return types.SimpleNamespace(returncode=rc, stdout=b"", stderr=write_err)

    return r, seen


def test_each_geometry_target_applies_its_named_band_rect_on_the_fixture_screen():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # Exact rects on the 1920x1080 fixture, window 800x468: bands are
    # W//3 / 2W//3 (640 / 1280) and H//3 / 2H//3 (360 / 720), pinned to
    # the far edge; center keeps the window's own size (no windowsize).
    band_rects = {
        "left-third": (640, 1080, 0, 0),
        "left-two-thirds": (1280, 1080, 0, 0),
        "right-third": (640, 1080, 1280, 0),
        "right-two-thirds": (1280, 1080, 640, 0),
        "top-third": (1920, 360, 0, 0),
        "top-two-thirds": (1920, 720, 0, 0),
        "bottom-third": (1920, 360, 0, 720),
        "bottom-two-thirds": (1920, 720, 0, 360),
        "center": (None, None, 560, 306),
    }
    for target, (w, h, x, y) in band_rects.items():
        r, seen = geom_runner()
        ex.run(Cmd("geometry", target), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        want = [["kdotool", "windowmove", window_id, str(x), str(y)]]
        if w is not None:
            want.append(["kdotool", "windowsize", window_id, str(w), str(h)])
        assert _writes(seen) == want, f"geometry {target!r}: reads size+screen then applies {want}"


def test_the_geometry_chain_reads_the_frame_and_screen_then_moves_resizes_and_reads_back():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # The whole chain once: read the frame, read the screen, MOVE, RESIZE,
    # then the read-back that proves it landed. The move comes first
    # because that is the order KWin does not drop    # executors._GEOMETRY_TOLERANCE_PX), and the read-back is what turns a
    # silently dropped op into a raise.
    r, seen = geom_runner()
    ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
    assert seen == [
        ["kdotool", "getwindowgeometry", window_id],
        ["kscreen-doctor", "-o"],
        ["kdotool", "windowmove", window_id, "0", "0"],
        ["kdotool", "windowsize", window_id, "640", "1080"],
        ["kdotool", "getwindowgeometry", window_id],
    ], "the geometry chain reads frame+screen, moves, resizes, reads back"


def test_every_geometry_subprocess_call_pins_a_timeout_and_captured_output():
    focus = geometry_window_is_active
    # The kwargs pin, once, on one representative call.
    calls: list[dict] = []
    r2, _ = geom_runner()

    def pin_kwargs(argv, timeout=None, capture_output=False):
        calls.append({"timeout": timeout, "capture_output": capture_output})
        return r2(argv, timeout, capture_output)

    ex.run(
        Cmd("geometry", "left-third"), None, runner=pin_kwargs, finder=FakeFinder(ALL), focus=focus
    )
    assert calls == [{"timeout": ex._RUN_TIMEOUT_S, "capture_output": True}] * len(calls), (
        "geometry pins timeout>0 and capture_output on every subprocess"
    )


def test_an_output_that_starts_at_an_offset_places_the_window_at_its_own_origin():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # The placement arithmetic runs in the OUTPUT's own coordinate space:
    # a single output that starts at an offset places relative to it.
    screen_off = b"Output: 1 DP-1\n\tenabled\n\tGeometry: 1920,0 1920x1080\n"
    r, seen = geom_runner(screen=screen_off)
    ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
    assert _writes(seen) == [
        ["kdotool", "windowmove", window_id, "1920", "0"],
        ["kdotool", "windowsize", window_id, "640", "1080"],
    ], "an offset output places at its own origin"


def test_without_a_focus_seam_the_window_id_is_read_live_before_anything_else():
    # No focus injected: the id comes from kdotool itself, first (the
    # rule — kdotool actions only match kdotool's own ids).
    r, seen = geom_runner()
    ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL))
    assert seen[0] == ["kdotool", "getactivewindow"] and seen[1] == [
        "kdotool",
        "getwindowgeometry",
        "{id-live}",
    ], "without focus the id is read live with getactivewindow first"


def test_geometry_refuses_before_any_exec_when_no_window_is_active():
    # Loud no-window failure, both answers (the focus seam and the live
    # read — a dead kdotool getactivewindow lands as the empty stdout the
    # default answers here, exactly the no-window shape).
    r = FakeRunner()
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "center"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=lambda: None,
    )
    assert msg is not None and "active window" in msg and r.calls == [], (
        "geometry focus None -> RuntimeError naming the active window, nothing exec'd"
    )
    r = FakeRunner()
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("geometry", "center"), None, runner=r, finder=FakeFinder(ALL)
    )
    assert (
        msg is not None
        and "active window" in msg
        and [c[0] for c in r.calls] == [["kdotool", "getactivewindow"]]
    ), "geometry live id read empty -> RuntimeError, the id read is the only subprocess attempted"


def test_an_unknown_geometry_target_raises_the_closed_set_contract_before_any_probe_or_exec():
    focus = geometry_window_is_active
    # Unknown placement: ValueError before any probe or exec (map contract
    # break, same class as move_window's out-of-range desktop).
    r, seen = geom_runner()
    f = FakeFinder(ALL)
    msg = raises_msg(
        ValueError, ex.run, Cmd("geometry", "banana"), None, runner=r, finder=f, focus=focus
    )
    assert msg is not None and "left-third" in msg and seen == [] and f.queries == [], (
        "geometry target 'banana' rejected with the closed-set contract, no probe, no exec"
    )


def test_an_unparseable_window_geometry_read_raises_before_the_screen_read():
    focus = geometry_window_is_active
    # An unparseable size line is a raise, never a placement on a guess.
    r, seen = geom_runner(window=b"Window {x}\n  Position: 1,2\n")
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "center"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert msg is not None and "getwindowgeometry" in msg and len(seen) == 1, (
        "unparseable getwindowgeometry output raises before the screen read (center needs the size)"
    )


def test_a_fractionally_scaled_window_places_in_rounded_integer_rects():
    fractional_window_id = GEOMETRY_FRACTIONAL_WINDOW_ID
    ffocus = geometry_fractional_window_is_active
    # Fractional scaling: at a scale != 1 kdotool
    # answers decimal sizes, and the integer-only parse rejected the line
    # — every verb died with 'no "Geometry: WxH" line'. The size is parsed
    # as a float and rounded (round(), so the same output always yields the
    # same argv) before the argv goes out. Host read verbatim, screen
    # 3072x1728: bands 1024 / 2048, center moves a 1846x1676 window to
    # ((3072-1846)//2, (1728-1676)//2) = (613, 26) — an int-truncated parse
    # would land at 612, so the pin tells rounding from truncation.
    fractional_band_rects = {
        "left-third": (1024, 1728, 0, 0),
        "left-two-thirds": (2048, 1728, 0, 0),
        "right-third": (1024, 1728, 2048, 0),
        "right-two-thirds": (2048, 1728, 1024, 0),
        "center": (None, None, 613, 26),
    }
    for target, (w, h, x, y) in fractional_band_rects.items():
        r, seen = geom_runner(screen=SCREEN_SCALE125, window=WINDOW_FRACTIONAL)
        ex.run(Cmd("geometry", target), None, runner=r, finder=FakeFinder(ALL), focus=ffocus)
        want = [["kdotool", "windowmove", fractional_window_id, str(x), str(y)]]
        if w is not None:
            want.append(["kdotool", "windowsize", fractional_window_id, str(w), str(h)])
        assert _writes(seen) == want, (
            f"fractional window 1846.4x1676: {target!r} rounds to ints and applies {want}"
        )


def test_a_negative_fractional_position_and_a_fractional_height_round_into_the_move():
    fractional_window_id = GEOMETRY_FRACTIONAL_WINDOW_ID
    ffocus = geometry_fractional_window_is_active
    # Fractional Position with a negative x, and decimals on both size
    # axes: 1676.6 -> 1677 is the rounding proof on the size, and the
    # negative x is the proof that the Position read-back parse takes the
    # sign and the decimal — center's y = (1728 - 1677)//2 = 25, where
    # truncation would give 26.
    r, seen = geom_runner(
        screen=SCREEN_SCALE125,
        window=b"Window {ec89107a-8093-40ce-a399-d379566ca31d}\n"
        b"  Position: -842.8192954738197,-108.5\n"
        b"  Geometry: 1846.4x1676.6\n",
    )
    ex.run(Cmd("geometry", "center"), None, runner=r, finder=FakeFinder(ALL), focus=ffocus)
    assert _writes(seen) == [["kdotool", "windowmove", fractional_window_id, "613", "25"]], (
        "negative fractional Position and fractional height parse, height rounds up"
    )


def test_float_noise_on_a_geometry_line_reads_as_the_integer_size():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # The float-noise shape the guest answered in the pilot.
    r, seen = geom_runner(
        window=b"Window {x}\n  Position: 329.6,168.4\n  Geometry: 600x380.0000000000001\n"
    )
    ex.run(Cmd("geometry", "center"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
    assert _writes(seen) == [["kdotool", "windowmove", window_id, "660", "350"]], (
        "float noise 600x380.0000000000001 reads as 600x380"
    )


def test_a_non_numeric_geometry_line_still_raises_the_loud_parse_message():
    focus = geometry_window_is_active
    # A Geometry line that is not numeric still raises the loud message —
    # the optional decimal never turns a bad read into a guessed placement.
    for bad, why in (
        (b"Window {x}\n  Position: 1.5,2.5\n  Geometry: 1846.x1676\n", "dangling decimal point"),
        (b"Window {x}\n  Geometry: about 800 wide\n", "words"),
        (b"Window {x}\n  Geometry: 12.5x\n", "missing height"),
    ):
        r, seen = geom_runner(window=bad)
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("geometry", "center"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=focus,
        )
        assert msg is not None and 'no "Geometry: WxH" line' in msg and len(seen) == 1, (
            f"{why} in the Geometry line still raises the loud message"
        )


def test_a_window_geometry_read_with_no_position_line_raises_the_loud_parse_message():
    focus = geometry_window_is_active
    # A read with no Position line is the same class of failure: the
    # read-back below the writes cannot prove a move without it.
    r, seen = geom_runner(window=b"Window {x}\n  Geometry: 800x468\n")
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "center"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert msg is not None and 'no "Position: x,y" line' in msg and len(seen) == 1, (
        "a getwindowgeometry read with no Position line raises the loud "
        "message before the screen read"
    )


def test_a_fractional_output_rect_places_the_window_relative_to_its_own_origin():
    fractional_window_id = GEOMETRY_FRACTIONAL_WINDOW_ID
    ffocus = geometry_fractional_window_is_active
    # The screen read takes the same optional decimals and the same
    # rounding, with the origin pair still signed: -1920.6,-108.25
    # 1846.4x1676.6 -> (-1921, -108) 1846x1677, band 1846//3 = 615.
    r, seen = geom_runner(
        screen=b"Output: 1 DP-1\n\tenabled\n\tGeometry: -1920.6,-108.25 1846.4x1676.6\n",
        window=WINDOW_FRACTIONAL,
    )
    ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=ffocus)
    assert _writes(seen) == [
        ["kdotool", "windowmove", fractional_window_id, "-1921", "-108"],
        ["kdotool", "windowsize", fractional_window_id, "615", "1677"],
    ], "a fractional output rect rounds and places in its own space"


def test_piped_kscreen_doctor_color_codes_are_stripped_before_the_rect_is_parsed():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # kscreen-doctor colorizes EVEN when piped (both stacks): the SGR
    # codes must be stripped before the parse.
    colored = (
        b"\x1b[01;32mOutput:\x1b[0;0m 1 Virtual-1\n\t"
        b"\x1b[01;32menabled\x1b[0;0m\n\t"
        b"\x1b[01;32mGeometry:\x1b[0;0m 0,0 1920x1080\n"
    )
    r, seen = geom_runner(screen=colored)
    ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
    assert seen == [
        ["kdotool", "getwindowgeometry", window_id],
        ["kscreen-doctor", "-o"],
        ["kdotool", "windowmove", window_id, "0", "0"],
        ["kdotool", "windowsize", window_id, "640", "1080"],
        ["kdotool", "getwindowgeometry", window_id],
    ], "piped kscreen-doctor color codes are stripped before parsing"


def test_the_screen_read_refuses_unless_exactly_one_output_is_enabled():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # Screen rect refusals: kscreen-doctor answering zero or two enabled
    # outputs must name the single-output invariant, never pick one.
    two = (
        b"Output: 1 DP-1\n\tenabled\n\tGeometry: 0,0 1920x1080\n"
        b"Output: 2 DP-2\n\tenabled\n\tGeometry: 1920,0 2560x1440\n"
    )
    r, seen = geom_runner(screen=two)
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "left-third"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert (
        msg is not None
        and "2 enabled outputs" in msg
        and seen == [["kdotool", "getwindowgeometry", window_id], ["kscreen-doctor", "-o"]]
    ), "two enabled outputs -> RuntimeError naming 2, nothing written"
    zero = b"Output: 1 DP-1\n\tdisabled\n\tGeometry: 0,0 1920x1080\n"
    r, seen = geom_runner(screen=zero)
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "left-third"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert msg is not None and "0 enabled outputs" in msg, (
        "zero enabled outputs -> RuntimeError naming 0"
    )


def test_a_missing_kdotool_names_its_dnf_package_before_focus_is_touched():
    window_id = GEOMETRY_WINDOW_ID
    # Missing tools name the dnf package before the id read; the finder
    # order is kdotool then kscreen-doctor.
    asked: list[str] = []
    f = FakeFinder(("xdotool", "qdbus-qt6"))
    r, _seen = geom_runner()
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "center"),
        None,
        runner=r,
        finder=f,
        focus=lambda: asked.append("f") or window_id,
    )
    assert (
        msg is not None
        and "dnf install kdotool" in msg
        and asked == []
        and f.queries == ["kdotool"]
    ), "missing kdotool -> RuntimeError naming dnf, focus untouched"


def test_a_missing_kscreen_doctor_names_libkscreen_before_any_exec():
    focus = geometry_window_is_active
    f = FakeFinder(ALL[:5])  # every tool except kscreen-doctor
    r, seen = geom_runner()
    msg = raises_msg(
        RuntimeError, ex.run, Cmd("geometry", "center"), None, runner=r, finder=f, focus=focus
    )
    assert (
        msg is not None
        and "dnf install libkscreen" in msg
        and seen == []
        and f.queries == ["kdotool", "kscreen-doctor"]
    ), "missing kscreen-doctor -> RuntimeError naming libkscreen before any exec"


def test_a_nonzero_windowmove_raises_naming_the_tool_target_code_and_stderr():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # A nonzero window op is the house failure: tool, target, code, stderr.
    # The move goes first, so a window that died mid-chain fails there,
    # before anything tries to resize it.
    r, seen = geom_runner(move_rc=1, write_err=b"ERROR: window vanished\n")
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "left-third"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert (
        msg is not None
        and "kdotool" in msg
        and "'left-third'" in msg
        and "exited 1" in msg
        and "window vanished" in msg
        and seen
        == [
            ["kdotool", "getwindowgeometry", window_id],
            ["kscreen-doctor", "-o"],
            ["kdotool", "windowmove", window_id, "0", "0"],
        ]
    ), (
        "nonzero windowmove raises naming kdotool, the target, the code "
        "and the stderr, before any resize"
    )


def test_a_nonzero_windowsize_raises_after_the_move_with_the_same_wording():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    r, seen = geom_runner(size_rc=1, write_err=b"ERROR: window vanished\n")
    msg = raises_msg(
        RuntimeError,
        ex.run,
        Cmd("geometry", "left-third"),
        None,
        runner=r,
        finder=FakeFinder(ALL),
        focus=focus,
    )
    assert (
        msg is not None
        and "exited 1" in msg
        and "window vanished" in msg
        and _writes(seen)
        == [
            ["kdotool", "windowmove", window_id, "0", "0"],
            ["kdotool", "windowsize", window_id, "640", "1080"],
        ]
    ), "nonzero windowsize raises after the move with the same wording"


def test_a_dropped_windowmove_is_caught_by_the_read_back_and_retried_once():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # The read-back is the point of the chain, not a nicety: KWin drops a
    # windowmove that lands in the same burst as a windowsize with exit 0
    # (3 of 12 pairs on the guest). A dropped move is retried
    # once and the verb still lands.
    with zeroed_geometry_settle():
        r, seen = geom_runner(drop_move_times=1)
        ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        assert (
            _writes(seen)
            == [
                ["kdotool", "windowmove", window_id, "0", "0"],
                ["kdotool", "windowsize", window_id, "640", "1080"],
                ["kdotool", "windowmove", window_id, "0", "0"],
            ]
            and sum(1 for a in seen if a[1] == "getwindowgeometry") > 1
        ), (
            "a dropped windowmove is caught by the read-back and retried "
            "once, so the verb still succeeds"
        )


def test_a_dropped_windowsize_is_retried_by_the_read_back_loop():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    with zeroed_geometry_settle():
        r, seen = geom_runner(drop_size_times=1)
        ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        assert _writes(seen) == [
            ["kdotool", "windowmove", window_id, "0", "0"],
            ["kdotool", "windowsize", window_id, "640", "1080"],
            ["kdotool", "windowsize", window_id, "640", "1080"],
        ], "a dropped windowsize is retried the same way"


def test_a_center_placement_retries_with_a_move_and_never_resizes():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # center's verdict is its position alone — it commands no size, so
    # its retry is a move and nothing else, and a center verb never
    # resizes the user's window.
    with zeroed_geometry_settle():
        r, seen = geom_runner(drop_move_times=1)
        ex.run(Cmd("geometry", "center"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        assert _writes(seen) == [
            ["kdotool", "windowmove", window_id, "560", "306"],
            ["kdotool", "windowmove", window_id, "560", "306"],
        ], "center retries with a move only, never a resize"


def test_a_blank_geometry_read_back_is_polled_through_and_the_placement_still_lands():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # kdotool can answer a read-back with NOTHING (guest:
    # the verb died on an empty stdout after the placement had already
    # landed). One blank read is polled through, never taken as a verdict.
    with zeroed_geometry_settle():
        r, seen = geom_runner(blank_read_times=1)
        ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        assert _writes(seen) == [
            ["kdotool", "windowmove", window_id, "0", "0"],
            ["kdotool", "windowsize", window_id, "640", "1080"],
        ], "a blank read-back is polled through and the verb still lands"


def test_a_geometry_read_back_that_never_answers_raises_the_loud_message():
    focus = geometry_window_is_active
    tries = ex._GEOMETRY_SETTLE_TRIES
    # A settle window of nothing but blank reads gives up with the parse's
    # loud message, not a silent pass.
    with zeroed_geometry_settle():
        r, _seen = geom_runner(blank_read_times=1 + tries)
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("geometry", "center"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=focus,
        )
        assert msg is not None and 'no "Geometry: WxH" line' in msg, (
            "a read-back that never answers raises the loud message"
        )


def test_a_move_kwin_keeps_dropping_raises_naming_the_wanted_rect_and_both_reads():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    tries = ex._GEOMETRY_SETTLE_TRIES
    # Retry exhausted -> the loud failure, naming what was asked for and
    # both geometry reads: a silent wrong placement is the failure this
    # lane cannot have, because nothing else can see it.
    with zeroed_geometry_settle():
        r, seen = geom_runner(drop_move_times=1 + tries)
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("geometry", "right-third"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=focus,
        )
        assert (
            msg is not None
            and "could not hold 'right-third' at (1280, 0, 640, 1080)" in msg
            and "read (240, 143, 640, 1080)" in msg
            and "was (240, 143, 800, 468)" in msg
            and _writes(seen)
            == [
                ["kdotool", "windowmove", window_id, "1280", "0"],
                ["kdotool", "windowsize", window_id, "640", "1080"],
                ["kdotool", "windowmove", window_id, "1280", "0"],
            ]
        ), (
            "a move KWin keeps dropping raises with the wanted rect and "
            "the geometry read before and after"
        )


def test_a_read_within_the_tolerance_is_the_placement_the_speaker_asked_for():
    window_id = GEOMETRY_WINDOW_ID
    focus = geometry_window_is_active
    # The tolerance is a rounding allowance, not a pass: 2 px of KWin
    # rounding is the placement the speaker asked for, 3 px is not.
    with zeroed_geometry_settle():
        r, seen = geom_runner(nudge=ex._GEOMETRY_TOLERANCE_PX)
        ex.run(Cmd("geometry", "left-third"), None, runner=r, finder=FakeFinder(ALL), focus=focus)
        assert _writes(seen) == [
            ["kdotool", "windowmove", window_id, "0", "0"],
            ["kdotool", "windowsize", window_id, "640", "1080"],
        ], (
            f"a read {ex._GEOMETRY_TOLERANCE_PX} px off the request is the "
            "same placement — no retry, no raise"
        )


def test_a_read_past_the_tolerance_raises_instead_of_passing_the_placement():
    focus = geometry_window_is_active
    tries = ex._GEOMETRY_SETTLE_TRIES
    with zeroed_geometry_settle():
        r, _seen = geom_runner(nudge=ex._GEOMETRY_TOLERANCE_PX + 1, drop_move_times=1 + tries)
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("geometry", "left-third"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
            focus=focus,
        )
        assert msg is not None and "could not hold 'left-third'" in msg, (
            "a read past the tolerance raises instead of passing"
        )


def test_geometry_is_available_only_with_kdotool_and_kscreen_doctor_present():
    assert ex.available("geometry", finder=FakeFinder(ALL)) == (True, ""), (
        "geometry ok with kdotool + kscreen-doctor present"
    )
    ok, why = ex.available("geometry", finder=FakeFinder(("kdotool",)))
    assert not ok and "kscreen-doctor" in why and "libkscreen" in why, (
        "available(geometry) false without kscreen-doctor, why names libkscreen"
    )


def test_available_geometry_names_the_first_missing_tool_and_probes_in_order():
    ok, why = ex.available("geometry", finder=FakeFinder(()))
    assert not ok and "kdotool" in why, "available(geometry) names the first missing tool"
    assert _queries_after(ex.available, "geometry") == ["kdotool", "kscreen-doctor"], (
        "geometry availability probes kdotool then kscreen-doctor"
    )


# --- 14. the kwin_wayland-only stack gate (`restore`, --------------------


def test_the_wayland_only_gate_refuses_window_restore_when_closed_and_leaves_every_other_shortcut_alone():
    def kde_argv(target):
        r = FakeRunner()
        ex.run(Cmd("kde", target), None, runner=r, finder=FakeFinder(ALL))
        return [c[0] for c in r.calls]

    want = [
        "qdbus-qt6",
        "org.kde.kglobalaccel",
        "/component/kwin",
        "org.kde.kglobalaccel.Component.invokeShortcut",
        "Window Restore",
    ]
    # Gate open (the unwired default): the phrase fires the action the
    # wayland guest registers (Meta+Backspace's internal name).
    assert kde_argv("kwin/Window Restore") == [want], (
        "restore fires invokeShortcut kwin/Window Restore with the gate open"
    )

    ex.set_wayland_only_allowed(False)
    try:
        r = FakeRunner()
        msg = raises_msg(
            RuntimeError,
            ex.run,
            Cmd("kde", "kwin/Window Restore"),
            None,
            runner=r,
            finder=FakeFinder(ALL),
        )
        assert (
            msg is not None
            and "kwin_wayland-only" in msg
            and "Window Restore" in msg
            and r.calls == []
        ), "gate closed: RuntimeError naming the wayland-only action, nothing exec'd"
        # The gate is per-target: every other kde row is untouched —
        # including the maximize toggle that X11 users fall back to.
        assert kde_argv("kwin/Window Maximize") == [[*want[:-1], "Window Maximize"]], (
            "gate closed: kwin/Window Maximize still fires"
        )
        assert kde_argv("ksmserver/Lock Session") == [
            [
                "qdbus-qt6",
                "org.kde.kglobalaccel",
                "/component/ksmserver",
                "org.kde.kglobalaccel.Component.invokeShortcut",
                "Lock Session",
            ]
        ], "gate closed: a different component still fires"
    finally:
        ex.set_wayland_only_allowed(True)
    assert ex._wayland_only_allowed and kde_argv("kwin/Window Restore") == [want], (
        "gate reopens (daemon default)"
    )


def test_an_unresolvable_multi_window_app_refuses_by_naming_the_missing_window_instead_of_walking_a_wrong_one():
    """: when the walk cannot tell which
    window of a multi-window app is the speaker's, it walks NOTHING and the
    callers say so — an honest refusal, never a wrong pool and never the
    generic 'nothing matches that name' sentence."""

    class RefusingHub:
        """The hub's refusal shape: empty pool, every frame row
        `no-window-match` (what atspi.py's chooser returns when several
        windows, no states and a caption naming none of them line up)."""

        aliases: ClassVar[dict] = {}
        reason = ""

        @property
        def capture_state(self):
            rows = [
                {
                    "name": "!Russian — Dolphin",
                    "walked": False,
                    "reason": "no-window-match",
                    "title": "no-match",
                },
                {
                    "name": "Home — Dolphin",
                    "walked": False,
                    "reason": "no-window-match",
                    "title": "no-match",
                },
            ]
            return types.SimpleNamespace(
                value=atspi.AtspiValid(
                    atspi.AtspiSnapshot(frames=tuple(rows), trace={"frames": rows})
                )
            )

    def refuse(sub: str):
        trace = {}
        err = io.StringIO()
        exc = None
        with contextlib.redirect_stderr(err):
            try:
                ex.run(Cmd("atspi", sub), "dolphin", hub=RefusingHub(), arg="ok", trace=trace)
            except Exception as e:
                exc = e
        return exc, err.getvalue(), trace

    exc, _log, tr = refuse("click")
    assert (
        exc is not None
        and "nothing was walked" in str(exc)
        and tr.get("verdict") == "NONE"
        and tr.get("detail") == "no window match"
    ), (
        "the refusal says nothing was walked and the capture names the "
        "missing window, not an empty app"
    )
    assert exc is not None and "matches that name" not in str(exc), (
        "the refusal never blames the name it was given"
    )
    exc, _log, tr = refuse("show_numbers")
    assert (
        exc is not None
        and "no chips were drawn" in str(exc)
        and tr.get("detail") == "no window match"
    ), "'show numbers' on an unidentified window draws no chips and says why"

    class EmptyHub(RefusingHub):
        """The OTHER empty-pool case, unchanged: the app is on the bus and
        was walked, it simply has nothing actionable."""

        @property
        def capture_state(self):
            rows = [
                {
                    "name": "Solo — Dolphin",
                    "walked": True,
                    "reason": "active-title",
                    "title": "matched",
                }
            ]
            return types.SimpleNamespace(
                value=atspi.AtspiValid(
                    atspi.AtspiSnapshot(frames=tuple(rows), trace={"frames": rows})
                )
            )

    trace = {}
    err = io.StringIO()
    exc = None
    with contextlib.redirect_stderr(err):
        try:
            ex.run(Cmd("atspi", "click"), "dolphin", hub=EmptyHub(), arg="ok", trace=trace)
        except Exception as e:
            exc = e
    assert (
        exc is not None
        and "nothing clickable in dolphin matches" in str(exc)
        and trace.get("detail") != "no window match"
    ), "an empty-but-walked app keeps today's sentence"
