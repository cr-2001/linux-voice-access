"""kwinscript.py — install/uninstall the voicectl-identity KWin script (VS-36).

Deployment option 1 (owner ruling 2026-11-26): the daemon self-installs at
startup, no manual step. An installed KWin script enabled in kwinrc is the
only push channel that survives a KWin restart and works unchanged on
kwin_x11 and kwin_wayland (docs/research/kwin-push-mechanisms.md §5-§5.2);
the one-off `loadScript` injection route (§C2, what kdotool does) dies with
KWin and is not used.

The pieces pinned from KWin v6.5.0 source (paths relative to kwin's src/):
  * package layout   queryScriptsToLoad looks the script file up at
      <GenericDataLocation>/kwin[-wayland]/scripts/<id>/contents/code/main.js
      (scripting.cpp:712-715, 736-739), with metadata.json in the package
      root; KPackage only lists it as a "KWin/Script" when metadata.json
      declares KPackageStructure/X-Plasma-API (scripting.cpp:717, 722-726).
  * enable key       KConfigGroup(config, "Plugins").entryMap() is consulted
      with key  pluginId + "Enabled"  (scripting.cpp:709, 720), so the exact
      kwinrc line is  [Plugins] voicectl-identityEnabled=true  — group name
      "Plugins", key suffix "Enabled" with that exact capitalization, key
      case-sensitive (KConfig does not fold keys).
  * reload           org.kde.KWin /KWin reconfigure -> Workspace::reconfigure
      (workspace.cpp:856, 200 ms debounce) -> configChanged -> Scripting::start
      (scripting.cpp:637), which (re)loads every enabled, not-yet-loaded
      script from disk. Content changes therefore need unloadScript first —
      start() skips already-loaded ids, and loadScript returns -1 on a
      duplicate (scripting.cpp:816-819) — and unloadScript is deleteLater()
      (scripting.cpp:790-798), so the two qdbus calls must stay separate
      bus round-trips, which they are.
  * bus poking       the same qdbus fallback chain as the kde executor
      (_KDE_TOOLS imported from executors.py, never duplicated).

Every failure returns a status string for the caller to log — installing the
identity script is never startup-fatal.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .executors import _KDE_TOOLS

SCRIPT_ID = "voicectl-identity"
ASSETS_DIR = Path(__file__).resolve().parent / "kwin_script"

KWINRC = "kwinrc"
KWINRC_GROUP = "Plugins"               # scripting.cpp:709 (v6.5.0)
KWINRC_KEY = SCRIPT_ID + "Enabled"     # scripting.cpp:720: pluginId + "Enabled"

KWIN_SERVICE = "org.kde.KWin"
_SCRIPTING_PATH = "/Scripting"                       # scripting.cpp:636
_SCRIPTING_IFACE = "org.kde.kwin.Scripting"          # scripting.h:316
_UNLOAD = f"{_SCRIPTING_IFACE}.unloadScript"
_RECONFIGURE = "reconfigure"                         # org.kde.KWin.xml
_LIST_NAMES = ("org.freedesktop.DBus", "/org/freedesktop/DBus",
               "org.freedesktop.DBus.ListNames")
_KWRITECONFIG = "kwriteconfig6"

# repo asset name -> path inside the installed package (contents/code/main.js
# is the location queryScriptsToLoad hard-codes for X-Plasma-API=javascript).
_FILES = {"metadata.json": "metadata.json", "main.js": "contents/code/main.js"}

_TIMEOUT_S = 10.0  # same guard as the kde executor: these calls return at once


def package_dir(data_home: str | os.PathLike | None = None) -> Path:
    """The installed package directory: $XDG_DATA_HOME (else ~/.local/share)
    under kwin/scripts/<id> — the folder the daemon owns."""
    home = (Path(data_home) if data_home is not None
            else Path(os.environ.get("XDG_DATA_HOME")
                      or Path.home() / ".local" / "share"))
    return home / "kwin" / "scripts" / SCRIPT_ID


def ensure_installed(assets_dir: str | os.PathLike = ASSETS_DIR,
                     data_home: str | os.PathLike | None = None, *,
                     finder=shutil.which,
                     runner=subprocess.run) -> str:
    """Install/refresh the script, enable it in kwinrc, make KWin (re)load it.

    Statuses the caller logs: "loaded" (installed now), "unchanged",
    "reloaded" (content changed; forced via unloadScript + reconfigure), or
    "disabled: <why>" (a visible warning — KWin not on the bus, no qdbus, no
    kwriteconfig6; files and kwinrc are still left in place so the next KWin
    start picks them up). Never raises."""
    assets = Path(assets_dir)
    pkg = package_dir(data_home)
    fresh = not pkg.is_dir()

    try:
        payload = {asset: (assets / asset).read_bytes() for asset in _FILES}
    except OSError as e:
        return f"disabled: identity-script asset unreadable ({e})"

    changed = False
    for asset, rel in _FILES.items():
        data = payload[asset]
        dst = pkg / rel
        try:
            current = dst.read_bytes()
        except OSError:
            current = None
        if current != data:  # byte-identical installs skip the write
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            changed = True

    if finder(_KWRITECONFIG) is None:
        return (f"disabled: {_KWRITECONFIG} not found — dnf install "
                "kde-cli-tools (kwinrc enable key cannot be written)")
    proc = _call(runner, [_KWRITECONFIG, "--file", KWINRC,
                          "--group", KWINRC_GROUP, "--key", KWINRC_KEY, "true"])
    if proc is None or proc.returncode != 0:
        return f"disabled: {_KWRITECONFIG} failed to set {KWINRC_KEY}"

    tool = _qdbus(finder)
    if tool is None:
        return ("disabled: none of " + ", ".join(_KDE_TOOLS)
                + " found — dnf install qdbus-qt6 (KWin cannot be reached)")
    names = _call(runner, [tool, *_LIST_NAMES])
    if (names is None or names.returncode != 0
            or KWIN_SERVICE not in names.stdout.split()):
        # Files + kwinrc are in place: KWin loads them itself when it starts.
        return "disabled: KWin is not on the session bus"

    if changed and not fresh:
        # Force reload of a script KWin already has: unload first (start()
        # would otherwise skip the loaded id, scripting.cpp:816-819), then
        # let the reconfigure below re-run start() over the fresh files.
        _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    poke = _call(runner, [tool, KWIN_SERVICE, "/KWin", _RECONFIGURE])
    if poke is None or poke.returncode != 0:
        return "disabled: org.kde.KWin /KWin reconfigure failed"

    if not changed:
        return "unchanged"
    return "reloaded" if not fresh else "loaded"


def uninstall(data_home: str | os.PathLike | None = None, *,
              finder=shutil.which, runner=subprocess.run) -> str:
    """Reverse of ensure_installed: unload from the running KWin (best
    effort), delete the kwinrc key, poke reconfigure so start() drops the
    script for good, remove the package directory. Status string for the
    CLI; never raises."""
    pkg = package_dir(data_home)
    notes: list[str] = []

    tool = _qdbus(finder)
    if tool is None:
        notes.append("no qdbus — KWin was not told (it forgets on next start)")
    else:
        _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    if finder(_KWRITECONFIG) is None:
        notes.append(f"{_KWRITECONFIG} missing — {KWINRC} [{KWINRC_GROUP}]"
                     f".{KWINRC_KEY} key left in place")
    else:
        proc = _call(runner, [_KWRITECONFIG, "--file", KWINRC,
                              "--group", KWINRC_GROUP, "--key", KWINRC_KEY,
                              "--delete"])
        if proc is None or proc.returncode != 0:
            notes.append(f"{_KWRITECONFIG} could not delete {KWINRC_KEY}")
        elif tool is not None:
            _call(runner, [tool, KWIN_SERVICE, "/KWin", _RECONFIGURE])
    shutil.rmtree(pkg, ignore_errors=True)
    return "removed" + (" — " + "; ".join(notes) if notes else "")


def _qdbus(finder):
    """The qdbus binary to poke KWin with: the exact chain the kde executor
    uses (executors._KDE_TOOLS), resolved against the current PATH."""
    return next((t for t in _KDE_TOOLS if finder(t)), None)


def _call(runner, argv: list[str]):
    """One best-effort subprocess; None when it could not even run or timed
    out (a wedged qdbus means a broken session — same guard as executors)."""
    try:
        return runner(argv, capture_output=True, text=True, timeout=_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
