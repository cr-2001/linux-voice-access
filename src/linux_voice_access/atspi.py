# gi (AT-SPI/Atk) is host-only runtime bindings; the dev container has no
# GObject introspection to resolve.
# pyright: reportMissingImports=false
"""atspi.py — named activation on the AT-SPI accessibility bus.

`click ok` and `focus on url bar` are answered here.
The daemon asks for the focused app's interactive elements, resolves the
spoken name against them, and fires the element's own action — no chord, no
per-app keymap, and the same door on kwin_x11 and kwin_wayland because the
tree is session-bus D-Bus, not X.

The AT-SPI client is a duck-typed pair of backends (pyatspi, then gi's
Atspi); both expose the same accessors and hide the camelCase-vs-snake_case
traps of the two Fedora wrappers behind them.

Headless purity: `gi` and `pyatspi` are imported only inside the backend
constructors, never at module level. Importing this module, constructing an
AtspiHub and loading a fake tree needs no display, no bus and no native
library.

Safety: nothing fires unless the name resolved to exactly one element, and
the destructive-name blocklist refuses both the element name and the action
name with DestructiveActionError, before any D-Bus call. Focus is not an
activation and is not blocklisted.

Nothing turns the accessibility trees on by itself here: the daemon writes
org.a11y.Status IsEnabled=true once at startup and tolerates the failure
visibly.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from difflib import get_close_matches
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, Protocol, TypedDict

# The state producer is built of reactivex; reading a tree is not. The AT-SPI
# child and the in-guest reader helpers import this module on interpreters
# that may not carry the library (the helpers run on the guest's system
# python, where the venv's packages are absent), so the import stays whole
# without it and only constructing the producer names what is missing. The
# TYPE_CHECKING block states what the uses of these names rely on.
try:  # module import must not need the reactive library
    import reactivex as rx
    from reactivex import Observable
    from reactivex import operators as op
    from reactivex.abc import DisposableBase
    from reactivex.scheduler import EventLoopScheduler
    from reactivex.subject import BehaviorSubject, Subject

    _reactivex_import_error: str | None = None
except ImportError as e:  # pragma: no cover - guest box without the venv
    _reactivex_import_error = str(e)

from .config import load_table
from .grammar import normalize

if TYPE_CHECKING:
    import reactivex as rx
    from reactivex import Observable
    from reactivex import operators as op
    from reactivex.abc import DisposableBase
    from reactivex.scheduler import EventLoopScheduler
    from reactivex.subject import BehaviorSubject, Subject

# The change listener speaks the a11y bus directly (dbus_fast, pure Python):
# reading the TREE is the child's job because libatspi aborts, and this
# module imports nothing that needs a bus.
try:  # module import must not need a bus (identity.py's rule, same reason)
    # The TYPE_CHECKING block below states what the uses of these names rely
    # on: with _dbus_import_error unset, the try branch has bound them
    # (A11yChangeSignals.start() refuses before any task exists otherwise).
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

    _dbus_import_error: str | None = None
except ImportError as e:  # pragma: no cover - dev box without the dep
    _dbus_import_error = str(e)
if TYPE_CHECKING:
    from dbus_fast import BusType, Message, MessageType
    from dbus_fast.aio import MessageBus

#: the a11y bus handshake, as focusgate.py's focus listener proved it here
_A11Y_BUS_SERVICE = "org.a11y.Bus"
_A11Y_BUS_PATH = "/org/a11y/bus"
_A11Y_BUS_INTERFACE = "org.a11y.Bus"
_REGISTRY_SERVICE = "org.a11y.atspi.Registry"
_REGISTRY_PATH = "/org/a11y/atspi/registry"
_REGISTRY_INTERFACE = "org.a11y.atspi.Registry"

# Roles that can be acted on: "interactive" means this set everywhere.
INTERACTIVE_ROLES = frozenset(
    {
        "push button",
        # Gecko's spelling of the button: a web <button> AND
        # <div role="button"> expose role "button" with the real
        # action "press" (tests/e2e/pages/vs80roles.html walk). Toolkits
        # say "push button"/"toggle button"; without this name no web-page
        # button reaches the chip pool: no chip, no named click, no
        # confirmation lane on the web. The other web widgets need
        # nothing: Gecko already answers
        # the toolkit spellings there (checkbox "check box"/check, radio
        # "radio button"/select, select "combo box"/open, text "entry",
        # range "slider").
        "button",
        "toggle button",
        "check box",
        "radio button",
        "menu",
        "menu item",
        "check menu item",
        "radio menu item",
        "entry",
        "password text",
        "combo box",
        "list item",
        "table cell",
        "link",
        "slider",
        "spin button",
        "page tab",
        "column header",
        "row header",
    }
)

# The blocklist: names that must never be fired by voice. Word-bounded and
# case-insensitive, matched against the element name AND the action name;
# the element-name half exempts the page-tab role — a tab title is prose,
# and switching a tab is never destructive.
_DANGEROUS_WORDS = (
    r"delete|remove|empty trash|trash|quit|close|force|kill|"
    r"format|shutdown|restart|log ?out|erase|clear|discard|"
    r"revert|cancel|empty"
)

# The never-permit catalog: the part of the blocklist that is never
# confirmation material — the damage is unrecoverable (a volume, the trash
# contents, an erased device) or it ends the session the speaker is
# speaking in. A catalog word is refused outright even with
# `[exec] confirm = off`. The catalog is searched first, so a name matching
# both lands here.
_NEVER_PERMIT_WORDS = (
    r"shutdown|restart|reboot|log ?out|log ?off|logoff|"
    r"format|erase|empty trash|force"
)

# The three tiers one action lands in: SAFE fires directly, ARM is shown
# and fired only on the spoken confirmation, NEVER is the catalog refusal.
TIER_SAFE = "safe"
TIER_ARM = "arm"
TIER_NEVER = "never"

# Action names that are never an activation verb: SetFocus moves focus
# without pressing anything, so `click` must not settle for it.
_FOCUS_ACTIONS = ("setfocus", "focus")

#: Actions a toolkit reports among the node's actions yet which activate
#: nothing of their own: Gecko's clickAncestor presses a clickable ANCESTOR
#: and does nothing when the element's clickable content is inside it.
_INERT_ACTIONS = frozenset({"clickancestor"})

# Verb preference for choosing which exposed action to fire. Toolkits
# differ (Qt: Press/ShowMenu/Toggle/SetFocus, GTK: click, Gecko:
# press/jump/select/clickAncestor/switch), so the order is
# toolkit-tolerant: press before click, jump/select (real activation in
# Gecko) ahead of toggle, showmenu late because it opens a menu, open last.
ACTION_PREFERENCE = ("press", "click", "jump", "select", "toggle", "check", "showmenu", "open")

# One utterance's tree walk: the cap and time budget stay under the worker
# thread's per-utterance budget while covering a konsole (645 nodes) or a
# dolphin (up to 3000, truncated) window.
WALK_CAP = 1500
WALK_BUDGET_S = 1.5

# busctl answers a variant with three tokens: type, length, value.
_BUSCTL_VARIANT_WORDS = 3
# X reports off-screen windows with huge negative coordinates; anything past
# this magnitude is not a usable rect.
_SANITY_COORD_LIMIT = 32768
# An AT-SPI attribute entry is a (key, value) pair.
_ATTR_PAIR_LEN = 2
# Helper request policy: one try, one restart, then give up.
_HELPER_ATTEMPTS = (1, 2)

# A browser window is different: the document is thousands of nodes and the
# chrome the speaker aims at (tab strip, nav bar) is a small branch. A
# Firefox walk spent its whole 1500-node budget on web content and never
# reached the chrome, so document windows walk with a larger cap; the cost
# is bounded by the time budget instead.
_CAP_DOCUMENT = 6000
_BUDGET_DOCUMENT = 3.0

# A window showing a document. AT-SPI names the role after the content kind
# ("document web", "document frame", "document spreadsheet"), so it is
# matched as a prefix, and the first on-screen document the walk itself
# pops settles that walk's allowance. There is no separate pre-scan that
# could disagree with the tree: a bounded pre-scan answered False on a live
# Firefox frame whose document node sat past the slice, and no article link
# was reachable.
DOCUMENT_ROLE = "document"

#: how many document nodes a TRACED walk names in `trace["docs"]` — enough
#: to cover the windows of one app. Only a traced walk pays: one
#: GetAttributes call per document, first four.
_TRACE_DOCS = 4

# Chromium's tree is built on demand: any GetAttributes call wakes it and
# it needs ~0.5 s to fill in. Poke + wait + one re-walk, never a loop.
THIN_TREE_NODES = 2
WAKE_POKE_S = 1.0

# While a page lays out, the count of interactive elements whose rect
# answers the (-1,-1,-1,-1) placeholder changes from event to event; when
# layout is done the count stops changing (it may stay above zero — parked
# dropdowns answer the placeholder until opened). Re-walk while the count
# moves, stop at the first unchanged poll. The wait must exceed the gap
# between change events; SETTLE_WALKS caps a page that never stabilizes.
SETTLE_WALKS = 6
SETTLE_WAIT_S = 0.05

# The states that mark "this is the window the speaker is looking at". One
# program often appears as several application nodes (one per window), so
# without these a name present in a background window would be clickable
# there. Both are honored because toolkits differ: Qt sets ACTIVE on the
# window, ATK/GTK and Gecko also mark the focused widget FOCUSED.
ACTIVE_STATES = frozenset({"active", "focused"})

# The states that say "this node is on the screen right now" — the
# visibility gate's only sufficient pair. A hidden browser tab's document
# and a closed menu both report neither.
SHOWN_STATES = frozenset({"showing", "visible"})
#: the menu container itself: `menu bar` and `menu item` are NOT gated — the
#: bar is always on screen and its items are reached through this node.
MENU_ROLE = "menu"
#: the Qt SURFACE roles whose own extents decide visibility: the bar, its
#: popup surfaces, a tab strip, and the collapsed combo with its unrealized
#: list. See the walk gate.
MENU_BAR_ROLE = "menu bar"
POPUP_MENU_ROLE = "popup menu"
COMBO_BOX_ROLE = "combo box"
LIST_ROLE = "list"

# The tab strip and its page role. Qt keeps every tab page laid out, so
# neither the states gate nor the box gate can tell a hidden tab's content
# from the shown one (every hidden-tab cell reads showing+visible inside
# the window box); the strip's own structure and its Selection interface
# are the only truth (see `_pages_to_skip_by_selected_tab`).
PAGE_TAB_LIST_ROLE = "page tab list"
PAGE_TAB_ROLE = "page tab"

# The selection lane: rows a speaker can name but that expose no Action
# interface at all — a 500-row Dolphin file list answers `actions` with
# nothing on every row, while the LIST behind them exposes Selection and
# selectChild(INDEX) moves the selection. These are the only roles activate
# may reach that way; every other actionless node stays an honest failure.
SELACTABLE_ROLES = frozenset({"list item", "table cell", "page tab"})
#: the fired-lane name reported when selection, not an Action, did the work
SELECTION_ACTION = "Selection"

# The walk's lie detector: a client library whose state accessor name has
# drifted returns empty for EVERY node, indistinguishable from a desktop
# with no states at all — and it silently degrades every window and
# visibility rule to walk-all. Once a walk has read states for this many
# nodes and not one came back non-empty, that is said out loud, once.
_SELFTEST_MIN_NODES = 20
_selftest_logged = False

# The enablement write and its guard: at-spi2 leaves IsEnabled false on
# KDE unless a client writes it; busctl is in every systemd image, and a
# failure is a logged line, never a dead daemon.
_BUSCTL_TIMEOUT_S = 5.0
_ENABLE_ARGV = (
    "busctl",
    "--user",
    "set-property",
    "org.a11y.Bus",
    "/org/a11y/bus",
    "org.a11y.Status",
    "IsEnabled",
    "b",
    "true",
)

# The startup line that names which bus a fresh client is sent to. When
# apps sit orphaned on a dead launcher generation, this line is the
# daemon's half of the comparison against what the apps use.
_ADDRESS_ARGV = (
    "busctl",
    "--user",
    "call",
    "org.a11y.Bus",
    "/org/a11y/bus",
    "org.a11y.Bus",
    "GetAddress",
)

# An empty candidate list must not hide whether the app was on the bus at
# all: when nothing matched, the trace records what the bus did report,
# ghost (children=0) registrations included.
_BUS_APPS_CAP = 40


def enable_accessibility(runner=subprocess.run) -> None:
    """Write org.a11y.Status IsEnabled=true: at-spi2 leaves it false on
    KDE, and a false gate means every app's tree is empty. Idempotent,
    once at startup; failure is one visible line and must not stop the
    daemon. Module-level because both sides may need it: the hub when it
    owns the connection, and the AT-SPI child process when the daemon runs
    isolated."""
    try:
        proc = runner(list(_ENABLE_ARGV), timeout=_BUSCTL_TIMEOUT_S, capture_output=True)
    except Exception as e:
        _log(
            f"could not enable the accessibility bus ({e.__class__.__name__}: "
            f"{e}) — named activation will report this"
        )
        return
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "replace").strip()
        _log(
            f"could not enable the accessibility bus (busctl exited "
            f"{proc.returncode}"
            + (f": {detail[:160]}" if detail else "")
            + ") — named activation will report this"
        )
        return
    # Name the bus this process just enabled and will read, once, so a
    # capture and this line together say whether daemon and apps were ever
    # on the same bus.
    try:
        got = runner(list(_ADDRESS_ARGV), timeout=_BUSCTL_TIMEOUT_S, capture_output=True)
        # busctl prints the returned variant as `s <len> "<address>"`.
        words = (got.stdout or b"").decode("utf-8", "replace").split()
        if got.returncode == 0 and len(words) >= _BUSCTL_VARIANT_WORDS and words[0] == "s":
            _log(f"accessibility bus address (org.a11y.Bus): {words[2].strip(chr(34))}")
    except Exception as e:
        _log(f"accessibility bus address unreadable ({e.__class__.__name__}: {e})")


# Built-in name aliases: what people call a widget vs the names toolkits
# actually expose. A config [atspi].aliases table merges over these.
BUILTIN_ALIASES: Mapping[str, tuple[str, ...]] = {
    "address bar": ("url bar", "search and address bar", "location entry", "address bar text"),
    "url bar": ("search and address bar", "location entry", "address bar"),
    "location bar": ("url bar", "search and address bar", "location entry"),
    # Firefox's app menu is the "Open menu" button in the nav bar. A dead
    # alias costs nothing: it is tried through the ladder and answers
    # nothing if absent.
    "hamburger": ("open menu",),
    "hamburger menu": ("open menu",),
    "app menu": ("open menu",),
}

# Words that name a ROLE: "click button ok" means filter to buttons.
ROLE_WORDS = (
    "menu",
    "button",
    "checkbox",
    "tab",
    "link",
    "entry",
    "combo",
    "slider",
    "item",
    "cell",
)

CONFIG_DEFAULTS = {"enabled": True}

_PACKAGES = "dnf install python3-pyatspi (or python3-gobject)"
#: the two reasons named activation cannot work, phrased once
DISABLED_REASON = "atspi disabled in config ([atspi].enabled = false)"
NO_CLIENT_REASON = f"no AT-SPI client importable — {_PACKAGES}"


@dataclass(slots=True)
class UINode:
    """One actionable element of a walked tree. Plain data on purpose: a
    test builds these from a dict tree. `node` is the opaque handle: the live
    tree object when the walk ran in this process, the child's node token when
    it ran in the AT-SPI child (None for a synthetic node, which cannot be
    activated).

    `app`/`frame` say which window the element came from. `states` is
    filled only by a traced walk: it costs one D-Bus round-trip per
    element, and nothing outside the dump reads it."""

    name: str
    role: str
    actions: tuple[str, ...]
    path: str  # role breadcrumbs, last 3, for the report
    node: object | None = None
    app: str = ""  # bus application name it was walked under
    frame: str = ""  # "window title|active,showing" ("" = none)
    states: tuple[str, ...] = ()  # traced walk only; never a match key
    # (x, y, w, h) component extents, filled by every interactive() call
    # (the hint overlay places chips from these). None = the element has
    # no Component, or its box is a placeholder (negative extent).
    rect: tuple[int, int, int, int] | None = None


class DumpRow(TypedDict):
    """One walked node as the debug dump writes it (`node_to_dump_row`) —
    the same object crosses to the AT-SPI child's `interactive` answer."""

    app: str
    frame: str
    name: str
    role: str
    actions: list[str]
    states: list[str]
    path: str


class WireNode(DumpRow, total=False):
    """A `DumpRow` as the helper's `interactive` answer carries it: plus the
    child's node token (`id`, what a later `activate`/`focus` request names —
    `<child nonce>.<ordinal>`, so a token from a dead child can never name an
    element of its replacement) and the on-screen box every row carries
    (`rect`, None when the toolkit cannot answer)."""

    id: str
    rect: Sequence[int] | None


class FrameRow(TypedDict):
    """One window of a walk, as `AtspiHub.interactive` fills its `frames`
    list and as the helper's answer carries them. `walked` is None for a
    background window the walk never entered; `box` is that window's own
    AT-SPI extents (the visible box the hint overlay culls against);
    `out_of_view` counts this window's nodes culled off that box — walked
    windows only."""

    name: str
    walked: bool | None
    picked: bool
    states: list[str]
    reason: str
    title: str
    document: bool | None
    box: list[int] | None
    out_of_view: NotRequired[int]


class PageRow(TypedDict):
    """One page-tab row of a multi-tab strip a traced walk judged
    (`_page_trace_row`)."""

    name: str
    states: list[str]
    walked: bool
    reason: str


class _WindowEntry(TypedDict):
    """One window of an app inside the walk: the live handle, its title and
    states, the (parent, child-index) pair it was reached from, and the
    frame-row/box answers the walk fills in as it decides what to walk."""

    window: object
    states: frozenset[str]
    title: str
    src: tuple[object, int]
    descriptor: str
    box: NotRequired[tuple[int, int, int, int] | None]
    row: NotRequired[FrameRow | None]


def node_to_dump_row(node: UINode) -> DumpRow:
    """One node as a --dump-nodes JSONL object, so a daemon's per-command
    capture replays like any host dump."""
    return {
        "app": node.app,
        "frame": node.frame,
        "name": node.name,
        "role": node.role,
        "actions": list(node.actions),
        "states": list(node.states),
        "path": node.path,
    }


class DestructiveActionError(Exception):
    """Refused to fire a destructive name. `.name` is the offending
    element name; the message quotes both name and action."""

    def __init__(self, name: str, detail: str = "") -> None:
        super().__init__(
            f"refused to activate {name!r}"
            + (f" — {detail}" if detail else "")
            + " (destructive name, blocklist)"
        )
        self.name = name


class ConfirmRequiredError(Exception):
    """The resolved element is a tier-2 destructive name: neither fired nor
    refused, it needs a confirmation first. The raise carries the RESOLVED
    node — the confirmation fires that stored element after revalidating
    it, never a fresh match for the same words.

    Raised by the executor lane and caught by the daemon's confirmation
    gate (`linux_voice_access/confirm.py`); it is not a failure, so the
    loud-and-consumed error route in `deliver` must not report it as one."""

    def __init__(self, node: UINode, word: str) -> None:
        super().__init__(
            f"{node.name!r} ({node.role}) is a destructive name ({word!r}) — armed for confirmation"
        )
        self.node = node
        self.word = word


# ---------------------------------------------------------------------------
# the AT-SPI backends (host-only imports, constructors only)

#: the state names this module ranks on, in the spelling its clients use
_STATE_LABELS = ("active", "focused", "showing", "visible")
#: trace bus_apps `children` marker for a defunct application entry
_DEFUNCT_BUS_ROWS = -1
#: trace bus_apps `children` marker for an entry the bounded liveness probe
#: condemned (timeout, DEFUNCT bit, or self-declared empty state set)
_UNRESPONSIVE_BUS_ROWS = -2


def _from_namespace(namespace) -> dict[str, object] | None:
    out: dict[str, object] = {}
    for label in _STATE_LABELS:
        const = getattr(namespace, f"STATE_{label.upper()}", None)
        if const is None:
            return None
        out[label] = const
    return out


def _resolve_state_constants(pyatspi_module) -> tuple[dict[str, object], str]:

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
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        state_type = Atspi.StateType
        return (
            {label: getattr(state_type, label.upper()) for label in _STATE_LABELS}
        ), "Atspi.StateType"
    except Exception:
        return {}, "unknown"


def _defunct_constant(pyatspi_module) -> object | None:
    """The DEFUNCT state constant from the same namespaces
    `_resolve_state_constants` tries, or None — a client that cannot find
    it treats no entry as defunct and walks on. Resolution runs per call
    and costs only getattrs: sys.modules caches every namespace."""
    for namespace in (
        pyatspi_module,
        getattr(pyatspi_module, "state", None)
        or _import_state_submodule(pyatspi_module),
    ):
        const = getattr(namespace, "STATE_DEFUNCT", None)
        if const is not None:
            return const
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        return getattr(Atspi.StateType, "DEFUNCT", None)
    except Exception:
        return None


def _import_state_submodule(pyatspi_module):
    try:
        return importlib.import_module(
            f"{getattr(pyatspi_module, '__name__', 'pyatspi')}.state"
        )
    except Exception:
        return None


def _is_defunct(backend, node) -> bool:
    """True for an AT-SPI application entry whose app died but lingers on
    the bus. The state set answers DEFUNCT instantly from the client's
    cache, while ANY deeper accessor on the entry — childCount first —
    waits out the D-Bus timeout: 15 s per app, enough to blow the
    helper's 10 s request budget and restart it through a walk. A backend
    that cannot read states (is_defunct absent, or states absent) gets
    False: the entry is walked and the per-app try/except handles
    it."""
    probe = getattr(backend, "is_defunct", None)
    if probe is None:
        return False
    try:
        return bool(probe(node))
    except Exception:
        return False


#: wall-clock bound for one app-entry liveness probe; the same round-trip
#: left to pyatspi's lazy accessors waits out the full D-Bus timeout
#: (15.01 s measured on the wayland guest)

_A11Y_PROBE_TIMEOUT_MS = 500
#: the desktop root, addressed on the a11y bus (the registry owns its book)
_A11Y_ROOT_PATH = "/org/a11y/atspi/accessible/root"


def _a11y_bus_connection():
    """A direct connection to the accessibility bus, for daemon-side
    metadata only. The launcher object sits at /org/a11y/bus on F43 and
    at /org/a11y/Bus on GNOME — try both spellings, fail soft to None."""
    try:
        from gi.repository import Gio, GLib
    except Exception:
        return None
    try:
        session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for path in ("/org/a11y/bus", "/org/a11y/Bus"):
            try:
                addr = session.call_sync(
                    "org.a11y.Bus",
                    path,
                    "org.a11y.Bus",
                    "GetAddress",
                    None,
                    GLib.VariantType("(s)"),
                    Gio.DBusCallFlags.NONE,
                    _A11Y_PROBE_TIMEOUT_MS,
                    None,
                ).unpack()[0]
                return Gio.DBusConnection.new_for_address_sync(
                    addr,
                    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                    | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                    None,
                    None,
                )
            except Exception:
                continue
    except Exception:
        return None
    return None


def _probe_app_liveness(bus, defunct_bit: int, services_paths) -> list[bool]:
    """Per-entry liveness, asked of the application objects themselves with
    a bounded GetState — the daemon's GetChildren answered from its own
    bookkeeping (0.001 s for the whole list, measured), and a live ATK
    answers GetState in ~0 s. Three self-declared deaths count: no answer
    inside the bound (wedged bridge), the DEFUNCT bit, or an EMPTY state
    set — an atk-bridge that died during startup (the wayland
    xdg-desktop-portal entry, masks [0, 0] while every live app answers
    rich) self-reports nothing. A first empty answer is re-probed once, so a
    startup race cannot strand a live app: empty twice is death. Verdicts
    live for this helper's process lifetime — a wedged entry is born wedged,
    and helper restarts re-probe the world fresh.

    The batch reports itself (VS-49 self-report): the probe decides which
    apps the walk may read at all, so a probe that condemns the whole bus —
    for a reason inside this file rather than on the bus — has to say so in
    the daemon log."""
    from gi.repository import Gio, GLib

    verdicts: list[bool] = []
    first_failure = ""
    for svc, path in services_paths:
        for attempt in (0, 1):
            try:
                masks = bus.call_sync(
                    svc,
                    path,
                    "org.a11y.atspi.Accessible",
                    "GetState",
                    GLib.Variant("()", ()),
                    GLib.VariantType("(au)"),
                    Gio.DBusCallFlags.NONE,
                    _A11Y_PROBE_TIMEOUT_MS,
                    None,
                ).unpack()[0]
            except Exception as e:  # timeout / no peer answering
                verdicts.append(False)
                if not first_failure:
                    first_failure = f"{e.__class__.__name__}: {e}"
                break
            bits = sum(int(chunk) << (32 * word) for word, chunk in enumerate(masks))
            if defunct_bit and bits & defunct_bit:
                verdicts.append(False)
                break
            if bits == 0:
                if attempt == 0:
                    continue  # empty: confirm once before condemning
                verdicts.append(False)  # empty twice: the bridge answers nothing
                break
            verdicts.append(True)
            break
    alive = sum(1 for verdict in verdicts if verdict)
    report = f"liveness: {alive}/{len(verdicts)} bus entries answered the bounded probe"
    _log(report + (f" — first failure {first_failure}" if first_failure else ""))
    return verdicts


class PyAtspiBackend:
    """Preferred client: the pyatspi wrapper. query* raises NotImplementedError
    when a node lacks the interface; every accessor stays defensive because
    the tree can die mid-walk (app exits, D-Bus timeout)."""

    client_name = "pyatspi"

    def __init__(self, pyatspi_module=None) -> None:
        self._pyatspi_module = (
            pyatspi_module if pyatspi_module is not None else __import__("pyatspi")
        )
        self._state_consts: dict[str, object] | None = None
        self._state_warned = False
        #: liveness probe plumbing: None = a11y bus not tried yet,
        #: False = tried and unreachable; dict = per-service verdicts,
        #: kept for the helper's process lifetime (see _probe_app_liveness)
        self._liveness_bus = None
        self._liveness_cache: dict[str, bool] = {}
        #: where the state constants came from, for the debug trace
        self.states_api = ""

    def state_constants(self) -> dict[str, object]:
        """The four state constants, looked up once per client and cached.
        `states_api` records the namespace that answered, or "unknown".
        Resolution must stay loud: resolving inside `states()` per constant
        turned a missing constant into an empty state set for every node
        in silence, and every window rule degraded to walk-all."""
        if self._state_consts is None:
            consts, api = _resolve_state_constants(self._pyatspi_module)
            self._state_consts, self.states_api = consts, api
            if not consts and not self._state_warned:
                self._state_warned = True
                _log("state constants not found (pyatspi API drift) — window preference degraded")
        return self._state_consts

    def desktop(self):
        return self._pyatspi_module.Registry.getDesktop(0)

    def name(self, node) -> str:
        return node.name or ""

    def role(self, node) -> str:
        return node.getRoleName()

    def child_count(self, node) -> int:
        return node.childCount

    def child(self, node, child_index):
        # Fedora pyatspi exposes camelCase wrappers (getChildAtIndex); accept
        # either spelling — the wrong one raises deep in every walk.
        accessor = getattr(node, "getChildAtIndex", None) or node.childAtIndex
        return accessor(child_index)

    @staticmethod
    def _action_count(action_interface) -> int:
        action_count = getattr(action_interface, "nActions", None)
        if action_count is None:
            return action_interface.get_n_actions()
        return action_count

    @staticmethod
    def _action_name_at_index(action_interface, action_index) -> str:
        accessor = getattr(action_interface, "getName", None) or action_interface.get_action_name
        return accessor(action_index) or ""

    def actions(self, node) -> list[str] | None:
        try:
            action_interface = node.queryAction()
        except NotImplementedError:
            return None
        except Exception:
            return None
        out = []
        for i in range(self._action_count(action_interface)):
            try:
                out.append(self._action_name_at_index(action_interface, i))
            except Exception:
                out.append("")
        return out

    def do_action(self, node, idx: int):
        action_interface = node.queryAction()
        accessor = getattr(action_interface, "doAction", None) or action_interface.do_action
        return accessor(idx)

    @staticmethod
    def _selected_child_count(selection_interface) -> int:
        selected_child_count = getattr(selection_interface, "nSelectedChildren", None)
        if selected_child_count is None:
            return selection_interface.get_n_selected_children()
        return selected_child_count

    @staticmethod
    def _selected_child_at_index(selection_interface, child_index):
        accessor = (
            getattr(selection_interface, "getSelectedChild", None)
            or selection_interface.get_selected_child
        )
        return accessor(child_index)

    def selected_child_index(self, node) -> int | None:
        """The position, among the children whose role is "page tab", of the
        child this node's Selection interface reports as selected. The Qt
        tab strip exposes no `selected` state on the tabs themselves — the
        active tab is the one the LIST reports selected. None — never a
        guess — when the node has no Selection interface, the count is not
        exactly one, the reported child is not one of the page tabs, or any
        read raises."""
        try:
            selection_interface = node.querySelection()
        except Exception:
            return None
        if selection_interface is None:
            return None
        try:
            if self._selected_child_count(selection_interface) != 1:
                return None
            selected = self._selected_child_at_index(selection_interface, 0)
        except Exception:
            return None
        if selected is None:
            return None
        pos = 0
        try:
            for child_index in range(self.child_count(node)):
                child = self.child(node, child_index)
                if self.role(child) != PAGE_TAB_ROLE:
                    continue
                if child is selected or child == selected:
                    return pos
                pos += 1
        except Exception:
            return None
        return None

    @staticmethod
    def parent(node):
        """The direct parent, or None when the node has no parent accessor
        or the read raises: `getParent` is the pyatspi-side spelling,
        `get_parent` the gi one. Public because the hub's selection
        readback addresses the parent's Selection too."""
        accessor = getattr(node, "getParent", None) or getattr(node, "get_parent", None)
        if accessor is None:
            return None
        try:
            return accessor()
        except Exception:
            return None

    def parent_child_index(self, node) -> int | None:
        """The position of `node` among its direct parent's children, counted
        only when the parent exposes Selection: a file row has no Action
        interface, and the list's Selection is addressed by child index.
        None — never a guess — when the node has no parent, the parent
        exposes no Selection interface, any read raises, or `node` is not
        among the parent's children. Children match by identity first; the
        same accessible can arrive as a fresh wrapper, so role+name
        equality is the fallback pass."""
        parent = self.parent(node)
        if parent is None:
            return None
        try:
            if parent.querySelection() is None:
                return None
            kids = [self.child(parent, i) for i in range(self.child_count(parent))]
        except Exception:
            return None
        for i, kid in enumerate(kids):
            if kid is node:
                return i
        try:
            role, name = self.role(node), self.name(node)
            for i, kid in enumerate(kids):
                if kid is not None and self.role(kid) == role and self.name(kid) == name:
                    return i
        except Exception:
            return None
        return None

    def select_via_parent(self, node) -> int | None:
        """Move the parent list's Selection onto `node`: locate it with
        parent_child_index, CLEAR the selection that is there, then
        selectChild(index) on the parent. The clear is required:
        selectChild ADDS, so without clearSelection first successive
        clicks accumulate a multi-selection and "exactly one selected"
        can never become true. A raise in the clear does not abort the
        select; the selection_state readback tells the caller the truth.
        Returns the index selected; None when the lane does not exist or
        the select raises — the caller reports that loudly."""
        index = self.parent_child_index(node)
        if index is None:
            return None
        parent = self.parent(node)
        if parent is None:  # parent_child_index already answered, so this
            return None  # is a node that lost its parent mid-select
        try:
            selection_interface = parent.querySelection()
            clear = getattr(selection_interface, "clearSelection", None) or getattr(
                selection_interface, "clear_selection", None
            )
            if clear is not None:
                with contextlib.suppress(Exception):  # could not clear: the select continues
                    clear()
            accessor = (
                getattr(selection_interface, "selectChild", None)
                or selection_interface.select_child
            )
            accessor(index)
        except Exception:
            return None
        return index

    def selection_state(self, parent) -> int | None:
        """How many children the parent list's Selection interface reports
        selected right now — the readback that gates Return, since
        selectChild adds and only this read says whether the click left
        exactly one selection. nSelectedChildren as int; None — never a
        guess — when `parent` is None, exposes no Selection interface, or
        the read raises. 0 and several are honest answers here."""
        if parent is None:
            return None
        try:
            selection_interface = parent.querySelection()
        except Exception:
            return None
        if selection_interface is None:
            return None
        try:
            return int(self._selected_child_count(selection_interface))
        except Exception:
            return None

    def _extents(self, node) -> tuple[int, int, int, int]:

        component_interface = node.queryComponent()
        left, top, width, height = component_interface.getExtents(
            self._pyatspi_module.DESKTOP_COORDS
        )
        return int(left), int(top), int(width), int(height)

    def has_real_component_rect(self, node) -> bool | None:
        """The probe's capability probe, tri-state on purpose: None = this
        node has no Component interface, False = the read failed, else whether
        it has a real area. `rect()` is the walk's reader."""
        try:
            left, top, width, height = self._extents(node)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return (
            width > 0
            and height > 0
            and abs(left) < _SANITY_COORD_LIMIT
            and abs(top) < _SANITY_COORD_LIMIT
        )

    def rect(self, node) -> tuple[int, int, int, int] | None:
        """(x, y, w, h) for the visibility gate, or None when the node is not
        a Component or the read fails — no signal, and the gate then judges on
        states alone (`_on_screen_visibility_and_signal`)."""
        try:
            return self._extents(node)
        except Exception:
            return None

    def attributes(self, node) -> list[str]:
        """The Chromium tree wake: any GetAttributes call builds the
        renderer tree. Never raises — the poke is best-effort. A mapping
        comes back as "key:value" strings so a traced walk can read the
        values back (`trace["docs"]`)."""
        try:
            accessor = getattr(node, "getAttributes", None) or node.get_attributes
            raw = accessor()
            return (
                [f"{key}:{value}" for key, value in raw.items()]
                if hasattr(raw, "items")
                else list(raw or [])
            )
        except Exception:
            return []

    def states(self, node) -> frozenset[str]:
        """The four states this module ranks on, as a lowercase subset of
        {"active","focused","showing","visible"}. Empty means the node
        exposes no state set — never guess a window's rank.

        `get_state_set` is the accessor: gi and the gi-based pyatspi Fedora
        ships both expose it, while `getStates`/`queryState` do not exist
        there at all, and a wrong name caught per node became a silent
        empty set for every toolkit. Nothing is caught here: a failing
        read reaches the caller counted as empty, and the hub's self-test
        says so once the whole walk reads empty. The constants come from
        `state_constants()`, resolved once and loudly."""
        consts = self.state_constants()
        if not consts:
            return frozenset()
        state_set = node.get_state_set()
        if state_set is None:
            return frozenset()
        return frozenset(label for label, const in consts.items() if state_set.contains(const))

    def is_defunct(self, node) -> bool:
        """See `_is_defunct`: the dead bus entry answers this from cache."""
        const = _defunct_constant(self._pyatspi_module)
        if const is None:
            return False
        state_set = node.get_state_set()
        return bool(state_set is not None and state_set.contains(const))

    def app_liveness(self, desktop) -> list[bool] | None:
        """Per-desktop-child: can this app entry's accessibility tree be
        talked to at all? Answered by a time-bounded GetState against each
        app object, addressed from the registry's own children list —
        pyatspi's lazy accessors wait 15.01 s (measured) on an entry whose
        atk-bridge died at startup (the wayland xdg-desktop-portal case),
        which blows the helper's request budget through the whole walk.
        None means the a11y bus was unreachable and callers must fall
        back to `_is_defunct`. New entries are probed once; cached
        verdicts cost nothing."""
        if self._liveness_bus is False:
            return None
        try:
            from gi.repository import Gio, GLib
        except Exception:
            self._liveness_bus = False
            return None
        if self._liveness_bus is None:
            self._liveness_bus = _a11y_bus_connection()
            if self._liveness_bus is False or self._liveness_bus is None:
                self._liveness_bus = False
                _log("liveness: a11y bus unreachable — falling back to "
                     "per-node defunct checks")
                return None
        try:
            pairs = self._liveness_bus.call_sync(
                "org.a11y.atspi.Registry",
                _A11Y_ROOT_PATH,
                "org.a11y.atspi.Accessible",
                "GetChildren",
                GLib.Variant("()", ()),
                GLib.VariantType("(a(so))"),
                Gio.DBusCallFlags.NONE,
                _A11Y_PROBE_TIMEOUT_MS,
                None,
            ).unpack()[0]
        except Exception as e:
            _log(f"liveness: registry GetChildren failed ({e}) — falling back")
            return None
        todo = [(svc, path) for svc, path in pairs if svc not in self._liveness_cache]
        if todo:
            try:
                const = getattr(self._pyatspi_module, "STATE_DEFUNCT", None)
                defunct_bit = 1 << int(getattr(const, "value", const))
            except Exception:
                defunct_bit = 0
            verdicts = _probe_app_liveness(self._liveness_bus, defunct_bit, todo)
            for (svc, _path), alive in zip(todo, verdicts):
                self._liveness_cache[svc] = alive
        return [self._liveness_cache[svc] for svc, _path in pairs]

    def grab_focus(self, node) -> bool:
        """Component.grabFocus, when the node exposes one."""
        accessor = getattr(node, "grabFocus", None) or getattr(node, "grab_focus", None)
        if accessor is None:
            return False
        try:
            accessor()
            return True
        except Exception:
            return False


class GiBackend:
    """Fallback: GObject-introspection Atspi directly (what pyatspi wraps).
    Interfaces come back as None when unsupported."""

    client_name = "gi-Atspi"
    #: the typelib supplies the state constants directly
    states_api = "Atspi.StateType"

    def __init__(self) -> None:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        Atspi.init()
        self._atspi_module = Atspi
        #: see PyAtspiBackend.__init__ for the three probe states
        self._liveness_bus = None
        self._liveness_cache: dict[str, bool] = {}

    def desktop(self):
        return self._atspi_module.get_desktop(0)

    def name(self, node) -> str:
        return node.get_name() or ""

    def role(self, node) -> str:
        return node.get_role_name()

    def child_count(self, node) -> int:
        return node.get_child_count()

    def child(self, node, child_index):
        return node.get_child_at_index(child_index)

    def actions(self, node) -> list[str] | None:
        action_interface = node.get_action_iface()
        if action_interface is None:
            return None
        return [
            action_interface.get_action_name(i) or ""
            for i in range(action_interface.get_n_actions())
        ]

    def do_action(self, node, idx: int):
        return node.get_action_iface().do_action(idx)

    def parent(self, node):
        """The direct parent, or None when the read raises: the gi spelling
        of PyAtspiBackend.parent (the same bus accessor, snake-cased)."""
        try:
            return node.get_parent()
        except Exception:
            return None

    def selected_child_index(self, node) -> int | None:
        """See PyAtspiBackend.selected_child_index: the same judgement on the
        gi client, where an unsupported interface comes back as None from
        `get_selection_iface` instead of raising."""
        selection_interface = node.get_selection_iface()
        if selection_interface is None:
            return None
        try:
            if selection_interface.get_n_selected_children() != 1:
                return None
            selected = selection_interface.get_selected_child(0)
            if selected is None:
                return None
            pos = 0
            for child_index in range(self.child_count(node)):
                child = self.child(node, child_index)
                if self.role(child) != PAGE_TAB_ROLE:
                    continue
                if child == selected:
                    return pos
                pos += 1
        except Exception:
            return None
        return None

    def parent_child_index(self, node) -> int | None:
        """See PyAtspiBackend.parent_child_index: the same judgement on the
        gi client, where no parent or no Selection interface comes back as
        None from `get_parent` / `get_selection_iface` instead of raising."""
        parent = self.parent(node)
        try:
            if parent is None or parent.get_selection_iface() is None:
                return None
            kids = [self.child(parent, i) for i in range(self.child_count(parent))]
        except Exception:
            return None
        for i, kid in enumerate(kids):
            if kid is node or kid == node:
                return i
        try:
            role, name = self.role(node), self.name(node)
            for i, kid in enumerate(kids):
                if kid is not None and self.role(kid) == role and self.name(kid) == name:
                    return i
        except Exception:
            return None
        return None

    def select_via_parent(self, node) -> int | None:
        """See PyAtspiBackend.select_via_parent: locate `node` in the parent,
        CLEAR its selection (selectChild adds, so the clear is what makes
        the click the only selection; a raise there only means "could not
        clear"), then `select_child(index)` on the parent's Selection
        interface."""
        index = self.parent_child_index(node)
        if index is None:
            return None
        parent = self.parent(node)
        if parent is None:  # parent_child_index already answered, so this
            return None  # is a node that lost its parent mid-select
        try:
            selection_interface = parent.get_selection_iface()
            clear = getattr(selection_interface, "clearSelection", None) or getattr(
                selection_interface, "clear_selection", None
            )
            if clear is not None:
                with contextlib.suppress(Exception):  # could not clear: the select continues
                    clear()
            accessor = (
                getattr(selection_interface, "selectChild", None)
                or selection_interface.select_child
            )
            accessor(index)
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
            selection_interface = parent.get_selection_iface()
            if selection_interface is None:
                return None
            return int(selection_interface.get_n_selected_children())
        except Exception:
            return None

    def _extents(self, node) -> tuple[int, int, int, int]:
        component_interface = node.get_component_iface()
        if component_interface is None:
            raise NotImplementedError("no Component interface")
        extents = component_interface.get_extents(self._atspi_module.CoordType.SCREEN)
        if isinstance(extents, tuple):  # GI out-arg style: (bool, Rect)
            extents = extents[-1]
        return (int(extents.x), int(extents.y), int(extents.width), int(extents.height))

    def has_real_component_rect(self, node) -> bool | None:
        """See PyAtspiBackend.has_real_component_rect: None = no Component interface."""
        try:
            left, top, width, height = self._extents(node)
        except NotImplementedError:
            return None
        except Exception:
            return False
        return (
            width > 0
            and height > 0
            and abs(left) < _SANITY_COORD_LIMIT
            and abs(top) < _SANITY_COORD_LIMIT
        )

    def rect(self, node) -> tuple[int, int, int, int] | None:
        """See PyAtspiBackend.rect: the visibility gate's fallback signal."""
        try:
            return self._extents(node)
        except Exception:
            return None

    def attributes(self, node) -> list[str]:
        """See PyAtspiBackend.attributes: the same "key:value" strings either
        way, so a traced walk can read the values back."""
        try:
            raw = node.get_attributes()
            return (
                [f"{key}:{value}" for key, value in raw.items()]
                if hasattr(raw, "items")
                else list(raw or [])
            )
        except Exception:
            return []

    def states(self, node) -> frozenset[str]:
        """See PyAtspiBackend.states: the ranked subset of the node's state
        set, empty when the toolkit exposes none."""
        try:
            state_set = node.get_state_set()
            if state_set is None:
                return frozenset()
            state_type = self._atspi_module.StateType
            return frozenset(
                label
                for label, const in (
                    ("active", state_type.ACTIVE),
                    ("focused", state_type.FOCUSED),
                    ("showing", state_type.SHOWING),
                    ("visible", state_type.VISIBLE),
                )
                if state_set.contains(const)
            )
        except Exception:
            return frozenset()

    def is_defunct(self, node) -> bool:
        """See `_is_defunct`: the dead bus entry answers this from cache."""
        try:
            state_set = node.get_state_set()
            return bool(
                state_set is not None
                and state_set.contains(self._atspi_module.StateType.DEFUNCT)
            )
        except Exception:
            return False

    def app_liveness(self, desktop) -> list[bool] | None:
        """See PyAtspiBackend.app_liveness — same bounded probe, the DEFUNCT
        bit taken from the typelib the gi backend already holds."""
        if self._liveness_bus is False:
            return None
        try:
            from gi.repository import Gio, GLib
        except Exception:
            self._liveness_bus = False
            return None
        if self._liveness_bus is None:
            self._liveness_bus = _a11y_bus_connection()
            if self._liveness_bus is None:
                self._liveness_bus = False
                _log("liveness: a11y bus unreachable — falling back to "
                     "per-node defunct checks")
                return None
        try:
            pairs = self._liveness_bus.call_sync(
                "org.a11y.atspi.Registry",
                _A11Y_ROOT_PATH,
                "org.a11y.atspi.Accessible",
                "GetChildren",
                GLib.Variant("()", ()),
                GLib.VariantType("(a(so))"),
                Gio.DBusCallFlags.NONE,
                _A11Y_PROBE_TIMEOUT_MS,
                None,
            ).unpack()[0]
        except Exception as e:
            _log(f"liveness: registry GetChildren failed ({e}) — falling back")
            return None
        todo = [(svc, path) for svc, path in pairs if svc not in self._liveness_cache]
        if todo:
            try:
                defunct_bit = 1 << int(self._atspi_module.StateType.DEFUNCT.value)
            except Exception:
                defunct_bit = 0
            verdicts = _probe_app_liveness(self._liveness_bus, defunct_bit, todo)
            for (svc, _path), alive in zip(todo, verdicts):
                self._liveness_cache[svc] = alive
        return [self._liveness_cache[svc] for svc, _path in pairs]

    def grab_focus(self, node) -> bool:
        try:
            return bool(node.grab_focus())
        except Exception:
            return False


_BACKEND_CLASSES = (PyAtspiBackend, GiBackend)
#: module names whose presence means an AT-SPI client is importable
CLIENT_MODULES = ("pyatspi", "gi")


class AtspiClient(Protocol):
    """The AT-SPI client surface the hub walks and fires on: the accessors
    `PyAtspiBackend` and `GiBackend` expose (and a test fake implements).
    The node arguments are opaque live handles — the client library's own
    objects, None included, because the tree can die mid-call and every
    accessor answers rather than propagating."""

    def desktop(self) -> object: ...

    def child(self, node: object, child_index: int) -> object: ...

    def child_count(self, node: object) -> int: ...

    def is_defunct(self, node: object) -> bool:
        """True for an application entry whose app died (see `_is_defunct`)."""
        ...

    def app_liveness(self, desktop: object) -> list[bool] | None:
        """Per-desktop-child liveness from a bounded probe, or None when
        the client cannot answer (callers then fall back to `is_defunct`).
        """
        ...

    def name(self, node: object) -> str: ...

    def role(self, node: object) -> str: ...

    def actions(self, node: object) -> list[str] | None: ...

    def do_action(self, node: object, idx: int) -> object: ...

    def grab_focus(self, node: object) -> bool: ...

    def parent(self, node: object) -> object | None: ...

    def parent_child_index(self, node: object | None) -> int | None: ...

    def select_via_parent(self, node: object) -> int | None: ...

    def selection_state(self, parent: object | None) -> int | None: ...

    def rect(self, node: object | None) -> tuple[int, int, int, int] | None: ...


def make_backend(finder=importlib.util.find_spec) -> AtspiClient | None:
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
# config: [atspi] (the file search order lives in config.load_table)


@dataclass(slots=True)
class AtspiConfig:
    """The validated [atspi] table."""

    enabled: bool = True
    extra_destructive: tuple[str, ...] = ()
    aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def dangerous(self) -> re.Pattern[str]:
        """The blocklist regex in force: the built-in words plus
        `extra_destructive`, validated by `atspi_config` at load."""
        return build_dangerous_blocklist(self.extra_destructive)


def atspi_config(config_path: Path | None = None) -> AtspiConfig:
    """[atspi] validated: `enabled` a boolean (default true),
    `extra_destructive` a list of non-empty words (appended to the blocklist;
    a word that is not a valid regex raises), `aliases` a table
    alias = ["canonical", ...] merged over BUILTIN_ALIASES. Strict types, the
    same rule as every other table: a boolean is not a guess and a typo'd
    blocklist must not quietly stop blocking."""
    table = load_table("atspi", config_path)
    enabled = table.get("enabled", CONFIG_DEFAULTS["enabled"])
    if not isinstance(enabled, bool):
        raise ValueError(f"[atspi].enabled {enabled!r} is not a boolean")
    extra_raw = table.get("extra_destructive", [])
    if not isinstance(extra_raw, list):
        raise ValueError("[atspi].extra_destructive must be an array of strings (words to refuse)")
    extra: list[str] = []
    for word in extra_raw:
        if not isinstance(word, str) or not word.strip():
            raise ValueError(
                f"[atspi].extra_destructive entries must be non-empty strings, got {word!r}"
            )
        extra.append(word.strip())
    try:
        build_dangerous_blocklist(extra)
    except re.error as e:
        raise ValueError(f"[atspi].extra_destructive is not a usable blocklist: {e}") from e
    aliases = _parse_alias_table(table.get("aliases", {}))
    return AtspiConfig(enabled=enabled, extra_destructive=tuple(extra), aliases=aliases)


def _parse_alias_table(raw: object) -> dict[str, tuple[str, ...]]:

    if not isinstance(raw, dict):
        raise ValueError('[atspi].aliases must be a table of alias = ["name", ...] entries')
    out: dict[str, tuple[str, ...]] = {
        normalize(alias): tuple(value) for alias, value in BUILTIN_ALIASES.items()
    }
    for key, value in raw.items():
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not values:
            raise ValueError(
                f"[atspi].aliases.{key} must be a string or a non-empty array of strings"
            )
        names = []
        for name in values:
            if not isinstance(name, str) or not normalize(name):
                raise ValueError(f"[atspi].aliases.{key} entries must be strings, got {name!r}")
            norm = normalize(name)
            if norm not in names:
                names.append(norm)
        out[normalize(str(key))] = tuple(names)
    return out


def build_dangerous_blocklist(extra: Sequence[str] = ()) -> re.Pattern[str]:
    """The destructive-name blocklist: the probe's word list plus `extra`
    (config), word-bounded and case-insensitive. Raises re.error for a bad
    pattern so the config loader can name the key."""
    words = _DANGEROUS_WORDS
    if extra:
        words += "|" + "|".join(extra)
    return re.compile(rf"(?i)\b({words})\b")


def build_never_permit_blocklist() -> re.Pattern[str]:
    """The never-permit catalog: fixed, config cannot widen or narrow it —
    `[atspi].extra_destructive` words join the armable tier only. Same
    word-bounded, case-insensitive shape as the blocklist."""
    return re.compile(rf"(?i)\b({_NEVER_PERMIT_WORDS})\b")


def name_tier(name: str, dangerous: re.Pattern[str] | None = None) -> tuple[str, str]:
    """The pure tier classification of one element name:
    (TIER_NEVER | TIER_ARM | TIER_SAFE, matched word or ""). The catalog is
    searched first so an unrecoverable word is never confirmation material
    even though the blocklist matches it too. `dangerous` is the blocklist
    in force (`AtspiHub.dangerous()`), and None means no blocklist at all.

    The returned word is the matched text — the label the confirmation
    surface shows and the confirmation phrase is built from. Element names
    are the app's words and may be logged; the spoken query never enters
    here."""
    text = name or ""
    hit = build_never_permit_blocklist().search(text)
    if hit:
        return TIER_NEVER, hit.group(0)
    hit = dangerous.search(text) if dangerous is not None else None
    if hit:
        return TIER_ARM, hit.group(0)
    return TIER_SAFE, ""


def activation_readiness(
    config_path: Path | None = None, finder=importlib.util.find_spec
) -> tuple[bool, str]:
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


def _read_states_with_tally(backend, node) -> frozenset[str]:

    accessor = getattr(backend, "states", None)
    if accessor is None:
        return frozenset()
    try:
        out = frozenset(accessor(node) or ())
    except Exception:
        _tally_atspi_state_reads(backend, empty=True)
        return frozenset()
    _tally_atspi_state_reads(backend, empty=not out)
    return out


def _tally_atspi_state_reads(backend, empty: bool) -> None:

    try:
        backend.states_reads = getattr(backend, "states_reads", 0) + 1
        backend.states_empty = getattr(backend, "states_empty", 0) + (1 if empty else 0)
    except Exception:
        pass


def _app_active_state_rank(backend, app) -> int:

    if _read_states_with_tally(backend, app) & ACTIVE_STATES:
        return 1
    try:
        windows = backend.child_count(app)
    except Exception:
        return 0
    for window_index in range(windows):
        try:
            if _read_states_with_tally(backend, backend.child(app, window_index)) & ACTIVE_STATES:
                return 1
        except Exception:
            continue
    return 0


# How many resolution candidates the debug trace keeps (an ambiguity
# report shows three; ten is enough to see what the ladder was choosing between).
_TRACE_MATCHES = 10

# ---------------------------------------------------------------------------
# resolution


def _candidate_pick_reason(total: int, best: int, score: int) -> str:

    if total == 1:
        return "only"
    if best and score != best:
        return "background"
    return "active-state" if best else "no-states-fallback"


def query_carries_tab_role_word(query: str) -> bool:
    """True when the spoken phrase carries the tab role word ('click tab
    <name>') — the phrasing that skips the destructive-name guard for a
    page tab."""
    return PAGE_TAB_ROLE in _split_off_role_words(query)[1]


def _split_off_role_words(query: str) -> tuple[str, tuple[str, ...]]:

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
            # "button": Gecko's web-button role is in the pool too.
            allowed += ["push button", "toggle button", "button"]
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
        else:  # item / cell
            allowed += ["list item", "table cell", "menu item"]
    return " ".join(rest), tuple(dict.fromkeys(allowed))


def resolve(
    nodes: Sequence[UINode],
    query: str,
    aliases: Mapping[str, Sequence[str]] = {},
    trace: dict[str, object] | None = None,
) -> list[UINode]:
    """Rank `nodes` for the spoken `query`; best first, [] for no match.

    Deterministic ladder, first non-empty rung wins: 1 exact name; 2 exact
    after normalize() ("save as" finds `Save As…`); 3 name starts with the
    query; 4 every query word appears in the name, any order; 5 difflib
    close matches at 0.8.

    Role words ("button", "menu") filter the candidate pool, not the name.
    The filter prefers the role; resolve retries the full pool when the
    filtered one is empty, because role words appear inside real widget
    names ("New Tab"). Aliases are tried after role-filtering: the first
    canonical name that answers decides. Identical name+role pairs are
    de-duplicated, keeping the first.

    `trace` (opt-in; see AtspiHub.interactive) is written, never read; it
    records the query, the normalized key, the answering alias, the rung,
    the role filter, and the top candidates. Passing it cannot change the
    answer."""
    key = normalize(query)
    if trace is not None:
        trace.update(
            {
                "query": query,
                "normalized": key,
                "alias": None,
                "rung": 0,
                "role_filter": None,
                "matches": [],
            }
        )
    if not key:
        return []
    role_query, roles = _split_off_role_words(key)
    base = role_query or key
    filtered = [node for node in nodes if not roles or node.role in roles]
    if not role_query:
        # The query named a role and nothing else ("button"): the role filter
        # IS the answer — every button, deduplicated, and the caller decides
        # whether that is one element or an ambiguity report.
        only = _dedupe(filtered)
        if trace is not None:
            trace.update(
                {
                    "role_filter": _key_words_not_in_role_query(key, role_query),
                    "matches": [_trace_match_row(node) for node in only[:_TRACE_MATCHES]],
                }
            )
        return only
    queries = [base]
    for probe in dict.fromkeys((base, key)):
        for alias, names in (aliases or {}).items():
            if normalize(alias) == probe:
                queries += [normalize(canonical_name) for canonical_name in names]
    for candidate_query in dict.fromkeys(queries):
        # Role-filtered first; the full pool second, so a role word that is
        # really part of the name ("new tab") still resolves.
        pools = [filtered]
        if roles and len(filtered) != len(nodes):
            pools.append(list(nodes))
        for pool in pools:
            rung, hit = _best_match_rung_and_nodes(pool, candidate_query)
            if not hit:
                continue
            out = _dedupe(hit)
            if trace is not None:
                trace.update(
                    {
                        "rung": rung,
                        "role_filter": _key_words_not_in_role_query(key, role_query),
                        "alias": (candidate_query if candidate_query not in (base, key) else None),
                        "matches": [_trace_match_row(node) for node in out[:_TRACE_MATCHES]],
                    }
                )
            return out
    return []


def _trace_match_row(node: UINode) -> dict[str, str]:

    return {"name": node.name or "<unnamed>", "role": node.role, "path": node.path}


def _best_match_rung_and_nodes(pool: Sequence[UINode], key: str) -> tuple[int, list[UINode]]:

    named = [(node, normalize(node.name)) for node in pool]
    if not named:
        return 0, []
    exact_name = [node for node in pool if node.name == key]
    if exact_name:
        return 1, exact_name
    exact = [node for node, normalized_name in named if normalized_name == key]
    if exact:
        return 2, exact
    prefix = [node for node, normalized_name in named if normalized_name.startswith(key)]
    if prefix:
        return 3, prefix
    words = key.split()
    tokens = [
        node
        for node, normalized_name in named
        if all(word in normalized_name.split() for word in words)
    ]
    if tokens:
        return 4, tokens
    close = set(
        get_close_matches(
            key, [normalized_name for _node, normalized_name in named], n=len(named), cutoff=0.8
        )
    )
    return (
        (5, [node for node, normalized_name in named if normalized_name in close])
        if close
        else (0, [])
    )


def _key_words_not_in_role_query(key: str, role_query: str) -> str | None:

    rest = set((role_query or "").split())
    words = [word for word in key.split() if word not in rest]
    return " ".join(words) if words else None


def _dedupe(nodes: Sequence[UINode]) -> list[UINode]:
    out: list[UINode] = []
    seen: set[tuple[str, str]] = set()
    for node in nodes:
        ident = (normalize(node.name), node.role)
        if ident in seen:
            continue
        seen.add(ident)
        out.append(node)
    return out


# How long a refresh of the active-window title is remembered before the hub
# would ask KWin again (the refresh re-loads a KWin script: correct to do once
# after a mismatch, wrong to do per utterance).
TITLE_REFRESH_S = 30.0


def _frame_title_matches_active_title(frame_name: str, active_title: str) -> bool:
    # Both sides are title-bar strings and frame names come truncated to 48
    # characters, so the test is prefix equality of the SHORTER normalized
    # string; normalizing drops case and punctuation.
    have, want = normalize(frame_name or ""), normalize(active_title or "")
    if not have or not want:
        return False
    short, long_ = (have, want) if len(have) <= len(want) else (want, have)
    return long_.startswith(short)


def _attribute_value(attrs: object, key: str) -> str:
    # Both clients hand back "key:value" strings; the value keeps its own
    # colons, so a URL survives the split. "" when the key is not there.
    want = key.lower()
    if not attrs:
        return ""
    try:
        if isinstance(attrs, Mapping):
            pairs: list[Sequence[object]] = list(attrs.items())
        elif isinstance(attrs, Iterable):
            pairs = [str(attr_entry).split(":", 1) for attr_entry in attrs]
        else:
            return ""  # a truthy non-iterable answers nothing, like a raising read
    except Exception:
        return ""
    for pair in pairs:
        attr_key, attr_value = pair if len(pair) == _ATTR_PAIR_LEN else (pair[0], "")
        if str(attr_key).strip().lower() == want:
            return str(attr_value).strip()
    return ""


def _document_info(backend, node, role: str) -> dict[str, str]:

    try:
        attrs = backend.attributes(node)
    except Exception:
        attrs = None
    try:
        name = (backend.name(node) or "").strip()[:48]
    except Exception:
        name = ""
    return {
        "role": role,
        "uri": _attribute_value(attrs, "url") or _attribute_value(attrs, "URI"),
        "name": name,
    }


def _on_screen_visibility_and_signal(backend, node) -> tuple[bool | None, str]:

    shown = _read_states_with_tally(backend, node)
    if shown:
        return shown >= SHOWN_STATES, "states"
    read_rect = getattr(backend, "rect", None)
    if read_rect is None:
        return None, ""
    try:
        area = read_rect(node)
    except Exception:
        return None, ""
    if area is None:
        return None, ""
    _left, _top, width, height = area
    return (width > 0 and height > 0), "rect"


def _containment_of_rect_in_window(
    rect: tuple[int, int, int, int] | None, box: tuple[int, int, int, int]
) -> str:

    if rect is None:
        return "null"
    left, top, width, height = rect
    box_left, box_top, box_width, box_height = box
    if (
        left >= box_left
        and top >= box_top
        and left + width <= box_left + box_width
        and top + height <= box_top + box_height
    ):
        return "inside"
    if (
        left < box_left + box_width
        and left + width > box_left
        and top < box_top + box_height
        and top + height > box_top
    ):
        return "partial"
    return "outside"


def _window_rect(backend, window) -> tuple[int, int, int, int] | None:

    read_rect = getattr(backend, "rect", None)
    if read_rect is None:
        return None
    try:
        box = read_rect(window)
    except Exception:
        return None
    if box is None:
        return None
    _left, _top, width, height = box
    if width <= 0 or height <= 0:
        return None
    return box


#: how many of a parent's children the strip scan reads: Qt lists the
#: strip at index 1 behind the layered pane, Gecko at index 0 of the tool
#: bar — four is the honest ceiling, paid at most once per parent per walk.
_STRIP_SCAN = 4
#: the child-count ceiling for a tab stack: a page count beyond this is
#: not a tab page — a 500-row list would pay the strip probe for nothing
#: on every pop.
_MAX_TAB_PAGES = 64
#: a page-tab strip needs at least two tabs to be a stack at all
_MIN_TAB_COUNT = 2


def _page_trace_row(backend, node, walked: bool, reason: str, named_by=None) -> PageRow:

    try:
        name = (backend.name(node if named_by is None else named_by) or "").strip()[:48]
    except Exception:
        name = ""
    return {
        "name": name,
        "states": sorted(_read_states_with_tally(backend, node)),
        "walked": walked,
        "reason": reason,
    }


def _page_tab_children(backend, tab_list) -> list[object]:

    try:
        kids = backend.child_count(tab_list)
    except Exception:
        kids = 0
    tabs = []
    for child_index in range(kids):
        try:
            kid = backend.child(tab_list, child_index)
            if backend.role(kid) == PAGE_TAB_ROLE:
                tabs.append(kid)
        except Exception:
            continue
    return tabs


def _page_tab_list_index_and_child(
    backend, parent, cache: dict[tuple[int, object], tuple[int, object] | None]
) -> tuple[int, object] | None:

    key = (id(parent), parent)
    if key in cache:  # cached answer, None included
        return cache[key]
    found = None
    try:
        kids = backend.child_count(parent)
    except Exception:
        kids = 0
    for child_index in range(min(kids, _STRIP_SCAN)):
        try:
            kid = backend.child(parent, child_index)
            if backend.role(kid) == PAGE_TAB_LIST_ROLE:
                found = (child_index, kid)
                break
        except Exception:
            continue
    cache[key] = found
    return found


def _pages_to_skip_by_selected_tab(
    backend, tab_list, container, tabs: Sequence[object], pages: list[PageRow] | None
) -> tuple[str, frozenset[int] | None]:
    # QStackedLayout keeps hidden pages laid out inside the window's box,
    # so neither the states nor the box gate reaches them: the structure
    # is the only truth (child i is tab i's content, the strip's Selection
    # interface names the active tab). "no-selection" means the active tab
    # is unknown and no page may be pruned.
    n_tabs = len(tabs)
    read_sel = getattr(backend, "selected_child_index", None)
    pos = read_sel(tab_list) if read_sel is not None else None
    if pos is None or not 0 <= pos < n_tabs:
        if pages is not None:
            pages.append(_page_trace_row(backend, tab_list, False, "no-selection"))
        return "no-selection", None
    if pages is not None:
        for tab_index, tab in enumerate(tabs):
            try:
                page = backend.child(container, tab_index)
            except Exception:
                continue  # the child vanished mid-walk
            pages.append(
                _page_trace_row(
                    backend,
                    page,
                    tab_index == pos,
                    "selected-tab" if tab_index == pos else "off-tab",
                    named_by=tab,
                )
            )
    return ("judged", frozenset(j for j in range(n_tabs) if j != pos))


@dataclass(slots=True)
class _GateCount:
    docs_hidden: int = 0
    docs_unjudged: int = 0
    menus_closed: int = 0
    out_of_view: int = 0  # nodes culled as fully off the box
    rects_unjudged: int = 0  # node rects that did not answer
    unplaced: int = 0  # rects answering a negative extent
    boxes_unjudged: int = 0  # windows with no usable own box
    off_tabs: int = 0  # hidden-tab pages pruned
    tabs_unjudged: int = 0  # tab strips the axis could not judge
    by_states: int = 0
    by_rect: int = 0

    def record_judgement(self, signal: str, hidden: bool, document: bool) -> None:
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

    def prune_counts(self) -> dict[str, int]:
        return {
            "docs_hidden": self.docs_hidden,
            "docs_unjudged": self.docs_unjudged,
            "menus_closed": self.menus_closed,
            "out_of_view": self.out_of_view,
            "rects_unjudged": self.rects_unjudged,
            "unplaced": self.unplaced,
            "boxes_unjudged": self.boxes_unjudged,
            "off_tabs": self.off_tabs,
            "tabs_unjudged": self.tabs_unjudged,
        }

    def judging_signal(self) -> str:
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
# the derived state plane: one recalc pipeline, two-valued capture state
# ---------------------------------------------------------------------------

#: a11y-bus change signals arrive in bursts — one focus move is a dozen
#: signals — and the pipeline answers a burst with ONE walk, started once the
#: tree stopped changing. `debounce` is the docs' trailing-edge coalescer:
#: "Ignores values from an observable sequence which are followed by another
#: value before duetime" (reactivex.operators.debounce, docs "Filtering
#: Observables"). The other time operator of the installed library,
#: `throttle_first`, "emits only the first item ... during sequential time
#: windows" — it would start the walk on the FIRST signal of a burst, while
#: the toolkit is still moving focus, and re-arm on a fixed window instead of
#: on the burst.
RECALC_DEBOUNCE_S = 0.15

#: the producer's liveness schedule: the IsEnabled write, the health read, and
#: the probe walk that heals a tree which answered empty
LIVENESS_PERIOD_S = 20.0

#: a change listener that has heard nothing this long is named on the health
#: stream instead of leaving a dead lane silent
STATE_SILENCE_REPORT_S = 30.0

#: the health answers: `alive` walked a tree and heard the bus, `degraded` can
#: answer but something is wrong (empty tree, silent listener, helper
#: restarted), `dead` cannot answer at all (disabled, no client, helper gone)
HEALTH_ALIVE = "alive"
HEALTH_DEGRADED = "degraded"
HEALTH_DEAD = "dead"

#: the two legs of the one request stream; every walk in the daemon starts
#: here and nowhere else. Reads are pure consumption: nothing a command does
#: can ask this stream for a walk.
RECALC_ON_CHANGE = "change"
RECALC_ON_LIVENESS = "liveness"

#: the change events this listener registers. The registry delivers only what
#: a connection asked for, so the state-changed events are named by detail:
#: the bare "object:state-changed" is every state of every object, which on a
#: Gecko page is a firehose that never stops.
A11Y_CHANGE_EVENTS = (
    "focus:",  # the focused object moved (AT-SPI's own focus event)
    "object:state-changed:focused",
    "object:state-changed:selected",  # a row or tab became the selection
    "object:state-changed:expanded",  # a tree, combo or menu opened
    "object:children-changed",  # children appeared or went away
)


@dataclass(frozen=True, slots=True)
class AtspiSnapshot:
    """One completed walk of the state producer: the walked tree and the
    stamps of the walk that produced it.

    Every instance is an answer — there is no "nothing walked yet"
    snapshot; the capture stream starts `AtspiPending`. `walked_at` is the
    monotonic instant the walk began, so a consumer can name the age of the
    tree it acted on.
    """

    app: str | None = None
    title: str | None = None
    nodes: tuple[UINode, ...] = ()
    frames: tuple[FrameRow, ...] = ()
    trace: Mapping[str, object] = field(default_factory=dict)
    walked_at: float = 0.0
    error: str = ""

    def answers(self, app_name: str | None, title: str | None) -> bool:
        """Whether this snapshot is a tree reference for this key."""
        return bool(self.app == app_name and self.title == title)


@dataclass(frozen=True, slots=True)
class AtspiPending:
    """The capture's first value, and its value from the instant a change is
    observed until a walk completes with no unhandled change after it. An
    ATSPI-dependent command that arrives now is cancelled outright: the tree
    the producer holds predates the newest observed change, and the walk that
    will answer it is already on the lane."""


@dataclass(frozen=True, slots=True)
class AtspiValid:
    """A walk completed with no unhandled change at its completion; this is
    the tree as the screen looked then. Consumers take `snapshot` and read
    nothing further — the read itself never asks the producer for anything."""

    snapshot: AtspiSnapshot


#: The capture contract's whole vocabulary: two values, never a third.
#: Freshness is stream order — the newest edge on the lane wins — never
#: watermark arithmetic over observed-change counts.
type AtspiState = AtspiPending | AtspiValid


def _fold_capture(_current: AtspiState, edge: AtspiState) -> AtspiState:
    """The capture reducer, one fold per edge (`scan` runs it over the edge
    stream, docs "Transforming Observables"): a change edge is PENDING, a
    walk-published edge is VALID(snapshot) exactly when that walk ended with
    no unhandled change after it — the publish side makes that decision
    (`AtspiHub._publish`), where the walk's own completion is the newest
    fact. The fold therefore needs no memory and no counts: the newest edge
    is the newest truth, and the stream is the state."""
    return edge


@dataclass(frozen=True, slots=True)
class AtspiHealth:
    """What the producer knows about its own lane, published so no consumer
    has to read silence: an empty tree or a dead child surfaces here as
    `degraded`/`dead` with the reason, not as a per-command verdict."""

    state: str = HEALTH_DEAD
    reason: str = ""


class SignalSource(Protocol):
    """What `AtspiHub.start` owns: the trigger publisher whose lifecycle the
    producer holds. `A11yChangeSignals` is the production one; a test injects
    its own publisher, or calls `note_change` directly and passes nothing."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


class A11yChangeSignals:
    """The a11y-bus half of the producer's trigger source.

    `sink` gets one call per change event, with the event name, on this
    listener's own loop thread: the stream owns the timing, so the listener
    keeps no state and reads nothing off the tree. Reading the tree is the
    child's job — libatspi aborts, and this connection stays on the daemon's
    side of that barrier.

    The handshake is the one the paste gate's focus listener proved on this
    box (focusgate.py): the session bus names the a11y bus, an unfiltered
    `type='signal'` match rule (a filtered rule passes Gecko's signals but
    the Qt/GTK bridges' events never arrive for a late connection), then
    RegisterEvent per event name.
    """

    def __init__(
        self,
        sink: Callable[[str], None],
        *,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._sink = sink
        self._log_line = log or _log
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_requested: asyncio.Event | None = None
        self._error = ""
        self._accepted: list[str] = []
        self.events_seen = 0
        self.registered_at = 0.0

    @property
    def error(self) -> str:
        """Why no change events can arrive ("" when the listener is up)."""
        return self._error

    def start(self) -> None:
        """Spawn the loop thread. Never blocks on the bus: the health stream
        reports the lane's state while the connection is still arriving."""
        if _dbus_import_error is not None:
            self._error = f"no dbus client ({_dbus_import_error})"
            self._log_line(f"atspi state: {self._error} — no change events")
            return
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="atspi-change-signals", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """End the loop thread (idempotent)."""
        loop, stop = self._loop, self._stop_requested
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(5.0)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._serve())
        except Exception as e:  # the bus died mid-run: the health stream says so
            self._error = f"change listener died ({e.__class__.__name__}: {e})"
            self._log_line(f"atspi state: {self._error}")
        finally:
            loop.close()

    async def _serve(self) -> None:
        address = await self._a11y_bus_address()
        bus = await MessageBus(bus_address=address).connect()
        await bus.call(
            _bus_method_call(
                "org.freedesktop.DBus",
                "AddMatch",
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "s",
                ["type='signal'"],
            )
        )
        bus.add_message_handler(self._on_message)
        for event in A11Y_CHANGE_EVENTS:
            reply = await bus.call(
                _bus_method_call(
                    _REGISTRY_INTERFACE,
                    "RegisterEvent",
                    _REGISTRY_SERVICE,
                    _REGISTRY_PATH,
                    "sas",
                    [event, [], ""],
                )
            )
            if reply is not None and reply.message_type == MessageType.ERROR:
                # One refused event costs one trigger leg, not the lane.
                self._log_line(f"atspi state: RegisterEvent({event!r}) refused")
                continue
            self._accepted.append(event)
        if not self._accepted:
            self._error = "the accessibility registry refused every change event"
            self._log_line(f"atspi state: {self._error}")
            return
        self._error = ""
        self.registered_at = time.monotonic()
        self._log_line(
            f"atspi state: listening ({len(self._accepted)}/{len(A11Y_CHANGE_EVENTS)} "
            "change events registered)"
        )
        self._stop_requested = asyncio.Event()
        await self._stop_requested.wait()
        with contextlib.suppress(OSError):  # already-dead connection
            bus.disconnect()

    async def _a11y_bus_address(self) -> str:
        session = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            reply = await asyncio.wait_for(
                session.call(
                    _bus_method_call(
                        _A11Y_BUS_INTERFACE,
                        "GetAddress",
                        _A11Y_BUS_SERVICE,
                        _A11Y_BUS_PATH,
                    )
                ),
                5.0,
            )
        finally:
            with contextlib.suppress(OSError):
                session.disconnect()
        return str(reply.body[0])

    def _on_message(self, msg: Message) -> None:
        if msg.message_type != MessageType.SIGNAL or not msg.body:
            return
        if msg.member == "StateChanged":
            # Two emit shapes on the wire: the Qt bridge leads with the state
            # name, the atk bridge with the category (focusgate parses both).
            # The registered details are the whole accepted set, so anything
            # else is a state the tree can change without the screen changing.
            state = _change_state_name(msg.body)
            if state is None:
                return
            self._publish(f"object:state-changed:{state}")
            return
        if msg.member in ("ChildrenChanged", "Focus"):
            # Both mean "the tree the speaker sees moved"; neither is parsed,
            # so a bridge with its own body shape still counts as a change.
            self._publish(msg.member.lower())

    def _publish(self, reason: str) -> None:
        self.events_seen += 1
        self._sink(reason)


#: how many leading body entries are searched for the state name: the Qt
#: bridge leads with the name, the atk bridge leads with the category
#: (focusgate.py's `_on_message` reads both shapes)
_STATE_NAME_SLOTS = 2


def _change_state_name(body: Sequence[object]) -> str | None:
    """The state name a StateChanged body carries, or None when the signal is
    not one of `A11Y_CHANGE_EVENTS`' details."""
    for word in body[:_STATE_NAME_SLOTS]:
        if isinstance(word, str) and f"object:state-changed:{word}" in A11Y_CHANGE_EVENTS:
            return word
    return None


def _bus_method_call(
    interface: str, member: str, destination: str, path: str, signature: str = "", body=()
):
    return Message(
        message_type=MessageType.METHOD_CALL,
        destination=destination,
        path=path,
        interface=interface,
        member=member,
        signature=signature or None,
        body=list(body),
    )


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
    argv = [sys.executable, "-m", "linux_voice_access.atspi_host"]
    if config_path is not None:
        argv += ["--config", str(config_path)]
    return argv


def _helper_exit_detail(return_code: int | None) -> str:

    if return_code is None:
        return "the AT-SPI helper stopped answering"
    if return_code < 0:
        return f"the AT-SPI helper died on signal {-return_code}"
    return f"the AT-SPI helper exited with code {return_code}"


class HelperDownError(Exception):
    """The AT-SPI child died or stopped answering — the hub restarts it once."""


class HelperRequest(TypedDict, total=False):
    """One request line to the AT-SPI child, as `linux_voice_access.atspi_host`
    parses it. The server side reads every field defensively (`_as_int`,
    `_as_float`, `.get`), so all keys are optional on the wire; `id` is the
    request number the answer repeats, `op` selects the handler."""

    id: int
    op: str
    node: str
    app: str | None
    cap: int
    budget: float
    trace: bool
    active_title: str | None
    verb: str | None
    tab_qualified: bool
    bypass_name_guard: bool


class HelperResponse(TypedDict, total=False):
    """One answer line from the AT-SPI child, per the protocol documented
    on `linux_voice_access.atspi_host`: every answer carries `id` and `ok`; failures
    add `error`/`detail`; each op adds its own keys. A reader must treat
    every key as absent — a killed helper's last line is skipped by id."""

    id: int | None
    ok: bool
    backend: str | None
    reason: str
    error: str
    detail: str
    nodes: list[WireNode]
    frames: list[FrameRow]
    trace: dict[str, object]
    focused: bool
    count: int | None
    name: str | None
    role: str | None
    action: str
    index: int | None


def _rect_from_wire(rect: Sequence[int] | None) -> tuple[int, int, int, int] | None:
    # A wire rect is the (x, y, w, h) four the child's rect() returned.
    # A missing or empty answer is "no rect" exactly like the sender's
    # None; a wrong-length answer can only come from a broken helper, and
    # raising here beats walking malformed geometry downstream.
    if not rect:
        return None
    x, y, width, height = rect
    return (x, y, width, height)


class _HelperChannel:
    # A reader thread owns the child's stdout so a request can time out
    # without stranding the pipe; each response carries the request id, so a
    # late answer to a killed helper's request is skipped.

    def __init__(
        self,
        popen=subprocess.Popen,
        timeout_s: float = HELPER_TIMEOUT_S,
        argv: Sequence[str] | None = None,
    ) -> None:
        self._popen = popen
        self._timeout_s = timeout_s
        self._argv = list(argv) if argv is not None else helper_argv()
        self._proc: subprocess.Popen[str] | None = None
        # A live queue from construction: `start()` replaces it with a fresh
        # one per child, so readers never juggle a None queue.
        self._answers: queue.Queue[HelperResponse | None] = queue.Queue()
        self._seq = 0

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        """Spawn the child. Its stderr is inherited, so a native crash or one of
        the helper's own lines lands in the daemon's journal, not in the
        protocol."""
        self._answers = queue.Queue()
        try:
            self._proc = self._popen(
                list(self._argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except OSError as e:
            raise HelperDownError(
                f"could not start the AT-SPI helper ({e.__class__.__name__}: {e})"
            ) from e
        threading.Thread(
            target=self._pump_helper_stdout, name="atspi-helper-reader", daemon=True
        ).start()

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
            with contextlib.suppress(Exception):  # child already reaped: nothing left to kill
                proc.kill()

    def _pump_helper_stdout(self) -> None:

        answers = self._answers
        proc = self._proc
        stream = proc.stdout if proc is not None else None
        try:
            if stream is not None:
                for line in stream:
                    try:
                        answers.put(json.loads(line))
                    except ValueError:
                        answers.put(
                            {
                                "id": None,
                                "ok": False,
                                "error": f"unparseable helper reply: {line[:80]}",
                            }
                        )
        except Exception:
            pass
        answers.put(None)  # EOF / closed pipe

    # -- one round trip ----------------------------------------------------
    def request(self, operation: str, **fields: object) -> HelperResponse:
        if self._proc is None:
            self.start()
            proc = self._proc
            assert proc is not None  # start() sets it, or raises HelperDownError
        else:
            proc = self._proc
            if proc.poll() is not None:
                # Spotted before the write: same story as losing it mid-request,
                # so it is reported the same way and the caller restarts once.
                raise HelperDownError(_helper_exit_detail(proc.poll()))
        self._seq += 1
        sid = self._seq
        stdin = proc.stdin
        assert stdin is not None  # start() always attaches stdin=PIPE
        try:
            stdin.write(json.dumps({"id": sid, "op": operation, **fields}) + "\n")
            stdin.flush()
        except (OSError, ValueError) as e:
            raise HelperDownError(
                f"the AT-SPI helper closed its input ({e.__class__.__name__})"
            ) from e
        deadline = time.monotonic() + self._timeout_s
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise HelperDownError(
                    f"{_helper_exit_detail(proc.poll())} "
                    f"before answering {operation!r} within "
                    f"{self._timeout_s:g} s"
                )
            try:
                answer = self._answers.get(timeout=left)
            except queue.Empty:
                raise HelperDownError(
                    f"{_helper_exit_detail(proc.poll())} "
                    f"before answering {operation!r} within "
                    f"{self._timeout_s:g} s"
                ) from None
            if answer is None:
                raise HelperDownError(_helper_exit_detail(proc.poll()))
            if answer.get("id") == sid:
                return answer
            # An answer to an earlier request: this child outlived that caller's
            # patience, or a restart left it queued. Skip it, never misfile it.


class AtspiHub:
    """One AT-SPI connection, and the only thing in the daemon that walks it.

    Two halves. The walk half (`interactive`, `activate`, `focus`) answers one
    request against one tree; the state producer (`start`, `capture_state`,
    `health`) keeps the answer to "what does the screen look like now" warm —
    the a11y bus says something changed, the producer debounces the burst,
    walks once, publishes. The producer's contract is a two-valued
    `AtspiState` on a BehaviorSubject (`capture_state`): `AtspiPending` from
    the instant a change is observed until a walk completes with no unhandled
    change after it, `AtspiValid(snapshot)` when such a walk completes.
    Reads are pure consumption: a consumer takes `capture_state.value`, acts
    on a VALID snapshot, or cancels on PENDING — a read never publishes,
    never waits, and never asks for a walk. Freshness is stream order on the
    lane, never arithmetic over change counts. The walk half has one entry
    point, so the recalc budget is one walk in flight, no queue.

    `backend` is the injected-seam parameter (a fake node-tree backend in
    tests), and it decides where the client library runs: with a backend the
    hub walks IN THIS process, with None it becomes the client of a child
    process (`linux_voice_access/atspi_host.py`) that owns pyatspi/gi and therefore
    absorbs native crashes. Either way the public API is the same, and
    merely constructing the hub imports nothing and starts no thread.
    `sleeper` and `runner` are the headless seams for the Chromium wake wait
    and the enablement write; `popen` is the seam for the child; `scheduler`
    is the seam for the producer's recalc lane."""

    def __init__(
        self,
        backend: AtspiClient | None = None,
        *,
        config_path: Path | None = None,
        runner=subprocess.run,
        sleeper=time.sleep,
        cap: int = WALK_CAP,
        budget_s: float = WALK_BUDGET_S,
        popen=subprocess.Popen,
        helper_timeout_s: float = HELPER_TIMEOUT_S,
        title_refresher: Callable[[], str | None] | None = None,
        focus_reader: Callable[[], tuple[str | None, str | None]] | None = None,
        scheduler: EventLoopScheduler | None = None,
        debounce_s: float = RECALC_DEBOUNCE_S,
        liveness_period_s: float = LIVENESS_PERIOD_S,
    ) -> None:
        if _reactivex_import_error is not None:  # pragma: no cover - guest box
            raise RuntimeError(
                "the AT-SPI state producer needs the reactivex package "
                f"({_reactivex_import_error}) — install it in the interpreter "
                "that runs the daemon or the AT-SPI child"
            )
        from .lane import named_lane  # producer plumbing only: importing the

        # module must not drag the scheduler library in (the guest's system
        # python runs the reader helpers without it)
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
        # -- the state producer: one recalc pipeline, one capture value
        #: the focused app/window the producer follows; the last key stands
        #: as the fallback when the reader does not answer
        self._focus_reader = focus_reader
        self._key: tuple[str | None, str | None] = (None, None)
        self._lane = scheduler or named_lane("atspi-state")
        self._debounce_s = debounce_s
        self._liveness_period_s = liveness_period_s
        #: a change with no walk behind it: set by a signal and by the
        #: liveness probe, cleared as a walk begins. Scheduling only — the
        #: capture value answers with it, never through it.
        self._dirty = True
        #: the last published walk, None until the first one lands
        self._last: AtspiSnapshot | None = None
        #: change edges: the listener's four signal families, the liveness
        #: probe's findings, and a test's own nudge all arrive as `note_change`
        self._changes: Subject[None] = Subject()
        #: walk-published edges: `AtspiPending()` when the walk ended with a
        #: change still unhandled, `AtspiValid(snapshot)` when it did not
        self._walk_edges: Subject[AtspiState] = Subject()
        self._recalc_requests: Subject[str] = Subject()
        self._stop_signal: Subject[bool] = Subject()
        #: the producer's whole answer, written only on the hub lane (and by
        #: `note_change` at the instant a change is observed — see there)
        self._capture_state: BehaviorSubject[AtspiState] = BehaviorSubject(AtspiPending())
        self._health: BehaviorSubject[AtspiHealth] = BehaviorSubject(
            AtspiHealth(reason="the state producer has not started")
        )
        #: the walk lane, the capture reducer's subscription, the change
        #: listener, and whether `stop` ran
        self._pipeline: DisposableBase | None = None
        self._capture: DisposableBase | None = None
        self._signals: SignalSource | None = None
        self._liveness_source: Observable[str] | None = None
        self._stopped = False

    # -- the state producer ---------------------------------------------------

    @property
    def capture_state(self) -> BehaviorSubject[AtspiState]:
        """The capture contract's stream and current value: PENDING or
        VALID(snapshot), never a third value, never a watermark. A state
        kind (reactivex.subject.BehaviorSubject), so a late subscriber —
        and every pure `capture_state.value` read, the door the consumers
        use — sees what IS instead of waiting for the next change. Only the
        hub lane writes it."""
        return self._capture_state

    @property
    def health(self) -> Observable[AtspiHealth]:
        """The producer's report on its own lane — alive, degraded (empty
        tree, silent listener, helper restarted), or dead (disabled, no
        client). `distinct_until_changed` (docs "Filtering Observables") so a
        subscriber wakes on a transition, not on every walk."""
        return self._health.pipe(op.distinct_until_changed())

    def start(self, signals: SignalSource | None = None, *, liveness: bool = True) -> None:
        """Run this hub as the daemon's state producer: subscribe the recalc
        pipeline, then attach the change listener and the liveness schedule,
        whose first tick runs immediately.

        `signals` is the trigger source the producer owns the lifecycle of —
        the a11y-bus listener by default, a test's own publisher when given.
        `liveness=False` keeps `ensure_enabled`, the health report and the
        probe walk off the schedule (a caller that drives them by hand).
        Idempotent."""
        if self._stopped:
            return
        if liveness and self._liveness_source is None:
            # rx.interval: "produces a value after each period" on the walk
            # lane (docs "Creating Observables"); the liveness work is its
            # `do_action` (docs "Utility Operators"), the walk it owes is one
            # more request on the same stream.
            self._liveness_source = rx.interval(self._liveness_period_s, self._lane).pipe(
                op.do_action(on_next=lambda _tick: self._liveness_tick()),
                op.map(lambda _tick: RECALC_ON_LIVENESS),
            )
        self._ensure_pipeline()
        if liveness:
            # The first tick runs now — the IsEnabled write has to precede the
            # first browser launch — and the request it justifies with it,
            # because the interval leg only answers from the next period on.
            self._liveness_tick()
            self._recalc_requests.on_next(RECALC_ON_LIVENESS)
        if signals is None and self._signals is None and _dbus_import_error is None:
            # The listener names the event it heard; the capture contract
            # does not read reasons — any of the four signal families is one
            # change edge — so the adapter drops the name.
            signals = A11yChangeSignals(lambda _event: self.note_change())
        if signals is not None:
            self._signals = signals
            signals.start()

    def stop(self) -> None:
        """End the producer: the lane's walk subscription, the capture
        reducer's subscription, and the change listener. The walk half keeps
        working: a hub can be used as a plain walk engine after this."""
        self._stopped = True
        self._stop_signal.on_next(True)
        pipeline, self._pipeline = self._pipeline, None
        if pipeline is not None:
            pipeline.dispose()
        capture, self._capture = self._capture, None
        if capture is not None:
            capture.dispose()
        signals, self._signals = self._signals, None
        if signals is not None:
            signals.stop()

    def note_change(self) -> None:
        """One observed change, from the change listener or from a test: the
        change edge lands on the stream HERE, and the debounced stream turns
        the burst into one walk. The capture turns PENDING as that edge is
        folded on the walk lane — the fold, like every other capture write,
        has exactly one writer."""
        if self._stopped:
            return
        self._dirty = True
        self._changes.on_next(None)

    def _ensure_pipeline(self) -> None:
        # Subscribe the one recalc pipeline (the merged request stream: a
        # debounced change leg and, from `start`, the liveness leg; each
        # request mapped to a serialized walk step) and the capture reducer
        # that folds its edges.
        if self._pipeline is not None or self._stopped:
            return
        legs: list[Observable[str]] = [
            self._changes.pipe(
                op.debounce(self._debounce_s, self._lane), op.map(lambda _edge: RECALC_ON_CHANGE)
            ),
            self._recalc_requests,
        ]
        if self._liveness_source is not None:
            legs.append(self._liveness_source)
        # `observe_on` (docs "Utility Operators") runs the observer callbacks on
        # the walk lane: publishing a request returns at once instead of walking
        # the caller's own thread, so the lane is the only thread that walks.
        # `concat_map` (docs "Transforming Observables") gives concurrency 1 —
        # the in-flight clamp, not luck about who happens to call at once.
        self._pipeline = (
            rx.merge(*legs)  # docs "Combining Observables"
            .pipe(
                op.observe_on(self._lane),
                op.take_until(self._stop_signal),  # docs "Conditional and Boolean"
                op.concat_map(lambda _request: self._recalc_step()),
            )
            .subscribe(on_next=self._publish)
        )
        # The capture reducer (`scan`, docs "Transforming Observables")
        # folds the change edges and the walk-published edges into the one
        # AtspiState the consumers read. `observe_on` puts both edge kinds
        # through the same single-file lane queue the walk requests use:
        # the fold runs on the hub lane and nowhere else, edge order is
        # arrival order, and the folded value lands on the BehaviorSubject
        # that answers every pure `capture_state.value` read.
        self._capture = (
            rx.merge(
                self._changes.pipe(op.map(lambda _edge: AtspiPending())),
                self._walk_edges,
            )
            .pipe(
                op.observe_on(self._lane),
                op.take_until(self._stop_signal),
                op.scan(_fold_capture, AtspiPending()),
            )
            .subscribe(on_next=self._capture_state.on_next)
        )

    def _recalc_step(self) -> Observable[AtspiSnapshot]:
        # The pipeline's single step, run by `concat_map` — "merged in the
        # output Observable, in a serialized fashion waiting for each one to
        # complete before merging the next" (docs "Transforming Observables").
        # That is the one-walk-in-flight clamp: the AT-SPI child answers one
        # request at a time anyway, and a walk cannot be aborted from here, so
        # switch_latest is not an option and concurrency above 1 is a queue.
        #
        # Current means the published tree answers the key the next walk
        # would produce (app, focused window) and no change was observed
        # since it landed — a request that finds the capture current settles
        # against the walk already bought, never a second walk for nothing.
        # Reads never request, so a request is only ever a change, the
        # liveness schedule, or `start`'s first tick. The docs warn that
        # `concat_map` buffers inner values without bound, which is the
        # other reason a request must settle instead of queueing work.
        last = self._last
        app_name, title = self._walk_key()
        if not self._dirty and last is not None and last.answers(app_name, title):
            return rx.just(last)
        snapshot = self._walk_step()
        if self._dirty:
            # Changes landed while that walk was in flight: exactly one trailing
            # walk folds them in; nothing accumulates, because the flag is one
            # bit and not a queue. The capture edge this step ends with says
            # PENDING if a change is STILL unhandled (`_publish`).
            snapshot = self._walk_step()
        return rx.just(snapshot)

    def _walk_step(self) -> AtspiSnapshot:
        # One walk. The dirty flag is cleared as it begins: a change that
        # arrives during the walk re-arms it, and the completion check in
        # `_publish` withholds VALID until the fold that covers it lands.
        self._dirty = False
        app_name, title = self._walk_key()
        frames: list[FrameRow] = []
        trace: dict[str, object] = {}
        started_at = time.monotonic()
        try:
            nodes = self.interactive(
                app_name,
                trace=trace,
                active_title=title,
                frames=frames,
            )
        except Exception as e:  # a raising walk must not end the pipeline
            _log(f"atspi state: walk raised ({e.__class__.__name__}: {e})")
            nodes = []
        return AtspiSnapshot(
            app=app_name,
            title=title,
            nodes=tuple(nodes),
            frames=tuple(frames),
            trace=trace,
            walked_at=started_at,
            error=self._helper_failure,
        )

    def _walk_key(self) -> tuple[str | None, str | None]:
        # Which tree the walk owes: the focused app and window while the
        # producer follows the bus, and the last key it read stands as the
        # fallback when the reader does not answer.
        reader = self._focus_reader
        if reader is not None:
            try:
                app_name, title = reader()
            except Exception as e:
                _log(f"atspi state: focused window unreadable ({e.__class__.__name__}: {e})")
            else:
                if app_name is not None:
                    self._key = (app_name, title)
        return self._key

    def _liveness_tick(self) -> None:
        # The liveness business of the whole lane, off every call path: the
        # IsEnabled write (at-spi2 2.58.9 leaves it false and browsers launch
        # against it), the health report, and the probe walk that heals a tree
        # which answered empty — the "firefox answered 0 nodes" class of
        # failure, which surfaces as degraded health here instead of as a
        # per-command verdict.
        try:
            self.ensure_enabled()
        except Exception as e:  # the schedule outlives a bad bus or a dead child
            _log(f"atspi state: enablement raised ({e.__class__.__name__}: {e})")
        snapshot = self._last
        if snapshot is None or not snapshot.nodes:
            self._dirty = True
        self._publish_health(snapshot)

    def _publish(self, snapshot: AtspiSnapshot) -> None:
        # Runs on the hub lane only — the pipeline delivers here after
        # `observe_on`. The capture edge is decided at this instant, the
        # walk's completion: VALID(snapshot) when nothing was observed
        # after the walk began, PENDING when a change is still unhandled.
        # For the PENDING case the fold is already bought — `_recalc_step`
        # ran it or the change's own debounced request follows it — so the
        # stream can only move to a VALID that covers it, never to a
        # count.
        self._last = snapshot
        self._publish_health(snapshot)
        self._walk_edges.on_next(AtspiPending() if self._dirty else AtspiValid(snapshot))

    def _publish_health(self, snapshot: AtspiSnapshot | None) -> None:
        # One report per published reference, describing THAT reference: a
        # consumer must never see a health line that contradicts the snapshot
        # it just read.
        reason = self._quiet_reason()
        if reason:
            state = (
                HEALTH_DEAD
                if reason in (DISABLED_REASON, NO_CLIENT_REASON, self._client_reason)
                else HEALTH_DEGRADED
            )
        else:
            silence = self._listener_silence()
            if snapshot is None:
                state, reason = HEALTH_DEGRADED, "nothing walked yet"
            elif silence:
                state, reason = HEALTH_DEGRADED, silence
            elif snapshot.error:
                state, reason = HEALTH_DEGRADED, snapshot.error
            elif not snapshot.nodes:
                state, reason = (
                    HEALTH_DEGRADED,
                    f"the tree of {snapshot.app or '<no focused app>'} answered empty",
                )
            else:
                state = HEALTH_ALIVE
        self._health.on_next(AtspiHealth(state=state, reason=reason))

    def _listener_silence(self) -> str:
        """Why the change lane is silent ("" when it is reporting or has not
        been asked to start)."""
        signals = self._signals
        if signals is None:
            return ""
        error = getattr(signals, "error", "")
        if error:
            return str(error)
        seen = int(getattr(signals, "events_seen", 0))
        registered_at = float(getattr(signals, "registered_at", 0.0))
        if (
            not seen
            and registered_at
            and time.monotonic() - registered_at >= STATE_SILENCE_REPORT_S
        ):
            return (
                f"the change listener registered and heard nothing for "
                f"{STATE_SILENCE_REPORT_S:.0f} s"
            )
        return ""

    def _quiet_reason(self) -> str:
        """Why the lane cannot answer, from what is already known: unlike
        `reason` it never round-trips to the child, so the health report costs
        no bus time."""
        if not self._config.enabled:
            return DISABLED_REASON
        if self._remote:
            return self._helper_no_client or self._helper_failure
        return self._client_reason

    # -- readiness ---------------------------------------------------------
    def _walk_backend(self) -> AtspiClient | None:
        """The client for a walk IN THIS PROCESS, built once on demand; None
        when this interpreter has no AT-SPI client at all (`reason` says so).
        Every local walk/activation path takes this, never `backend()` —
        remote-mode callers branch on `_remote` before asking."""
        if not self._tried:
            self._tried = True
            self._backend = make_backend()
            if self._backend is None:
                self._client_reason = f"no AT-SPI client importable — {_PACKAGES}"
        return self._backend

    def backend(self) -> object | None:
        """The live client, built once on demand; None when this interpreter
        has no AT-SPI client at all (`reason` says so).

        In the isolated mode the client library lives in the child, so this
        returns the channel that talks to it: truthy while the child serves,
        None when it cannot."""
        if self._remote:
            self._remote_status()
            return None if self._helper_no_client else self._helper
        return self._walk_backend()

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
        """Write org.a11y.Status IsEnabled=true. at-spi2 2.58.9 leaves it
        false on KDE, and a false gate means every app's tree is empty.
        Idempotent, and the state producer's schedule is its only caller: once
        when `start` runs, then every LIVENESS_PERIOD_S, so an enablement
        that a toolkit reset heals itself. Failure is ONE visible line — a
        missing bus or busctl must not stop the daemon. In the isolated mode
        the child writes it, which is also where the schedule starts the
        child."""
        if not self._config.enabled:
            _log("atspi disabled in config — IsEnabled not written")
            return
        if self._remote:
            self._request("ensure_enabled")
            return
        enable_accessibility(self._runner)

    # -- the AT-SPI child (crash isolation) ---------------------------------
    def _request(self, operation: str, **fields: object) -> HelperResponse | None:
        # The child is disposable: libatspi 2.58.9 double-frees during a walk
        # on this box and the SIGABRT is not catchable from Python, so one
        # restart happens on death or timeout; _helper_restarts counts them.
        argv = helper_argv(self._config_path)
        for attempt in _HELPER_ATTEMPTS:
            if self._helper is None:
                self._helper = _HelperChannel(
                    popen=self._popen, timeout_s=self._helper_timeout_s, argv=argv
                )
            try:
                answer = self._helper.request(operation, **fields)
            except HelperDownError as e:
                self._helper_failure = str(e)
                _log(f"{e}" + ("" if attempt == _HELPER_ATTEMPTS[-1] else " — restarting it"))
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

        if self._helper_no_client:
            return self._helper_no_client
        answer = self._request("ping")
        if answer is None:
            return self._helper_failure or "accessibility helper unavailable"
        if not answer.get("ok"):
            return answer.get("error") or "accessibility helper refused"
        if answer.get("backend") is None:
            self._helper_no_client = answer.get("reason") or NO_CLIENT_REASON
            return self._helper_no_client
        return ""

    def _helper_restart_report_line(self) -> str:

        now = time.monotonic()
        if now - self._helper_reported >= HELPER_RESTART_REPORT_S:
            self._helper_reported = now
            return HELPER_RESTARTED
        return HELPER_UNAVAILABLE

    def _remote_interactive(
        self,
        app_name: str | None,
        trace: dict[str, object] | None,
        active_title: str | None = None,
        frames: list[FrameRow] | None = None,
    ) -> list[UINode]:
        # The title rule is decided in the child, the one who can see the
        # frame names: a stale KWin caption comes back as `title: no-match`
        # rows, the client's cue to re-read the title and re-ask. Every row
        # comes back with its `rect` (None when the toolkit cannot answer).
        def walk(title: str) -> HelperResponse | None:
            fields: HelperRequest = {
                "app": app_name,
                "cap": self._cap,
                "budget": self._budget_s,
                "trace": trace is not None,
                "active_title": title,
            }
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
        if active_title and rows and all(row.get("title") == "no-match" for row in rows):
            fresh = self._matching_refreshed_title([row.get("name", "") for row in rows])
            if fresh:
                again = walk(fresh)
                if again is not None and again.get("ok"):
                    answer, retried = again, fresh
        if frames is not None:
            # The per-window rows the child walked, into the caller's list:
            # the walked frame's box is what the hint translation needs to
            # know whether the toolkit's rect origin can be trusted.
            frames.extend(answer.get("frames") or [])
        out = [
            UINode(
                name=node_row.get("name", ""),
                role=node_row.get("role", ""),
                actions=tuple(node_row.get("actions") or ()),
                path=node_row.get("path", ""),
                node=node_row.get("id"),
                app=node_row.get("app", ""),
                frame=node_row.get("frame", ""),
                states=tuple(node_row.get("states") or ()),
                rect=_rect_from_wire(node_row.get("rect")),
            )
            for node_row in answer.get("nodes") or []
        ]
        if trace is not None:
            trace.update(answer.get("trace") or {})
            if retried:
                trace["title_refreshed"] = True
        return self._trace_restarts(trace, out)

    def _trace_restarts(self, trace: dict[str, object] | None, out: list[UINode]) -> list[UINode]:
        if trace is not None:
            trace["helper_restarts"] = self._helper_restarts
        return out

    def _remote_activate(
        self, node: UINode, verb: str | None, tab_qualified: bool, bypass_name_guard: bool = False
    ) -> str:
        if node.node is None:
            raise RuntimeError(f"{node.name!r} is not a live tree node")
        answer = self._request(
            "activate",
            node=node.node,
            verb=verb,
            tab_qualified=tab_qualified,
            bypass_name_guard=bypass_name_guard,
        )
        if answer is None:
            raise RuntimeError(self._helper_restart_report_line())
        error = answer.get("error") or ""
        if error:
            if error.startswith("DestructiveActionError:"):
                raise DestructiveActionError(error.split(":", 1)[1], answer.get("detail", ""))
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

    # -- the active window ------------------------------------------
    def _title_refresh_allowed(self) -> bool:

        now = time.monotonic()
        if self._title_refresher is None or now - self._title_refreshed_at < TITLE_REFRESH_S:
            return False
        self._title_refreshed_at = now
        return True

    def _matching_refreshed_title(self, names) -> str:

        if not self._title_refresh_allowed():
            return ""
        refresher = self._title_refresher
        assert refresher is not None  # _title_refresh_allowed refused when None
        try:
            fresh = (refresher() or "").strip()
        except Exception as e:
            _log(
                f"could not re-read the active window title "
                f"({e.__class__.__name__}: {e}) — keeping the cached one"
            )
            return ""
        want = normalize(fresh)
        if not want or not any(_frame_title_matches_active_title(name, want) for name in names):
            return ""  # KWin says another window is active after all
        return fresh

    def _window_titles_and_states(self, backend, app) -> list[tuple[str, frozenset[str]]]:

        out: list[tuple[str, frozenset[str]]] = []
        try:
            count = backend.child_count(app)
        except Exception:
            return out
        for window_index in range(count):
            try:
                window = backend.child(app, window_index)
                out.append(
                    (
                        (backend.name(window) or "").strip()[:48],
                        _read_states_with_tally(backend, window),
                    )
                )
            except Exception:
                continue
        return out

    def _active_title(self, backend, app, title: str | None) -> str:
        # KWin pushes the title when focus MOVES; Gecko renames its frame on
        # every page load. So a cached title that names none of this app's
        # windows is expected, not a contradiction — ask KWin once, and use
        # the answer only when it names one of these windows.
        want = normalize(title or "")
        if not title or not want:
            # No cached caption at all, or one that normalizes away: either
            # way there is nothing to match against the frame names.
            return ""
        names = self._window_titles_and_states(backend, app)
        if any(states & ACTIVE_STATES for _name, states in names):
            return title  # the toolkit marks focus itself; states win
        if any(_frame_title_matches_active_title(name, want) for name, _states in names):
            return title
        return self._matching_refreshed_title([name for name, _states in names]) or title

    def _picked_frame_index(self, backend, app, want: str) -> int | None:
        # Same precedence as the walk: states win, then the KWin name, then
        # child order; None is an honest "I don't know", which keeps the
        # visible-box gate off rather than pointed at a guess.
        order: list[tuple[bool, int]] = []
        try:
            count = backend.child_count(app)
        except Exception:
            return None
        for i in range(count):
            try:
                order.append(
                    (
                        not bool(
                            _read_states_with_tally(backend, backend.child(app, i)) & ACTIVE_STATES
                        ),
                        i,
                    )
                )
            except Exception:
                continue
        if not order:
            return None
        order.sort()
        if not order[0][0]:
            return order[0][1]
        if want:
            for _active, window_index in order:
                try:
                    name = (backend.name(backend.child(app, window_index)) or "").strip()
                except Exception:
                    continue
                if _frame_title_matches_active_title(name, want):
                    return window_index
        return None

    # -- the tree ----------------------------------------------------------
    def interactive(
        self,
        app_name: str | None,
        trace: dict[str, object] | None = None,
        active_title: str | None = None,
        frames: list[FrameRow] | None = None,
    ) -> list[UINode]:
        """Every actionable element of the focused app — of the focused
        WINDOW, as far as the toolkit says which one that is.

        `app_name` is the lower-cased identity from focused_window_class(),
        matched against the AT-SPI application names case-insensitively in
        both directions of containment: bus names are the toolkit's own
        ("konsole", "Firefox"), the identity may be the reverse-DNS form
        (org.kde.konsole -> konsole). One program shows up as SEVERAL
        application nodes, so a name match is not enough: the matching
        nodes whose app or frame carries `active`/`focused` are the only
        ones walked. When nothing on the bus exposes a state, every
        same-named node is walked under ONE shared cap and budget — never
        a silently picked window. Several frames, no state anywhere, and a
        caption naming none of them: the walk refuses; an empty pool with
        a named reason beats a wrong one.

        `active_title` is the title KWin says the ACTIVE window has
        (identity.active_window_title()); when the toolkit exposes no focus state, the
        frames whose names match it are the only ones walked. A stale
        title is refreshed once before the walk falls back to walk-all,
        and the `frames` rows say which of the three happened.

        Every returned UINode's `rect` is filled through the backend's
        `rect()` accessor — one component read per element, on every walk:
        the visibility gate and the hint overlay both place from
        geometry, and a node whose read fails (or whose box is a
        placeholder) stays None.

        Within a window the walk follows the toolkit's own child order,
        which is the order a sighted user scans: a browser's tab strip and
        nav bar come before the page. The first on-screen document the
        walk itself pops raises that walk's allowance to `_CAP_DOCUMENT`
        nodes inside `_BUDGET_DOCUMENT`, so the chrome in front of a
        3000-node page and the top of the page can both be in the pool; a
        walk that never reaches a visible document keeps
        `WALK_CAP`/`budget_s`. Deciding mid-walk is what makes the
        decision agree with the tree: a pre-scan looked at a bounded slice
        of the frame's children, and on Gecko the `document web` sits
        below that slice. `truncated` in the trace says honestly when
        either limit stopped the walk with nodes left unvisited.

        An application node with no children is a ghost — the bus keeps
        entries for apps that registered and never built a tree — and
        contributes nothing. A tree that is thin but present gets the
        Chromium poke (attributes() on each frame, one wait, one re-walk).

        `frames`, when given, is filled with the per-window rows described
        on `_walk_app_subtree` — free to build, and the AT-SPI child always asks
        for them, because a `no-match` title row is the client's cue to
        re-read the window title even in a run with the debug capture off.

        `trace` is the opt-in debug capture: a plain dict this call FILLS,
        so the owner can reconstruct the window choice from the capture
        alone —

            {"identity": app_name,
             "candidates": [{"name","windows","states","picked","reason"}],
             "bus_apps": [{"name","children"} for every bus app] ONLY when
                      candidates is empty, plus "bus_apps_total" only when
                      the cap cut the list; children _DEFUNCT_BUS_ROWS (-1)
                      names an entry skipped as defunct before any deeper
                      read, _UNRESPONSIVE_BUS_ROWS (-2) one condemned by
                      the bounded liveness probe,
             "frames": per-window rows, described on `_walk_app_subtree`,
             "docs": [{"role","uri","name"} per document node, first
                      `_TRACE_DOCS` only — the page each walked window
                      shows; a document whose attributes do not answer
                      gets uri ""],
             "pages": [{"name","states","walked","reason"} per page-tab
                      row of a multi-tab strip this walk judged — one row
                      per page (reason "selected-tab" / "off-tab", named
                      by its tab) or, on the axis-off legs, one row naming
                      the strip ("no-selection" / "no-container"); see
                      `_pages_to_skip_by_selected_tab`,
             "prune": the `_GateCount` counters,
             "gate": "states" | "rect" | "states+rect" | "unavailable",
             "states_api": "pyatspi" | "pyatspi.state" | "Atspi.StateType"
                           | "unknown",
             "picked_frame": "title|active,showing", "walked": n,
             "nodes": [node_to_dump_row(...) per node], "truncated": bool,
             "role_read_errors": n ONLY when some popped node's role read
                      raised, "settle_walks": n ONLY when nonzero,
             "ms": int}

        candidate `reason` is "only" (one name-matched app),
        "active-state", "no-states-fallback" (nothing on the bus said
        which window is active) or "background" (another candidate was
        active). `states_api` "unknown" means no namespace had the state
        constants, which is why the `frames` rows then read
        no-states-fallback or no-window-match. Filling `trace` costs the
        extra state reads it needs; with None nothing is read, built or
        logged and the returned list is identical. Nothing here logs: this
        module stays pure data and the daemon owns the writing."""
        if self._remote:
            return self._remote_interactive(app_name, trace, active_title, frames)
        walk_started_at = time.monotonic()
        backend = self._walk_backend()
        if backend is None:
            return []
        try:
            desktop = backend.desktop()
            count = backend.child_count(desktop)
        except Exception as e:
            _log(f"desktop unreadable ({e.__class__.__name__}: {e})")
            return []
        wanted = _app_names_for_match(app_name)
        candidates: list[tuple[int, str, object]] = []
        cand_states: list[list[str]] = []  # trace-only, index-parallel
        cand_windows: list[int] = []
        bus_seen: list[tuple[str, int]] = []  # trace-only: every bus app,
        # so an empty candidate list can say what the bus held instead
        liveness: list[bool] | None = None
        probe = getattr(backend, "app_liveness", None)
        if callable(probe):
            try:
                liveness = probe(desktop)
            except Exception:
                liveness = None
        for app_index in range(count):
            try:
                app = backend.child(desktop, app_index)
                if liveness is not None and not liveness[app_index]:
                    # The bounded probe (see app_liveness) already talked to
                    # this entry and got timeout / DEFUNCT / empty states:
                    # every pyatspi accessor, name first, would now wait
                    # 15 s for an answer that never comes.
                    if trace is not None:
                        bus_seen.append((f"entry-{app_index}", _UNRESPONSIVE_BUS_ROWS))
                    continue
                bus_name = backend.name(app) or ""
                if _is_defunct(backend, app):
                    # The app died and the bus has not cleaned its entry:
                    # child_count below would wait out the D-Bus timeout
                    # (15 s measured) on an entry that answers nothing.
                    if trace is not None:
                        bus_seen.append((bus_name, _DEFUNCT_BUS_ROWS))
                    continue
                windows = backend.child_count(app)
                if trace is not None:
                    bus_seen.append((bus_name, windows))
                if not _atspi_app_name_matches_wanted(wanted, bus_name):
                    continue
                if windows == 0:  # ghost app: nothing to do
                    continue
                candidates.append((_app_active_state_rank(backend, app), bus_name, app))
                if trace is not None:
                    # The states the ranking actually saw: the app node's own
                    # plus its windows' (Qt puts ACTIVE on the window, not on
                    # the app), so a captured "active-state" reason is always
                    # backed by a visible `active` in this list.
                    mine = set(_read_states_with_tally(backend, app))
                    try:
                        for window_index in range(windows):
                            mine |= _read_states_with_tally(
                                backend, backend.child(app, window_index)
                            )
                    except Exception:
                        pass
                    cand_states.append(sorted(mine))
                    cand_windows.append(windows)
            except Exception as e:
                _log(f"app {app_index} unreadable ({e.__class__.__name__}: {e})")
                continue
        best = max((score for score, _bus_name, _app in candidates), default=0)
        # Ranking is per-utterance, never cached: focus moves between words.
        chosen = [app for score, _bus_name, app in candidates if score == best]

        deadline = time.monotonic() + self._budget_s
        cap = self._cap
        out: list[UINode] = []
        walked_total = 0
        truncated = False
        role_errors = 0
        settle_walks = 0
        picked_frame = ""
        frame_rows = frames if frames is not None else []  # one per window
        doc_rows: list[dict[str, str]] = []  # page identity, traced walks only
        page_rows: list[PageRow] = []  # page-tab rows, traced walks only
        gate = _GateCount()  # visibility-gate counters for this walk
        for app in chosen:
            # Which window the speaker means: the cached KWin title,
            # refreshed once when it matches none of this app's frame
            # names. `_walk_app_subtree` sizes its own walk.
            title = self._active_title(backend, app, active_title)
            try:
                # A settle re-walk REPLACES this app's tally, it never
                # doubles it: snapshot where this app's counting begins
                # and restore it before each poll (the returned nodes come
                # from the last pass, so the counters must too).
                mark = {
                    gate_field.name: getattr(gate, gate_field.name) for gate_field in fields(gate)
                }
                nodes, walked, cut, frame, errs = self._walk_app_subtree(
                    backend,
                    app,
                    cap,
                    deadline,
                    states=trace is not None,
                    frames=frame_rows,
                    active_title=title,
                    docs=doc_rows if trace is not None else None,
                    pages=page_rows if trace is not None else None,
                    gate=gate,
                )
                role_errors += errs
                picked_frame = picked_frame or frame
                if walked <= THIN_TREE_NODES:
                    # Chromium/Electron: the tree exists but is empty until
                    # poked. Once, never twice. The re-walk gets a FRESH
                    # budget: the wait is already ~1 s, and a poke whose
                    # re-walk is starved by a spent deadline would be a poke
                    # for nothing.
                    self._wake_chromium_frames(backend, app)
                    self._sleeper(WAKE_POKE_S)
                    # the tree that answers is the one worth naming
                    doc_rows.clear()
                    page_rows.clear()
                    nodes2, _walked, cut2, frame2, errs2 = self._walk_app_subtree(
                        backend,
                        app,
                        cap,
                        time.monotonic() + self._budget_s,
                        states=trace is not None,
                        active_title=title,
                        docs=doc_rows if trace is not None else None,
                        pages=page_rows if trace is not None else None,
                        gate=gate,
                    )
                    role_errors += errs2
                    nodes, cut = nodes2, cut or cut2
                    picked_frame = picked_frame or frame2
                # The count of elements answering the layout placeholder
                # MOVES while the page lays out and STOPS moving when it is
                # done — it does not have to reach zero (parked dropdowns
                # answer the placeholder until opened and hold the count
                # steady). Re-walk on the poll clock while the count moves;
                # stop at the first poll that sees no change.
                settle = 0
                unplaced_count = gate.unplaced
                while unplaced_count and settle < SETTLE_WALKS:
                    self._sleeper(SETTLE_WAIT_S)
                    settle += 1
                    for fname, fval in mark.items():
                        setattr(gate, fname, fval)
                    doc_rows.clear()
                    page_rows.clear()
                    nodes, walked, cut, frame, errs = self._walk_app_subtree(
                        backend,
                        app,
                        cap,
                        time.monotonic() + self._budget_s,
                        states=trace is not None,
                        active_title=title,
                        docs=doc_rows if trace is not None else None,
                        pages=page_rows if trace is not None else None,
                        gate=gate,
                    )
                    role_errors += errs
                    if gate.unplaced == unplaced_count:
                        break  # count held: the wait's own done
                    unplaced_count = gate.unplaced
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
                truncated = True  # more same-named windows left
                break
        if trace is not None:
            walked_apps = {id(app) for app in chosen}
            resolve_api = getattr(backend, "state_constants", None)
            if resolve_api is not None:
                resolve_api()  # once, so the trace can name the source
            api = getattr(backend, "states_api", "")
            if api:
                # "unknown" here means the client library did not expose the
                # state constants at all: the capture then explains why the
                # frame rows read no-states-fallback or no-window-match.
                trace["states_api"] = api
            trace["identity"] = app_name
            trace["candidates"] = [
                {
                    "name": name,
                    "windows": cand_windows[candidate_index],
                    "states": cand_states[candidate_index],
                    "picked": id(app) in walked_apps,
                    "reason": _candidate_pick_reason(len(candidates), best, score),
                }
                for candidate_index, (score, name, app) in enumerate(candidates)
            ]
            if not candidates:
                # With no match the capture names every app the bus
                # reported, so "absent" and "present-but-unmatched" differ;
                # past the cap, the total.
                trace["bus_apps"] = [
                    {"name": bus_name, "children": window_count}
                    for bus_name, window_count in bus_seen[:_BUS_APPS_CAP]
                ]
                if len(bus_seen) > _BUS_APPS_CAP:
                    trace["bus_apps_total"] = len(bus_seen)
            trace["picked_frame"] = picked_frame
            trace["frames"] = frame_rows
            trace["docs"] = doc_rows
            trace["pages"] = page_rows
            trace["prune"] = gate.prune_counts()
            trace["gate"] = gate.judging_signal()
            trace["walked"] = walked_total
            trace["nodes"] = [node_to_dump_row(element) for element in out]
            trace["truncated"] = truncated
            if role_errors:
                # A role read that raised skipped a node; the capture says
                # how often instead of leaving the walk silently short.
                trace["role_read_errors"] = role_errors
            if settle_walks:
                # Pair with prune.unplaced: 0 under a nonzero settle_walks
                # means the placeholder settled; more than 0 means still
                # unplaced after the settle budget.
                trace["settle_walks"] = settle_walks
            trace["ms"] = int((time.monotonic() - walk_started_at) * 1000)
        # The same accessor the visibility gate uses: every walk fills
        # component extents — the hint overlay places chips from them, and
        # the gate needs the same geometry anyway. A read that raises (a
        # dead accessible mid-walk) or answers a placeholder (negative
        # extent) leaves no geometry: the element stays pooled and clickable
        # by name, and the overlay draws no chip until a real rect arrives.
        # A synthetic node (no live handle) has no geometry either.
        read_rect = getattr(backend, "rect", None)
        if read_rect is not None:
            for element in out:
                try:
                    area = read_rect(element.node) if element.node is not None else None
                except Exception:
                    area = None
                element.rect = None if area is not None and (area[2] < 0 or area[3] < 0) else area
        self._log_if_all_state_reads_empty(backend)
        return out

    def _log_if_all_state_reads_empty(self, backend) -> None:

        global _selftest_logged
        if _selftest_logged:
            return
        reads = getattr(backend, "states_reads", 0)
        empty = getattr(backend, "states_empty", 0)
        if reads >= _SELFTEST_MIN_NODES and empty == reads:
            _selftest_logged = True
            _log(
                "every state read came back empty - suspect client API drift "
                "(see tests/bench/ATSPI-STATES.md)"
            )

    def _walk_app_subtree(
        self,
        backend,
        app,
        cap: int,
        deadline: float,
        *,
        states: bool,
        frames: list[FrameRow] | None = None,
        active_title: str = "",
        docs: list[dict[str, str]] | None = None,
        pages: list[PageRow] | None = None,
        gate: _GateCount | None = None,
    ) -> tuple[list[UINode], int, bool, str, int]:

        nodes: list[UINode] = []
        walked = 0
        truncated = False
        role_errors = 0
        doc_raised = False
        app_name = (backend.name(app) or "").strip()
        first_frame = active_frame = ""
        # Stack slots beyond the node: the `frames` row of the window this
        # subtree belongs to (None when untraced, so a popped document can
        # fill in the answer of ITS window), that window's box (None = box
        # axis off for this subtree), and the node's origin — the (parent,
        # child-index) pair it was pushed from (None for the app node),
        # which lets the tab gate self-serve at a container's own pop. The
        # pair carries the parent object, so its id stays valid while an
        # entry referencing it can still be popped.
        stack: list[
            tuple[
                object,
                str,
                str,
                FrameRow | None,
                tuple[int, int, int, int] | None,
                tuple[object, int] | None,
            ]
        ] = [(app, "", "", None, None, None)]
        # Tab-gate state per parent, keyed (id(parent), parent) or
        # id(parent) with the parent held in the value, so a collected node
        # can never have its id reused: where a parent's page tab list is
        # (cached scan, `tab_strips`), which parents showed a >=2-tab strip
        # at its pop (`tab_witness`), and which strips this walk already
        # evaluated (`tab_evaluated`) — one evaluation per strip per call,
        # and the audit sweep knows which witnessed strips no child
        # answered.
        tab_strips: dict[tuple[int, object], tuple[int, object] | None] = {}
        tab_witness: dict[int, tuple[object, object]] = {}
        tab_evaluated: dict[int, object] = {}
        while stack:
            if walked >= cap or time.monotonic() >= deadline:
                truncated = True  # nodes left unvisited
                break
            node, path, frame, mark, box, src = stack.pop()
            # Page indices this pop must not hand to the walk — empty
            # unless the tab-gate self-service below decides here.
            skip_children: frozenset[int] = frozenset()
            try:
                role = backend.role(node)
            except Exception:
                role_errors += 1  # counted, never silently skipped
                continue
            walked += 1
            label = role
            if role == "frame":
                if not frame:  # a frame below the window level
                    title = (backend.name(node) or "").strip()[:48]
                    frame = f"{title}|{','.join(sorted(_read_states_with_tally(backend, node)))}"
                first_frame = first_frame or frame
                if not active_frame and (set(frame.partition("|")[2].split(",")) & ACTIVE_STATES):
                    active_frame = frame
                title = frame.partition("|")[0]
                label = f"frame:{title}" if title else role
            here = f"{path}/{label}" if path else label
            if docs is not None and role.startswith(DOCUMENT_ROLE) and len(docs) < _TRACE_DOCS:
                # Which page is this window showing, and does its tree
                # still answer? One GetAttributes per document, first four,
                # every read guarded.
                docs.append(_document_info(backend, node, role))
            # Visibility gate, states axis: what the speaker cannot see is
            # never interactable, and a browser tree is mostly what they
            # cannot see. Two junk masses, two rules: a document that is not
            # on screen is not descended into at all, and a menu that is not
            # showing keeps its own node (to open it) but none of its
            # unrealized items.
            pruned = False
            if role.startswith(DOCUMENT_ROLE) or role == MENU_ROLE:
                document = role.startswith(DOCUMENT_ROLE)
                on_screen, signal = _on_screen_visibility_and_signal(backend, node)
                pruned = on_screen is False
                if gate is not None:
                    gate.record_judgement(signal, pruned, document)
            elif role in (
                MENU_BAR_ROLE,
                POPUP_MENU_ROLE,
                PAGE_TAB_LIST_ROLE,
                COMBO_BOX_ROLE,
                LIST_ROLE,
            ):
                # Qt answers SHOWING|VISIBLE for a menu bar it hides, every
                # popup surface it never realized, a decoy tab strip parked
                # off-layout, and collapsed combos with unrealized lists —
                # and it anchors each of their children's extents in the
                # surface's own unmapped space, so the items carry phantom
                # rects. For a SURFACE node its own extents decide, before
                # the state flags: a definite zero-area answer is an unmapped
                # surface whatever the states claim. No answer is no answer:
                # the subtree then walks unchanged.
                read_rect = getattr(backend, "rect", None)
                try:
                    area = read_rect(node) if read_rect is not None else None
                except Exception:
                    area = None
                pruned = area is not None and (area[2] <= 0 or area[3] <= 0)
                if gate is not None:
                    gate.record_judgement("rect" if area is not None else "", pruned, False)
            if role.startswith(DOCUMENT_ROLE) and not pruned:
                # The first on-screen document the walk reaches raises its
                # allowance once: the same walk that pools the elements
                # decides, so the allowance cannot disagree with the tree.
                # A document the gate prunes (a hidden tab) pops without
                # buying room for content nobody can see.
                if mark is not None:
                    mark["document"] = True  # THIS frame reached its page
                if not doc_raised:
                    doc_raised = True
                    cap = max(cap, _CAP_DOCUMENT)
                    deadline = max(deadline, time.monotonic() + _BUDGET_DOCUMENT)
            # Audit witness at the strip's pop: remember that this parent
            # HAS a >=2-tab strip. The tally itself waits for the walk's
            # end — in the Gecko child order the strip pops before its
            # container gets its chance to self-serve, so auditing mid-walk
            # would count a container still ahead of the walk. Fewer than
            # two role-filtered tabs is not a tabbed window: no witness, no
            # count; a strip the surface gate pruned was never mapped, so
            # its tabs are not tabs the speaker sees.
            if (
                role == PAGE_TAB_LIST_ROLE
                and src is not None
                and not pruned
                and len(_page_tab_children(backend, node)) >= _MIN_TAB_COUNT
            ):
                # (Held pair: the key is the parent's id.)
                tab_witness[id(src[0])] = (src[0], node)
            if role in INTERACTIVE_ROLES:
                actions = tuple(action for action in (backend.actions(node) or ()) if action)
                name = (backend.name(node) or "").strip()
                # Box gate, CLICKABLES ONLY: a node whose rect lies FULLY
                # outside the walked window's own box is what the speaker
                # cannot see — it leaves the pool, counted on its own axis.
                # A node the states gate already pruned is not re-judged
                # here. This verdict may ONLY judge nodes about to be
                # pooled: scrolled, Gecko reports an article wrapper section
                # with the scroll shifted into y and the height pinned to
                # the viewport while every link inside reads correct —
                # judging containers blacks out the whole article at one
                # lying node. Containers are NEVER judged and geometry never
                # cuts a subtree. A (0,0,0,0) answer is "some toolkits' way
                # of answering no rect": judged raw it lands inside or
                # outside depending on whether the window box starts below
                # the screen origin, so it is normalized to no-answer.
                culled = False
                if box is not None and not pruned:
                    try:
                        read = backend.rect(node)
                        if read is not None and (read[2] < 0 or read[3] < 0):
                            # A NEGATIVE extent is a placeholder, not a
                            # place: Gecko answers (-1,-1,-1,-1) for an
                            # element whose layout has not landed yet, while
                            # every load-completeness signal is green. Judged
                            # raw the element is culled and the first phrase
                            # after a load eats links that exist. Counted
                            # `unplaced`; the settle loop polls that count,
                            # and the hint overlay draws no chip without a
                            # rect.
                            read = None
                            if gate is not None:
                                gate.unplaced += 1
                        elif read == (0, 0, 0, 0):
                            read = None
                        verdict = _containment_of_rect_in_window(read, box)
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
                # Inside a web document a `list item` is Gecko's spelling of
                # the ROW, not of a clickable widget: its name is bullet plus
                # content, the list exposes no Selection interface, and its
                # only action, when it reports one, is clickAncestor — which
                # presses an ANCESTOR and does nothing to the link INSIDE the
                # row. A chip on the row fires nothing at all, loudly or
                # silently, while the link inside it is what a click opens;
                # the content is pooled by the same walk. Outside a document
                # the row IS the widget (file rows, toolkit lists) and the
                # selection lane stands; a real list item that offers a real
                # action (ARIA options answer 'select') stays pooled inside a
                # document too. This is role eligibility, not visibility: no
                # new prune axis.
                web_row = (
                    role == "list item"
                    and all(action.lower() in _INERT_ACTIONS for action in actions)
                    and any(seg.startswith(DOCUMENT_ROLE) for seg in here.split("/"))
                )
                if (name or actions) and not (pruned and not name) and not culled and not web_row:
                    nodes.append(
                        UINode(
                            name=name,
                            role=role,
                            actions=actions,
                            path="/".join(here.split("/")[-3:]),
                            node=node,
                            app=app_name,
                            frame=frame,
                            states=tuple(sorted(_read_states_with_tally(backend, node)))
                            if states
                            else (),
                        )
                    )
            if pruned:
                continue  # never descend into what is not on screen
            try:
                children = backend.child_count(node)
            except Exception:
                children = 0
            if path == "" and children:  # the app's windows
                windows: list[_WindowEntry] = []
                for window_index in range(children):
                    try:
                        window = backend.child(node, window_index)
                        win_states = _read_states_with_tally(backend, window)
                        title = (backend.name(window) or "").strip()[:48]
                    except Exception:
                        continue
                    windows.append(
                        {
                            "window": window,
                            "states": win_states,
                            "title": title,
                            "src": (node, window_index),
                            "descriptor": f"{title}|{','.join(sorted(win_states))}",
                        }
                    )
                # WHICH windows may be walked, two independent signals in
                # this order: the toolkit's own `active`/`focused` state,
                # then the window KWin says is active, matched by title (what
                # the speaker cannot see is never interactable — Gecko frames
                # expose no states at all). Neither signal present: every
                # same-named window is walked and a name in two of them is
                # reported as an ambiguity, never guessed at.
                want = normalize(active_title or "")
                marked = [
                    window_entry
                    for window_entry in windows
                    if window_entry["states"] & ACTIVE_STATES
                ]
                hits = (
                    [
                        window_entry
                        for window_entry in windows
                        if _frame_title_matches_active_title(window_entry["title"], want)
                    ]
                    if want
                    else []
                )
                if marked:
                    # The app's own statement about focus outranks a cached
                    # caption, which lags a page rename by design.
                    chosen, reason = marked, "active-state"
                elif hits:
                    chosen, reason = hits, "active-title"
                elif _read_states_with_tally(backend, node) & ACTIVE_STATES:
                    chosen, reason = windows, "active-state"
                elif len(windows) == 1:
                    # The app's only window: no signal to pick it, but also
                    # no guess to make.
                    chosen, reason = windows, "no-states-fallback"
                else:
                    # Several windows and neither signal names one. Walking
                    # "everything" puts numbers on elements the speaker
                    # cannot see — "nothing, and say why" beats that.
                    chosen, reason = [], "no-window-match"
                picked = {id(window_entry) for window_entry in chosen}
                skipped = [
                    window_entry for window_entry in windows if id(window_entry) not in picked
                ]
                # Whether the title said anything, independent of which rule
                # ended up choosing (states win when both speak).
                title_axis = "no-title" if not want else "matched" if hits else "no-match"
                if frames is not None:
                    # The row of the frame the walk will really walk, even
                    # when a second frame shares the walked flag. Its box is
                    # the visible box the hint overlay culls against.
                    pick = self._picked_frame_index(backend, app, want)
                    for rows, walked_flag, why in (
                        (chosen, True, reason),
                        (skipped, False, "background" if chosen else "no-window-match"),
                    ):
                        for window_entry in rows:
                            # A walked frame starts at False and turns True
                            # when an on-screen document pops below it; a
                            # background frame is never read, so its answer
                            # is None, not a False the walk never earned.
                            # The row travels the stack with the subtree,
                            # so frames that share a descriptor string still
                            # get independent answers.
                            row: FrameRow = {
                                "name": window_entry["title"],
                                "walked": walked_flag,
                                "picked": pick is not None and window_entry["src"][1] == pick,
                                "states": sorted(window_entry["states"]),
                                "reason": why,
                                "title": title_axis,
                                "document": False if walked_flag else None,
                                "box": None,
                            }  # filled below
                            window_entry["row"] = row
                            frames.append(row)
                # One box read per WALKED window per walk call (a background
                # window is never descended into, so it gets no read and no
                # unjudged count; the poke re-walk is a second call and reads
                # fresh). The row learns the box so the capture shows what the
                # gate judged against.
                for window_entry in chosen:
                    box = window_entry["box"] = _window_rect(backend, window_entry["window"])
                    if box is None:
                        if gate is not None:
                            gate.boxes_unjudged += 1
                    else:
                        window_row = window_entry.get("row")
                        if window_row is not None:
                            window_row["box"] = list(box)
                            window_row["out_of_view"] = 0
                # Active windows first; inside each group, child-index order.
                order = sorted(chosen, key=lambda row: not (row["states"] & ACTIVE_STATES))
                stack.extend(
                    (
                        window_entry["window"],
                        here,
                        window_entry["descriptor"],
                        window_entry.get("row"),
                        window_entry.get("box"),
                        window_entry["src"],
                    )
                    for window_entry in reversed(order)
                )
                continue
            # Tab gate, self-served by a stacked container at its OWN pop.
            # DFS visits siblings in child-index order, and the live dump
            # lists the layered pane BEFORE the strip — a decision taken at
            # the strip's pop arrives after the hidden page was already
            # walked. So the container decides for itself: the parent's
            # strip (cached scan, first children only), this node's own
            # child count equal to the strip's role-filtered tab count, and
            # the strip not yet evaluated this walk are the whole test, and
            # the skip set goes straight into the push loop below. A child
            # count beyond _MAX_TAB_PAGES is not a tab stack and pays no
            # probe.
            if src is not None and _MIN_TAB_COUNT <= children <= _MAX_TAB_PAGES:
                parent, container_child_index = src
                strip = _page_tab_list_index_and_child(backend, parent, tab_strips)
                if (
                    strip is not None
                    and container_child_index != strip[0]
                    and id(parent) not in tab_evaluated
                ):
                    tabs = _page_tab_children(backend, strip[1])
                    if len(tabs) >= _MIN_TAB_COUNT and children == len(tabs):
                        # Hold the parent: the evaluated key is its id.
                        tab_evaluated[id(parent)] = parent
                        why, skip = _pages_to_skip_by_selected_tab(
                            backend, strip[1], node, tabs, pages
                        )
                        if skip is not None:  # "judged" is the only answer
                            skip_children = skip  # that carries a skip set
                            if gate is not None:
                                gate.off_tabs += len(skip)
                        elif gate is not None:
                            gate.tabs_unjudged += 1
                        # (children != len(tabs): this sibling is not the
                        # stack — no count, no mark. The child that DOES
                        # answer the tab count self-evaluates on its pop.)
            # Push in REVERSE index order: the stack is LIFO, so popping
            # reproduces the toolkit's own child order. That order is the
            # sighted user's scan — tab strip and nav bar before the web
            # document — and with a capped walk it is the difference between
            # reaching the chrome and reading nothing but the article.
            for child_index in range(children - 1, -1, -1):
                if child_index in skip_children:
                    continue  # a hidden tab's page is not a subtree
                try:
                    stack.append(
                        (
                            backend.child(node, child_index),
                            here,
                            frame,
                            mark,
                            box,
                            (node, child_index),
                        )
                    )
                except Exception:
                    continue
        # Audit sweep: every witnessed multi-tab strip whose parent NO child
        # ever answered with a matching child count is an axis that stayed
        # off — count each once, after the walk, so neither child order can
        # silence it or make it jump the container's chance to self-serve.
        # A judged window's parent sits in tab_evaluated and never lands
        # here.
        for pid, (_parent, strip) in tab_witness.items():
            if pid in tab_evaluated:
                continue
            if gate is not None:
                gate.tabs_unjudged += 1
            if pages is not None:
                pages.append(_page_trace_row(backend, strip, False, "no-container"))
        return (nodes, walked, truncated, active_frame or first_frame, role_errors)

    def _wake_chromium_frames(self, backend, app) -> None:

        try:
            for i in range(backend.child_count(app)):
                backend.attributes(backend.child(app, i))
        except Exception:
            pass

    # -- activation --------------------------------------------------------
    def activate(
        self,
        node: UINode,
        verb: str | None = None,
        tab_qualified: bool = False,
        *,
        bypass_name_guard: bool = False,
    ) -> str:
        """Fire node's own action; returns the action name fired.

        `tab_qualified` marks the request as spoken with the tab role word
        ('click tab <name>') — the only phrasing that skips the destructive
        NAME guard, and only for a page tab; see the guard site.

        `bypass_name_guard` is the confirmation lane's opt-out: the CALLER
        has already classified the name and shown it to the speaker, so the
        NAME guard is skipped here. It never skips the ACTION-name guard
        below, and nothing in the normal utterance path sets it — only the
        confirmed re-fire does, and `[exec] confirm = off`.

        Refuses FIRST on the element name (skipped only for a tab-qualified
        page tab), then on the action names: the blocklist decides which
        action to fire among the SAFE ones, so a node offering ["Delete",
        "Press"] gets Press, and a node whose only action is destructive
        raises DestructiveActionError without a D-Bus call. Which action, in
        order: the caller's verb hint (case-insensitive exact match), the
        toolkit-tolerant ACTION_PREFERENCE order, then the first safe action
        — SetFocus is never an activation verb.

        A node with NO action at all, of a SELACTABLE role, is selected
        through its parent list's Selection interface instead; the answer is
        then the pseudo-action name SELECTION_ACTION. Press beats Selection
        always — selection never competes with a real action, and a failed
        selection raises, it does not fall back."""
        if node.node is None:
            raise RuntimeError(f"{node.name!r} is not a live tree node")
        if self._remote:
            return self._remote_activate(node, verb, tab_qualified, bypass_name_guard)
        backend = self._walk_backend()
        if backend is None:
            raise RuntimeError(f"atspi: {self.reason or 'no client'}")
        danger = self.dangerous()
        # The destructive NAME guard is skipped ONLY for a tab-qualified
        # request landing on a page tab: 'click tab <name>' names the target
        # kind, so the risk the guard answers — a bare 'click' landing on a
        # Close button — is absent, and a tab title like 'Deploy app servers
        # close to your users' is page prose, not a destructive label. A bare
        # 'click <name>' on such a tab arms the confirmation lane instead of
        # being refused here. The ACTION-name guard below stays in force for
        # every request, tab-qualified and confirmed alike.
        if (
            not (tab_qualified and node.role == PAGE_TAB_ROLE)
            and not bypass_name_guard
            and danger.search(node.name or "")
        ):
            raise DestructiveActionError(node.name or "<unnamed>")
        names = [action for action in node.actions if action.strip()]
        if not names:
            if node.role in SELACTABLE_ROLES and backend.select_via_parent(node.node) is not None:
                return SELECTION_ACTION
            raise RuntimeError(
                f"atspi: {node.name!r} ({node.role}) exposes "
                "no action to fire and cannot be selected "
                "via its list"
            )
        safe = [action for action in names if not danger.search(action)]
        if not safe:
            raise DestructiveActionError(
                node.name or "<unnamed>", f"only actions {', '.join(names)}"
            )
        chosen = _choose_action_name(safe, verb)
        index = node.actions.index(chosen)
        try:
            backend.do_action(node.node, index)
        except Exception as e:
            raise RuntimeError(
                f"atspi: do_action({chosen!r}) on {node.name!r} raised {e.__class__.__name__}: {e}"
            ) from e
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
        confirmation's revalidation (a confirmation never fires a
        substitute). None — never a guess — when the handle is synthetic, the
        helper was restarted or re-walked since, or either read raised: the
        caller treats None as "the thing we showed is gone" and expires the
        arm loudly."""
        if node.node is None:
            return None
        if self._remote:
            return self._remote_node_state(node)
        backend = self._walk_backend()
        if backend is None:
            return None
        try:
            return str(backend.name(node.node)), str(backend.role(node.node))
        except Exception:
            return None

    def focus(self, node: UINode) -> bool:
        """Move the toolkit's focus to `node`: the SetFocus action when the
        node exposes one, otherwise Component.grabFocus. False means this
        widget cannot be focused by name — reported, never guessed at."""
        if self._remote:
            return self._remote_focus(node)
        backend = self._walk_backend()
        if backend is None or node.node is None:
            return False
        for index, name in enumerate(node.actions):
            if name.strip().lower() in _FOCUS_ACTIONS:
                try:
                    backend.do_action(node.node, index)
                    return True
                except Exception:
                    return False
        try:
            return bool(backend.grab_focus(node.node))
        except Exception:
            return False

    def selection_state(self, node: UINode) -> int | None:
        """How many children the node's DIRECT PARENT list reports selected
        right now — the readback that gates Return-to-open: selectChild
        ADDS, so a clear-then-select is only certain to have left one
        selection when this read says so. None — never a guess — when the
        node is not a live tree node, there is no backend, or the parent /
        count read cannot be answered (no parent, no Selection interface, a
        raising read); the caller must treat None as blocking the key."""
        if node.node is None:
            return None
        if self._remote:
            return self._remote_selection_count(node)
        backend = self._walk_backend()
        if backend is None:
            return None
        try:
            parent = backend.parent(node.node)
        except Exception:
            return None
        return backend.selection_state(parent)

    # -- reporting ---------------------------------------------------------
    @property
    def aliases(self) -> Mapping[str, tuple[str, ...]]:
        """Name aliases in force ([atspi].aliases over the built-ins), for
        the caller that runs `resolve`."""
        return self._config.aliases

    def describe_actionable_nodes(
        self, nodes: Sequence[UINode], limit: int = 15
    ) -> tuple[list[str], int]:
        """(`report lines`, `total`) for the `list` sub-command: deduplicated by
        name+role, first path kept, lines capped at `limit` — a 1500-node
        tree is not a dictation target, and the point is to show what naming
        would work. The total is the full deduplicated count, so the caller
        can say honestly how much was left out."""
        every = _dedupe(nodes)
        lines = []
        for i, node in enumerate(every[:limit], 1):
            label = node.name or "<unnamed>"
            lines.append(f"{i}) {label} ({node.role}) {node.path}")
        return lines, len(every)


def _choose_action_name(safe: Sequence[str], verb: str | None) -> str:

    lower = {action.lower(): action for action in safe}
    if verb:
        hit = lower.get(normalize(verb))
        if hit:
            return hit
    for want in ACTION_PREFERENCE:
        if want in lower:
            return lower[want]
    return safe[0]


def _app_names_for_match(app_name: str | None) -> tuple[str, ...]:

    name = (app_name or "").strip().lower()
    if not name:
        return ()
    from . import identity

    short = identity.short_name(name)
    return tuple(dict.fromkeys([name, short]))


def _atspi_app_name_matches_wanted(wanted: Sequence[str], node_name: str) -> bool:

    have = normalize(node_name)
    if not have:
        return False
    for want in wanted:
        key = normalize(want)
        if key and (key == have or key in have or have in key):
            return True
    return False


def _log(msg: str) -> None:
    sys.stderr.write(f"linux_voice_access.atspi: {msg}\n")
