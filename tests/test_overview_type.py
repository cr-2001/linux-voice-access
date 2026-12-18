#!/usr/bin/env python
"""Overview dictation route: keystrokes land where the paste chord can't.

Run: python tests/test_overview_type.py (probe and delivery are captured).
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon
from linux_voice_access import text
from linux_voice_access.grammar import Command, CommandMap


CMD = Command(say="page down", raw="page down", action="keys", target="Next")
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))

# Hand-built command map holding the shipped entries the bare word
# "console" fuzzy-matches onto.
CONSOLE = Command(say="open console", raw="open console", action="launch", target="konsole")
TOGGLE = Command(say="show overview", raw="show overview", action="kde", target="kwin/Overview")
CMAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(TOGGLE, CONSOLE, CMD))


class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# --- 1. overview_active probe --------------------------------------------------


def test_overview_active_returns_true_only_when_the_effect_list_contains_overview_and_returns_false_on_every_other_outcome():
    calls: list[list] = []

    def runner(argv, **kw):
        calls.append(argv)
        return Proc(0, "blur\noverview\ncontrast\n")

    text._probe_warned = False
    assert text.overview_active(finder=lambda n: "/usr/bin/qdbus-qt6", runner=runner) is True, (
        "overview token in output -> True"
    )
    assert bool(calls) and calls[0][1:] == [
        "org.kde.KWin",
        "/Effects",
        "org.kde.kwin.Effects.activeEffects",
    ], "probe calls activeEffects on /Effects (the only real effect-state API)"
    assert "overview OPEN" in text.probe_status() and "blur" in text.probe_status(), (
        "success records the effect list in probe_status"
    )

    assert (
        text.overview_active(
            finder=lambda n: "/usr/bin/qdbus",
            runner=lambda a, **k: Proc(0, "['blur', 'magiclamp']"),
        )
        is False
    ), "other effects only -> False"

    def rc1(argv, **kw):
        return Proc(1, "", "Error: No such object path '/Effects'")

    assert (
        text.overview_active(finder=lambda n: "/usr/bin/qdbus", runner=rc1) is False
        and "No such object path" in text.probe_status()
    ), "non-zero exit -> False, stderr lands in probe_status"

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1.0)

    assert text.overview_active(finder=lambda n: "/usr/bin/qdbus", runner=boom) is False, (
        "timeout -> False, no raise"
    )

    runner_calls = []
    assert (
        text.overview_active(finder=lambda n: None, runner=runner_calls.append) is False
        and not runner_calls
    ), "no qdbus binary -> False, runner never called"


# --- 2. type_text ---------------------------------------------------------------


def test_type_text_sends_the_whole_transcript_as_one_argv_element_and_raises_naming_stderr_when_xdotool_fails_or_is_missing():
    calls: list[list] = []

    def runner(argv, **kw):
        calls.append(argv)
        return Proc(0, "")

    text.type_text("firefox browser", finder=lambda n: "/usr/bin/xdotool", runner=runner)
    assert calls == [
        ["xdotool", "type", "--clearmodifiers", "--delay", "12", "--", "firefox browser"]
    ], "xdotool type sends the whole transcript as ONE argv element, XTEST"
    try:
        text.type_text(
            "x",
            finder=lambda n: "/usr/bin/xdotool",
            runner=lambda a, **k: Proc(1, "", "No such window"),
        )
        raised = False
    except RuntimeError as e:
        raised = "No such window" in str(e)
    assert raised, "non-zero xdotool exit raises with stderr"
    try:
        text.type_text("x", finder=lambda n: None, runner=lambda a, **k: None)
        raised = False
    except RuntimeError:
        raised = True
    assert raised and len(calls) == 1, "missing xdotool raises, runner never called"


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
        for mod, name in (
            (daemon, "paste_text"),
            (daemon, "overview_active"),
            (daemon, "type_text"),
            (daemon, "focused_window_class"),
            (daemon.executors, "run"),
        ):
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


def test_search_text_strips_trailing_punctuation_but_keeps_interior_punctuation():
    assert text.search_text("Transmission. ") == "Transmission", "trailing period+space stripped"
    assert (
        text.search_text("firefox,") == "firefox" and text.search_text("Konsole…") == "Konsole"
    ), "trailing comma and unicode ellipsis stripped"
    assert text.search_text("don't close") == "don't close", (
        "interior punctuation kept (don't, e-mail)"
    )
    assert text.search_text("!.") == "", "pure punctuation trims to empty"


def test_deliver_types_dictation_when_the_overview_is_open_and_pastes_when_it_is_closed_while_map_hits_still_fire():
    with Seams(overview=True) as s:
        log = call_deliver(MAP, "firefox browser")
    assert s.types == ["firefox browser"] and not s.pastes, (
        "overview open: dictation typed, never pasted"
    )
    assert "typed 15 chars into the open overview" in log, "typed route logs the overview line"

    with Seams(overview=False) as s:
        log = call_deliver(MAP, "firefox browser")
    assert (
        s.pastes
        == [
            (
                "firefox browser",
                {
                    "restore_ms": 750,
                    "paste_keys": "ctrl+v",
                    "paste_keys_by_class": {"konsole": "ctrl+shift+v"},
                },
            )
        ]
        and not s.types
    ), "overview closed: paste call byte-identical to before"
    assert "pasted 15 chars" in log, "paste route logs the paste line"

    with Seams(overview=True) as s:
        call_deliver(MAP, "Page down!")
    assert s.runs == [(CMD, "konsole")] and not s.types and not s.pastes, (
        "map hit with overview open still runs the command, not typing"
    )

    with Seams(overview=True) as s:
        call_deliver(MAP, "Transmission. ")
    assert s.types == ["Transmission"], "trailing junk never reaches the search box"
    with Seams(overview=False) as s:
        call_deliver(MAP, "Transmission.")
    assert s.pastes and s.pastes[0][0] == "Transmission.", (
        "paste route keeps the transcript verbatim (trim is type-only)"
    )
    with Seams(overview=True) as s:
        try:
            call_deliver(MAP, "!.")
            raised = False
        except Exception:
            raised = True
    assert not s.types and not s.pastes and not raised, (
        "pure punctuation types nothing, raises nothing"
    )


def test_a_failing_type_raises_like_paste_and_never_falls_through_to_pasting():
    with Seams(overview=True, type_raises=RuntimeError("xdotool type failed: no X")) as s:
        try:
            deliver = daemon.make_deliver(MAP, 750, "ctrl+v", {})
            deliver("some prose")
            raised = False
        except RuntimeError:
            raised = True
    assert raised, "a failing type raises like paste does (no silent swallow)"
    assert not s.pastes, "failed type never falls through to paste"


# "console", said to narrow the overview search, fuzzy-matches onto the map
# phrase "open console" (difflib 0.737 >= FUZZY_RATIO 0.7), and launching
# Konsole kills the overview. While the overview is open "open console"
# must not fire; the utterance takes the dictation (type) route. Every
# other command fires as before.


def test_the_bare_word_console_reaches_the_open_console_match_only_through_the_gate_fuzzy_rule():
    """How "console" reaches the "open console" match today: never the
    exact-phrase matcher, always the gate's fuzzy rule."""
    assert CMAP.match_command("console") is None, (
        "exact matcher misses the bare word (deliver alone never fired it)"
    )
    gate = daemon.CommandGate(engine=None, phrases=CMAP.phrases())
    assert gate.matched_map_phrase("console") == "open console", (
        "gate fuzzy-matches the bare word onto the map phrase"
    )


def test_with_the_overview_closed_the_console_phrase_launches_and_the_bare_word_stays_dictation():
    gate = daemon.CommandGate(engine=None, phrases=CMAP.phrases())
    with Seams(overview=False) as s:
        call_deliver(CMAP, "open console")
    assert s.runs == [(CONSOLE, "konsole")] and not s.types and not s.pastes, (
        "overview closed: the console phrase fires the launch as today"
    )
    with Seams(overview=False) as s:
        call_deliver(CMAP, "console")
    assert s.pastes and s.pastes[0][0] == "console" and not s.runs and not s.types, (
        "overview closed: the bare word is dictation (paste), as today"
    )
    with Seams(overview=False) as s:
        call_deliver(CMAP, gate.matched_map_phrase("console"))
    assert s.runs == [(CONSOLE, "konsole")], (
        "overview closed: the gate's substituted phrase fires the launch"
    )


def test_with_the_overview_open_the_console_phrase_is_typed_instead_of_launching_while_toggle_and_navigation_still_fire():
    with Seams(overview=True) as s:
        log = call_deliver(CMAP, "open console")
    assert s.runs == [], "overview open: the console command does NOT fire"
    assert s.types == ["open console"] and not s.pastes, (
        "overview open: the utterance takes the type route"
    )
    assert "declined" in log, "the decline is visible on stderr"
    with Seams(overview=True) as s:
        call_deliver(CMAP, "console")
    assert s.types == ["console"] and not s.runs and not s.pastes, (
        "overview open: the bare word is typed (it never was the command)"
    )
    with Seams(overview=True) as s:
        call_deliver(CMAP, "show overview")
    assert s.runs == [(TOGGLE, "konsole")] and not s.types, (
        "overview open: the overview toggle still fires"
    )
    with Seams(overview=True) as s:
        call_deliver(CMAP, "page down")
    assert s.runs == [(CMD, "konsole")] and not s.types, "overview open: navigation still fires"


def test_the_gate_predicate_accepts_the_console_phrase_only_while_the_overview_is_closed():
    """Declining the console phrase sends the segment to the transcription
    engine, so the speaker's own words land in the overview search field."""
    pred = daemon.make_gate_match(CMAP)
    with Seams(overview=False):
        assert pred("open console") is True, "overview closed: predicate accepts the console phrase"
    with Seams(overview=True):
        assert pred("open console") is False, "overview open: predicate declines the console phrase"
    with Seams(overview=True):
        assert pred("show overview") is True and pred("page down") is True, (
            "overview open: every other phrase still accepted"
        )
        assert pred("firefox browser") is False, "non-command text is refused in both states"
