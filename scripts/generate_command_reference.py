#!/usr/bin/env python3
"""Generate the human command reference page from the command map.

The command map (grammar/commands.toml) is the single source of truth
for spoken phrases. This script renders every map entry, in plain
language, into docs/manual/commands.md. tests/test_command_reference.py
pins the committed page to the map, so an edited map without a
regeneration fails the suite.

CLI:

    python3 scripts/generate_command_reference.py

Reads grammar/commands.toml, rewrites docs/manual/commands.md, and
prints one summary line. Two runs on an unchanged map write identical
bytes.

Stdlib only; runs on Python 3.11+.
"""

from __future__ import annotations

import textwrap
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
MAP_PATH = REPO / "grammar" / "commands.toml"
PAGE_PATH = REPO / "docs" / "manual" / "commands.md"

PAGE_TEXT_WIDTH = 88

PAGE_INTRO = "This page lists every command phrase Linux Voice Access listens for."

# The count sentence a repeatable row carries, and the one explanation
# the page intro adds. Both are generated from the map's `repeatable`
# flags, so the page can never claim a count the map did not grant.
REPEATABLE_NOTE = " Accepts a count: add a number (or a number plus `times`), up to 50."
COUNT_INTRO = (
    "Some rows accept a count: say a number after the phrase — `up ten`, "
    "`page down five times`, `up 10` — and the command runs that many "
    "times instead of once. The number goes up to 50; a bigger one fires "
    "nothing and is refused out loud. Only the rows marked "
    "\u201cAccepts a count\u201d below take one."
)

# Standalone keys read as words ("Presses the Up arrow"); chords keep
# the written token ("Ctrl+Up") and only rename tokens a reader would
# not recognize: the map names Page Up Prior and Page Down Next.
SINGLE_KEY_WORDS = {
    "Next": "Page Down",
    "Prior": "Page Up",
    "Return": "Enter",
    # "new paragraph" presses Enter, then Enter again: one sequence token.
    "Return Return": "Enter twice",
    "Escape": "Escape",
    "Home": "Home",
    "End": "End",
    "Left": "the Left arrow",
    "Right": "the Right arrow",
    "Up": "the Up arrow",
    "Down": "the Down arrow",
    "Space": "the Space bar",
    "XF86AudioPlay": "the play/pause media key",
    "XF86AudioMute": "the mute media key",
    "XF86AudioRaiseVolume": "the volume up media key",
    "XF86AudioLowerVolume": "the volume down media key",
}
CHORD_TOKEN_RENAMES = {
    "Next": "Page Down",
    "Prior": "Page Up",
    "Return": "Enter",
}

CONFIRM_NOTE = " Asks first: a yes/no panel appears, and it only acts when you say yes."

GEOMETRY_BAND_WORDS = {
    "left-third",
    "left-two-thirds",
    "right-third",
    "right-two-thirds",
    "top-third",
    "top-two-thirds",
    "bottom-third",
    "bottom-two-thirds",
}
LAUNCH_APP_NAMES = {"konsole": "Konsole"}
ATSPI_EFFECT_SENTENCES = {
    "click": (
        "Say `click` (or `left click`), then the name of a button, menu "
        "item or field in the window you are using, and that thing gets "
        "clicked."
    ),
    "right_click": (
        "Say `right click`, then the name of a thing in the window you "
        "are using, and the pointer moves to its middle, presses the "
        "right mouse button — the thing's own menu opens where it is, "
        "just like a real right click — and the pointer goes back. It "
        "opens menus for things a named click cannot reach."
    ),
    "middle_click": (
        "Say `middle click`, then the name of a link or list entry, and "
        "the pointer moves to its middle, presses the middle mouse "
        "button — a browser opens the link in a new background tab, and "
        "a file manager opens a new tab the same way — and the pointer "
        "goes back."
    ),
    "focus": (
        "Say `focus on`, then the name of a field or control, and your "
        "typing moves to it."
    ),
    "list": "Answers with the things in the current window that can be clicked.",
    "show_numbers": (
        "Puts a number beside every clickable thing in the current window; "
        "say a number to click that thing."
    ),
    "show_names": (
        "Labels every clickable thing with its name; say a name to click "
        "that thing."
    ),
    "hide_numbers": "Clears the numbers and names shown by the two commands above.",
}
ATSPI_FALLBACK_SENTENCE = "Works with the window you are using."
MODE_EFFECT_SENTENCES = {
    "command": (
        "A safety mode: anything that is not a listed command does nothing "
        "at all; nothing is typed or pasted."
    ),
    "default": (
        "The mode the program starts in: listed commands run, everything "
        "else is typed as text."
    ),
    "dictation": (
        "Everything you say is typed exactly as heard, even words from this "
        "list. To leave this mode, say `default mode`."
    ),
}
MODE_FALLBACK_SENTENCE = "Changes how the program treats the words you say."
HOTWORD_EFFECT_SENTENCES = {
    "wake": (
        "Starts listening again after the program has gone to sleep: the "
        "microphone has been running quietly the whole time, and this "
        "phrase is the only thing it answers while asleep."
    ),
    "sleep": (
        "Puts the program back to sleep: the microphone keeps running, "
        "but nothing you say is typed, pasted or executed until a wake "
        "phrase comes."
    ),
}
HOTWORD_FALLBACK_SENTENCE = "Wakes the program up or puts it back to sleep."
# Punctuation rows (action insert): the map target is the exact text typed,
# so the effect sentence names the mark and shows the glyph.
INSERT_EFFECT_SENTENCES = {
    ".": "Types a period (`.`).",
    ",": "Types a comma (`,`).",
    "?": "Types a question mark (`?`).",
    "!": "Types an exclamation mark (`!`).",
    ":": "Types a colon (`:`).",
    ";": "Types a semicolon (`;`).",
    "…": "Types an ellipsis (`…`).",
    "-": "Types a hyphen (`-`).",
    "—": "Types a dash (`—`).",
    "“": "Types an opening double quotation mark (`“`).",
    "”": "Types a closing double quotation mark (`”`).",
    "‘": "Types an opening single quotation mark (`‘`).",  # noqa: RUF001 - the page shows the mark itself
    "’": "Types a closing single quotation mark (`’`).",  # noqa: RUF001 - the page shows the mark itself
    "(": "Types an opening parenthesis (`(`).",
    ")": "Types a closing parenthesis (`)`).",
    "[": "Types an opening square bracket (`[`).",
    "]": "Types a closing square bracket (`]`).",
    "{": "Types an opening curly brace (`{`).",
    "}": "Types a closing curly brace (`}`).",
    "@": "Types an at sign (`@`).",
    "/": "Types a slash (`/`).",
    "\\": "Types a backslash (`\\`).",
    "_": "Types an underscore (`_`).",
    "*": "Types an asterisk (`*`).",
    "%": "Types a percent sign (`%`).",
    "#": "Types a pound sign (`#`).",
    "&": "Types an ampersand (`&`).",
    "$": "Types a dollar sign (`$`).",
    "+": "Types a plus sign (`+`).",
    "•": "Types a bullet (`•`).",
}
INSERT_FALLBACK_SENTENCE_TEMPLATE = "Types `{target}`."
# The `open <app>` verb row: there is no target to describe — the sentence
# says what the verb does with the words that follow it.
OPEN_APP_EFFECT_SENTENCE = (
    "Say `open`, then the name of a program you have installed, and it "
    "starts. The name works with the words you see in the application "
    "menu; if it could mean several programs, the program tells you which "
    "ones instead of guessing. A `[apps].aliases` word from the config or "
    "a map row naming one program outright resolves before this name "
    "lookup."
)
# The `switch to <name>` verb row: there is no target to describe — the
# sentence says what the verb does with the words that follow it.
FOCUS_WINDOW_EFFECT_SENTENCE = (
    "Say `switch to`, then the name of an open window, and that window "
    "comes to the front where you are looking. Only windows on the desktop you "
    "are on answer; if the name could mean several of them, a numbered "
    "list appears: say the number, or `cancel` to back out; an unanswered "
    "list goes away by itself after about fifteen seconds. A listed "
    "phrase like `switch "
    "window` stays its own command and always wins, so those phrases are "
    "the aliases."
)
UNGROUPED_EFFECT_SENTENCE = (
    "The program carries out this command when you say the phrase."
)
# The `grid` rows (action grid): the dialogue after `show grid` is the
# spoken numbers themselves, so the map carries only the opening and the
# closing row.
GRID_EFFECT_SENTENCES = {
    "show": (
        "Covers the screen area under the pointer with nine numbered "
        "zones. Say one to nine and that zone splits into nine more and "
        "the pointer moves to its middle; a number alone never clicks. "
        "To click, say `click` (or `right click`, `middle click`) with a "
        "zone number, and that zone's middle is clicked at the level you "
        "are at, then the pointer goes back to where it started. The grid "
        "stays up until `hide grid`, `cancel` or another command ends it."
    ),
    "hide": (
        "Clears the numbered zones and puts the pointer back where it "
        "was when the grid appeared; nothing is clicked. While the grid "
        "is up, `cancel` and `escape` do the same."
    ),
}
GRID_FALLBACK_SENTENCE = "Works with the numbered zones over the screen."

# Section keys come from the action field; entries split on the
# target so the media keys land under their own heading.
SECTION_ORDER = (
    "media_keys",
    "other_keys",
    "insert",
    "kde",
    "move_window",
    "geometry",
    "launch",
    "open_app",
    "focus_window",
    "atspi",
    "grid",
    "mode",
    "hotword",
)
SECTION_TITLES = {
    "media_keys": "Volume and media",
    "other_keys": "Keys and shortcuts",
    "insert": "Punctuation and symbols",
    "kde": "Windows and desktops",
    "move_window": "Moving a window to another desktop",
    "geometry": "Window size and screen positions",
    "launch": "Opening programs",
    "open_app": "Opening installed programs by name",
    "focus_window": "Bringing a window to you by name",
    "atspi": "Clicking things by name",
    "grid": "Pointing at the screen with numbered zones",
    "mode": "Listening modes",
    "hotword": "Waking the program up",
}
SECTION_INTROS = {
    "media_keys": (
        "These phrases act like the media keys on a keyboard. They start and "
        "pause music or video, mute the sound, and change the volume."
    ),
    "other_keys": (
        "These phrases press a single key or a key combination, exactly as "
        "if you pressed it yourself."
    ),
    "insert": (
        "Say one of these phrases on its own while dictating and that mark "
        "is typed at the cursor. The whole sentence has to be the phrase, "
        "so the word period inside a longer sentence stays the word. "
        "`new line` and `new paragraph` press Enter — listed above with "
        "the keys they press."
    ),
    "kde": (
        "These commands run the keyboard shortcuts that KDE already has "
        "built in, so the result matches pressing the shortcut by hand. They "
        "cover moving, sizing and closing windows, switching between windows "
        "and desktops, and opening the overview."
    ),
    "move_window": (
        "These phrases send the window you are using to another desktop. "
        "Your own view stays on the desktop you were looking at."
    ),
    "geometry": (
        "These phrases grow, shrink or move the window you are using so "
        "that it fills a named part of the screen."
    ),
    "launch": "These phrases start programs for you.",
    "open_app": (
        "This phrase looks the program up by name at the moment you say "
        "it, among the programs the desktop already knows — the ones the "
        "application menu lists. Say all of the program's name, or enough "
        "of it that only one program can mean it."
    ),
    "focus_window": (
        "This phrase brings an already-open window to the front of the "
        "desktop you are using. Say the whole window title, or enough of "
        "it that only one open window can mean it; a program name usually "
        "works too. Windows on other desktops are left where they are."
    ),
    "atspi": (
        "These commands work with the buttons, menu items and fields inside "
        "the window you are using. You name the thing you want, and the "
        "program does the clicking or the focusing for you. `right click` "
        "and `middle click` open the thing's menu or a new tab, the way "
        "the real mouse buttons do."
    ),
    "grid": (
        "The grid points at anything on the screen, including things the "
        "desktop cannot name — a picture, a game tile, a button drawn by "
        "the program itself. Nine numbered zones cover the area, each "
        "number you say zooms into one zone, and a click command said "
        "with a number clicks that zone right where you are — the grid "
        "never clicks on its own."
    ),
    "mode": (
        "The program listens in one mode at a time. These phrases switch "
        "between the modes, and each mode decides what happens to words that "
        "are not commands."
    ),
    "hotword": (
        "While the program sleeps, the microphone runs but answers nothing "
        "except a wake phrase. These phrases start the sleep and end it."
    ),
}
UNGROUPED_SECTION_INTRO = "These commands fall outside the groups above."


@dataclass(frozen=True)
class MapEntry:
    say: str
    also: tuple[str, ...]
    action: str
    target: str
    takes_arguments: bool
    asks_first: bool
    repeatable: bool
    # app_targets mirrors the map's optional [command.in] table: one
    # (app id, replacement target) pair per app that overrides the key.
    app_targets: tuple[tuple[str, str], ...]


def _read_entries(map_text: str) -> list[MapEntry]:
    parsed: dict[str, Any] = tomllib.loads(map_text)
    return [
        MapEntry(
            say=row["say"],
            also=tuple(row.get("also", [])),
            action=row["action"],
            target=row.get("target", ""),
            takes_arguments=bool(row.get("args", False)),
            asks_first=bool(row.get("confirm", False)),
            repeatable=bool(row.get("repeatable", False)),
            app_targets=tuple(row.get("in", {}).items()),
        )
        for row in parsed["command"]
    ]


def _phrase_join(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _quoted(text: str) -> str:
    return f'"{text}"'


def _single_key_text(target: str) -> str:
    if target in SINGLE_KEY_WORDS:
        return SINGLE_KEY_WORDS[target]
    if len(target) == 1 and target.isalpha():
        return target.upper()
    return target


def _chord_text(target: str) -> str:
    tokens = target.split("+")
    words: list[str] = []
    for token in tokens:
        if token in CHORD_TOKEN_RENAMES:
            words.append(CHORD_TOKEN_RENAMES[token])
        elif len(token) == 1 and token.isalpha():
            words.append(token.upper())
        else:
            words.append(token)
    return "+".join(words)


def _key_press_text(target: str) -> str:
    if "+" in target:
        return _chord_text(target)
    return _single_key_text(target)


def _keys_effect(entry: MapEntry) -> str:
    sentence = f"Presses {_key_press_text(entry.target)}."
    apps_by_pressing: dict[str, list[str]] = {}
    for app_id, target in entry.app_targets:
        apps_by_pressing.setdefault(_key_press_text(target), []).append(app_id)
    for pressing, app_ids in apps_by_pressing.items():
        names = _phrase_join([f"`{app_id}`" for app_id in app_ids])
        sentence += f" In {names} it presses {pressing}."
    return sentence


def _kde_effect(entry: MapEntry) -> str:
    shortcut_name = entry.target.partition("/")[2]
    return f"Runs KDE's own shortcut {_quoted(shortcut_name)}."


def _move_window_effect(entry: MapEntry) -> str:
    return (
        f"Moves the current window to desktop {entry.target}; your view "
        "does not change."
    )


def _geometry_effect(entry: MapEntry) -> str:
    band_words = entry.target.replace("-", " ")
    if entry.target in GEOMETRY_BAND_WORDS:
        return f"Fills the {band_words} of the screen, touching the screen edge."
    if entry.target == "center":
        return "Moves the window to the middle of the screen, keeping its size."
    return f"Resizes the window to the {band_words} layout."


def _launch_effect(entry: MapEntry) -> str:
    app_name = LAUNCH_APP_NAMES.get(entry.target, entry.target)
    return f"Opens {app_name}."


def _open_app_effect(entry: MapEntry) -> str:
    return OPEN_APP_EFFECT_SENTENCE


def _focus_window_effect(entry: MapEntry) -> str:
    return FOCUS_WINDOW_EFFECT_SENTENCE


def _grid_effect(entry: MapEntry) -> str:
    return GRID_EFFECT_SENTENCES.get(entry.target, GRID_FALLBACK_SENTENCE)


def _atspi_effect(entry: MapEntry) -> str:
    return ATSPI_EFFECT_SENTENCES.get(entry.target, ATSPI_FALLBACK_SENTENCE)


def _mode_effect(entry: MapEntry) -> str:
    return MODE_EFFECT_SENTENCES.get(entry.target, MODE_FALLBACK_SENTENCE)


def _hotword_effect(entry: MapEntry) -> str:
    return HOTWORD_EFFECT_SENTENCES.get(entry.target, HOTWORD_FALLBACK_SENTENCE)


def _insert_effect(entry: MapEntry) -> str:
    return INSERT_EFFECT_SENTENCES.get(
        entry.target, INSERT_FALLBACK_SENTENCE_TEMPLATE.format(target=entry.target)
    )


EFFECT_BUILDERS = {
    "keys": _keys_effect,
    "kde": _kde_effect,
    "move_window": _move_window_effect,
    "geometry": _geometry_effect,
    "launch": _launch_effect,
    "open_app": _open_app_effect,
    "focus_window": _focus_window_effect,
    "grid": _grid_effect,
    "atspi": _atspi_effect,
    "mode": _mode_effect,
    "hotword": _hotword_effect,
    "insert": _insert_effect,
}


def _effect_sentence(entry: MapEntry) -> str:
    builder = EFFECT_BUILDERS.get(entry.action)
    sentence = UNGROUPED_EFFECT_SENTENCE if builder is None else builder(entry)
    if entry.asks_first:
        sentence += CONFIRM_NOTE
    if entry.repeatable:
        sentence += REPEATABLE_NOTE
    return sentence


def _section_key(entry: MapEntry) -> str:
    if entry.action == "keys":
        if entry.target.startswith("XF86"):
            return "media_keys"
        return "other_keys"
    return entry.action


def _table_row(entry: MapEntry) -> str:
    # One cell lists every phrase that fires the row, comma-separated:
    # the primary phrase first, then the map's also-phrases.
    say_text = ", ".join(f"`{phrase}`" for phrase in (entry.say, *entry.also))
    return f"| {say_text} | {_effect_sentence(entry)} |"


def _render_section(section_key: str, entries: list[MapEntry]) -> list[str]:
    title = SECTION_TITLES.get(section_key, section_key)
    intro = SECTION_INTROS.get(section_key, UNGROUPED_SECTION_INTRO)
    lines = [f"## {title}", "", textwrap.fill(intro, width=PAGE_TEXT_WIDTH), ""]
    lines.append("| Say | What happens |")
    lines.append("|---|---|")
    lines.extend(_table_row(entry) for entry in entries)
    return lines


def render_reference(map_text: str) -> str:
    """Render the whole reference page (markdown) from map TOML text."""
    entries = _read_entries(map_text)
    grouped: dict[str, list[MapEntry]] = {}
    for entry in entries:
        grouped.setdefault(_section_key(entry), []).append(entry)
    ordered_keys = [key for key in SECTION_ORDER if key in grouped]
    ordered_keys += [key for key in grouped if key not in SECTION_ORDER]

    blocks: list[list[str]] = [
        [
            "# Command Reference",
            "",
            PAGE_INTRO,
            "",
            textwrap.fill(COUNT_INTRO, width=PAGE_TEXT_WIDTH),
        ]
    ]
    blocks.extend(
        _render_section(section_key, grouped[section_key])
        for section_key in ordered_keys
    )
    return "\n\n".join("\n".join(block) for block in blocks) + "\n"


def main() -> None:
    """Rewrite the page from the map, print the counts."""
    map_text = MAP_PATH.read_text(encoding="utf-8")
    entries = _read_entries(map_text)
    phrase_count = sum(1 + len(entry.also) for entry in entries)
    PAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PAGE_PATH.write_text(render_reference(map_text), encoding="utf-8")
    print(
        f"Wrote {PAGE_PATH.relative_to(REPO)} from {MAP_PATH.relative_to(REPO)}: "
        f"{len(entries)} commands, {phrase_count} phrases."
    )


if __name__ == "__main__":
    main()
