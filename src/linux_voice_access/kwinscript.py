"""kwinscript.py — load the linux-voice-access-identity KWin script from the repo.

NOTHING is installed on disk.
The script lives in this repo (src/linux_voice_access/kwin_script/main.js) and every
daemon start loads it into the running KWin through the /Scripting DBus
API: unloadScript (ignore the reply) -> loadScript <abs repo main.js> ->
/Scripting/Script<N> run. Reload-every-start guarantees the running
content equals the repo content, and the script's load-time push of
workspace.activeWindow (kwin_script/main.js) doubles as the daemon-start
refresh — so refresh_push below is used only by the identity-probe CLI.
No package staging, no metadata.json requirement, no kwinrc key, no
kwriteconfig6/kreadconfig6, no kde-cli-tools dependency. Persistence was
dropped because KWin never re-reads an external [Plugins] write without a
reconfigure, a persisted script outliving the daemon just pushes into a
void (no bus name owner => silent drop), and a KWin restart while the
daemon runs is already covered by the NameOwnerChanged watcher
(daemon.py).

NEVER reconfigure, never kwriteconfig (the test
suite greps every subprocess call for both): `org.kde.KWin /KWin
reconfigure` re-evaluates window rules per window, and one UNGUARDED
branch calls updateActivities per window and rewrites the whole MRU focus
chain — measured on the host as a black-screen flicker plus an Alt+Tab
recency wipe. The whole /Scripting
load/run/unload path touches no Scene/Compositor/effect code,
so it is the flicker-free activation route, and no /Compositor call is
ever made.

Protocol details pinned from KWin v6.5.0 source:
  * loadScript takes the plain JS FILE — the repo main.js directly;
      metadata.json is ignored on the DBus path (only the autoload scan
      reads it).
  * loadScript(path, name) returns the script id; -1 while the name is
      loaded — unloadScript(name) then retry once after a beat.
  * the id addresses /Scripting/Script<N> (interface org.kde.kwin.Script,
      methods run/stop); ids are re-derived from every loadScript reply,
      never cached.
  * unloadScript is deleteLater(): sequential subprocess round-trips are
      enough for the DeferredDelete to run.
  * run() evaluates the body with globals (workspace included) bound
      first — that is what makes the load-time push valid.
  * bus poking   the same qdbus fallback chain as the kde executor
      (_KDE_TOOLS imported from executors.py, never duplicated).

ensure_loaded returns "loaded" or "disabled: <why>" — a visible warning
that the daemon logs and is never startup-fatal. It never raises.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import identity
from .executors import _KDE_TOOLS

SCRIPT_ID = "linux-voice-access-identity"
ASSETS_DIR = Path(__file__).resolve().parent / "kwin_script"

KWIN_SERVICE = "org.kde.KWin"
_SCRIPTING_PATH = "/Scripting"
_SCRIPTING_IFACE = "org.kde.kwin.Scripting"
_UNLOAD = f"{_SCRIPTING_IFACE}.unloadScript"
_LOAD = f"{_SCRIPTING_IFACE}.loadScript"
_SCRIPT_IFACE = "org.kde.kwin.Script"
_RUN = f"{_SCRIPT_IFACE}.run"
_LIST_NAMES = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames")

_TIMEOUT_S = 10.0  # same guard as the kde executor: these calls return at once


def ensure_loaded(
    assets_dir: str | os.PathLike[str] = ASSETS_DIR, *, finder=shutil.which, runner=subprocess.run
) -> str:
    """Load the repo script into the running KWin, fresh — the whole
    deployment: unloadScript (reply ignored; "not loaded" -> false is the
    normal case) -> loadScript <abs repo main.js> -> Script<N> run.
    Unconditional: every daemon start re-loads, so what runs is always
    this repo's file, and the run's load-time push primes the identity
    cache (the daemon-start refresh needs no extra moving part).

    KWin presence is checked first (ListNames): with no org.kde.KWin on
    the bus nothing is poked at all. A loadScript -1 (name still busy)
    gets one unload+load retry after a beat. Never raises."""
    tool = _find_kde_tool(finder)
    if tool is None:
        return (
            "disabled: none of "
            + ", ".join(_KDE_TOOLS)
            + " found — dnf install qdbus-qt6 (KWin cannot be reached)"
        )
    names = _run_qdbus_call(runner, [tool, *_LIST_NAMES])
    if names is None or names.returncode != 0 or KWIN_SERVICE not in names.stdout.split():
        return "disabled: KWin is not on the session bus"

    script = str(Path(assets_dir) / "main.js")
    _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    proc = _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD, script, SCRIPT_ID])
    sid = _parse_script_id(proc)
    if sid == -1:  # name still loaded (deleteLater settling): unload again
        time.sleep(0.3)
        _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
        sid = _parse_script_id(
            _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD, script, SCRIPT_ID])
        )
    if sid < 0:
        return (
            "disabled: script name busy"
            if sid == -1
            else f"disabled: {KWIN_SERVICE} loadScript failed"
        )
    run = _run_qdbus_call(runner, [tool, KWIN_SERVICE, f"{_SCRIPTING_PATH}/Script{sid}", _RUN])
    if run is None or run.returncode != 0:
        return f"disabled: {KWIN_SERVICE} /Scripting/Script{sid} run failed"
    return "loaded"


def uninstall(*, finder=shutil.which, runner=subprocess.run) -> str:
    """uninstall-kwin-script: best-effort unloadScript from the running
    KWin — that is the entire undo, because nothing is installed on disk.
    The reply is ignored (false when not
    loaded is normal). Never raises."""
    tool = _find_kde_tool(finder)
    if tool is None:
        return (
            "disabled: none of "
            + ", ".join(_KDE_TOOLS)
            + " found — KWin was not told (a KWin restart drops the "
            "script by itself)"
        )
    _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, SCRIPT_ID])
    return "unloaded from the running KWin (linux-voice-access installs nothing on disk)"


def one_shot_push_script_source(probe: bool) -> str:
    """JS source of the one-shot re-push script: read
    workspace.activeWindow (valid at load time — the global is bound
    before the body evaluates) and push Set(id) to the daemon NOW,
    mirroring main.js's id derivation, then SetTitle(caption)
    for the same window (the caption is the AT-SPI walk's only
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
        "var w = workspace.activeWindow;\n"
        f"var id = {id_expr};\n"
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "{identity.METHOD}", id);\n'
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "{identity.TITLE_METHOD}", '
        f"{title_expr});\n"
    )
    if not probe:
        return base
    return base + (
        "function uuid4() {\n"
        '    var h = "0123456789abcdef";\n'
        '    var s = "";\n'
        "    for (var i = 0; i < 36; i++) {\n"
        '        s += (i === 8 || i === 13 || i === 18 || i === 23) ? "-"\n'
        '             : (i === 14) ? "4"\n'
        "             : h.charAt(Math.floor(Math.random() * 16));\n"
        "    }\n"
        "    return s;\n"
        "}\n"
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "Probe", uuid4() + "\\t" + id);\n'
    )


def cursor_read_script_source() -> str:
    """JS source of the one-shot pointer read: read workspace.cursorPos,
    ask workspace.screenAt(pos) which output contains it, and push both
    through SetCursor — "x,y;ox,oy,ow,oh" (see identity.CURSOR_METHOD).
    Proven on kwin_wayland and kwin_x11 (screenAt answers a KWin::Output
    whose geometry is the output's global rect). With no output under the
    pointer the push is the empty string, which identity drops and logs,
    so the waiting read times out instead of caching a guessed rectangle.
    The literals come from identity.py — one source, same as the identity
    one-shot."""
    return (
        "var p = workspace.cursorPos;\n"
        "var o = workspace.screenAt(p);\n"
        "var g = o ? o.geometry : null;\n"
        f'callDBus("{identity.BUS_NAME}", "{identity.OBJECT_PATH}", '
        f'"{identity.INTERFACE}", "{identity.CURSOR_METHOD}", '
        "g ? (p.x + \",\" + p.y + \";\" + g.x + \",\" + g.y + \",\" + "
        "g.width + \",\" + g.height) : \"\");\n"
    )


def _run_one_shot_script_and_wait_for_arrival(
    source: str, timeout_s: float, arrived, *, finder, runner=subprocess.run
) -> bool | str:
    # Never raises: returns True/False (did the expected arrival land) or a
    # "disabled:" string naming why KWin could not be told. DBus-loaded
    # scripts are memory-only; KWin is never reconfigured.
    name = f"{SCRIPT_ID}-refresh-{time.time_ns()}"
    tool = _find_kde_tool(finder)
    if tool is None:
        return (
            "disabled: none of "
            + ", ".join(_KDE_TOOLS)
            + " found — dnf install qdbus-qt6 (KWin cannot be reached)"
        )
    names = _run_qdbus_call(runner, [tool, *_LIST_NAMES])
    if names is None or names.returncode != 0 or KWIN_SERVICE not in names.stdout.split():
        return "disabled: KWin is not on the session bus"

    temp_fd, tmp = tempfile.mkstemp(prefix=name + "-", suffix=".js", text=True)
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as script_file:
            script_file.write(source)
        proc = _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD, tmp, name])
        sid = _parse_script_id(proc)
        if sid == -1:  # never expected: the name embeds time_ns
            time.sleep(0.3)
            sid = _parse_script_id(
                _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _LOAD, tmp, name])
            )
        if sid < 0:
            return "disabled: script name busy"
        run = _run_qdbus_call(runner, [tool, KWIN_SERVICE, f"{_SCRIPTING_PATH}/Script{sid}", _RUN])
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
        _run_qdbus_call(runner, [tool, KWIN_SERVICE, _SCRIPTING_PATH, _UNLOAD, name])
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _push_arrived(probe: bool, before: str | None) -> bool:

    if probe:
        return identity.probe_result() is not None
    return identity.active_app_id() != before


def refresh_push(
    timeout_s: float = 5.0, *, probe: bool = False, finder=shutil.which, runner=subprocess.run
) -> str:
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
    before = identity.active_app_id()
    result = _run_one_shot_script_and_wait_for_arrival(
        one_shot_push_script_source(probe),
        timeout_s,
        lambda: _push_arrived(probe, before),
        finder=finder,
        runner=runner,
    )
    if isinstance(result, str):
        return result
    return "pushed" if result else "no active window"


def refresh_title(
    timeout_s: float = 1.0, *, finder=shutil.which, runner=subprocess.run
) -> str | None:
    """Re-read the ACTIVE window's caption from KWin once and return it; None
    when nothing arrived or KWin could not be reached. Never raises.

    The AT-SPI hub calls this when the cached caption names none of the
    focused app's frames: KWin pushes a caption when focus MOVES, so a window
    that renamed itself — a page load — stays invisible to the cache until the
    next activation or until here."""
    before = identity.title_push_count()
    result = _run_one_shot_script_and_wait_for_arrival(
        one_shot_push_script_source(False),
        timeout_s,
        lambda: identity.title_push_count() > before,
        finder=finder,
        runner=runner,
    )
    return identity.active_window_title() if result is True else None


def read_cursor(
    timeout_s: float = 1.0, *, finder=shutil.which, runner=subprocess.run
) -> bool:
    """Read the pointer position and the output that contains it from KWin
    once, caching both in identity (active_cursor / active_output answer
    from this read); False when nothing arrived or KWin could not be
    reached. Never raises.

    KWin scripting has no cursor signal, and the voice-mouse grid needs
    the pair at click moments — not as a stream — so this rides the same
    one-shot channel refresh_title uses: load the read script, run it,
    watch identity.cursor_push_count() grow. Self-report (the listener-lane
    rule): a True lands with the numbers in the identity log line, a False
    is the caller's named no-answer timeout (grid.py logs it)."""
    before = identity.cursor_push_count()
    result = _run_one_shot_script_and_wait_for_arrival(
        cursor_read_script_source(),
        timeout_s,
        lambda: identity.cursor_push_count() > before,
        finder=finder,
        runner=runner,
    )
    return result is True


def _parse_script_id(proc) -> int:
    # loadScript's int reply: -1 = name busy, -2 = no parseable reply; the
    # distinction keeps the retry policy off the parse failure.
    if proc is None or proc.returncode != 0:
        return -2
    try:
        return int(proc.stdout.strip())
    except ValueError:
        return -2


def _find_kde_tool(finder):

    return next((tool_name for tool_name in _KDE_TOOLS if finder(tool_name)), None)


def _run_qdbus_call(runner, argv: list[str]):

    try:
        return runner(argv, capture_output=True, text=True, timeout=_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
