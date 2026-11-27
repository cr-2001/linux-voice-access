"""kwinscript.py — load the voicectl-identity KWin script from the repo (VS-36 v3).

Owner ruling 2026-11-27 (v3 final shape): NOTHING is installed on disk.
The script lives in this repo (src/voicectl/kwin_script/main.js) and every
daemon start loads it into the running KWin through the /Scripting DBus
API: unloadScript (ignore the reply) -> loadScript <abs repo main.js> ->
/Scripting/Script<N> run. Reload-every-start guarantees the running
content equals the repo content, and the script's load-time push of
workspace.activeWindow (kwin_script/main.js) doubles as the daemon-start
refresh — so refresh_push below is used only by the identity-probe CLI.
No package staging, no metadata.json requirement, no kwinrc key, no
kwriteconfig6/kreadconfig6, no kde-cli-tools dependency. Why persistence
was dropped: KWin never re-reads an external [Plugins] write without a
reconfigure (docs/research/kwin-reconfigure-scope.md §1 — its kwinrc
watcher reacts only to [Xwayland]), a persisted script outliving the
daemon just pushes into a void (no bus name owner => silent drop), and a
KWin restart while the daemon runs is already covered by the
NameOwnerChanged watcher (daemon.py). Simpler wins.

NEVER reconfigure, never kwriteconfig (owner ruling 2026-11-26; the test
suite greps every subprocess call for both): v2 poked
`org.kde.KWin /KWin reconfigure` at every startup; host proof (window uuid
+ pid stable across a manual reconfigure, so no KWin restart) ties the
observed black-screen flicker + Alt+Tab recency wipe to that call through
an upstream bug: slotReconfigure -> evaluateWindowRules per window ->
applyWindowRules (window.cpp:4379-4382, 4429) -> setOnActivities calls
updateActivities UNGUARDED even when nothing changed (window.cpp:3207
covers doSetOnActivities only, the call at :3214 is outside it) ->
updateActivities -> focusChain()->update(this, MakeFirst) per window
(window.cpp:3251) rewrites the whole MRU chain; the flicker is
decoration-suspect (DecorationBridge::reconfigure) but unproven
(docs/research/kwin-finegrained-load.md §7). The whole /Scripting
load/run/unload path touches no Scene/Compositor/effect code (§3, §8:
"Nothing on the /Scripting load/run/stop path ... reaches Scene,
Compositor, options->updateSettings(), ScreenEdges, or DecorationBridge"),
so it is the flicker-free activation route, and no /Compositor call is
ever made.

Protocol details pinned from KWin v6.5.0 source (paths relative to kwin's
src/; docs/research/kwin-finegrained-load.md):
  * loadScript takes the plain JS FILE — the repo main.js directly.
      Script::loadScriptFromFile opens the literal path
      (scripting.cpp:183-190); metadata.json is ignored on the DBus path
      (only the autoload scan reads it, scripting.cpp:714-716).
  * loadScript(path, name) returns the script id; -1 while the name is
      loaded (scripting.cpp:815-819) — unloadScript(name) then retry once
      after a beat.
  * the id addresses /Scripting/Script<N> (interface org.kde.kwin.Script,
      methods run/stop); ids are scripts.size() at load (scripting.cpp:821)
      — re-derived from every loadScript reply, never cached.
  * unloadScript is deleteLater() (scripting.cpp:789-799): sequential
      subprocess round-trips are enough for the DeferredDelete to run.
  * run() evaluates the body; globals (workspace included) are bound
      before it (scripting.cpp:229-231, 276) — that is what makes the
      load-time push valid.
  * bus poking   the same qdbus fallback chain as the kde executor
      (_KDE_TOOLS imported from executors.py, never duplicated).

ensure_loaded returns "loaded" or "disabled: <why>" — a visible warning
that the daemon logs and is never startup-fatal. It never raises.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import identity
from .executors import _KDE_TOOLS

SCRIPT_ID = "voicectl-identity"
ASSETS_DIR = Path(__file__).resolve().parent / "kwin_script"

KWIN_SERVICE = "org.kde.KWin"
_SCRIPTING_PATH = "/Scripting"                       # scripting.cpp:636
_SCRIPTING_IFACE = "org.kde.kwin.Scripting"          # scripting.h:316
_UNLOAD = f"{_SCRIPTING_IFACE}.unloadScript"         # scripting.h:329
_LOAD = f"{_SCRIPTING_IFACE}.loadScript"             # scripting.h:327
_SCRIPT_IFACE = "org.kde.kwin.Script"                # org.kde.kwin.Script.xml
_RUN = f"{_SCRIPT_IFACE}.run"
_LIST_NAMES = ("org.freedesktop.DBus", "/org/freedesktop/DBus",
               "org.freedesktop.DBus.ListNames")

_TIMEOUT_S = 10.0  # same guard as the kde executor: these calls return at once


def ensure_loaded(assets_dir: str | os.PathLike = ASSETS_DIR, *,
                  finder=shutil.which,
                  runner=subprocess.run) -> str:
    """Load the repo script into the running KWin, fresh — the whole
    deployment: unloadScript (reply ignored; "not loaded" -> false is the
    normal case) -> loadScript <abs repo main.js> -> Script<N> run.
    Unconditional: every daemon start re-loads, so what runs is always
    this repo's file, and the run's load-time push primes the identity
    cache (the daemon-start refresh needs no extra moving part).

    KWin presence is checked first (ListNames): with no org.kde.KWin on
    the bus nothing is poked at all. A loadScript -1 (name still busy)
    gets one unload+load retry after a beat. Never raises."""
    tool = _qdbus(finder)
    if tool is None:
        return ("disabled: none of " + ", ".join(_KDE_TOOLS)
                + " found — dnf install qdbus-qt6 (KWin cannot be reached)")
    names = _call(runner, [tool, *_LIST_NAMES])
    if (names is None or names.returncode != 0
            or KWIN_SERVICE not in names.stdout.split()):
        return "disabled: KWin is not on the session bus"

    script = str(Path(assets_dir) / "main.js")  # a plain JS file: §2
    _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    proc = _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD,
                          script, SCRIPT_ID])
    sid = _parse_script_id(proc)
    if sid == -1:  # name still loaded (deleteLater settling): unload again
        time.sleep(0.3)
        _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD,
                       SCRIPT_ID])
        sid = _parse_script_id(_call(
            runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD,
                     script, SCRIPT_ID]))
    if sid < 0:
        return ("disabled: script name busy" if sid == -1
                else f"disabled: {KWIN_SERVICE} loadScript failed")
    run = _call(runner, [tool, KWIN_SERVICE,
                         f"{_SCRIPTING_PATH}/Script{sid}", _RUN])
    if run is None or run.returncode != 0:
        return f"disabled: {KWIN_SERVICE} /Scripting/Script{sid} run failed"
    return "loaded"


def uninstall(*, finder=shutil.which, runner=subprocess.run) -> str:
    """uninstall-kwin-script: best-effort unloadScript from the running
    KWin — that is the entire undo, because nothing was installed on disk
    (owner ruling 2026-11-27). The reply is ignored (false when not
    loaded is normal). Never raises."""
    tool = _qdbus(finder)
    if tool is None:
        return ("disabled: none of " + ", ".join(_KDE_TOOLS)
                + " found — KWin was not told (a KWin restart drops the "
                "script by itself)")
    _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    return ("unloaded from the running KWin "
            "(voicectl installs nothing on disk)")


def refresh_script_source(probe: bool) -> str:
    """JS source of the one-shot re-push script: read
    workspace.activeWindow (valid at load time — the global is bound
    before the body evaluates, finegrained §6) and push Set(id) to the
    daemon NOW, mirroring main.js's id derivation, then SetTitle(caption)
    for the same window (VS-43: the caption is the AT-SPI walk's only
    "which window" signal for a toolkit that publishes no focus state, so
    refreshing one refreshes both). With probe=True the
    script also calls Probe(uuid + "\\t" + id) — the probe CLI's
    round-trip receipt, where uuid is a throwaway marker proving the
    received push is this injection's, not some activation's (the CLI
    owns the bus name, so no one else can answer). The literals come from
    identity.py — one source; the asset-contract test pins the same
    values for main.js."""
    id_expr = '(w ? (w.desktopFileName || w.resourceClass || "") : "")'
    title_expr = '(w ? (w.caption || w.title || "") : "")'
    base = (
        'var w = workspace.activeWindow;\n'
        f'var id = {id_expr};\n'
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "{identity.METHOD}", id);\n'
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "{identity.TITLE_METHOD}", '
        f'{title_expr});\n')
    if not probe:
        return base
    return base + (
        'function uuid4() {\n'
        '    var h = "0123456789abcdef";\n'
        '    var s = "";\n'
        '    for (var i = 0; i < 36; i++) {\n'
        '        s += (i === 8 || i === 13 || i === 18 || i === 23) ? "-"\n'
        '             : (i === 14) ? "4"\n'
        '             : h.charAt(Math.floor(Math.random() * 16));\n'
        '    }\n'
        '    return s;\n'
        '}\n'
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "Probe", uuid4() + "\\t" + id);\n')


def _one_shot(source: str, timeout_s: float, arrived, *, finder,
              runner=subprocess.run) -> bool | str:
    """Inject `source` as a one-shot script in the running KWin, run it, and
    poll `arrived()` for up to timeout_s before unloading it again. Returns
    True/False — did the expected arrival land — or a "disabled:" string
    naming why KWin could not be told. Nothing is written outside a temp file
    that is unlinked again; KWin is never reconfigured (DBus-loaded scripts
    are memory-only, finegrained §3). Never raises."""
    name = f"{SCRIPT_ID}-refresh-{time.time_ns()}"
    tool = _qdbus(finder)
    if tool is None:
        return ("disabled: none of " + ", ".join(_KDE_TOOLS)
                + " found — dnf install qdbus-qt6 (KWin cannot be reached)")
    names = _call(runner, [tool, *_LIST_NAMES])
    if (names is None or names.returncode != 0
            or KWIN_SERVICE not in names.stdout.split()):
        return "disabled: KWin is not on the session bus"

    fd, tmp = tempfile.mkstemp(prefix=name + "-", suffix=".js", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(source)
        proc = _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD,
                              tmp, name])
        sid = _parse_script_id(proc)
        if sid == -1:  # never expected: the name embeds time_ns
            time.sleep(0.3)
            sid = _parse_script_id(_call(
                runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD,
                         tmp, name]))
        if sid < 0:
            return "disabled: script name busy"
        run = _call(runner, [tool, KWIN_SERVICE,
                             f"{_SCRIPTING_PATH}/Script{sid}", _RUN])
        if run is None or run.returncode != 0:
            return f"disabled: {KWIN_SERVICE} /Scripting/Script{sid} run failed"

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if arrived():
                return True
            time.sleep(0.05)
        return False
    finally:
        # Unload first: by the time the unload reply is back KWin has
        # finished evaluating (and with it the async read of tmp).
        _call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, name])
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _push_arrived(probe: bool, before: str | None) -> bool:
    """Has the refresh push landed? probe=True watches the Probe receipt,
    otherwise the identity cache moving is the flag (keep-last ignores an
    empty Set, so a dead script and an empty push land the same — both mean
    no usable identity)."""
    if probe:
        return identity.probe_result() is not None
    return identity.get() != before


def refresh_push(timeout_s: float = 5.0, *, probe: bool = False,
                 finder=shutil.which,
                 runner=subprocess.run) -> str:
    """One-shot re-push of the CURRENT active window's identity (and caption)
    — used only by identity-probe (the daemon's own start needs no refresh:
    ensure_loaded re-runs the resident script, whose load-time push
    re-primes the cache).

    Waits on identity.probe_result() with probe=True (any Probe payload
    counts; the empty id after the tab is the real "no active window"
    answer) or, without probe, on the identity cache moving. Call with the
    identity service already owning the bus name: a push with no name owner
    is silently dropped. Never raises."""
    identity.clear_probe()
    before = identity.get()
    result = _one_shot(refresh_script_source(probe), timeout_s,
                       lambda: _push_arrived(probe, before),
                       finder=finder, runner=runner)
    if isinstance(result, str):
        return result
    return "pushed" if result else "no active window"


def refresh_title(timeout_s: float = 1.0, *, finder=shutil.which,
                  runner=subprocess.run) -> str | None:
    """Re-read the ACTIVE window's caption from KWin once and return it; None
    when nothing arrived or KWin could not be reached. Never raises.

    The AT-SPI hub calls this when the cached caption names none of the
    focused app's frames: KWin pushes a caption when focus MOVES, so a window
    that renamed itself — a page load — stays invisible to the cache until the
    next activation or until here."""
    before = identity.title_arrivals()
    result = _one_shot(refresh_script_source(False), timeout_s,
                       lambda: identity.title_arrivals() > before,
                       finder=finder, runner=runner)
    return identity.title() if result is True else None


def _parse_script_id(proc) -> int:
    """loadScript's int reply; -1 = name busy, -2 = no parseable reply
    (the -1/-2 distinction keeps the retry policy off the parse failure)."""
    if proc is None or proc.returncode != 0:
        return -2
    try:
        return int(proc.stdout.strip())
    except ValueError:
        return -2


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
