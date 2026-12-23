"""apps.py — the installed-app catalog behind the `open <app>` verb (VS-22).

The map row `say = "open", args = true` hands its argument here: the
words spoken after `open` are resolved against the desktop's application
entries, the same ones the application menu lists. Nothing fuzzy launches:
the ladder is the whole normalized name, else exactly one catalog name
starting with it, else a refusal that names what it found. Ambiguity
refuses by name and launches nothing.

The entries are the `.desktop` files of the standard locations —
$XDG_DATA_HOME/applications first (so the user's copy of an app beats the
system one), then every $XDG_DATA_DIRS directory's applications, then the
Flatpak export directories (per-user, then system) — re-read on every fire
so a program installed after the daemon started launches without a
restart. Filtered per the Desktop Entry spec: `Type` other than
Application, entries hidden from the menu (`NoDisplay` or `Hidden` true),
file templates (`Template=true`), and entries with no `Name`. Keys the
spec does not define — any `X-` name — are never consulted: a vendor
annotation is neither a reason to hide an app nor to crash on it. A file
that cannot be read or parsed, or an entry with no `Exec`, is skipped and
counted into one log line, so broken data is loud, never fatal. A file id
or an `Exec` already seen from a higher-precedence directory is the same
app: the first copy wins.

Names are matched in one space, on both sides: normalize() (NFKC,
casefold, punctuation dropped) with the spaces removed, so "Firefox Web
Browser" answers to "firefox web browser" and "firefoxwebbrowser" alike.
No word of a name is dropped — the query must supply it, whole or as a
unique prefix.

Headless purity: stdlib only (configparser, shlex); reading files is all
this module does. Launching belongs to executors, which runs an entry's
resolved `Exec` through the one `systemd-run` route the `launch` action
uses. `Exec` is parsed into argv without a shell: the field codes (%U, %F,
...) are dropped, quotes are preserved as token boundaries, `%%` folds to
a literal percent, and a leading `KEY=value` run (the spec's environment
prefix) is hoisted behind `env` so the first token is always a binary.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .grammar import normalize

# The `Exec` field codes the Desktop Entry spec defines for files and URLs
# a caller would pass; `open <app>` passes none of them, so each is
# dropped. `%%` means a literal percent and is folded, not dropped.
_EXEC_FIELD_CODES = frozenset(("%U", "%F", "%u", "%f", "%D", "%d", "%N", "%n", "%v", "%m"))

# A leading KEY=value run in `Exec` is the spec's environment prefix; it
# cannot exec directly, so it goes behind `env`. An Exec that already
# starts with `env` matches nothing here and stays as it is.
_ENV_PAIR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Flatpak fixes its system export path (it is not an XDG directory); the
# per-user one hangs under $XDG_DATA_HOME/flatpak.
_FLATPAK_SYSTEM_EXPORTS = Path("/var/lib/flatpak/exports/share/applications")

_LOG_PREFIX = "linux_voice_access.apps: "

# The skip reasons counted into the build log line ("" means "loaded").
_SKIP_UNPARSABLE = "unparsable"
_SKIP_FILTERED = "filtered"
_SKIP_NO_EXEC = "no_exec"


@dataclass(frozen=True)
class AppEntry:
    """One launchable application: the name to say, the desktop identity it
    was read from, and the exact argv a launch runs."""

    name: str  # the desktop Name, shown in refusals and matched loosely
    desktop_id: str  # the file name, e.g. "firefox.desktop" — the app id
    path: Path  # where this winning copy was read
    exec_argv: tuple[str, ...]  # Exec resolved to argv, field codes gone


class Resolution(NamedTuple):
    """The catalog's answer to one spoken app name: exactly one entry to
    launch, or the candidate names to refuse with — empty candidates mean
    nothing matched at all."""

    entry: AppEntry | None = None
    candidates: tuple[str, ...] = ()


def app_key(text: str) -> str:
    """The one match space, used on both sides: normalize() (NFKC,
    casefold, punctuation dropped) with the spaces removed too, so a name
    is queried as one word however it was written or spaced."""
    return normalize(text).replace(" ", "")


class AppCatalog:
    """The deduplicated entries plus the resolution ladder. Order is
    precedence: the first directory that supplied a file id or an `Exec`
    owns that app, and the default directory list starts with the user's."""

    def __init__(self, entries: Sequence[AppEntry]) -> None:
        self._entries = tuple(entries)
        by_key: dict[str, AppEntry] = {}
        for entry in self._entries:
            by_key.setdefault(app_key(entry.name), entry)
        self._by_key = by_key

    def __len__(self) -> int:
        return len(self._entries)

    def resolve(self, query: str) -> Resolution:
        """The ladder, in order, deterministic; nothing fuzzy ever
        launches:

        1. the whole normalized query IS a catalog name -> that entry
           (the first, in precedence order, when two apps share a name);
        2. exactly one catalog name starts with the query -> that entry;
        3. two or more -> ambiguous: no entry, the candidate names in
           precedence order (names folded, so two copies under one name
           still refuse — which Exec to run is exactly the question);
        4. none -> unknown: no entry, no candidates.
        """
        key = app_key(query)
        if not key:
            return Resolution()
        exact = self._by_key.get(key)
        if exact is not None:
            return Resolution(exact)
        hits = [entry for entry in self._entries if app_key(entry.name).startswith(key)]
        if len(hits) == 1:
            return Resolution(hits[0])
        if not hits:
            return Resolution()
        names: list[str] = []
        for entry in hits:
            if entry.name not in names:
                names.append(entry.name)
        return Resolution(candidates=tuple(names))


def app_catalog_dirs(
    env: Mapping[str, str] | None = None, home: Path | None = None
) -> tuple[Path, ...]:
    """The `.desktop` directories to read, in precedence order: user
    directory first, then every system data directory (XDG semantics read
    from the environment, never hardcoded paths), then the Flatpak export
    directories. Missing directories are normal and contribute nothing."""
    environ = os.environ if env is None else env
    user_home = Path.home() if home is None else home
    raw_data_home = environ.get("XDG_DATA_HOME")
    data_home = Path(raw_data_home) if raw_data_home else user_home / ".local" / "share"
    raw_system = environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [data_home / "applications"]
    dirs.extend(Path(part) / "applications" for part in raw_system.split(":") if part)
    dirs.append(data_home / "flatpak" / "exports" / "share" / "applications")
    dirs.append(_FLATPAK_SYSTEM_EXPORTS)
    unique: list[Path] = []
    for directory in dirs:
        if directory not in unique:
            unique.append(directory)
    return tuple(unique)


def build_app_catalog(
    dirs: Sequence[Path] | None = None, *, log: Callable[[str], None] | None = None
) -> AppCatalog:
    """Read every `.desktop` file in `dirs` (the standard directories when
    not given) into a catalog, in directory order — the first directory
    that supplies a file id or an `Exec` owns that app. Broken files and
    unlaunchable entries are skipped and counted; the one log line carries
    the counts, never a path or a name."""
    writer = _log if log is None else log
    search_dirs = app_catalog_dirs() if dirs is None else list(dirs)
    entries: list[AppEntry] = []
    seen_ids: set[str] = set()
    seen_execs: set[tuple[str, ...]] = set()
    counts = {_SKIP_UNPARSABLE: 0, _SKIP_FILTERED: 0, _SKIP_NO_EXEC: 0}
    scanned = 0
    duplicates = 0
    for directory in search_dirs:
        try:
            files = sorted(directory.glob("*.desktop"))
        except OSError:
            continue
        for path in files:
            scanned += 1
            entry, reason = _read_desktop_file(path)
            if entry is None:
                counts[reason] += 1
                continue
            if entry.desktop_id in seen_ids or entry.exec_argv in seen_execs:
                duplicates += 1
                continue
            seen_ids.add(entry.desktop_id)
            seen_execs.add(entry.exec_argv)
            entries.append(entry)
    writer(
        f"app catalog: {len(entries)} apps from {scanned} files —"
        f" skipped {counts[_SKIP_UNPARSABLE]} unparsable,"
        f" {counts[_SKIP_FILTERED]} filtered,"
        f" {counts[_SKIP_NO_EXEC]} without Exec, {duplicates} duplicates"
    )
    return AppCatalog(entries)


def _keep_key(optionstr: str) -> str:
    """configparser hook: keep key case, so the spec's own names (Exec,
    NoDisplay) are the only keys read and `Name[de]`-style translations
    never shadow them."""
    return optionstr


def _read_desktop_file(path: Path) -> tuple[AppEntry | None, str]:
    """(entry, "") for a launchable entry, else (None, skip reason) with a
    reason from the build log's counts. Every file failure is a reason,
    never a raise: the catalog must survive the junk real installs leave
    behind."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, _SKIP_UNPARSABLE
    parser = configparser.RawConfigParser(strict=False)
    parser.optionxform = _keep_key
    try:
        parser.read_string(text, source=str(path))
    except configparser.Error:
        return None, _SKIP_UNPARSABLE
    if not parser.has_section("Desktop Entry"):
        return None, _SKIP_UNPARSABLE

    def value(key: str) -> str:
        return parser.get("Desktop Entry", key, fallback="")

    def true(key: str) -> bool:
        return value(key).strip().casefold() in {"true", "1"}

    entry_type = value("Type").strip()
    if entry_type and entry_type.casefold() != "application":
        return None, _SKIP_FILTERED
    if true("NoDisplay") or true("Hidden") or true("Template"):
        return None, _SKIP_FILTERED
    name = value("Name").strip()
    if not name:
        return None, _SKIP_FILTERED
    exec_argv = _exec_argv(value("Exec"))
    if exec_argv is None:
        return None, _SKIP_NO_EXEC
    return (
        AppEntry(name=name, desktop_id=path.name, path=path, exec_argv=exec_argv),
        "",
    )


def _exec_argv(exec_line: str) -> tuple[str, ...] | None:
    """The `Exec` value as argv, with no shell anywhere: shlex-split (so
    quoted arguments survive as single tokens), field codes dropped, `%%`
    folded, and a leading KEY=value run hoisted behind `env`. None when
    the line is empty, unbalanced, or leaves nothing to execute."""
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return None
    env_prefix: list[str] = []
    argv: list[str] = []
    for token in tokens:
        if not argv and _ENV_PAIR.match(token):
            env_prefix.append(token)
            continue
        if token == "%%":
            argv.append("%")
        elif token not in _EXEC_FIELD_CODES:
            argv.append(token)
    if not argv:
        return None
    if env_prefix:
        return ("env", *env_prefix, *argv)
    return tuple(argv)


def _log(message: str) -> None:
    sys.stderr.write(f"{_LOG_PREFIX}{message}\n")
