#!/usr/bin/env python
"""tests/test_overview_type.py — the overview dictation route (2026-11-26).

Run:  python3.13 tests/test_overview_type.py   (plain script, no framework)

While kwin's Overview effect is open the paste chord never reaches the search
field (it lives in kwin's overlay window, where the Ctrl+V shortcut does not
fire), but keystrokes do — so deliver() types dictation instead of pasting it.
This file proves:

  1. overview_active: "overview" in the qdbus output means True; absence, a
     failed call, a non-zero exit and a missing qdbus binary all mean False —
     the probe must never block or crash dictation;
  2. type_text: one `xdotool type` call carrying the whole transcript as a
     single argv element (XTEST — kwin drops pynput's XSendEvent characters);
     xdotool failure or absence raises;
  2b. search_text: trailing whitespace/punctuation trimmed for the search box,
     interior punctuation kept;
  3. deliver routing: map miss + overview open -> typed, never pasted; map
     miss + overview closed -> the pre-existing paste call, byte-identical;
     map hit + overview open -> still the command, never typed — the Konsole
     launch excepted (5);
  4. a failing type raises like paste does (the worker's failure path);
  5. ruling 2026-11-25: "console" (fuzzy-matched by the gate onto the map
     phrase "open console") must not launch a window while the overview is
     open — the utterance takes the type route instead; both overview
     states, the exact gate match path, and every other command unaffected.
"""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.daemon as daemon
import voicectl.text as text
from voicectl.grammar import Command, CommandMap

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


CMD = Command(say="page down", raw="page down", action="keys", target="Next")
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))

# The field-bug map (ruling 2026-11-25): the shipped entries the bug's
# utterance collided with, kept as hand-built Constants (no file, no sha).
CONSOLE = Command(say="open console", raw="open console",
                  action="launch", target="konsole")
TOGGLE = Command(say="show overview", raw="show overview",
                 action="kde", target="kwin/Overview")
CMAP = CommandMap(path=Path("/test/commands.toml"), sha256="x",
                  commands=(TOGGLE, CONSOLE, CMD))


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# --- 1. overview_active probe --------------------------------------------------

def t_probe():
    calls: list[list] = []

    def runner(argv, **kw):
        calls.append(argv)
        return Proc(0, "blur\noverview\ncontrast\n")

    text._probe_warned = False
    check("overview token in output -> True",
          text.overview_active(finder=lambda n: "/usr/bin/qdbus-qt6",
                               runner=runner) is True)
    check("probe calls activeEffects on /Effects (the only real effect-state API)",
          bool(calls) and calls[0][1:] == ["org.kde.KWin", "/Effects",
                                           "org.kde.kwin.Effects.activeEffects"])
    check("success records the effect list in probe_status",
          "overview OPEN" in text.probe_status() and "blur" in text.probe_status())

    check("other effects only -> False",
          text.overview_active(finder=lambda n: "/usr/bin/qdbus",
                               runner=lambda a, **k: Proc(0, "['blur', 'magiclamp']"))
          is False)
    def rc1(argv, **kw):
        return Proc(1, "", "Error: No such object path '/Effects'")

    check("non-zero exit -> False, stderr lands in probe_status",
          text.overview_active(finder=lambda n: "/usr/bin/qdbus",
                               runner=rc1) is False
          and "No such object path" in text.probe_status())

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1.0)

    check("timeout -> False, no raise",
          text.overview_active(finder=lambda n: "/usr/bin/qdbus",
                               runner=boom) is False)

    runner_calls: list = []
    check("no qdbus binary -> False, runner never called",
          text.overview_active(finder=lambda n: None,
                               runner=runner_calls.append) is False
          and not runner_calls)


# --- 2. type_text ---------------------------------------------------------------

def t_type_text():
    calls: list[list] = []

    def runner(argv, **kw):
        calls.append(argv)
        return Proc(0, "")

    text.type_text("firefox browser", finder=lambda n: "/usr/bin/xdotool",
                   runner=runner)
    check("xdotool type sends the whole transcript as ONE argv element, XTEST",
          calls == [["xdotool", "type", "--clearmodifiers", "--delay", "12",
                     "--", "firefox browser"]])
    try:
        text.type_text("x", finder=lambda n: "/usr/bin/xdotool",
                       runner=lambda a, **k: Proc(1, "", "No such window"))
        raised = False
    except RuntimeError as e:
        raised = "No such window" in str(e)
    check("non-zero xdotool exit raises with stderr", raised)
    try:
        text.type_text("x", finder=lambda n: None,
                       runner=lambda a, **k: None)
        raised = False
    except RuntimeError:
        raised = True
    check("missing xdotool raises, runner never called", raised and len(calls) == 1)


# --- 3. deliver routing ----------------------------------------------------------

class Seams:
    """Records deliver()'s delivery calls; restores everything on exit."""

    def __init__(self, overview: bool, type_raises: Exception | None = None):
        self.pastes: list[tuple] = []
        self.types: list[str] = []
        self.runs: list = []
        self.overview = overview
        self.type_raises = type_raises
        self._saved = {}

    def __enter__(self):
        for mod, name in ((daemon, "paste_text"), (daemon, "overview_active"),
                          (daemon, "type_text"), (daemon, "focused_window_class"),
                          (daemon.executors, "run")):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.paste_text = lambda txt, **kw: self.pastes.append((txt, kw))
        daemon.overview_active = lambda *a: self.overview
        def type_(txt, **kw):
            self.types.append(txt)
            if self.type_raises:
                raise self.type_raises
        daemon.type_text = type_
        daemon.focused_window_class = lambda: "konsole"
        daemon.executors.run = lambda cmd, app, **kw: self.runs.append((cmd, app))
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        return False


def call_deliver(cmap: CommandMap, txt: str) -> str:
    deliver = daemon.make_deliver(cmap, 750, "ctrl+v", {"konsole": "ctrl+shift+v"})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        deliver(txt)
    return err.getvalue()


def t_search_text():
    check("trailing period+space stripped",
          text.search_text("Transmission. ") == "Transmission")
    check("trailing comma and unicode ellipsis stripped",
          text.search_text("firefox,") == "firefox"
          and text.search_text("Konsole…") == "Konsole")
    check("interior punctuation kept (don't, e-mail)",
          text.search_text("don't close") == "don't close")
    check("pure punctuation trims to empty", text.search_text("!.") == "")


def t_routing():
    with Seams(overview=True) as s:
        log = call_deliver(MAP, "firefox browser")
    check("overview open: dictation typed, never pasted",
          s.types == ["firefox browser"] and not s.pastes)
    check("typed route logs the overview line",
          "typed 15 chars into the open overview" in log)

    with Seams(overview=False) as s:
        log = call_deliver(MAP, "firefox browser")
    check("overview closed: paste call byte-identical to before",
          s.pastes == [("firefox browser",
                        {"restore_ms": 750, "paste_keys": "ctrl+v",
                         "paste_keys_by_class": {"konsole": "ctrl+shift+v"}})]
          and not s.types)
    check("paste route logs the paste line", "pasted 15 chars" in log)

    with Seams(overview=True) as s:
        call_deliver(MAP, "Page down!")
    check("map hit with overview open still runs the command, not typing",
          s.runs == [(CMD, "konsole")] and not s.types and not s.pastes)

    with Seams(overview=True) as s:
        call_deliver(MAP, "Transmission. ")
    check("trailing junk never reaches the search box",
          s.types == ["Transmission"])
    with Seams(overview=False) as s:
        call_deliver(MAP, "Transmission.")
    check("paste route keeps the transcript verbatim (trim is type-only)",
          s.pastes and s.pastes[0][0] == "Transmission.")
    with Seams(overview=True) as s:
        try:
            call_deliver(MAP, "!.")
            raised = False
        except Exception:
            raised = True
    check("pure punctuation types nothing, raises nothing",
          not s.types and not s.pastes and not raised)


def t_type_failure_loud():
    with Seams(overview=True, type_raises=RuntimeError("xdotool type failed: no X")) as s:
        try:
            deliver = daemon.make_deliver(MAP, 750, "ctrl+v", {})
            deliver("some prose")
            raised = False
        except RuntimeError:
            raised = True
    check("a failing type raises like paste does (no silent swallow)", raised)
    check("failed type never falls through to paste", not s.pastes)


# --- 5. the console command while the overview is open (ruling 2026-11-25) ---
#
# Field bug: "console" said to narrow the overview search reached the
# router as "open console" — the gate fuzzy-matched the decode onto the
# map phrase (difflib 0.737 >= FUZZY_RATIO 0.7, commandgate.py) and
# deliver() launched a new Konsole, killing the overview. While the
# overview is open that one command must not fire and the utterance must
# take the dictation (type) route; every other command fires as before.

def t_console_match_path():
    """How "console" reaches the "open console" match today: never the
    exact-phrase matcher, always the gate's fuzzy rule."""
    check("exact matcher misses the bare word (deliver alone never fired it)",
          CMAP.match("console") is None)
    gate = daemon.CommandGate(engine=None, phrases=CMAP.phrases())
    check("gate fuzzy-matches the bare word onto the map phrase",
          gate.match("console") == "open console")


def t_console_overview_inactive():
    gate = daemon.CommandGate(engine=None, phrases=CMAP.phrases())
    with Seams(overview=False) as s:
        call_deliver(CMAP, "open console")
    check("overview closed: the console phrase fires the launch as today",
          s.runs == [(CONSOLE, "konsole")] and not s.types and not s.pastes)
    with Seams(overview=False) as s:
        call_deliver(CMAP, "console")
    check("overview closed: the bare word is dictation (paste), as today",
          s.pastes and s.pastes[0][0] == "console" and not s.runs
          and not s.types)
    with Seams(overview=False) as s:
        call_deliver(CMAP, gate.match("console"))
    check("overview closed: the gate's substituted phrase fires the launch",
          s.runs == [(CONSOLE, "konsole")])


def t_console_overview_active():
    with Seams(overview=True) as s:
        log = call_deliver(CMAP, "open console")
    check("overview open: the console command does NOT fire", s.runs == [])
    check("overview open: the utterance takes the type route",
          s.types == ["open console"] and not s.pastes)
    check("the decline is visible on stderr", "declined" in log)
    with Seams(overview=True) as s:
        call_deliver(CMAP, "console")
    check("overview open: the bare word is typed (it never was the command)",
          s.types == ["console"] and not s.runs and not s.pastes)
    with Seams(overview=True) as s:
        call_deliver(CMAP, "show overview")
    check("overview open: the overview toggle still fires",
          s.runs == [(TOGGLE, "konsole")] and not s.types)
    with Seams(overview=True) as s:
        call_deliver(CMAP, "page down")
    check("overview open: navigation still fires",
          s.runs == [(CMD, "konsole")] and not s.types)


def t_gate_predicate_declines_console():
    """make_gate_match (the worker's command-lane predicate): declining the
    console phrase while the overview is open sends the segment to the
    transcription engine, so the owner's own word — not the gate's
    phrase-substituted near-string — is what dictation types into the
    overview's search field."""
    pred = daemon.make_gate_match(CMAP)
    with Seams(overview=False):
        check("overview closed: predicate accepts the console phrase",
              pred("open console") is True)
    with Seams(overview=True):
        check("overview open: predicate declines the console phrase",
              pred("open console") is False)
    with Seams(overview=True):
        check("overview open: every other phrase still accepted",
              pred("show overview") is True and pred("page down") is True)
        check("non-command text is refused in both states",
              pred("firefox browser") is False)


if __name__ == "__main__":
    t_probe()
    t_type_text()
    t_search_text()
    t_routing()
    t_type_failure_loud()
    t_console_match_path()
    t_console_overview_inactive()
    t_console_overview_active()
    t_gate_predicate_declines_console()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
