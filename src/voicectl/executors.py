"""executors.py — the `keys`, `kde`, `launch` and `atspi` executors
(DESIGN.md pipeline 7): turn a routed command into one argv-only subprocess
call, or into one action on the accessibility bus.

Zero privilege, no shell (AGENTS.md #4): every action maps to a fixed argv
list built per the command-map contract — `keys` is xdotool or the uinput
virtual keyboard (VS-14, chosen by [delivery].backend), `kde` triggers a
configured KDE global shortcut over DBus (qdbus6/qdbus calling
org.kde.kglobalaccel), `launch` is
`systemd-run --user --collect`, which detaches the app from the daemon's
session so a daemon restart never kills the user's windows. Never shell=True;
a launch target is shlex.split back into argv, so shell metacharacters in the
map stay literal words, never syntax.

`atspi` (VS-24) is the one executor that is not a subprocess: `arg` is the
name the speaker gave the element, `target` the sub-command (click / focus /
list), and all of the AT-SPI mechanics — the tree walk, the name resolver,
the destructive-name blocklist — live in atspi.py. This module only decides
what to report: every outcome is one stderr line in the house style (a
failure raises, and deliver makes it loud), and it never pastes the
utterance instead.

Headless purity: importing this module touches no X display and probes no
binary. `available()` answers readiness (call it at startup or map load);
`run()` stays honest anyway — a missing or vanished binary raises a
RuntimeError naming the package to dnf install, never a silent no-op.

`cmd` is duck-typed to avoid coupling to grammar.py's loader: any object with
.action (keys|kde|launch|atspi), .target (per the contract) and .in_ (the optional
per-app override table, keys = WM_CLASS class lower-cased) works. The
effective target resolves per the focused app the same way the text executor
resolves its paste chord (override if the class is in the table, else the
global target; unknown or unknown-class apps never get a guess).

runner/finder are the headless test seam: run() never execs and never calls
the real which() when they are injected, which is what lets
tests/test_executors.py prove exact argv without an X session.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys

from . import atspi, identity
from .text import chord_for_app

# One subprocess guard per action: these binaries return immediately (key
# injection, a dbus call, a job handoff), so a wedged one means the session
# is broken — fail loudly at the timeout rather than wedge the daemon.
_RUN_TIMEOUT_S = 10.0

# The four executors of the command-map contract; grammar.py validates
# against this set, run() re-checks as belt-and-braces.
ACTIONS = ("keys", "kde", "launch", "atspi")

# Named activation (VS-24) talks to the accessibility bus through the
# daemon's one AtspiHub — a module singleton set once at startup, because
# `run()`'s signature is the router's contract and every existing caller
# (and test) passes only the keys/kde/launch parameters. Tests inject
# hub= per call instead.
_HUB: object | None = None


def set_hub(hub) -> None:
    """Install the process-wide AtspiHub (src/voicectl/atspi.py). The daemon
    calls this once at startup; the hub is stateless between utterances, so
    there is nothing to tear down."""
    global _HUB
    _HUB = hub


def get_hub():
    """The installed AtspiHub, or None when the daemon never wired one."""
    return _HUB


# Key delivery backends for `keys` (VS-14): xdotool injects via XTEST and
# needs an X server; uinput writes to a kernel virtual keyboard (uinput.py)
# and survives Wayland. kde and launch go over the session bus / systemd
# and are backend-independent.
BACKENDS = ("xdotool", "uinput")


def delivery_backend(value: object) -> str:
    """Validate a backend name. Any other value is an error rather than a
    silent fallback — which backend injects keystrokes is a behaviour the
    owner has to spell correctly (same rule as [ptt].mode)."""
    name = str(value)
    if name not in BACKENDS:
        raise ValueError(f"delivery backend {name!r} is not supported: known "
                         f"{', '.join(BACKENDS)} — config key "
                         "[delivery].backend")
    return name


# The uinput device node; not writable means the udev rule or the module
# is missing, and the installer script does both.
_UINPUT_DEV = "/dev/uinput"

# kde fires a configured global shortcut through KGlobalAccel's own DBus API:
# <qdbus> org.kde.kglobalaccel /component/<component>
# org.kde.kglobalaccel.Component invokeShortcut <name>. The binary ships
# under three names: qdbus-qt6 (what Fedora's qdbus-qt6 package installs),
# qdbus6 (Arch et al) and qdbus (Qt5). kdotool is deliberately NOT in this chain:
# it has no `shortcut` command at all (its `--shortcut` option registers NEW
# shortcuts for generated KWin scripts), so `kdotool shortcut overview` could
# only ever exit 1. Shortcut identity is component + internal name, per
# kglobalacceld src/component.cpp (path "/component/"+component, invokeShortcut
# looks the name up by QAction objectName, not by display text).
_KDE_TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")
_KGA_SERVICE = "org.kde.kglobalaccel"
_KGA_IFACE_METHOD = "org.kde.kglobalaccel.Component.invokeShortcut"

# Fedora package per binary, so every failure message names what to install.
_PACKAGES = {"xdotool": "xdotool", "qdbus-qt6": "qdbus-qt6",
             "qdbus6": "qdbus-qt6", "qdbus": "qdbus-qt5",
             "systemd-run": "systemd"}


def _missing(binary: str) -> str:
    return f"{binary} not found — dnf install {_PACKAGES[binary]}"


def _kde_missing() -> str:
    return ("none of " + ", ".join(_KDE_TOOLS) + " found — dnf install "
            + _PACKAGES["qdbus6"])


def _uinput_missing() -> str:
    return (f"{_UINPUT_DEV} is not writable — run "
            "scripts/install-uinput-rule.sh (uaccess tag + module load), "
            "then restart the daemon")


def available(action: str, finder=shutil.which, *,
              backend: str = "xdotool", access=os.access,
              hub=None) -> tuple[bool, str]:
    """(ok, why_not) for one action. Called at startup so the daemon can warn
    about an unrunnable map once instead of failing on every utterance.
    `launch` is always ok: systemd-run ships with systemd, and a runtime
    failure (bad binary in the target) surfaces honestly from run().
    For `keys` the backend decides what readiness means: xdotool looks for
    the binary, uinput looks for a writable /dev/uinput — `access` is the
    probe seam for tests. `atspi` asks the wired hub (else the module's own
    probe): enabled in [atspi] and an AT-SPI client importable — probing
    imports only, so answering never needs a bus."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = delivery_backend(backend)
    if action == "keys":
        if backend == "uinput":
            # No binary involved: the kernel device IS the tool, so an
            # xdotool probe would lie about this path's readiness.
            if access(_UINPUT_DEV, os.W_OK):
                return True, ""
            return False, _uinput_missing()
        return (True, "") if finder("xdotool") else (False, _missing("xdotool"))
    if action == "kde":
        if any(finder(tool) for tool in _KDE_TOOLS):
            return True, ""
        return False, _kde_missing()
    if action == "atspi":
        # The wired hub answers (it can, it tried); with none, the module's
        # own probe says whether this interpreter could. `hub=` is the test
        # seam — the AT-SPI client question is not a binary on PATH, so it
        # deliberately does not reuse `finder`.
        wired = hub if hub is not None else _HUB
        why = wired.reason if wired is not None else atspi.readiness()[1]
        return (True, "") if not why else (False, f"atspi: {why}")
    return True, ""


def run(cmd, app_class: str | None,
        runner=subprocess.run, finder=shutil.which, *,
        backend: str = "xdotool", keyboard=None,
        arg: str | None = None, hub=None, trace: dict | None = None) -> None:
    """Execute one routed command against the focused app's WM_CLASS class
    (lower-cased, or None). Raises RuntimeError when the tool is missing,
    vanished or exits nonzero — naming the tool, the target (config, safe to
    log; transcripts never are) and the exit code — and ValueError for an
    action outside the contract, which map validation should have prevented.
    backend/keyboard steer the `keys` delivery (VS-14): "uinput" sends the
    resolved chord through the daemon's open VirtualKeyboard (no subprocess),
    anything else keeps the xdotool argv path. An unknown backend name fails
    loudly like a config typo, never as a silent fallback.

    arg/hub belong to `atspi` (VS-24): `arg` is the spoken name of the
    element (`click save as` -> "save as"), `hub` the AtspiHub to walk — the
    startup singleton when it is not given, `trace` the debug capture's dict
    for the same lane (debuglog "atspi" event; ignored by every other action).
    Every atspi outcome that is not an activation is a raise with the sentence
    to say back to the owner, so the router's loud-and-consumed rule covers
    this lane for free."""
    action = cmd.action
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r} (known: {', '.join(ACTIONS)})")
    backend = delivery_backend(backend)
    target = chord_for_app(app_class, cmd.target, cmd.in_)

    if action == "atspi":
        _run_atspi(hub if hub is not None else _HUB, target, app_class, arg,
                   trace)
        return
    if action == "keys" and backend == "uinput":
        # The per-app override resolved above applies identically on both
        # backends. No runner/finder here at all: the daemon opened the
        # keyboard at startup, so None can only be a wiring bug — an honest
        # RuntimeError beats a misleading "dnf install" suggestion.
        if keyboard is None:
            raise RuntimeError("uinput backend but no keyboard wired — daemon "
                               "bug (executors.run needs keyboard=...)")
        keyboard.send(target)
        return
    if action == "keys":
        if not finder("xdotool"):
            raise RuntimeError(_missing("xdotool"))
        argv = ["xdotool", "key", target]
    elif action == "kde":
        tool = next((t for t in _KDE_TOOLS if finder(t)), None)
        if tool is None:
            raise RuntimeError(_kde_missing())
        # target contract: "<component>/<internal shortcut name>", e.g.
        # "kwin/Overview" — the name kglobalacceld matches against, NOT the
        # System Settings display text ("Toggle Overview").
        component, sep, shortcut = target.partition("/")
        if not sep or not component or not shortcut:
            raise ValueError(
                f"kde target {target!r} must be '<component>/<shortcut "
                "name>', e.g. 'kwin/Overview' — map validation should have "
                "rejected it")
        argv = [tool, _KGA_SERVICE, f"/component/{component}",
                _KGA_IFACE_METHOD, shortcut]
    else:  # launch: no presence precheck — systemd-run is always there.
        argv = ["systemd-run", "--user", "--collect", "--", *shlex.split(target)]

    try:
        proc = runner(argv, timeout=_RUN_TIMEOUT_S, capture_output=True)
    except FileNotFoundError:
        # Binary vanished between which() and exec (or launch ran anyway and
        # systemd-run is gone): same honest message as the precheck.
        raise RuntimeError(_missing(argv[0])) from None
    if proc.returncode != 0:
        # The tool's own stderr is the only diagnostic that distinguishes a
        # typo'd shortcut name ("No such method ...") from a dead session bus,
        # so it goes into the log line, trimmed and capped.
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"{argv[0]} {target!r} exited {proc.returncode}"
                           + (f": {detail[:200]}" if detail else ""))


# --- the atspi executor (VS-24) -----------------------------------------------

# Log prefix: a named click and an xdotool failure must read alike in the
# journal. `_LIST_LIMIT` is how many elements `what can I click` prints
# before stopping, `_AMBIGUITY_SHOWN` how many candidates an ambiguous name
# names — enough to disambiguate by ear, short enough to stay one utterance.
_PREFIX = "voicectl.executors: "
_LIST_LIMIT = 15
_AMBIGUITY_SHOWN = 3
_ATSPI_SUBS = ("click", "focus", "list")


def _run_atspi(hub, sub: str, app_class: str | None,
               arg: str | None, trace: dict | None = None) -> None:
    """`click <name>` / `focus on <name>` / `what can I click`, on the focused
    app's accessibility tree.

    Exactly one outcome activates an element, and it prints what it fired.
    Every other outcome RAISES with the sentence the owner needs to hear —
    unavailable hub, nothing clickable, no match, an ambiguous name — because
    that is what makes a VS-24 failure loud and consumed in deliver
    (daemon.py): a command that matched never becomes dictated prose. The
    blocklist lives in atspi.py and raises DestructiveActionError, which
    propagates through here untouched: refusing is loud too.

    `trace` is the debug capture's dict (daemon.py), filled on the way out of
    EVERY branch, including the raising ones, so events.jsonl alone explains a
    failed click: "verdict" ONE|AMBIG|NONE|FIRED|REFUSED|ERROR, "detail" in
    the app's own words, plus "action"/"action_index" when something fired.
    The hub's walk and the resolver write their halves of the same dict. With
    trace=None nothing is built and every line below behaves byte-identically
    to the non-debug run."""
    if hub is None:
        raise RuntimeError("atspi action but no hub wired — daemon bug "
                           "(executors.set_hub at startup)")
    reason = hub.reason
    if reason:
        _trace(trace, verdict="ERROR", detail=reason)
        raise RuntimeError(f"atspi: {reason}")
    if sub not in _ATSPI_SUBS:
        raise ValueError(f"atspi target {sub!r} must be one of "
                         f"{'|'.join(_ATSPI_SUBS)} — map validation should "
                         "have rejected it")
    app = app_class or "<no focused app>"
    # The cached KWin caption rides along: a Gecko frame exposes no focus
    # state, so this is the only thing that says which of the program's
    # windows the speaker is looking at (VS-43).
    nodes = hub.interactive(app_class, trace=trace,
                            active_title=identity.title())

    if sub == "list":
        lines, total = hub.describe(nodes, limit=_LIST_LIMIT)
        if not lines:
            _trace(trace, verdict="NONE",
                   detail=f"nothing clickable for {app} (tree empty or absent)")
            raise RuntimeError(
                f"atspi: nothing clickable for {app} — either it is not on "
                "the accessibility bus or its tree is empty; if it was "
                "running before the accessibility bus restarted, relaunch "
                "it (bench/ATSPI-PROBE.md §1)")
        # `what can I click` resolves nothing, so its verdict is ONE in the
        # contract's sense: the route ended with an answer and fired nothing.
        _trace(trace, verdict="ONE", detail=f"listed {len(lines)} of {total}")
        shown = str(len(lines)) + (f" of {total}" if total > len(lines) else "")
        print(f"{_PREFIX}{shown} clickable in {app} — say \"click <name>\":",
              file=sys.stderr)
        for line in lines:
            print(f"{_PREFIX}{line}", file=sys.stderr)
        return

    if not arg:
        _trace(trace, verdict="NONE", detail=f"{sub} reached without a name")
        raise RuntimeError(f'atspi {sub} needs a name — say e.g. "{sub} ok"')
    matches = atspi.resolve(nodes, arg, hub.aliases, trace=trace)
    # No message here quotes the spoken name — it is transcript content, and
    # these lines land in the journal (AGENTS.md #3). The candidates, which
    # are the app's own element names, carry the whole diagnostic.
    if not matches:
        _trace(trace, verdict="NONE",
               detail=f"no clickable element in {app} matched")
        raise RuntimeError(f'atspi: nothing clickable in {app} matches that '
                           'name — say "what can I click"')
    if len(matches) > 1:
        options = "; ".join(f"{m.name or '<unnamed>'} ({m.role} @ {m.path})"
                            for m in matches[:_AMBIGUITY_SHOWN])
        _trace(trace, verdict="AMBIG", detail=f"{len(matches)} candidates")
        raise RuntimeError(f"atspi: that name is ambiguous "
                           f"({len(matches)}): {options} — name it more "
                           "precisely")
    node = matches[0]
    if sub == "focus":
        if not hub.focus(node):
            _trace(trace, verdict="ERROR",
                   detail=f"{node.name!r} ({node.role}) exposes no focus path")
            raise RuntimeError(f"atspi: {node.name!r} ({node.role}) exposes no "
                               "way to focus it")
        _trace(trace, verdict="ONE",
               detail=f"focused {node.name!r} ({node.role} @ {node.path})")
        print(f"{_PREFIX}focus -> {node.name!r} ({node.role})",
              file=sys.stderr)
        return
    try:
        fired = hub.activate(node, verb="click")
    except atspi.DestructiveActionError:
        word = _blocked_word(hub, node)
        _trace(trace, verdict="REFUSED",
               detail=f"blocklist word {word!r} on {node.name!r}"
                      if word else f"destructive name {node.name!r}")
        raise
    _trace(trace, verdict="FIRED",
           detail=f"{node.name!r} ({node.role} @ {node.path})",
           action=fired, action_index=_action_index(node, fired))
    print(f"{_PREFIX}clicked {node.name!r} ({node.role}) via {fired} "
          f"[{node.path}]", file=sys.stderr)


def _trace(trace: dict | None, **fields) -> None:
    """Fill the debug trace when one is open; with None this is a no-op, which
    is what keeps the production path free of any capture work."""
    if trace is not None:
        trace.update(fields)


def _action_index(node, fired: str) -> int | None:
    """Which of the element's own action names was fired (the index the AT-SPI
    Action interface received), None when the name is not one of them — the
    hub fires an action it read from the node, so None means a hub bug."""
    for i, name in enumerate(node.actions):
        if name.lower() == (fired or "").lower():
            return i
    return None


def _blocked_word(hub, node) -> str:
    """The blocklist word that refused this node, searched in the element name
    first and then in its action names ("" when the hub exposes no pattern,
    which is what a test seam looks like). Element and action names are the
    app's words, never the speaker's, so quoting one is allowed."""
    fn = getattr(hub, "dangerous", None)
    if fn is None:
        return ""
    try:
        pattern = fn()
    except Exception:
        return ""
    if pattern is None:
        return ""
    for text in (node.name or "", *node.actions):
        m = pattern.search(text)
        if m:
            return m.group(0)
    return ""
