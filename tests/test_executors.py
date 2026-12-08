#!/usr/bin/env python
"""tests/test_executors.py — keys/kde/launch/move_window executors and the
atspi click policy (VS-25.1 Return-to-open), headless proof.

Executors are the tail of the router pipeline (DESIGN.md pipeline 7). The
runner/finder seams let this test prove exact argv, per-app target overrides,
the kde fallback order and the failure messages without an X session, without
execing anything, and without any binary present.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.executors as ex
from voicectl import atspi

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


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

    def __init__(self, returncode: int = 0, error: Exception | None = None,
                 stderr: bytes = b""):
        self.calls: list[tuple[list[str], dict]] = []
        self.returncode = returncode
        self.error = error
        self.stderr = stderr

    def __call__(self, argv, timeout=None, capture_output=False):
        self.calls.append((list(argv), {"timeout": timeout,
                                        "capture_output": capture_output}))
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(returncode=self.returncode,
                                     stdout=b"", stderr=self.stderr)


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
    """VirtualKeyboard stand-in (VS-14): records every chord handed to
    send(); the uinput keys path must touch nothing else."""

    def __init__(self):
        self.sent: list[str] = []

    def send(self, target: str) -> None:
        self.sent.append(target)


ALL = ("xdotool", "kdotool", "qdbus-qt6", "qdbus6", "qdbus", "systemd-run")


# --- 1. keys argv ------------------------------------------------------------

def t_keys():
    r = FakeRunner()
    out = ex.run(Cmd("keys", "Shift+Prior"), None, runner=r, finder=FakeFinder(ALL))
    check("clean keys run returns None", out is None)
    check("keys argv is [xdotool key target]",
          r.calls == [(["xdotool", "key", "Shift+Prior"],
                       {"timeout": ex._RUN_TIMEOUT_S, "capture_output": True})])
    check("runner guarded by timeout and captured output",
          r.calls[0][1]["timeout"] > 0 and r.calls[0][1]["capture_output"])


# --- 2. launch argv (shlex split, never a shell) ------------------------------

def t_launch():
    r = FakeRunner()
    f = FakeFinder(())
    ex.run(Cmd("launch", "open my app"), None, runner=r, finder=f)
    check("launch target shlex-splits to argv",
          r.calls[0][0] == ["systemd-run", "--user", "--collect", "--",
                            "open", "my", "app"])
    check("launch needs no binary probe (systemd-run always present)",
          f.queries == [])
    r2 = FakeRunner()
    ex.run(Cmd("launch", "bash -c 'echo hi there'"), None,
           runner=r2, finder=FakeFinder(()))
    check("quoted words survive shlex as single argv entries",
          r2.calls[0][0] == ["systemd-run", "--user", "--collect", "--",
                             "bash", "-c", "echo hi there"])


# --- 3. per-app target overrides ----------------------------------------------

def t_overrides():
    def argv_of(cmd, app, action="keys"):
        r = FakeRunner()
        ex.run(cmd, app, runner=r, finder=FakeFinder(ALL))
        return r.calls[0][0]

    cmd = Cmd("keys", "Prior", {"konsole": "Shift+Next"})
    check("known class uses its override (case-insensitive class)",
          argv_of(cmd, "Konsole") == ["xdotool", "key", "Shift+Next"])
    check("unknown class keeps the global target",
          argv_of(cmd, "firefox") == ["xdotool", "key", "Prior"])
    check("no app class keeps the global target",
          argv_of(cmd, None) == ["xdotool", "key", "Prior"])
    kde = Cmd("kde", "kwin/Overview", {"plasmashell": "kwin/Grid View"})
    check("kde resolves overrides too",
          argv_of(kde, "plasmashell")
          == ["qdbus-qt6", "org.kde.kglobalaccel", "/component/kwin",
              "org.kde.kglobalaccel.Component.invokeShortcut", "Grid View"])
    launch = Cmd("launch", "firefox", {"konsole": "xterm"})
    check("launch resolves overrides too",
          argv_of(launch, "konsole")[-2:] == ["--", "xterm"])


# --- 4. kde tool chain and target contract --------------------------------------

def t_kde_fallback():
    def kde_argv(present, target="kwin/Overview"):
        r = FakeRunner()
        ex.run(Cmd("kde", target), None, runner=r, finder=FakeFinder(present))
        return r.calls[0][0]

    kga = ["org.kde.kglobalaccel", "/component/kwin",
           "org.kde.kglobalaccel.Component.invokeShortcut"]
    check("qdbus-qt6 (the Fedora binary name) preferred even when kdotool "
          "is present (kdotool has no shortcut command and must never be "
          "tried for shortcuts)",
          kde_argv(ALL) == ["qdbus-qt6", *kga, "Overview"])
    check("no qdbus-qt6 -> qdbus6 invokeShortcut",
          kde_argv(("kdotool", "qdbus6", "qdbus"))
          == ["qdbus6", *kga, "Overview"])
    check("no qdbus6 -> qdbus invokeShortcut",
          kde_argv(("kdotool", "qdbus")) == ["qdbus", *kga, "Overview"])
    check("kdotool alone is NOT a kde shortcut tool -> RuntimeError naming "
          "qdbus + dnf, nothing exec'd",
          _raises(RuntimeError, Cmd("kde", "kwin/Overview"), ("kdotool",)))
    msg = raises_msg(RuntimeError, ex.run, Cmd("kde", "kwin/Overview"), None,
                     runner=FakeRunner(), finder=FakeFinder(()))
    check("no kde tool at all -> RuntimeError naming qdbus + dnf",
          msg is not None and "qdbus" in msg and "dnf" in msg)
    ok, why = ex.available("kde", finder=FakeFinder(()))
    check("available(kde) false when none present, names qdbus",
          not ok and "qdbus" in why)

    for bad in ("overview", "/Overview", "kwin/", ""):
        msg = raises_msg(ValueError, ex.run, Cmd("kde", bad), None,
                         runner=FakeRunner(), finder=FakeFinder(ALL))
        check(f"kde target {bad!r} rejected before exec with the exact "
              "component/name contract",
              msg is not None and "<component>/<shortcut name>" in msg)


def _raises(exc: type, cmd, present) -> bool:
    r = FakeRunner()
    try:
        ex.run(cmd, None, runner=r, finder=FakeFinder(present))
    except exc:
        return r.calls == []
    return False


# --- 5. failure honesty ----------------------------------------------------------

def t_failures():
    r = FakeRunner(returncode=3)
    msg = raises_msg(RuntimeError, ex.run, Cmd("keys", "Shift+Prior"), None,
                     runner=r, finder=FakeFinder(ALL))
    check("nonzero exit -> RuntimeError naming tool, target, code",
          msg is not None and "xdotool" in msg and "3" in msg
          and "Shift+Prior" in msg)

    r = FakeRunner(returncode=1, stderr=b"No such method 'invokeShortcut'\n")
    msg = raises_msg(RuntimeError, ex.run, Cmd("kde", "kwin/Overview"), None,
                     runner=r, finder=FakeFinder(ALL))
    check("kde nonzero exit names qdbus-qt6, target, code and quotes the "
          "tool's stderr (the only name-typo vs dead-bus diagnostic)",
          msg is not None and "qdbus-qt6" in msg and "'kwin/Overview'" in msg
          and "exited 1" in msg and "No such method" in msg)

    msg = raises_msg(RuntimeError, ex.run, Cmd("keys", "Prior"), None,
                     runner=FakeRunner(error=FileNotFoundError("xdotool")),
                     finder=FakeFinder(ALL))
    check("vanished binary -> RuntimeError names the dnf package",
          msg is not None and "dnf install xdotool" in msg)

    msg = raises_msg(RuntimeError, ex.run, Cmd("launch", "xterm"), None,
                     runner=FakeRunner(error=FileNotFoundError("systemd-run")),
                     finder=FakeFinder(()))
    check("vanished systemd-run -> RuntimeError names systemd",
          msg is not None and "dnf" in msg and "systemd" in msg)

    r = FakeRunner()
    msg = raises_msg(RuntimeError, ex.run, Cmd("keys", "Prior"), None,
                     runner=r, finder=FakeFinder(("kdotool",)))
    check("missing xdotool -> RuntimeError before exec, names dnf",
          msg is not None and "dnf" in msg and r.calls == [])


# --- 6. unknown action -------------------------------------------------------------

def t_unknown_action():
    msg = raises_msg(ValueError, ex.run, Cmd("teleport", "now"), None,
                     runner=FakeRunner(), finder=FakeFinder(ALL))
    check("run(unknown action) -> ValueError", msg is not None)
    check("available(unknown action) -> ValueError",
          raises_msg(ValueError, ex.available, "teleport") is not None)


# --- 7. available() with a fake finder -----------------------------------------------

def t_available():
    check("keys ok with xdotool present",
          ex.available("keys", finder=FakeFinder(("xdotool",))) == (True, ""))
    ok, why = ex.available("keys", finder=FakeFinder(()))
    check("keys false without xdotool, why names dnf",
          not ok and "xdotool" in why and "dnf" in why)
    check("keys availability probes only xdotool",
          _queries_after(ex.available, "keys") == ["xdotool"])
    check("kde ok on qdbus6 alone",
          ex.available("kde", finder=FakeFinder(("qdbus6",))) == (True, ""))
    check("kde ok on qdbus-qt6 alone (the name Fedora actually installs)",
          ex.available("kde", finder=FakeFinder(("qdbus-qt6",)))
          == (True, ""))
    check("launch always ok, even with nothing installed",
          ex.available("launch", finder=FakeFinder(())) == (True, ""))


def _queries_after(fn, *args, present=ALL):
    f = FakeFinder(present)
    fn(*args, finder=f)
    return f.queries


# --- 8. import purity -----------------------------------------------------------------

def t_import_purity():
    saved = os.environ.pop("DISPLAY", None)
    try:
        importlib.reload(ex)  # cold re-import: no X import, no binary probe
        ok, why = True, ""
    except Exception as e:  # the reload raising IS the failure
        ok, why = False, f": {e}"
    finally:
        if saved is not None:
            os.environ["DISPLAY"] = saved
    check("module re-imports with no DISPLAY (no X, no binary probes)" + why, ok)


# --- 9. key delivery backends (VS-14) ------------------------------------------------

def t_backends():
    kb, r, f = FakeKeyboard(), FakeRunner(), FakeFinder(ALL)
    ex.run(Cmd("keys", "Prior"), None, runner=r, finder=f,
           backend="uinput", keyboard=kb)
    check("uinput keys path sends the resolved target once",
          kb.sent == ["Prior"])
    check("uinput keys path execs nothing and probes no binary",
          r.calls == [] and f.queries == [])
    kb = FakeKeyboard()
    ex.run(Cmd("keys", "Prior", {"konsole": "Shift+Next"}), "Konsole",
           runner=FakeRunner(), finder=FakeFinder(()),
           backend="uinput", keyboard=kb)
    check("per-app `in` override resolves before a uinput send too",
          kb.sent == ["Shift+Next"])
    msg = raises_msg(RuntimeError, ex.run, Cmd("keys", "Prior"), None,
                     runner=FakeRunner(), finder=FakeFinder(()),
                     backend="uinput")
    check("uinput keys without a keyboard -> RuntimeError naming the "
          "wiring bug (never a dnf message)",
          msg is not None and "keyboard" in msg and "dnf" not in msg)

    r = FakeRunner()
    ex.run(Cmd("keys", "Shift+Prior"), None, runner=r, finder=FakeFinder(ALL))
    check("default backend keeps the xdotool argv path exactly",
          r.calls[0][0] == ["xdotool", "key", "Shift+Prior"])
    r = FakeRunner()
    ex.run(Cmd("kde", "kwin/Overview"), None, runner=r,
           finder=FakeFinder(ALL), backend="uinput")
    check("kde path is backend-independent: same qdbus-qt6 argv",
          r.calls[0][0] == ["qdbus-qt6", "org.kde.kglobalaccel",
                            "/component/kwin",
                            "org.kde.kglobalaccel.Component.invokeShortcut",
                            "Overview"])

    def bad_run():
        ex.run(Cmd("keys", "Prior"), None, runner=FakeRunner(),
               finder=FakeFinder(ALL), backend="wayland")

    def bad_available():
        ex.available("keys", finder=FakeFinder(ALL), backend="wayland")

    for name, call in (("run", bad_run), ("available", bad_available)):
        msg = raises_msg(ValueError, call)
        check(f"{name} rejects a typo'd backend naming BACKENDS + "
              "[delivery].backend",
              msg is not None and "xdotool" in msg and "uinput" in msg
              and "[delivery].backend" in msg)

    ok, why = ex.available("keys", finder=FakeFinder(()), backend="uinput",
                           access=lambda path, mode: True)
    check("keys+uinput ready when /dev/uinput is writable, no binary needed",
          ok and why == "")
    ok, why = ex.available("keys", finder=FakeFinder(ALL), backend="uinput",
                           access=lambda path, mode: False)
    check("keys+uinput false when device not writable, why names the "
          "installer script",
          not ok and "install-uinput-rule.sh" in why)


# --- 10. move_window (VS-31) -----------------------------------------------------

def t_move_window():
    WID = "{1b2a3c4d-0000-0000-0000-000000000003}"
    asked: list[str] = []

    def focus():
        asked.append("focus")
        return WID

    # The id is opaque: kdotool's space is KWin's internalId, and the
    # executor must pass whatever the focus helper answers through verbatim.
    r = FakeRunner()
    f = FakeFinder(ALL)
    ex.run(Cmd("move_window", "3"), None, runner=r, finder=f, focus=focus)
    check("move argv is [kdotool set_desktop_for_window <id> <n>] "
          "— spoken three is argv three, id verbatim",
          r.calls == [(["kdotool", "set_desktop_for_window", WID, "3"],
                       {"timeout": ex._RUN_TIMEOUT_S,
                        "capture_output": True})])
    check("move_window probes only kdotool and asks focus once",
          f.queries == ["kdotool"] and asked == ["focus"])

    # No focus injected: the id comes from kdotool itself, one argv-only
    # subprocess through the same runner (KWin's internalId is the only id
    # kdotool's window actions match, so the id must come from kdotool).
    seen: list[list[str]] = []

    def live_runner(argv, timeout=None, capture_output=False):
        seen.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout=b"{id-active}\n",
                                     stderr=b"")

    ex.run(Cmd("move_window", "1"), None, runner=live_runner,
           finder=FakeFinder(ALL))
    check("without focus the id is read live with kdotool getactivewindow "
          "first, then applied",
          seen == [["kdotool", "getactivewindow"],
                   ["kdotool", "set_desktop_for_window", "{id-active}",
                    "1"]])

    # Out-of-range / unparseable N: ValueError per the router contract
    # (loud, consumed, no paste fallback) BEFORE anything is asked or exec'd.
    asked.clear()
    for bad in ("11", "0", "banana"):
        r = FakeRunner()
        msg = raises_msg(ValueError, ex.run, Cmd("move_window", bad), None,
                         runner=r, finder=FakeFinder(ALL), focus=focus)
        check(f"move_window target {bad!r} rejected with the 1..10 contract, "
              "focus untouched, nothing exec'd",
              msg is not None and "1..10" in msg and r.calls == []
              and asked == [])

    # No active window id: RuntimeError, nothing exec'd (both the injected
    # answer and the live read — the default FakeRunner answers stdout=b"",
    # which is exactly how a live kdotool with nothing active lands).
    r = FakeRunner()
    msg = raises_msg(RuntimeError, ex.run, Cmd("move_window", "2"), None,
                     runner=r, finder=FakeFinder(ALL),
                     focus=lambda: None)
    check("focus answers None -> RuntimeError naming the active window, "
          "nothing exec'd",
          msg is not None and "active window" in msg and r.calls == [])
    r = FakeRunner()
    msg = raises_msg(RuntimeError, ex.run, Cmd("move_window", "2"), None,
                     runner=r, finder=FakeFinder(ALL))
    check("live id read empty -> RuntimeError, the id read is the only "
          "subprocess attempted",
          msg is not None and "active window" in msg
          and [c[0] for c in r.calls] == [["kdotool", "getactivewindow"]])

    msg = raises_msg(RuntimeError, ex.run, Cmd("move_window", "2"), None,
                     runner=FakeRunner(error=FileNotFoundError("kdotool")),
                     finder=FakeFinder(ALL))
    check("vanished kdotool during the id read -> RuntimeError naming the "
          "dnf package", msg is not None and "dnf install kdotool" in msg)

    msg = raises_msg(RuntimeError, ex.run, Cmd("move_window", "2"), None,
                     runner=FakeRunner(), finder=FakeFinder(("xdotool",)),
                     focus=focus)
    check("missing kdotool -> RuntimeError naming dnf before exec, focus "
          "not even consulted",
          msg is not None and "dnf" in msg and asked == [])

    r = FakeRunner(returncode=1,
                   stderr=b"ERROR: Invalid desktop number 11\n")
    msg = raises_msg(RuntimeError, ex.run, Cmd("move_window", "4"), None,
                     runner=r, finder=FakeFinder(ALL), focus=focus)
    check("kdotool nonzero exit names kdotool, the target, the code and "
          "quotes the tool's stderr",
          msg is not None and "kdotool" in msg and "'4'" in msg
          and "exited 1" in msg and "Invalid desktop number" in msg)

    check("move_window ok with kdotool present",
          ex.available("move_window", finder=FakeFinder(("kdotool",)))
          == (True, ""))
    ok, why = ex.available("move_window", finder=FakeFinder(()))
    check("available(move_window) false without kdotool, why names dnf",
          not ok and "kdotool" in why and "dnf" in why)
    check("move_window availability probes only kdotool",
          _queries_after(ex.available, "move_window") == ["kdotool"])


# --- 11. the atspi selection click and its gated Return (VS-25.1) --------------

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
        self.count_calls: list[str] = []
        self.focus_calls: list[str] = []

    def interactive(self, app_name, trace=None, active_title=None):
        return [self.node]

    def activate(self, node, verb=None):
        if self.fire == "refuse":
            raise atspi.DestructiveActionError(node.name, "action 'Delete'")
        self.activated.append(node.name)
        return self.fire

    def selection_state(self, node):
        self.count_calls.append(node.name)
        return self.count

    def focus(self, node):
        self.focus_calls.append(node.name)
        return self.focus_ok


class BreakingKeyboard:
    """A keyboard whose press raises — the lane must report it, not die."""

    def send(self, target):
        raise RuntimeError("device destroyed")


def open_lane(count=1, focus_ok=True, keyboard=True, fire="Selection",
              role="list item", name="photo.jpg"):
    """One `click <name>` through the REAL executor onto a hub with the
    given open-lane answers; (exception or None, stderr, trace, hub, kb).
    keyboard=True wires a FakeKeyboard, False passes keyboard=None (the
    xdotool delivery backend), anything else is the object handed to run."""
    node = atspi.UINode(name, role, (), "layered pane", object())
    hub = PolicyHub(node, count=count, focus_ok=focus_ok, fire=fire)
    kb = FakeKeyboard() if keyboard is True else (None if keyboard is False
                                                  else keyboard)
    trace: dict = {}
    err = io.StringIO()
    exc = None
    with contextlib.redirect_stderr(err):
        try:
            ex.run(Cmd("atspi", "click"), "dolphin", hub=hub, arg=name,
                   trace=trace, keyboard=kb)
        except Exception as e:
            exc = e
    return exc, err.getvalue(), trace, hub, kb


def t_atspi_open_policy():
    """VS-25.1 (owner ruling: the Return lane "will not fire unless you're
    certain that only one item is selected"): a selection click on a LIST
    ROW presses Return only on count == 1 + a focusable row + a wired
    keyboard; every other case skips with its reason on the line and in
    the trace, and the blocklist still refuses before any of it."""
    exc, log, tr, hub, kb = open_lane()
    check("count 1 + focusable + keyboard: Return pressed exactly once",
          exc is None and kb.sent == ["Return"]
          and hub.focus_calls == ["photo.jpg"])
    check("the clicked line extends with the opening",
          "clicked 'photo.jpg' (list item) via Selection [layered pane]; "
          "opened with Return" in log)
    check("the trace records the firing: count, key, no note, FIRED",
          tr["selection_count"] == 1 and tr["key"] == "Return"
          and tr["open_note"] is None and tr["verdict"] == "FIRED"
          and tr["action"] == "Selection")

    exc, log, tr, hub, kb = open_lane(count=2)
    check("two selected: no key, the exact skip reason on the line",
          exc is None and kb.sent == [] and hub.focus_calls == []
          and "; open skipped: 2 items selected" in log)
    check("the trace says 2, no key, the reason — and FIRED anyway",
          tr["selection_count"] == 2 and tr["key"] is None
          and tr["open_note"] == "2 items selected"
          and tr["verdict"] == "FIRED")

    exc, log, tr, hub, kb = open_lane(count=None)
    check("an unreadable count BLOCKS the key — never a guessed 1",
          exc is None and kb.sent == [] and hub.focus_calls == []
          and "; open skipped: selection count unreadable" in log)
    check("the trace keeps the null, not a stand-in number",
          tr["selection_count"] is None
          and tr["open_note"] == "selection count unreadable")

    exc, log, tr, hub, kb = open_lane(focus_ok=False)
    check("a row the toolkit will not focus never gets the key",
          exc is None and kb.sent == []
          and hub.focus_calls == ["photo.jpg"]
          and "; open skipped: row not focusable" in log)
    check("the trace names the focus gate",
          tr["key"] is None and tr["open_note"] == "row not focusable")

    exc, log, tr, hub, kb = open_lane(keyboard=False)
    check("no keyboard wired: the selection still fires, the key skips",
          exc is None and hub.activated == ["photo.jpg"]
          and "; open skipped: no keyboard" in log)
    check("the trace names the missing keyboard",
          tr["open_note"] == "no keyboard" and tr["key"] is None
          and tr["verdict"] == "FIRED")

    exc, log, tr, hub, kb = open_lane(keyboard=BreakingKeyboard())
    check("a keyboard that raises is a reported skip, not a crash",
          exc is None and "; open skipped: keyboard raised RuntimeError: "
          "device destroyed" in log and tr["verdict"] == "FIRED")

    exc, log, tr, hub, kb = open_lane(role="page tab")
    check("a page tab never reaches the readback or the key",
          exc is None and hub.count_calls == [] and kb.sent == []
          and "; open" not in log and "; opened" not in log)
    check("and the trace carries no open-lane keys at all",
          not {"selection_count", "key", "open_note"} & set(tr))

    exc, log, tr, hub, kb = open_lane(role="table cell")
    check("a table cell never reaches them either (Enter edits cells)",
          exc is None and hub.count_calls == [] and kb.sent == [])

    exc, log, tr, hub, kb = open_lane(fire="Press")
    check("a real Action click is untouched by the open lane",
          exc is None and hub.count_calls == [] and kb.sent == []
          and "; opened" not in log and tr["verdict"] == "FIRED")

    exc, log, tr, hub, kb = open_lane(fire="refuse")
    check("the blocklist still preempts everything: refuse raises before "
          "the readback, the focus or the key",
          isinstance(exc, atspi.DestructiveActionError)
          and hub.count_calls == [] and hub.focus_calls == []
          and kb.sent == [] and not {"key", "open_note"} & set(tr)
          and tr["verdict"] == "REFUSED")


# --- media play/pause lane (VS-30) -------------------------------------------

class BusRunner:
    """Session-bus stand-in for the media lane: answers ListNames with
    `names`, the PlayPause call with toggle_rc, everything else (the
    fallback keysym argv) with success. Records every argv so the test can
    prove the keysym never rode alongside."""

    def __init__(self, names: str, toggle_rc: int = 0, list_rc: int = 0):
        self.names = names
        self.toggle_rc = toggle_rc
        self.list_rc = list_rc
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout=None, capture_output=False):
        self.calls.append(list(argv))
        if argv[-1] == "org.freedesktop.DBus.ListNames":
            return types.SimpleNamespace(
                returncode=self.list_rc,
                stdout=self.names.encode() if not self.list_rc else b"",
                stderr=b"bus down" if self.list_rc else b"")
        if argv[-1] == "org.mpris.MediaPlayer2.Player.PlayPause":
            return types.SimpleNamespace(
                returncode=self.toggle_rc, stdout=b"",
                stderr=b"player died" if self.toggle_rc else b"")
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


def t_media_lane():
    MPV = "org.mpris.MediaPlayer2.mpv"
    CLEM = "org.mpris.MediaPlayer2.clementine"
    names = f"org.kde.kglobalaccel {MPV} {CLEM}"

    def run_media(cmd, app, bus, present=ALL, backend="xdotool", kb=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ex.run(cmd, app, runner=bus, finder=FakeFinder(present),
                   backend=backend, keyboard=kb)
        return bus.calls, err.getvalue()

    # 1. Focused player owned by the focused app: PlayPause rides the bus,
    #    the keysym never fires (xdotool backend).
    bus = BusRunner(names)
    calls, out = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("focused player: exactly ListNames + PlayPause, no keysym",
          len(calls) == 2
          and calls[0][0] == "qdbus-qt6"
          and calls[0][-1] == "org.freedesktop.DBus.ListNames"
          and calls[1] == ["qdbus-qt6", MPV, "/org/mpris/MediaPlayer2",
                           "org.mpris.MediaPlayer2.Player.PlayPause"]
          and out.strip().endswith(f"focused player {MPV}"))

    # 2. Reverse-DNS identity resolves to the short service name.
    bus = BusRunner(names)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "org.kde.clementine",
                         bus)
    check("short-name identity hits its player (org.kde.clementine -> "
          "clementine)", len(calls) == 2 and calls[1][1] == CLEM)

    # 3. No player for the focused app: the keysym path runs unchanged.
    bus = BusRunner(names)
    calls, _ = run_media(Cmd("keys", "Prior"), "firefox", bus)
    bus = BusRunner("org.kde.kglobalaccel only")
    calls, out = run_media(Cmd("keys", "XF86AudioPlay"), "firefox", bus)
    check("no matching player -> plain xdotool keysym fallback",
          len(calls) == 2 and calls[1] == ["xdotool", "key", "XF86AudioPlay"]
          and "media" not in out)

    # 4. uinput backend keeps the same two answers.
    bus = BusRunner(names)
    kb = FakeKeyboard()
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus,
                         backend="uinput", kb=kb)
    check("uinput + focused player: bus route, virtual key stays quiet",
          calls[1][1] == MPV and kb.sent == [])
    bus = BusRunner("nothing")
    kb = FakeKeyboard()
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus,
                         backend="uinput", kb=kb)
    check("uinput + no player: keysym through the virtual keyboard",
          len(calls) == 1 and kb.sent == ["XF86AudioPlay"])

    # 5. No qdbus anywhere: zero bus calls, keysym unchanged.
    bus = BusRunner(names)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus,
                         present=("xdotool", "systemd-run"))
    check("no qdbus tool: lane never speaks, keysym fires",
          calls == [["xdotool", "key", "XF86AudioPlay"]])

    # 6. Bus errors answer honestly and still deliver the keysym.
    bus = BusRunner(names, list_rc=1)
    calls, out = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("ListNames failure: named stderr line, then keysym",
          len(calls) == 2 and "ListNames exited 1" in out
          and calls[1] == ["xdotool", "key", "XF86AudioPlay"])
    bus = BusRunner(names, toggle_rc=1)
    calls, out = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("dead player at PlayPause time: named stderr line, then keysym",
          len(calls) == 3 and "player died" in out
          and calls[2] == ["xdotool", "key", "XF86AudioPlay"])

    # 7. Every other keys command spends zero bus calls; no identity is the
    #    no-identity fast path even for the media keysym.
    bus = BusRunner(names)
    calls, _ = run_media(Cmd("keys", "Return"), "mpv", bus)
    check("non-media keys target never probes the bus",
          calls == [["xdotool", "key", "Return"]])
    bus = BusRunner(names)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), None, bus)
    check("no focused identity: keysym straight away",
          calls == [["xdotool", "key", "XF86AudioPlay"]])

    # 8. Flatpak players (the host's real MPV): the service keeps the app
    #    id's mixed case (org.mpris.MediaPlayer2.io.mpv.Mpv) while the
    #    identity cache lower-cases the push — an exact case-sensitive
    #    compare once declined the flatpak player and the keysym went to
    #    Plasma instead (the unfixed VS-30 symptom, host 2026-12-08).
    FLAT = "org.mpris.MediaPlayer2.io.mpv.Mpv"
    bus = BusRunner(FLAT)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv", bus)
    check("flatpak service: lower-cased identity hits the mixed-case name",
          len(calls) == 2 and calls[1][1] == FLAT)
    bus = BusRunner(FLAT)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv.desktop",
                         bus)
    check("desktopFileName push (.desktop suffix) routes too",
          len(calls) == 2 and calls[1][1] == FLAT)
    bus = BusRunner(f"org.mpris.MediaPlayer2.audacious {FLAT}")
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv", bus)
    check("several players: the identity's own service wins",
          len(calls) == 2 and calls[1][1] == FLAT)
    both = f"{MPV} {FLAT}"
    bus = BusRunner(both)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv", bus)
    check("rpm + flatpak mpv both up, flatpak window focused -> flatpak",
          len(calls) == 2 and calls[1][1] == FLAT)
    bus = BusRunner(both)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("rpm + flatpak mpv both up, rpm window focused -> rpm",
          len(calls) == 2 and calls[1][1] == MPV)

    # 9. The real flatpak shape, measured on the wayland guest 2026-12-08
    #    (io.mpv.Mpv 0.42): the registered name carries a random instance
    #    suffix — org.mpris.MediaPlayer2.mpv.instance-wubzCWdq — and the
    #    pushed identity is the lower-cased app id "io.mpv.mpv". Matching
    #    is on the base before ".instance-".
    INST = "org.mpris.MediaPlayer2.mpv.instance-wubzCWdq"
    bus = BusRunner(INST)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv", bus)
    check("instance-suffixed flatpak name: app-id identity routes",
          len(calls) == 2 and calls[1][1] == INST)
    bus = BusRunner(INST)
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("instance-suffixed name: short identity routes too",
          len(calls) == 2 and calls[1][1] == INST)
    bus = BusRunner(f"org.mpris.MediaPlayer2.io.vlc.instance-aB1 {INST}")
    calls, _ = run_media(Cmd("keys", "XF86AudioPlay"), "mpv", bus)
    check("another app's instance name is not a match (base must equal)",
          len(calls) == 2 and calls[1][1] == INST)
    both_i = f"{MPV} {INST}"
    bus = BusRunner(both_i)
    calls, out = run_media(Cmd("keys", "XF86AudioPlay"), "io.mpv.mpv", bus)
    check("rpm + flatpak mpv both up: plain-name priority documented "
          "(short candidate takes the exact plain name; the flatpak "
          "window's press then reaches the plain-mpv player)",
          len(calls) == 2 and calls[1][1] == MPV
          and f"focused player {MPV}" in out)


for test in (t_keys, t_launch, t_overrides, t_kde_fallback, t_failures,
             t_unknown_action, t_available, t_import_purity, t_backends,
             t_move_window, t_atspi_open_policy, t_media_lane):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
