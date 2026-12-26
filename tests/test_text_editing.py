#!/usr/bin/env python
"""VS-18 text editing as keystroke macros: every phrase of the shipped
text-editing group resolves to its documented keys target under the hash
blessed in grammar/SHA256SUMS, the `select line` sequence target reaches
both key-delivery backends as two ordered chords, and `paste that`
resolves the konsole Ctrl+Shift+V override while every other app keeps
Ctrl+V — the same per-app path the shipped page rows use.

No accessibility API, no clipboard save/restore: these rows are plain
keystrokes on the existing keys path (xdotool argv / uinput chords).

Run: python tests/test_text_editing.py (real loader, real executors
through the injected runner/finder/keyboard seams; no X, no binaries,
no subprocess).
"""

from __future__ import annotations

import contextlib
import io
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import executors, grammar

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

# The VS-18 suite: every spoken phrase (say or also) -> the exact target
# it must fire, and the [command.in] overrides it must carry.
TEXT_EDITING: dict[str, str] = {
    "word left": "Ctrl+Left",
    "word right": "Ctrl+Right",
    "delete": "BackSpace",
    "delete forward": "Delete",
    "delete word": "Ctrl+BackSpace",
    "delete forward word": "Ctrl+Delete",
    "select line": "Home Shift+End",
    "select next word": "Ctrl+Shift+Right",
    "select word": "Ctrl+Shift+Right",
    "select previous word": "Ctrl+Shift+Left",
    "select all": "Ctrl+a",
    "copy that": "Ctrl+c",
    "cut that": "Ctrl+x",
    "paste that": "Ctrl+v",
    "undo": "Ctrl+z",
    "redo": "Ctrl+Shift+z",
}


def shipped_command_map() -> grammar.CommandMap:
    """The shipped map, loaded with the informational stderr line silenced.
    load_map itself is the collision and audit gate: it raises on a phrase
    listed twice or bytes that do not match SHA256SUMS, so reaching an
    assert here already proves both."""
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(SHIPPED_MAP)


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


def test_the_shipped_map_loads_audited_and_every_text_editing_phrase_fires_its_documented_target():
    shipped = shipped_command_map()
    for phrase, target in TEXT_EDITING.items():
        row = shipped.match_command(phrase)
        assert row is not None, f"{phrase!r} is missing from the map"
        assert row.action == "keys", f"{phrase!r} is not a keys row"
        assert row.target == target, f"{phrase!r} must fire {target!r}, got {row.target!r}"
    assert shipped.match_command("Select Word") is shipped.match_command("select next word"), (
        "`select word` is an alias of the next-word row, matched exactly like its say"
    )


def test_the_select_line_sequence_reaches_both_backends_as_two_ordered_chords():
    row = shipped_command_map().match_command("select line")
    runner = RecordingRunner()
    executors.run(row, None, runner=runner, finder=lambda name: "/usr/bin/xdotool")
    assert runner.argvs == [["xdotool", "key", "Home", "Shift+End"]], (
        "xdotool gets one argv token per keysym, in map order"
    )
    keyboard = RecordingKeyboard()
    keyboard.send_chord = keyboard.chords.append
    executors.run(row, None, backend="uinput", keyboard=keyboard)
    assert keyboard.chords == ["Home", "Shift+End"], (
        "uinput sends one chord per token, Home first, then Shift+End"
    )


def test_paste_that_resolves_the_konsole_override_and_every_other_app_keeps_the_plain_chord():
    row = shipped_command_map().match_command("paste that")

    def argv_for(app_class: str | None) -> list[str]:
        runner = RecordingRunner()
        executors.run(
            row, app_class, runner=runner, finder=lambda name: "/usr/bin/xdotool"
        )
        return runner.argvs[0]

    assert argv_for("konsole") == ["xdotool", "key", "Ctrl+Shift+v"], (
        "konsole gets the terminal paste chord, like the page rows' override"
    )
    assert argv_for("Konsole") == argv_for("konsole"), (
        "the class matches case-insensitively like every other override"
    )
    assert argv_for("firefox") == ["xdotool", "key", "Ctrl+v"], (
        "a browser field keeps the global chord"
    )
    assert argv_for(None) == ["xdotool", "key", "Ctrl+v"], (
        "no app class keeps the global chord"
    )
    keyboard = RecordingKeyboard()
    keyboard.send_chord = keyboard.chords.append
    executors.run(row, "konsole", backend="uinput", keyboard=keyboard)
    assert keyboard.chords == ["Ctrl+Shift+v"], (
        "the override resolves before a uinput send too"
    )
