#!/usr/bin/env python
"""VS-87 repeat counts: the parse table, the ladder, and the repeat dispatch.

`up ten`, `up 10`, `page down five times` route the `up` / `page down`
entry with a count; the dispatch runs it N times through the same
executors seam and reports the whole burst as one outcome line `up 10`.
A count above the ceiling is refused, never clamped, never dictated.

Run: python tests/test_repeat_counts.py (no X, no binaries, no guest).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon, decide, events
from linux_voice_access.grammar import CommandMap, load_map

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

# The owner whitelist (card VS-87 ruling 1), by `say` phrase. An entry
# joins or leaves this set only through a map review.
REPEATABLE_SAY_PHRASES = frozenset(
    {
        "page down",
        "page up",
        "enter",
        "left",
        "right",
        "up",
        "down",
        "back",
        "forward",
        "next desktop",
        "previous desktop",
        "window to next screen",
        "window to previous screen",
        "volume up",
        "volume down",
        "tab right",
        "tab left",
        "word left",
        "word right",
        "delete",
        "delete forward",
        "delete word",
        "delete forward word",
        "select next word",
        "select previous word",
        "undo",
        "redo",
        "new line",
    }
)


@contextlib.contextmanager
def shipped_map() -> CommandMap:
    """The audited shipped map with the load line silenced, restored to the
    module-level pacing so tests never sleep a burst."""
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        cmap = load_map(SHIPPED_MAP)
    pace = daemon.REPEAT_PACE_S
    daemon.REPEAT_PACE_S = 0.0
    try:
        yield cmap
    finally:
        daemon.REPEAT_PACE_S = pace


# --- 1. the parse table (decide.match_repeated_command) ----------------------


def test_word_and_digit_counts_and_the_times_suffix_all_parse_to_the_counted_entry():
    with shipped_map() as cmap:
        cases = [
            ("up ten", "up", 10),
            ("up 10", "up", 10),
            ("UP TEN!", "up", 10),  # normalize folds case + punctuation
            ("page down five times", "page down", 5),
            ("page down 5 times", "page down", 5),
            ("go up four", "up", 4),
            ("delete word three", "delete word", 3),
            ("select word two", "select next word", 2),
            ("volume up twenty one", "volume up", 21),
            ("tab left thirty", "tab left", 30),
            ("next desktop two", "next desktop", 2),
            ("desktop previous five", "previous desktop", 5),
            ("window to next screen two", "window to next screen", 2),
            ("enter three", "enter", 3),
            ("new line four", "new line", 4),
            ("undo fifty", "undo", 50),  # exactly the ceiling still parses
        ]
        for text, entry_say, count in cases:
            hit = decide.match_repeated_command(cmap, text)
            assert hit is not None and hit[0].say == entry_say and hit[1] == count, (
                f"{text!r} -> ({entry_say!r}, {count})"
            )


def test_an_over_ceiling_count_still_parses_so_the_ladder_can_refuse_it_by_name():
    with shipped_map() as cmap:
        hit = decide.match_repeated_command(cmap, "up sixty")
        assert hit is not None and hit[1] == 60, (
            "the ceiling lives in the ladder, not the parser"
        )


def test_phrases_that_are_not_repeatable_never_answer_a_count():
    with shipped_map() as cmap:
        for text in [
            "close window five",  # confirmation lane — never repeatable
            "home five",  # idempotent
            "end two",
            "escape five",
            "next tab three",  # excluded by ruling 4
            "previous tab two",
            "switch window two",
            "center three",
            "select all two",
            "play four",
            "period two",
            "show overview two",
            "up up two",  # no phrase heads a number here
            "page down the file",
            "up zero",  # zero is not a count
            "up two two",  # digit-by-digit transcriptions do not fold
        ]:
            assert decide.match_repeated_command(cmap, text) is None, (
                f"{text!r} must not match the count route"
            )


def test_exact_and_verb_routes_keep_priority_over_the_count_route():
    with shipped_map() as cmap:
        moved = cmap.match_command("move window to desktop two")
        assert moved is not None and moved.action == "move_window" and moved.target == "2", (
            "the existing number-word command resolves as before"
        )
        assert decide.match_repeated_command(cmap, "move window to desktop two") is None, (
            "a move_window row is not repeatable: no count route exists beside it"
        )
        assert cmap.match_command("up") is not None, "the plain phrase still matches alone"
        verb = cmap.match_prefixed_command("click five")
        assert verb is not None and verb[0].target == "click" and verb[1] == "five", (
            "`click five` stays the verb with argument five, not a counted click"
        )


# --- 2. the ladder (decide.utterance_route) ----------------------------------


def test_a_counted_phrase_routes_as_the_command_with_its_count():
    with shipped_map() as cmap:
        decision = decide.utterance_route("up ten", cmap, "default")
        assert decision.kind == "command" and decision.command is not None, "routed"
        assert decision.command.say == "up" and decision.repeat_count == 10, (
            "count rides the decision"
        )
        assert decision.command.repeatable is True, "the entry carries the flag"


def test_a_count_above_the_ceiling_is_refused_with_a_named_reason_and_fires_nothing():
    with shipped_map() as cmap:
        for mode in ("default", "command"):
            decision = decide.utterance_route("up sixty", cmap, mode)
            assert decision.kind == "refuse" and decision.command is None, (
                f"{mode} mode: an over-ceiling count fires nothing"
            )
            assert "60" in decision.reason and "50" in decision.reason, (
                "the refusal names the count and the ceiling"
            )


def test_dictation_mode_keeps_a_counted_phrase_as_words_and_grid_swallow_it_like_any_phrase():
    with shipped_map() as cmap:
        dictated = decide.utterance_route("up ten", cmap, "dictation")
        assert dictated.kind == "dictate" and dictated.command is None, (
            "dictation mode: the router is off, the words stay words"
        )
        grid = decide.utterance_route(
            "up ten", cmap, "default", grid_zone_count=lambda: 9
        )
        assert grid.kind == "grid" and grid.grid_ignore, (
            "an open grid swallows the counted phrase, exactly as it swallows `up`"
        )


# --- 3. the repeat dispatch (daemon.run_command via deliver) -----------------


class Seams:
    """The same seam set as test_commands: fake focus + fake executor, plus
    the bus rows and stderr the counted gesture must account for."""

    def __init__(self):
        self.runs: list[tuple] = []
        self.pastes: list[tuple] = []
        self.segments: list[events.SegmentShown] = []
        self.delivers: list[events.Deliver] = []
        self._saved = {}

    def __enter__(self):
        from linux_voice_access import executors

        self._executors = executors
        self._saved_exec_run = executors.run
        self._saved = {
            name: getattr(daemon, name)
            for name in (
                "paste_text",
                "focused_window_class",
                "overview_active",
                "text_probe_status",
            )
        }
        daemon.paste_text = lambda text, **kwargs: self.pastes.append((text, kwargs))
        daemon.overview_active = lambda: False
        daemon.text_probe_status = lambda: "test"
        daemon.focused_window_class = lambda: "dolphin"

        def run(cmd, app_class, **kwargs):
            self.runs.append((cmd, app_class))

        executors.run = run
        self._segments_sub = events.segment_shown.subscribe(self.segments.append)
        self._delivers_sub = events.deliver.subscribe(self.delivers.append)
        return self

    def __exit__(self, *exc):
        self._segments_sub.dispose()
        self._delivers_sub.dispose()
        self._executors.run = self._saved_exec_run
        for name, value in self._saved.items():
            setattr(daemon, name, value)
        return False


def say_of(runs):
    return [(cmd.say, app) for cmd, app in runs]


def test_up_ten_presses_the_up_key_ten_ordered_times_as_one_reported_gesture():
    with shipped_map() as cmap, Seams() as seams:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})("up ten")
        events.drain()
    assert say_of(seams.runs) == [("up", "dolphin")] * 10, (
        "exactly ten dispatches of the up entry, in order, through the seam"
    )
    assert not seams.pastes, "a fired command is never pasted"
    assert len(seams.segments) == 1, "one capture event for the whole gesture"
    assert seams.segments[0].text == "up 10" and seams.segments[0].kind == "command", (
        "the one segment line carries the digit count"
    )
    assert len(seams.delivers) == 1 and seams.delivers[0].count == 10, (
        "one outcome event, stamped with the count"
    )
    assert "command 'up' -> keys Up x10" in err.getvalue(), "the loud line names the count"


def test_a_plain_up_is_exactly_one_dispatch_with_no_count_on_any_event():
    with shipped_map() as cmap, Seams() as seams:
        daemon.make_deliver(cmap, 750, "ctrl+v", {})("up")
        events.drain()
    assert say_of(seams.runs) == [("up", "dolphin")], "one dispatch, as today"
    assert len(seams.segments) == 1 and seams.segments[0].text == "up", "the phrase alone, no count"
    assert len(seams.delivers) == 1 and seams.delivers[0].count is None, "no count field on single fires"


def test_a_counted_digit_utterance_and_a_times_suffix_fire_the_same_ten_dispatches():
    with shipped_map() as cmap, Seams() as seams:
        deliver = daemon.make_deliver(cmap, 750, "ctrl+v", {})
        with contextlib.redirect_stderr(io.StringIO()):
            deliver("up 10")
            deliver("page down ten times")
        events.drain()
    assert say_of(seams.runs) == [("up", "dolphin")] * 10 + [("page down", "dolphin")] * 10, (
        "digits and the times suffix both burst through the same seam"
    )
    assert [segment.text for segment in seams.segments] == ["up 10", "page down 10"], (
        "each gesture reports once, with its count"
    )


def test_an_over_ceiling_count_fires_no_dispatch_and_is_reported_as_a_refusal():
    with shipped_map() as cmap, Seams() as seams:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})("up sixty")
        events.drain()
    assert not seams.runs, "nothing fires over the ceiling"
    assert not seams.pastes, "and it is never pasted as words"
    assert not seams.segments, "a refusal fires no segment line"
    assert len(seams.delivers) == 1 and seams.delivers[0].route is events.DeliveryRoute.DICTATE_REFUSED
    assert "repeat count 60 exceeds the 50-time ceiling" in seams.delivers[0].reason
    assert "NOT dictated — repeat count 60 exceeds the 50-time ceiling" in err.getvalue(), (
        "the loud refusal names the count and the ceiling"
    )


def test_a_failure_mid_burst_is_reported_once_with_the_count_and_never_pastes_instead():
    boom = RuntimeError("xdotool exited 1")

    class FailingSeams(Seams):
        def __enter__(self):
            seams = super().__enter__()
            self.run_count = 0
            from linux_voice_access import executors

            def run(cmd, app_class, **kwargs):
                self.run_count += 1
                self.runs.append((cmd, app_class))
                if self.run_count == 3:
                    raise boom

            executors.run = run
            return seams

    with shipped_map() as cmap, FailingSeams() as seams:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})("up ten")
        events.drain()
    assert len(seams.runs) == 3, "the burst stops at the failing dispatch"
    assert not seams.pastes, "a failed command is not pasted instead"
    assert len(seams.segments) == 1 and seams.segments[0].text == "up 10", (
        "the one capture line was already published before the burst"
    )
    assert len(seams.delivers) == 1 and seams.delivers[0].count == 10 and seams.delivers[0].error, (
        "the single outcome event names the count and the failure"
    )
    assert "FAILED" in err.getvalue() and "xdotool exited 1" in err.getvalue()


def test_a_counted_command_whose_phrase_is_a_per_app_override_names_the_override_and_the_count():
    with shipped_map() as cmap, Seams() as seams:
        daemon.focused_window_class = lambda: "konsole"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {"konsole": "ctrl+shift+v"})(
                "page down three"
            )
        events.drain()
    assert say_of(seams.runs) == [("page down", "konsole")] * 3, "the per-app target fires each time"
    assert "command 'page down' -> keys Shift+Next x3 (app konsole)" in err.getvalue(), (
        "the loud line keeps the override and adds the count"
    )


# --- 4. the map flag (grammar schema) ----------------------------------------


def write_map(tmp: Path, text: str) -> Path:
    """Synthetic map + matching audit bytes (same shape as test_grammar)."""
    path = tmp / "commands.toml"
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return path


def errmsg(loader, path: Path) -> str:
    """Message of the ValueError load_map raises for `path`; '' on success."""
    try:
        loader(path)
    except ValueError as exc:
        return str(exc)
    except Exception:
        return ""
    return ""


BASE = """\
version = 1

[[command]]
say = "up"
action = "keys"
target = "Up"
repeatable = {value}
"""


def test_repeatable_must_be_a_boolean_and_the_shipped_rows_carry_the_owner_whitelist():
    folder = Path(tempfile.mkdtemp())
    assert str(errmsg(load_map, write_map(folder, BASE.format(value='"yes"')))).count(
        "'repeatable' must be a boolean"
    ) == 1, "a string does not opt an entry into repeats by accident"
    with shipped_map() as cmap:
        say_flagged = frozenset(cmd.say for cmd in cmap.commands if cmd.repeatable)
        assert say_flagged == REPEATABLE_SAY_PHRASES, (
            "the repeatable set is exactly the owner whitelist"
        )
        assert all(
            not cmd.confirm and not cmd.args for cmd in cmap.commands if cmd.repeatable
        ), "no repeatable row is confirmed or a verb"


def test_repeatable_refuses_combinations_that_could_never_run_a_count():
    folder = Path(tempfile.mkdtemp())
    verb = """\
version = 1

[[command]]
say = "click"
action = "atspi"
target = "click"
args = true
repeatable = true
"""
    assert "cannot combine with 'args'" in errmsg(load_map, write_map(folder, verb)), (
        "a verb consumes the words after it — a count would be a second argument"
    )
    confirmed = """\
version = 1

[[command]]
say = "close window"
action = "kde"
target = "kwin/Window Close"
confirm = true
repeatable = true
"""
    assert "cannot combine with" in errmsg(load_map, write_map(folder, confirmed)), (
        "the confirmation lane never repeats"
    )
    mode = """\
version = 1

[[command]]
say = "dictation mode"
action = "mode"
target = "dictation"
repeatable = true
"""
    assert "only meaningful for an action" in errmsg(load_map, write_map(folder, mode)), (
        "daemon-owned routes never reach the repeat dispatch"
    )
