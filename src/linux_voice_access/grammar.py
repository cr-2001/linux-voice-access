"""grammar.py — the command router: exact-phrase match over a versioned,
sha256-audited TOML command map.

The map is the attack surface of voice control: whatever phrase→action
pair is listed here is executable by voice. It is reviewed like an outbox
script (diff + rationale), and load_map refuses to accept a byte that does
not match grammar/SHA256SUMS — an edit without re-audit fails at startup,
never runs. Match semantics are exact equality after normalize(): the
whole utterance must be the phrase or it stays dictation. No fuzzy
matching, no LLM, no guessing. One documented extension lives above this
layer, not inside it: a `repeatable` entry also answers `<phrase>
<number> [times]` — decide.match_repeated_command, consulted only when
this module's exact match has missed.

Each entry has one reviewed `say` phrase plus any number of optional
`also` aliases. An alias is a first-class phrase: same normalization,
same exact whole-utterance match, same command when hit. `say` and
`also` are one match space, so load_map rejects a phrase listed twice
wherever it sits — the router must never have two answers for one word.

One entry shape may add `args = true`: the phrase is then a VERB, and the
rest of the utterance is its argument — `click save as` routes the
`click` entry with arg "save as". Nothing about exact matching changes:
`match()` still only answers when the whole utterance IS a phrase, and
`match_prefixed_command()` is consulted by the caller ONLY after that miss, so a
static phrase always wins over a verb prefix ("press enter" is still the
`enter` command, never a click on something named "enter"). The argument
is the normalized remainder — the same match space resolve() uses.

Headless purity: stdlib only (tomllib, hashlib, unicodedata); importing
this module needs no X, no DISPLAY, no binaries. Deciding which command
was said is all this module does — running it belongs to the executors.

Map layout (grammar/commands.toml):

    version = 1

    [[command]]
    say = "page down"          # exact phrase, matched after normalize()
    also = ["down"]            # OPTIONAL extra phrases, matched exactly like
                               # say (one easy word for a two-word command)
    action = "keys"            # keys | kde | launch | atspi | move_window
                               # | geometry | mode | hotword | insert
                               # | open_app
    target = "Next"            # keys: xdotool keysym list (space-separated
                               # keysyms fire in order); kde:
                               # "<component>/<shortcut name>" (e.g.
                               # "kwin/Overview"); launch: shell-quoted
                               # line; atspi: the sub-command
                               # ("click" | "focus" | "list" |
                               # "show_numbers" | "show_names" |
                               # "hide_numbers"); move_window:
                               # the desktop number ("1" .. "10");
                               # geometry: the placement
                               # ("<side>-third" | "<side>-two-thirds"
                               # | "center"); insert: the exact text to
                               # put at the cursor (punctuation rows);
                               # open_app: no target at all — the verb's
                               # spoken argument names an installed app
                               # and resolves at fire time (apps.py)
    args = true                # OPTIONAL: the phrase is a verb; anything
                               # after it is the argument (match_prefixed)
    confirm = true             # OPTIONAL: this entry is a destructive action
                               # — it arms the confirmation lane (shown
                               # on screen, fired by "yes" or the shown
                               # phrase) instead of firing on the first
                               # utterance; see linux_voice_access/confirm.py
    repeatable = true          # OPTIONAL: this phrase takes a trailing
                               # count — `up ten` runs this entry ten
                               # times (VS-87). Exact match keeps
                               # priority; the count route lives in
                               # decide.match_repeated_command
    [command.in]               # OPTIONAL per-app overrides, key = the
    konsole = "Shift+Next"     # focused identity, lower-cased, reverse-DNS
                               # short name included (text.chord_for_app)

Provenance: the load log line (stderr) is path + sha256 + command count.
Phrases and targets are config and may appear in other logs, but the load
line itself carries no content — the hash pins it verifiably anyway.
"""

from __future__ import annotations

import hashlib
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ACTIONS = frozenset(
    {
        "keys",
        "kde",
        "launch",
        "atspi",
        "move_window",
        "geometry",
        "mode",
        "hotword",
        "insert",
        "open_app",
        "focus_window",
        "grid",
    }
)

# The actions whose row carries no target: `open_app` resolves the spoken
# argument at fire time against the installed-app catalog
# (src/linux_voice_access/apps.py) and `focus_window` against KWin's own
# window list, so their rows are phrase + verb flag only and a `target`
# on them would be payload nobody reads.
TARGETLESS_ACTIONS = frozenset({"open_app", "focus_window"})

# The count axis (VS-87): a `repeatable` entry answers a trailing count
# and the dispatch layer runs that entry's action N times. A plain
# executor dispatch is the precondition — daemon-owned routes (mode,
# hotword, grid, insert) never reach the repeat loop, and atspi,
# open_app and focus_window resolve the words after the phrase as ONE
# spoken argument, so a count word would be a second argument.
REPEATABLE_ACTIONS = frozenset({"keys", "kde", "move_window", "launch"})

_ENTRY_KEYS = frozenset(
    {"say", "also", "action", "target", "in", "args", "confirm", "repeatable"}
)
_DOC_KEYS = frozenset({"version", "command"})


def normalize(text: str) -> str:
    """Utterance or map phrase -> match key: NFKC (NBSP, ligatures,
    compatibility forms), casefold, punctuation -> space, whitespace
    collapsed.

    Punctuation becomes a space, not nothing, so "page-down" and "page
    down" match and "page-down" never welds silently into "pagedown".
    An apostrophe splits ("don't" -> "don t") — harmless because map
    phrases go through this same function before being stored.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    spaced = [
        " " if unicodedata.category(character).startswith("P") else character
        for character in folded
    ]
    return " ".join("".join(spaced).split())


@dataclass(frozen=True)
class Command:
    """One reviewed phrase (plus aliases) -> action row of the map."""

    say: str  # normalized match key
    raw: str  # original phrase, for logs/review only
    action: str  # "keys" | "kde" | "launch"
    target: str  # action payload (keysyms / shortcut / line / inserted text)
    in_: dict[str, str] = field(default_factory=dict)  # TOML key "in":
    #                               WM_CLASS class (lower) -> target override
    aliases: tuple[str, ...] = ()  # TOML key "also": normalized extra
    #                               phrases, matched exactly like say
    args: bool = False  # TOML key "args": this entry is a verb —
    #                               match_prefixed hands it the rest of the
    #                               utterance; match() is unchanged
    confirm: bool = False  # TOML key "confirm": this entry is a
    #                               tier-2 destructive action — it
    #                               arms the confirmation lane instead of
    #                               firing, whatever its action
    repeatable: bool = False  # TOML key "repeatable": this entry takes a
    #                               trailing count — `up ten` runs it ten
    #                               times through the repeat dispatch
    #                               (VS-87, decide + daemon.run_command)


@dataclass(frozen=True)
class CommandMap:
    """Loaded, audited command map. sha256 is the audit of the map bytes;
    "" for an absent/empty file (no bytes, nothing to audit)."""

    path: Path
    sha256: str
    commands: tuple[Command, ...] = ()

    def match_command(self, text: str) -> Command | None:
        """The command whose phrase — `say` or any `also` alias — IS this
        utterance (both normalized), else None. None is the normal answer and
        means: paste as dictation. A linear scan over tens of entries beats an
        index's complexity here."""
        key = normalize(text)
        if not key:
            return None
        for cmd in self.commands:
            if cmd.say == key or key in cmd.aliases:
                return cmd
        return None

    def match_prefixed_command(self, text: str) -> tuple[Command, str] | None:
        """(verb entry, argument) when this utterance is an `args = true`
        phrase followed by an argument — `click save as` -> (click, "save
        as"), the bare verb -> (click, ""). None means no verb prefix, and
        that is the normal answer.

        This is NOT a replacement for match(): the caller routes exact
        matches first (that is what keeps "press enter" the `enter` command
        and not a click on something called "enter"), so this method is only
        ever consulted on a miss. Only entries flagged `args = true` can
        answer, the verb boundary is a space (so "clicky thing" matches no
        verb), and the argument is the REST of the normalized utterance —
        casefolded and punctuation-free, which is the space the atspi
        resolver compares node names in. When two verbs could both match
        ("focus" and "focus on"), the LONGEST phrase wins; equal lengths are
        settled by map order, never by a guess.
        """
        key = normalize(text)
        if not key:
            return None
        best: tuple[Command, str, int] | None = None
        for cmd in self.commands:
            if not cmd.args:
                continue
            for phrase in (cmd.say, *cmd.aliases):
                if key == phrase:
                    arg = ""
                elif key.startswith(phrase + " "):
                    arg = key[len(phrase) + 1 :].strip()
                else:
                    continue
                if best is None or len(phrase) > best[2]:
                    best = (cmd, arg, len(phrase))
        return (best[0], best[1]) if best else None

    def phrases(self) -> tuple[str, ...]:
        """Every matchable phrase of the map — each `say` plus its `also`
        aliases — normalized, in map order, de-duplicated.

        Consumers that arm a decoder or a matcher need the whole match space:
        a phrase missing here is one the router can match but nothing can
        hear, so a `say`-only list silently kills every alias. The dedup is
        for hand-built maps; load_map already refuses duplicates."""
        kept: list[str] = []
        for cmd in self.commands:
            for phrase in (cmd.say, *cmd.aliases):
                if phrase not in kept:
                    kept.append(phrase)
        return tuple(kept)


def load_map(path: Path) -> CommandMap:
    """Parse + audit the command map at `path`.

    Failures are ValueErrors at startup, never silent degradation:
    wrong version, malformed entry, unknown action, bad `in` table, bad
    `also` list, duplicate normalized phrase anywhere in the say/alias
    space (two commands, one phrase — ambiguous), bytes that do not match
    the SHA256SUMS next to the map (an edit without re-audit), or a map
    with commands and no audit file at all.

    An absent or blank map is not an error: it is the empty map, and the
    router matches nothing — paste-only daemon behavior.
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _log(f"no command map at {path} — commands disabled (dictation/paste only)")
        return CommandMap(path=path, sha256="")
    digest = hashlib.sha256(raw).hexdigest()
    if not raw.strip():
        _log(f"command map {path} — 0 commands (file empty)")
        return CommandMap(path=path, sha256="")

    # Hash-check the audited bytes BEFORE parsing: tampered bytes get the
    # accurate "re-audit" error even if the tamper also broke the TOML.
    sums = path.with_name("SHA256SUMS")
    if sums.is_file():
        _reject_map_hash_mismatch(sums, path, digest)

    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"command map {path} is not valid TOML: {exc}") from exc

    version = doc.get("version")
    if version != 1:
        raise ValueError(f"command map {path}: version must be 1, got {version!r}")
    unknown = sorted(set(doc) - _DOC_KEYS)
    if unknown:
        raise ValueError(f"command map {path}: unknown top-level key(s) {', '.join(unknown)}")
    entries = doc.get("command", [])
    if not isinstance(entries, list):
        raise ValueError(f"command map {path}: 'command' must be an array of [[command]] tables")

    commands = tuple(
        _parse_entry(path, command_number, entry) for command_number, entry in enumerate(entries, 1)
    )
    if commands and not sums.is_file():
        raise ValueError(
            f"command map {path} has {len(commands)} command(s) but no "
            f"audit file {sums.name} next to it; review the map, then "
            f"create it from {path.parent}: "
            f"sha256sum {path.name} > {sums.name}"
        )
    _reject_duplicates(path, commands)
    _log(f"command map {path} sha256 {digest} — {len(commands)} commands")
    return CommandMap(path=path, sha256=digest, commands=commands)


def _parse_entry(path: Path, index: int, entry: object) -> Command:
    where = f"command map {path}: command #{index}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: each [[command]] must be a table")
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}")

    raw_say = entry.get("say")
    if not isinstance(raw_say, str) or not normalize(raw_say):
        raise ValueError(f"{where}: 'say' must be a string that normalizes to a non-empty phrase")
    where = f"{where} (say {raw_say!r})"

    action = entry.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError(
            f"{where}: 'action' must be one of {'|'.join(sorted(ACTIONS))}, got {action!r}"
        )
    target = entry.get("target")
    if action in TARGETLESS_ACTIONS:
        if target is not None:
            raise ValueError(
                f"{where}: action {action!r} resolves the spoken argument"
                " at fire time and has no target — drop 'target'"
            )
        target = ""
    else:
        if not isinstance(target, str) or not target:
            raise ValueError(f"{where}: 'target' must be a non-empty string")
        if action != "insert" and not target.strip():
            # An insert target is verbatim payload text — a lone space glyph is
            # a legal insertion. Every other action's target is a name (keysym,
            # shortcut, launch line), where whitespace-only is a typo.
            raise ValueError(f"{where}: 'target' must not be whitespace-only")

    overrides = entry.get("in", {})
    if not isinstance(overrides, dict):
        raise ValueError(f"{where}: 'in' must be a table of <wm_class> = \"<target>\"")
    in_lower: dict[str, str] = {}
    for cls, over in overrides.items():
        if not isinstance(over, str) or not over.strip():
            raise ValueError(f"{where}: in.{cls} must be a non-empty string")
        lowered = cls.lower()
        if lowered in in_lower:
            raise ValueError(
                f"{where}: 'in' lists the WM_CLASS class "
                f"{lowered!r} twice (keys match case-"
                f"insensitively)"
            )
        in_lower[lowered] = over

    aliases: list[str] = []
    raw_also = entry.get("also", [])
    if not isinstance(raw_also, list):
        raise ValueError(f"{where}: 'also' must be an array of phrase strings, got {raw_also!r}")
    for raw_alias in raw_also:
        if not isinstance(raw_alias, str) or not normalize(raw_alias):
            raise ValueError(
                f"{where}: every 'also' entry must be a string "
                f"that normalizes to a non-empty phrase, got "
                f"{raw_alias!r}"
            )
        aliases.append(normalize(raw_alias))

    # A verb entry is a routing decision, not a decoration: `args = "yes"`
    # must not become true by accident. Same for
    # `confirm` — an entry that fires a destructive action is a safety
    # decision, so a string must not arm the confirmation lane by mistake.
    args = entry.get("args", False)
    if not isinstance(args, bool):
        raise ValueError(f"{where}: 'args' must be a boolean, got {args!r}")
    confirm = entry.get("confirm", False)
    if not isinstance(confirm, bool):
        raise ValueError(f"{where}: 'confirm' must be a boolean, got {confirm!r}")
    # The count is a dispatch decision like the two above: a string must
    # not make an entry repeatable by accident. And the combination must
    # mean something — a verb consumes the count word as its argument, a
    # confirmed entry arms the panel instead of dispatching, and a
    # daemon-owned action never reaches the repeat loop at all; in every
    # one of those rows the flag would silently do nothing.
    repeatable = entry.get("repeatable", False)
    if not isinstance(repeatable, bool):
        raise ValueError(f"{where}: 'repeatable' must be a boolean, got {repeatable!r}")
    if repeatable and (args or confirm):
        raise ValueError(
            f"{where}: 'repeatable' cannot combine with 'args' or 'confirm' — "
            "a verb takes the words after it as one argument and a confirmed "
            "entry arms the panel instead of dispatching; neither can run a count"
        )
    if repeatable and action not in REPEATABLE_ACTIONS:
        raise ValueError(
            f"{where}: 'repeatable' is only meaningful for an action that "
            f"dispatches through the executors ({'|'.join(sorted(REPEATABLE_ACTIONS))}), "
            f"got action {action!r}"
        )
    return Command(
        say=normalize(raw_say),
        raw=raw_say,
        action=action,
        target=target,
        in_=in_lower,
        aliases=tuple(aliases),
        args=args,
        confirm=confirm,
        repeatable=repeatable,
    )


def _reject_duplicates(path: Path, commands: tuple[Command, ...]) -> None:

    seen: dict[str, int] = {}
    for command_number, cmd in enumerate(commands, 1):
        for phrase in (cmd.say, *cmd.aliases):
            first = seen.get(phrase)
            if first is not None:
                if first == command_number:
                    raise ValueError(
                        f"command map {path}: command #{command_number} "
                        f"(say {cmd.raw!r}) "
                        f"lists the phrase {phrase!r} twice — 'say' and "
                        f"'also' are one match space, fix the map"
                    )
                raise ValueError(
                    f"command map {path}: duplicate phrase "
                    f"{phrase!r} — command #{first} and "
                    f"#{command_number} both "
                    f"match it; the router would be ambiguous, "
                    f"fix the map"
                )
            seen[phrase] = command_number


# One SHA256SUMS line: "<digest>  <filename>" (binary "*" marker allowed).
_SUMS_LINE_FIELDS = 2


def _reject_map_hash_mismatch(sums: Path, path: Path, digest: str) -> None:

    lines = sums.read_text(encoding="utf-8").splitlines()
    reaudit = f"sha256sum {path.name} > {sums.name} (run in {path.parent})"
    for line in lines:
        parts = line.split()
        if len(parts) >= _SUMS_LINE_FIELDS and parts[1].lstrip("*") == path.name:
            if parts[0] == digest:
                return
            raise ValueError(
                f"command map changed without re-audit: {path.name} is "
                f"sha256 {digest} but {sums.name} says {parts[0]}; review "
                f"the diff, then re-run {reaudit}"
            )
    raise ValueError(
        f"command map {path} has no entry for {path.name} in {sums.name}; "
        f"review the map, then re-run {reaudit}"
    )


def _log(msg: str) -> None:
    sys.stderr.write(f"linux_voice_access.grammar: {msg}\n")
