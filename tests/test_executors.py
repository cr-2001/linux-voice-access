#!/usr/bin/env python
"""tests/test_executors.py — keys/kde/launch executors, headless proof.

Executors are the tail of the router pipeline (DESIGN.md pipeline 7). The
runner/finder seams let this test prove exact argv, per-app target overrides,
the kde fallback order and the failure messages without an X session, without
execing anything, and without any binary present.
"""
from __future__ import annotations

import importlib
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.executors as ex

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

    def __init__(self, returncode: int = 0, error: Exception | None = None):
        self.calls: list[tuple[list[str], dict]] = []
        self.returncode = returncode
        self.error = error

    def __call__(self, argv, timeout=None, capture_output=False):
        self.calls.append((list(argv), {"timeout": timeout,
                                        "capture_output": capture_output}))
        if self.error is not None:
            raise self.error
        return types.SimpleNamespace(returncode=self.returncode,
                                     stdout=b"", stderr=b"")


class FakeFinder:
    """shutil.which stand-in: present names resolve, anything else is None.
    .queries proves exactly which binaries a call probed."""

    def __init__(self, present):
        self.present = set(present)
        self.queries: list[str] = []

    def __call__(self, name: str) -> str | None:
        self.queries.append(name)
        return f"/usr/bin/{name}" if name in self.present else None


ALL = ("xdotool", "kdotool", "qdbus6", "qdbus", "systemd-run")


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
    kde = Cmd("kde", "Overview", {"plasmashell": "Show Desktop"})
    check("kde resolves overrides too",
          argv_of(kde, "plasmashell") == ["kdotool", "shortcut", "Show Desktop"])
    launch = Cmd("launch", "firefox", {"konsole": "xterm"})
    check("launch resolves overrides too",
          argv_of(launch, "konsole")[-2:] == ["--", "xterm"])


# --- 4. kde fallback order ------------------------------------------------------

def t_kde_fallback():
    def kde_argv(present):
        r = FakeRunner()
        ex.run(Cmd("kde", "overview"), None, runner=r, finder=FakeFinder(present))
        return r.calls[0][0]

    kga = ["org.kde.KGlobalAccel", "/Modules/org/kde/kglobalaccel", "invokeShortcut"]
    check("kdotool preferred when present",
          kde_argv(ALL) == ["kdotool", "shortcut", "overview"])
    check("no kdotool -> qdbus6 invokeShortcut",
          kde_argv(("qdbus6", "qdbus")) == ["qdbus6", *kga, "overview"])
    check("no qdbus6 either -> qdbus",
          kde_argv(("qdbus",)) == ["qdbus", *kga, "overview"])
    msg = raises_msg(RuntimeError, ex.run, Cmd("kde", "overview"), None,
                     runner=FakeRunner(), finder=FakeFinder(()))
    check("no kde tool at all -> RuntimeError naming kdotool + dnf",
          msg is not None and "kdotool" in msg and "dnf" in msg)
    ok, why = ex.available("kde", finder=FakeFinder(()))
    check("available(kde) false when none present, names kdotool",
          not ok and "kdotool" in why)


# --- 5. failure honesty ----------------------------------------------------------

def t_failures():
    r = FakeRunner(returncode=3)
    msg = raises_msg(RuntimeError, ex.run, Cmd("keys", "Shift+Prior"), None,
                     runner=r, finder=FakeFinder(ALL))
    check("nonzero exit -> RuntimeError naming tool, target, code",
          msg is not None and "xdotool" in msg and "3" in msg
          and "Shift+Prior" in msg)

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


for test in (t_keys, t_launch, t_overrides, t_kde_fallback, t_failures,
             t_unknown_action, t_available, t_import_purity):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
