"""grammar.py — the command router (DESIGN.md pipeline 5): exact-phrase
match over a versioned, sha256-audited TOML command map.

The map is the attack surface of voice control: whatever phrase→action
pair is listed here is executable by voice. It is reviewed like an outbox
script (diff + rationale), and load_map refuses to accept a byte that does
not match grammar/SHA256SUMS — an edit without re-audit fails at startup,
never runs. Match semantics are exact equality after normalize(): the
whole utterance must be the phrase or it stays dictation. No fuzzy
matching, no LLM, no guessing.

Each entry has one reviewed `say` phrase plus any number of optional
`also` aliases. An alias is a first-class phrase: same normalization,
same exact whole-utterance match, same command when hit. `say` and
`also` are one match space, so load_map rejects a phrase listed twice
wherever it sits — the router must never have two answers for one word.

Headless purity: stdlib only (tomllib, hashlib, unicodedata); importing
this module needs no X, no DISPLAY, no binaries. Deciding which command
was said is all this module does — running it belongs to the executors.

Map layout (grammar/commands.toml):

    version = 1

    [[command]]
    say = "page down"          # exact phrase, matched after normalize()
    also = ["down"]            # OPTIONAL extra phrases, matched exactly like
                               # say (one easy word for a two-word command)
    action = "keys"            # keys | kde | launch
    target = "Next"            # keys: xdotool keysym list; kde:
                               # "<component>/<shortcut name>" (e.g.
                               # "kwin/Overview"); launch: shell-quoted line
    [command.in]               # OPTIONAL per-app overrides, key = the
    konsole = "Shift+Next"     # WM_CLASS class, lower-cased (resolve_target)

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

ACTIONS = frozenset({"keys", "kde", "launch"})

_ENTRY_KEYS = frozenset({"say", "also", "action", "target", "in"})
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
    spaced = [" " if unicodedata.category(c).startswith("P") else c
              for c in folded]
    return " ".join("".join(spaced).split())


@dataclass(frozen=True)
class Command:
    """One reviewed phrase (plus aliases) -> action row of the map."""
    say: str                      # normalized match key
    raw: str                      # original phrase, for logs/review only
    action: str                   # "keys" | "kde" | "launch"
    target: str                   # action payload (keysyms / shortcut / line)
    in_: dict[str, str] = field(default_factory=dict)  # TOML key "in":
    #                               WM_CLASS class (lower) -> target override
    aliases: tuple[str, ...] = ()  # TOML key "also": normalized extra
    #                               phrases, matched exactly like say


@dataclass(frozen=True)
class CommandMap:
    """Loaded, audited command map. sha256 is the audit of the map bytes;
    "" for an absent/empty file (no bytes, nothing to audit)."""
    path: Path
    sha256: str
    commands: tuple[Command, ...] = ()

    def match(self, text: str) -> Command | None:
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
    router matches nothing — today's paste-only daemon behavior.
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _log(f"no command map at {path} — commands disabled "
             f"(dictation/paste only)")
        return CommandMap(path=path, sha256="")
    digest = hashlib.sha256(raw).hexdigest()
    if not raw.strip():
        _log(f"command map {path} — 0 commands (file empty)")
        return CommandMap(path=path, sha256="")

    # Hash-check the audited bytes BEFORE parsing: tampered bytes get the
    # accurate "re-audit" error even if the tamper also broke the TOML.
    sums = path.with_name("SHA256SUMS")
    if sums.is_file():
        _audit_hash(sums, path, digest)

    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"command map {path} is not valid TOML: {exc}") from exc

    version = doc.get("version")
    if version != 1:
        raise ValueError(f"command map {path}: version must be 1, "
                         f"got {version!r}")
    unknown = sorted(set(doc) - _DOC_KEYS)
    if unknown:
        raise ValueError(f"command map {path}: unknown top-level key(s) "
                         f"{', '.join(unknown)}")
    entries = doc.get("command", [])
    if not isinstance(entries, list):
        raise ValueError(f"command map {path}: 'command' must be an array "
                         f"of [[command]] tables")

    commands = tuple(_parse_entry(path, i, entry)
                     for i, entry in enumerate(entries, 1))
    if commands and not sums.is_file():
        raise ValueError(
            f"command map {path} has {len(commands)} command(s) but no "
            f"audit file {sums.name} next to it; review the map, then "
            f"create it from {path.parent}: "
            f"sha256sum {path.name} > {sums.name}")
    _reject_duplicates(path, commands)
    _log(f"command map {path} sha256 {digest} — {len(commands)} commands")
    return CommandMap(path=path, sha256=digest, commands=commands)


def resolve_target(cmd: Command, app_class: str | None) -> str:
    """The target for the focused app: the cmd.in_ entry for its WM_CLASS
    class, else cmd.target. Matching is lower-case both ways (mirrors
    text.chord_for_app); an app class unknown to the command gets the
    default, never a guess."""
    if app_class:
        hit = cmd.in_.get(app_class.lower())
        if hit:
            return hit
    return cmd.target


def _parse_entry(path: Path, index: int, entry: object) -> Command:
    where = f"command map {path}: command #{index}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: each [[command]] must be a table")
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}")

    raw_say = entry.get("say")
    if not isinstance(raw_say, str) or not normalize(raw_say):
        raise ValueError(f"{where}: 'say' must be a string that normalizes "
                         f"to a non-empty phrase")
    where = f"{where} (say {raw_say!r})"

    action = entry.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError(f"{where}: 'action' must be one of "
                         f"{'|'.join(sorted(ACTIONS))}, got {action!r}")
    target = entry.get("target")
    if not isinstance(target, str) or not target.strip():
        raise ValueError(f"{where}: 'target' must be a non-empty string")

    overrides = entry.get("in", {})
    if not isinstance(overrides, dict):
        raise ValueError(f"{where}: 'in' must be a table of "
                         f"<wm_class> = \"<target>\"")
    in_lower: dict[str, str] = {}
    for cls, over in overrides.items():
        if not isinstance(over, str) or not over.strip():
            raise ValueError(f"{where}: in.{cls} must be a non-empty string")
        lowered = cls.lower()
        if lowered in in_lower:
            raise ValueError(f"{where}: 'in' lists the WM_CLASS class "
                             f"{lowered!r} twice (keys match case-"
                             f"insensitively)")
        in_lower[lowered] = over

    aliases: list[str] = []
    raw_also = entry.get("also", [])
    if not isinstance(raw_also, list):
        raise ValueError(f"{where}: 'also' must be an array of phrase "
                         f"strings, got {raw_also!r}")
    for raw_alias in raw_also:
        if not isinstance(raw_alias, str) or not normalize(raw_alias):
            raise ValueError(f"{where}: every 'also' entry must be a string "
                             f"that normalizes to a non-empty phrase, got "
                             f"{raw_alias!r}")
        aliases.append(normalize(raw_alias))
    return Command(say=normalize(raw_say), raw=raw_say, action=action,
                   target=target, in_=in_lower, aliases=tuple(aliases))


def _reject_duplicates(path: Path, commands: tuple[Command, ...]) -> None:
    """One phrase, one command. `say` and `also` share a single match space,
    so a normalized phrase repeated anywhere — inside one entry or across two
    — would leave the router with two actions for one utterance and is
    refused at load."""
    seen: dict[str, int] = {}
    for i, cmd in enumerate(commands, 1):
        for phrase in (cmd.say, *cmd.aliases):
            first = seen.get(phrase)
            if first is not None:
                if first == i:
                    raise ValueError(
                        f"command map {path}: command #{i} (say {cmd.raw!r}) "
                        f"lists the phrase {phrase!r} twice — 'say' and 'also' "
                        f"are one match space, fix the map")
                raise ValueError(f"command map {path}: duplicate phrase "
                                 f"{phrase!r} — command #{first} and #{i} both "
                                 f"match it; the router would be ambiguous, fix "
                                 f"the map")
            seen[phrase] = i


def _audit_hash(sums: Path, path: Path, digest: str) -> None:
    """The map bytes must be listed in the existing audit file next to
    the map. If the map was edited the audit must be re-run so the change
    was seen, not just made."""
    lines = sums.read_text(encoding="utf-8").splitlines()
    reaudit = f"sha256sum {path.name} > {sums.name} (run in {path.parent})"
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[1].lstrip("*") == path.name:
            if parts[0] == digest:
                return
            raise ValueError(
                f"command map changed without re-audit: {path.name} is "
                f"sha256 {digest} but {sums.name} says {parts[0]}; review "
                f"the diff, then re-run {reaudit}")
    raise ValueError(
        f"command map {path} has no entry for {path.name} in {sums.name}; "
        f"review the map, then re-run {reaudit}")


def _log(msg: str) -> None:
    print(f"voicectl.grammar: {msg}", file=sys.stderr)
