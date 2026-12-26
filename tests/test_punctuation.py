#!/usr/bin/env python
"""VS-19 punctuation as commands: every v1 phrase of the shipped map
inserts its exact glyph, a punctuation word inside a longer utterance
stays dictation, and `new line` / `new paragraph` press Enter once and
twice on both key-delivery backends.

The insertion payload is the row's target verbatim — never a leading or
trailing space — and make_deliver hands it to the dictation paste route,
so the paste gate governs an inserted mark like any other pasted text.

Run: python tests/test_punctuation.py (real loader, real make_deliver;
no X, no binaries, no subprocess: executors run through the injected
runner/finder/keyboard seams and the paste through the module seam).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon, decide, events, executors, grammar

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

# The v1 suite: every spoken phrase (say or also) -> the exact text it
# must insert. `space` is deliberately absent: the shipped map already
# delivers one space through the Space keystroke row (see its test).
PUNCTUATION: dict[str, str] = {
    "period": ".",
    "full stop": ".",
    "dot": ".",
    "comma": ",",
    "question mark": "?",
    "exclamation mark": "!",
    "exclamation point": "!",
    "colon": ":",
    "semicolon": ";",
    "ellipsis": "…",
    "hyphen": "-",
    "dash": "—",
    "em dash": "—",
    "open quote": "\u201c",
    "close quote": "\u201d",
    "open single quote": "\u2018",
    "close single quote": "\u2019",
    "open parenthesis": "(",
    "close parenthesis": ")",
    "open bracket": "[",
    "close bracket": "]",
    "open brace": "{",
    "close brace": "}",
    "at sign": "@",
    "slash": "/",
    "forward slash": "/",
    "backslash": "\\",
    "underscore": "_",
    "asterisk": "*",
    "percent sign": "%",
    "pound sign": "#",
    "hashtag": "#",
    "ampersand": "&",
    "dollar sign": "$",
    "plus sign": "+",
    "bullet": "•",
}


def shipped_command_map() -> grammar.CommandMap:
    """The live map, load-audited; the informational load line silenced."""
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(SHIPPED_MAP)


def write_map(tmp: Path, text: str) -> Path:
    """Synthetic map (always named commands.toml, the SUMS entry name) +
    matching audit file, so load_map's hash gate is satisfied."""
    path = tmp / "commands.toml"
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return path


def load(path: Path) -> grammar.CommandMap:
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(path)


def raises_msg(exc: type, call, *args, **kwargs) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        call(*args, **kwargs)
    except exc as e:
        return str(e)
    return None


@contextlib.contextmanager
def deliver_seams():
    """Record paste_text calls and executors.run calls through the real
    make_deliver (test_atspi.py's seam pattern, trimmed to this lane)."""
    pastes: list[str] = []
    runs: list[tuple] = []
    saved: dict[tuple[object, str], object] = {}
    for mod, name in (
        (daemon, "paste_text"),
        (daemon, "focused_window_class"),
        (daemon, "overview_active"),
        (daemon, "text_probe_status"),
        (executors, "run"),
    ):
        saved[(mod, name)] = getattr(mod, name)
    daemon.paste_text = lambda text, **kwargs: pastes.append(text)
    daemon.focused_window_class = lambda: "konsole"
    daemon.overview_active = lambda: False
    daemon.text_probe_status = lambda: "test"

    def run(cmd, app_class, **kwargs):
        runs.append((cmd.raw, app_class, kwargs.get("arg")))

    executors.run = run
    try:
        yield pastes, runs
    finally:
        for (mod, name), original in saved.items():
            setattr(mod, name, original)


def say(text: str, cmap: grammar.CommandMap, router_mode: str | None = None):
    """One utterance through the real make_deliver; (stderr, pastes, runs)."""
    err = io.StringIO()
    if router_mode is not None:
        events.seed(events.RouterModeChanged(mode=router_mode))
    try:
        with deliver_seams() as (pastes, runs), contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})(text)
    finally:
        if router_mode is not None:
            events.seed(events.RouterModeChanged(mode="default"))
    return err.getvalue(), pastes, runs


class RecordingRunner:
    """The executors' subprocess seam: records argv, answers exit 0."""

    def __init__(self) -> None:
        self.argvs: list[list[str]] = []

    def __call__(self, argv, timeout=None, capture_output=None):
        self.argvs.append(list(argv))
        return types.SimpleNamespace(returncode=0, stderr=b"")


class RecordingKeyboard:
    """The uinput backend seam: records every chord sent."""

    def __init__(self) -> None:
        self.chords: list[str] = []

    def send_chord(self, chord: str) -> None:
        self.chords.append(chord)


# --- the suite, phrase by phrase -------------------------------------------


def test_every_v1_punctuation_phrase_maps_to_its_exact_insertion():
    cmap = shipped_command_map()
    for phrase, glyph in PUNCTUATION.items():
        cmd = cmap.match_command(phrase)
        assert cmd is not None, f"{phrase!r} is missing from the map"
        assert cmd.action == "insert", f"{phrase!r} is not an insert row"
        assert cmd.target == glyph, f"{phrase!r} must insert {glyph!r}, got {cmd.target!r}"
    assert cmap.match_command("Question Mark") is cmap.match_command("question mark"), (
        "the phrase matches case- and punctuation-insensitively like every row"
    )


def test_no_insert_row_carries_implicit_whitespace():
    rows = [row for row in shipped_command_map().commands if row.action == "insert"]
    assert len(rows) == 30, "the v1 suite is 30 insert rows (space and Enter are keystrokes)"
    assert all(row.target == row.target.strip() for row in rows), (
        "every payload is the glyph alone: '.' never '. '"
    )


def test_the_space_phrase_stays_the_space_bar_keystroke():
    cmd = shipped_command_map().match_command("space")
    assert cmd is not None and cmd.action == "keys" and cmd.target == "Space", (
        "one space comes from the shipped Space keystroke row; the map must "
        "not gain a second row for it (load_map would refuse the duplicate)"
    )


def test_new_line_presses_enter_once_and_new_paragraph_presses_it_again():
    cmap = shipped_command_map()
    line = cmap.match_command("new line")
    paragraph = cmap.match_command("new paragraph")
    assert line.action == "keys" and line.target == "Return", "`new line` is one Enter"
    assert paragraph.action == "keys" and paragraph.target == "Return Return", (
        "`new paragraph` is Enter, then Enter again"
    )


def test_both_key_backends_inject_the_enter_sequence_in_order():
    cmap = shipped_command_map()
    line = cmap.match_command("new line")
    paragraph = cmap.match_command("new paragraph")
    page = cmap.match_command("page down")
    runner = RecordingRunner()
    for cmd in (line, paragraph):
        executors.run(cmd, None, runner=runner, finder=lambda name: "/usr/bin/xdotool")
    assert runner.argvs == [
        ["xdotool", "key", "Return"],
        ["xdotool", "key", "Return", "Return"],
    ], "xdotool gets one argv token per keysym, in map order"
    keyboard = RecordingKeyboard()
    for cmd in (page, line, paragraph):
        executors.run(cmd, None, backend="uinput", keyboard=keyboard)
    assert keyboard.chords == ["Next", "Return", "Return", "Return"], (
        "uinput sends one chord per token; a single-keysyms target stays one chord"
    )


def test_executors_refuse_insert_so_no_route_bypasses_the_paste_gate():
    msg = raises_msg(
        RuntimeError,
        lambda: executors.run(
            shipped_command_map().match_command("comma"),
            None,
            finder=lambda name: "/usr/bin/xdotool",
        ),
    )
    assert msg is not None and "daemon-owned" in msg and "insert" in msg, (
        "insert is refused loudly by the executors: only the daemon's paste "
        "route, with the paste gate, may deliver it"
    )


# --- exact match versus dictation ------------------------------------------


def test_punctuation_words_inside_longer_utterances_stay_dictation():
    cmap = shipped_command_map()
    for text in (
        "the colonial period",
        "meet me at the store with comma",
        "add a dot please",
        "say dash twice",
        "press the new line button",
        "bullet points at the start",
        "close parenthesis never closes",
    ):
        decision = decide.utterance_route(text, cmap, None)
        assert decision.kind == "dictate" and decision.command is None, (
            f"{text!r} must reach dictation verbatim, never a command"
        )
    decision = decide.utterance_route("period", cmap, None)
    assert decision.kind == "command" and decision.command.target == ".", (
        "said alone, the phrase IS the command"
    )


def test_dictation_mode_turns_a_punctuation_phrase_back_into_its_word():
    decision = decide.utterance_route("period", shipped_command_map(), "dictation")
    assert decision.kind == "dictate" and decision.command is None, (
        "the router is off: the word is kept, not the mark"
    )
    assert decision.demoted is not None and decision.demoted.say == "period", (
        "the demotion is reported like every other row's"
    )


# --- the live route: make_deliver ------------------------------------------


def test_deliver_inserts_the_exact_glyph_with_no_added_whitespace_and_no_executor():
    cmap = shipped_command_map()
    _, pastes, runs = say("period", cmap)
    assert pastes == ["."] and not runs, "the payload is the mark alone"
    _, pastes, runs = say("open quote", cmap)
    assert pastes == ["\u201c"] and not runs, "curly quotes land verbatim"
    _, pastes, runs = say("backslash", cmap)
    assert pastes == ["\\"] and not runs, "the payload is one backslash, not an escape"
    _, pastes, runs = say("new paragraph", cmap)
    assert runs == [("new paragraph", "konsole", None)] and not pastes, (
        "Enter rows stay on the executor lane: they never paste text"
    )


def test_deliver_pastes_a_sentence_that_merely_contains_a_punctuation_word():
    _, pastes, runs = say("the colonial period", shipped_command_map())
    assert pastes == ["the colonial period"] and not runs, (
        "the sentence is dictated verbatim: no glyph, no keystroke"
    )


def test_deliver_in_dictation_mode_pastes_the_word_not_the_glyph():
    _, pastes, runs = say("period", shipped_command_map(), router_mode="dictation")
    assert pastes == ["period"] and not runs, (
        "dictation mode keeps the heard word, as for every other row"
    )


# --- the match space and the schema ----------------------------------------


def test_no_punctuation_phrase_is_heard_twice():
    # load_map itself refuses any duplicated phrase, so a clean load is
    # half the proof; phrases() uniqueness is the rest.
    cmap = shipped_command_map()
    phrases = cmap.phrases()
    assert len(set(phrases)) == len(phrases), "the shipped match space has no duplicate"
    for phrase in PUNCTUATION:
        assert phrase in phrases, f"{phrase!r} is not in the match space"


def test_a_space_glyph_is_a_legal_insert_target_and_a_bad_keys_target():
    with tempfile.TemporaryDirectory() as tmpname:
        insert_map = load(
            write_map(
                Path(tmpname),
                'version = 1\n\n[[command]]\nsay = "space twice"\n'
                'action = "insert"\ntarget = "  "\n',
            )
        )
        cmd = insert_map.match_command("space twice")
        assert cmd is not None and cmd.target == "  ", (
            "an insert target is verbatim payload — whitespace-only is legal"
        )
        msg = raises_msg(
            ValueError,
            lambda: load(
                write_map(
                    Path(tmpname),
                    'version = 1\n\n[[command]]\nsay = "space twice"\n'
                    'action = "keys"\ntarget = " "\n',
                )
            ),
        )
        assert msg is not None and "whitespace" in msg, (
            "a whitespace-only target stays a typo for every other action"
        )
