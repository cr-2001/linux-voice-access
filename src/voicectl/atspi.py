"""atspi.py — named activation on the AT-SPI accessibility bus (VS-24).

`click ok`, `focus on url bar` and `what can I click` are answered here.
The daemon asks for the focused app's interactive elements, resolves the
spoken name against them, and fires the element's OWN action — no chord, no
per-app keymap, and the same door on kwin_x11 and kwin_wayland because the
tree is session-bus D-Bus, not X (tests/bench/ATSPI-PROBE.md).

The AT-SPI client is a duck-typed pair of backends (pyatspi, then gi's
Atspi): both expose the same accessors (name/role/child_count/child/
actions/do_action/rect_ok/attributes) and both hide the
camelCase-vs-snake_case traps of the two Fedora wrappers behind those
accessors — the wrong spelling raised deep in every walk and looked
exactly like a dead Qt bridge (tests/bench/ATSPI-PROBE.md). The runbook
stays the measurement reference; this module is the runtime path.

Headless purity: `gi` and `pyatspi` exist only on the host's system python,
never in the dev venv, so they are imported INSIDE the backend constructors
and nowhere else. Importing this module, constructing an AtspiHub and
loading a fake tree needs no display, no bus and no native library —
tests/tests/test_atspi.py drives the whole lane over an injected fake
backend, exactly like tests/test_executors.py injects runner/finder.

Safety: nothing fires unless the name resolved to exactly one element, and
the destructive-name blocklist (the probe's DANGEROUS regex, extended with
trash/shutdown/restart/kill/format/empty) refuses both the element name and
the action name — DestructiveActionError, before any D-Bus call. `click`
therefore cannot delete, close, quit or empty anything; the repo invariant
"no destructive verbs" (DESIGN.md safety) holds on this lane too. Focus is
not an activation and is not blocklisted.

Enablement (tests/bench/ATSPI-PROBE.md ruling 1, measured on at-spi2 2.58.9):
nothing turns the tree on by itself here — the daemon WRITES
org.a11y.Status IsEnabled=true once at startup and tolerates the failure
visibly. Chromium-family trees additionally stay empty until something
touches them, so a thin walk pokes each frame with getAttributes() and
re-walks once (tests/bench/results/atspi.md:30-33).
"""
from __future__ import annotations

import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from difflib import get_close_matches
from pathlib import Path

from .grammar import normalize

_REPO_ROOT = Path(__file__).resolve().parents[2]

# Roles that can be acted on. Same set the probe matrix measured
# (tests/bench/results/atspi.md), so "interactive" means the same thing in
# the matrix and in the runtime path.
INTERACTIVE_ROLES = frozenset({
    "push button", "toggle button", "check box", "radio button",
    "menu", "menu item", "check menu item", "radio menu item",
    "entry", "password text", "combo box", "list item", "table cell",
    "link", "slider", "spin button", "page tab",
    "column header", "row header",
})

# The blocklist: names that must never be fired by voice. Ported from the
# probe's --fire refusal (recorded in tests/bench/ATSPI-PROBE.md, pinned
# by tests/test_atspi.py) and extended with the trash/power words VS-24
# can reach in a file manager or a system dialog. Word-bounded and
# case-insensitive, matched against the element name AND the action name;
# the element-name half exempts the page-tab role
# (VS-46: a tab title is prose, and switching a tab is never destructive).
_DANGEROUS_WORDS = (r"delete|remove|empty trash|trash|quit|close|force|kill|"
                    r"format|shutdown|restart|log ?out|erase|clear|discard|"
                    r"revert|cancel|empty")

# The never-permit catalog (VS-68, decision-23): the part of the blocklist that
# is never confirmation material — the damage is unrecoverable (a volume, the
# trash contents, an erased device) or it ends the session the speaker is
# speaking in. A catalog word is refused outright, with `[exec] confirm = off`
# just as with it on: the opt-out buys back the confirmable tier, not this one.
# Every word here is also in the blocklist, and the catalog is searched FIRST,
# so a name matching both lands in the never-permit tier.
_NEVER_PERMIT_WORDS = (r"shutdown|restart|reboot|log ?out|log ?off|logoff|"
                       r"format|erase|empty trash|force")

# The three tiers one action lands in (VS-68, decision-23). SAFE fires as
# before; ARM is a confirmation candidate — shown, then fired on the spoken
# confirmation; NEVER is the catalog refusal above.
TIER_SAFE = "safe"
TIER_ARM = "arm"
TIER_NEVER = "never"

# Action names that are never an activation verb: SetFocus moves focus
# without pressing anything, so `click` must not settle for it.
_FOCUS_ACTIONS = ("setfocus", "focus")

#: Actions a toolkit reports among the node's actions yet which activate
#: nothing of their own: Gecko's clickAncestor presses a CLICKABLE
#: ANCESTOR of the element — it does nothing when the element's clickable
#: content is INSIDE it (measured on the owner's page, 2026-12-12: a web
#: list row fired "via clickAncestor" and the page never moved).
_INERT_ACTIONS = frozenset({"clickancestor"})

# Verb preference for choosing WHICH exposed action to fire, case-"insensitive.
# Qt hands out Press/ShowMenu/Toggle/SetFocus, GTK "click", Gecko
# press/jump/select/clickAncestor/switch (tests/bench/results/atspi.md:38-40), so
# the order is toolkit-tolerant: press before click, jump/select (a real
# activation in Gecko) ahead of toggle, showmenu late because it opens a
# menu instead of following the target, open last.
ACTION_PREFERENCE = ("press", "click", "jump", "select", "toggle", "check",
                     "showmenu", "open")

# One utterance's tree walk. The probe walked 3000 nodes in 0.8 s
# (tests/bench/results/atspi.md), so 1500 nodes inside 1.5 s stays well under the
# per-utterance budget of the worker thread while covering a konsole (645)
# or a dolphin (up to 3000, truncated) window.
WALK_CAP = 1500
WALK_BUDGET_S = 1.5

# A browser window is a different animal: the document is thousands of nodes
# and the chrome the speaker aims at (tab strip, nav bar) is a small branch in
# front of it. Measured on the host through the debug capture
# (debug-captures/session-20261127T170359): a Firefox walk used its whole
# 1500-node budget in 255-300 ms, came back truncated, and every one of its
# 577 elements was web content — no chrome at all. The probe's matrix
# (tests/bench/results/atspi-2026-11-27-part2.txt) walked 3000 nodes in 517 ms, so
# 6000 nodes costs about 1.0-1.2 s: enough for the whole chrome branch plus the
# article's top, inside a 3.0 s ceiling that still leaves room for a slow bus.
_CAP_DOCUMENT = 6000
_BUDGET_DOCUMENT = 3.0

# A window showing a document. AT-SPI names the role after the content kind —
# "document web" (Firefox), "document frame" (Epiphany), "document
# spreadsheet" (LibreOffice) — so it is matched as a prefix, and the first
# on-screen document the WALK itself pops settles that walk's allowance
# (`_CAP_DOCUMENT`). There is no separate pre-scan that could disagree with
# the tree: the hunt this replaced read a bounded slice of the frame's
# children, and a live Firefox frame (VM run 2026-11-29) keeps its
# `document web` past that slice, so the hunt answered False in silence and
# no article link was reachable — the original VS-45 failure mode,
# reintroduced through the breadth cap (owner ruling 2026-11-29: one walk,
# one truth).
DOCUMENT_ROLE = "document"

#: how many document nodes a TRACED walk names in `trace["docs"]` (VS-44: the
#: stale-Gecko-tree experiment needs to know which page each window is showing
#: and how its tree reads; four is enough to cover the windows of one app).
#: Only a traced walk pays: one GetAttributes call per document, first four.
_TRACE_DOCS = 4

# Chromium's tree is built on demand: any GetAttributes call wakes it and it
# needs ~0.5 s to fill in (tests/bench/results/atspi.md:30-33). Poke + wait + one
# re-walk, never a loop.
THIN_TREE_NODES = 2
WAKE_POKE_S = 1.0

# VS-86 (owner ruling 2026-12-13): while a page lays out, the number of
# interactive elements whose rect answers the (-1,-1,-1,-1) placeholder
# CHANGES from event to event; when the layout is done the count stops
# changing (it may sit above zero forever — parked dropdowns answer the
# placeholder until opened). So: re-walk every SETTLE_WAIT_S while the
# count moves, stop at the first poll that sees no change. SETTLE_WAIT_S
# must exceed the gap between change events (Gecko lays out on vsync,
# ~17 ms; the wait is ~3 frames); SETTLE_WALKS caps a page whose count
# never stabilizes. Measured settle of one link: one or two polls.
SETTLE_WALKS = 6
SETTLE_WAIT_S = 0.05

# The states that mark "this is the window the speaker is looking at". One
# program often appears as several application nodes (one per window), so
# without these a name present in a background window would be clickable
# there. Both are honored because toolkits differ: Qt sets ACTIVE on the
# window, ATK/GTK and Gecko also mark the focused widget FOCUSED.
ACTIVE_STATES = frozenset({"active", "focused"})

# The states that say "this node is on the screen right now" — the visibility
# gate's only sufficient pair. A hidden browser tab's document and a closed
# menu both report neither (the two-window Firefox dump in
# tests/bench/results/firefox-full.jsonl holds 14 leaked documents and 417
# closed-menu rows among 4293 interactive ones).
SHOWN_STATES = frozenset({"showing", "visible"})
#: the menu container itself: `menu bar` and `menu item` are NOT gated — the
#: bar is always on screen and its items are reached through this node.
MENU_ROLE = "menu"
#: the Qt SURFACE roles whose own extents decide visibility (VS-78): the
#: bar, its popup surfaces, a tab strip, and the collapsed combo with its
#: unrealized list. See the walk gate.
MENU_BAR_ROLE = "menu bar"
POPUP_MENU_ROLE = "popup menu"
COMBO_BOX_ROLE = "combo box"
LIST_ROLE = "list"

# The tab strip and its page role (VS-67): the tab-structure gate keys on
# these. Qt keeps every tab page laid out, so neither the VS-47 states nor
# the VS-66 box can tell a hidden tab's content from the shown one
# (measured 2026-11-30, a8_dolphin_tabs: every hidden-tab cell reads
# showing+visible inside the window box); the strip's own structure and its
# Selection interface are the only truth (see `_tab_axis`).
PAGE_TAB_LIST_ROLE = "page tab list"
PAGE_TAB_ROLE = "page tab"

# The selection lane (VS-25 increment 1): rows a speaker can name but that
# expose no Action interface at all — a 500-row Dolphin file list answers
# `actions` with nothing on every row (measured 2026-11-30, wayland guest),
# while the LIST behind them exposes Selection and selectChild(INDEX) moves
# the selection (nSelectedChildren 0->1). These are the only roles activate
# may reach that way; every other actionless node stays an honest failure.
SELACTABLE_ROLES = frozenset({"list item", "table cell", "page tab"})
#: the fired-lane name reported when selection, not an Action, did the work:
#: one fired thing, named, in the trace and in the executor line
SELECTION_ACTION = "Selection"

# The walk's own lie detector (VS-47): a client library whose state accessor
# name has drifted returns empty for EVERY node, which is indistinguishable
# from a desktop with no states at all — and it silently degrades every window
# and visibility rule to walk-all. Once a walk has read states for this many
# nodes and not ONE came back non-empty, that is said out loud, once.
_SELFTEST_MIN_NODES = 20
_SELFTEST_LOGGED = False

# The enablement write and its guard. 2.58.9 leaves IsEnabled false on KDE
# unless a client writes it (tests/bench/ATSPI-PROBE.md §1/§2, ruling 1);
# busctl is in every systemd image, and a failure is a logged line, never a
# dead daemon.
_BUSCTL_TIMEOUT_S = 5.0
_ENABLE_ARGV = ("busctl", "--user", "set-property", "org.a11y.Bus",
                "/org/a11y/bus", "org.a11y.Status", "IsEnabled", "b", "true")

# The startup line VS-49 asked for: org.a11y.Bus answers which bus a fresh
# client is sent to. When apps sit orphaned on a dead launcher generation
# (VS-50), this line is the daemon's half of the two-truths comparison.
_ADDRESS_ARGV = ("busctl", "--user", "call", "org.a11y.Bus", "/org/a11y/bus",
                 "org.a11y.Bus", "GetAddress")

# VS-49 (owner ruling 2026-11-28): an empty candidate list must not hide
# WHETHER the app was on the bus at all — when nothing matched, the trace
# records what the bus DID report, ghost (children=0) registrations included.
_BUS_APPS_CAP = 40


def enable_accessibility(runner=subprocess.run) -> None:
    """Write org.a11y.Status IsEnabled=true (tests/bench/ATSPI-PROBE.md
    ruling 1: this box's at-spi2 2.58.9 leaves it false on KDE, and a false
    gate means every app's tree is empty). Idempotent, once at startup, and
    failure is ONE visible line — a missing bus or busctl must not stop the
    daemon, which still has dictation and every key command.

    Module-level because both sides may need it: the hub when it owns the
    connection, and the AT-SPI child process when the daemon runs isolated."""
    try:
        proc = runner(list(_ENABLE_ARGV), timeout=_BUSCTL_TIMEOUT_S,
                      capture_output=True)
    except Exception as e:
        _log(f"could not enable the accessibility bus ({e.__class__.__name__}: "
             f"{e}) — named activation will report this")
        return
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        _log(f"could not enable the accessibility bus (busctl exited "
             f"{proc.returncode}" + (f": {detail[:160]}" if detail else "")
             + ") — named activation will report this")
        return
    # Name the bus this process just enabled and will read, once, at the
    # same startup moment (VS-49: a capture and this line together tell the
    # owner whether daemon and apps were ever on the same bus).
    try:
        got = runner(list(_ADDRESS_ARGV), timeout=_BUSCTL_TIMEOUT_S,
                     capture_output=True)
        # busctl prints the returned variant as `s <len> "<address>"`.
        words = (got.stdout or b"").decode("utf-8", "replace").split()
        if got.returncode == 0 and len(words) >= 3 and words[0] == "s":
            _log(f"accessibility bus address (org.a11y.Bus): "
                 f"{words[2].strip(chr(34))}")
    except Exception as e:
        _log(f"accessibility bus address unreadable "
             f"({e.__class__.__name__}: {e})")


# Built-in name aliases: what people call a widget vs the names toolkits
# actually expose (tests/bench/results/atspi-2026-11-27.json vocab). A config
# [atspi].aliases table merges over these.
BUILTIN_ALIASES: Mapping[str, tuple[str, ...]] = {
    "address bar": ("url bar", "search and address bar", "location entry",
                    "address bar text"),
    "url bar": ("search and address bar", "location entry", "address bar"),
    "location bar": ("url bar", "search and address bar", "location entry"),
    # Firefox 140's app menu is the "Open menu" button in the nav bar. The
    # name is UNVERIFIED on the host (no capture has reached browser chrome
    # yet — see the walk-order fix), and a dead alias costs nothing: it is
    # tried through the ladder and simply answers nothing if absent.
    "hamburger": ("open menu",),
    "hamburger menu": ("open menu",),
    "app menu": ("open menu",),
}

# Words that name a ROLE: "click button ok" means filter to buttons.
ROLE_WORDS = ("menu", "button", "checkbox", "tab", "link", "entry", "combo",
              "slider", "item", "cell")

CONFIG_DEFAULTS = {"enabled": True}

_PACKAGES = "dnf install python3-pyatspi (or python3-gobject)"
#: the two reasons named activation cannot work, phrased once
DISABLED_REASON = "atspi disabled in config ([atspi].enabled = false)"
NO_CLIENT_REASON = f"no AT-SPI client importable — {_PACKAGES}"


@dataclass(slots=True)
class UINode:
    """One actionable element of a walked tree. Plain data on purpose: a
    test builds these from a dict tree, and `node` is the opaque live
    handle (None for a synthetic node, which cannot be activated).

    `app`/`frame` say WHICH window the element came from (the breadcrumb
    carries the same title, but the debug dump is read line by line, as the
    probe's `--dump-nodes` JSONL is — `dump_line()` maps onto exactly those
    fields). `states` is filled only by a traced walk: it costs one D-Bus
    round-trip per element, and nothing outside the dump reads it."""
    name: str
    role: str
    actions: tuple[str, ...]
    path: str                      # role breadcrumbs, last 3, for the report
    node: object | None = None
    app: str = ""                  # bus application name it was walked under
    frame: str = ""                # "window title|active,showing" ("" = none)
    states: tuple[str, ...] = ()   # traced walk only; never a match key
    # (x, y, w, h) component extents, filled ONLY by an interactive() call
    # that asked with_rect=True (VS-8: the hint overlay places its chips
    # from these). None = not asked for, or the element has no Component.
    rect: tuple[int, int, int, int] | None = None


def dump_line(n: UINode) -> dict:
    """One node as a --dump-nodes JSONL object (line schema:
    tests/bench/ATSPI-PROBE.md), so a daemon's per-command capture replays
    through tests/bench/atspi_dump.py like any host dump."""
    return {"app": n.app, "frame": n.frame, "name": n.name, "role": n.role,
            "actions": list(n.actions), "states": list(n.states),
            "path": n.path}


class DestructiveActionError(Exception):
    """Refused to fire a destructive name. `.name` is the offending
    element name; the message quotes both name and action."""

    def __init__(self, name: str, detail: str = "") -> None:
        super().__init__(f"refused to activate {name!r}"
                         + (f" — {detail}" if detail else "")
                         + " (destructive name, blocklist)")
        self.name = name


class ConfirmRequired(Exception):
    """The resolved element is a tier-2 destructive name: neither fired nor
    refused, it needs a confirmation first (VS-68, decision-23). The raise
    carries the RESOLVED node — the confirmation fires that stored element
    after revalidating it, never a fresh match for the same words.

    Raised by the executor lane and caught by the daemon's confirmation gate
    (`voicectl/confirm.py`); it is not a failure, so the loud-and-consumed
    error route in `deliver` must not report it as one."""

    def __init__(self, node: "UINode", word: str) -> None:
        super().__init__(f"{node.name!r} ({node.role}) is a destructive name "
                         f"({word!r}) — armed for confirmation")
        self.node = node
        self.word = word


# ---------------------------------------------------------------------------
# the AT-SPI backends (host-only imports, constructors only)

#: the state names this module ranks on, in the spelling its clients use
_STATE_LABELS = ("active", "focused", "showing", "visible")


def _from_namespace(ns) -> dict[str, object] | None:
    """The four state constants from one namespace, or None unless it has
    them ALL — half a set is as useless as none, and quieter."""
    out: dict[str, object] = {}
    for label in _STATE_LABELS:
        const = getattr(ns, f"STATE_{label.upper()}", None)
        if const is None:
            return None
        out[label] = const
    return out


def _resolve_state_constants(pyatspi_module) -> tuple[dict[str, object], str]:
    """`(constants, namespace)` for the first namespace that supplies all four
    AT-SPI state constants, tried in order: the `pyatspi` module itself, its
    `state` submodule, then the `Atspi` typelib's `StateType` through gi
    (imported here, never at module import time — the same discipline as
    `GiBackend`). Returns `({}, "unknown")` when none of them do: that is API
    drift and the caller logs it once instead of degrading silently."""
    name = getattr(pyatspi_module, "__name__", "pyatspi")
    got = _from_namespace(pyatspi_module)
    if got:
        return got, name
    try:
        submodule = importlib.import_module(f"{name}.state")
    except Exception:
        submodule = None
    if submodule is not None:
        got = _from_namespace(submodule)
        if got:
            return got, f"{name}.state"
    try:
        import gi  # noqa: N813 - host module, inside the function on purpose
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: N813 - same
        t = Atspi.StateType
        return ({label: getattr(t, label.upper())
                 for label in _STATE_LABELS}), "Atspi.StateType"
    except Exception:
        return {}, "unknown"


class PyAtspiBackend:
    """Preferred client: the pyatspi wrapper. query* raises NotImplementedError
    when a node lacks the interface; every accessor stays defensive because
    the tree can die mid-walk (app exits, D-Bus timeout)."""

    id = "pyatspi"

    def __init__(self, pyatspi_module=None) -> None:
        self._p = pyatspi_module if pyatspi_module is not None \
            else __import__("pyatspi")
        self._state_consts: dict[str, object] | None = None
        self._state_warned = False
        #: where the state constants came from, for the debug trace
        self.states_api = ""

    def state_constants(self) -> dict[str, object]:
        """The four state constants, looked up ONCE per client and cached.

        A host build that does not carry them must say so: resolving them
        inside `states()` with one `try` per constant turned a missing
        `pyatspi.STATE_ACTIVE` into an empty state set for every node in
        silence, and every window rule degraded to walk-all (host 2026-11-28,
        found because Qt frames — which do expose states — read `states:[]`).
        `states_api` records the namespace that answered, or "unknown"."""
        if self._state_consts is None:
            consts, api = _resolve_state_constants(self._p)
            self._state_consts, self.states_api = consts, api
            if not consts and not self._state_warned:
                self._state_warned = True
                _log("state constants not found (pyatspi API drift) — "
                     "window preference degraded")
        return self._state_consts

    def desktop(self):
        return self._p.Registry.getDesktop(0)

    def name(self, n) -> str:
        return n.name or ""

    def role(self, n) -> str:
        return n.getRoleName()

    def child_count(self, n) -> int:
        return n.childCount

    def child(self, n, i):
        # Fedora pyatspi exposes camelCase wrappers (getChildAtIndex); accept
        # either spelling — the wrong one raises deep in every walk.
        fn = getattr(n, "getChildAtIndex", None) or n.childAtIndex
        return fn(i)

    @staticmethod
    def _act_count(ia) -> int:
        n = getattr(ia, "nActions", None)
        return n if n is not None else ia.get_n_actions()

    @staticmethod
    def _act_name(ia, i) -> str:
        fn = getattr(ia, "getName", None) or ia.get_action_name
        return fn(i) or ""

    def actions(self, n) -> list[str] | None:
        try:
            ia = n.queryAction()
        except NotImplementedError:
            return None
        except Exception:
            return None
        out = []
        for i in range(self._act_count(ia)):
            try:
                out.append(self._act_name(ia, i))
            except Exception:
                out.append("")
        return out

    def do_action(self, n, idx: int):
        ia = n.queryAction()
        fn = getattr(ia, "doAction", None) or ia.do_action
        return fn(idx)

    @staticmethod
    def _sel_count(isel) -> int:
        n = getattr(isel, "nSelectedChildren", None)
        return n if n is not None else isel.get_n_selected_children()

    @staticmethod
    def _sel_child(isel, i):
        fn = getattr(isel, "getSelectedChild", None) or isel.get_selected_child
        return fn(i)

    def selected_child_index(self, n) -> int | None:
        """The position, among the children whose role is "page tab", of the
        child this node's Selection interface reports as selected (VS-67:
        the Qt tab strip exposes no `selected` state on the tabs themselves
        — the active tab is the one the LIST reports selected, measured
        2026-11-30). None — never a guess — when the node has no Selection
        interface, the count is not exactly one (0 or several selected is
        no answer either), the reported child is not one of the page tabs,
        or any read raises."""
        try:
            isel = n.querySelection()
        except Exception:
            return None
        if isel is None:
            return None
        try:
            if self._sel_count(isel) != 1:
                return None
            selected = self._sel_child(isel, 0)
        except Exception:
            return None
        if selected is None:
            return None
        pos = 0
        try:
            for i in range(self.child_count(n)):
                child = self.child(n, i)
                if self.role(child) != PAGE_TAB_ROLE:
                    continue
                if child is selected or child == selected:
                    return pos
                pos += 1
        except Exception:
            return None
        return None

    @staticmethod
    def parent(n):
        """The direct parent, or None when the node has no parent accessor
        or the read raises: `getParent` is the pyatspi-side spelling,
        `get_parent` the gi one that pyatspi inherits. Public because the
        hub's VS-25.1 readback addresses the parent's Selection too."""
        fn = getattr(n, "getParent", None) or getattr(n, "get_parent", None)
        if fn is None:
            return None
        try:
            return fn()
        except Exception:
            return None

    def parent_child_index(self, n) -> int | None:
        """The position of `n` among its direct parent's children, counted
        only when the parent exposes Selection (VS-25 increment 1: the file
        row itself has no Action interface; the list's Selection interface
        is addressed by child index). None — never a guess — when the node
        has no parent, the parent exposes no Selection interface, any read
        raises, or `n` is not among the parent's children. Children are
        matched by identity first; the same accessible can arrive as a
        fresh wrapper, so role+name equality is the fallback pass."""
        parent = self.parent(n)
        if parent is None:
            return None
        try:
            if parent.querySelection() is None:
                return None
            kids = [self.child(parent, i)
                    for i in range(self.child_count(parent))]
        except Exception:
            return None
        for i, kid in enumerate(kids):
            if kid is n:
                return i
        try:
            role, name = self.role(n), self.name(n)
            for i, kid in enumerate(kids):
                if (kid is not None and self.role(kid) == role
                        and self.name(kid) == name):
                    return i
        except Exception:
            return None
        return None

    def select_via_parent(self, n) -> int | None:
        """Move the parent list's Selection onto `n` (VS-25 increment 1):
        locate it with parent_child_index, CLEAR the selection that is
        there, then selectChild(index) on the parent. The clear is
        VS-25.1: selectChild ADDS to the selection, so without
        clearSelection first successive clicks accumulate a
        multi-selection — and clear-then-select is the only shape under
        which "exactly one selected" can ever become true. A raise in the
        clear does not abort the select — it only means "could not clear",
        and the selection_state readback tells the caller the truth.
        Returns the index selected; None when the lane does not
        exist or the select raises — the caller reports that loudly,
        nothing falls back silently."""
        index = self.parent_child_index(n)
        if index is None:
            return None
        try:
            isel = self.parent(n).querySelection()
            clear = (getattr(isel, "clearSelection", None)
                     or getattr(isel, "clear_selection", None))
            if clear is not None:
                try:
                    clear()
                except Exception:
                    pass        # could not clear: the select continues
            fn = getattr(isel, "selectChild", None) or isel.select_child
            fn(index)
        except Exception:
            return None
        return index

    def selection_state(self, parent) -> int | None:
        """How many children the parent list's Selection interface reports
        selected right now (VS-25.1: the readback that gates Return —
        selectChild adds, so only this read can say whether the click left
        exactly one selection). nSelectedChildren as int, None — never a
        guess — when `parent` is None, exposes no Selection interface, or
        the read raises. Mirrors selected_child_index's structure, but
        stops at the COUNT: 0 and several are honest answers here, not
        "no answer"."""
        if parent is None:
            return None
        try:
            isel = parent.querySelection()
        except Exception:
            return None
        if isel is None:
            return None
        try:
            return int(self._sel_count(isel))
        except Exception:
            return None

    def _extents(self, n) -> tuple[int, int, int, int]:
        """The component extents (x, y, w, h) in desktop coordinates, raising
        whatever the toolkit raises — the two readers decide differently."""
        ic = n.queryComponent()
        x, y, w, h = ic.getExtents(self._p.DESKTOP_COORDS)
        return int(x), int(y), int(w), int(h)

    def rect_ok(self, n) -> bool | None:
        """The probe's capability probe, tri-state on purpose: None = this
        node has no Component interface, False = the read failed, else whether
        it has a real area. `rect()` is the walk's reader."""
        try:
            x, y, w, h = self._extents(n)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return w > 0 and h > 0 and abs(x) < 32768 and abs(y) < 32768

    def rect(self, n) -> tuple[int, int, int, int] | None:
        """(x, y, w, h) for the visibility gate, or None when the node is not
        a Component or the read fails — no signal, and the gate then judges on
        states alone (`_on_screen`)."""
        try:
            return self._extents(n)
        except Exception:
            return None

    def attributes(self, n) -> list[str]:
        """The Chromium tree wake (probe header: any GetAttributes call
        builds the renderer tree). Never raises: the poke is best-effort.
        A mapping comes back as "key:value" strings — flattened with list()
        it would lose every value, and a traced walk reads them back
        (`trace["docs"]`, VS-44)."""
        try:
            fn = getattr(n, "getAttributes", None) or n.get_attributes
            raw = fn() or []
            return ([f"{k}:{v}" for k, v in raw.items()]
                    if hasattr(raw, "items") else list(raw))
        except Exception:
            return []

    def states(self, n) -> frozenset[str]:
        """The four states this module ranks on, as a lowercase subset of
        {"active","focused","showing","visible"}. Empty means the node exposes
        no state set — never guess a window's rank.

        `get_state_set` is the accessor: gi and the gi-based pyatspi 2.58.2
        Fedora ships both expose it (pyatspi only aliases `getState`), and
        `Accessible.getStates` / `queryState` do not exist in that package at
        all — the name that used to be tried here raised on every node and the
        fallback turned it into a silent empty set, for every toolkit
        (tests/bench/ATSPI-STATES.md). So nothing is caught: a failing read
        reaches the caller counted as empty, and the hub's self-test says so
        out loud once the whole walk reads empty. The constants come from
        `state_constants()`, which resolves them once and loudly."""
        consts = self.state_constants()
        if not consts:
            return frozenset()
        ss = n.get_state_set()
        if ss is None:
            return frozenset()
        return frozenset(label for label, const in consts.items()
                         if ss.contains(const))

    def grab_focus(self, n) -> bool:
        """Component.grabFocus, when the node exposes one."""
        fn = getattr(n, "grabFocus", None) or getattr(n, "grab_focus", None)
        if fn is None:
            return False
        try:
            fn()
            return True
        except Exception:
            return False


class GiBackend:
    """Fallback: GObject-introspection Atspi directly (what pyatspi wraps).
    Interfaces come back as None when unsupported."""

    id = "gi-Atspi"
    #: the typelib supplies the state constants directly
    states_api = "Atspi.StateType"

    def __init__(self) -> None:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        Atspi.init()
        self._a = Atspi

    def desktop(self):
        return self._a.get_desktop(0)

    def name(self, n) -> str:
        return n.get_name() or ""

    def role(self, n) -> str:
        return n.get_role_name()

    def child_count(self, n) -> int:
        return n.get_child_count()

    def child(self, n, i):
        return n.get_child_at_index(i)

    def actions(self, n) -> list[str] | None:
        ia = n.get_action_iface()
        if ia is None:
            return None
        return [ia.get_action_name(i) or "" for i in range(ia.get_n_actions())]

    def do_action(self, n, idx: int):
        return n.get_action_iface().do_action(idx)

    def parent(self, n):
        """The direct parent, or None when the read raises: the gi spelling
        of PyAtspiBackend.parent (the same bus accessor, snake-cased)."""
        try:
            return n.get_parent()
        except Exception:
            return None

    def selected_child_index(self, n) -> int | None:
        """See PyAtspiBackend.selected_child_index: the same judgement on the
        gi client, where an unsupported interface comes back as None from
        `get_selection_iface` instead of raising."""
        isel = n.get_selection_iface()
        if isel is None:
            return None
        try:
            if isel.get_n_selected_children() != 1:
                return None
            selected = isel.get_selected_child(0)
            if selected is None:
                return None
            pos = 0
            for i in range(self.child_count(n)):
                child = self.child(n, i)
                if self.role(child) != PAGE_TAB_ROLE:
                    continue
                if child == selected:
                    return pos
                pos += 1
        except Exception:
            return None
        return None

    def parent_child_index(self, n) -> int | None:
        """See PyAtspiBackend.parent_child_index: the same judgement on the
        gi client, where no parent or no Selection interface comes back as
        None from `get_parent` / `get_selection_iface` instead of raising."""
        parent = self.parent(n)
        try:
            if parent is None or parent.get_selection_iface() is None:
                return None
            kids = [self.child(parent, i)
                    for i in range(self.child_count(parent))]
        except Exception:
            return None
        for i, kid in enumerate(kids):
            if kid is n or kid == n:
                return i
        try:
            role, name = self.role(n), self.name(n)
            for i, kid in enumerate(kids):
                if (kid is not None and self.role(kid) == role
                        and self.name(kid) == name):
                    return i
        except Exception:
            return None
        return None

    def select_via_parent(self, n) -> int | None:
        """See PyAtspiBackend.select_via_parent: locate `n` in the parent,
        CLEAR its selection (VS-25.1: selectChild adds, so the clear is
        what makes the click the only selection; a raise there only means
        "could not clear"), then `select_child(index)` on the parent's
        Selection interface."""
        index = self.parent_child_index(n)
        if index is None:
            return None
        try:
            isel = self.parent(n).get_selection_iface()
            clear = (getattr(isel, "clearSelection", None)
                     or getattr(isel, "clear_selection", None))
            if clear is not None:
                try:
                    clear()
                except Exception:
                    pass        # could not clear: the select continues
            fn = getattr(isel, "selectChild", None) or isel.select_child
            fn(index)
        except Exception:
            return None
        return index

    def selection_state(self, parent) -> int | None:
        """See PyAtspiBackend.selection_state: the same judgement on the gi
        client, where no Selection interface comes back as None from
        `get_selection_iface` instead of raising."""
        if parent is None:
            return None
        try:
            isel = parent.get_selection_iface()
            if isel is None:
                return None
            return int(isel.get_n_selected_children())
        except Exception:
            return None

    def _extents(self, n) -> tuple[int, int, int, int]:
        ic = n.get_component_iface()
        if ic is None:
            raise NotImplementedError("no Component interface")
        r = ic.get_extents(self._a.CoordType.SCREEN)
        if isinstance(r, tuple):      # GI out-arg style: (bool, Rect)
            r = r[-1]
        return int(r.x), int(r.y), int(r.width), int(r.height)

    def rect_ok(self, n) -> bool | None:
        """See PyAtspiBackend.rect_ok: None = no Component interface."""
        try:
            x, y, w, h = self._extents(n)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return w > 0 and h > 0 and abs(x) < 32768 and abs(y) < 32768

    def rect(self, n) -> tuple[int, int, int, int] | None:
        """See PyAtspiBackend.rect: the visibility gate's fallback signal."""
        try:
            return self._extents(n)
        except Exception:
            return None

    def attributes(self, n) -> list[str]:
        """See PyAtspiBackend.attributes: the same "key:value" strings either
        way, so a traced walk can read the values back."""
        try:
            raw = n.get_attributes() or []
            return ([f"{k}:{v}" for k, v in raw.items()]
                    if hasattr(raw, "items") else list(raw))
        except Exception:
            return []

    def states(self, n) -> frozenset[str]:
        """See PyAtspiBackend.states: the ranked subset of the node's state
        set, empty when the toolkit exposes none."""
        try:
            ss = n.get_state_set()
            if ss is None:
                return frozenset()
            t = self._a.StateType
            return frozenset(label for label, const in
                             (("active", t.ACTIVE), ("focused", t.FOCUSED),
                              ("showing", t.SHOWING), ("visible", t.VISIBLE))
                             if ss.contains(const))
        except Exception:
            return frozenset()

    def grab_focus(self, n) -> bool:
        try:
            return bool(n.grab_focus())
        except Exception:
            return False


_BACKEND_CLASSES = (PyAtspiBackend, GiBackend)
#: module names whose presence means an AT-SPI client is importable
CLIENT_MODULES = ("pyatspi", "gi")


def make_backend(finder=importlib.util.find_spec) -> object | None:
    """The first AT-SPI client that imports, or None when neither is
    installed. `finder` is the headless seam: it answers "is this importable"
    without executing the library."""
    if not any(finder(name) for name in CLIENT_MODULES):
        return None
    for cls in _BACKEND_CLASSES:
        try:
            return cls()
        except Exception as e:
            _log(f"{cls.__name__} unavailable ({e.__class__.__name__}: {e})")
    return None


def backend_available(finder=importlib.util.find_spec) -> bool:
    """Is any AT-SPI client importable on this interpreter? Probes, never
    imports: readiness must not need a display or a bus."""
    return any(finder(name) for name in CLIENT_MODULES)


# ---------------------------------------------------------------------------
# config: [atspi] (each module reads its own table, like ptt._ptt_table)

@dataclass(slots=True)
class AtspiConfig:
    """The validated [atspi] table."""
    enabled: bool = True
    extra_destructive: tuple[str, ...] = ()
    aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def dangerous(self) -> re.Pattern[str]:
        """The blocklist regex in force: the built-in words plus
        `extra_destructive`, validated by `atspi_config` at load."""
        return build_dangerous(self.extra_destructive)


def _config_path(config_path: Path | None) -> Path:
    """Config file for the [atspi] table, same search order as the other
    tables (explicit --config, $VOICECTL_CONFIG, repo voicectl.toml)."""
    if config_path is not None:
        return config_path
    env = os.environ.get("VOICECTL_CONFIG")
    return Path(env) if env else _REPO_ROOT / "voicectl.toml"


def _atspi_table(config_path: Path | None = None) -> dict:
    cfg = _config_path(config_path)
    if not cfg.is_file():
        return {}
    with cfg.open("rb") as fh:
        return tomllib.load(fh).get("atspi", {})


def atspi_config(config_path: Path | None = None) -> AtspiConfig:
    """[atspi] validated: `enabled` a boolean (default true),
    `extra_destructive` a list of non-empty words (appended to the blocklist;
    a word that is not a valid regex raises), `aliases` a table
    alias = ["canonical", ...] merged over BUILTIN_ALIASES. Strict types, the
    same rule as every other table: a boolean is not a guess and a typo'd
    blocklist must not quietly stop blocking."""
    table = _atspi_table(config_path)
    enabled = table.get("enabled", CONFIG_DEFAULTS["enabled"])
    if not isinstance(enabled, bool):
        raise ValueError(f"[atspi].enabled {enabled!r} is not a boolean")
    extra_raw = table.get("extra_destructive", [])
    if not isinstance(extra_raw, list):
        raise ValueError("[atspi].extra_destructive must be an array of "
                         "strings (words to refuse)")
    extra: list[str] = []
    for word in extra_raw:
        if not isinstance(word, str) or not word.strip():
            raise ValueError("[atspi].extra_destructive entries must be "
                             f"non-empty strings, got {word!r}")
        extra.append(word.strip())
    try:
        build_dangerous(extra)
    except re.error as e:
        raise ValueError(f"[atspi].extra_destructive is not a usable "
                         f"blocklist: {e}") from e
    aliases = _aliases(table.get("aliases", {}))
    return AtspiConfig(enabled=enabled, extra_destructive=tuple(extra),
                       aliases=aliases)


def _aliases(raw: object) -> dict[str, tuple[str, ...]]:
    """[atspi].aliases validated and merged over the built-ins: the table
    maps what people SAY to the name(s) toolkits expose. Keys and values are
    normalized here, so lookups never re-fold."""
    if not isinstance(raw, dict):
        raise ValueError('[atspi].aliases must be a table of '
                         'alias = ["name", ...] entries')
    out: dict[str, tuple[str, ...]] = {
        normalize(k): tuple(v) for k, v in BUILTIN_ALIASES.items()}
    for key, value in raw.items():
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not values:
            raise ValueError(f"[atspi].aliases.{key} must be a string or a "
                             "non-empty array of strings")
        names = []
        for name in values:
            if not isinstance(name, str) or not normalize(name):
                raise ValueError(f"[atspi].aliases.{key} entries must be "
                                 f"strings, got {name!r}")
            norm = normalize(name)
            if norm not in names:
                names.append(norm)
        out[normalize(str(key))] = tuple(names)
    return out


def build_dangerous(extra: Sequence[str] = ()) -> re.Pattern[str] | None:
    """The destructive-name blocklist: the probe's word list plus `extra`
    (config), word-bounded and case-insensitive. Raises re.error for a bad
    pattern so the config loader can name the key."""
    words = _DANGEROUS_WORDS
    if extra:
        words += "|" + "|".join(extra)
    return re.compile(rf"(?i)\b({words})\b")


def build_never_permit() -> re.Pattern[str]:
    """The never-permit catalog (VS-68, decision-23): fixed, config cannot
    widen or narrow it — `[atspi].extra_destructive` words join the armable
    tier only. Same word-bounded, case-insensitive shape as the blocklist."""
    return re.compile(rf"(?i)\b({_NEVER_PERMIT_WORDS})\b")


def name_tier(name: str,
              dangerous: re.Pattern[str] | None = None) -> tuple[str, str]:
    """The pure tier classification of one element NAME (VS-68, decision-23):
    (TIER_NEVER | TIER_ARM | TIER_SAFE, matched word or ""). The catalog is
    searched FIRST so an unrecoverable word is never confirmation material even
    though the blocklist matches it too; `dangerous` is the blocklist in force
    (`AtspiHub.dangerous()`, so `[atspi].extra_destructive` counts) and None
    means no blocklist at all, which is what a hub without a client answers.

    The word returned is the matched text — the label the confirmation surface
    shows and the confirmation phrase is built from ("close", "empty trash"),
    so the speaker reads back the word that decided the tier. Element names are
    the app's words and may be logged; the spoken query never enters here."""
    text = name or ""
    hit = build_never_permit().search(text)
    if hit:
        return TIER_NEVER, hit.group(0)
    hit = dangerous.search(text) if dangerous is not None else None
    if hit:
        return TIER_ARM, hit.group(0)
    return TIER_SAFE, ""


def readiness(config_path: Path | None = None,
              finder=importlib.util.find_spec) -> tuple[bool, str]:
    """(ok, why_not) for the named-activation lane at startup: config says
    enabled AND an AT-SPI client is importable. Probes imports, never does
    one, so this runs headless; a broken [atspi] table is a (False, reason)
    here and a startup exit 2 when the daemon reads the same table itself."""
    try:
        cfg = atspi_config(config_path)
    except ValueError as e:
        return False, str(e)
    if not cfg.enabled:
        return False, DISABLED_REASON
    if not backend_available(finder):
        return False, NO_CLIENT_REASON
    return True, ""


def _states(be, node) -> frozenset[str]:
    """The ranked state names of a node. A backend without the accessor (an
    older fake, a foreign client) means NO ranking information — which falls
    back to the merged walk, never to a guessed window.

    Every read is tallied on the backend instance (`states_reads` /
    `states_empty`) for the hub's API-drift self-test: a read that RAISES is
    counted as empty, because an accessor name that no longer exists raises on
    every node and the old silent fallback is exactly what the self-test
    exists to catch (tests/bench/ATSPI-STATES.md)."""
    fn = getattr(be, "states", None)
    if fn is None:
        return frozenset()
    try:
        out = frozenset(fn(node) or ())
    except Exception:
        _tally_states(be, empty=True)
        return frozenset()
    _tally_states(be, empty=not out)
    return out


def _tally_states(be, empty: bool) -> None:
    """Count one state read against this backend. Best-effort: a backend that
    refuses the attribute (slots, a frozen fake) simply has no self-test."""
    try:
        be.states_reads = getattr(be, "states_reads", 0) + 1
        be.states_empty = getattr(be, "states_empty", 0) + (1 if empty else 0)
    except Exception:
        pass


def _rank(be, app) -> int:
    """1 when this application node — or one of its windows — is the one the
    user is on (AT-SPI STATE_ACTIVE / STATE_FOCUSED), else 0."""
    if _states(be, app) & ACTIVE_STATES:
        return 1
    try:
        windows = be.child_count(app)
    except Exception:
        return 0
    for i in range(windows):
        try:
            if _states(be, be.child(app, i)) & ACTIVE_STATES:
                return 1
        except Exception:
            continue
    return 0


# How many resolution candidates the debug trace keeps (an ambiguity
# report shows three; ten is enough to see what the ladder was choosing between).
_TRACE_MATCHES = 10

# ---------------------------------------------------------------------------
# resolution

def _pick_reason(total: int, best: int, score: int) -> str:
    """Why this candidate application node was or was not walked — the
    trace's one-line answer to "why THAT window": `only` (one name-matched
    app on the bus), `active-state` (this one is active, the others are not),
    `background` (another one was active), `no-states-fallback` (nothing on
    the bus claimed an active window, so every same-named node was walked and
    the walk order decides — which is exactly what the capture must show)."""
    if total == 1:
        return "only"
    if best and score != best:
        return "background"
    return "active-state" if best else "no-states-fallback"


def names_tab_role(query: str) -> bool:
    """True when the spoken phrase carries the tab role word ('click tab
    <name>') — the phrasing that skips the destructive-NAME guard for a
    page tab (VS-46, owner ruling 2026-12-08)."""
    return PAGE_TAB_ROLE in _role_filter(query)[1]


def _role_filter(query: str) -> tuple[str, tuple[str, ...]]:
    """(query minus the role words, allowed AT-SPI roles) — "click button
    ok" means a button named ok, "click ok" means anything named ok. A query
    with no role word is unfiltered.

    The filter PREFERS the right role, it never vetoes a name: resolve()
    retries the unfiltered pool when the filtered one has no answer, because
    "tab"/"item"/"menu" are ordinary words inside real widget names ("New Tab"
    is a push button, not a page tab)."""
    words = query.split()
    hits: list[str] = []
    rest: list[str] = []
    for word in words:
        if word in ROLE_WORDS:
            hits.append(word)
        else:
            rest.append(word)
    if not hits:
        return query, ()
    allowed: list[str] = []
    for word in dict.fromkeys(hits):
        if word == "button":
            allowed += ["push button", "toggle button"]
        elif word == "checkbox":
            allowed += ["check box", "check menu item"]
        elif word == "menu":
            allowed += ["menu", "menu bar", "menu item"]
        elif word == "tab":
            allowed += ["page tab"]
        elif word == "link":
            allowed += ["link"]
        elif word == "entry":
            allowed += ["entry", "password text"]
        elif word == "combo":
            allowed += ["combo box"]
        elif word == "slider":
            allowed += ["slider"]
        else:                                  # item / cell
            allowed += ["list item", "table cell", "menu item"]
    return " ".join(rest), tuple(dict.fromkeys(allowed))


def resolve(nodes: Sequence[UINode], query: str,
            aliases: Mapping[str, Sequence[str]] = {},
            trace: dict | None = None) -> list[UINode]:
    """Rank `nodes` for the spoken `query`; best first, [] for no match.

    Deterministic ladder, first non-empty rung wins (no scores, no
    thresholds except the last rung's): 1 exact name; 2 exact after
    normalize() (so "save as" finds `Save As…` — the ellipsis is
    punctuation and normalize drops it); 3 name starts with the query; 4
    every query word appears in the name, any order ("new tab" matches
    "Tab New" and "New Tab (Ctrl+T)"); 5 difflib close matches at 0.8, the
    only rung with slack and the reason the ladder is ordered at all.

    Role words are peeled off first and filter the candidate pool instead of
    the name ("menu file" will not answer with a button named "File", and
    "button" alone means every button). Aliases come next: a query that is an
    alias (role words already stripped) tries each canonical name through the
    ladder, and the first canonical name that answers decides ("address bar"
    -> "url bar" ...). Identical name+role pairs are de-duplicated,
    keeping the first (the shallowest) path: the same toolbar in six app
    windows must not read as six candidates.

    `trace` (opt-in debug capture; see AtspiHub.interactive) is filled, never
    read: {"query": as received, "normalized": the key it became, "alias":
    the canonical name that answered or None, "rung": the answering rung
    (0 = the role word alone answered), "role_filter": the role words peeled
    off or None, "matches": the top 10 as {"name","role","path"}}. Passing it
    cannot change the answer — tests/test_atspi.py pins that.
    """
    key = normalize(query)
    if trace is not None:
        trace.update({"query": query, "normalized": key, "alias": None,
                      "rung": 0, "role_filter": None, "matches": []})
    if not key:
        return []
    role_query, roles = _role_filter(key)
    base = role_query or key
    filtered = [n for n in nodes if not roles or n.role in roles]
    if not role_query:
        # The query named a role and nothing else ("button"): the role filter
        # IS the answer — every button, deduplicated, and the caller decides
        # whether that is one element or an ambiguity report.
        only = _dedupe(filtered)
        if trace is not None:
            trace.update({"role_filter": _role_words(key, role_query),
                          "matches": [_match(m)
                                      for m in only[:_TRACE_MATCHES]]})
        return only
    queries = [base]
    for probe in dict.fromkeys((base, key)):
        for alias, names in (aliases or {}).items():
            if normalize(alias) == probe:
                queries += [normalize(c) for c in names]
    for q in dict.fromkeys(queries):
        # Role-filtered first; the full pool second, so a role word that is
        # really part of the name ("new tab") still resolves.
        pools = [filtered]
        if roles and len(filtered) != len(nodes):
            pools.append(list(nodes))
        for pool in pools:
            rung, hit = _ladder(pool, q)
            if not hit:
                continue
            out = _dedupe(hit)
            if trace is not None:
                trace.update({"rung": rung,
                              "role_filter": _role_words(key, role_query),
                              "alias": q if q not in (base, key) else None,
                              "matches": [_match(m)
                                          for m in out[:_TRACE_MATCHES]]})
            return out
    return []


def _match(n: UINode) -> dict:
    """One resolution candidate as the trace records it."""
    return {"name": n.name or "<unnamed>", "role": n.role, "path": n.path}


def _ladder(pool: Sequence[UINode], key: str) -> tuple[int, list[UINode]]:
    """The five rungs in order, as `(rung number, matches)`; (0, []) for no
    answer. The number exists for the debug trace — the ladder's order is the
    whole policy, so nothing else reads it."""
    named = [(n, normalize(n.name)) for n in pool]
    if not named:
        return 0, []
    exact_name = [n for n in pool if n.name == key]
    if exact_name:
        return 1, exact_name
    exact = [n for n, nk in named if nk == key]
    if exact:
        return 2, exact
    prefix = [n for n, nk in named if nk.startswith(key)]
    if prefix:
        return 3, prefix
    words = key.split()
    tokens = [n for n, nk in named if all(w in nk.split() for w in words)]
    if tokens:
        return 4, tokens
    close = set(get_close_matches(key, [nk for _, nk in named], n=len(named),
                                  cutoff=0.8))
    return (5, [n for n, nk in named if nk in close]) if close else (0, [])


def _role_words(key: str, role_query: str) -> str | None:
    """The role words the query carried ("menu file" -> "menu"), None when it
    carried none — the trace's record of why the pool was filtered."""
    rest = set((role_query or "").split())
    words = [w for w in key.split() if w not in rest]
    return " ".join(words) if words else None


def _dedupe(nodes: Sequence[UINode]) -> list[UINode]:
    out: list[UINode] = []
    seen: set[tuple[str, str]] = set()
    for n in nodes:
        ident = (normalize(n.name), n.role)
        if ident in seen:
            continue
        seen.add(ident)
        out.append(n)
    return out


# How long a refresh of the active-window title is remembered before the hub
# would ask KWin again (the refresh re-loads a KWin script: correct to do once
# after a mismatch, wrong to do per utterance).
TITLE_REFRESH_S = 30.0


def _title_matches(frame_name: str, active_title: str) -> bool:
    """Does an AT-SPI frame name name the SAME window as the title KWin says is
    active? Both sides are whatever some toolkit chose to put in a title bar,
    and `_collect` truncates frame names to 48 characters, so the test is
    prefix equality of the SHORTER normalized string:

        "Probe Item - Wikipedia — Mozilla Firef"  (AT-SPI, truncated)
        "Probe Item - Wikipedia — Mozilla Firefox" (KWin caption)

    Normalizing drops case and punctuation, so the em dash and the double space
    a title carries do not decide the match.
    """
    have, want = normalize(frame_name or ""), normalize(active_title or "")
    if not have or not want:
        return False
    short, long_ = (have, want) if len(have) <= len(want) else (want, have)
    return long_.startswith(short)


def _attr(attrs: object, key: str) -> str:
    """One value out of an AT-SPI GetAttributes result. Both clients hand back
    a list of "key:value" strings; a mapping is accepted too (pyatspi versions
    differ), and a value keeps its own colons, so a URL survives the split.
    "" when the key is not there."""
    want = key.lower()
    if not attrs:
        return ""
    try:
        pairs = (list(attrs.items()) if hasattr(attrs, "items")
                 else [str(a).split(":", 1) for a in attrs])
    except Exception:
        return ""
    for pair in pairs:
        k, v = pair if len(pair) == 2 else (pair[0], "")
        if str(k).strip().lower() == want:
            return str(v).strip()
    return ""


def _document_info(be, node, role: str) -> dict:
    """What a traced walk records about a document node (VS-44): its role, the
    URL the toolkit names for it — which page is this window really showing —
    and the node's own name. Every read is guarded and answers "" on failure:
    a trace never breaks a walk, and an unreadable attribute is a finding, not
    an exception."""
    try:
        attrs = be.attributes(node)
    except Exception:
        attrs = None
    try:
        name = (be.name(node) or "").strip()[:48]
    except Exception:
        name = ""
    return {"role": role,
            "uri": _attr(attrs, "url") or _attr(attrs, "URI"),
            "name": name}


def _on_screen(be, node) -> tuple[bool | None, str]:
    """Is this node on the screen the speaker is looking at, and WHICH signal
    answered? States first: a node that reports anything at all is judged by
    whether SHOWING and VISIBLE are both set. A read that comes back EMPTY is
    no answer (that is the shape of a toolkit that publishes nothing — or of a
    broken accessor), so the component extents decide: an area of zero is not
    on screen. `(None, "")` means neither signal exists: the walk descends
    exactly as it did before this rule existed, and the caller counts the node
    as unjudged rather than pretending it was checked."""
    shown = _states(be, node)
    if shown:
        return SHOWN_STATES <= shown, "states"
    read_rect = getattr(be, "rect", None)
    if read_rect is None:
        return None, ""
    try:
        area = read_rect(node)
    except Exception:
        return None, ""
    if area is None:
        return None, ""
    _x, _y, w, h = area
    return (w > 0 and h > 0), "rect"


def _box_verdict(rect: tuple | None, box: tuple) -> str:
    """One node's AABB verdict against its window's box — the tested rule
    of the VS-66 off-view `classify`, edge semantics copied exactly (the
    measurement is frozen in tests/bench/results/offview-2026-11-29.md):
    full containment is "inside" (a point rect inside the window counts as
    inside); any overlap that crosses an edge is "partial"; edge-tangent is
    no overlap to see = "outside". A rect that did not answer is "null":
    unjudged, never culled. `box` is a validated window rect
    (`_window_box` answered non-None), so the bench rule's
    "unjudged_frame" branch has no counterpart here."""
    if rect is None:
        return "null"
    x, y, w, h = rect
    fx, fy, fw, fh = box
    if x >= fx and y >= fy and x + w <= fx + fw and y + h <= fy + fh:
        return "inside"
    if x < fx + fw and x + w > fx and y < fy + fh and y + h > fy:
        return "partial"
    return "outside"


def _window_box(be, window) -> tuple | None:
    """The walked window's own component rect — the box the VS-66 gate
    judges against, read ONCE per window per walk call (the frame-box read
    measures 0.32 ms median, tests/bench/results/offview-2026-11-29.md; per-node
    reads would price the whole walk out). None — axis OFF for this window,
    walk it unchanged — when the accessor is absent, the read raises, it
    answers None, or the answer has zero area: there is no visible window to
    judge inside. The caller counts every None as `boxes_unjudged`; an axis
    silently off is not an axis."""
    read_rect = getattr(be, "rect", None)
    if read_rect is None:
        return None
    try:
        box = read_rect(window)
    except Exception:
        return None
    if box is None:
        return None
    _x, _y, w, h = box
    if w <= 0 or h <= 0:
        return None
    return box


#: how many of a parent's children the VS-67 strip scan reads (2026-11-30
#: live dump: Qt lists the strip at index 1 behind the layered pane, Gecko
#: at index 0 of the tool bar — four is the honest ceiling, and it is paid
#: at most once per parent per walk).
_STRIP_SCAN = 4
#: the child-count ceiling for a tab stack (VS-67): a page count beyond
#: this is not a tab page — a 500-row list would pay the strip probe for
#: nothing on every pop.
_MAX_TAB_PAGES = 64


def _page_row(be, node, walked: bool, reason: str,
              named_by=None) -> dict:
    """One `pages` trace row of VS-67: one per page-tab widget, the
    `frames` row pattern at page level — name, states, walked, reason.
    `named_by` supplies the NAME while the states are read from `node`:
    the live Qt page fillers have an empty name and the strip's i-th tab
    names the i-th page, so a page row is named by its tab — the
    positional pairing is exactly what the gate asserts, and naming the
    row by it is what makes the capture readable. Both reads are guarded:
    a trace never breaks a walk, and the rows for PRUNED pages are read
    at decision time, so the capture can name what was hidden even when a
    capped walk never pops that container again."""
    try:
        name = (be.name(node if named_by is None else named_by)
                or "").strip()[:48]
    except Exception:
        name = ""
    return {"name": name, "states": sorted(_states(be, node)),
            "walked": walked, "reason": reason}


def _page_tabs(be, tab_list) -> list:
    """The role-filtered page tabs of a strip, in child order: a Qt strip
    also carries scroll buttons — they are not tabs and never join the
    count. Guarded throughout: a child that cannot be read is not a tab."""
    try:
        kids = be.child_count(tab_list)
    except Exception:
        kids = 0
    tabs = []
    for i in range(kids):
        try:
            kid = be.child(tab_list, i)
            if be.role(kid) == PAGE_TAB_ROLE:
                tabs.append(kid)
        except Exception:
            continue
    return tabs


def _parent_strip(be, parent, cache: dict):
    """The page tab list among a node's first children, as
    `(child-index, node)`, or None — cached per parent (the key holds the
    parent, so a collected node cannot have its id reused) so each parent
    pays one child count plus at most `_STRIP_SCAN` role reads ONCE per
    walk call, however many of its children pop."""
    key = (id(parent), parent)
    if key in cache:                      # cached answer, None included
        return cache[key]
    found = None
    try:
        kids = be.child_count(parent)
    except Exception:
        kids = 0
    for i in range(min(kids, _STRIP_SCAN)):
        try:
            kid = be.child(parent, i)
            if be.role(kid) == PAGE_TAB_LIST_ROLE:
                found = (i, kid)
                break
        except Exception:
            continue
    cache[key] = found
    return found


def _tab_axis(be, tab_list, container, tabs: list,
              pages: list | None) -> tuple[str, frozenset[int] | None]:
    """The VS-67 tab-structure gate, self-served by the stacked container
    at its own pop: which of a tabbed window's pages the speaker is
    looking at. Qt tab pages are plain containers, so the VS-47 states
    gate never touches them and the VS-66 box gate cannot either —
    QStackedLayout keeps hidden pages laid out inside the window's box
    (measured 2026-11-30, a8_dolphin_tabs: every hidden-tab cell reads
    ['active','showing','visible'] at an in-window rect). The structure is
    the only truth: this node has exactly as many children as the strip
    has (role-filtered) page tabs — child i IS tab i's content, the
    positional pairing the live 2026-11-30 full-path probe confirmed —
    and the strip's Selection interface names the active tab.
    Returns `(why, skip)`: "judged" with the page indices to skip
    (everything but the selected one), or "no-selection" with None — no
    accessor, no Selection interface, 0 or 2+ selected children, or a
    reported child that is not one of the tabs: the active tab stays
    unknown, so no page may be pruned. An axis-off verdict appends ONE
    row naming the tab strip (live: the strip answers the ACTIVE tab's
    name); a judged walk appends one row per page, reason
    "selected-tab"/"off-tab", named by its tab. `pages` None (an
    untraced walk) appends nothing and pays no row reads; the decision
    itself never depends on the trace."""
    n_tabs = len(tabs)
    read_sel = getattr(be, "selected_child_index", None)
    pos = read_sel(tab_list) if read_sel is not None else None
    if pos is None or not 0 <= pos < n_tabs:
        if pages is not None:
            pages.append(_page_row(be, tab_list, False, "no-selection"))
        return "no-selection", None
    if pages is not None:
        for j, tab in enumerate(tabs):
            try:
                page = be.child(container, j)
            except Exception:
                continue              # the child vanished mid-walk
            pages.append(_page_row(be, page, j == pos,
                                   "selected-tab" if j == pos
                                   else "off-tab", named_by=tab))
    return ("judged",
            frozenset(j for j in range(n_tabs) if j != pos))


@dataclass(slots=True)
class _GateCount:
    """What the visibility gate did during one walk: the counters the debug
    capture shows and which signal produced the judgements. Three axes:
    VS-47 (document/menu states), VS-66 (geometry against the window's own
    box) and VS-67 (tab structure) — separate counters, never one node
    counted by both. Counters exist so a capture can tell "nothing was
    hidden" from "we could not tell" — a silent gate is not a working
    gate."""
    docs_hidden: int = 0
    docs_unjudged: int = 0
    menus_closed: int = 0
    out_of_view: int = 0        # VS-66: nodes culled as fully off the box
    rects_unjudged: int = 0     # VS-66: node rects that did not answer
    unplaced: int = 0           # VS-86: rects answering a negative extent
    boxes_unjudged: int = 0     # VS-66: windows with no usable own box
    off_tabs: int = 0           # VS-67: hidden-tab pages pruned
    tabs_unjudged: int = 0      # VS-67: tab strips the axis could not judge
    by_states: int = 0
    by_rect: int = 0

    def judge(self, signal: str, hidden: bool, document: bool) -> None:
        """One judgement made: who made it, and which counter it belongs to."""
        if signal == "states":
            self.by_states += 1
        elif signal == "rect":
            self.by_rect += 1
        if hidden:
            if document:
                self.docs_hidden += 1
            else:
                self.menus_closed += 1
        elif document and not signal:
            self.docs_unjudged += 1

    def prune(self) -> dict:
        return {"docs_hidden": self.docs_hidden,
                "docs_unjudged": self.docs_unjudged,
                "menus_closed": self.menus_closed,
                "out_of_view": self.out_of_view,
                "rects_unjudged": self.rects_unjudged,
                "unplaced": self.unplaced,
                "boxes_unjudged": self.boxes_unjudged,
                "off_tabs": self.off_tabs,
                "tabs_unjudged": self.tabs_unjudged}

    def signal(self) -> str:
        """Which signal judged THIS walk; "unavailable" when nothing did —
        either nothing needed judging (every prune counter is 0) or nothing
        could (the counts say which)."""
        if self.by_states and self.by_rect:
            return "states+rect"
        if self.by_states:
            return "states"
        if self.by_rect:
            return "rect"
        return "unavailable"


# ---------------------------------------------------------------------------
# the hub

# ---------------------------------------------------------------------------
# the AT-SPI child process (crash isolation)

#: how long one request may keep the daemon waiting for the child
HELPER_TIMEOUT_S = 10.0
#: the restart is named in an error at most this often (no journal storm)
HELPER_RESTART_REPORT_S = 30.0
#: the raised line when a restart actually happened (and helped)
HELPER_RESTARTED = "atspi: accessibility helper restarted"
HELPER_UNAVAILABLE = "atspi: accessibility helper still unavailable"


def helper_argv(config_path: Path | None = None) -> list[str]:
    """How the child is started: this interpreter, so it inherits the venv and
    the system-site-packages where pyatspi lives."""
    argv = [sys.executable, "-m", "voicectl.atspi_host"]
    if config_path is not None:
        argv += ["--config", str(config_path)]
    return argv


def _exit_detail(rc: int | None) -> str:
    """How the child ended, in the words that go on stderr and into a trace."""
    if rc is None:
        return "the AT-SPI helper stopped answering"
    if rc < 0:
        return f"the AT-SPI helper died on signal {-rc}"
    return f"the AT-SPI helper exited with code {rc}"


class HelperDown(Exception):
    """The AT-SPI child died or stopped answering — the hub restarts it once."""


class _HelperChannel:
    """One `python -m voicectl.atspi_host` child: JSON lines in, JSON lines out.

    A reader thread owns the child's stdout so a request can time out without
    stranding the pipe: the caller waits on a queue instead, and a helper stuck
    in a native call simply never puts the answer there. Each response carries
    the request id it belongs to, so a late answer to a request whose helper was
    killed is skipped rather than filed against the next caller."""

    def __init__(self, popen=subprocess.Popen, timeout_s: float = HELPER_TIMEOUT_S,
                 argv: Sequence[str] | None = None) -> None:
        self._popen = popen
        self._timeout_s = timeout_s
        self._argv = list(argv) if argv is not None else helper_argv()
        self._proc = None
        self._answers: queue.Queue | None = None
        self._seq = 0

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        """Spawn the child. Its stderr is inherited, so a native crash or one of
        the helper's own lines lands in the daemon's journal, not in the
        protocol."""
        self._answers = queue.Queue()
        try:
            self._proc = self._popen(list(self._argv), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True,
                                     bufsize=1)
        except OSError as e:
            raise HelperDown(f"could not start the AT-SPI helper "
                             f"({e.__class__.__name__}: {e})") from e
        threading.Thread(target=self._pump, name="atspi-helper-reader",
                         daemon=True).start()

    def stop(self) -> None:
        """End the child (the helper is killable: it holds nothing the next
        utterance needs — the a11y tree is rebuilt per walk)."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _pump(self) -> None:
        """Reader thread: decode lines into the queue, and mark the end of the
        stream so a blocked request learns the child is gone."""
        answers = self._answers
        try:
            for line in self._proc.stdout:
                try:
                    answers.put(json.loads(line))
                except ValueError:
                    answers.put({"id": None, "ok": False,
                                 "error": f"unparseable helper reply: {line[:80]}"})
        except Exception:
            pass
        answers.put(None)                      # EOF / closed pipe

    # -- one round trip ----------------------------------------------------
    def request(self, op: str, **fields) -> dict:
        if self._proc is None:
            self.start()
        elif self._proc.poll() is not None:
            # Spotted before the write: same story as losing it mid-request, so
            # it is reported the same way and the caller restarts once.
            raise HelperDown(_exit_detail(self._proc.poll()))
        self._seq += 1
        sid = self._seq
        try:
            self._proc.stdin.write(json.dumps({"id": sid, "op": op,
                                               **fields}) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise HelperDown(f"the AT-SPI helper closed its input "
                             f"({e.__class__.__name__})") from e
        deadline = time.monotonic() + self._timeout_s
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise HelperDown(f"{_exit_detail(self._proc.poll())} "
                                 f"before answering {op!r} within "
                                 f"{self._timeout_s:g} s")
            try:
                answer = self._answers.get(timeout=left)
            except queue.Empty:
                raise HelperDown(f"{_exit_detail(self._proc.poll())} "
                                 f"before answering {op!r} within "
                                 f"{self._timeout_s:g} s") from None
            if answer is None:
                raise HelperDown(_exit_detail(self._proc.poll()))
            if answer.get("id") == sid:
                return answer
            # An answer to an earlier request: this child outlived that caller's
            # patience, or a restart left it queued. Skip it, never misfile it.


class AtspiHub:
    """One AT-SPI connection, walked per utterance. Stateless between calls
    on purpose: no cache to stale out when a window closes, no thread, so
    startup can hand it to executors and never tear it down.

    `backend` is the injected-seam parameter (a fake node-tree backend in
    tests), and it decides where the client library runs: with a backend the
    hub walks IN THIS process, with None it becomes the client of a child
    process (`voicectl/atspi_host.py`) that owns pyatspi/gi and therefore
    absorbs native crashes — libatspi aborts this box (see `_request`). Either
    way the public API is the same, and merely constructing the hub imports
    nothing. `sleeper` and `runner` are the headless seams for the Chromium
    wake wait and the enablement write; `popen` is the seam for the child."""

    def __init__(self, backend=None, *, config_path: Path | None = None,
                 runner=subprocess.run, sleeper=time.sleep,
                 cap: int = WALK_CAP, budget_s: float = WALK_BUDGET_S,
                 popen=subprocess.Popen,
                 helper_timeout_s: float = HELPER_TIMEOUT_S,
                 title_refresher=None) -> None:
        self._backend = backend
        self._tried = backend is not None
        #: None backend -> the library lives in the helper child, not here
        self._remote = backend is None
        self._config_path = config_path
        self._client_reason = ""
        self._runner = runner
        self._sleeper = sleeper
        self._cap = cap
        self._budget_s = budget_s
        self._popen = popen
        self._helper_timeout_s = helper_timeout_s
        self._helper: _HelperChannel | None = None
        self._helper_restarts = 0
        self._helper_failure = ""
        self._helper_no_client = ""
        self._helper_reported = 0.0
        #: asks KWin to re-push the active window's title (kwinscript); None in
        #: the AT-SPI child, which has no business poking KWin
        self._title_refresher = title_refresher
        self._title_refreshed_at = 0.0
        try:
            self._config = atspi_config(config_path)
        except ValueError as e:
            # A bad [atspi] table is a startup error for the daemon (it
            # prints and exits 2); a hub built without that check — or a
            # table that broke since — must still answer honestly.
            _log(f"config ignored ({e}) — using defaults")
            self._config = AtspiConfig()

    # -- readiness ---------------------------------------------------------
    def backend(self) -> object | None:
        """The live client, built once on demand; None when this interpreter
        has no AT-SPI client at all (`reason` says so).

        In the isolated mode the client library lives in the child, so this
        returns the channel that talks to it: truthy while the child serves,
        None when it cannot."""
        if self._remote:
            self._remote_status()
            return None if self._helper_no_client else self._helper
        if not self._tried:
            self._tried = True
            self._backend = make_backend()
            if self._backend is None:
                self._client_reason = (f"no AT-SPI client importable — "
                                       f"{_PACKAGES}")
        return self._backend

    @property
    def reason(self) -> str:
        """Why the hub cannot activate anything ("" when it can)."""
        if not self._config.enabled:
            return DISABLED_REASON
        if self._remote:
            return self._remote_status()
        if self.backend() is None:
            return self._client_reason or NO_CLIENT_REASON
        return ""

    def ensure_enabled(self) -> None:
        """Write org.a11y.Status IsEnabled=true (tests/bench/ATSPI-PROBE.md
        ruling 1: this box's at-spi2 2.58.9 leaves it false on KDE, and a
        false gate means every app's tree is empty). Idempotent, once at
        startup, and failure is ONE visible line — a missing bus or busctl
        must not stop the daemon, which still has dictation and every key
        command. In the isolated mode the child writes it, which is also
        where startup starts the child."""
        if not self._config.enabled:
            _log("atspi disabled in config — IsEnabled not written")
            return
        if self._remote:
            self._request("ensure_enabled")
            return
        enable_accessibility(self._runner)

    # -- the AT-SPI child (crash isolation) ---------------------------------
    def _request(self, op: str, **fields) -> dict | None:
        """One round trip to the child, with ONE restart when it died or
        stopped answering; None when the request cannot be completed, and
        `self._helper_failure` says why.

        The child is disposable on purpose: libatspi 2.58.9 double-frees on the
        owner's box (SIGABRT inside `_atspi_dbus_handle_event` while a walk read
        a role name — host core dump 2026-11-28), and a native abort is not
        catchable from Python, so the only way to survive it is for the library
        to live in a process the daemon may lose. Restarting costs one walk (the
        tree is rebuilt per utterance anyway, and the enablement gate is a
        persistent bus property), and the rate is bounded by the request timeout
        itself: a dead child is discovered by a kill plus a fresh spawn, not by
        a loop. `self._helper_restarts` counts them for the debug capture."""
        argv = helper_argv(self._config_path)
        for attempt in (1, 2):
            if self._helper is None:
                self._helper = _HelperChannel(popen=self._popen,
                                              timeout_s=self._helper_timeout_s,
                                              argv=argv)
            try:
                answer = self._helper.request(op, **fields)
            except HelperDown as e:
                self._helper_failure = str(e)
                _log(f"{e}" + ("" if attempt == 2 else " — restarting it"))
                self._helper.stop()
                self._helper = None
                if attempt == 1:
                    self._helper_restarts += 1
                    continue
                return None
            self._helper_failure = ""
            return answer
        return None

    def _remote_status(self) -> str:
        """Start the child if needed and ask whether it can serve: startup
        readiness and every utterance's `reason` check land here. A child that
        already reported "no AT-SPI client in me" is not spawned again — that
        answer does not change by asking twice."""
        if self._helper_no_client:
            return self._helper_no_client
        answer = self._request("ping")
        if answer is None:
            return self._helper_failure or "accessibility helper unavailable"
        if not answer.get("ok"):
            return answer.get("error") or "accessibility helper refused"
        if answer.get("backend") is None:
            self._helper_no_client = (answer.get("reason")
                                      or NO_CLIENT_REASON)
            return self._helper_no_client
        return ""

    def _helper_error(self) -> str:
        """The error line for a helper that could not be brought back: the
        restart is named at most once per HELPER_RESTART_REPORT_S so a library
        that crashes every utterance cannot storm the journal, while every
        speaker still gets an honest refusal."""
        now = time.monotonic()
        if now - self._helper_reported >= HELPER_RESTART_REPORT_S:
            self._helper_reported = now
            return HELPER_RESTARTED
        return HELPER_UNAVAILABLE

    def _remote_interactive(self, app_name: str | None,
                            trace: dict | None,
                            active_title: str | None = None,
                            with_rect: bool = False,
                            frames: list | None = None) -> list[UINode]:
        """The walk, done in the child: the answer is probe-schema dicts plus a
        node id, and the live handles stay on that side of the pipe. With
        `with_rect` the request asks for the component rects too (VS-8: the
        hint overlay places its chips from them; one extra round-trip per row
        is spent only on request).

        The title rule is decided there, because the child is the one who can
        see the frame names — so a stale KWin caption comes back as
        `title: no-match` rows. That is the client's cue: re-read the title
        once per TITLE_REFRESH_S (the child has no business poking KWin) and,
        when the fresh title names a window the child listed, ask for the walk
        again with it. One extra round trip after a page rename, never per
        utterance."""
        def walk(title: str) -> dict | None:
            fields = {"app": app_name, "cap": self._cap,
                      "budget": self._budget_s,
                      "trace": trace is not None, "active_title": title}
            if with_rect:
                fields["with_rect"] = True
            return self._request("interactive", **fields)

        answer = walk(active_title or "")
        if answer is None:
            if trace is not None:
                trace["helper_error"] = self._helper_failure
            return self._trace_restarts(trace, [])
        if not answer.get("ok"):
            self._helper_failure = answer.get("error") or "helper refused"
            if trace is not None:
                trace["helper_error"] = self._helper_failure
            return self._trace_restarts(trace, [])
        retried = ""
        rows = answer.get("frames") or []
        if active_title and rows and all(
                row.get("title") == "no-match" for row in rows):
            fresh = self._refreshed_title([row.get("name", "") for row in rows])
            if fresh:
                again = walk(fresh)
                if again is not None and again.get("ok"):
                    answer, retried = again, fresh
        if frames is not None:
            # The per-window rows the child walked, into the caller's list:
            # the walked frame's box is what the VS-8 hint translation needs
            # to know whether the toolkit's rect origin can be trusted.
            frames.extend(answer.get("frames") or [])
        out = [UINode(name=d.get("name", ""), role=d.get("role", ""),
                      actions=tuple(d.get("actions") or ()),
                      path=d.get("path", ""), node=d.get("id"),
                      app=d.get("app", ""), frame=d.get("frame", ""),
                      states=tuple(d.get("states") or ()),
                      rect=tuple(d["rect"]) if d.get("rect") else None)
               for d in answer.get("nodes") or []]
        if trace is not None:
            trace.update(answer.get("trace") or {})
            if retried:
                trace["title_refreshed"] = True
        return self._trace_restarts(trace, out)

    def _trace_restarts(self, trace: dict | None,
                        out: list[UINode]) -> list[UINode]:
        if trace is not None:
            trace["helper_restarts"] = self._helper_restarts
        return out

    def _remote_activate(self, node: UINode, verb: str | None,
                         tab_qualified: bool,
                         bypass_name_guard: bool = False) -> str:
        if node.node is None:
            raise RuntimeError(f"{node.name!r} is not a live tree node")
        answer = self._request("activate", node=node.node, verb=verb,
                               tab_qualified=tab_qualified,
                               bypass_name_guard=bypass_name_guard)
        if answer is None:
            raise RuntimeError(self._helper_error())
        error = answer.get("error") or ""
        if error:
            if error.startswith("DestructiveActionError:"):
                raise DestructiveActionError(error.split(":", 1)[1],
                                             answer.get("detail", ""))
            raise RuntimeError(answer.get("detail") or f"atspi: {error}")
        return answer.get("action") or ""

    def _remote_focus(self, node: UINode) -> bool:
        if node.node is None:
            return False
        answer = self._request("focus", node=node.node)
        return bool(answer and answer.get("ok") and answer.get("focused"))

    def _remote_selection_count(self, node: UINode) -> int | None:
        if node.node is None:
            return None
        answer = self._request("selection-count", node=node.node)
        if not answer or not answer.get("ok"):
            return None
        return answer.get("count")

    def _remote_node_state(self, node: UINode) -> tuple[str, str] | None:
        if node.node is None:
            return None
        answer = self._request("node-state", node=node.node)
        if not answer or not answer.get("ok"):
            return None
        name, role = answer.get("name"), answer.get("role")
        if name is None or role is None:
            return None
        return str(name), str(role)

    # -- the active window (VS-43) -----------------------------------------
    def _title_gate_ok(self) -> bool:
        """May the active-window title be re-read now? One refresh per
        TITLE_REFRESH_S: asking KWin means loading a script, which is right
        after a mismatch and wrong per utterance."""
        now = time.monotonic()
        if self._title_refresher is None or now - self._title_refreshed_at < TITLE_REFRESH_S:
            return False
        self._title_refreshed_at = now
        return True

    def _refreshed_title(self, names) -> str:
        """The active window's title, re-read from KWin once if the gate allows;
        "" when that is not possible or the fresh title names none of `names`
        (this app's window titles, already read)."""
        if not self._title_gate_ok():
            return ""
        try:
            fresh = (self._title_refresher() or "").strip()
        except Exception as e:
            _log(f"could not re-read the active window title "
                 f"({e.__class__.__name__}: {e}) — keeping the cached one")
            return ""
        want = normalize(fresh)
        if not want or not any(_title_matches(name, want) for name in names):
            return ""              # KWin says another window is active after all
        return fresh

    def _window_names(self, be, app) -> list[tuple[str, frozenset]]:
        """(title, states) for each of this app node's windows — a couple of
        reads, the cheapest way to know what the frames are called before
        deciding which one may be walked."""
        out: list[tuple[str, frozenset]] = []
        try:
            count = be.child_count(app)
        except Exception:
            return out
        for i in range(count):
            try:
                window = be.child(app, i)
                out.append(((be.name(window) or "").strip()[:48],
                            _states(be, window)))
            except Exception:
                continue
        return out

    def _active_title(self, be, app, title: str | None) -> str:
        """The title to match against this app's frame names.

        KWin pushes the active window's title when focus MOVES; Gecko renames
        its frame on every page load. So a cached title that names none of this
        app's windows is expected, not a contradiction — ask KWin once, and use
        the answer only when it really names one of these windows. Anything
        else returns the cached title and lets the walk fall back the way the
        capture can explain (no exclusivity, `title: no-match`)."""
        want = normalize(title or "")
        if not want:
            return ""
        names = self._window_names(be, app)
        if any(states & ACTIVE_STATES for _name, states in names):
            return title           # the toolkit marks focus itself; states win
        if any(_title_matches(name, want) for name, _states in names):
            return title
        return self._refreshed_title([name for name, _ in names]) or title

    def _picked_frame(self, be, app, want: str) -> int | None:
        """The CHILD INDEX of the frame this walk WILL walk: the window the
        toolkit marks ACTIVE/FOCUSED, else the frame KWin names (empty
        `want` → no name axis), else None — an honest "I don't know", which
        keeps the VS-69 visible-box gate off rather than pointed at a guess.
        Same precedence the walk uses: states win, then the name, then child
        order; same candidate set: every child of the app node, with no role
        read spent — the walk itself never filters windows by role, and a
        probe budget it holds must stay true here. Index, not handle: two
        `be.child` reads of one window need not return the same object."""
        order: list[tuple[bool, int]] = []
        try:
            count = be.child_count(app)
        except Exception:
            return None
        for i in range(count):
            try:
                order.append((not bool(_states(be, be.child(app, i))
                                       & ACTIVE_STATES), i))
            except Exception:
                continue
        if not order:
            return None
        order.sort()
        if not order[0][0]:
            return order[0][1]
        if want:
            for _active, i in order:
                try:
                    name = (be.name(be.child(app, i)) or "").strip()
                except Exception:
                    continue
                if _title_matches(name, want):
                    return i
        return None

    # -- the tree ----------------------------------------------------------
    def interactive(self, app_name: str | None,
                    trace: dict | None = None,
                    active_title: str | None = None,
                    frames: list | None = None,
                    with_rect: bool = False) -> list[UINode]:
        """Every actionable element of the focused app — of the focused
        WINDOW, as far as the toolkit says which one that is.

        `frames`, when given, is filled with the per-window rows described on
        `_collect` — free to build, and the AT-SPI child always asks for them,
        because a `no-match` title row is the client's cue to re-read the
        window title (below) even in a run with the debug capture off.

        `with_rect` fills every returned UINode's `rect` through the
        backend's `rect()` accessor — one extra component read per element,
        so only the hint overlay (VS-8) asks. Both modes answer alike: the
        child sends the rects on the wire, the in-process walk reads the
        same accessor here; a node whose read fails stays None.

        `active_title` is the title KWin says the ACTIVE window has
        (identity.title()); when the toolkit exposes no focus state, the frames
        whose names match it are the only ones walked — Gecko frames expose no
        states at all, and without this a click could fire in a window the
        speaker was not looking at (VS-43). A stale title is refreshed once
        before the walk falls back to today's walk-all, and the `frames` rows
        say which of the three happened.

        `app_name` is the lower-cased identity from focused_window_class();
        it is matched against the AT-SPI application names case-insensitively
        in both directions of containment, because the bus names are the
        toolkit's own ("konsole", "Dolphin", "Firefox") and the identity may
        be the reverse-DNS form (org.kde.konsole -> konsole).

        One program shows up as SEVERAL application nodes (the probe's host
        run carried three konsole and six dolphin rows), so "the app" is not
        enough — a name that exists in a background window would otherwise be
        clicked there. The state set decides: the matching nodes whose app or
        frame carries `active`/`focused` are the ONLY ones walked, and their
        elements are what `click <name>` can see. When no toolkit on this bus
        exposes a state (measured by `--dump-nodes`, which records states for
        exactly this question), the walk falls back to every same-named node
        under ONE shared cap and budget — it still never picks a window
        silently. The rule holds INSIDE a node too: its children are that
        program's frames, and when any of them exposes the state only the
        marked frames are walked, so a background window of the same program
        is never clickable either.

        Several frames, no state anywhere and a caption naming none of them:
        the walk refuses (VS-85, owner ruling 2026-12-13). Pooling every
        frame of a multi-window app is what put 88 chips on two folders
        nobody was looking at — an empty pool with a named reason beats a
        wrong one.

        Within a window the walk follows the toolkit's own child order, which
        is the order a sighted user scans: a browser's tab strip and nav bar
        come before the page. The first on-screen document the walk itself
        pops raises that walk's allowance to `_CAP_DOCUMENT` nodes inside
        `_BUDGET_DOCUMENT`, because that is the only way the chrome in front
        of a 3000-node page and the top of the page can both be in the pool.
        A walk that never reaches a document keeps `WALK_CAP`/`budget_s`, and
        so does a walk that only reaches a document the visibility gate
        prunes: a hidden tab buys no room for content nobody can see.
        Deciding mid-walk is what makes the decision agree with the tree:
        the separate pre-scan this replaces looked at a bounded slice of the
        frame's children, and on Gecko the `document web` sits below that
        slice, so the big allowance never engaged (VS-45). `truncated` in the
        trace says honestly when either limit stopped the walk with nodes
        left unvisited.

        An application node with no children is a ghost — the bus keeps
        entries for apps that registered and never built a tree — and
        contributes nothing. A tree that is thin but present gets the
        Chromium poke (attributes() on each frame, one wait, one re-walk).

        `trace` is the opt-in debug capture (daemon.py, VS-24 observability
        ruling 2026-11-28): a plain dict this call FILLS, so the owner can
        reconstruct the window choice from the capture alone —

            {"identity": app_name,
             "candidates": [{"name","windows","states","picked","reason"}],
             "bus_apps": [{"name","children"} for every bus app] ONLY when
                      candidates is empty (VS-49: absent vs unmatched), plus
                      "bus_apps_total" only when the cap cut the list,
             "frames": [{"name","states","walked","picked","reason","title",
                         "document",
                         "box","out_of_view"} per window],
             "docs": [{"role","uri","name"} per document node, first
                      `_TRACE_DOCS` only — the page each walked window shows
                      (VS-44); a document whose attributes do not answer gets
                      uri ""],
             "pages": [{"name","states","walked","reason"} per page-tab
                      widget of a multi-tab strip this walk judged (VS-67):
                      one row per page, reason "selected-tab" (the page
                      walked) / "off-tab" (a page pruned because its tab
                      is hidden), NAMEED by the page's paired tab — the
                      live Qt page fillers answer no name; or, the
                      axis-off legs, one row naming the strip:
                      "no-selection" (its Selection did not answer one
                      of the tabs) / "no-container" (no child answered
                      its tab count — see `_tab_axis`); empty for a walk
                      that saw no multi-tab strip,
             "prune": {"docs_hidden","docs_unjudged","menus_closed",
                       "out_of_view","rects_unjudged","unplaced",
                       "boxes_unjudged",
                       "off_tabs","tabs_unjudged"},
             "gate": "states" | "rect" | "states+rect" | "unavailable",
             "states_api": "pyatspi" | "pyatspi.state" | "Atspi.StateType"
                           | "unknown",
             "picked_frame": "title|active,showing", "walked": n,
             "nodes": [dump_line(...) per node], "truncated": bool,
             "role_read_errors": n ONLY when some popped node's role read
                      raised, "ms": int}

        with reason "only" (one name-matched app), "active-state" (this node
        is the active one), "no-states-fallback" (nothing on the bus said
        which window is active) or
        "background" (another candidate was active). `frames` repeats that at
        window level, where "background" means the frame was never read, and
        adds the axes the walk decided on: `title` ("matched" / "no-match"
        / "no-title" against the KWin caption, VS-43); `document` — True
        when the walk reached an on-screen document inside that frame, False
        when it walked the frame and did not, and None for a background frame
        it never walked (VS-45: the answer comes from the walk itself, so it
        cannot disagree with the tree); and `box` — the window's own
        component rect the VS-66 box gate judged its pooled clickables
        against, read
        once for a walked window and `null` when it never got one (the
        `boxes_unjudged` prune counter then says so). `out_of_view` on the
        row counts the nodes that gate culled under this window, present
        only where the axis actually ran. `role_read_errors`, present only when
        nonzero, counts popped nodes whose role read raised — a failing
        accessor surfaces as a count in the capture, never as a silent skip.
        `states_api` is present only when the client can say where its state
        constants came from; "unknown" means no namespace had them, which is
        exactly why a `frames` row then reads `no-states-fallback` (a lone
        window) or `no-window-match` (several, none identifiable).
        Filling it costs the extra state reads it needs; with None nothing is
        read, built or logged and the returned list is identical. Nothing here
        logs — `voicectl/atspi.py` stays pure data so the daemon owns the
        writing.
        """
        if self._remote:
            return self._remote_interactive(app_name, trace, active_title,
                                            with_rect, frames)
        t0 = time.monotonic()
        be = self.backend()
        if be is None:
            return []
        try:
            desktop = be.desktop()
            count = be.child_count(desktop)
        except Exception as e:
            _log(f"desktop unreadable ({e.__class__.__name__}: {e})")
            return []
        wanted = _app_keys(app_name)
        candidates: list[tuple[int, str, object]] = []
        cand_states: list[list[str]] = []      # trace-only, index-parallel
        cand_windows: list[int] = []
        bus_seen: list[tuple[str, int]] = []   # trace-only: every bus app,
        # so an empty candidate list can say what the bus held instead (VS-49)
        for i in range(count):
            try:
                app = be.child(desktop, i)
                bus_name = be.name(app) or ""
                windows = be.child_count(app)
                if trace is not None:
                    bus_seen.append((bus_name, windows))
                if not _app_matches(wanted, bus_name):
                    continue
                if windows == 0:                    # ghost app: nothing to do
                    continue
                candidates.append((_rank(be, app), bus_name, app))
                if trace is not None:
                    # The states the ranking actually saw: the app node's own
                    # plus its windows' (Qt puts ACTIVE on the window, not on
                    # the app), so a captured "active-state" reason is always
                    # backed by a visible `active` in this list.
                    mine = set(_states(be, app))
                    try:
                        for w in range(windows):
                            mine |= _states(be, be.child(app, w))
                    except Exception:
                        pass
                    cand_states.append(sorted(mine))
                    cand_windows.append(windows)
            except Exception as e:
                _log(f"app {i} unreadable ({e.__class__.__name__}: {e})")
                continue
        best = max((score for score, _, _ in candidates), default=0)
        # Ranking is per-utterance, never cached: focus moves between words.
        chosen = [app for score, _, app in candidates if score == best]

        deadline = time.monotonic() + self._budget_s
        cap = self._cap
        out: list[UINode] = []
        walked_total = 0
        truncated = False
        role_errors = 0
        settle_walks = 0
        picked_frame = ""
        frame_rows = frames if frames is not None else []   # one per window
        doc_rows: list[dict] = []     # VS-44 page identity, traced walks only
        page_rows: list[dict] = []    # VS-67 page-tab rows, traced walks only
        gate = _GateCount()     # VS-47 + VS-66 + VS-67 counters for this walk
        for app in chosen:
            # Which window the speaker means. `_collect` sizes its own walk
            # (the first on-screen document it pops raises the allowance
            # there), so all the loop decides is the title to match: the
            # cached KWin one, refreshed once when it matches none of this
            # app's frame names — Gecko renames its frame on every page load
            # while KWin pushes on activation, so a stale caption is normal,
            # not a contradiction.
            title = self._active_title(be, app, active_title)
            try:
                # VS-86: a settle re-walk REPLACES this app's tally, it
                # never doubles it — snapshot where this app's counting
                # begins and restore it before each poll (the returned
                # nodes come from the last pass, so the counters must too).
                mark = {f.name: getattr(gate, f.name)
                        for f in fields(gate)}
                nodes, walked, cut, frame, errs = self._collect(
                    be, app, cap, deadline, states=trace is not None,
                    frames=frame_rows, active_title=title,
                    docs=doc_rows if trace is not None else None,
                    pages=page_rows if trace is not None else None,
                    gate=gate)
                role_errors += errs
                picked_frame = picked_frame or frame
                if walked <= THIN_TREE_NODES:
                    # Chromium/Electron: the tree exists but is empty until
                    # poked (tests/bench/results/atspi.md:30-33). Once, never twice.
                    # The re-walk gets a FRESH budget: the wait is already
                    # ~1 s, and a poke whose re-walk is starved by the
                    # deadline it did not spend would be a poke for nothing.
                    # Bound per utterance: one walk + one wait + one walk.
                    self._poke(be, app)
                    self._sleeper(WAKE_POKE_S)
                    # the tree that answers is the one worth naming (VS-44)
                    doc_rows.clear()
                    page_rows.clear()
                    nodes2, _, cut2, frame2, errs2 = self._collect(
                        be, app, cap, time.monotonic() + self._budget_s,
                        states=trace is not None, active_title=title,
                        docs=doc_rows if trace is not None else None,
                        pages=page_rows if trace is not None else None,
                        gate=gate)
                    role_errors += errs2
                    nodes, cut = nodes2, cut or cut2
                    picked_frame = picked_frame or frame2
                # VS-86 (owner ruling 2026-12-13): the count of elements
                # answering the layout placeholder MOVES while the page
                # lays out and STOPS moving when it is done — it does not
                # have to reach zero (parked dropdowns answer the
                # placeholder until opened, and hold the count steady).
                # So re-walk on the poll clock while the count moves, and
                # stop at the first poll that sees no change. The capture
                # pairs settle_walks with prune.unplaced: a settling page
                # ends at 0 under a nonzero settle_walks; a steady count
                # above 0 is confirmed, not waited away.
                settle = 0
                un = gate.unplaced
                while un and settle < SETTLE_WALKS:
                    self._sleeper(SETTLE_WAIT_S)
                    settle += 1
                    for fname, fval in mark.items():
                        setattr(gate, fname, fval)
                    doc_rows.clear()
                    page_rows.clear()
                    nodes, walked, cut, frame, errs = self._collect(
                        be, app, cap, time.monotonic() + self._budget_s,
                        states=trace is not None, active_title=title,
                        docs=doc_rows if trace is not None else None,
                        pages=page_rows if trace is not None else None,
                        gate=gate)
                    role_errors += errs
                    if gate.unplaced == un:
                        break           # count held: the wait's own done
                    un = gate.unplaced
                settle_walks += settle
                out += nodes
                walked_total += walked
                truncated = truncated or cut
                cap = max(0, cap - walked)
            except Exception as e:
                _log(f"app unreadable ({e.__class__.__name__}: {e})")
                continue
            if len(chosen) > 1 and (cap == 0 or time.monotonic() >= deadline):
                # Only honest with more than one window to walk: with one
                # window there is nothing left, whatever the counter says.
                truncated = True          # more same-named windows left
                break
        if trace is not None:
            walked_apps = {id(app) for app in chosen}
            resolve_api = getattr(be, "state_constants", None)
            if resolve_api is not None:
                resolve_api()         # once, so the trace can name the source
            api = getattr(be, "states_api", "")
            if api:
                # "unknown" here means the client library did not expose the
                # state constants at all: the capture then explains why the
                # frame rows read no-states-fallback or no-window-match.
                trace["states_api"] = api
            trace["identity"] = app_name
            trace["candidates"] = [
                {"name": name, "windows": cand_windows[k],
                 "states": cand_states[k], "picked": id(app) in walked_apps,
                 "reason": _pick_reason(len(candidates), best, score)}
                for k, (score, name, app) in enumerate(candidates)]
            if not candidates:
                # The indistinguishable failure ends here: with no match the
                # capture names every app the bus reported ("absent" vs
                # "present-but-unmatched", VS-49). Past the cap, the total.
                trace["bus_apps"] = [
                    {"name": n, "children": c}
                    for n, c in bus_seen[:_BUS_APPS_CAP]]
                if len(bus_seen) > _BUS_APPS_CAP:
                    trace["bus_apps_total"] = len(bus_seen)
            trace["picked_frame"] = picked_frame
            trace["frames"] = frame_rows
            trace["docs"] = doc_rows
            trace["pages"] = page_rows
            trace["prune"] = gate.prune()
            trace["gate"] = gate.signal()
            trace["walked"] = walked_total
            trace["nodes"] = [dump_line(n) for n in out]
            trace["truncated"] = truncated
            if role_errors:
                # A role read that raised skipped a node; the capture says
                # how often instead of leaving the walk silently short.
                trace["role_read_errors"] = role_errors
            if settle_walks:
                # VS-86: the pool was re-walked this many times because
                # some element's rect still answered the layout
                # placeholder; pair with prune.unplaced (0 under a
                # nonzero settle_walks = the placeholder settled, > 0 =
                # still unplaced after the settle budget).
                trace["settle_walks"] = settle_walks
            trace["ms"] = int((time.monotonic() - t0) * 1000)
        if with_rect:
            # The same accessor the visibility gate uses (both real backends
            # answer rect or None, never raise); only asked-for walks pay the
            # read, and a synthetic node (no live handle) has no geometry.
            # VS-86: a placeholder answer (negative extent) is no geometry
            # either — the hint overlay keeps such an element clickable by
            # name and draws no chip until a real rect arrives.
            read_rect = getattr(be, "rect", None)
            if read_rect is not None:
                for n in out:
                    r = read_rect(n.node) if n.node is not None else None
                    n.rect = (None if r is not None
                              and (r[2] < 0 or r[3] < 0) else r)
        self._selftest(be)
        return out

    def _selftest(self, be) -> None:
        """Say it out loud when a whole walk read states and not ONE answered
        (VS-47): that is what a client-library accessor drift looks like, and
        the silence around it is how 557/557 empty reads passed for a month
        while every window and visibility rule quietly degraded (the constant
        names resolve fine, so even `states_api` looked healthy —
        tests/bench/ATSPI-STATES.md). Once per process; the tallies live on the
        backend, so a restarted AT-SPI child re-arms the check where it belongs
        (the process that lost the accessor is the one that says so)."""
        global _SELFTEST_LOGGED
        if _SELFTEST_LOGGED:
            return
        reads = getattr(be, "states_reads", 0)
        empty = getattr(be, "states_empty", 0)
        if reads >= _SELFTEST_MIN_NODES and empty == reads:
            _SELFTEST_LOGGED = True
            _log("every state read came back empty - suspect client API drift "
                 "(see tests/bench/ATSPI-STATES.md)")

    def _collect(self, be, app, cap: int, deadline: float, *, states: bool,
                 frames: list | None = None, active_title: str = "",
                 docs: list | None = None, pages: list | None = None,
                 gate: "_GateCount | None" = None
                 ) -> tuple[list[UINode], int, bool, str, int]:
        """Iterative walk of one app subtree (no recursion, so a 3000-node
        tree never touches the stack). Read-only: nothing is fired here.

        Returns `(nodes, walked, truncated, frame, role_errors)`. Children are
        visited in their own index order — the stack is LIFO, so they are
        pushed in reverse — which is the order a sighted user scans a window:
        a browser frame lists its tab strip and nav bar before the web
        document, and a capped walk that visits them backwards spends its
        whole budget on the document and never offers the chrome (host capture
        session-20261127T170359). The one reordering is at the top: the app's
        children are its windows, and only the window the speaker is looking at
        is walked — the one the toolkit marks ACTIVE/FOCUSED, or, when no state
        is readable, the one whose name matches `active_title` (the window KWin
        says is active; VS-43). A background window contributes no element to
        the pool, the dump, or a click. The first on-screen document the walk
        pops raises this walk's own allowance to `_CAP_DOCUMENT` /
        `_BUDGET_DOCUMENT` — the walk that pools the elements decides, so the
        allowance and the tree can never disagree. Every element carries its
        window's descriptor `frame` =
        "title|active,showing" — in the breadcrumb (`frame:Dolphin`) so a
        report says WHERE an element lives, and on the node itself for the
        debug dump. `truncated` means nodes were still unvisited when the cap
        or the deadline stopped the walk. `states` adds one state query per
        element and is set only by a traced walk. `frames`, when given, gets
        one row per window of this app node — {name, states, walked, picked,
        reason, title, document}: reason "active-state" or
        "active-title" (walked because the toolkit or KWin picked it),
        "background" (not walked because another was active),
        "no-states-fallback" (the app's only window, nothing readable),
        "no-window-match" (VS-85: several windows, no state, and the caption
        named none of them — nothing was walked); title "matched" /
        "no-match" / "no-title"; document True/False
        for a walked window — whether the walk itself reached an on-screen
        document below it — and None for a background window it never walked.
        That is how the debug dump shows the window choice. `docs`, when
        given, gets
        one `_document_info` row per document node (role, uri, name) up to
        `_TRACE_DOCS` — the VS-44 page identity, paid for only by a traced
        walk. The VS-47 visibility gate always runs (a document that is not on
        screen and a menu that is not showing are never descended into; a
        closed named menu stays pooled so it can still be opened), and so
        does the VS-66 box gate (under a window whose own component rect
        answered, a POOLED clickable lying FULLY outside it — edge-tangent
        counts as outside — is dropped and counted; partial overlap, and a
        rect that did not answer, keep the node; containers are never
        judged and geometry never cuts a subtree — measured 2026-11-30,
        Gecko reports scrolled wrapper containers with lying extents while
        their children stay correct), and so does the VS-67 tab gate
        (a node whose child count equals the role-filtered page-tab count
        of its parent's "page tab list" IS that strip's stacked pages:
        every page but the Selection-answered active one is skipped in
        the push loop, at the container's own pop so the trigger is
        order-independent, and a single-tab strip is ignored — not even
        counted; a witnessed multi-tab strip no child ever answered is
        counted once by the audit sweep at the walk's end); `gate`, when
        given, collects the counters the capture shows — the decision itself
        never depends on it. `pages`, when given, gets the VS-67 `pages`
        rows described on `interactive` — one per page-tab widget of each
        strip the walk judged, read at decision time, paid for only by a
        traced walk."""
        nodes: list[UINode] = []
        walked = 0
        truncated = False
        role_errors = 0
        doc_raised = False
        app_name = (be.name(app) or "").strip()
        first_frame = active_frame = ""
        # The fourth stack slot is the `frames` row of the window this
        # subtree belongs to (None when untraced), so a popped document can
        # fill in the answer of ITS window: two windows sharing a descriptor
        # string still get independent answers. The fifth is that window's
        # VS-66 box (None = axis off for this subtree), read once when the
        # window is enumerated. The sixth is the node's origin — the
        # (parent, child-index) pair it was pushed from, None for the app
        # node — what lets the VS-67 tab gate self-serve at the container's
        # own pop (the pair carries the parent object, so its id stays
        # valid while an entry referencing it can still be popped).
        stack: list[tuple[object, str, str, dict | None, tuple | None,
                          tuple | None]] = [(app, "", "", None, None, None)]
        # VS-67 per-parent state of the tab gate, keyed (id(parent),
        # parent) or id(parent) with the parent held in the value so a
        # collected node can never have its id reused: where a parent's
        # page tab list is (cached scan, `tab_strips`), which parents
        # showed a >=2-tab strip at its pop (`tab_witness`), and whether
        # this walk already evaluated that strip's pages
        # (`tab_evaluated`) — one evaluation per strip per walk call, so
        # the two children of the ambiguous live shape cannot
        # double-count, and the audit sweep knows which witnessed strips
        # no child ever answered.
        tab_strips: dict[tuple[int, object], tuple | None] = {}
        tab_witness: dict[int, tuple] = {}
        tab_evaluated: dict[int, object] = {}
        while stack:
            if walked >= cap or time.monotonic() >= deadline:
                truncated = True                      # nodes left unvisited
                break
            n, path, frame, mark, box, src = stack.pop()
            # VS-67: page indices this node must not hand to the walk —
            # empty unless this pop is the decided container of a tab
            # stack (set by the self-service block below, just before the
            # children are pushed).
            skip_children: frozenset[int] = frozenset()
            try:
                role = be.role(n)
            except Exception:
                role_errors += 1          # counted, never silently skipped
                continue
            walked += 1
            label = role
            if role == "frame":
                if not frame:                 # a frame below the window level
                    title = (be.name(n) or "").strip()[:48]
                    frame = f"{title}|{','.join(sorted(_states(be, n)))}"
                first_frame = first_frame or frame
                if not active_frame and (set(frame.partition("|")[2]
                                             .split(",")) & ACTIVE_STATES):
                    active_frame = frame
                title = frame.partition("|")[0]
                label = f"frame:{title}" if title else role
            here = f"{path}/{label}" if path else label
            if (docs is not None and role.startswith(DOCUMENT_ROLE)
                    and len(docs) < _TRACE_DOCS):
                # VS-44: which page is this window showing, and does its tree
                # still answer? One GetAttributes per document, first four,
                # every read guarded — a trace never breaks a walk.
                docs.append(_document_info(be, n, role))
            # VS-47 visibility gate: what the speaker cannot see is never
            # interactable, and a browser tree is mostly what they cannot see
            # (tests/bench/results/firefox-full.jsonl: 14 hidden-tab documents and
            # 417 closed-menu rows of 4293). Two junk masses, two rules: a
            # document that is not on screen is not descended into at all, and
            # a menu that is not showing keeps its own node (to open it) but
            # none of its unrealized items.
            pruned = False
            if role.startswith(DOCUMENT_ROLE) or role == MENU_ROLE:
                document = role.startswith(DOCUMENT_ROLE)
                on_screen, signal = _on_screen(be, n)
                pruned = on_screen is False
                if gate is not None:
                    gate.judge(signal, pruned, document)
            elif role in (MENU_BAR_ROLE, POPUP_MENU_ROLE, PAGE_TAB_LIST_ROLE,
                          COMBO_BOX_ROLE, LIST_ROLE):
                # VS-78 (konsole on kwin_wayland, owner capture 2026-12-11):
                # Qt answers SHOWING|VISIBLE for a menu bar it hides, for
                # every popup surface it never realized, for a decoy tab
                # strip it parked off-layout, and for collapsed combos with
                # unrealized lists — and it anchors each of their children's
                # extents in the surface's own unmapped space (raw guest
                # probe: all four report [0,0,0,0] while their items carry
                # phantom rects; 75 invisible rows, and the numbered chips
                # painted them as a wall down the window). For a SURFACE
                # node its own extents decide, before the state flags: a
                # definite zero-area answer is an unmapped surface whatever
                # the states claim — the same fact VS-66 normalized for the
                # fold gate, read where it is authoritative: a surface with
                # no area cannot show its children. No answer is no answer
                # (VS-66 doctrine): the subtree then walks as it did before.
                read_rect = getattr(be, "rect", None)
                try:
                    area = read_rect(n) if read_rect is not None else None
                except Exception:
                    area = None
                pruned = area is not None and (area[2] <= 0 or area[3] <= 0)
                if gate is not None:
                    gate.judge("rect" if area is not None else "",
                               pruned, False)
            if role.startswith(DOCUMENT_ROLE) and not pruned:
                # The first on-screen document the walk reaches raises its
                # allowance once: the same walk that pools the elements
                # decides, so the allowance cannot disagree with the tree.
                # A document the gate prunes (a hidden tab) pops without
                # buying room for content nobody can see.
                if mark is not None:
                    mark["document"] = True   # THIS frame reached its page
                if not doc_raised:
                    doc_raised = True
                    cap = max(cap, _CAP_DOCUMENT)
                    deadline = max(deadline,
                                   time.monotonic() + _BUDGET_DOCUMENT)
            # VS-67 audit witness at the strip's pop (never-silent
            # doctrine): remember that this parent HAS a >=2-tab strip.
            # The tally itself waits for the walk's end — in the Gecko
            # child order the strip pops before the container ever got
            # its chance to self-serve, so auditing mid-walk would count
            # a container that is still ahead of the walk. A strip with
            # fewer than two role-filtered tabs is not a tabbed window:
            # no witness, no count (the scroll buttons a Qt strip carries
            # never join the count), and a strip the VS-78 surface gate
            # pruned was never mapped on screen — its tabs are not tabs
            # the speaker sees.
            if role == PAGE_TAB_LIST_ROLE and src is not None and not pruned:
                if len(_page_tabs(be, n)) >= 2:
                    # (Held pair: the key is the parent's id.)
                    tab_witness[id(src[0])] = (src[0], n)
            if role in INTERACTIVE_ROLES:
                actions = tuple(a for a in (be.actions(n) or ()) if a)
                name = (be.name(n) or "").strip()
                # VS-66 box gate, CLICKABLES ONLY: a node whose rect lies
                # FULLY outside the walked window's own box (edge-tangent
                # counts as outside) is what the speaker cannot see
                # (tests/bench/results/offview-2026-11-29: 94.5% of a Firefox
                # article pool sits below the fold) — it leaves the pool,
                # counted on its own axis. A SEPARATE axis from VS-47:
                # what that gate already pruned is not re-judged here (a
                # named closed menu stays pooled on VS-47's ruling
                # whatever its geometry says). Measured 2026-11-30 on
                # both guest stacks, this verdict may ONLY judge nodes
                # about to be pooled: scrolled, Gecko reports an article
                # wrapper section with the scroll shifted into y and the
                # height pinned to the viewport (Wikipedia:
                # [0,-5113,1280,669], showing=false, while every link
                # inside read correct and showing) — judging containers
                # blacked the whole article out at that one lying node
                # (pool 71→5, walked 269→66). So containers are NEVER
                # judged and geometry never cuts a subtree: VS-47's
                # states gate owns whole-subtree pruning, geometry owns
                # the fold. A rect that does not answer keeps the node,
                # counted: a (0,0,0,0) answer is "some toolkits' way of
                # answering no rect" — judged RAW against an X11 box that
                # starts BELOW the origin (a title bar, e.g. [0,28,...])
                # the sentinel sits fully outside and would be culled,
                # while on Wayland it lands "inside": a stack-dependent
                # verdict for an unjudgeable node. Normalized, it is
                # "null" on every stack.
                culled = False
                if box is not None and not pruned:
                    try:
                        read = be.rect(n)
                        if read is not None and (read[2] < 0 or read[3] < 0):
                            # VS-86 (owner ruling 2026-12-13): a NEGATIVE
                            # extent is a placeholder, not a place — Gecko
                            # answers (-1,-1,-1,-1) for an element whose
                            # layout has not landed yet, and every
                            # load-completeness signal on the bus is green
                            # the moment it does (guest probe 2026-12-13).
                            # Judged raw, the placeholder is fully outside
                            # any window and the element is culled: the
                            # first phrase after a load eats links that
                            # exist. Counted `unplaced` — the settle loop
                            # below polls that count until it stops
                            # moving, and the hint overlay draws no chip
                            # without a rect.
                            read = None
                            if gate is not None:
                                gate.unplaced += 1
                        elif read == (0, 0, 0, 0):
                            read = None
                        verdict = _box_verdict(read, box)
                    except Exception:
                        verdict = "null"
                    if verdict == "outside":
                        culled = True
                        if gate is not None:
                            gate.out_of_view += 1
                        if mark is not None and "out_of_view" in mark:
                            mark["out_of_view"] += 1
                    elif verdict == "null" and gate is not None:
                        gate.rects_unjudged += 1
                # A pruned menu keeps only what a sighted user can still aim
                # at: the named menu-bar entry ("File"), which opens on a
                # click. An unnamed parked context menu is invisible, so the
                # speaker could not name it either, and it goes.
                # VS-79 (owner host, Firefox + Wikipedia 'Close',
                # 2026-12-12): inside a web document a `list item` is
                # Gecko's spelling of the ROW, not of a clickable widget —
                # its name is bullet plus content, the page's list exposes
                # no Selection interface, and its only reported action,
                # when it reports one, is clickAncestor, which presses an
                # ANCESTOR and does nothing to the link INSIDE the row.
                # A chip (and a stored confirmation) on the row therefore
                # fires nothing at all — either loudly ("exposes no action
                # to fire and cannot be selected via its list") or, worse,
                # silently ("clicked ... via clickAncestor", the page never
                # moves) — while the link inside it is what a click opens.
                # The content is pooled by the same walk, so the row
                # leaves the pool exactly as the text around it does.
                # Outside a document the row IS the widget (file rows,
                # toolkit lists) and the VS-25 selection lane stands; a
                # real list item that offers a real action (ARIA options
                # answer 'select') stays pooled inside a document too.
                # Like the name-or-action test below, this is role
                # eligibility, not visibility: no new prune axis.
                web_row = (role == "list item"
                           and all(a.lower() in _INERT_ACTIONS
                                   for a in actions)
                           and any(seg.startswith(DOCUMENT_ROLE)
                                   for seg in here.split("/")))
                if (name or actions) and not (pruned and not name) \
                        and not culled and not web_row:
                    nodes.append(UINode(name=name, role=role,
                                        actions=actions,
                                        path="/".join(here.split("/")[-3:]),
                                        node=n, app=app_name, frame=frame,
                                        states=tuple(sorted(_states(be, n)))
                                               if states else ()))
            if pruned:
                continue          # never descend into what is not on screen
            try:
                children = be.child_count(n)
            except Exception:
                children = 0
            if path == "" and children:      # the app's windows
                windows = []
                for i in range(children):
                    try:
                        window = be.child(n, i)
                        win_states = _states(be, window)
                        title = (be.name(window) or "").strip()[:48]
                    except Exception:
                        continue
                    windows.append({"window": window, "states": win_states,
                                    "title": title, "src": (n, i),
                                    "descriptor":
                                        f"{title}|{','.join(sorted(win_states))}"})
                # WHICH windows may be walked. Two independent signals, in this
                # order: the toolkit's own `active`/`focused` state (VS-24),
                # then the window KWin says is active, matched by title (VS-43,
                # owner ruling: what the speaker cannot see is never
                # interactable — Gecko frames expose no states at all, which is
                # how one click landed in a window nobody was looking at).
                # Neither signal present: every same-named window is walked and
                # a name in two of them is reported as an ambiguity, never
                # guessed at.
                want = normalize(active_title or "")
                marked = [r for r in windows if r["states"] & ACTIVE_STATES]
                hits = ([r for r in windows if _title_matches(r["title"], want)]
                        if want else [])
                if marked:
                    # The app's own statement about focus outranks a cached
                    # caption, which lags a page rename by design.
                    chosen, reason = marked, "active-state"
                elif hits:
                    chosen, reason = hits, "active-title"
                elif _states(be, n) & ACTIVE_STATES:
                    chosen, reason = windows, "active-state"
                elif len(windows) == 1:
                    # The app's only window: no signal to pick it, but also
                    # no guess to make.
                    chosen, reason = windows, "no-states-fallback"
                else:
                    # VS-85 (owner ruling 2026-12-13): several windows and
                    # neither signal names one. Walking "everything" puts
                    # numbers on elements the speaker cannot see (host
                    # capture session-20261213T003127: the shown window was
                    # absent from the bus, two background windows walked,
                    # and 88 chips landed on two folders nobody was
                    # looking at) — "nothing, and say why" beats that.
                    chosen, reason = [], "no-window-match"
                picked = {id(r) for r in chosen}
                skipped = [r for r in windows if id(r) not in picked]
                # Its own axis: whether the title said anything, independent of
                # which rule ended up choosing (states win when both speak).
                title_axis = ("no-title" if not want
                              else "matched" if hits else "no-match")
                if frames is not None:
                    # VS-69: the row of the frame the walk will really walk,
                    # even when a second frame shares the walked flag (no
                    # states readable → every window walked). Its box is the
                    # visible box the hint overlay culls against.
                    pick = self._picked_frame(be, app, want)
                    for rows, walked_flag, why in (
                            (chosen, True, reason),
                            (skipped, False,
                             "background" if chosen else "no-window-match")):
                        for w in rows:
                            # A walked frame starts at False and turns True
                            # when an on-screen document pops below it; a
                            # background frame is never read, so its answer
                            # is None, not a False the walk never earned.
                            # The row travels the stack with the subtree,
                            # so frames that share a descriptor string still
                            # get independent answers.
                            row = {"name": w["title"], "walked": walked_flag,
                                   "picked": pick is not None
                                             and w["src"][1] == pick,
                                   "states": sorted(w["states"]),
                                   "reason": why, "title": title_axis,
                                   "document": False if walked_flag else None,
                                   "box": None}   # VS-66: filled below
                            w["row"] = row
                            frames.append(row)
                # VS-66: one box read per WALKED window per walk call (a
                # background window is never descended into, so it gets no
                # read and no unjudged count; the poke re-walk is a second
                # walk call and reads fresh). The row learns the box so the
                # capture shows WHAT the gate judged against, and starts its
                # own cull tally only where the axis actually runs.
                for w in chosen:
                    box = w["box"] = _window_box(be, w["window"])
                    if box is None:
                        if gate is not None:
                            gate.boxes_unjudged += 1
                    else:
                        row = w.get("row")
                        if row is not None:
                            row["box"] = list(box)
                            row["out_of_view"] = 0
                # Active windows first; inside each group, child-index order.
                order = sorted(chosen,
                               key=lambda row: not (row["states"] & ACTIVE_STATES))
                for w in reversed(order):
                    stack.append((w["window"], here, w["descriptor"],
                                  w.get("row"), w.get("box"), w["src"]))
                continue
            # VS-67 tab gate, self-served by a stacked container at its
            # OWN pop. DFS visits siblings in child-index order, and the
            # live a8 dump (2026-11-30) lists the layered pane BEFORE the
            # strip — a decision taken at the strip's pop arrives after
            # the hidden page was already walked (the run proved it:
            # off_tabs:1 with tab A's rows in the pool, registered too
            # late to skip anything). So the container decides for itself:
            # the parent's strip (cached scan, first children only), this
            # node's own child count equal to the strip's role-filtered
            # tab count, and the strip not yet evaluated this walk are the
            # whole test, and the skip set goes straight into the push
            # loop below — order-independent, one evaluation per strip.
            # A child count beyond _MAX_TAB_PAGES is not a tab stack and
            # pays no probe: the walk's own pops dominate the cost.
            if src is not None and 2 <= children <= _MAX_TAB_PAGES:
                parent, ci = src
                strip = _parent_strip(be, parent, tab_strips)
                if (strip is not None and ci != strip[0]
                        and id(parent) not in tab_evaluated):
                    tabs = _page_tabs(be, strip[1])
                    if len(tabs) >= 2 and children == len(tabs):
                        # Hold the parent: the evaluated key is its id.
                        tab_evaluated[id(parent)] = parent
                        why, skip = _tab_axis(be, strip[1], n, tabs, pages)
                        if why == "judged":
                            skip_children = skip
                            if gate is not None:
                                gate.off_tabs += len(skip)
                        elif gate is not None:
                            gate.tabs_unjudged += 1
                        # (children != len(tabs): this sibling is not the
                        # stack — no count, no mark. The child that DOES
                        # answer the tab count self-evaluates on its pop.)
            # Push in REVERSE index order: the stack is LIFO, so popping
            # reproduces the toolkit's own child order. That order is the
            # sighted user's scan — a browser frame lists its tab strip and
            # nav bar before the web document — and with a capped walk it is
            # the difference between reaching the chrome and reading nothing
            # but the article (host capture session-20261127T170359 walked the
            # children backwards and its whole budget went to web content).
            for i in range(children - 1, -1, -1):
                if i in skip_children:
                    continue    # VS-67: a hidden tab's page is not a subtree
                try:
                    stack.append((be.child(n, i), here, frame, mark, box,
                                  (n, i)))
                except Exception:
                    continue
        # VS-67 audit sweep: every witnessed multi-tab strip whose parent
        # NO child ever answered with a matching child count is an axis
        # that stayed off — count each once and name why, after the walk
        # so neither child order can silence it or make it jump the
        # container's chance to self-serve. A judged window's parent sits
        # in tab_evaluated and never lands here.
        for pid, (_parent, strip) in tab_witness.items():
            if pid in tab_evaluated:
                continue
            if gate is not None:
                gate.tabs_unjudged += 1
            if pages is not None:
                pages.append(_page_row(be, strip, False, "no-container"))
        return (nodes, walked, truncated,
                active_frame or first_frame, role_errors)

    def _poke(self, be, app) -> None:
        """GetAttributes on each of the app's frames: the call Chromium
        listens for. Best-effort by construction — attributes() swallows."""
        try:
            for i in range(be.child_count(app)):
                be.attributes(be.child(app, i))
        except Exception:
            pass

    # -- activation --------------------------------------------------------
    def activate(self, node: UINode, verb: str | None = None,
                 tab_qualified: bool = False, *,
                 bypass_name_guard: bool = False) -> str:
        """Fire node's own action; returns the action name fired.

        `tab_qualified` marks the request as spoken with the tab role word
        ('click tab <name>') — the only phrasing that skips the destructive
        NAME guard, and only for a page tab (VS-46, owner ruling
        2026-12-08); see the guard site.

        `bypass_name_guard` is the confirmation lane's opt-out (VS-68,
        decision-23): the CALLER has already classified the name and shown it
        to the speaker, so the NAME guard is skipped here. It never skips the
        ACTION-name guard below, and nothing in the normal utterance path sets
        it — only the confirmed re-fire does, and `[exec] confirm = off`,
        where the tier decision was made in `executors._run_atspi`.

        Refuses FIRST on the element name (skipped only for a
        tab-qualified page tab, VS-46), then on the action names: the
        blocklist decides which action to fire among the SAFE ones, so a
        node offering ["Delete", "Press"] gets Press, and a node whose only
        action is destructive raises DestructiveActionError without a D-Bus
        call. Which action, in order: the caller's verb hint (case-"insensitive
        exact match), the toolkit-tolerant ACTION_PREFERENCE order, then the
        first safe action — SetFocus is never an activation verb.

        A node with NO action at all, of a SELACTABLE role, is selected
        through its parent list's Selection interface instead
        (VS-25 increment 1): the answer is then the pseudo-action name
        SELECTION_ACTION, because one thing fired and it is named. Press
        beats Selection always — selection never competes with a real
        action, and a failed selection raises, it does not fall back.
        """
        if node.node is None:
            raise RuntimeError(f"{node.name!r} is not a live tree node")
        if self._remote:
            return self._remote_activate(node, verb, tab_qualified,
                                         bypass_name_guard)
        be = self.backend()
        if be is None:
            raise RuntimeError(f"atspi: {self.reason or 'no client'}")
        danger = self.dangerous()
        # The destructive NAME guard is skipped ONLY for a tab-qualified
        # request landing on a page tab (VS-46, owner ruling 2026-12-08):
        # 'click tab <name>' names the target kind, so the risk the guard
        # answers — a bare 'click' landing on a Close button — is absent,
        # and a tab title like 'Deploy app servers close to your users' is
        # page prose, not a destructive label. A bare 'click <name>' on such a
        # tab now arms the VS-68 confirmation lane (tier decision in
        # `executors._run_atspi`) instead of being refused here. The
        # ACTION-name guard below stays in force for every request,
        # tab-qualified and confirmed alike.
        if not (tab_qualified and node.role == PAGE_TAB_ROLE) \
                and not bypass_name_guard \
                and danger.search(node.name or ""):
            raise DestructiveActionError(node.name or "<unnamed>")
        names = [a for a in node.actions if a.strip()]
        if not names:
            if node.role in SELACTABLE_ROLES:
                if be.select_via_parent(node.node) is not None:
                    return SELECTION_ACTION
            raise RuntimeError(f"atspi: {node.name!r} ({node.role}) exposes "
                               "no action to fire and cannot be selected "
                               "via its list")
        safe = [a for a in names if not danger.search(a)]
        if not safe:
            raise DestructiveActionError(node.name or "<unnamed>",
                                         f"only actions {', '.join(names)}")
        chosen = _choose_action(safe, verb)
        index = node.actions.index(chosen)
        try:
            be.do_action(node.node, index)
        except Exception as e:
            raise RuntimeError(f"atspi: do_action({chosen!r}) on "
                               f"{node.name!r} raised {e.__class__.__name__}: "
                               f"{e}") from e
        return chosen

    def dangerous(self) -> re.Pattern[str]:
        return self._config.dangerous()

    def name_tier(self, name: str) -> tuple[str, str]:
        """(tier, word) for one element NAME, with THIS hub's blocklist in
        force — built-in words plus `[atspi].extra_destructive`, which join the
        armable tier and never the catalog. See the module-level `name_tier`
        for the ladder itself."""
        return name_tier(name, self.dangerous())

    def node_state(self, node: UINode) -> tuple[str, str] | None:
        """The LIVE (name, role) of a stored node handle, for the
        confirmation's revalidation (VS-68: a confirmation never fires a
        substitute). None — never a guess — when the handle is synthetic, the
        helper was restarted or re-walked since, or either read raised: the
        caller treats None as "the thing we showed is gone" and expires the
        arm loudly."""
        if node.node is None:
            return None
        if self._remote:
            return self._remote_node_state(node)
        be = self.backend()
        if be is None:
            return None
        try:
            return str(be.name(node.node)), str(be.role(node.node))
        except Exception:
            return None

    def focus(self, node: UINode) -> bool:
        """Move the toolkit's focus to `node`: the SetFocus action when the
        node exposes one, otherwise Component.grabFocus. False means this
        widget cannot be focused by name — reported, never guessed at."""
        if self._remote:
            return self._remote_focus(node)
        be = self.backend()
        if be is None or node.node is None:
            return False
        for index, name in enumerate(node.actions):
            if name.strip().lower() in _FOCUS_ACTIONS:
                try:
                    be.do_action(node.node, index)
                    return True
                except Exception:
                    return False
        try:
            return bool(be.grab_focus(node.node))
        except Exception:
            return False

    def selection_state(self, node: UINode) -> int | None:
        """How many children the node's DIRECT PARENT list reports selected
        right now (VS-25.1: the readback that gates Return-to-open —
        selectChild ADDS, so a clear-then-select is only CERTAIN to have
        left one selection when this read says so). None — never a guess —
        when the node is not a live tree node, there is no backend, or the
        parent / count read cannot be answered (no parent, no Selection
        interface, a raising read); the caller must treat None as
        blocking the key."""
        if node.node is None:
            return None
        if self._remote:
            return self._remote_selection_count(node)
        be = self.backend()
        if be is None:
            return None
        try:
            parent = be.parent(node.node)
        except Exception:
            return None
        return be.selection_state(parent)

    # -- reporting ---------------------------------------------------------
    @property
    def aliases(self) -> Mapping[str, tuple[str, ...]]:
        """Name aliases in force ([atspi].aliases over the built-ins), for
        the caller that runs `resolve`."""
        return self._config.aliases

    def describe(self, nodes: Sequence[UINode],
                 limit: int = 15) -> tuple[list[str], int]:
        """(`report lines`, `total`) for `what can I click`: deduplicated by
        name+role, first path kept, lines capped at `limit` — a 1500-node
        tree is not a dictation target, and the point is to show what naming
        would work. The total is the full deduplicated count, so the caller
        can say honestly how much was left out."""
        every = _dedupe(nodes)
        lines = []
        for i, n in enumerate(every[:limit], 1):
            label = n.name or "<unnamed>"
            lines.append(f"{i}) {label} ({n.role}) {n.path}")
        return lines, len(every)


def _choose_action(safe: Sequence[str], verb: str | None) -> str:
    """Which action to fire, case-insensitively; ACTION_PREFERENCE order,
    then the first remaining safe action."""
    lower = {a.lower(): a for a in safe}
    if verb:
        hit = lower.get(normalize(verb))
        if hit:
            return hit
    for want in ACTION_PREFERENCE:
        if want in lower:
            return lower[want]
    return safe[0]


def _app_keys(app_name: str | None) -> tuple[str, ...]:
    """The names an AT-SPI application node may answer to for this identity:
    the identity as given, and its reverse-DNS short name (identity.short_name
    — `org.kde.konsole` and `org.mozilla.firefox` arrive that way on
    Wayland). The import of identity is lazy for the same reason gi is: it
    pulls the bus module, and atspi must stay import-pure."""
    name = (app_name or "").strip().lower()
    if not name:
        return ()
    from . import identity
    short = identity.short_name(name)
    return tuple(dict.fromkeys([name, short]))


def _app_matches(wanted: Sequence[str], node_name: str) -> bool:
    """App name vs bus name: equal, or either containing the other. Loose on
    purpose — the bus carries "Firefox", "Dolphin" and toolkit-version
    suffixes, and a wrong app can still only ever be reported or refused by
    the blocklist. An unnamed identity matches nothing (no guessing)."""
    have = normalize(node_name)
    if not have:
        return False
    for want in wanted:
        key = normalize(want)
        if key and (key == have or key in have or have in key):
            return True
    return False


def _log(msg: str) -> None:
    print(f"voicectl.atspi: {msg}", file=sys.stderr)
