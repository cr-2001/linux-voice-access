#!/usr/bin/env python
"""Command-router core: normalize, exact match, schema, audit, `in` overrides.

Run: python tests/test_grammar.py (real loader; no X, no binaries needed).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import grammar
from linux_voice_access import text as linux_voice_access_text


def resolve(cmd, app_class):
    """The map `in` override resolution as the runtime does it:
    text.chord_for_app is what executors.run applies to the keystroke and
    what the daemon's loud and ARMED lines print: exact lower-cased
    identity, then the reverse-DNS short name."""
    return linux_voice_access_text.chord_for_app(app_class, cmd.target, cmd.in_)


REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"


def errmsg(fn, *a, **kw) -> str:
    """Message of the ValueError fn raises; '' on success or a wrong type,
    so message-content checks also pin the exception class."""
    try:
        fn(*a, **kw)
    except ValueError as exc:
        return str(exc)
    except Exception:
        return ""
    return ""


def load(path: Path) -> grammar.CommandMap:
    """load_map with the informational stderr line silenced."""
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(path)


def stderr_of(fn, *a, **kw) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf), contextlib.suppress(Exception):
        fn(*a, **kw)
    return buf.getvalue()


def write_map(tmp: Path, text: str, audit: bool = True) -> Path:
    """Synthetic map (always named commands.toml, the SUMS entry name) +
    matching audit file unless audit=False."""
    path = tmp / "commands.toml"
    path.write_text(text, encoding="utf-8")
    if audit:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return path


# --- 1. normalize ------------------------------------------------------------


def test_normalize_folds_case_punctuation_and_unicode_into_lowercase_words_or_empties():
    assert grammar.normalize("Page DOWN") == "page down", "case folds"
    assert grammar.normalize("Page down!") == "page down", "punctuation stripped"
    assert grammar.normalize("page-down?") == "page down", "punctuation splits words"
    assert grammar.normalize(" \u00a0PAGE\u00a0DOWN\u00a0\u00a0 ") == "page down", (
        "NBSP + whitespace collapsed"
    )
    assert grammar.normalize("\ufb01le") == "file", "NFKC ligature folded"
    assert grammar.normalize("\uff30age") == "page", "NFKC fullwidth folded"
    assert grammar.normalize("page\t\ndown") == "page down", "tabs/newlines collapsed"
    assert grammar.normalize("") == "", "empty stays empty"
    assert grammar.normalize("   \t\u00a0 ") == "", "whitespace-only empties"
    assert grammar.normalize("!! —?") == "", "punctuation-only empties"


# --- 2. exact-phrase match ----------------------------------------------------

MAP = """\
version = 1

[[command]]
say = "Page Down!"
action = "keys"
target = "Next"
[command.in]
Konsole = "Shift+Next"

[[command]]
say = "show overview"
action = "kde"
target = "kwin/Overview"
"""


def test_the_map_matches_only_whole_normalized_utterances_and_never_a_word_inside_a_sentence():
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, MAP))
    assert len(cm.commands) == 2, "map loaded"
    hit = cm.match_command("page down")
    assert hit is not None and hit.action == "keys", "exact hit"
    assert hit is not None and hit.raw == "Page Down!", "raw phrase kept for logs"
    assert cm.match_command("PAGE DOWN!") is hit, "hit through punctuation+case"
    assert (
        cm.match_command("Show Overview") is not None
        and cm.match_command("Show Overview").action == "kde"
    ), "map-side normalization too"
    assert hit is not None and hit.in_ == {"konsole": "Shift+Next"}, "`in` keys lower-cased at load"
    assert cm.match_command("please page down now") is None, "longer sentence does NOT match"
    assert cm.match_command("page down the file") is None, "trailing words do NOT match"
    assert cm.match_command("page") is None, "prefix does NOT match"
    assert cm.match_command("page dow") is None, "almost-phrase does NOT match"
    assert cm.match_command("") is None, "empty utterance -> None"
    assert cm.match_command("!!!") is None, "punctuation-only utterance -> None"


# --- 2b. aliases: `also` phrases -----------------------------------

ALIAS_MAP = """\
version = 1

[[command]]
say = "Page Down!"
also = ["down", "next page"]
action = "keys"
target = "Next"
[command.in]
Konsole = "Shift+Next"

[[command]]
say = "go back"
also = ["back"]
action = "keys"
target = "Escape"
"""


def test_an_alias_is_a_full_phrase_firing_the_same_entry_as_its_say_and_nothing_inside_a_sentence():
    """An alias is a phrase, not a hint: exact whole-utterance matching, the
    entry's own action, and the same collision rules as `say`."""
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, ALIAS_MAP))
    assert cm.commands[0].aliases == ("down", "next page"), "aliases stored normalized"
    assert (
        cm.commands[1].aliases == ("back",) and load(write_map(d, MAP)).commands[0].aliases == ()
    ), "an entry with no `also` has no aliases"
    pd = cm.match_command("page down")
    assert cm.match_command("down") is pd, "alias hit IS the say hit"
    assert (
        cm.match_command("down").action == "keys"
        and cm.match_command("down").target == "Next"
        and cm.match_command("down").raw == "Page Down!"
    ), "alias hit carries the reviewed action"
    assert cm.match_command("  DOWN! ") is pd and cm.match_command("Down") is pd, (
        "alias hit goes through normalize too"
    )
    assert cm.match_command("Next Page") is pd and cm.match_command("next-page") is pd, (
        "multi-word alias matches like say"
    )
    assert cm.match_command("back").target == "Escape", "second entry's alias hits"
    assert resolve(cm.match_command("down"), "konsole") == "Shift+Next", (
        "alias hit resolves the per-app target"
    )
    # A sentence is never equal to a phrase, so an alias inside a sentence
    # stays dictation.
    assert cm.match_command("please write it down now") is None, (
        "sentence containing an alias does NOT match"
    )
    assert (
        cm.match_command("down the aisle") is None and cm.match_command("back of the room") is None
    ), "alias as a prefix of dictation does NOT match"
    assert cm.match_command("go back later") is None, (
        "alias inside a longer utterance does NOT match"
    )
    assert cm.phrases() == ("page down", "down", "next page", "go back", "back"), (
        "phrases() is say + aliases in map order"
    )
    assert all(cm.match_command(p) is not None for p in cm.phrases()) and len(
        set(cm.phrases())
    ) == len(cm.phrases()), "phrases() covers every matchable phrase"


# --- 3. strict schema ---------------------------------------------------------


def test_load_map_refuses_every_schema_violation_naming_the_entry_and_the_bad_field():
    d = Path(tempfile.mkdtemp())

    def bad(name: str, body: str, *needles: str) -> None:
        msg = errmsg(load, write_map(d, body))
        ok = bool(msg) and all(n in msg for n in needles)
        assert ok, name
        if not ok:
            print(f"  message was: {msg!r}")

    bad("version 2 rejected", "version = 2\n", "version", "2")
    bad("missing version rejected", "[[command]]\n", "version")
    bad("unknown top-level key rejected", "version = 1\ncommands = []\n", "unknown", "commands")
    bad(
        "unknown action rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "teleport"\ntarget = "t"\n',
        "action",
        "kde|keys|launch",
        "teleport",
    )
    bad(
        "missing target rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\n',
        "target",
        "command #1",
    )
    bad(
        "blank say rejected",
        'version = 1\n[[command]]\nsay = "!!"\naction = "keys"\ntarget = "t"\n',
        "say",
    )
    bad(
        "unknown entry key rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\ntargets = "t2"\n',
        "unknown",
        "targets",
    )
    bad(
        "`in` not a table rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\nin = "konsole"\n',
        "in",
    )
    bad(
        "`in` value not a string rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\n[command.in]\nkonsole = 5\n',
        "in.konsole",
    )
    bad(
        "`in` keys colliding case-insensitively rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\n[command.in]\nKonsole = "a"\nkonsole = "b"\n',
        "konsole",
    )
    bad(
        "bad action names the entry",
        'version = 1\n[[command]]\nsay = "ok"\naction = "keys"\ntarget = "t"\n'
        '[[command]]\nsay = "bad"\naction = "warp"\ntarget = "t"\n',
        "command #2",
        "warp",
    )
    bad(
        "duplicate say rejected (via normalization)",
        'version = 1\n[[command]]\nsay = "Page Down!"\naction = "keys"\ntarget = "Next"\n'
        '[[command]]\nsay = "page down"\naction = "keys"\ntarget = "Prior"\n',
        "duplicate",
        "page down",
        "#1",
        "#2",
    )
    # `also` is a list of phrases in the same match space as say.
    bad(
        "also not an array rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = "y"\naction = "keys"\ntarget = "t"\n',
        "also",
        "array",
    )
    bad(
        "also entry not a string rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = [5]\naction = "keys"\ntarget = "t"\n',
        "also",
        "string",
    )
    bad(
        "also entry that normalizes to nothing rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = ["!!"]\naction = "keys"\ntarget = "t"\n',
        "also",
        "non-empty",
    )
    bad(
        "alias equal to its own say rejected",
        'version = 1\n[[command]]\nsay = "down"\nalso = ["Down!"]\naction = "keys"\ntarget = "t"\n',
        "twice",
        "down",
        "#1",
    )
    bad(
        "alias equal to another command's say rejected",
        'version = 1\n[[command]]\nsay = "page down"\nalso = ["down"]\n'
        'action = "keys"\ntarget = "Next"\n'
        '[[command]]\nsay = "down"\naction = "keys"\ntarget = "Prior"\n',
        "duplicate",
        "down",
        "#1",
        "#2",
    )
    bad(
        "alias equal to another command's alias rejected",
        'version = 1\n[[command]]\nsay = "a"\nalso = ["down"]\n'
        'action = "keys"\ntarget = "t"\n'
        '[[command]]\nsay = "b"\nalso = ["DOWN"]\naction = "keys"\ntarget = "t"\n',
        "duplicate",
        "down",
        "#1",
        "#2",
    )
    # A valid map with zero commands is legal (and needs no audit file).
    cm = load(write_map(Path(tempfile.mkdtemp()), "version = 1\n", audit=False))
    assert cm.commands == (), "zero-command map without SUMS loads"


# --- 4. sha256 audit ------------------------------------------------------------

AUDITED = 'version = 1\n[[command]]\nsay = "page down"\naction = "keys"\ntarget = "Next"\n'


def test_load_map_refuses_a_command_map_whose_bytes_changed_since_the_audit_and_names_the_remedy():
    d = Path(tempfile.mkdtemp())
    path = write_map(d, AUDITED)
    assert len(load(path).commands) == 1, "audited map loads clean"
    assert load(path).sha256 == hashlib.sha256(path.read_bytes()).hexdigest(), (
        "loaded sha256 matches file bytes"
    )

    path.write_text(AUDITED + "# sneaky edit\n", encoding="utf-8")
    msg = errmsg(load, path)
    assert "changed without re-audit" in msg and "SHA256SUMS" in msg, "tamper detected"

    path.write_text("[[command\n", encoding="utf-8")  # broken TOML too
    assert "changed without re-audit" in errmsg(load, path), (
        "tampered+broken TOML still reports re-audit"
    )

    fresh = write_map(Path(tempfile.mkdtemp()), AUDITED, audit=False)
    msg = errmsg(load, fresh)
    assert "SHA256SUMS" in msg and "sha256sum commands.toml > SHA256SUMS" in msg, (
        "missing SUMS explains how to create it"
    )

    sums = fresh.parent / "SHA256SUMS"
    sums.write_text("0" * 64 + "  other.toml\n", encoding="utf-8")
    assert "no entry" in errmsg(load, fresh), "SUMS without an entry for the map is refused"

    blank = write_map(Path(tempfile.mkdtemp()), "   \n", audit=False)
    assert load(blank).commands == (), "blank map needs no audit file"


# --- 5. absent map --------------------------------------------------------------


def test_a_missing_command_map_loads_as_an_empty_map_that_matches_nothing_and_logs_its_absence():
    missing = Path(tempfile.mkdtemp()) / "commands.toml"
    cm = load(missing)
    assert cm.commands == (), "absent map -> empty map, no raise"
    assert cm.match_command("page down") is None, "absent map matches nothing"
    note = stderr_of(grammar.load_map, missing)
    assert "no command map" in note, "absence is logged"


# --- 6. `in` override resolution (text.chord_for_app, the runtime path) ------


def test_the_per_app_chord_override_matches_by_lowercased_or_reverse_dns_class_and_otherwise_keeps_the_default_target():
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, MAP))
    cmd = cm.match_command("page down")
    assert resolve(cmd, "konsole") == "Shift+Next", "konsole override"
    assert resolve(cmd, "Konsole") == "Shift+Next" and resolve(cmd, "KONSOLE") == "Shift+Next", (
        "app class case-insensitive"
    )
    assert resolve(cmd, "firefox") == "Next", "unknown class -> default target"
    assert resolve(cmd, None) == "Next", "None class -> default target"
    assert resolve(cmd, "") == "Next", "empty class -> default target"
    # KWin reports konsole's identity as the desktopFileName
    # 'org.kde.konsole' on both stacks. The ARMED line and the delivered
    # keystroke resolve one way, through chord_for_app and
    # identity.table_entry_for_identity's short name.
    assert (
        resolve(cmd, "org.kde.konsole") == "Shift+Next"
        and resolve(cmd, "Org.KDE.Konsole") == "Shift+Next"
    ), "reverse-DNS identity finds the konsole override too"
    kde = cm.match_command("show overview")
    assert resolve(kde, "konsole") == "kwin/Overview", "no `in` table -> target always"


# --- 7. the shipped sample map ----------------------------------------------------


def shipped_command_map() -> grammar.CommandMap:
    """The shipped map, loaded with the informational stderr line silenced."""
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(SHIPPED_MAP)


def shipped_command_map_load_log() -> str:
    """What loading the shipped map writes to stderr."""
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        grammar.load_map(SHIPPED_MAP)
    return buf.getvalue()


def destructive_rows(shipped: grammar.CommandMap) -> list:
    """The three confirmation-flagged rows, in map order."""
    return [shipped.match_command(say) for say in ("close window", "quit", "close tab")]


def test_the_shipped_map_loads_under_the_hash_pinned_in_sha256sums():
    shipped = shipped_command_map()
    sums = (SHIPPED_MAP.parent / "SHA256SUMS").read_text(encoding="utf-8")
    assert len(shipped.commands) == 138, "shipped map loads clean"
    assert sums.split() == [shipped.sha256, "commands.toml"], "SHA256SUMS holds the live hash"


def test_every_shipped_row_names_a_known_action_a_non_empty_target_and_a_unique_phrase():
    shipped = shipped_command_map()
    assert len(shipped.phrases()) == 183, "shipped map carries 183 matchable phrases"
    assert all(row.action in grammar.ACTIONS for row in shipped.commands), (
        "shipped actions all known"
    )
    assert all(
        row.target.strip()
        for row in shipped.commands
        if row.action not in grammar.TARGETLESS_ACTIONS
    ), "shipped targets all non-empty (open_app takes none)"
    assert len(set(shipped.phrases())) == len(shipped.phrases()) == 183, (
        "shipped phrases (say + also) unique"
    )


def test_the_navigation_rows_say_the_arrow_words_whole_and_keep_the_longer_sayings_as_aliases():
    # "up"/"down" are the arrow entries: a rescued one-word utterance is a
    # cursor move, and the page commands page only when said in full.
    # The bare word is the command: 'go back'/'go forward' are aliases of
    # the history entries and 'hit enter'/'press enter' of 'enter', never
    # standalone entries.
    shipped = shipped_command_map()
    says = {row.say for row in shipped.commands}
    targets = {row.say: row.target for row in shipped.commands}
    assert targets.get("up") == "Up" and targets.get("down") == "Down", (
        "up/down are standalone arrow entries, not page aliases"
    )
    assert not any(
        row.aliases for row in shipped.commands if row.say in ("page up", "page down")
    ), "the page commands carry no one-word aliases"
    assert {
        "back",
        "forward",
        "escape",
        "home",
        "end",
        "enter",
        "left",
        "right",
        "up",
        "down",
    } <= says, "navigation says present"
    assert {"go back", "go forward", "hit enter", "press enter"} <= set(shipped.phrases()) and not {
        "go back",
        "go forward",
        "hit enter",
        "press enter",
    } & says, "navigation aliases are aliases, not standalone entries"
    assert (
        shipped.match_command("go back") is shipped.match_command("back")
        and shipped.match_command("go forward") is shipped.match_command("forward")
        and shipped.match_command("press enter") is shipped.match_command("enter")
    ), "a navigation alias fires the same entry as its say"


def test_the_space_row_and_its_aliases_toggle_the_focused_window_while_pause_and_play_stay_media_keysyms():
    # The focused-window toggle is one keys entry; Space reaches the app's
    # own binding (KWin consumes no shortcut for it), the aliases are
    # sayings of the same entry, and the media key stays untouched.
    shipped = shipped_command_map()
    space = shipped.match_command("space")
    assert space is not None and space.action == "keys" and space.target == "Space", (
        "space is a keys entry on the Space keysym"
    )
    assert all(
        shipped.match_command(alias) is space for alias in ("space bar", "pause this", "play this")
    ), "the focused-toggle aliases fire the same entry"
    assert (
        shipped.match_command("pause").action == "keys"
        and shipped.match_command("play").target == "XF86AudioPlay"
    ), "the media toggle is still the consumer keysym"


def test_the_snap_rows_name_the_quick_tile_and_closed_set_targets_with_snap_up_and_down_as_aliases():
    # Geometry verbs: native rows name the internal action the guests'
    # [kwin] section carries (both stacks); the
    # arithmetic rows carry the closed placement-target grammar; the
    # snap-up/snap-down and move-window-to-screen sayings are aliases.
    shipped = shipped_command_map()
    assert all(
        shipped.match_command(phrase).action == "kde"
        and shipped.match_command(phrase).target == f"kwin/Window Quick Tile {action}"
        for phrase, action in (
            ("snap left", "Left"),
            ("snap right", "Right"),
            ("snap top", "Top"),
            ("snap bottom", "Bottom"),
            ("snap top left", "Top Left"),
            ("snap top right", "Top Right"),
            ("snap bottom left", "Bottom Left"),
            ("snap bottom right", "Bottom Right"),
        )
    ), "the snap halves and corners name the quick-tile actions"
    assert (
        shipped.match_command("snap up") is shipped.match_command("snap top")
        and shipped.match_command("snap down") is shipped.match_command("snap bottom")
        and not {"snap up", "snap down"} & {row.say for row in shipped.commands}
    ), "snap up/snap down are aliases of the vertical halves"
    assert all(
        shipped.match_command(phrase).action == "geometry"
        and shipped.match_command(phrase).target == target
        for phrase, target in (
            ("snap left third", "left-third"),
            ("snap left two thirds", "left-two-thirds"),
            ("snap right third", "right-third"),
            ("snap right two thirds", "right-two-thirds"),
            ("snap top third", "top-third"),
            ("snap top two thirds", "top-two-thirds"),
            ("snap bottom third", "bottom-third"),
            ("snap bottom two thirds", "bottom-two-thirds"),
            ("center", "center"),
        )
    ), "thirds ride the arithmetic lane with closed-set targets"


def test_the_window_state_and_screen_move_rows_name_the_guest_verified_kwin_actions():
    # The carved-out screen verbs are their own rows: guest-verified kwin
    # internal names, both stacks (guest-verified
    # ).
    shipped = shipped_command_map()
    assert (
        shipped.match_command("maximize").target == "kwin/Window Maximize"
        and shipped.match_command("restore").target == "kwin/Window Restore"
        and shipped.match_command("minimize").action == "kde"
        and shipped.match_command("minimize").target == "kwin/Window Minimize"
    ), "maximize/restore/minimize name the guest-verified actions"
    assert shipped.match_command("minimize this") is shipped.match_command(
        "minimize"
    ) and "minimize this" not in {row.say for row in shipped.commands}, (
        "minimize this is an alias of minimize, not an entry"
    )
    assert (
        shipped.match_command("window to next screen").target == "kwin/Window to Next Screen"
        and shipped.match_command("window to previous screen").action == "kde"
        and shipped.match_command("window to previous screen").target
        == "kwin/Window to Previous Screen"
    ), "the screen moves are kde rows on the guest-verified actions"


def test_the_close_window_and_quit_rows_drive_the_guest_verified_window_close_action():
    # The first destructive verb, confirmation-gated by declaration.
    # 'Window Close' is the only close-shaped kwin action, registered on
    # both stacks (guest-).
    shipped = shipped_command_map()
    close = shipped.match_command("close window")
    assert close is not None and close.action == "kde" and close.target == "kwin/Window Close", (
        "close window is the kde row on the guest-verified close action"
    )
    assert (
        shipped.match_command("quit").action == "kde"
        and shipped.match_command("quit").target == "kwin/Window Close"
    ), "quit is the kde row on the guest-verified close action"


def test_the_three_destructive_rows_arm_the_confirmation_lane_by_declaration():
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    assert close.confirm is True and [row.say for row in shipped.commands if row.confirm] == [
        "close window",
        "quit",
        "close tab",
    ], "close window arms the confirmation lane (one of three flagged rows)"
    assert quit_row.confirm is True and tab.confirm is True, (
        "the new rows arm too (destructive tier by declaration)"
    )


def test_the_destructive_rows_keep_every_alias_and_normalization_variant_on_the_same_row():
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    says = {row.say for row in shipped.commands}
    assert (
        all(
            shipped.match_command(alias) is close
            for alias in ("close the window", "close this window")
        )
        and not {"close the window", "close this window"} & says
    ), "the close aliases are sayings of the SAME entry, not entries"
    assert all(
        shipped.match_command(variant) is close
        for variant in ("Close the Window!", "CLOSE  WINDOW", "close-window")
    ), "normalization variants all reach the close row"
    assert (
        all(shipped.match_command(alias) is quit_row for alias in ("quit app", "exit app"))
        and shipped.match_command("close the tab") is tab
        and not {"quit app", "exit app", "close the tab"} & says
    ), "the new rows' aliases are sayings of the SAME entry, not entries"
    assert all(
        shipped.match_command(variant) is quit_row for variant in ("Quit!", "QUIT APP", "exit-app")
    ) and all(
        shipped.match_command(variant) is tab for variant in ("Close the Tab!", "CLOSE TAB")
    ), "normalization variants all reach the new rows"


def test_the_close_tab_row_sends_the_browser_chord_and_the_konsole_override_at_runtime():
    # Per-app tab-close chords, guest-measured on both stacks
    #: firefox 161.0 closes the active tab on Ctrl+W and
    # ignores Ctrl+Shift+W; konsole 26.04.3 closes it on Ctrl+Shift+W and
    # ignores Ctrl+W (bash erase-word eats it at the prompt). konsole
    # binds no Ctrl+q (measured silent no-op), so quit rides the same kde
    # path as `close window`.
    shipped = shipped_command_map()
    tab = shipped.match_command("close tab")
    assert (
        tab is not None
        and tab.action == "keys"
        and tab.target == "Ctrl+w"
        and tab.in_ == {"konsole": "Ctrl+Shift+w"}
    ), "close tab is the keys row on the browser chord with the konsole override"
    assert (
        resolve(tab, "konsole") == "Ctrl+Shift+w"
        and resolve(tab, "org.kde.konsole") == "Ctrl+Shift+w"
        and resolve(tab, "Firefox") == "Ctrl+w"
        and resolve(tab, None) == "Ctrl+w"
    ), "the runtime resolver sends konsole the override and firefox the default"


def test_no_other_phrase_or_verb_prefix_resolves_to_a_confirmation_flagged_row():
    # No other phrase in the map normalizes into a flagged row's phrases,
    # and none of those phrases is a click-verb prefix. load_map refuses a
    # shared phrase; this pins the wider shadowing.
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    for row, label in ((close, "close window"), (quit_row, "quit"), (tab, "close tab")):
        assert all(
            shipped.match_command(phrase) is not row
            for phrase in shipped.phrases()
            if phrase not in (row.say, *row.aliases)
        ), f"no other phrase resolves to the {label} row"
        assert shipped.match_prefixed_command(row.say) is None and all(
            shipped.match_prefixed_command(alias) is None for alias in row.aliases
        ), f"the {label} phrases are not a verb prefix either"


def test_the_rows_next_to_the_destructive_verbs_keep_their_own_targets():
    shipped = shipped_command_map()
    assert shipped.match_command("switch window").target == "Alt+Tab" and shipped.match_command(
        "minimize this"
    ) is shipped.match_command("minimize"), "switch window and minimize keep their own rows"
    assert (
        shipped.match_command("new tab").target == "Ctrl+t"
        and shipped.match_command("tab left").target == "Ctrl+Prior"
        and shipped.match_command("previous tab").target == "Ctrl+Tab"
    ), "the tab neighbours keep their own rows"


def test_the_click_family_rows_share_the_verb_shape_and_keep_their_own_targets():
    shipped = shipped_command_map()
    click = shipped.match_prefixed_command("click save")
    left = shipped.match_prefixed_command("left click save")
    right = shipped.match_prefixed_command("right click save")
    middle = shipped.match_prefixed_command("middle click save")
    assert click is not None and left is not None and left[0] is click[0], (
        "`left click` is the `click` row's alias — the same activation"
    )
    assert right is not None and right[0].target == "right_click", (
        "right click is its own verb row"
    )
    assert middle is not None and middle[0].target == "middle_click", (
        "middle click is its own verb row"
    )
    assert (click[1], left[1], right[1], middle[1]) == ("save",) * 4, (
        "every verb of the family hands its row the same argument"
    )
    assert shipped.match_prefixed_command("right-click save") == right, (
        "the hyphen spelling normalizes onto the same row"
    )
    assert shipped.match_prefixed_command("middle click five")[1] == "five", (
        "a number word is a plain argument — the lanes above decode it"
    )


def test_the_load_log_names_the_map_file_its_hash_and_the_row_count_without_any_phrase_or_target():
    shipped = shipped_command_map()
    log = shipped_command_map_load_log()
    assert str(SHIPPED_MAP.name) in log and shipped.sha256 in log and "138 commands" in log, (
        "log line has path + sha256 + count"
    )
    lowered = log.lower()
    assert all(
        word not in lowered
        for word in (
            "page",
            "konsole",
            "overview",
            "xf86",
            "play",
            "pause",
            "down",
            "up",
            "back",
            "forward",
            "escape",
            "home",
            "end",
            "enter",
            "left",
            "right",
            "reload",
            "refresh",
        )
    ), "log line carries no phrases/targets"
