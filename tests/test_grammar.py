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

from voicectl import grammar
from voicectl import text as voicectl_text


def resolve(cmd, app_class):
    """The map `in` override resolution as the runtime does it:
    text.chord_for_app is what executors.run applies to the keystroke and
    what the daemon's loud and ARMED lines print: exact lower-cased
    identity, then the reverse-DNS short name."""
    return voicectl_text.chord_for_app(app_class, cmd.target, cmd.in_)

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

from _support import check, summary  # noqa: E402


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
    with contextlib.redirect_stderr(buf):
        try:
            fn(*a, **kw)
        except Exception:
            pass
    return buf.getvalue()


def write_map(tmp: Path, text: str, audit: bool = True) -> Path:
    """Synthetic map (always named commands.toml, the SUMS entry name) +
    matching audit file unless audit=False."""
    path = tmp / "commands.toml"
    path.write_text(text, encoding="utf-8")
    if audit:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n",
                                        encoding="utf-8")
    return path


# --- 1. normalize ------------------------------------------------------------

def test_normalize_folds_case_punctuation_and_unicode_into_lowercase_words_or_empties():
    check("case folds", grammar.normalize("Page DOWN") == "page down")
    check("punctuation stripped", grammar.normalize("Page down!") == "page down")
    check("punctuation splits words",
          grammar.normalize("page-down?") == "page down")
    check("NBSP + whitespace collapsed",
          grammar.normalize(" \u00a0PAGE\u00a0DOWN\u00a0\u00a0 ") == "page down")
    check("NFKC ligature folded", grammar.normalize("\ufb01le") == "file")
    check("NFKC fullwidth folded", grammar.normalize("\uff30age") == "page")
    check("tabs/newlines collapsed",
          grammar.normalize("page\t\ndown") == "page down")
    check("empty stays empty", grammar.normalize("") == "")
    check("whitespace-only empties", grammar.normalize("   \t\u00a0 ") == "")
    check("punctuation-only empties", grammar.normalize("!! —?") == "")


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
    check("map loaded", len(cm.commands) == 2)
    hit = cm.match_command("page down")
    check("exact hit", hit is not None and hit.action == "keys")
    check("raw phrase kept for logs", hit is not None and hit.raw == "Page Down!")
    check("hit through punctuation+case", cm.match_command("PAGE DOWN!") is hit)
    check("map-side normalization too",
          cm.match_command("Show Overview") is not None
          and cm.match_command("Show Overview").action == "kde")
    check("`in` keys lower-cased at load",
          hit is not None and hit.in_ == {"konsole": "Shift+Next"})
    check("longer sentence does NOT match",
          cm.match_command("please page down now") is None)
    check("trailing words do NOT match", cm.match_command("page down the file") is None)
    check("prefix does NOT match", cm.match_command("page") is None)
    check("almost-phrase does NOT match", cm.match_command("page dow") is None)
    check("empty utterance -> None", cm.match_command("") is None)
    check("punctuation-only utterance -> None", cm.match_command("!!!") is None)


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
    check("aliases stored normalized",
          cm.commands[0].aliases == ("down", "next page"))
    check("an entry with no `also` has no aliases",
          cm.commands[1].aliases == ("back",)
          and load(write_map(d, MAP)).commands[0].aliases == ())
    pd = cm.match_command("page down")
    check("alias hit IS the say hit", cm.match_command("down") is pd)
    check("alias hit carries the reviewed action",
          cm.match_command("down").action == "keys"
          and cm.match_command("down").target == "Next"
          and cm.match_command("down").raw == "Page Down!")
    check("alias hit goes through normalize too",
          cm.match_command("  DOWN! ") is pd and cm.match_command("Down") is pd)
    check("multi-word alias matches like say",
          cm.match_command("Next Page") is pd and cm.match_command("next-page") is pd)
    check("second entry's alias hits", cm.match_command("back").target == "Escape")
    check("alias hit resolves the per-app target",
          resolve(cm.match_command("down"), "konsole") == "Shift+Next")
    # A sentence is never equal to a phrase, so an alias inside a sentence
    # stays dictation.
    check("sentence containing an alias does NOT match",
          cm.match_command("please write it down now") is None)
    check("alias as a prefix of dictation does NOT match",
          cm.match_command("down the aisle") is None
          and cm.match_command("back of the room") is None)
    check("alias inside a longer utterance does NOT match",
          cm.match_command("go back later") is None)
    check("phrases() is say + aliases in map order",
          cm.phrases() == ("page down", "down", "next page", "go back",
                           "back"))
    check("phrases() covers every matchable phrase",
          all(cm.match_command(p) is not None for p in cm.phrases())
          and len(set(cm.phrases())) == len(cm.phrases()))


# --- 3. strict schema ---------------------------------------------------------

def test_load_map_refuses_every_schema_violation_naming_the_entry_and_the_bad_field():
    d = Path(tempfile.mkdtemp())

    def bad(name: str, body: str, *needles: str) -> None:
        msg = errmsg(load, write_map(d, body))
        ok = bool(msg) and all(n in msg for n in needles)
        check(name, ok)
        if not ok:
            print(f"  message was: {msg!r}")

    bad("version 2 rejected", 'version = 2\n', "version", "2")
    bad("missing version rejected", '[[command]]\n', "version")
    bad("unknown top-level key rejected",
        'version = 1\ncommands = []\n', "unknown", "commands")
    bad("unknown action rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "teleport"\ntarget = "t"\n',
        "action", "kde|keys|launch", "teleport")
    bad("missing target rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\n',
        "target", "command #1")
    bad("blank say rejected",
        'version = 1\n[[command]]\nsay = "!!"\naction = "keys"\ntarget = "t"\n',
        "say")
    bad("unknown entry key rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\ntargets = "t2"\n',
        "unknown", "targets")
    bad("`in` not a table rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\nin = "konsole"\n',
        "in")
    bad("`in` value not a string rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\n[command.in]\nkonsole = 5\n',
        "in.konsole")
    bad("`in` keys colliding case-insensitively rejected",
        'version = 1\n[[command]]\nsay = "x"\naction = "keys"\ntarget = "t"\n[command.in]\nKonsole = "a"\nkonsole = "b"\n',
        "konsole")
    bad("bad action names the entry",
        'version = 1\n[[command]]\nsay = "ok"\naction = "keys"\ntarget = "t"\n'
        '[[command]]\nsay = "bad"\naction = "warp"\ntarget = "t"\n',
        "command #2", "warp")
    bad("duplicate say rejected (via normalization)",
        'version = 1\n[[command]]\nsay = "Page Down!"\naction = "keys"\ntarget = "Next"\n'
        '[[command]]\nsay = "page down"\naction = "keys"\ntarget = "Prior"\n',
        "duplicate", "page down", "#1", "#2")
    # `also` is a list of phrases in the same match space as say.
    bad("also not an array rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = "y"\naction = "keys"\ntarget = "t"\n',
        "also", "array")
    bad("also entry not a string rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = [5]\naction = "keys"\ntarget = "t"\n',
        "also", "string")
    bad("also entry that normalizes to nothing rejected",
        'version = 1\n[[command]]\nsay = "x"\nalso = ["!!"]\naction = "keys"\ntarget = "t"\n',
        "also", "non-empty")
    bad("alias equal to its own say rejected",
        'version = 1\n[[command]]\nsay = "down"\nalso = ["Down!"]\n'
        'action = "keys"\ntarget = "t"\n',
        "twice", "down", "#1")
    bad("alias equal to another command's say rejected",
        'version = 1\n[[command]]\nsay = "page down"\nalso = ["down"]\n'
        'action = "keys"\ntarget = "Next"\n'
        '[[command]]\nsay = "down"\naction = "keys"\ntarget = "Prior"\n',
        "duplicate", "down", "#1", "#2")
    bad("alias equal to another command's alias rejected",
        'version = 1\n[[command]]\nsay = "a"\nalso = ["down"]\n'
        'action = "keys"\ntarget = "t"\n'
        '[[command]]\nsay = "b"\nalso = ["DOWN"]\naction = "keys"\ntarget = "t"\n',
        "duplicate", "down", "#1", "#2")
    # A valid map with zero commands is legal (and needs no audit file).
    cm = load(write_map(Path(tempfile.mkdtemp()), "version = 1\n",
                        audit=False))
    check("zero-command map without SUMS loads", cm.commands == ())


# --- 4. sha256 audit ------------------------------------------------------------

AUDITED = ('version = 1\n[[command]]\nsay = "page down"\naction = "keys"\n'
           'target = "Next"\n')


def test_load_map_refuses_a_command_map_whose_bytes_changed_since_the_audit_and_names_the_remedy():
    d = Path(tempfile.mkdtemp())
    path = write_map(d, AUDITED)
    check("audited map loads clean", len(load(path).commands) == 1)
    check("loaded sha256 matches file bytes",
          load(path).sha256
          == hashlib.sha256(path.read_bytes()).hexdigest())

    path.write_text(AUDITED + "# sneaky edit\n", encoding="utf-8")
    msg = errmsg(load, path)
    check("tamper detected",
          "changed without re-audit" in msg
          and "SHA256SUMS" in msg)

    path.write_text("[[command\n", encoding="utf-8")  # broken TOML too
    check("tampered+broken TOML still reports re-audit",
          "changed without re-audit" in errmsg(load, path))

    fresh = write_map(Path(tempfile.mkdtemp()), AUDITED, audit=False)
    msg = errmsg(load, fresh)
    check("missing SUMS explains how to create it",
          "SHA256SUMS" in msg
          and "sha256sum commands.toml > SHA256SUMS" in msg)

    sums = fresh.parent / "SHA256SUMS"
    sums.write_text("0" * 64 + "  other.toml\n", encoding="utf-8")
    check("SUMS without an entry for the map is refused",
          "no entry" in errmsg(load, fresh))

    blank = write_map(Path(tempfile.mkdtemp()), "   \n", audit=False)
    check("blank map needs no audit file", load(blank).commands == ())


# --- 5. absent map --------------------------------------------------------------

def test_a_missing_command_map_loads_as_an_empty_map_that_matches_nothing_and_logs_its_absence():
    missing = Path(tempfile.mkdtemp()) / "commands.toml"
    cm = load(missing)
    check("absent map -> empty map, no raise", cm.commands == ())
    check("absent map matches nothing", cm.match_command("page down") is None)
    note = stderr_of(grammar.load_map, missing)
    check("absence is logged", "no command map" in note)


# --- 6. `in` override resolution (text.chord_for_app, the runtime path) ------

def test_the_per_app_chord_override_matches_by_lowercased_or_reverse_dns_class_and_otherwise_keeps_the_default_target():
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, MAP))
    cmd = cm.match_command("page down")
    check("konsole override", resolve(cmd, "konsole") == "Shift+Next")
    check("app class case-insensitive",
          resolve(cmd, "Konsole") == "Shift+Next"
          and resolve(cmd, "KONSOLE") == "Shift+Next")
    check("unknown class -> default target",
          resolve(cmd, "firefox") == "Next")
    check("None class -> default target", resolve(cmd, None) == "Next")
    check("empty class -> default target", resolve(cmd, "") == "Next")
    # KWin reports konsole's identity as the desktopFileName
    # 'org.kde.konsole' on both stacks. The ARMED line and the delivered
    # keystroke resolve one way, through chord_for_app and
    # identity.table_entry_for_identity's short name.
    check("reverse-DNS identity finds the konsole override too",
          resolve(cmd, "org.kde.konsole") == "Shift+Next"
          and resolve(cmd, "Org.KDE.Konsole") == "Shift+Next")
    kde = cm.match_command("show overview")
    check("no `in` table -> target always",
          resolve(kde, "konsole") == "kwin/Overview")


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
    return [shipped.match_command(say)
            for say in ("close window", "quit", "close tab")]


def test_the_shipped_map_loads_under_the_hash_pinned_in_sha256sums():
    shipped = shipped_command_map()
    sums = (SHIPPED_MAP.parent / "SHA256SUMS").read_text(encoding="utf-8")
    check("shipped map loads clean", len(shipped.commands) == 85)
    check("SHA256SUMS holds the live hash",
          sums.split() == [shipped.sha256, "commands.toml"])


def test_every_shipped_row_names_a_known_action_a_non_empty_target_and_a_unique_phrase():
    shipped = shipped_command_map()
    check("shipped map carries 114 matchable phrases",
          len(shipped.phrases()) == 114)
    check("shipped actions all known",
          all(row.action in grammar.ACTIONS for row in shipped.commands))
    check("shipped targets all non-empty",
          all(row.target.strip() for row in shipped.commands))
    check("shipped phrases (say + also) unique",
          len(set(shipped.phrases())) == len(shipped.phrases()) == 114)


def test_the_navigation_rows_say_the_arrow_words_whole_and_keep_the_longer_sayings_as_aliases():
    # "up"/"down" are the arrow entries: a rescued one-word utterance is a
    # cursor move, and the page commands page only when said in full.
    # The bare word is the command: 'go back'/'go forward' are aliases of
    # the history entries and 'hit enter'/'press enter' of 'enter', never
    # standalone entries.
    shipped = shipped_command_map()
    says = {row.say for row in shipped.commands}
    targets = {row.say: row.target for row in shipped.commands}
    check("up/down are standalone arrow entries, not page aliases",
          targets.get("up") == "Up" and targets.get("down") == "Down")
    check("the page commands carry no one-word aliases",
          not any(row.aliases for row in shipped.commands
                  if row.say in ("page up", "page down")))
    check("navigation says present",
          {"back", "forward", "escape", "home", "end", "enter", "left",
           "right", "up", "down"} <= says)
    check("navigation aliases are aliases, not standalone entries",
          {"go back", "go forward", "hit enter", "press enter"}
          <= set(shipped.phrases())
          and not {"go back", "go forward", "hit enter", "press enter"} & says)
    check("a navigation alias fires the same entry as its say",
          shipped.match_command("go back") is shipped.match_command("back")
          and shipped.match_command("go forward") is shipped.match_command("forward")
          and shipped.match_command("press enter") is shipped.match_command("enter"))


def test_the_space_row_and_its_aliases_toggle_the_focused_window_while_pause_and_play_stay_media_keysyms():
    # The focused-window toggle is one keys entry; Space reaches the app's
    # own binding (KWin consumes no shortcut for it), the aliases are
    # sayings of the same entry, and the media key stays untouched.
    shipped = shipped_command_map()
    space = shipped.match_command("space")
    check("space is a keys entry on the Space keysym",
          space is not None and space.action == "keys"
          and space.target == "Space")
    check("the focused-toggle aliases fire the same entry",
          all(shipped.match_command(alias) is space for alias in
              ("space bar", "pause this", "play this")))
    check("the media toggle is still the consumer keysym",
          shipped.match_command("pause").action == "keys"
          and shipped.match_command("play").target == "XF86AudioPlay")


def test_the_snap_rows_name_the_quick_tile_and_closed_set_targets_with_snap_up_and_down_as_aliases():
    # Geometry verbs: native rows name the internal action the guests'
    # [kwin] section carries (both stacks); the
    # arithmetic rows carry the closed placement-target grammar; the
    # snap-up/snap-down and move-window-to-screen sayings are aliases.
    shipped = shipped_command_map()
    check("the snap halves and corners name the quick-tile actions",
          all(shipped.match_command(phrase).action == "kde"
              and shipped.match_command(phrase).target
              == f"kwin/Window Quick Tile {action}"
              for phrase, action in (("snap left", "Left"),
                                     ("snap right", "Right"),
                                     ("snap top", "Top"),
                                     ("snap bottom", "Bottom"),
                                     ("snap top left", "Top Left"),
                                     ("snap top right", "Top Right"),
                                     ("snap bottom left", "Bottom Left"),
                                     ("snap bottom right", "Bottom Right"))))
    check("snap up/snap down are aliases of the vertical halves",
          shipped.match_command("snap up") is shipped.match_command("snap top")
          and shipped.match_command("snap down") is shipped.match_command("snap bottom")
          and not {"snap up", "snap down"}
          & {row.say for row in shipped.commands})
    check("thirds ride the arithmetic lane with closed-set targets",
          all(shipped.match_command(phrase).action == "geometry"
              and shipped.match_command(phrase).target == target
              for phrase, target in (("snap left third", "left-third"),
                                     ("snap left two thirds", "left-two-thirds"),
                                     ("snap right third", "right-third"),
                                     ("snap right two thirds", "right-two-thirds"),
                                     ("snap top third", "top-third"),
                                     ("snap top two thirds", "top-two-thirds"),
                                     ("snap bottom third", "bottom-third"),
                                     ("snap bottom two thirds", "bottom-two-thirds"),
                                     ("center", "center"))))


def test_the_window_state_and_screen_move_rows_name_the_guest_verified_kwin_actions():
    # The carved-out screen verbs are their own rows: guest-verified kwin
    # internal names, both stacks (guest-verified
    #).
    shipped = shipped_command_map()
    check("maximize/restore/minimize name the guest-verified actions",
          shipped.match_command("maximize").target == "kwin/Window Maximize"
          and shipped.match_command("restore").target == "kwin/Window Restore"
          and shipped.match_command("minimize").action == "kde"
          and shipped.match_command("minimize").target == "kwin/Window Minimize")
    check("minimize this is an alias of minimize, not an entry",
          shipped.match_command("minimize this") is shipped.match_command("minimize")
          and "minimize this" not in {row.say for row in shipped.commands})
    check("the screen moves are kde rows on the guest-verified actions",
          shipped.match_command("window to next screen").target
          == "kwin/Window to Next Screen"
          and shipped.match_command("window to previous screen").action == "kde"
          and shipped.match_command("window to previous screen").target
          == "kwin/Window to Previous Screen")


def test_the_close_window_and_quit_rows_drive_the_guest_verified_window_close_action():
    # The first destructive verb, confirmation-gated by declaration.
    # 'Window Close' is the only close-shaped kwin action, registered on
    # both stacks (guest-).
    shipped = shipped_command_map()
    close = shipped.match_command("close window")
    check("close window is the kde row on the guest-verified close action",
          close is not None and close.action == "kde"
          and close.target == "kwin/Window Close")
    check("quit is the kde row on the guest-verified close action",
          shipped.match_command("quit").action == "kde"
          and shipped.match_command("quit").target == "kwin/Window Close")


def test_the_three_destructive_rows_arm_the_confirmation_lane_by_declaration():
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    check("close window arms the confirmation lane (one of three flagged rows)",
          close.confirm is True
          and [row.say for row in shipped.commands if row.confirm]
          == ["close window", "quit", "close tab"])
    check("the new rows arm too (destructive tier by declaration)",
          quit_row.confirm is True and tab.confirm is True)


def test_the_destructive_rows_keep_every_alias_and_normalization_variant_on_the_same_row():
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    says = {row.say for row in shipped.commands}
    check("the close aliases are sayings of the SAME entry, not entries",
          all(shipped.match_command(alias) is close for alias in
              ("close the window", "close this window"))
          and not {"close the window", "close this window"} & says)
    check("normalization variants all reach the close row",
          all(shipped.match_command(variant) is close for variant in
              ("Close the Window!", "CLOSE  WINDOW", "close-window")))
    check("the new rows' aliases are sayings of the SAME entry, not entries",
          all(shipped.match_command(alias) is quit_row
              for alias in ("quit app", "exit app"))
          and shipped.match_command("close the tab") is tab
          and not {"quit app", "exit app", "close the tab"} & says)
    check("normalization variants all reach the new rows",
          all(shipped.match_command(variant) is quit_row for variant in
              ("Quit!", "QUIT APP", "exit-app"))
          and all(shipped.match_command(variant) is tab for variant in
                  ("Close the Tab!", "CLOSE TAB")))


def test_the_close_tab_row_sends_the_browser_chord_and_the_konsole_override_at_runtime():
    # Per-app tab-close chords, guest-measured on both stacks
    #: firefox 161.0 closes the active tab on Ctrl+W and
    # ignores Ctrl+Shift+W; konsole 26.04.3 closes it on Ctrl+Shift+W and
    # ignores Ctrl+W (bash erase-word eats it at the prompt). konsole
    # binds no Ctrl+q (measured silent no-op), so quit rides the same kde
    # path as `close window`.
    shipped = shipped_command_map()
    tab = shipped.match_command("close tab")
    check("close tab is the keys row on the browser chord with the konsole override",
          tab is not None and tab.action == "keys"
          and tab.target == "Ctrl+w"
          and tab.in_ == {"konsole": "Ctrl+Shift+w"})
    check("the runtime resolver sends konsole the override and firefox the default",
          resolve(tab, "konsole") == "Ctrl+Shift+w"
          and resolve(tab, "org.kde.konsole") == "Ctrl+Shift+w"
          and resolve(tab, "Firefox") == "Ctrl+w"
          and resolve(tab, None) == "Ctrl+w")


def test_no_other_phrase_or_verb_prefix_resolves_to_a_confirmation_flagged_row():
    # No other phrase in the map normalizes into a flagged row's phrases,
    # and none of those phrases is a click-verb prefix. load_map refuses a
    # shared phrase; this pins the wider shadowing.
    shipped = shipped_command_map()
    close, quit_row, tab = destructive_rows(shipped)
    for row, label in ((close, "close window"), (quit_row, "quit"),
                       (tab, "close tab")):
        check(f"no other phrase resolves to the {label} row",
              all(shipped.match_command(phrase) is not row
                  for phrase in shipped.phrases()
                  if phrase not in (row.say, *row.aliases)))
        check(f"the {label} phrases are not a verb prefix either",
              shipped.match_prefixed_command(row.say) is None
              and all(shipped.match_prefixed_command(alias) is None
                      for alias in row.aliases))


def test_the_rows_next_to_the_destructive_verbs_keep_their_own_targets():
    shipped = shipped_command_map()
    check("switch window and minimize keep their own rows",
          shipped.match_command("switch window").target == "Alt+Tab"
          and shipped.match_command("minimize this") is shipped.match_command("minimize"))
    check("the tab neighbours keep their own rows",
          shipped.match_command("new tab").target == "Ctrl+t"
          and shipped.match_command("tab left").target == "Ctrl+Prior"
          and shipped.match_command("previous tab").target == "Ctrl+Tab")


def test_the_load_log_names_the_map_file_its_hash_and_the_row_count_without_any_phrase_or_target():
    shipped = shipped_command_map()
    log = shipped_command_map_load_log()
    check("log line has path + sha256 + count",
          str(SHIPPED_MAP.name) in log and shipped.sha256 in log
          and "85 commands" in log)
    lowered = log.lower()
    check("log line carries no phrases/targets",
          all(word not in lowered
              for word in ("page", "konsole", "overview", "xf86", "play",
                           "pause", "down", "up", "back", "forward",
                           "escape", "home", "end", "enter", "left",
                           "right", "reload", "refresh")))


for test in (test_normalize_folds_case_punctuation_and_unicode_into_lowercase_words_or_empties,
             test_the_map_matches_only_whole_normalized_utterances_and_never_a_word_inside_a_sentence,
             test_an_alias_is_a_full_phrase_firing_the_same_entry_as_its_say_and_nothing_inside_a_sentence,
             test_load_map_refuses_every_schema_violation_naming_the_entry_and_the_bad_field,
             test_load_map_refuses_a_command_map_whose_bytes_changed_since_the_audit_and_names_the_remedy,
             test_a_missing_command_map_loads_as_an_empty_map_that_matches_nothing_and_logs_its_absence,
             test_the_per_app_chord_override_matches_by_lowercased_or_reverse_dns_class_and_otherwise_keeps_the_default_target,
             test_the_shipped_map_loads_under_the_hash_pinned_in_sha256sums,
             test_every_shipped_row_names_a_known_action_a_non_empty_target_and_a_unique_phrase,
             test_the_navigation_rows_say_the_arrow_words_whole_and_keep_the_longer_sayings_as_aliases,
             test_the_space_row_and_its_aliases_toggle_the_focused_window_while_pause_and_play_stay_media_keysyms,
             test_the_snap_rows_name_the_quick_tile_and_closed_set_targets_with_snap_up_and_down_as_aliases,
             test_the_window_state_and_screen_move_rows_name_the_guest_verified_kwin_actions,
             test_the_close_window_and_quit_rows_drive_the_guest_verified_window_close_action,
             test_the_three_destructive_rows_arm_the_confirmation_lane_by_declaration,
             test_the_destructive_rows_keep_every_alias_and_normalization_variant_on_the_same_row,
             test_the_close_tab_row_sends_the_browser_chord_and_the_konsole_override_at_runtime,
             test_no_other_phrase_or_verb_prefix_resolves_to_a_confirmation_flagged_row,
             test_the_rows_next_to_the_destructive_verbs_keep_their_own_targets,
             test_the_load_log_names_the_map_file_its_hash_and_the_row_count_without_any_phrase_or_target):
    print(f"--- {test.__name__}")
    test()

print()
summary()
