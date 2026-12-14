#!/usr/bin/env python
"""tests/test_grammar.py — command-router core (DESIGN.md pipeline 5),
headless proof.

Run:  <venv>/bin/python tests/test_grammar.py   (plain script, no framework,
matching tests/test_paste.py / tests/test_live.py — a container venv with
no X and no DISPLAY is enough; grammar.py imports no binaries, no X)

Everything runs against the real production loader. Synthetic maps live
in tmp dirs; the shipped grammar/commands.toml is validated as-is.

Proven:
  1. normalize: casefold, punctuation stripped, NBSP/NFKC folded,
     whitespace collapsed, empty input -> "",
  2. CommandMap.match: exact-phrase hit through normalization; a longer
     sentence CONTAINING the phrase does not match — the dictation
     collision proof — nor does any prefix/suffix or empty utterance,
  3. `also` aliases (HS-77.5): an alias is a phrase — same exact match,
     same action, same normalization; a sentence containing an alias still
     stays dictation; CommandMap.phrases() lists say + aliases in map order
     for every consumer that arms a matcher,
  4. strict schema: bad/missing version, unknown top-level key, unknown
     action, missing target, blank say, bad `in` table, case-colliding
     `in` keys, a bad `also` list and a duplicate phrase anywhere in the
     say/alias space all raise ValueError naming the offending entry,
  5. sha256 audit: a matching SHA256SUMS loads; tampered bytes raise
     "changed without re-audit" even when the tamper also broke the TOML;
     commands without an audit file raise with the how-to-create line;
     a blank or absent map needs no audit file,
  6. absent file -> empty map whose match is None, no raise (the
     paste-only day the daemon has today),
  7. `in` override resolution (text.chord_for_app — the runtime path):
     per-identity override, case-insensitive both ways, reverse-DNS short
     name included, unknown/missing class -> the default target,
  8. the shipped grammar/commands.toml loads clean (83 commands, 111 phrases)
     and its load log line is path + sha256 + count with no phrase contents
     (provenance).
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
    """The map `in` override resolution AS THE RUNTIME DOES IT:
    text.chord_for_app is what executors.run applies to the keystroke, and
    since the b17 x11 repro (2026-12-11) also what the daemon's loud and
    ARMED lines print — exact lower-cased identity, then the reverse-DNS
    short name."""
    return voicectl_text.chord_for_app(app_class, cmd.target, cmd.in_)

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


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

def t_normalize():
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


def t_match():
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, MAP))
    check("map loaded", len(cm.commands) == 2)
    hit = cm.match("page down")
    check("exact hit", hit is not None and hit.action == "keys")
    check("raw phrase kept for logs", hit is not None and hit.raw == "Page Down!")
    check("hit through punctuation+case", cm.match("PAGE DOWN!") is hit)
    check("map-side normalization too",
          cm.match("Show Overview") is not None
          and cm.match("Show Overview").action == "kde")
    check("`in` keys lower-cased at load",
          hit is not None and hit.in_ == {"konsole": "Shift+Next"})
    # The collision proof: a sentence containing the phrase is dictation.
    check("longer sentence does NOT match",
          cm.match("please page down now") is None)
    check("trailing words do NOT match", cm.match("page down the file") is None)
    check("prefix does NOT match", cm.match("page") is None)
    check("almost-phrase does NOT match", cm.match("page dow") is None)
    check("empty utterance -> None", cm.match("") is None)
    check("punctuation-only utterance -> None", cm.match("!!!") is None)


# --- 2b. aliases: `also` phrases (HS-77.5) -----------------------------------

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


def t_aliases():
    """An alias is a phrase, not a hint: exact whole-utterance matching, the
    entry's own action, and the same collision rules as `say`."""
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, ALIAS_MAP))
    check("aliases stored normalized",
          cm.commands[0].aliases == ("down", "next page"))
    check("an entry with no `also` has no aliases",
          cm.commands[1].aliases == ("back",)
          and load(write_map(d, MAP)).commands[0].aliases == ())
    pd = cm.match("page down")
    check("alias hit IS the say hit", cm.match("down") is pd)
    check("alias hit carries the reviewed action",
          cm.match("down").action == "keys"
          and cm.match("down").target == "Next"
          and cm.match("down").raw == "Page Down!")
    check("alias hit goes through normalize too",
          cm.match("  DOWN! ") is pd and cm.match("Down") is pd)
    check("multi-word alias matches like say",
          cm.match("Next Page") is pd and cm.match("next-page") is pd)
    check("second entry's alias hits", cm.match("back").target == "Escape")
    check("alias hit resolves the per-app target",
          resolve(cm.match("down"), "konsole") == "Shift+Next")
    # The exact rule is unchanged: a sentence is never EQUAL to a phrase, so
    # an alias inside a sentence stays dictation.
    check("sentence containing an alias does NOT match",
          cm.match("please write it down now") is None)
    check("alias as a prefix of dictation does NOT match",
          cm.match("down the aisle") is None
          and cm.match("back of the room") is None)
    check("alias inside a longer utterance does NOT match",
          cm.match("go back later") is None)
    check("phrases() is say + aliases in map order",
          cm.phrases() == ("page down", "down", "next page", "go back",
                           "back"))
    check("phrases() covers every matchable phrase",
          all(cm.match(p) is not None for p in cm.phrases())
          and len(set(cm.phrases())) == len(cm.phrases()))


# --- 3. strict schema ---------------------------------------------------------

def t_schema():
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
    # `also` (HS-77.5) is a list of phrases in the SAME match space as say.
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


def t_audit():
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

def t_absent():
    missing = Path(tempfile.mkdtemp()) / "commands.toml"
    cm = load(missing)
    check("absent map -> empty map, no raise", cm.commands == ())
    check("absent map matches nothing", cm.match("page down") is None)
    note = stderr_of(grammar.load_map, missing)
    check("absence is logged", "no command map" in note)


# --- 6. `in` override resolution (text.chord_for_app, the runtime path) ------

def t_resolve_target():
    d = Path(tempfile.mkdtemp())
    cm = load(write_map(d, MAP))
    cmd = cm.match("page down")
    check("konsole override", resolve(cmd, "konsole") == "Shift+Next")
    check("app class case-insensitive",
          resolve(cmd, "Konsole") == "Shift+Next"
          and resolve(cmd, "KONSOLE") == "Shift+Next")
    check("unknown class -> default target",
          resolve(cmd, "firefox") == "Next")
    check("None class -> default target", resolve(cmd, None) == "Next")
    check("empty class -> default target", resolve(cmd, "") == "Next")
    # b17 x11 repro (2026-12-11, e2e-runs/b17_close_tab_quit-20261211T193158):
    # KWin pushes konsole's identity as the desktopFileName 'org.kde.konsole'
    # on BOTH stacks, and the daemon's old exact-only match printed the
    # UNRESOLVED default in the ARMED line while executors.run delivered the
    # OVERRIDE chord. The daemon now resolves with the same chord_for_app —
    # line and keystroke resolve one way, through identity.match's short
    # name.
    check("reverse-DNS identity finds the konsole override too",
          resolve(cmd, "org.kde.konsole") == "Shift+Next"
          and resolve(cmd, "Org.KDE.Konsole") == "Shift+Next")
    kde = cm.match("show overview")
    check("no `in` table -> target always",
          resolve(kde, "konsole") == "kwin/Overview")


# --- 7. the shipped sample map ----------------------------------------------------

def t_shipped_map():
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        cm = grammar.load_map(SHIPPED_MAP)
    log = buf.getvalue()
    check("shipped map loads clean", len(cm.commands) == 83)
    check("shipped map carries 113 matchable phrases",
          len(cm.phrases()) == 113)
    check("shipped actions all known",
          all(c.action in grammar.ACTIONS for c in cm.commands))
    check("shipped targets all non-empty",
          all(c.target.strip() for c in cm.commands))
    check("shipped phrases (say + also) unique",
          len(set(cm.phrases())) == len(cm.phrases()) == 113)
    # The HS-77.5 one-word page aliases are gone (owner ruling 2026-11-25):
    # "up"/"down" are the arrow entries now, so a rescued word is a cursor
    # move and the page commands page only when said in full.
    check("up/down are standalone arrow entries, not page aliases",
          {c.say: c.target for c in cm.commands}.get("up") == "Up"
          and {c.say: c.target for c in cm.commands}.get("down") == "Down")
    check("the page commands carry no one-word aliases",
          not any(c.aliases for c in cm.commands
                  if c.say in ("page up", "page down")))
    # HS-76.12..15 + the arrows/Enter block: the bare word IS the command;
    # 'go back'/'go forward' are aliases of the history entries and
    # 'hit enter'/'press enter' of 'enter', never standalone entries.
    check("navigation says present",
          {"back", "forward", "escape", "home", "end", "enter", "left",
           "right", "up", "down"} <= {c.say for c in cm.commands})
    check("navigation aliases are aliases, not standalone entries",
          {"go back", "go forward", "hit enter", "press enter"}
          <= set(cm.phrases())
          and not {"go back", "go forward", "hit enter", "press enter"}
          & {c.say for c in cm.commands})
    check("a navigation alias fires the same entry as its say",
          cm.match("go back") is cm.match("back")
          and cm.match("go forward") is cm.match("forward")
          and cm.match("press enter") is cm.match("enter"))
    # VS-71: the focused-window toggle is one keys entry; Space reaches the
    # app's own binding (KWin consumes no shortcut for it), the aliases are
    # sayings of the SAME entry, and the media key stays untouched.
    space = cm.match("space")
    check("space is a keys entry on the Space keysym",
          space is not None and space.action == "keys"
          and space.target == "Space")
    check("the focused-toggle aliases fire the same entry",
          all(cm.match(a) is space for a in
              ("space bar", "pause this", "play this")))
    check("the media toggle is still the consumer keysym",
          cm.match("pause").action == "keys"
          and cm.match("play").target == "XF86AudioPlay")
    # VS-16: the geometry verbs. Native rows name the internal action the
    # guests' [kwin] section carries (verified 2026-12-10, both stacks);
    # the arithmetic rows carry the closed placement-target grammar; the
    # snap-up/snap-down and move-window-to-screen sayings are ALIASES.
    check("the snap halves and corners name the quick-tile actions",
          all(cm.match(p).action == "kde"
              and cm.match(p).target == f"kwin/Window Quick Tile {act}"
              for p, act in (("snap left", "Left"), ("snap right", "Right"),
                             ("snap top", "Top"), ("snap bottom", "Bottom"),
                             ("snap top left", "Top Left"),
                             ("snap top right", "Top Right"),
                             ("snap bottom left", "Bottom Left"),
                             ("snap bottom right", "Bottom Right"))))
    check("snap up/snap down are aliases of the vertical halves",
          cm.match("snap up") is cm.match("snap top")
          and cm.match("snap down") is cm.match("snap bottom")
          and not {"snap up", "snap down"} & {c.say for c in cm.commands})
    check("thirds ride the arithmetic lane with closed-set targets",
          all(cm.match(p).action == "geometry"
              and cm.match(p).target == t
              for p, t in (("snap left third", "left-third"),
                           ("snap left two thirds", "left-two-thirds"),
                           ("snap right third", "right-third"),
                           ("snap right two thirds", "right-two-thirds"),
                           ("snap top third", "top-third"),
                           ("snap top two thirds", "top-two-thirds"),
                           ("snap bottom third", "bottom-third"),
                           ("snap bottom two thirds", "bottom-two-thirds"),
                           ("center", "center"))))
    check("maximize/restore/minimize name the guest-verified actions",
          cm.match("maximize").target == "kwin/Window Maximize"
          and cm.match("restore").target == "kwin/Window Restore"
          and cm.match("minimize").action == "kde"
          and cm.match("minimize").target == "kwin/Window Minimize")
    check("minimize this is an alias of minimize, not an entry",
          cm.match("minimize this") is cm.match("minimize")
          and "minimize this" not in {c.say for c in cm.commands})
    # VS-76 (2026-12-13): the carved-out screen verbs are back as their own
    # rows — the guest-verified kwin internal names, both stacks
    # (kglobalshortcutsrc [kwin], same-day probe).
    check("the screen moves are kde rows on the guest-verified actions",
          cm.match("window to next screen").target == "kwin/Window to Next Screen"
          and cm.match("window to previous screen").action == "kde"
          and cm.match("window to previous screen").target
          == "kwin/Window to Previous Screen")
    # VS-15: the first destructive verb, confirmation-gated by declaration.
    # Resolver pins (guest-measured 2026-12-11: 'Window Close' is the only
    # close-shaped kwin action, registered on both stacks) and the arming
    # flag; the alias/shadow proof lives below.
    close = cm.match("close window")
    check("close window is the kde row on the guest-verified close action",
          close is not None and close.action == "kde"
          and close.target == "kwin/Window Close")
    check("close window arms the confirmation lane (one of three flagged rows)",
          close.confirm is True
          and [c.say for c in cm.commands if c.confirm]
          == ["close window", "quit", "close tab"])
    check("the close aliases are sayings of the SAME entry, not entries",
          all(cm.match(a) is close for a in
              ("close the window", "close this window"))
          and not {"close the window", "close this window"}
          & {c.say for c in cm.commands})
    check("normalization variants all reach the close row",
          all(cm.match(v) is close for v in
              ("Close the Window!", "CLOSE  WINDOW", "close-window")))
    # No existing phrase or alias shadows the flagged rows: every other
    # entry's own phrases still resolve to themselves, and no other phrase
    # resolves to the destructive row (load_map already refuses a shared
    # phrase; this pins that no OTHER phrase in the map — the whole 105,
    # existing and new alike — normalizes into a flagged row's phrases, and
    # that none of those phrases is a click-verb prefix either).
    quit_row = cm.match("quit")
    tab = cm.match("close tab")
    for row, label in ((close, "close window"), (quit_row, "quit"),
                       (tab, "close tab")):
        check(f"no other phrase resolves to the {label} row",
              all(cm.match(p) is not row for p in cm.phrases()
                  if p not in (row.say, *row.aliases)))
        check(f"the {label} phrases are not a verb prefix either",
              cm.match_prefixed(row.say) is None
              and all(cm.match_prefixed(a) is None for a in row.aliases))
    check("switch window and minimize keep their own rows",
          cm.match("switch window").target == "Alt+Tab"
          and cm.match("minimize this") is cm.match("minimize"))
    # VS-3.21: the HS-76.22 pair, unblocked after field stability. Resolver
    # pins on the guest-measured bindings (2026-12-11, BOTH stacks): firefox
    # 161.0 closes the active tab on Ctrl+W and ignores Ctrl+Shift+W; konsole
    # 26.04.3 closes it on Ctrl+Shift+W and IGNORES Ctrl+W (bash erase-word
    # eats it at the prompt); 'Window Close' is the only close-shaped kwin
    # action, and konsole binds no Ctrl+q at all — measured a silent no-op —
    # so quit rides the same guest-proven kde path as `close window`.
    check("close tab is the keys row on the browser chord with the konsole override",
          tab is not None and tab.action == "keys"
          and tab.target == "Ctrl+w"
          and tab.in_ == {"konsole": "Ctrl+Shift+w"})
    check("quit is the kde row on the guest-verified close action",
          quit_row is not None and quit_row.action == "kde"
          and quit_row.target == "kwin/Window Close")
    check("the new rows' aliases are sayings of the SAME entry, not entries",
          all(cm.match(a) is quit_row for a in ("quit app", "exit app"))
          and cm.match("close the tab") is tab
          and not {"quit app", "exit app", "close the tab"}
          & {c.say for c in cm.commands})
    check("normalization variants all reach the new rows",
          all(cm.match(v) is quit_row for v in ("Quit!", "QUIT APP", "exit-app"))
          and all(cm.match(v) is tab for v in ("Close the Tab!", "CLOSE TAB")))
    check("the new rows arm too (destructive tier by declaration)",
          quit_row.confirm is True and tab.confirm is True)
    check("the tab neighbours keep their own rows",
          cm.match("new tab").target == "Ctrl+t"
          and cm.match("tab left").target == "Ctrl+Prior"
          and cm.match("previous tab").target == "Ctrl+Tab")
    check("the runtime resolver sends konsole the override and firefox the default",
          resolve(tab, "konsole") == "Ctrl+Shift+w"
          and resolve(tab, "org.kde.konsole") == "Ctrl+Shift+w"
          and resolve(tab, "Firefox") == "Ctrl+w"
          and resolve(tab, None) == "Ctrl+w")
    sums = (SHIPPED_MAP.parent / "SHA256SUMS").read_text(encoding="utf-8")
    check("SHA256SUMS holds the live hash",
          sums.split() == [cm.sha256, "commands.toml"])
    check("log line has path + sha256 + count",
          str(SHIPPED_MAP.name) in log and cm.sha256 in log
          and "85 commands" in log)
    lowered = log.lower()
    check("log line carries no phrases/targets",
          all(word not in lowered
              for word in ("page", "konsole", "overview", "xf86", "play",
                           "pause", "down", "up", "back", "forward",
                           "escape", "home", "end", "enter", "left",
                           "right", "reload", "refresh")))


for test in (t_normalize, t_match, t_aliases, t_schema, t_audit, t_absent,
             t_resolve_target, t_shipped_map):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
