#!/usr/bin/env python
"""tests/test_atspi.py — named activation, headless proof.

Run:  <venv>/bin/python tests/test_atspi.py   (plain script, no framework)

`gi`/`pyatspi` exist only on the host's system python, so every check here
runs on a FAKE node-tree backend injected into AtspiHub — the same seam
tests/test_executors.py uses with runner/finder. Nothing here needs a
display, a bus or a native library; the shipped map is loaded as-is.

  1. grammar: `args = true` + match_prefixed (verb + argument capture, the
     exact-match priority, the word-boundary and longest-verb rules);
  2. resolve: every ladder rung in isolation, the ellipsis case, aliases,
     the role-word filter, de-duplication;
  3. AtspiHub over the fake tree: app-name matching (including the
     reverse-DNS identity), ghost apps, the node cap, the one-shot Chromium
     wake-poke, action choice (case-insensitive verbs, the toolkit
     preference, dangerous actions skipped), the destructive blocklist, the
     selection lane (an actionless named row is selected
     through its list, everything else refuses loudly; increment 2: the
     select is preceded by a clear, and the parent list's count reads back
     through the hub as an int or an honest null), focus, the IsEnabled
     write, and the [atspi] config validation;
  4. executors: what each of the three sub-commands reports — one match
     fires, anything else raises so deliver stays loud-and-consumed;
  5. deliver: a prefix hit consumes the utterance (never a paste), a miss
     still dictates, and a static phrase outranks a verb prefix;
  6. the debug trace: the bus candidates with their
     states and the window's pick reason, the picked window, the elements in
     the probe's dump schema, the ladder rung and alias, every verdict the
     executor can reach — and identical answers with and without a trace;
     plus the real DebugLog capture: one "atspi_trace" event and one node-dump file
     per command, nothing at all when debug mode is off;
  7. import purity with DISPLAY unset (no gi, no pyatspi, no bus);
  8. the state producer: one recalc pipeline (one walk in flight, changes
     mid-walk = exactly one trailing walk), the versioned snapshot the delivery
     path reads with a bounded wait, liveness on the producer's schedule, the
     health report, the change listener's accepted set, and the row filters.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

from dbus_fast import MessageType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import daemon
from linux_voice_access import executors
from linux_voice_access import atspi, identity
from linux_voice_access.grammar import Command, CommandMap, load_map


def raises_msg(exc: type, fn, *a, **kw) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        fn(*a, **kw)
    except exc as e:
        return str(e)
    return None


# --- the fakes ----------------------------------------------------------------


class Node:
    """One node of the fake tree: name/role/actions plus children, and the
    two things a live element can do — fire an action, take focus."""

    def __init__(
        self,
        name: str = "",
        role: str = "filler",
        actions: tuple[str, ...] = (),
        children: list[Node] = (),
        grow_on_poke: list[Node] | None = None,
        focusable: bool = True,
        raise_on_fire: bool = False,
        states: tuple[str, ...] = (),
        attrs: dict | None = None,
        rect: tuple[int, int, int, int] | None = None,
        selected_children: tuple[Node, ...] | None = (),
    ):
        self.name = name
        self.role = role
        self.actions = list(actions)
        self.children = list(children)
        #: the walk reads parents for the selection lane
        #: so the fake tree answers through the parent like the bus does
        self.parent: Node | None = None
        for child in self.children:
            child.parent = self
        self.grow_on_poke = grow_on_poke or []
        self.focusable = focusable
        self.raise_on_fire = raise_on_fire
        self.states = frozenset(states)
        #: component extents, or None for "no component interface"
        self.rect = rect
        #: GetAttributes content, so a test can say what a node reports
        self.attrs = dict(attrs or {})
        #: what a Selection interface would report: the selected CHILDREN
        #: themselves (a tab list says which page tab is active by
        #: handing the tab node back, never an index or a state), or None
        #: for "this node exposes no Selection interface at all"
        self.selected_children = None if selected_children is None else list(selected_children)
        self.fired: list[int] = []
        self.pokes = 0
        self.focus_calls = 0

    def grab_focus(self) -> bool:
        self.focus_calls += 1
        return self.focusable


class FakeBackend:
    """The duck-typed backend pair's method set over a dict tree (the host
    ATSPI probe history, tests/bench/ATSPI-STATES.md — a hub cannot tell
    the two apart)."""

    client_name = "fake"

    def __init__(self, apps: list[Node]):
        self.apps = apps
        self.root = Node(role="desktop", children=list(apps))
        #: per-desktop-child liveness verdicts for app_liveness (None = off)
        self._app_liveness: list[bool] | None = None
        self.fired: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.attr_reads = 0  # how often a walk asked for GetAttributes
        #: every select_via_parent that landed, as (element name, index)
        self.selects: list[tuple[str, int]] = []
        #: the selection lane's steps in the ORDER they reached the backend
        #: ("clear", parent label) before ("select", row, index)
        self.sel_ops: list[tuple] = []

    def desktop(self):
        return self.root

    def name(self, n) -> str:
        return n.name or ""

    def role(self, n) -> str:
        return n.role

    def child_count(self, n) -> int:
        return len(n.children)

    def is_defunct(self, node) -> bool:
        """The dead-bus-entry accessor the real backends answer (mirrors
        their DEFUNCT state read; the fake spells it in Node.states)."""
        return "defunct" in (node.states or ())

    def app_liveness(self, desktop) -> list[bool] | None:
        """Stand-in for the bounded probe: tests set `liveness` to per-child
        verdicts; None (the default) means 'cannot answer', which drives
        the walk's `is_defunct` fallback instead."""
        return self._app_liveness

    def child(self, n, i):
        return n.children[i]

    def actions(self, n):
        return list(n.actions)

    def do_action(self, n, idx: int):
        if n.raise_on_fire:
            raise RuntimeError("bus exploded")
        n.fired.append(idx)
        self.fired.append((n.name, idx))
        return True

    def has_real_component_rect(self, n):
        return True

    def rect(self, n):
        """The optional extents accessor the visibility gate falls back to.
        A node that does not carry `rect` has NO component interface: the gate
        then has no second signal and must keep the node, exactly as before."""
        return n.rect

    def selected_child_index(self, n):
        """The Selection read the two real backends answer with :
        the position, among `n`'s children with role "page tab", of the
        child the node reports as selected — the CHILD node itself is what
        a Selection interface hands back, so the fake stores that shape and
        this method mirrors PyAtspiBackend.selected_child_index exactly:
        None unless exactly one child is selected and it is one of the
        page tabs."""
        if n.selected_children is None or len(n.selected_children) != 1:
            return None
        selected = n.selected_children[0]
        pos = 0
        for child in n.children:
            if child.role != atspi.PAGE_TAB_ROLE:
                continue
            if child is selected:
                return pos
            pos += 1
        return None

    def parent_child_index(self, n):
        """The read-only half of the two real backends' selection lane
        `n`'s position among its direct parent's
        children, counted only when that parent exposes a Selection
        interface (selected_children is not None); identity first,
        role+name equality as the fallback pass."""
        parent = n.parent
        if parent is None or parent.selected_children is None:
            return None
        for i, kid in enumerate(parent.children):
            if kid is n:
                return i
        for i, kid in enumerate(parent.children):
            if kid.role == n.role and kid.name == n.name:
                return i
        return None

    def parent(self, n):
        """The backend's direct-parent accessor, as the real ones answer it
        (the hub's readback reaches the parent THROUGH the
        backend, never through the node's own attributes)."""
        return n.parent

    def selection_state(self, parent):
        """The readback the two real backends answer with: how
        many children this node reports selected — an int (0 and several
        are honest answers), None when the node is None or exposes no
        Selection interface at all."""
        if parent is None or parent.selected_children is None:
            return None
        return len(parent.selected_children)

    def select_via_parent(self, n):
        """Mirror of PyAtspiBackend.select_via_parent: locate `n`, CLEAR
        the parent's selection (selectChild ADDs, so clear-then-
        select is the shape that makes the click the only selection), move
        it onto `n`, record the landing, return the index — None when the
        lane does not exist. `sel_ops` records the two steps in the order
        they landed, so a test can pin the ORDER, not just the outcome."""
        index = self.parent_child_index(n)
        if index is None:
            return None
        parent = n.parent
        parent.selected_children.clear()
        self.sel_ops.append(("clear", parent.name or parent.role))
        parent.selected_children.append(parent.children[index])
        self.sel_ops.append(("select", n.name, index))
        self.selects.append((n.name, index))
        return index

    def attributes(self, n):
        self.attr_reads += 1
        n.pokes += 1
        if n.grow_on_poke:  # Chromium: the tree appears
            n.children.extend(n.grow_on_poke)
            n.grow_on_poke = []
        return ["toolkit:fake", *(f"{k}:{v}" for k, v in n.attrs.items())]

    def grab_focus(self, n) -> bool:
        return bool(n.grab_focus())

    def states(self, n):
        return sorted(n.states)


class NoStateBackend(FakeBackend):
    """A client that exposes no state set at all. The app's only window is
    walked (no guess needed); with several windows the walk refuses
    , so this backend never again merges two windows' elements."""

    states = None


class NoRectBackend(FakeBackend):
    """A client with no extents accessor at all (an older fake, a foreign
    binding): with empty states too, the visibility gate has no signal and the
    walk must be exactly what it was before the gate existed."""

    rect = None


class NoSelectionBackend(FakeBackend):
    """A client whose nodes expose no Selection interface and whose backend
    has no `selected_child_index` at all: the tab gate's axis must
    stay off, counted, and the walk must be what it was before the gate."""

    selected_child_index = None


class ThrowingStateBackend(FakeBackend):
    """A state query that raises mid-walk must degrade the same way."""

    def states(self, n):
        raise RuntimeError("D-Bus timeout")


class ThrowingRoleBackend(FakeBackend):
    """A role read that raises — live ATK objects do. Used to prove the walk
    counts the failure (`role_read_errors` in the trace) instead of silently
    skipping what it could not read the same lesson as the STATE_
    constants)."""

    def role(self, n):
        if n.name == "poison":
            raise RuntimeError("D-Bus timeout")
        return super().role(n)


class ThrowingAttrBackend(FakeBackend):
    """A GetAttributes that raises: the docs trace has to swallow it —
    an attribute the toolkit will not answer is a finding (uri ""), never a
    broken walk."""

    def attributes(self, n):
        self.attr_reads += 1
        n.pokes += 1
        raise RuntimeError("D-Bus timeout")


def app(*names_nodes, name: str = "konsole") -> Node:
    """An application node named `name` with the given children."""
    return Node(name=name, role="application", children=list(names_nodes))


def hub_for(
    *apps: Node,
    sleeper=None,
    cap: int = atspi.WALK_CAP,
    budget_s: float = 10.0,
    config_path: Path | None = None,
    runner=None,
    backend_cls=FakeBackend,
    **hub_kwargs,
) -> tuple[atspi.AtspiHub, FakeBackend]:
    be = backend_cls(list(apps))
    hub = atspi.AtspiHub(
        be,
        sleeper=sleeper or (lambda s: None),
        cap=cap,
        budget_s=budget_s,
        config_path=config_path,
        runner=runner or (lambda *a, **k: None),
        **hub_kwargs,
    )
    return hub, be


def test_the_active_windows_tree_is_walked_whatever_the_bus_order_and_unlabeled_windows_walk_nothing():
    """One program is several application nodes on the bus (one per window),
    so the state set — not the walk order — has to decide which window a
    name belongs to. When no toolkit says, the merged walk reports duplicates
    instead of guessing."""

    def win(title, states=(), label="New Tab"):
        return Node(
            title, "frame", children=[Node(label, "push button", ("Press",))], states=states
        )

    bg = app(win("Background window"), name="konsole")
    act = app(win("Active window", ("active",)), name="konsole")
    h, _ = hub_for(bg, act)  # background first on the bus
    nodes = h.interactive("konsole")
    assert len(nodes) == 1 and "frame:Active window" in nodes[0].path, (
        "the active window's tree is the one walked"
    )
    h, _ = hub_for(act, bg)  # and in the other bus order
    nodes = h.interactive("konsole")
    assert len(nodes) == 1 and "frame:Active window" in nodes[0].path, (
        "bus order cannot outvote the active state"
    )
    h, _ = hub_for(app(win("Only window"), name="konsole"))
    assert h.interactive("konsole")[0].path == "application/frame:Only window/push button", (
        "the window title lands in the path, so a report says WHERE"
    )
    h, _ = hub_for(
        app(win("Background window"), win("Active window", ("focused",)), name="konsole")
    )
    nodes = h.interactive("konsole")
    assert len(nodes) == 1 and "frame:Active window" in nodes[0].path, (
        "inside one app node only the focused frame is walked"
    )
    h, _ = hub_for(app(win("A"), win("B"), name="konsole"))  # no states
    assert h.interactive("konsole") == [], (
        "no state anywhere and two windows: the walk walks nothing and "
        "refuses (VS-85 owner ruling 2026-12-13)"
    )
    h, _ = hub_for(bg, act, backend_cls=NoStateBackend)
    assert len(h.interactive("konsole")) == 2, (
        "a client with no state accessor falls back the same way"
    )
    h, _ = hub_for(bg, act, backend_cls=ThrowingStateBackend)
    assert len(h.interactive("konsole")) == 2, (
        "a state query that raises degrades to the merged walk"
    )
    quiet = app(
        Node(
            "w",
            "frame",
            states=("showing", "visible"),
            children=[Node("Tab", "push button", ("Press",))],
        ),
        name="konsole",
    )
    h, be = hub_for(quiet)
    assert (
        atspi._app_active_state_rank(h.backend(), be.apps[0]) == 0
        and len(h.interactive("konsole")) == 1
    ), "showing/visible alone is not mistaken for active"


def test_a_frame_that_reports_active_excludes_every_other_frame_of_the_app_from_the_walk():
    """Frames under ONE app node are exclusive, not merely first: a frame
    that says `active`/`focused` is the only one walked, so a background
    window of the same program is neither pooled nor dumped, whatever the
    cap. All frames are walked only where no state is readable anywhere, and
    there a name in two frames comes back as two candidates, never a pick."""

    def frame(title, states=(), widgets=(("push button", "Save"),)):
        return Node(
            title,
            "frame",
            states=states,
            children=[Node(label, role, ("Press",)) for role, label in widgets],
        )

    # [active "Editor", plain "Notes"]: the cap must not rescue "Notes".
    h, _ = hub_for(
        app(
            frame("Editor", ("active",)),
            frame("Notes", (), (("push button", "Search notes"),)),
            name="konsole",
        ),
        cap=8000,
    )
    tr = {}
    pool = h.interactive("konsole", trace=tr)
    assert [n.name for n in pool] == ["Save"], (
        "a background frame of the same program is not walked"
    )
    assert atspi.resolve(pool, "search notes", atspi.BUILTIN_ALIASES) == [], (
        "its name is therefore unresolvable, not misclicked"
    )
    assert tr["nodes"] and all(d["frame"].split("|")[0] == "Editor" for d in tr["nodes"]), (
        "the dump holds only the active frame's elements"
    )
    assert [(r["name"], r["walked"], r["reason"]) for r in tr["frames"]] == [
        ("Editor", True, "active-state"),
        ("Notes", False, "background"),
    ], "the trace says which frame was walked and which was skipped"
    assert len(tr["frames"]) == 2, "the poke re-walk adds no duplicate frame rows"

    # No states anywhere: both frames walked, a shared name unresolved.
    both = app(
        frame("A", (), (("push button", "Sync"),)),
        frame("B", (), (("toggle button", "Sync"),)),
        name="konsole",
    )
    h, _ = hub_for(both)
    tr = {}
    pool = h.interactive("konsole", trace=tr)
    assert (
        pool == []
        and len(tr["frames"]) == 2
        and all(not r["walked"] and r["reason"] == "no-window-match" for r in tr["frames"])
    ), (
        "with no state readable and two frames the walk walks NOTHING "
        "and names the refusal (VS-85 owner ruling 2026-12-13: nothing, "
        "and say why, beats numbers on windows nobody is looking at)"
    )

    # The app node itself marked, no frame marked: no finer signal exists.
    marked = Node(
        name="konsole",
        role="application",
        states=("active",),
        children=[
            frame("A", (), (("push button", "Sync"),)),
            frame("B", (), (("toggle button", "Sync"),)),
        ],
    )
    h, _ = hub_for(marked)
    tr = {}
    pool = h.interactive("konsole", trace=tr)
    assert len(pool) == 2 and all(r["walked"] for r in tr["frames"]), (
        "an app node that is the marked one walks all its frames"
    )

    # One frame per app node, with and without states: as before.
    h, _ = hub_for(app(frame("Solo", ("active",)), name="konsole"))
    tr = {}
    assert [n.name for n in h.interactive("konsole", trace=tr)] == ["Save"] and [
        (r["name"], r["walked"]) for r in tr["frames"]
    ] == [("Solo", True)], "a single active frame is unchanged"
    h, _ = hub_for(app(frame("Solo"), name="konsole"))
    tr = {}
    assert [n.name for n in h.interactive("konsole", trace=tr)] == ["Save"] and tr["frames"][0][
        "reason"
    ] == "no-states-fallback", "a single stateless frame is unchanged"


N = atspi.UINode


def ui(name, role="push button", actions=("Press",), path="tool bar"):
    return N(name=name, role=role, actions=actions, path=path, node=object())


# --- 1. grammar: args = true, match_prefixed -----------------------------------

VERB = Command(say="click", raw="click", action="atspi", target="click", args=True)
FOCUS = Command(say="focus on", raw="focus on", action="atspi", target="focus", args=True)
ENTER = Command(say="enter", raw="enter", action="keys", target="Return", aliases=("press enter",))
WHAT = Command(
    say="list clickable",
    raw="list clickable",
    action="atspi",
    target="list",
)
STATIC_ON = Command(say="focus on", raw="focus on", action="keys", target="Alt+grave")
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(VERB, FOCUS, ENTER, WHAT))


def test_a_verb_command_captures_its_argument_only_when_the_phrase_starts_with_the_verb_and_the_longest_verb_wins():
    assert MAP.match_prefixed_command("Click the Save As… button") == (
        VERB,
        "the save as button",
    ), "verb + argument captured, normalized"
    assert MAP.match_prefixed_command("click save as") == (VERB, "save as"), (
        "'click save as' -> (click, 'save as')"
    )
    assert MAP.match_prefixed_command("click") == (VERB, ""), (
        "bare verb answers with an empty argument"
    )
    assert MAP.match_prefixed_command("clicky thing") is None, (
        "'clicky thing' matches no verb (word boundary)"
    )
    assert MAP.match_prefixed_command("please click the ok button later") is None, (
        "a sentence that merely contains the verb matches nothing"
    )
    assert MAP.match_prefixed_command("focus on the url bar") == (FOCUS, "the url bar"), (
        "multi-word verb captures its own argument"
    )
    assert (
        MAP.match_command("list clickable!") is WHAT
        and MAP.match_command("list clickable") is WHAT
        and MAP.match_command("list clickable now") is None
    ), "'list clickable' stays an exact-match command"
    assert MAP.match_prefixed_command("enter the room") is None, (
        "non-verb entries never answer a prefix query"
    )
    assert CommandMap(
        path=Path("/t"),
        sha256="",
        commands=(
            Command(say="focus", raw="focus", action="atspi", target="focus", args=True),
            Command(say="focus on", raw="focus on", action="atspi", target="focus", args=True),
        ),
    ).match_prefixed_command("focus on url bar") == (FOCUS, "url bar"), (
        "the longest verb wins when two could match"
    )
    assert (
        CommandMap(path=Path("/t"), sha256="", commands=(VERB, STATIC_ON)).match_command("focus on")
        is STATIC_ON
        and CommandMap(
            path=Path("/t"), sha256="", commands=(VERB, STATIC_ON)
        ).match_prefixed_command("focus on url bar")
        is None
    ), "a static phrase's words give no verb (only args=true answers)"
    assert "click" in MAP.phrases() and "list clickable" in MAP.phrases(), (
        "phrases() still lists a verb (the vocab check must see it)"
    )
    assert MAP.match_command("click") is VERB, "match() still answers the exact verb phrase"


# --- 2. resolve: the ladder ---------------------------------------------------

TREE = [
    ui("Save As…", "menu item", ("Press",), "menu bar/file"),
    ui("Save", "menu item", ("Press",), "menu bar/file"),
    ui("New Tab", "push button", ("Press",), "tool bar"),
    ui("URL Bar", "entry", (), "tool bar/navigator"),
    ui("OK", "push button", ("press", "Toggle"), "dialog/button box"),
    ui("OK", "push button", ("press",), "dialog/button box"),  # duplicate
    ui("Search and Address Bar", "entry", (), "tool bar/navigator"),
    ui("First Tab", "page tab", ("Press",), "notebook/tab list"),
    ui("Revert to Saved", "menu item", ("Press",), "menu bar/file"),
]


def r(names_or_nodes, query, aliases=None):
    nodes = names_or_nodes if isinstance(names_or_nodes, list) else TREE
    return [
        (n.name, n.role)
        for n in atspi.resolve(nodes, query, atspi.BUILTIN_ALIASES if aliases is None else aliases)
    ]


def test_resolution_walks_exact_then_normalized_then_prefix_then_words_then_slack_and_returns_nothing_on_a_miss():
    assert r(TREE, "Save") == [("Save", "menu item")], (
        "rung 1 exact name wins over every later rung"
    )
    assert r(TREE, "new TAB") == [("New Tab", "push button")], "rung 2 exact after normalize (case)"
    assert r(TREE, "sav") == [("Save As…", "menu item"), ("Save", "menu item")], (
        "rung 3 name starts with the query (best first, all of them)"
    )
    assert r(TREE, "tab new") == [("New Tab", "push button")], (
        "rung 4 every query word in the name, any order"
    )
    assert r(TREE, "okk") == [("OK", "push button")], "rung 5 difflib slack at 0.8"
    assert r(TREE, "zzzz teleport") == [], "no rung answers -> [] (never a guess)"
    assert r(TREE, "ok") == [("OK", "push button")], (
        "identical name+role entries collapse to one candidate"
    )
    assert r(TREE, "   ") == [], "empty query is no query"


def test_save_as_still_matches_a_node_named_save_as_with_a_trailing_ellipsis():
    assert r(TREE, "save as") == [("Save As…", "menu item")], (
        "'save as' finds Save As… (ellipsis is punctuation)"
    )
    assert r(TREE, "saveas") == [("Save As…", "menu item"), ("Save", "menu item")], (
        "a run-together 'saveas' is what the slack rung is for"
    )


def test_a_config_alias_adds_a_spoken_name_without_touching_the_builtin_aliases():
    assert r(TREE, "address bar") == [("Search and Address Bar", "entry")], (
        "built-in alias 'address bar' reaches the exposed name"
    )
    assert r(TREE, "url bar") == [("URL Bar", "entry")], (
        "'url bar' resolves to the entry named URL Bar"
    )
    assert r(TREE, "the green button", {"the green button": ("New Tab",)}) == [
        ("New Tab", "push button")
    ] and r(TREE, "address bar") == [("Search and Address Bar", "entry")], (
        "a config alias adds a name without touching the built-ins"
    )


def test_a_role_word_in_the_query_filters_the_pool_and_a_role_word_inside_a_name_still_resolves():
    assert r(TREE, "tab") == [("First Tab", "page tab")], (
        "role word filters the pool: 'tab' means the page tab"
    )
    assert r(TREE, "new tab") == [("New Tab", "push button")], (
        "a role word that is part of the name still resolves"
    )
    assert r(TREE, "menu save") == [("Save", "menu item")], (
        "'menu save' prefers menu items over the button fallback"
    )
    assert r(TREE, "button save") == [("Save", "menu item")], (
        "'button save' finds the name even in the wrong role (fallback)"
    )
    assert r(TREE, "button") == [("New Tab", "push button"), ("OK", "push button")], (
        "a bare role word lists that role, de-duplicated"
    )


# --- 3. the hub over the fake tree --------------------------------------------


def test_the_walk_finds_its_app_on_the_bus_by_short_name_and_walks_nothing_without_an_identity():
    button = Node("New Tab", "push button", ("Press",))
    frame = Node("Window", "frame", children=[button])
    h, _ = hub_for(
        app(frame, name="konsole"),
        Node(
            name="Dolphin", role="application", children=[Node("Home", "push button", ("Press",))]
        ),
        Node(name="ghost", role="application"),
    )
    assert [(n.name, n.role) for n in h.interactive("konsole")] == [("New Tab", "push button")], (
        "identity name finds its app on the bus"
    )
    assert [n.name for n in h.interactive("dolphin")] == ["Home"], "bus name case does not matter"
    assert [n.name for n in h.interactive("org.kde.dolphin")] == ["Home"], (
        "reverse-DNS identity matches by short name"
    )
    assert h.interactive("ghost") == [], "an app with no windows is a ghost: []"
    assert h.interactive("firefox") == [], "an app not on the bus is []"
    assert h.interactive(None) == [] and h.interactive("") == [], (
        "no focused identity is [] (never walk everything)"
    )


def test_only_interactive_roles_are_walked_and_the_node_cap_bounds_the_walk():
    deep = Node("Deep", "menu item", ("Press",))
    frame = Node(
        "Window",
        "frame",
        children=[
            Node("Toolbar", "tool bar", children=[Node("Save", "push button", ("Press",), [deep])]),
            Node("Label", "label", children=[Node("Static text", "text")]),
        ],
    )
    h, _ = hub_for(app(frame))
    nodes = h.interactive("konsole")
    assert [n.name for n in nodes] == ["Save", "Deep"], (
        "interactive roles are walked, non-interactive ones are not"
    )
    assert nodes[0].path.endswith("frame/tool bar") or "tool bar" in nodes[0].path, (
        "path is a short role breadcrumb"
    )
    capped, _ = hub_for(app(frame), cap=2)
    assert len(capped.interactive("konsole")) <= 2, "the node cap bounds the walk"


def test_state_constants_resolve_across_the_namespaces_pyatspi_uses_and_a_build_with_none_says_so_loudly():
    """The AT-SPI state constants are resolved across the namespaces pyatspi
    has used them in, once per client, and a build that has none says so out
    loud — a silently empty state set degrades every window rule to walk-all
    and looks like an app that exposes nothing."""
    import contextlib
    import io
    import types

    labels = ("active", "focused", "showing", "visible")

    def ns(name, count=4):
        """A stand-in for one of the namespaces, holding the first `count`
        of the four STATE_* constants."""
        m = types.ModuleType(name)
        for i, lab in enumerate(labels[:count]):
            setattr(m, f"STATE_{lab.upper()}", 100 + i)
        return m

    def state_type():
        """The typelib's `Atspi.StateType`: ACTIVE, FOCUSED, ... as attributes."""
        return types.SimpleNamespace(**{lab.upper(): 200 + i for i, lab in enumerate(labels)})

    got, api = atspi._resolve_state_constants(ns("pyatspi_top"))
    assert api == "pyatspi_top" and sorted(got) == sorted(labels), (
        "constants come from the pyatspi module itself when it has them"
    )

    saved = dict(sys.modules)
    try:
        sys.modules["pyatspi_sub"] = ns("pyatspi_sub", count=0)
        sys.modules["pyatspi_sub.state"] = ns("pyatspi_sub.state")
        got, api = atspi._resolve_state_constants(sys.modules["pyatspi_sub"])
        assert api == "pyatspi_sub.state" and sorted(got) == sorted(labels), (
            "the state submodule is the next namespace tried"
        )

        gi = types.ModuleType("gi")
        gi.require_version = lambda *a, **k: None
        repo = types.ModuleType("gi.repository")
        repo.Atspi = types.SimpleNamespace(StateType=state_type())
        sys.modules["gi"] = gi
        sys.modules["gi.repository"] = repo
        sys.modules["pyatspi_gi"] = ns("pyatspi_gi", count=0)
        got, api = atspi._resolve_state_constants(sys.modules["pyatspi_gi"])
        assert api == "Atspi.StateType" and sorted(got) == sorted(labels), (
            "the Atspi typelib is the third namespace, reached through gi"
        )

        def boom(*a, **k):
            raise ValueError("typelib not available")

        gi.require_version = boom
        sys.modules["pyatspi_none"] = ns("pyatspi_none", count=3)
        got, api = atspi._resolve_state_constants(sys.modules["pyatspi_none"])
        assert got == {} and api == "unknown", (
            "three of four constants is not a usable namespace, and a "
            "client with none reports unknown"
        )

        be = atspi.PyAtspiBackend(ns("pyatspi_cached"))
        assert be.states_api == "" and be.state_constants() and be.states_api == "pyatspi_cached", (
            "the winning namespace is recorded for the trace"
        )
        del be._pyatspi_module.STATE_ACTIVE  # the client object changes shape...
        assert sorted(be.state_constants()) == sorted(labels), (
            "and the lookup happens once, cached on the client"
        )

        drift = atspi.PyAtspiBackend(ns("pyatspi_drift", count=0))

        class _AllStates:
            """A node that answers the REAL accessor name with every state
            set — so a `{}` constant lookup is the only thing that can make
            this client read nothing."""

            def get_state_set(self):
                return types.SimpleNamespace(contains=lambda c: True)

        node = _AllStates()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            assert drift.states(node) == frozenset(), (
                "a drift build reads no states even from a node that has them all"
            )
            assert drift.states_api == "unknown", "and its states_api says unknown"
        assert err.getvalue().count("state constants not found") == 1, (
            "the degradation is logged once, not per node"
        )
    finally:
        sys.modules.clear()
        sys.modules.update(saved)

    class DriftBackend(FakeBackend):
        """A client that looked for its constants and found none: the trace
        check does not need a whole pyatspi surface."""

        states_api = "unknown"

        def state_constants(self):
            self.lookups = getattr(self, "lookups", 0) + 1
            return {}

    drift = app(
        Node("w", "frame", states=("active",), children=[Node("T", "page tab", ("Press",))]),
        name="konsole",
    )
    h, _ = hub_for(drift, backend_cls=DriftBackend)
    tr = {}
    h.interactive("konsole", trace=tr)
    assert tr["states_api"] == "unknown" and h.backend().lookups == 1, (
        "a traced walk records where the constants came from"
    )
    h, _ = hub_for(drift)
    tr = {}
    h.interactive("konsole", trace=tr)
    assert "states_api" not in tr, "a client that cannot say leaves the key out"


def test_a_capped_walk_visits_children_in_toolkit_order_so_browser_chrome_outranks_web_content():
    """A capped walk decides what is clickable, so it must visit children in
    the toolkit's own order — a browser lists its tab strip and toolbars
    BEFORE the page — and give a document window the room that needs. Measured
    failure (capture session-20261127T170359): a Firefox walk that visited
    backwards used all 1500 nodes on web content and offered no chrome."""

    def browser(junk_role="document web"):
        tabs = Node(
            "Page tab list",
            "page tab list",
            children=[
                Node("Probe Item - Wikipedia", "page tab", ("Press",)),
                Node("New Tab", "page tab", ("Press",)),
            ],
        )
        bar = Node(
            "tool bar",
            "tool bar",
            children=[
                Node("Open menu", "push button", ("Press",)),
                Node("Home", "push button", ("Press",)),
            ],
        )
        body = Node(
            "Web Content",
            junk_role,
            children=[Node(f"citation {i}", "link", ("jump",)) for i in range(12)],
        )
        return app(
            Node(
                "Probe Item - Mozilla Firefox",
                "frame",
                states=("active",),
                children=[tabs, bar, body],
            ),
            name="firefox",
        )

    h, _ = hub_for(browser())
    assert [n.name for n in h.interactive("firefox")] == [
        "Probe Item - Wikipedia",
        "New Tab",
        "Open menu",
        "Home",
    ] + [f"citation {i}" for i in range(12)], (
        "elements are collected in child-index order: chrome, then the page"
    )
    pool = h.interactive("firefox")
    assert [n.name for n in atspi.resolve(pool, "probe item", atspi.BUILTIN_ALIASES)] == [
        "Probe Item - Wikipedia"
    ], "a browser TAB is now in the pool the resolver answers from"
    assert [n.name for n in atspi.resolve(pool, "hamburger menu", atspi.BUILTIN_ALIASES)] == [
        "Open menu"
    ], "and so is the nav-bar app menu, via the new alias"
    assert all(
        [n.name for n in atspi.resolve(pool, phrase, atspi.BUILTIN_ALIASES)] == ["Open menu"]
        for phrase in ("hamburger", "hamburger menu", "app menu")
    ), (
        "every hamburger phrasing reaches it (the name is unverified, "
        "the alias is harmless either way)"
    )

    # The document allowance, measured against the same tree with a role that
    # is not a document. The walk pops the document as its 9th node (the tab
    # strip and nav bar are walked first), and only a walk that gets that far
    # raises its own allowance — so the cap here is 9. With 8 the walk stops
    # one node short of the document and truncates, exactly like the filler
    # case below.
    h, _ = hub_for(browser(), cap=9)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert len(nodes) == 16 and tr["truncated"] is False, (
        "a document window is walked past the small cap, not truncated by it"
    )
    h, _ = hub_for(browser(junk_role="filler"), cap=8)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert [n.name for n in nodes] == [
        "Probe Item - Wikipedia",
        "New Tab",
        "Open menu",
        "Home",
    ] and tr["truncated"] is True, "a window with no document keeps the small allowance and says so"


def test_an_application_entry_marked_defunct_is_skipped_before_any_deep_read():
    """A dead app's bus entry answers DEFUNCT from the client's cache, but
    EVERY deeper accessor — childCount first — waits out the D-Bus timeout
    (15.02 s under x11): through the helper's 10 s request budget that one
    linger restarts the helper twice and the utterance answers
    'nothing clickable'. The walk must never read a defunct entry's
    subtree at all."""

    class CountingAppReads(FakeBackend):
        def __init__(self, apps: list[Node]):
            super().__init__(apps)
            self.read_apps: list[str] = []

        def child_count(self, node) -> int:
            if node.role == "application":
                self.read_apps.append(node.name)
            return super().child_count(node)

    dead = Node(
        "firefox",
        "application",
        states=("defunct",),
        children=[
            Node(
                "Ghost - Mozilla Firefox",
                "frame",
                states=("active",),
                children=[Node("stale link", "link", ("jump",))],
            )
        ],
    )
    live = Node(
        "Firefox",
        "application",
        children=[
            Node(
                "Article - Mozilla Firefox",
                "frame",
                states=("active",),
                children=[Node("Notes field", "entry", ("Press",))],
            )
        ],
    )
    hub, counted = hub_for(dead, live, backend_cls=CountingAppReads)
    pool = hub.interactive("firefox")
    assert [node.name for node in pool] == ["Notes field"], (
        "the live same-named app answers the walk; the defunct entry contributes nothing"
    )
    assert counted.read_apps and all(name != "firefox" for name in counted.read_apps), (
        "child_count never ran for the defunct entry — its subtree is never "
        f"touched (apps read: {counted.read_apps})"
    )
    traced_no_match = {}
    hub.interactive("no-such-app", trace=traced_no_match)
    assert [
        row
        for row in traced_no_match.get("bus_apps", [])
        if row["children"] == atspi._DEFUNCT_BUS_ROWS
    ] == [{"name": "firefox", "children": atspi._DEFUNCT_BUS_ROWS}], (
        "the trace names the skipped entry instead of hiding it"
    )


def test_an_entry_the_liveness_probe_condemns_is_skipped_before_any_accessor():
    """The wayland shape: the entry is NOT dead — xdg-desktop-portal's
    process lives — but its atk-bridge died at startup, so no state read
    answers instantly and every pyatspi accessor, name first, waits
    15.01 s. Only the bounded GetState probe can tell; the walk must
    trust its verdict before touching the entry. Unlike the defunct
    test, the fake entry carries no defunct state: only `app_liveness`
    condemns it."""

    class CountingAppReads(FakeBackend):
        def __init__(self, apps: list[Node]):
            super().__init__(apps)
            self.read_apps: list[str] = []

        def child_count(self, node) -> int:
            if node.role == "application":
                self.read_apps.append(node.name)
            return super().child_count(node)

    stalled = Node(
        "stalled portal",
        "application",
        children=[
            Node(
                "Portal window",
                "frame",
                states=("active",),
                children=[Node("stale link", "link", ("jump",))],
            )
        ],
    )
    live = Node(
        "Dolphin",
        "application",
        children=[
            Node(
                "folder — Dolphin",
                "frame",
                states=("active",),
                children=[Node("file-b-001.txt", "link", ("jump",))],
            )
        ],
    )
    hub, counted = hub_for(stalled, live, backend_cls=CountingAppReads)
    counted._app_liveness = [False, True]
    pool = hub.interactive("dolphin")
    assert [node.name for node in pool] == ["file-b-001.txt"], (
        "the live app answers the walk; the probe-condemned entry contributes nothing"
    )
    assert counted.read_apps and all(name != "stalled portal" for name in counted.read_apps), (
        "no accessor touched the condemned entry (apps read: "
        f"{counted.read_apps})"
    )
    traced_no_match = {}
    hub.interactive("no-such-app", trace=traced_no_match)
    assert [
        row
        for row in traced_no_match.get("bus_apps", [])
        if row["children"] == atspi._UNRESPONSIVE_BUS_ROWS
    ] == [{"name": "entry-0", "children": atspi._UNRESPONSIVE_BUS_ROWS}], (
        "the trace names the skipped entry instead of hiding it"
    )


def test_the_real_liveness_probe_conds_only_the_entries_that_answered_nothing_and_reports_the_batch():
    """The probe decides which apps the walk may read, so its own verdicts are
    production behaviour — and no other test reads them, because every walk
    test stubs `app_liveness`. Called here directly over a fake
    bus: a rich state set lives, DEFUNCT dies, an empty answer dies only when
    the confirming re-probe is empty too, a refused call dies, and the batch
    states its outcome in the log whether or not anything died."""

    class StubBus:
        """Answers `GetState` per service from a queue, so one entry can be
        asked twice and the count of asks is visible."""

        def __init__(self, answers: dict[str, list[object]]):
            self.answers, self.asked = answers, []

        def call_sync(self, service, path, interface, method, parameters, reply_type, flags,
                      timeout_msec, cancellable):
            self.asked.append((service, timeout_msec))
            answer = self.answers[service].pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return types.SimpleNamespace(unpack=lambda: (answer,))

    live_masks = [1124073728, 0]  # a live ATK on this box, read off the guest
    empty_masks = [0, 0]  # the wayland xdg-desktop-portal entry's answer
    stub_modules: dict[str, types.ModuleType] = {}
    if "gi.repository" not in sys.modules:
        # The probe's client library is imported inside its body (the helper is
        # the only process that touches gi), so on a host without pygobject the
        # two call sites need minimal stand-ins: nothing here calls them.
        gi_package = types.ModuleType("gi")
        repository = types.ModuleType("gi.repository")
        gio_package = types.ModuleType("gi.repository.Gio")
        glib_package = types.ModuleType("gi.repository.GLib")
        gio_package.DBusCallFlags = types.SimpleNamespace(NONE=0)
        glib_package.Variant = lambda fmt, value: (fmt, value)
        glib_package.VariantType = lambda fmt: fmt
        repository.Gio, repository.GLib = gio_package, glib_package
        gi_package.repository = repository
        stub_modules = {
            "gi": gi_package,
            "gi.repository": repository,
            "gi.repository.Gio": gio_package,
            "gi.repository.GLib": glib_package,
        }
    bus = StubBus(
        {
            "rich": [live_masks],
            "empty_twice": [empty_masks, empty_masks],
            "empty_then_rich": [empty_masks, live_masks],
            "defunct": [[live_masks[0] | (1 << 6), 0]],
            "refused": [RuntimeError("D-Bus call was cancelled")],
        }
    )
    entries = [(name, "/org/a11y/atspi/accessible/root")
               for name in ("rich", "empty_twice", "empty_then_rich", "defunct", "refused")]
    logs: list[str] = []
    sys.modules.update(stub_modules)
    real_log, atspi._log = atspi._log, logs.append
    try:
        verdicts = atspi._probe_app_liveness(bus, 1 << 6, entries)
    finally:
        atspi._log = real_log
        for name in stub_modules:
            del sys.modules[name]
    assert verdicts == [True, False, True, False, False], (
        "only a self-declared death is condemned: DEFUNCT, an empty answer twice, or no answer "
        f"at all — an entry empty once then rich is a startup race and stays walked ({verdicts})"
    )
    assert [service for service, _ in bus.asked].count("empty_twice") == 2 and (
        [service for service, _ in bus.asked].count("rich") == 1
    ), f"an empty answer is re-probed exactly once, a rich one never (asked: {bus.asked})"
    assert len(logs) == 1 and "liveness: 2/5" in logs[0] and "RuntimeError" in logs[0], (
        "the batch reports itself every time, naming the first failure: "
        f"{logs}"
    )


def test_the_walk_raises_its_own_allowance_when_a_document_node_arrives_midwalk_rather_than_truncating_at_the_cap():
    """Who decides the size of the walk: the walk itself —
    one walk, one truth. The measured failure (capture
    session-20261127T182722, and the VM run): a live Firefox
    frame lists 31 children — 25 collapsed menu pieces first — and keeps the
    `document web` inside a scroll pane around child 26. The separate
    pre-scan that used to size the walk looked only at the frame's first 24
    children, answered False in silence, the 6000-node allowance never
    engaged, and no article link was reachable. The allowance now raises
    mid-walk, at the document node itself."""

    def page(deeper: bool = False, doc_role: str = "document web"):
        chrome = Node(
            "tool bar",
            "tool bar",
            children=[
                Node("Open menu", "push button", ("Press",)),
                Node("Home", "push button", ("Press",)),
            ],
        )
        pad = [Node(f"filler {i}", "filler") for i in range(4)]
        links = [Node(f"citation {i}", "link", ("jump",)) for i in range(30)]
        doc = Node("Web Content", doc_role, children=links)
        body = Node("scroll pane", "panel", children=[doc]) if deeper else doc
        return app(
            Node(
                "Probe Item - Mozilla Firefox",
                "frame",
                states=("active",),
                children=[chrome, *pad, body],
            ),
            name="firefox",
        )

    # The document pops as the 11th node of the walk (app, frame, tool bar,
    # its two buttons, four fillers, the scroll pane, and the document one
    # level deeper). A cap of 11 is where the old walk truncated and the new
    # one instead raises its own allowance.
    h, _ = hub_for(page(deeper=True), cap=11)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert len(nodes) == 32 and tr["truncated"] is False and tr["walked"] > 11, (
        "a document one level deeper engages the big allowance: chrome AND page, nothing truncated"
    )
    assert [(r["document"], r["walked"]) for r in tr["frames"]] == [(True, True)], (
        "and the window row records the document the walk itself reached"
    )
    h, _ = hub_for(page(doc_role="panel"), cap=8)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert (
        [n.name for n in nodes] == ["Open menu", "Home"]
        and tr["truncated"] is True
        and [(r["document"], r["walked"]) for r in tr["frames"]] == [(False, True)]
    ), (
        "a window with no document keeps the small allowance, and says "
        "document: false rather than nothing"
    )

    # The measured Firefox shape: the tool bar, then 25
    # collapsed menu pieces — frame children 2 through 26, past any
    # first-row scan — then a filler, and the scroll pane with the page only
    # at child 28. The walk pops through all of it and raises the allowance
    # when the document itself arrives as node 33 of the walk.
    gecko = app(
        Node(
            "Probe Item - Mozilla Firefox",
            "frame",
            states=("active",),
            children=[
                Node(
                    "tool bar",
                    "tool bar",
                    children=[
                        Node("Open menu", "push button", ("Press",)),
                        Node("Home", "push button", ("Press",)),
                    ],
                ),
                *[Node("", "menu", states=("enabled", "selectable")) for _ in range(25)],
                Node("filler", "filler"),
                Node(
                    "scroll pane",
                    "panel",
                    children=[
                        Node(
                            "Web Content",
                            "document web",
                            children=[Node(f"citation {i}", "link", ("jump",)) for i in range(30)],
                        )
                    ],
                ),
            ],
        ),
        name="firefox",
    )
    h, _ = hub_for(gecko, cap=33)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert [n.name for n in nodes] == ["Open menu", "Home"] + [
        f"citation {i}" for i in range(30)
    ] and tr["truncated"] is False, (
        "links behind 27 children of chrome and closed-menu junk are "
        "reachable: the allowance raised at the document, not at child 24"
    )
    h, _ = hub_for(gecko, cap=32)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert (
        [n.name for n in nodes] == ["Open menu", "Home"]
        and tr["truncated"] is True
        and [(r["document"], r["walked"]) for r in tr["frames"]] == [(False, True)]
    ), (
        "a walk that stops one pop before the document never raised its "
        "allowance: truncated, no links, document false"
    )

    # A hidden tab's document pops too, but the gate prunes it, and
    # content nobody can see buys no room: the walk truncates on the 40-node
    # panel behind it exactly as if the frame held no document at all.
    hidden = app(
        Node(
            "Probe Item - Mozilla Firefox",
            "frame",
            states=("active",),
            children=[
                Node(
                    "Web Content",
                    "document web",
                    states=("enabled", "selectable", "focusable"),
                    children=[Node(f"citation {i}", "link", ("jump",)) for i in range(30)],
                ),
                Node("panel", "panel", children=[Node(f"filler {i}", "filler") for i in range(40)]),
            ],
        ),
        name="firefox",
    )
    h, _ = hub_for(hidden, cap=8)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert (
        tr["truncated"] is True
        and tr["prune"]["docs_hidden"] == 1
        and not any(n.role == "link" for n in nodes)
        and [(r["document"], r["walked"]) for r in tr["frames"]] == [(False, True)]
    ), (
        "a document that is not on screen is pruned and does NOT raise "
        "the allowance: the walk truncates, the row stays false"
    )

    # A role read that raises is neither a document nor a silent skip: the
    # walk works past it, and the capture counts the failures — the
    # doctrine, now `role_read_errors` instead of a pre-scan error string.
    poison = app(
        Node(
            "Probe Item - Mozilla Firefox",
            "frame",
            states=("active",),
            children=[
                Node(
                    "tool bar",
                    "tool bar",
                    children=[
                        Node("Open menu", "push button", ("Press",)),
                        Node("Home", "push button", ("Press",)),
                    ],
                ),
                Node(
                    "poison",
                    "filler",
                    children=[
                        Node(
                            "Web Content",
                            "document web",
                            children=[Node("citation 0", "link", ("jump",))],
                        )
                    ],
                ),
            ],
        ),
        name="firefox",
    )
    h, _ = hub_for(poison, cap=8, backend_cls=ThrowingRoleBackend)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert [n.name for n in nodes] == ["Open menu", "Home"] and tr.get(
        "role_read_errors", 0
    ) >= 1, (
        "a walk past a raising role read still pools the chrome, and "
        "role_read_errors says how many role reads failed"
    )


def test_the_window_named_by_the_kwin_caption_is_the_only_one_walked_when_the_toolkit_reports_no_states():
    """Which window the speaker is looking at when the toolkit says nothing
    . Owner ruling: what the speaker cannot see is never interactable.
    Measured failure (capture session-20261127T182722, group g14): two Firefox
    windows, both frames `states: []`, reason `no-states-fallback` — the pool
    merged both tabs and a click fired in the window nobody was looking at. The
    one signal left is the caption KWin says the ACTIVE window has."""

    def win(title: str, label: str, states: tuple[str, ...] = ()):
        return Node(
            title, "frame", states=states, children=[Node(label, "push button", ("Press",))]
        )

    def browser():
        # The first caption is 49 characters: `_walk_app_subtree` truncates frame names
        # to 48, so matching has to be prefix-first (the real Firefox capture
        # reads "Probe Item (probe resin) - Wikipedia — Mozilla F").
        return app(
            win("Probe Item (probe resin) - Wikipedia — Mozilla Firefox", "Open menu"),
            win("Cat - Wikipedia — Mozilla Firefox", "Close tab"),
            name="firefox",
        )

    h, _ = hub_for(browser())
    tr = {}
    nodes = h.interactive(
        "firefox", trace=tr, active_title="Probe Item (probe resin) - Wikipedia — Mozilla Firefox"
    )
    assert [n.name for n in nodes] == ["Open menu"], (
        "only the window KWin says is active contributes elements"
    )
    assert "Close tab" not in [n.name for n in nodes], (
        "the other window's element never reaches the pool"
    )
    assert [(r["name"], r["walked"], r["reason"]) for r in tr["frames"]] == [
        ("Probe Item (probe resin) - Wikipedia — Mozilla F", True, "active-title"),
        ("Cat - Wikipedia — Mozilla Firefox", False, "background"),
    ], "the walk says why it picked, and what it left alone"
    assert {r["title"] for r in tr["frames"]} == {"matched"}, (
        "a truncated frame name still matches the full caption"
    )

    h, _ = hub_for(browser())
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert (
        nodes == []
        and {r["title"] for r in tr["frames"]} == {"no-title"}
        and {r["reason"] for r in tr["frames"]} == {"no-window-match"}
        and not any(r["walked"] for r in tr["frames"])
    ), (
        "no caption and several windows is a refusal, not a walk-all: "
        "it says no-title and names no-window-match instead of guessing "
        "(VS-85 owner ruling 2026-12-13)"
    )

    # KWin pushes a caption when focus MOVES; a page load renames the window
    # silently, so a caption naming none of these frames is normal and gets one
    # re-read, not a fallback and not a guess.
    calls: list[int] = []

    def refresher() -> str:
        calls.append(1)
        return "Cat - Wikipedia — Mozilla Firefox"

    h, _ = hub_for(browser())
    h._title_refresher = refresher
    tr = {}
    nodes = h.interactive("firefox", trace=tr, active_title="A page that has since loaded")
    assert calls == [1], "a caption naming none of these windows is re-read once"
    assert [n.name for n in nodes] == ["Close tab"] and [
        r["name"] for r in tr["frames"] if r["walked"]
    ] == ["Cat - Wikipedia — Mozilla Firefox"], "and the fresh caption is what picks the window"
    tr2 = {}
    nodes2 = h.interactive("firefox", trace=tr2, active_title="A page that has since loaded")
    assert calls == [1] and nodes2 == [], (
        "the stale caption is NOT re-read again inside the refresh gate, "
        "and the second walk refuses rather than pooling both windows "
        "(VS-85 owner ruling 2026-12-13)"
    )
    assert {r["title"] for r in tr2["frames"]} == {"no-match"} and {
        r["reason"] for r in tr2["frames"]
    } == {"no-window-match"}, (
        "and the capture says why: the caption did not match, and no window was walked"
    )

    both = app(
        win("Probe Item - Mozilla Firefox", "Open menu"),
        win("Cat - Mozilla Firefox", "Close tab", states=("active",)),
        name="firefox",
    )
    h, _ = hub_for(both)
    tr = {}
    nodes = h.interactive("firefox", trace=tr, active_title="Probe Item - Mozilla Firefox")
    assert (
        [n.name for n in nodes] == ["Close tab"]
        and {r["title"] for r in tr["frames"]} == {"matched"}
        and {r["reason"] for r in tr["frames"] if r["walked"]} == {"active-state"}
    ), "a frame the toolkit itself marks active outranks the cached caption"


def test_a_traced_walk_records_the_documents_it_walked_with_bounded_guarded_attribute_reads():
    """What a TRACED walk records about the pages it walked: the
    owner's stale-tree experiment needs the URL each document node answers
    with, bounded and guarded so the trace can never cost or break a walk."""

    def page(role: str = "document web", name: str = "Web Content", attrs: dict | None = None):
        return Node(
            name, role, attrs=attrs, children=[Node(f"go {name}", "push button", ("Press",))]
        )

    tree = app(
        Node(
            "Probe Item - Mozilla Firefox",
            "frame",
            states=("active",),
            children=[
                page(attrs={"url": "https://example.org/wiki/Probe_Item"}),
                page(
                    "document frame",
                    "Second",
                    # the other spelling toolkits use                                   # reads url first, then URI)
                    {"URI": "https://example.org/second"},
                ),
            ],
        ),
        name="firefox",
    )
    h, be = hub_for(tree)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert tr["docs"] == [
        {
            "role": "document web",
            "name": "Web Content",
            "uri": "https://example.org/wiki/Probe_Item",
        },
        {"role": "document frame", "name": "Second", "uri": "https://example.org/second"},
    ], "a traced walk names the documents it walked, with their urls"
    assert len(nodes) == 2, "and the walk itself is unaffected"
    assert be.attr_reads == 2, "one attribute read per document, not one per node"
    be.attr_reads = 0
    h.interactive("firefox")
    assert be.attr_reads == 0, "an untraced walk pays nothing for it"

    many = app(
        Node(
            "Firefox",
            "frame",
            states=("active",),
            children=[page(name=f"D{i}", attrs={"url": f"https://e.org/{i}"}) for i in range(6)],
        ),
        name="firefox",
    )
    h, _ = hub_for(many)
    tr = {}
    h.interactive("firefox", trace=tr)
    assert len(tr["docs"]) == atspi._TRACE_DOCS == 4 and [d["name"] for d in tr["docs"]] == [
        "D0",
        "D1",
        "D2",
        "D3",
    ], "the docs trace stops at the first four documents, in walk order"

    h, _ = hub_for(tree, backend_cls=ThrowingAttrBackend)
    tr = {}
    nodes = h.interactive("firefox", trace=tr)
    assert (
        [d["uri"] for d in tr["docs"]] == ["", ""]
        and [d["role"] for d in tr["docs"]] == ["document web", "document frame"]
        and len(nodes) == 2
    ), "an attribute read that raises leaves uri empty and the walk intact"
    assert (
        atspi._attribute_value(["URL:https://e.org/a:b"], "url") == "https://e.org/a:b"
        and atspi._attribute_value({"Document-URI": "https://e.org"}, "document-uri")
        == "https://e.org"
        and atspi._attribute_value(None, "url") == ""
        and atspi._attribute_value(["junk"], "url") == ""
    ), (
        "_attribute_value reads a key case-insensitively, keeps the value's own colons, "
        "and takes a mapping or a list of strings"
    )


def test_a_thin_tree_is_poked_once_and_rewalked_while_a_tree_with_content_is_never_poked():
    late = Node("Reload", "push button", ("Press",))
    frame = Node("firefox", "frame", grow_on_poke=[late])
    h, be = hub_for(app(frame, name="firefox"))
    slept: list[float] = []
    h._sleeper = slept.append
    assert [n.name for n in h._walk_app_subtree(be, be.apps[0], 100, 1e9, states=False)[0]] == [], (
        "a thin tree is empty before the poke"
    )
    nodes = h.interactive("firefox")
    assert [n.name for n in nodes] == ["Reload"], "the poke + one re-walk finds the Chromium tree"
    assert len(slept) == 1 and 0.5 <= slept[0] <= 2.0, (
        "exactly one wait, sized for the tree build (~1 s)"
    )
    assert frame.pokes == 1, "the frames were poked with getAttributes"
    frame2 = Node("firefox", "frame")
    h2, _ = hub_for(app(frame2, name="firefox"), sleeper=lambda s: None)
    h2.interactive("firefox")
    assert frame2.pokes == 1, "a tree that stays thin is poked once, never looped"
    fat = Node("firefox", "frame", children=[Node("Save", "push button", ("Press",))])
    slept2: list[float] = []
    h3, _ = hub_for(app(fat, name="firefox"), sleeper=slept2.append)
    h3.interactive("firefox")
    assert fat.pokes == 0 and slept2 == [], "a tree with content is never poked or slept"


def test_activation_picks_the_hinted_verb_then_press_click_toggle_and_skips_destructive_or_focus_actions():
    def fired(actions, verb=None, name="Thing"):
        node = Node(name, "push button", actions)
        h, _ = hub_for(app(Node("w", "frame", children=[node])))
        return h.activate(
            atspi.UINode(
                name=name, role="push button", actions=tuple(actions), path="p", node=node
            ),
            verb=verb,
        )

    assert fired(["Toggle", "Press", "SetFocus"], verb="press") == "Press", (
        "the real Qt verb fires (case-insensitive hint)"
    )
    assert fired(["Toggle", "Press", "ClickAncestor"]) == "Press", (
        "no hint: press before click before toggle"
    )
    assert atspi._choose_action_name(["clickAncestor", "jump", "select"], None) == "jump", (
        "Gecko's jump is preferred over clickAncestor"
    )
    assert fired(["Clear", "Press"]) == "Press", "a dangerous action is skipped, the safe one fires"
    assert fired(["SetFocus", "Toggle"]) == "Toggle", "SetFocus is never an activation verb"
    assert fired(["Zoom In", "Zoom Out"]) == "Zoom In", "the first safe action is the last resort"
    msg = raises_msg(atspi.DestructiveActionError, fired, ["Empty Trash"])
    assert msg is not None and "blocklist" in msg, (
        "a node whose only action is destructive is refused"
    )
    msg = raises_msg(RuntimeError, fired, [])
    assert msg is not None and "no action" in msg, "no Action interface is an honest failure"


def test_the_blocklist_refuses_destructive_names_word_boundedly_except_for_a_tab_qualified_click_on_a_page_tab():
    def fire(name, actions=("Press",)):
        node = Node(name, "menu item", actions)
        h, _ = hub_for(app(Node("w", "frame", children=[node])))
        return h.activate(
            atspi.UINode(name=name, role="menu item", actions=actions, path="menu", node=node)
        )

    for bad in (
        "Delete",
        "Delete…",
        "Empty Trash",
        "Close Tab",
        "Quit",
        "Log out",
        "Force reload",
        "Restart",
        "Format…",
        "Are you sure you want to clear these?",
    ):
        msg = raises_msg(atspi.DestructiveActionError, fire, bad)
        assert msg is not None, f"blocklist refuses {bad!r}"
    good = Node("Delete Line Break", "menu item", ("Press",))
    assert (
        good.actions == ["Press"] and atspi.build_dangerous_blocklist().search("Selected") is None
    ), "the blocklist is word-bounded, not a substring veto"
    msg = raises_msg(atspi.DestructiveActionError, fire, "OK")
    assert msg is None, "a safe name is not refused"

    #: the NAME guard is skipped ONLY for a
    # tab-qualified request ('click tab <name>') landing on a page tab.
    # A bare click on the same tab stays refused until the confirmation
    # lane replaces
    # refusal with confirmation; the action guard stays for all requests.
    def fire_tab(name, actions, qualified):
        tnode = Node(name, "page tab", actions)
        h, _ = hub_for(app(Node("w", "frame", children=[tnode])))
        return h.activate(
            atspi.UINode(name=name, role="page tab", actions=tuple(actions), path="t", node=tnode),
            tab_qualified=qualified,
        )

    slogan = "Deploy app servers close to your users * Fly"
    assert fire_tab(slogan, ("Press",), True) == "Press", (
        "VS-46: 'click tab' switches a tab whose title says 'close'"
    )
    msg = raises_msg(atspi.DestructiveActionError, fire_tab, slogan, ("Press",), False)
    assert msg is not None, "VS-46: a BARE click on the same tab stays refused (VS-68 lane)"
    assert fire_tab(slogan, ("Close", "Press"), True) == "Press", (
        "VS-46: tab-qualified Close+Press picks Press"
    )
    msg = raises_msg(atspi.DestructiveActionError, fire_tab, slogan, ("Close",), True)
    assert msg is not None, "VS-46: the action guard stays even tab-qualified"
    msg2 = raises_msg(atspi.DestructiveActionError, fire, "Close Tab")
    assert msg2 is not None, "VS-46: the same words on a menu item stay refused"
    assert atspi.query_carries_tab_role_word("tab users") and not atspi.query_carries_tab_role_word(
        "users"
    ), "VS-46: the flag follows the phrase"


def test_an_actionless_list_row_is_clicked_through_its_parents_selection_after_a_clear_and_every_other_shape_refuses_loudly():
    """`click <name>` on a named row that exposes no
    Action at all moves the parent list's Selection — reported by that one
    fired lane's name — and every other outcome stays a loud refusal.
    Increment 2: each such select is preceded by a CLEAR (the
    order is recorded), and the hub reads the parent's selected-count back
    as an int or None — the evidence the Return gate runs on."""
    plain = Node("report.pdf", "list item")
    presser = Node("photo.jpg", "list item", ("Press",))
    danger = Node("Delete forever", "list item")
    button = Node("Undo", "push button")
    lst = Node("files", "layered pane", children=[plain, presser, danger], selected_children=())
    toolbar = Node(
        "", "tool bar", children=[button], selected_children=None
    )  # no Selection interface
    tab = Node("Page Two", "page tab")
    strip = Node("", "page tab list", children=[tab], selected_children=())
    offrole = Node("widget", "push button")
    gadget = Node(
        "dials", "panel", children=[offrole], selected_children=()
    )  # selectable, wrong role
    orphan = Node("stray.txt", "list item")  # never attached: no parent
    frame = Node("w", "frame", children=[lst, toolbar, strip, gadget])
    h, be = hub_for(app(frame))

    def act(n):
        return h.activate(
            atspi.UINode(name=n.name, role=n.role, actions=tuple(n.actions), path="p", node=n)
        )

    assert act(plain) == "Selection", "an actionless list item fires the selection lane, named"
    assert be.selects == [("report.pdf", 0)] and lst.selected_children == [plain], (
        "the list received selectChild at the row's own index"
    )
    assert act(presser) == "Press" and presser.fired == [0] and be.selects == [("report.pdf", 0)], (
        "a row that HAS Press still fires Press, never selection"
    )
    assert act(tab) == "Selection" and strip.selected_children == [tab], (
        "the page tab role reaches selection the same way"
    )
    selected_so_far = list(be.selects)
    msg = raises_msg(atspi.DestructiveActionError, act, danger)
    assert msg is not None and be.selects == selected_so_far and lst.selected_children == [plain], (
        "the blocklist refuses the row BEFORE any selection attempt"
    )
    msg = raises_msg(RuntimeError, act, button)
    assert (
        msg is not None and "no action to fire" in msg and "cannot be selected via its list" in msg
    ), (
        "an actionless push button without a selectable parent raises, "
        "old text extended with the selection lane's failure"
    )
    msg = raises_msg(RuntimeError, act, orphan)
    assert msg is not None and "cannot be selected via its list" in msg, (
        "no parent at all is the same loud refusal"
    )
    msg = raises_msg(RuntimeError, act, offrole)
    assert msg is not None and be.selects == selected_so_far, (
        "a selectable parent does NOT widen selection to unlisted roles"
    )

    # the click CLEARS before it selects — selectChild adds, so
    # without the clear two consecutive clicks would leave the list with
    # two selections and the Return gate would have nothing to stand on.
    plain_b = Node("photo copy.jpg", "list item")  # another row, same list
    lst.children.append(plain_b)  # (parent backref set by
    plain_b.parent = lst  #  Node.__init__ only)
    act(plain_b)
    assert be.sel_ops == [
        ("clear", "files"),
        ("select", "report.pdf", 0),
        ("clear", "page tab list"),
        ("select", "Page Two", 0),
        ("clear", "files"),
        ("select", "photo copy.jpg", 3),
    ], "clear precedes select, on every click, in that order"
    assert lst.selected_children == [plain_b] and strip.selected_children == [tab], (
        "the second click REPLACES the selection, never accumulates"
    )
    node_b = atspi.UINode(plain_b.name, plain_b.role, (), "p", plain_b)
    assert h.selection_state(node_b) == 1, (
        "the hub reads the parent list's count back (one selected)"
    )
    lst.selected_children.append(plain)
    assert h.selection_state(node_b) == 2, (
        "two selected is reported as two — the count is not clamped"
    )
    lst.selected_children.remove(plain)
    assert h.selection_state(atspi.UINode("Undo", "push button", (), "p", button)) is None, (
        "a node whose parent has no Selection interface reads None"
    )
    assert h.selection_state(atspi.UINode("gone", "list item", (), "p", orphan)) is None, (
        "a node with no parent at all reads None, never a guess"
    )
    assert h.selection_state(atspi.UINode("gone", "list item", (), "p", None)) is None, (
        "no live node is None too"
    )


def test_focusing_uses_the_setfocus_action_then_grab_focus_and_reports_false_when_the_widget_refuses():
    sf = Node("Filter", "entry", ("Press", "SetFocus"))
    gf = Node("Document View", "document frame", ())
    nofocus = Node("Panel", "panel", (), focusable=False)
    h, _be = hub_for(app(Node("w", "frame", children=[sf, gf, nofocus])))
    node_sf = atspi.UINode(sf.name, sf.role, tuple(sf.actions), "p", sf)
    node_gf = atspi.UINode(gf.name, gf.role, tuple(gf.actions), "p", gf)
    node_no = atspi.UINode(nofocus.name, nofocus.role, (), "p", nofocus)
    assert h.focus(node_sf) is True and sf.fired == [1], "focus uses the SetFocus action"
    assert h.focus(node_gf) is True and gf.focus_calls == 1, (
        "without a SetFocus action it takes grabFocus"
    )
    assert h.focus(node_no) is False, "a widget that refuses focus reports False"


def test_startup_writes_isenabled_through_busctl_tolerates_every_failure_and_stays_silent_when_config_disables_atspi():
    class Runner:
        def __init__(self, rc=0, error=None, stderr=b""):
            self.calls = []
            self.rc, self.error, self.stderr = rc, error, stderr

        def __call__(self, argv, timeout=None, capture_output=False):
            self.calls.append((list(argv), {"timeout": timeout, "capture_output": capture_output}))
            if self.error:
                raise self.error
            return types.SimpleNamespace(returncode=self.rc, stdout=b"", stderr=self.stderr)

    ok = Runner()
    h, _ = hub_for(runner=ok)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        h.ensure_enabled()
    assert (
        ok.calls
        == [
            (
                [
                    "busctl",
                    "--user",
                    "set-property",
                    "org.a11y.Bus",
                    "/org/a11y/bus",
                    "org.a11y.Status",
                    "IsEnabled",
                    "b",
                    "true",
                ],
                {"timeout": 5.0, "capture_output": True},
            ),
            (
                [
                    "busctl",
                    "--user",
                    "call",
                    "org.a11y.Bus",
                    "/org/a11y/bus",
                    "org.a11y.Bus",
                    "GetAddress",
                ],
                {"timeout": 5.0, "capture_output": True},
            ),
        ]
        and "accessibility bus address" not in err.getvalue()
    ), (
        "startup writes org.a11y.Status IsEnabled=true through busctl, "
        "then names the bus it resolved (VS-49; no address line when the "
        "reply carries no value)"
    )
    bad = Runner(rc=1, stderr=b"Transport endpoint is not connected")
    h2, _ = hub_for(runner=bad)
    with contextlib.redirect_stderr(err):
        h2.ensure_enabled()
    assert (
        "could not enable the accessibility bus" in err.getvalue()
        and "Transport endpoint" in err.getvalue()
    ), "a failed enablement is one logged line, never a raise"
    boom = Runner(error=FileNotFoundError("busctl not found"))
    h3, _ = hub_for(runner=boom)
    with contextlib.redirect_stderr(err):
        h3.ensure_enabled()
    assert "FileNotFoundError" in err.getvalue(), "a missing busctl is logged and tolerated too"
    off = Path(tempfile.mkdtemp()) / "linux-voice-access.toml"
    off.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    quiet = Runner()
    h4 = atspi.AtspiHub(object(), config_path=off, runner=quiet)
    h4.ensure_enabled()
    assert quiet.calls == [], "disabled in config means no busctl call at all"
    assert "disabled in config" in h4.reason and raises_msg(
        RuntimeError, executors._run_atspi, h4, "click", "konsole", "ok"
    ).startswith("atspi: atspi disabled"), "and the reason says so"


def test_the_atspi_table_reads_aliases_and_dangerous_words_and_a_typo_raises_naming_the_key():
    def cfg(text: str) -> atspi.AtspiConfig:
        path = Path(tempfile.mkdtemp()) / "linux-voice-access.toml"
        path.write_text(text, encoding="utf-8")
        return atspi.atspi_config(path)

    d = cfg("")
    assert d.enabled and d.extra_destructive == () and "address bar" in d.aliases, (
        "absent table = enabled, no extra words, built-in aliases only"
    )
    one = cfg(
        '[atspi]\nenabled = false\nextra_destructive = ["nuke it"]\n'
        'aliases = { "the big button" = "New Tab" }\n'
    )
    assert (
        one.enabled is False
        and one.extra_destructive == ("nuke it",)
        and one.aliases["the big button"] == ("new tab",)
        and one.dangerous().search("please nuke it now")
    ), "the table reads through"
    for bad, why in (
        ('[atspi]\nenabled = "no"\n', "enabled"),
        ('[atspi]\nextra_destructive = "nuke"\n', "extra_destructive"),
        ('[atspi]\nextra_destructive = [""]\n', "extra_destructive"),
        ('[atspi]\nextra_destructive = ["(unclosed"]\n', "extra_destructive"),
        ("[atspi]\naliases = 3\n", "aliases"),
        ("[atspi]\n[atspi.aliases]\nbig = []\n", "aliases"),
    ):
        msg = raises_msg(ValueError, cfg, bad)
        assert msg is not None and why in msg, f"{why!r} typo raises naming the key"
    saved = os.environ.get("LINUX_VOICE_ACCESS_CONFIG")
    path = Path(tempfile.mkdtemp()) / "linux-voice-access.toml"
    path.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(path)
    try:
        assert atspi.atspi_config().enabled is False, (
            "$LINUX_VOICE_ACCESS_CONFIG is the table's search order too"
        )
    finally:
        if saved is None:
            os.environ.pop("LINUX_VOICE_ACCESS_CONFIG", None)
        else:
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = saved


def test_readiness_names_the_missing_client_package_or_disabled_config_and_a_wired_hub_decides_availability():
    ok, why = atspi.activation_readiness(finder=lambda name: None)
    assert ok is False and why == atspi.NO_CLIENT_REASON and "python3-pyatspi" in why, (
        "no AT-SPI client importable -> not ready, package named"
    )
    assert atspi.activation_readiness(finder=lambda name: "spec") == (True, ""), (
        "a present client module is enough for readiness"
    )
    off = Path(tempfile.mkdtemp()) / "linux-voice-access.toml"
    off.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    assert atspi.activation_readiness(off, finder=lambda name: "spec") == (
        False,
        atspi.DISABLED_REASON,
    ), "disabled in config is reported before any import probe"
    h, _ = hub_for()
    assert executors.available("atspi", hub=h) == (True, ""), "a wired hub decides readiness"
    assert executors.available(
        "atspi", hub=types.SimpleNamespace(reason=atspi.DISABLED_REASON)
    ) == (False, f"atspi: {atspi.DISABLED_REASON}"), "and a hub that cannot activate explains why"
    assert atspi.backend_available(finder=lambda name: None) is False, (
        "the module probe never imports a client"
    )


# --- 4. the executor's reports ------------------------------------------------


class FakeHub:
    """The hub surface executors uses, with the answers a test wants."""

    def __init__(
        self,
        nodes=(),
        reason="",
        aliases=None,
        fire_result="Press",
        focus_ok=True,
        described=([], 0),
        sel_result=None,
        frames=(),
    ):
        self.sel_result = sel_result
        self.nodes = list(nodes)
        self.frames = list(frames)
        self.reason = reason
        self.aliases = aliases or {}
        self.fire_result = fire_result
        self.focus_ok = focus_ok
        self.described = described
        self.activated: list[tuple[str, str | None]] = []
        self.bypassed: list[bool] = []
        self.focused: list[str] = []
        # capture reads: the real producer never counts them (a read buys no
        # walk), a test counts them to prove the leg read at all
        self.reads = 0
        # name -> (name, role) override for the revalidation read
        self.states: dict[str, tuple[str, str] | None] = {}

    @property
    def capture_state(self):
        """The state producer's pure read: the seam holds one tree, VALID,
        and counts reads."""
        return types.SimpleNamespace(value=atspi.AtspiValid(self._valid_snapshot()))

    def _valid_snapshot(self):
        self.reads += 1
        return atspi.AtspiSnapshot(
            nodes=tuple(self.nodes),
            frames=tuple(self.frames),
            # enough of the real walk's capture for the executor and the
            # debug capture to report every contract field
            trace={
                "identity": "konsole",
                "candidates": [],
                "picked_frame": "",
                "walked": len(self.nodes),
                "nodes": [atspi.node_to_dump_row(node) for node in self.nodes],
                "states_api": "fake_cached",
                "docs": [
                    {
                        "role": "document web",
                        "name": "Web Content",
                        "uri": "https://example.org/here",
                    }
                ],
                "frames": list(self.frames),
                "truncated": False,
                "ms": 1,
            },
        )

    def activate(self, node, verb=None, tab_qualified=False, *, bypass_name_guard=False):
        self.activated.append((node.name, verb))
        self.bypassed.append(bypass_name_guard)
        return self.fire_result

    def name_tier(self, name):
        """The real ladder, with this hub's blocklist when it has one (a
        subclass may answer `dangerous`)."""
        fn = getattr(self, "dangerous", None)
        return atspi.name_tier(name, fn() if fn is not None else atspi.build_dangerous_blocklist())

    def node_state(self, node):
        """The confirmation's revalidation read: a stored handle answers its
        live name/role, and a synthetic node (no handle) is unreadable."""
        return self.states.get(node.name, None if node.node is None else (node.name, node.role))

    def focus(self, node):
        self.focused.append(node.name)
        return self.focus_ok

    def selection_state(self, node):
        return self.sel_result

    def describe_actionable_nodes(self, nodes, limit=15):
        return self.described


def cmd(action="atspi", target="click", in_=None):
    return types.SimpleNamespace(
        action=action, target=target, in_=in_ or {}, say=target, raw=target
    )


def run_atspi(target, arg, hub, app_class="konsole", trace: dict | None = None) -> str:
    """One executor call, returning its stderr log."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        executors.run(cmd(target=target), app_class, arg=arg, hub=hub, trace=trace)
    return err.getvalue()


def test_every_executor_route_reports_its_outcome_loudly_and_a_miss_never_quotes_the_spoken_name_back():
    one = [ui("New Tab", "push button", ("Press",), "tool bar")]
    hub = FakeHub(nodes=one)
    log = run_atspi("click", "new tab", hub)
    assert (
        hub.activated == [("New Tab", "click")]
        and "clicked 'New Tab' (push button) via Press" in log
    ), "a single match is activated with the verb as hint"
    # wiring: the leg reads the capture exactly once. The walk's window
    # identity is the producer's business (its focus reader follows the
    # bus); a pure read carries none, so the caption never rides a read.
    identity.clear()
    hub = FakeHub(nodes=one)
    run_atspi("click", "new tab", hub)
    assert hub.reads == 1, "one command, one pure read of the capture"
    identity.push_window_title("Probe Item - Mozilla Firefox")
    try:
        hub = FakeHub(nodes=one)
        run_atspi("click", "new tab", hub)
        assert hub.reads == 1, "a caption on hand buys no extra read either"
    finally:
        identity.clear()
    hub = FakeHub()
    msg = raises_msg(RuntimeError, run_atspi, "click", "nope", hub)
    assert (
        msg is not None
        and "nothing clickable in konsole matches" in msg
        and "show numbers" in msg
        and hub.activated == []
    ), "no match is loud and says what to say instead"
    assert msg is not None and "nope" not in msg, (
        "a miss never quotes the spoken name back into the journal"
    )
    two = [ui("OK", "push button", path="dialog"), ui("OK", "toggle button", path="toolbar")]
    hub = FakeHub(nodes=two)
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", hub)
    assert (
        msg is not None
        and "ambiguous (2)" in msg
        and "dialog" in msg
        and "toggle button" in msg
        and hub.activated == []
    ), "an ambiguous name fires nothing and names the candidates"
    hub = FakeHub(nodes=one, reason="atspi: no client")
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", hub)
    assert msg is not None and msg.startswith("atspi:") and hub.reads == 0, (
        "an unavailable hub is reported, not crashed on"
    )
    hub = FakeHub(nodes=one)
    msg = raises_msg(RuntimeError, run_atspi, "click", None, hub)
    assert msg is not None and "needs a name" in msg, (
        "the bare verb asks for a name instead of guessing"
    )
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", None)
    assert msg is not None and "no hub wired" in msg, (
        "no hub wired is a named daemon bug, not a silent no-op"
    )
    msg = raises_msg(ValueError, run_atspi, "explode", "ok", FakeHub())
    assert msg is not None and "must be one of" in msg, (
        "a target outside click|focus|list is a map error"
    )
    hub = FakeHub(nodes=one)
    log = run_atspi("focus", "new tab", hub)
    assert hub.focused == ["New Tab"] and "focus -> 'New Tab'" in log, (
        "focus focuses, and reports it"
    )
    hub = FakeHub(nodes=one, focus_ok=False)
    msg = raises_msg(RuntimeError, run_atspi, "focus", "new tab", hub)
    assert msg is not None and "no way to focus" in msg, (
        "an unfocusable widget is an honest failure"
    )
    hub = FakeHub(
        described=(["1) Save (push button) tool bar", "2) Stop (push button) tool bar"], 41)
    )
    log = run_atspi("list", None, hub)
    assert "2 of 41 clickable in konsole" in log and "1) Save" in log, (
        "list prints the count and the lines"
    )
    hub = FakeHub(described=([], 0))
    msg = raises_msg(RuntimeError, run_atspi, "list", None, hub)
    assert msg is not None and "nothing clickable" in msg, "an empty tree is reported as such"
    hub = FakeHub(nodes=one)
    run_atspi("click", "new tab", hub, app_class="firefox")
    assert hub.reads == 1, "the leg reads the capture; the app name stays the executor's"


# --- 4b. the buttoned click lane (VS-127): same ladder, real button ------


class ButtonSeat:
    """The pointer as the buttoned lane sees it: reads answer from a
    scripted position, warp moves and records, click records the button —
    the test_grid.py fake's shape on the executors' seam."""

    def __init__(self, cursor=(10.0, 10.0)):
        self.cursor = cursor
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[str, int, int]] = []
        self.reads = 0
        self.fail_warp: str | None = None
        self.fail_click: str | None = None

    def read_cursor(self):
        self.reads += 1
        return types.SimpleNamespace(x=self.cursor[0], y=self.cursor[1])

    def warp(self, target_x, target_y):
        if self.fail_warp is not None:
            return self.fail_warp
        self.moves.append((target_x, target_y))
        self.cursor = (float(target_x), float(target_y))
        return None

    def click(self, button="left"):
        if self.fail_click is not None:
            return self.fail_click
        self.clicks.append((button, round(self.cursor[0]), round(self.cursor[1])))
        return None


def with_seat(check):
    """Install a fresh ButtonSeat for one executor call, hand it to the
    checks, restore the refusing default afterwards."""
    seat = ButtonSeat()
    saved = executors._pointer_backend
    executors.set_pointer_backend(seat)
    try:
        return check(seat)
    finally:
        executors.set_pointer_backend(saved)


def placed(name="New Tab", rect=(100, 200, 80, 40)):
    return N(name=name, role="push button", actions=("Press",), path="tool bar",
             node=object(), rect=rect)


def test_right_click_on_a_named_element_warps_to_its_center_fires_the_button_and_returns():
    def drive(seat):
        hub = FakeHub(nodes=[placed()])
        log = run_atspi("right_click", "new tab", hub)
        assert hub.activated == [], "a right click never becomes the AT-SPI doAction"
        assert seat.clicks == [("right", 140, 220)], (
            "BTN_RIGHT at the element rect's center — the delivery IS the button"
        )
        assert seat.moves == [(140, 220), (10, 10)], (
            "warp to the element, then the pointer returns to where it started"
        )
        assert "right-clicked 'New Tab' (push button) at 140,220" in log, (
            "the report names the button, the element and the point"
        )

    with_seat(drive)


def test_middle_click_delivers_middle_and_left_stays_the_apps_own_action():
    def drive(seat):
        hub = FakeHub(nodes=[placed()])
        with contextlib.redirect_stderr(io.StringIO()):
            run_atspi("middle_click", "new tab", hub)
        assert seat.clicks == [("middle", 140, 220)] and hub.activated == []
        hub2 = FakeHub(nodes=[placed()])
        run_atspi("click", "new tab", hub2)
        assert hub2.activated == [("New Tab", "click")], "left keeps the doAction ladder"
        assert seat.clicks == [("middle", 140, 220)] and seat.moves == [(140, 220), (10, 10)], (
            "the doAction route touches the pointer not at all"
        )

    with_seat(drive)


def test_the_named_button_lane_shifts_the_rect_by_the_walk_delta_the_chips_use():
    def drive(seat):
        frame = {"name": "win", "walked": True, "picked": True, "box": (0.0, 0.0, 400.0, 300.0)}
        hub = FakeHub(nodes=[placed(name="Save", rect=(44, 44, 100, 40))], frames=[frame])
        identity.push_window_geometry("400,300,800,600")
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                run_atspi("right_click", "save", hub)
        finally:
            identity.clear()
        assert seat.clicks == [("right", 494, 364)], (
            "the same origin the chips shift by — one walk's rects, translated one way"
        )

    with_seat(drive)


def test_the_buttoned_lane_refuses_by_name_and_moves_nothing_when_nothing_resolves():
    def drive(seat):
        hub = FakeHub(nodes=[placed()])
        msg = raises_msg(RuntimeError, run_atspi, "right_click", "nope", hub)
        assert msg is not None and "nothing clickable" in msg, "the ladder's own refusal"
        assert seat.moves == [] and seat.clicks == [] and seat.reads == 0, (
            "a refused name keeps the pointer exactly where it was — no read, no warp"
        )
        ghost = N(name="Ghost", role="push button", actions=("Press",), path="tool bar",
                  node=object())
        msg = raises_msg(RuntimeError, run_atspi, "right_click", "ghost", FakeHub(nodes=[ghost]))
        assert msg is not None and "no screen position" in msg, "unplaceable is refused, not guessed"
        assert seat.moves == [] and seat.clicks == []

    with_seat(drive)


def test_a_buttoned_click_without_a_pointer_backend_refuses_and_never_degrades():
    saved = executors._pointer_backend
    executors.set_pointer_backend(None)
    try:
        hub = FakeHub(nodes=[placed()])
        msg = raises_msg(RuntimeError, run_atspi, "middle_click", "new tab", hub)
        assert msg is not None and "pointer backend" in msg, "the gap is named"
        assert hub.activated == [], (
            "no backend: the middle click refuses loudly — it never becomes a doAction"
        )
    finally:
        executors.set_pointer_backend(saved)


def test_a_warp_that_refuses_fires_no_button_and_a_refused_button_still_returns_the_pointer():
    def drive(seat):
        seat.fail_warp = "xdotool did not land the pointer on 140,220"
        hub = FakeHub(nodes=[placed()])
        msg = raises_msg(RuntimeError, run_atspi, "right_click", "new tab", hub)
        assert msg is not None and "did not land" in msg and "nothing was clicked" in msg
        assert seat.clicks == [], "no landing proof, no button"

    with_seat(drive)

    def drive2(seat):
        seat.fail_click = "the button event failed: the virtual keyboard is gone"
        hub = FakeHub(nodes=[placed()])
        msg = raises_msg(RuntimeError, run_atspi, "right_click", "new tab", hub)
        assert msg is not None and "button event failed" in msg
        assert seat.clicks == [] and seat.moves == [(140, 220), (10, 10)], (
            "a refused button still brings the pointer home"
        )

    with_seat(drive2)


def test_destructive_names_refuse_every_click_button_before_any_pointer_motion():
    def drive(seat):
        empty = placed(name="Empty Trash")
        msg = raises_msg(atspi.DestructiveActionError, run_atspi, "middle_click",
                         "empty trash", FakeHub(nodes=[empty]))
        assert msg is not None and "Empty Trash" in msg, "the never catalog refuses buttons too"
        delete = placed(name="Delete")
        msg = raises_msg(atspi.DestructiveActionError, run_atspi, "right_click",
                         "delete", FakeHub(nodes=[delete]))
        assert msg is not None and "confirmation lane" in msg, (
            "a tier-2 name cannot arm a buttoned click into a left activation later"
        )
        assert seat.moves == [] and seat.clicks == [], "refused by name: the pointer never moved"
        delete_hub = FakeHub(nodes=[delete])
        raised = raises_msg(atspi.ConfirmRequiredError, run_atspi, "click", "delete", delete_hub)
        assert raised is not None, "the plain click's confirmation lane is unchanged"

    with_seat(drive)


# --- 5. deliver: the router's side --------------------------------------------

DELIVER_MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(VERB, ENTER, WHAT))


class Seams:
    """The make_deliver seams, recorded and restored (test_commands.py's
    pattern) plus the executors hub singleton. real_run=True leaves
    executors.run alone, so the utterance goes through the REAL executor into
    the fake hub — which is what a debug-capture check needs, because the
    trace dict is the executor's to fill."""

    def __init__(self, hub, real_run: bool = False):
        self.pastes: list[str] = []
        self.runs: list[tuple] = []
        self.hub = hub
        self.real_run = real_run
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in (
            (daemon, "paste_text"),
            (daemon, "focused_window_class"),
            (daemon, "overview_active"),
            (daemon, "text_probe_status"),
        ):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.paste_text = lambda text, **kw: self.pastes.append(text)
        daemon.overview_active = lambda: False
        daemon.text_probe_status = lambda: "test"
        daemon.focused_window_class = lambda: "konsole"
        if not self.real_run:
            self._saved[(executors, "run")] = executors.run

            def run(cmd, app_class, **kw):
                self.runs.append((cmd.raw, app_class, kw.get("arg")))
                if cmd.raw == "click" and getattr(self, "raise_on_click", False):
                    raise RuntimeError("atspi: nothing clickable in konsole matches that name")

            executors.run = run
        self._saved_hub = executors.get_hub()
        executors.set_hub(self.hub)
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        executors.set_hub(self._saved_hub)
        return False


def say(text: str, cmap=DELIVER_MAP, hub=None, raise_on_click: bool = False) -> tuple[str, Seams]:
    """One utterance through the real make_deliver; (stderr, seams)."""
    err = io.StringIO()
    with Seams(hub or FakeHub()) as s:
        s.raise_on_click = raise_on_click
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})(text)
    return err.getvalue(), s


def test_deliver_routes_a_verb_prefix_hit_with_its_argument_and_keeps_sentences_merely_containing_the_verb_as_dictation():
    out, s = say("click save as")
    assert s.runs == [("click", "konsole", "save as")] and not s.pastes, (
        "a prefix hit routes the command with its argument"
    )
    assert "command 'click' -> atspi click" in out and "save as" not in out, (
        "the log names command + action, never the spoken argument"
    )
    out, s = say("click ok", raise_on_click=True)
    assert (
        not s.pastes
        and "FAILED" in out
        and "nothing clickable in konsole matches" in out
        and "ok" not in out.split("FAILED")[1]
    ), "a failed prefix command is loud and consumed, never pasted"
    out, s = say("write a click on the table")
    assert s.pastes == ["write a click on the table"] and not s.runs, (
        "a sentence that merely contains the verb is dictation"
    )
    _, s = say("press enter")
    assert s.runs == [("enter", "konsole", None)] and not s.pastes, (
        "a static phrase still outranks a verb prefix"
    )
    _, s = say("list clickable")
    assert s.runs == [("list clickable", "konsole", None)], (
        "the list command routes with no argument"
    )
    shipped = load_map(daemon.REPO_ROOT / "grammar" / "commands.toml")
    _, s = say("click the url bar", cmap=shipped)
    assert s.runs == [("click", "konsole", "the url bar")], (
        "the shipped map routes 'click <name>' through the same seam"
    )
    _, s = say("clicky thing", cmap=shipped)
    assert s.pastes == ["clicky thing"] and not s.runs, (
        "the shipped map keeps a near-verb word as dictation"
    )


# --- 6. the debug trace: everything one command saw and decided ---------------


def _win(title: str, states=(), label="New Tab") -> Node:
    return Node(title, "frame", children=[Node(label, "push button", ("Press",))], states=states)


class CountingBackend(FakeBackend):
    """Counts the state queries a walk issues, to pin that only a traced walk
    pays for the per-element ones."""

    def __init__(self, apps):
        super().__init__(apps)
        self.state_calls = 0

    def states(self, n):
        self.state_calls += 1
        return super().states(n)


class RefusingHub(FakeHub):
    """A hub whose activation the blocklist stops — the REFUSED branch, with
    the real pattern so the recorded word is a real one."""

    def activate(self, node, verb=None, tab_qualified=False):
        raise atspi.DestructiveActionError(node.name, "action 'Empty Trash'")

    def dangerous(self):
        return atspi.build_dangerous_blocklist()


def test_the_trace_records_candidates_ladder_rungs_and_verdicts_without_ever_changing_an_answer():
    """The trace dict is what makes the owner's question ("why THAT window?")
    answerable from the capture: bus candidates with states and a pick reason,
    the picked window, the elements, the ladder rung — and it must never
    change an answer."""
    bg = app(_win("Background window"), name="konsole")
    act = app(_win("Active window", ("active",)), name="konsole")
    h, _ = hub_for(bg, act)
    tr = {}
    nodes = h.interactive("konsole", trace=tr)
    cand = tr["candidates"]
    assert len(cand) == 2 and sum(c["picked"] for c in cand) == 1, (
        "both same-named bus apps are listed, exactly one picked"
    )
    assert sorted(c["reason"] for c in cand) == ["active-state", "background"], (
        "the pick reasons say why: active-state vs background"
    )
    assert any(c["states"] == ["active"] for c in cand) and any(c["states"] == [] for c in cand), (
        "the states that decided it are recorded"
    )
    assert {c["name"] for c in cand} == {"konsole"} and all(c["windows"] == 1 for c in cand), (
        "each candidate carries its bus name and window count"
    )
    assert tr["picked_frame"].startswith("Active window|") and "active" in tr["picked_frame"], (
        "the picked window is named with its states"
    )
    assert {frozenset(d) for d in tr["nodes"]} == {
        frozenset({"app", "frame", "name", "role", "actions", "states", "path"})
    } and tr["nodes"][0]["frame"].startswith("Active window|"), (
        "the node lines use the probe --dump-nodes schema"
    )
    assert (
        tr["walked"] >= len(nodes)
        and tr["nodes"]
        and isinstance(tr["ms"], int)
        and tr["truncated"] is False
    ), "walked/nodes/ms/truncated describe the walk"
    assert tr["identity"] == "konsole", "identity is the focused name it was handed"
    h, _ = hub_for(bg, act, backend_cls=NoStateBackend)
    tr = {}
    h.interactive("konsole", trace=tr)
    assert {c["reason"] for c in tr["candidates"]} == {"no-states-fallback"} and all(
        c["picked"] for c in tr["candidates"]
    ), "a walk with no states to rank by says so for every candidate"
    h, _ = hub_for(app(_win("Only"), name="konsole"))
    tr = {}
    h.interactive("konsole", trace=tr)
    assert [c["reason"] for c in tr["candidates"]] == ["only"], (
        "one app on the bus is reason 'only'"
    )

    def rtrace(query, nodes=TREE, aliases=atspi.BUILTIN_ALIASES):
        tr = {}
        return tr, atspi.resolve(nodes, query, aliases, trace=tr)

    tr, _ = rtrace("url bar", nodes=[ui("url bar", "entry")])
    assert tr["rung"] == 1 and tr["alias"] is None, (
        "rung 1 (name equals the normalized query) recorded, no alias"
    )
    tr, _ = rtrace("ok")
    assert tr["rung"] == 2 and tr["normalized"] == "ok" and tr["query"] == "ok", (
        "rung 2 (exact after normalize) recorded with the key"
    )
    tr, _ = rtrace("new t")
    assert tr["rung"] == 3, "rung 3 (name prefix) recorded"
    tr, _ = rtrace("as save")
    assert tr["rung"] == 4, "rung 4 (every word, any order) recorded"
    tr, _ = rtrace("serch and adress bar")
    assert tr["rung"] == 5, "rung 5 (difflib slack) recorded"
    tr, out = rtrace("address bar", nodes=[ui("URL Bar", "entry")])
    assert tr["alias"] == "url bar" and tr["rung"] == 2 and out[0].name == "URL Bar", (
        "an alias records the canonical name it answered on"
    )
    tr, _ = rtrace("menu save")
    assert tr["role_filter"] == "menu", "a role word is recorded as the filter"
    tr, out = rtrace("button")
    assert tr["rung"] == 0 and tr["role_filter"] == "button" and out, (
        "a bare role word answers at rung 0 with the role recorded"
    )
    tr, out = rtrace("zzz nonexistent widget")
    assert tr["rung"] == 0 and tr["matches"] == [] and out == [], (
        "a miss still records the query and says no rung answered"
    )
    many = [ui(f"Marker {i}", "push button", ("Press",), "tool bar") for i in range(14)]
    tr, out = rtrace("marker", nodes=many)
    assert (
        len(tr["matches"]) == 10
        and len(out) > 10
        and set(tr["matches"][0]) == {"name", "role", "path"}
    ), "the trace keeps at most ten candidates"

    same = all(
        atspi.resolve(TREE, q, atspi.BUILTIN_ALIASES)
        == atspi.resolve(TREE, q, atspi.BUILTIN_ALIASES, trace={})
        for q in ("save", "new tab", "button", "address bar", "zzz", "")
    )
    assert same, "the ladder answers identically with and without a trace"
    h, be = hub_for(app(_win("W", ("active",)), name="konsole"))
    plain = [(n.name, n.role, n.path) for n in h.interactive("konsole")]
    traced = [(n.name, n.role, n.path) for n in h.interactive("konsole", trace={})]
    assert plain == traced, "the walk answers identically with and without a trace"
    h, be = hub_for(app(_win("W", ("active",)), name="konsole"), backend_cls=CountingBackend)
    h.interactive("konsole")
    plain_calls = be.state_calls
    be.state_calls = 0
    h.interactive("konsole", trace={})
    assert be.state_calls > plain_calls, "only a traced walk pays for the per-element state reads"

    one = [ui("New Tab", "push button", ("Press",), "tool bar")]
    tr = {}
    log = run_atspi("click", "new tab", FakeHub(nodes=one), trace=tr)
    assert (
        tr["verdict"] == "FIRED"
        and tr["action"] == "Press"
        and tr["action_index"] == 0
        and "New Tab" in tr["detail"]
    ), "a fired click records verdict, action and which action"
    tr = {}
    raises_msg(RuntimeError, run_atspi, "click", "new tab", FakeHub(nodes=one), trace=tr)
    assert run_atspi("click", "new tab", FakeHub(nodes=one)) == log, (
        "with no trace open the executor's stderr is unchanged"
    )
    two = [ui("Tab A", "page tab", path="notebook"), ui("Tab B", "page tab", path="notebook")]
    tr = {}
    raises_msg(RuntimeError, run_atspi, "click", "tab", FakeHub(nodes=two), trace=tr)
    assert (
        tr["verdict"] == "AMBIG" and tr["detail"] == "2 candidates" and len(tr["matches"]) == 2
    ), "an ambiguous name records AMBIG with the count"
    tr = {}
    raises_msg(RuntimeError, run_atspi, "click", "nope", FakeHub(nodes=one), trace=tr)
    assert tr["verdict"] == "NONE" and "nope" not in tr["detail"], (
        "a miss records NONE and quotes no spoken word"
    )
    tr = {}
    raises_msg(
        atspi.DestructiveActionError,
        run_atspi,
        "click",
        "empty trash",
        RefusingHub(nodes=[ui("Empty Trash", "push button", ("Empty Trash",))]),
        trace=tr,
    )
    assert (
        tr["verdict"] == "REFUSED"
        and "'Empty Trash'" in tr["detail"]
        and "never-permit catalog word" in tr["detail"]
    ), (
        "a never-permit catalog refusal records REFUSED with the word "
        "(VS-68: 'empty trash' is not confirmation material)"
    )
    tr = {}
    raises_msg(
        RuntimeError,
        run_atspi,
        "click",
        "new tab",
        FakeHub(nodes=one, reason="atspi: no client"),
        trace=tr,
    )
    assert tr["verdict"] == "ERROR" and "no client" in tr["detail"], (
        "an unavailable hub records ERROR with its reason"
    )
    tr = {}
    log = run_atspi("list", None, FakeHub(nodes=one, described=(["1) x"], 9)), trace=tr)
    assert tr["verdict"] == "ONE" and tr["detail"] == "listed 1 of 9", (
        "the listing route records ONE with what it listed"
    )


def test_a_debug_session_writes_one_atspi_event_plus_a_replayable_dump_and_debug_off_writes_nothing():
    """The capture side: one debug session holds one event line per atspi
    command plus the node dump it was decided from, and debug mode off leaves
    no trace of either."""
    tmp = Path(tempfile.mkdtemp(prefix="vs24-capture-"))
    quiet = Path(tempfile.mkdtemp(prefix="vs24-quiet-"))
    hub = FakeHub(nodes=[ui("New Tab", "push button", ("Press",), "tool bar")])
    try:
        dbg = daemon.DebugLog(root=tmp, enabled=True)
        sid = dbg.open_session("toggle", True, {})
        dbg.context = {"sid": sid, "g": 3}
        err = io.StringIO()
        with Seams(hub, real_run=True), contextlib.redirect_stderr(err):
            daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg)("click new tab")
        dbg.close_session()
        session = sorted(d for d in tmp.iterdir() if d.is_dir())[0]
        events = [
            json.loads(x) for x in (session / "events.jsonl").read_text().splitlines() if x.strip()
        ]
        ev = [e for e in events if e["ev"] == "atspi_trace"]
        assert len(ev) == 1, "one atspi event per atspi command"
        assert {
            "app",
            "query",
            "verdict",
            "nodes",
            "walked",
            "ms",
            "truncated",
            "file",
            "detail",
        } <= set(ev[0]), "the event carries every contract field"
        assert (
            ev[0]["app"] == "konsole"
            and ev[0]["verdict"] == "FIRED"
            and ev[0]["nodes"] == 1
            and ev[0]["query"] == "new tab"
            and "New Tab" in ev[0]["detail"]
        ), "the event reports the walk, the verdict and the argument"
        assert ev[0]["file"] == f"atspi-{sid}-3.jsonl" and (session / ev[0]["file"]).is_file(), (
            "the node dump is named after the session and segment"
        )
        dump = [
            json.loads(x) for x in (session / ev[0]["file"]).read_text().splitlines() if x.strip()
        ]
        assert (
            dump[0]["kind"] == "atspi-dump"
            and dump[0]["identity"] == "konsole"
            and dump[0]["verdict"] == "FIRED"
            and dump[0]["resolution"]["query"] == "new tab"
        ), "the dump opens with the decision header"
        assert dump[0]["states_api"] == "fake_cached", (
            "the header names the state-constant namespace the walk used "
            "(VS-45: a capture full of no-states-fallback has to say why)"
        )
        assert "bus_apps" not in dump[0] and "bus_apps_total" not in dump[0], (
            "a matched walk's header carries no bus_apps (VS-49: the "
            "inventory appears only when nothing matched)"
        )
        assert dump[0]["docs"] == [
            {"role": "document web", "name": "Web Content", "uri": "https://example.org/here"}
        ], "the header carries the pages the walked windows show (VS-44)"
        assert (
            re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}", dump[0]["ts"])
            is not None
        ), (
            "and it self-dates in ISO-8601 with offset, so two sidecars of "
            "one session can be ordered in time"
        )
        assert {frozenset(d) for d in dump[1:]} == {
            frozenset({"app", "frame", "name", "role", "actions", "states", "path"})
        } and dump[1]["name"] == "New Tab", "the dump's element lines are probe-schema lines"
        assert bench_load(session / ev[0]["file"]), "the dump replays through the bench reader"
        assert "clicked 'New Tab' (push button) via Press" in err.getvalue(), (
            "the command behaved the same with the capture on"
        )

        # A failing click lands in the same two artifacts, error included.
        dbg2 = daemon.DebugLog(root=tmp, enabled=True)
        dbg2.context = {"sid": dbg2.open_session("toggle", True, {}), "g": 4}
        err = io.StringIO()
        with Seams(hub, real_run=True), contextlib.redirect_stderr(err):
            daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg2)("click nope")
        dbg2.close_session()
        s2 = sorted(d for d in tmp.iterdir() if d.is_dir())[-1]
        ev2 = [
            json.loads(x)
            for x in (s2 / "events.jsonl").read_text().splitlines()
            if x.strip() and json.loads(x)["ev"] == "atspi_trace"
        ]
        assert (
            len(ev2) == 1
            and ev2[0]["verdict"] == "NONE"
            and (s2 / ev2[0]["file"]).is_file()
            and "RuntimeError"
            in json.loads((s2 / ev2[0]["file"]).read_text().splitlines()[0])["error"]
        ), "a failed click is captured too, with its verdict"

        # the open lane rides the REAL DebugLog contract (the live
        # a8 run crashed the capture on unlisted fields — an event answer
        # must survive dbg.event's contract check, not just the trace dict).
        kb_sent: list[str] = []
        kb = types.SimpleNamespace(send_chord=kb_sent.append)
        row_hub = FakeHub(
            nodes=[ui("photo.jpg", "list item", (), "list")], fire_result="Selection", sel_result=1
        )
        dbg5 = daemon.DebugLog(root=tmp, enabled=True)
        sid5 = dbg5.open_session("toggle", True, {})
        errs = io.StringIO()
        with contextlib.redirect_stderr(errs):
            for g, deliver in (
                (6, daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg5, keyboard=kb)),
                (7, daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg5)),
            ):
                dbg5.context = {"sid": sid5, "g": g}
                with Seams(row_hub, real_run=True):
                    deliver("click photo.jpg")
            dbg5.context = {"sid": sid5, "g": 8}
            with Seams(hub, real_run=True):
                daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg5)("click new tab")
        dbg5.context = {}
        dbg5.close_session()
        s5 = sorted(d for d in tmp.iterdir() if d.is_dir())[-1]
        ev5 = {
            e["g"]: e
            for e in (
                json.loads(x) for x in (s5 / "events.jsonl").read_text().splitlines() if x.strip()
            )
            if e["ev"] == "atspi_trace"
        }
        assert (
            ev5[6]["selection_count"] == 1
            and ev5[6]["key"] == "Return"
            and ev5[6]["open_note"] is None
            and kb_sent == ["Return"]
        ), "the opened row's event answers with count, key, note null"
        assert (
            ev5[7]["selection_count"] == 1
            and ev5[7]["key"] is None
            and ev5[7]["open_note"] == "no keyboard"
        ), "the keyboard-less click says exactly why it did not open"
        assert all(ev5[8][name] is None for name in ("selection_count", "key", "open_note")), (
            "a click outside the open lane carries the trio as nulls"
        )

        # Debug off: the same utterance runs and leaves no file anywhere.
        dbg3 = daemon.DebugLog(root=quiet, enabled=False)
        err = io.StringIO()
        with Seams(hub, real_run=True), contextlib.redirect_stderr(err):
            daemon.make_deliver(DELIVER_MAP, 750, "ctrl+v", {}, dbg3)("click new tab")
        assert not any(quiet.iterdir()) and "clicked 'New Tab'" in err.getvalue(), (
            "debug off writes nothing and still runs the command"
        )

        # Debug on, a non-atspi command: no atspi event, no dump.
        dbg4 = daemon.DebugLog(root=tmp, enabled=True)
        dbg4.context = {"sid": dbg4.open_session("toggle", True, {}), "g": 5}
        keys_map = CommandMap(path=Path("/t"), sha256="x", commands=(ENTER,))
        err = io.StringIO()
        with Seams(hub, real_run=True), contextlib.redirect_stderr(err):
            daemon.make_deliver(keys_map, 750, "ctrl+v", {}, dbg4)("press enter")
        s4 = sorted(d for d in tmp.iterdir() if d.is_dir())[-1]
        names = [
            json.loads(x)["ev"] for x in (s4 / "events.jsonl").read_text().splitlines() if x.strip()
        ]
        assert "atspi_trace" not in names and not list(s4.glob("atspi-*")), (
            "a keys command writes no atspi event and no dump"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(quiet, ignore_errors=True)


def bench_load(path: Path) -> bool:
    """The capture file parses as a node dump for tests/bench/atspi_dump.py
    (the point of keeping the probe's schema). The app key comes from the
    walked tree, which in this fixture is a synthetic one — so the check is
    that the header was skipped and the element came back."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "bench"))
    from atspi_dump import load_dump

    apps = load_dump(path)
    return sum(len(v) for v in apps.values()) == 1 and any(
        n.name == "New Tab" for v in apps.values() for n in v
    )


# --- 7. import purity ---------------------------------------------------------


def test_the_state_reader_uses_the_real_get_state_set_name_and_a_missing_accessor_raises_instead_of_reading_empty():
    # Host truth, (tests/bench/ATSPI-STATES.md): a gi-based
    # pyatspi Accessible has NO getStates() and NO queryState() — the only
    # state accessor is `get_state_set` (aliased `getState`), while the
    # STATE_* CONSTANTS do live at top level. The old test pinned the phantom
    # name and a fallback that can never fire, so every host read returned
    # empty and every state rule degraded to walk-all while the fakes stayed
    # green. This pins the real name, and pins that a client whose name drifts
    # RAISES instead of being silenced: `PyAtspiBackend.states` catches
    # nothing, and `_read_states_with_tally` counts the raise as an empty read for the
    # self-test. Injected fake module: the fakes elsewhere speak our own
    # duck-type and cannot catch a mismatch with the real library.
    class StateSet:
        def __init__(self, consts):
            self._c = set(consts)

        def contains(self, c):
            return c in self._c  # ints only: labels are OURS

    class Real:  # pyatspi as it really is
        def get_state_set(self):
            return StateSet((1, 4))

    class Aliased:  # pyatspi's alias binding: one
        def getState(self):  # noqa: N802 - the real pyatspi alias member name
            return StateSet((2, 8))

        get_state_set = getState

    class Drifted:  # no accessor under our name
        pass

    mod = types.ModuleType("pyatspi")
    mod.STATE_ACTIVE, mod.STATE_FOCUSED = 1, 2
    mod.STATE_SHOWING, mod.STATE_VISIBLE = 4, 8
    saved = sys.modules.get("pyatspi")
    sys.modules["pyatspi"] = mod
    try:
        be = atspi.PyAtspiBackend()
        assert be.states(Real()) == frozenset({"active", "showing"}), (
            "PyAtspiBackend.states reads get_state_set() (real pyatspi name)"
        )
        assert be.states(Aliased()) == frozenset({"focused", "visible"}), (
            "the contains() loop honors the int constants, not the labels"
        )
        raised = None
        try:
            be.states(Drifted())
        except AttributeError as e:
            raised = e
        assert raised is not None, "a node with no such accessor raises — nothing is swallowed"
        # ...and the module-level reader turns that raise into the counted
        # empty read the self-test is built on.
        assert atspi._read_states_with_tally(be, Drifted()) == frozenset() and (
            be.states_reads,
            be.states_empty,
        ) == (1, 1), "_read_states_with_tally counts a raising read as empty, not as an error"
        assert atspi._read_states_with_tally(be, Real()) == frozenset({"active", "showing"}) and (
            be.states_reads,
            be.states_empty,
        ) == (2, 1), "_read_states_with_tally counts a real read as non-empty"
        assert (
            atspi._read_states_with_tally(object(), Real()) == frozenset()
            and getattr(be, "states_reads", 0) == 2
        ), "_read_states_with_tally does not count a backend without the accessor"
    finally:
        if saved is None:
            del sys.modules["pyatspi"]
        else:
            sys.modules["pyatspi"] = saved


def test_the_module_reimports_without_a_display_and_no_import_pulls_in_an_atspi_library():
    """The proof lives in a fresh interpreter: importing the modules with
    DISPLAY unset must neither raise nor pull in an AT-SPI library. An
    in-process reload or sys.modules probe cannot work here — pytest imports
    every suite module before any test runs, so the shared process already
    holds whatever they import (and a reload would rebind classes other
    suites' except clauses match against)."""
    code = (
        "import sys; sys.path.insert(0, 'src');"
        "import linux_voice_access.grammar, linux_voice_access.executors, linux_voice_access.atspi;"
        "import linux_voice_access.atspi_host; import linux_voice_access.daemon;"
        "assert not [m for m in sys.modules"
        " if m.split('.')[0] in ('gi', 'pyatspi')];"
        "print('clean')"
    )
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert proc.returncode == 0 and "clean" in proc.stdout, (
        "grammar/executors/atspi/atspi_host/daemon all import with DISPLAY "
        f"unset and pull in no gi/pyatspi ({proc.stderr.strip()[-120:]})"
    )


def test_the_module_reads_the_bus_without_the_reactive_library_and_only_the_producer_mourns_it():
    """The in-guest reader helpers run this module on the guest's SYSTEM
    python, which lacks the venv's reactivex: the import must stay whole,
    enablement and node dumps must work, and only constructing the state
    producer names the missing package. Proven in a fresh interpreter for
    the same reason as the DISPLAY check — the shared process already holds
    reactivex, and only the import-time guard matters here."""
    code = """
import sys
sys.path.insert(0, "src")
sys.modules["reactivex"] = None
import linux_voice_access.atspi as a
import linux_voice_access.atspi_host

assert a._reactivex_import_error, "the import must record what it lost"


def dead_runner(*args, **kwargs):
    raise OSError("no busctl")


assert a.enable_accessibility(dead_runner) is None, "enablement runs and tolerates"
assert a.make_backend() is None, "the walk half answers with no client library"
n = a.UINode(name="Save", role="push button", actions=("click",), path="tool bar/button")
assert a.node_to_dump_row(n)["name"] == "Save", "node rows still dump"
try:
    a.AtspiHub(object())
except RuntimeError as e:
    assert "reactivex" in str(e), "the producer names the missing library"
else:
    raise AssertionError("AtspiHub constructed without reactivex")
print("clean")
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    assert proc.returncode == 0 and "clean" in proc.stdout, (
        "atspi/atspi_host import, enable and dump without reactivex; the "
        f"hub alone refuses ({proc.stderr.strip()[-160:]})"
    )


def test_hidden_documents_and_closed_menus_are_pruned_and_a_walk_without_either_signal_admits_it_could_not_judge():
    # What the speaker cannot see is never interactable.
    # The two junk masses a browser tree is built of are hidden-tab documents
    # and closed menus — 14 and 417 rows of 4293 in a two-window real-browser
    # capture — and every one used to be walked for
    # names the speaker will never look at.
    def doc(title, uri, shown, *kids):
        return Node(
            title,
            "document web",
            states=("showing", "visible") if shown else ("enabled", "selectable", "focusable"),
            attrs={"URL": uri},
            children=list(kids),
        )

    def menu(label, shown, *items):
        return Node(
            label,
            "menu",
            ("click",),
            states=("showing", "visible", "enabled") if shown else ("enabled", "selectable"),
            children=list(items),
        )

    tree = app(
        Node(
            "Browser",
            "frame",
            states=("active", "showing", "visible"),
            children=[
                Node(
                    "menubar",
                    "menu bar",
                    children=[
                        menu("File", False, Node("New Window", "menu item", ("click",))),
                        menu("View", True, Node("Reload", "menu item", ("click",))),
                        menu("", False, Node("Parked", "menu item", ("click",))),
                    ],
                ),
                doc(
                    "Fedora", "https://fedoraproject.org", True, Node("Download", "link", ("jump",))
                ),
                doc("Tube", "https://youtube.com", False, Node("Subscribe", "link", ("jump",))),
            ],
        )
    )
    h, _be = hub_for(tree)
    tr = {}
    pool = [(n.name, n.role) for n in h.interactive("konsole", trace=tr)]
    assert ("Download", "link") in pool, "a shown document is walked normally"
    assert ("Subscribe", "link") not in pool, (
        "a document that is not showing is never descended into"
    )
    assert tr["prune"] == {
        "docs_hidden": 1,
        "docs_unjudged": 0,
        "menus_closed": 2,
        "out_of_view": 0,
        "rects_unjudged": 0,
        "unplaced": 0,
        # the window node carries no rect: the box
        # gate says so instead of silently not running
        "boxes_unjudged": 1,
        "off_tabs": 0,
        "tabs_unjudged": 0,
    }, "and is counted as pruned, never silently skipped"
    assert ("File", "menu") in pool and ("View", "menu") in pool, (
        "a closed menu keeps its named bar entry - click opens it"
    )
    assert ("New Window", "menu item") not in pool, "but none of its unrealized items are pooled"
    assert ("Reload", "menu item") in pool, "an open menu is descended into and its items pooled"
    assert ("Parked", "menu item") not in pool and ("", "menu") not in pool, (
        "an unnamed closed menu is gone: nothing on screen names it"
    )
    assert tr["gate"] == "states", "the gate names the signal that judged this walk"
    assert [(n.name, n.role) for n in h.interactive("konsole")] == pool, (
        "an untraced walk takes the identical decisions"
    )

    def rect_tab(shown):
        """A document whose toolkit answers no states at all — the rect-only
        path: the component extents are the whole visibility signal."""
        return Node(
            "Tab",
            "document web",
            rect=(0, 0, 1200, 800) if shown else (0, 0, 0, 0),
            children=[Node("Inside", "link", ("jump",))],
        )

    hv, _ = hub_for(app(Node("F", "frame", children=[rect_tab(True)])))
    tv = {}
    got_v = [n.name for n in hv.interactive("konsole", trace=tv)]
    assert got_v == ["Inside"], "extents with an area mean visible"
    assert tv["gate"] == "rect" and tv["prune"]["docs_hidden"] == 0, (
        "and the gate reports rect as the signal"
    )
    hh, _ = hub_for(app(Node("F", "frame", children=[rect_tab(False)])))
    th = {}
    assert (
        [n.name for n in hh.interactive("konsole", trace=th)] == []
        and th["gate"] == "rect"
        and th["prune"]["docs_hidden"] == 1
    ), "zero-area extents mean hidden, with no states involved"

    # Neither signal: the walk must be exactly what it was before the gate —
    # and say it could not tell, rather than pretending it checked.
    hn, _ = hub_for(
        app(
            Node(
                "F",
                "frame",
                children=[Node("D", "document web", children=[Node("Inside", "link", ("jump",))])],
            )
        ),
        backend_cls=NoRectBackend,
    )
    tn = {}
    assert [n.name for n in hn.interactive("konsole", trace=tn)] == ["Inside"], (
        "with no states and no extents accessor the walk is unchanged"
    )
    assert tn["gate"] == "unavailable" and tn["prune"] == {
        "docs_hidden": 0,
        "docs_unjudged": 1,
        "menus_closed": 0,
        "out_of_view": 0,
        "rects_unjudged": 0,
        "unplaced": 0,
        "boxes_unjudged": 1,
        "off_tabs": 0,
        "tabs_unjudged": 0,
    }, "counted as unjudged under an unavailable gate"


def test_a_zero_area_surface_is_unmapped_whatever_its_states_claim_so_its_phantom_children_are_pruned():
    # Konsole on kwin_wayland: Qt answers
    # SHOWING|VISIBLE for a menu bar it hides and for every popup surface it
    # never realized, and anchors the popup items' extents in the popup's own
    # unmapped surface — phantom rects the hint chips would paint mid-window
    # (the 75-chip wall). For the surface nodes themselves the extents decide,
    # before states: a zero-area answer is an unmapped surface whatever the
    # state flags claim. No answer at all is no answer (doctrine).
    def node(name, role, actions=(), rect=None, kids=()):
        return Node(
            name, role, actions, states=("showing", "visible"), rect=rect, children=list(kids)
        )

    popup = node(
        "",
        "popup menu",
        rect=(0, 0, 0, 0),
        kids=[node("Print Screen...", "menu item", ("Press",), rect=(4, 159, 270, 29))],
    )
    zero_bar = node(
        "",
        "menu bar",
        rect=(0, 0, 0, 0),
        kids=[node("File", "menu item", ("ShowMenu",), rect=(0, 0, 41, 26), kids=[popup])],
    )
    real_bar = node(
        "",
        "menu bar",
        rect=(0, 0, 410, 26),
        kids=[node("Help", "menu item", ("ShowMenu",), rect=(320, 0, 60, 26))],
    )
    # The same lie on the other two surfaces konsole serves (raw guest
    # : the decoy tab strip answers [0,0,0,0] while its
    # tab rows carry phantom popup-local extents, and the collapsed
    # profile combos ([0,0,0,0]) anchor their unrealized list items as
    # full-width bands at the surface origin.
    decoy = node(
        "Command",
        "page tab list",
        rect=(0, 0, 0, 0),
        kids=[node("Warnings", "page tab", ("Press",), rect=(86, 319, 80, 30))],
    )
    combo = node(
        "SSH Config",
        "combo box",
        rect=(0, 0, 0, 0),
        kids=[
            node(
                "",
                "list",
                rect=(0, 0, 0, 0),
                kids=[node("SSH Config", "list item", ("Press",), rect=(0, 0, 640, 27))],
            )
        ],
    )
    real_strip = node(
        "~ : bash",
        "page tab list",
        rect=(0, 46, 773, 31),
        kids=[node("Tab2", "page tab", ("Press",), rect=(87, 46, 87, 30))],
    )
    tree = app(
        Node(
            "Term",
            "frame",
            states=("active", "showing", "visible"),
            rect=(0, 0, 800, 600),
            children=[
                zero_bar,
                real_bar,
                decoy,
                combo,
                real_strip,
                node("Tab1", "page tab", ("Press",), rect=(0, 46, 87, 30)),
            ],
        )
    )
    h, _be = hub_for(tree)
    tr = {}
    pool = [(n.name, n.role) for n in h.interactive("konsole", trace=tr)]
    assert ("File", "menu item") not in pool and ("Print Screen...", "menu item") not in pool, (
        "a zero-area menu bar is not descended into"
    )
    assert ("Help", "menu item") in pool, "a menu bar with real extents keeps its named bar entry"
    assert ("Warnings", "page tab") not in pool, "a zero-area tab strip loses its phantom tabs"
    assert ("SSH Config", "list item") not in pool, (
        "a collapsed combo box loses its unrealized list items"
    )
    assert ("SSH Config", "combo box") in pool and ("Command", "page tab list") not in pool, (
        "a pruned surface keeps only its own nameable node (VS-47)"
    )
    assert ("Tab1", "page tab") in pool, "page tabs are untouched by the menu-surface rule"
    assert ("Tab2", "page tab") in pool, "a tab strip with real extents keeps its tabs"
    assert tr["prune"]["menus_closed"] >= 1, "the pruned surface is counted, never silently skipped"


def test_a_web_document_list_row_without_its_own_action_yields_its_slot_to_the_actionable_content_inside():
    # (Firefox + Wikipedia 'Close'): on a
    # web page every list entry is a `list item` to Gecko — a container
    # with NO action of its own, named bullet plus content — while the
    # clickable thing sits INSIDE it as a `link`. Pooling that container
    # put the chip and the stored confirmation on the row: `click <N>`
    # armed '• Close (TV series)' and YES ended in "exposes no action to
    # fire and cannot be selected via its list" (the ul's list exposes no
    # Selection interface) — the link never opened. A web-document list
    # row with no action of its own is not itself interactive; its
    # actionable content already is, and the walk pools that. OUTSIDE a
    # document (file rows, toolkits' real lists) the selection
    # lane stands exactly as it was.
    def node(name, role, actions=(), kids=()):
        return Node(name, role, actions, states=("showing", "visible"), children=list(kids))

    tree = app(
        Node(
            "Browser",
            "frame",
            states=("active", "showing", "visible"),
            children=[
                node(
                    "Close - Wikipedia",
                    "document web",
                    kids=[
                        node(
                            "",
                            "list",
                            kids=[
                                node(
                                    "\u2022 Close (TV series)",
                                    "list item",
                                    kids=[node("Close (TV series)", "link", ("jump",))],
                                ),
                                node(
                                    "\u2022 Cancel account",
                                    "list item",
                                    kids=[node("Cancel account", "link", ("jump",))],
                                ),
                                node(
                                    "\u2022 Close (Kim Wilde album)",
                                    "list item",
                                    ("clickAncestor",),
                                    kids=[node("Close (Kim Wilde album)", "link", ("jump",))],
                                ),
                            ],
                        ),
                        node(
                            "",
                            "list",
                            kids=[
                                node("Close to You", "list item", ("select",)),
                            ],
                        ),
                        node("", "paragraph", kids=[node("Close (2007 film)", "link", ("jump",))]),
                    ],
                ),
                node(
                    "",
                    "filler",
                    kids=[
                        node("photo.jpg", "list item"),
                        node("Card row", "list item", ("clickAncestor",)),
                    ],
                ),
            ],
        )
    )
    h, _ = hub_for(tree)
    tr = {}
    pool = [(n.name, n.role) for n in h.interactive("konsole", trace=tr)]
    assert (
        ("\u2022 Close (TV series)", "list item") not in pool
        and ("Close (TV series)", "link") in pool
        and ("Close (2007 film)", "link") in pool
    ), "the actionable content of web list rows is pooled"
    assert (
        ("Cancel account", "link") in pool
        and ("\u2022 Cancel account", "list item") not in pool
        and not any(r == "list item" and n.startswith("\u2022") for n, r in pool)
    ), (
        "so the bullet-prefixed container name can neither shadow the "
        "link nor become the confirmation's stored element"
    )
    assert ("\u2022 Close (Kim Wilde album)", "list item") not in pool and (
        "Close (Kim Wilde album)",
        "link",
    ) in pool, (
        "a web row whose ONLY action is the no-op clickAncestor goes "
        "too (measured FIRED-via-clickAncestor-but-nothing-opens), its "
        "link stays"
    )
    assert ("Close to You", "list item") in pool, (
        "a web list row with a REAL action of its own (ARIA option: select) keeps its slot"
    )
    assert ("photo.jpg", "list item") in pool and ("Card row", "list item") in pool, (
        "outside a document the actionless list item keeps the VS-25 "
        "selection lane and a clickAncestor row is untouched"
    )
    assert [(n.name, n.role) for n in h.interactive("konsole")] == pool, (
        "an untraced walk takes the identical decisions"
    )


def test_geckos_web_button_role_reaches_the_pool_with_its_press_action():
    """A web <button> AND <div role="button"> answer AT-SPI as role
    "button" with the real action "press" — Gecko's own spelling, one no
    toolkit uses, so without the name in INTERACTIVE_ROLES no web-page
    button reaches the chip pool: no chip, no named
    click, no confirmation lane (the dump of tests/e2e/pages/vs80roles.html
    under debug-captures/vs80-repro/ is the evidence; every other web widget
    already answers a role the pool knows — "check box", "radio button",
    "combo box", "entry", "slider"). The pool gate judges name and actions,
    never the tier, so the dangerous-NAMED button pools exactly like the
    safe one and the executor's name ladder stays the only tier decision."""

    def node(name, role, actions=(), kids=()):
        return Node(name, role, actions, states=("showing", "visible"), children=list(kids))

    tree = app(
        Node(
            "Browser",
            "frame",
            states=("active", "showing", "visible"),
            children=[
                node(
                    "VS80PAGE A",
                    "document web",
                    kids=[
                        node("Open the vs80 report", "button", ("press",)),
                        node("Close the vs80 panel", "button", ("press",)),
                        node("Format the vs80 disk", "button", ("press",)),
                        node("Vs80AriaDivButton", "button", ("press",)),
                        node("", "button", ()),
                    ],
                ),
                node("New Tab", "push button", ("Press",)),
            ],
        )
    )
    hub, _ = hub_for(tree)
    pool = [(node.name, node.role) for node in hub.interactive("konsole")]
    assert (
        ("Open the vs80 report", "button") in pool
        and ("Close the vs80 panel", "button") in pool
        and ("Format the vs80 disk", "button") in pool
        and ("Vs80AriaDivButton", "button") in pool
    ), (
        "web buttons pool by role whatever their names: the tier is made "
        "later, by the name ladder, on BOTH click paths"
    )
    assert ("", "button") not in pool, "an unnamed actionless node gets no slot"
    assert ("New Tab", "push button") in pool, "the toolkit button is untouched"


def test_the_role_word_button_filters_to_geckos_web_spelling_too():
    """`click button <name>` filters by role: the word "button" must reach
    the toolkit spellings AND Gecko's web role, or the filter hides the
    web-role buttons the pool accepts."""

    web = [
        ui("Close the vs80 panel", "button", ("press",)),
        ui("New Tab", "push button", ("Press",)),
    ]
    traced = {}
    out = atspi.resolve(web, "button close the vs80 panel", atspi.BUILTIN_ALIASES, trace=traced)
    assert traced["role_filter"] == "button" and [node.name for node in out] == [
        "Close the vs80 panel"
    ], "the web button answers to the role word"
    out = atspi.resolve(web, "button new tab", atspi.BUILTIN_ALIASES)
    assert [node.name for node in out] == ["New Tab"], "the toolkit button still does"


def test_nodes_fully_outside_the_window_rect_are_culled_while_partials_and_unreadable_rects_stay_pooled():
    """box cull, the grid: what lies FULLY outside the walked
    window's own component rect is never pooled (edge-tangent is outside,
    the bench rule's edge semantics); a partial overlap is kept, and so is
    any node whose rect did not answer — counted, never silently culled.
    A window whose own box is unreadable walks exactly as before, saying
    `boxes_unjudged`."""

    class ThrowingRectBackend(FakeBackend):
        """A component-extents read that raises for one node — a dead
        accessible mid-walk: the node stays pooled and counted."""

        def rect(self, n):
            if n.name == "boom":
                raise RuntimeError("D-Bus timeout")
            return super().rect(n)

    def boxwin(rect):
        """One active 200x100 window carrying the full classification grid
        as its children."""
        kids = [
            Node("inside", "push button", ("Press",), rect=(10, 10, 50, 20)),
            Node("point", "push button", ("Press",), rect=(5, 5, 0, 0)),
            Node("partial-left", "push button", ("Press",), rect=(-10, 40, 50, 20)),
            Node("partial-right", "push button", ("Press",), rect=(180, 40, 40, 20)),
            Node("no-rect", "push button", ("Press",)),
            Node("zero", "push button", ("Press",), rect=(0, 0, 0, 0)),
            Node("boom", "push button", ("Press",), rect=(10, 50, 50, 20)),
            Node("out-left", "push button", ("Press",), rect=(-60, 40, 50, 20)),
            Node("out-right", "push button", ("Press",), rect=(201, 40, 50, 20)),
            Node("out-above", "push button", ("Press",), rect=(40, -30, 50, 20)),
            Node("out-below", "push button", ("Press",), rect=(40, 101, 50, 20)),
            Node("tangent-left", "push button", ("Press",), rect=(-50, 40, 50, 20)),
            Node("tangent-right", "push button", ("Press",), rect=(200, 40, 50, 20)),
            Node("tangent-above", "push button", ("Press",), rect=(40, -20, 50, 20)),
            Node("tangent-below", "push button", ("Press",), rect=(40, 100, 50, 20)),
        ]
        return app(
            Node("W", "frame", states=("active", "showing", "visible"), rect=rect, children=kids)
        )

    h, _ = hub_for(boxwin((0, 0, 200, 100)), backend_cls=ThrowingRectBackend)
    tr = {}
    pool = sorted(n.name for n in h.interactive("konsole", trace=tr))
    assert pool == [
        "boom",
        "inside",
        "no-rect",
        "partial-left",
        "partial-right",
        "point",
        "zero",
    ], "inside, point-inside and both partials stay pooled"
    assert tr["prune"]["out_of_view"] == 8, (
        "fully-outside left/right/above/below and all four tangents cull"
    )
    assert tr["prune"]["rects_unjudged"] == 3 and tr["prune"]["boxes_unjudged"] == 0, (
        "a null rect, the (0,0,0,0) sentinel and a raised read keep the "
        "node, counted unjudged - never judged inside either"
    )
    assert tr["frames"][0]["box"] == [0, 0, 200, 100] and tr["frames"][0]["out_of_view"] == 8, (
        "the frame row carries the box the axis judged and its own tally"
    )
    assert sorted(n.name for n in h.interactive("konsole")) == pool, (
        "an untraced walk takes the identical decisions"
    )

    for bad, why in ((None, "no component interface"), ((0, 0, 0, 0), "zero-area box")):
        h, _ = hub_for(boxwin(bad), backend_cls=ThrowingRectBackend)
        tb = {}
        got = sorted(n.name for n in h.interactive("konsole", trace=tb))
        assert len(got) == 15 and tb["prune"]["out_of_view"] == 0, (
            f"box unreadable ({why}): the walk is unchanged"
        )
        assert (
            tb["prune"]["boxes_unjudged"] == 1
            and tb["frames"][0]["box"] is None
            and "out_of_view" not in tb["frames"][0]
        ), f"...and says so ({why})"
    h, _ = hub_for(boxwin((0, 0, 200, 100)), backend_cls=NoRectBackend)
    tn = {}
    assert len(h.interactive("konsole", trace=tn)) == 15 and tn["prune"]["boxes_unjudged"] == 1, (
        "a backend with no extents accessor at all walks unchanged"
    )

    # The (0,0,0,0) sentinel is "some toolkits' way of answering no rect"
    # (tests/bench/ATSPI-STATES.md), never a position: RAW, it sits fully ABOVE an
    # X11 client-area box that starts below the origin (title bar, as in
    # tests/fixtures/offview-x11-firefox.jsonl's [0,28,...]) and would be
    # culled there while landing "inside" a Wayland [0,0,...] box — the
    # unjudged verdict must not depend on the stack. The origin-box case is
    # the `zero` grid node above: pooled AND counted unjudged, not "inside".
    x11 = app(
        Node(
            "W",
            "frame",
            states=("active", "showing", "visible"),
            rect=(0, 28, 200, 100),
            children=[
                Node("zero", "push button", ("Press",), rect=(0, 0, 0, 0)),
                Node("below", "push button", ("Press",), rect=(0, 200, 50, 20)),
            ],
        )
    )
    h, _ = hub_for(x11)
    tx = {}
    got = [n.name for n in h.interactive("konsole", trace=tx)]
    assert (
        got == ["zero"] and tx["prune"]["out_of_view"] == 1 and tx["prune"]["rects_unjudged"] == 1
    ), (
        "a (0,0,0,0) sentinel under an X11 box starting below the origin "
        "is pooled and counted unjudged, NOT culled"
    )


def test_an_off_screen_container_is_descended_and_only_its_clickable_children_are_culled_one_by_one():
    """The box verdict judges CLICKABLES only — containers are always
    descended into. Measured 2026-11-30 on both guest stacks: scrolled,
    Gecko reported Wikipedia's article wrapper section with y shifted by
    the scroll and the height pinned to the viewport ([0,-5113,1280,669],
    showing=false) while every link inside stayed correct and showing —
    a subtree cull at that one lying container blacked the whole article
    out (pool 71→5). So the off-screen container "scroller" is descended,
    and its clickable children (deep-1, deep-2 at y=500) are rect-read
    and culled ONE BY ONE. A container crossing the box edge ("half")
    was always judged child by child."""

    class VisitingBackend(FakeBackend):
        """Counts what a walk actually touched, so "never descended into"
        is proven by zero visits, not by an empty pool."""

        def __init__(self, apps):
            super().__init__(apps)
            self.visits: dict[str, int] = {}
            self.rect_reads: dict[str, int] = {}

        def role(self, n):
            self.visits[n.name] = self.visits.get(n.name, 0) + 1
            return super().role(n)

        def rect(self, n):
            self.rect_reads[n.name] = self.rect_reads.get(n.name, 0) + 1
            return super().rect(n)

    def deep(name):
        return Node(name, "push button", ("Press",), rect=(0, 500, 100, 20))

    tree = app(
        Node(
            "W",
            "frame",
            states=("active", "showing", "visible"),
            rect=(0, 0, 200, 100),
            children=[
                Node(
                    "scroller",
                    "panel",
                    rect=(0, 500, 300, 200),
                    children=[deep("deep-1"), deep("deep-2")],
                ),
                Node(
                    "half",
                    "panel",
                    rect=(0, 90, 200, 30),
                    children=[
                        Node("in-child", "push button", ("Press",), rect=(0, 90, 200, 10)),
                        Node("out-child", "push button", ("Press",), rect=(0, 130, 200, 20)),
                    ],
                ),
            ],
        )
    )
    h, be = hub_for(tree, backend_cls=VisitingBackend)
    tr = {}
    pool = [n.name for n in h.interactive("konsole", trace=tr)]
    # 2 = the node's own pop + ONE strip-probe read: the node is a
    # child of a scanned parent (children 2..64 pop -> the parent's first
    # children are role-read ONCE, cached). A probe reads, it does not
    # descend — the deep children stay at their single pop visit.
    assert be.visits.get("scroller") == 2, "an outside container is descended, not culled itself"
    assert (
        be.visits.get("deep-1") == 1
        and be.visits.get("deep-2") == 1
        and tr["prune"]["out_of_view"] == 3
    ), "its clickable children are judged and culled one by one"
    assert be.rect_reads.get("deep-1") == 1 and be.rect_reads.get("deep-2") == 1, (
        "the judgement costs a rect read per child"
    )
    assert pool == ["in-child"], "nothing outside survives the pool"
    assert (
        be.visits.get("half") == 2
        and be.visits.get("in-child") == 1
        and be.visits.get("out-child") == 1
    ), "a partial container is descended into and judged child by child"


def test_the_box_axis_and_the_states_axis_keep_separate_counters_and_no_node_is_culled_by_both():
    """vs: two axes, two counter sets. The hidden-document and
    closed-menu cases keep their old counters with box culling ON, and
    what the states gate pruned is never re-judged — so nothing the box
    culls is counted by both gates."""

    def doc(title, uri, shown, rect, *kids):
        return Node(
            title,
            "document web",
            states=("showing", "visible") if shown else ("enabled", "selectable", "focusable"),
            rect=rect,
            attrs={"URL": uri},
            children=list(kids),
        )

    def menu(label, shown, rect, *items):
        return Node(
            label,
            "menu",
            ("click",),
            states=("showing", "visible", "enabled") if shown else ("enabled", "selectable"),
            rect=rect,
            children=list(items),
        )

    def browser(win_rect):
        return app(
            Node(
                "Browser",
                "frame",
                states=("active", "showing", "visible"),
                rect=win_rect,
                children=[
                    Node(
                        "menubar",
                        "menu bar",
                        rect=(0, 0, 1200, 30),
                        children=[
                            menu(
                                "File",
                                False,
                                (0, 1500, 60, 20),
                                Node("New Window", "menu item", ("click",)),
                            ),
                            menu(
                                "View",
                                True,
                                (0, 4, 60, 22),
                                Node("Reload", "menu item", ("click",), rect=(0, 26, 120, 24)),
                            ),
                            menu(
                                "",
                                False,
                                (0, 1600, 60, 20),
                                Node("Parked", "menu item", ("click",)),
                            ),
                        ],
                    ),
                    doc(
                        "Fedora",
                        "https://fedoraproject.org",
                        True,
                        (0, 30, 1200, 800),
                        Node("Download", "link", ("jump",), rect=(10, 40, 200, 30)),
                        Node("BelowFold", "link", ("jump",), rect=(0, 1500, 300, 40)),
                    ),
                    doc(
                        "Tube",
                        "https://youtube.com",
                        False,
                        (0, 2000, 1200, 600),
                        Node("Subscribe", "link", ("jump",), rect=(0, 2010, 100, 30)),
                    ),
                ],
            )
        )

    h, _ = hub_for(browser((0, 0, 1200, 900)))
    on = {}
    pool_on = sorted((n.name, n.role) for n in h.interactive("konsole", trace=on))
    h, _ = hub_for(browser(None))
    off = {}
    pool_off = sorted((n.name, n.role) for n in h.interactive("konsole", trace=off))
    assert (
        {k: on["prune"][k] for k in ("docs_hidden", "docs_unjudged", "menus_closed")}
        == {k: off["prune"][k] for k in ("docs_hidden", "docs_unjudged", "menus_closed")}
        == {"docs_hidden": 1, "docs_unjudged": 0, "menus_closed": 2}
    ), "the states-gate counters are identical with the box axis ON"
    assert set(pool_off) - set(pool_on) == {("BelowFold", "link")}, (
        "box culling removes exactly the below-fold link, nothing else"
    )
    assert (
        on["prune"]["out_of_view"] == 1
        and on["prune"]["rects_unjudged"] == 0
        and on["prune"]["boxes_unjudged"] == 0
    ), (
        "the outside hidden tab and the VS-47-pruned menus are NOT also "
        "out_of_view - no node is culled by both axes"
    )
    assert ("File", "menu") in pool_on and ("Reload", "menu item") in pool_on, (
        "the closed-but-named menu stays pooled under VS-47's rule whatever its geometry says"
    )


def test_only_the_selected_tabs_page_is_walked_and_hidden_tab_subtrees_are_pruned_whatever_the_child_order():
    """tab-structure gate, SELF-SERVED at the container's own pop,
    (a8_dolphin_tabs, wayland guest, Dolphin KF6,
    tabs e2e-tabA-dir / e2e-tabB-dir, tabB active). The live dump is the
    fixture's child order: filler -> [layered pane, page tab list] — the
    CONTAINER before the strip, which is what killed the first trigger:
    a decision taken at the strip's pop arrived after DFS had already
    walked the hidden page's whole 500-row subtree (the run proved it:
    off_tabs:1 with hidden rows in the pool). Self-service fixes the
    trigger, not the rules: a popped node asks its PARENT's strip (cached
    scan), and if its own child count answers the tab count it prunes its
    own hidden pages — in either child order."""

    def page(letter):
        """One tab's page: the live filler answers NO name (the tabs
        carry them), and its cells read the measured LIE — active+
        showing+visible even under a hidden tab."""
        return Node(
            "",
            "filler",
            states=("active", "showing", "visible"),
            children=[
                Node(
                    f"file-{letter}-{i:03d}.txt",
                    "list item",
                    (),
                    states=("active", "showing", "visible"),
                )
                for i in range(1, 4)
            ],
        )

    def tree(sel, order="qt", n_pages=2, decoy=None, n_tabs=2):
        """The measured subtree: a filler holding the layered pane
        "Location View" (child i = tab i's page) and the page tab list
        (named by the ACTIVE tab, carrying the tabs AND two scroll
        buttons). order="qt" is the live child order that exposed the
        bug; order="gecko" swaps the two to prove order-blindness. A
        decoy pops first and answers the tab count before the box does."""
        tab_a = Node("e2e-tabA-dir", "page tab", ("Press",))
        tab_b = Node("e2e-tabB-dir", "page tab", ("Press",))
        tabs = [tab_a, tab_b] if n_tabs == 2 else [tab_a]
        strip = Node(
            "e2e-tabB-dir",
            "page tab list",
            states=("showing", "visible"),
            children=[
                *tabs,
                Node("Scroll Left", "push button", ("Press",)),
                Node("Scroll Right", "push button", ("Press",)),
            ],
            selected_children=sel(tab_a, tab_b),
        )
        box_kids = [page("a"), page("b")]
        if n_pages == 3:
            box_kids.append(Node("extra", "filler"))
        box = Node("Location View", "layered pane", children=box_kids)
        kids = [box, strip] if order == "qt" else [strip, box]
        if decoy is not None:
            kids = [decoy, *kids]
        return app(
            Node(
                "e2e-tabB-dir — Dolphin",
                "frame",
                states=("active", "showing", "visible"),
                children=[Node("", "filler", children=kids)],
            )
        )

    def sel_second(_a, b):
        return [b]

    # The PRIMARY leg is the live child order: container before strip.
    # Selection answers the SECOND tab; tab A's rows must never exist.
    h, _ = hub_for(tree(sel_second))
    tr = {}
    pool = [n.name for n in h.interactive("konsole", trace=tr)]
    assert all(f"file-b-{i:03d}.txt" in pool for i in range(1, 4)), (
        "live Qt child order [container, strip]: the active tab's cells are pooled"
    )
    assert not any(n.startswith("file-a-") for n in pool) and not any(
        d["name"].startswith("file-a-") for d in tr["nodes"]
    ), (
        "...and the hidden tab's rows are absent from pool AND dump — "
        "its subtree never entered the walk"
    )
    assert all(
        k in pool for k in ("e2e-tabA-dir", "e2e-tabB-dir", "Scroll Left", "Scroll Right")
    ), "...the tab strip itself is untouched: tabs and scroll buttons stay pooled"
    assert (
        tr["prune"]["off_tabs"] == 1
        and tr["prune"]["tabs_unjudged"] == 0
        and tr["prune"]["docs_hidden"] == 0
        and tr["prune"]["menus_closed"] == 0
        and tr["prune"]["out_of_view"] == 0
    ), "...the pruned page is counted on its own axis, not a silent skip"
    assert (
        [(r["name"], r["walked"], r["reason"]) for r in tr["pages"]]
        == [("e2e-tabA-dir", False, "off-tab"), ("e2e-tabB-dir", True, "selected-tab")]
        and set(tr["pages"][0]) == {"name", "states", "walked", "reason"}
        and tr["pages"][0]["states"] == ["active", "showing", "visible"]
    ), (
        "...the pages rows follow the frames pattern and are NAMED by "
        "the paired tab - the live page fillers answer no name"
    )
    assert [n.name for n in h.interactive("konsole")] == pool, (
        "...an untraced walk takes the identical decisions"
    )

    hg, _ = hub_for(tree(sel_second, order="gecko"))
    tg = {}
    pg = [n.name for n in hg.interactive("konsole", trace=tg)]
    assert (
        sorted(pg) == sorted(pool) and tg["prune"] == tr["prune"] and tg["pages"] == tr["pages"]
    ), (
        "Gecko child order [strip, container]: identical pool, counters "
        "and rows - self-service is order-blind and the audit sweep "
        "does not preempt the container still ahead of the walk"
    )

    # Axis-off legs: the walk stays exactly what it was before this gate
    # existed, and says so — one tabs_unjudged and one strip-named row.
    # The container self-serves in all of them; the SELECTION is what
    # fails.
    def off(why, appnode, backend_cls=FakeBackend, reason="no-selection"):
        h, _ = hub_for(appnode, backend_cls=backend_cls)
        t = {}
        got = [n.name for n in h.interactive("konsole", trace=t)]
        assert (
            any(n.startswith("file-a-") for n in got)
            and t["prune"]["off_tabs"] == 0
            and t["prune"]["tabs_unjudged"] == 1
        ), f"{why}: axis off - hidden tab's cells stay pooled, and counted, never silent"
        assert [(r["name"], r["walked"], r["reason"]) for r in t["pages"]] == [
            ("e2e-tabB-dir", False, reason)
        ], f"...{why}: one row naming the strip, reason {reason}"
        return t

    off("no Selection accessor at all", tree(sel_second), NoSelectionBackend)
    off("no selected child", tree(lambda a, b: []))
    off("two selected children", tree(lambda a, b: [a, b]))
    off(
        "the selected child is not a page tab",
        tree(lambda a, b: [Node("Scroll Left", "push button")]),
    )

    # The no-container evidence line: NO child answers the strip's tab
    # count (the layered pane grew a third page), so no self-service
    # ever fires and the walk's audit sweep counts the witnessed strip.
    t = off(
        "no child's child_count matches the tabs",
        tree(sel_second, n_pages=3),
        reason="no-container",
    )
    assert len(t["pages"]) == 1, "...and the sweep says it once, after the walk"

    # Two children answer the count (the ambiguous live shape): the
    # FIRST to pop evaluates, marks the parent, and prunes; the second
    # must NOT re-evaluate or re-count — deterministic in child order.
    h, _ = hub_for(
        tree(
            sel_second,
            decoy=Node(
                "ghost",
                "filler",
                children=[
                    Node("x", "push button", ("Press",)),
                    Node("y", "push button", ("Press",)),
                ],
            ),
        )
    )
    te = {}
    got = [n.name for n in h.interactive("konsole", trace=te)]
    assert (
        "x" not in got
        and "y" in got
        and te["prune"]["off_tabs"] == 1
        and te["prune"]["tabs_unjudged"] == 0
    ), "first-matched sibling prunes exactly one page (the decoy's index-0 child), once"
    assert [(r["name"], r["walked"], r["reason"]) for r in te["pages"]] == [
        ("e2e-tabA-dir", False, "off-tab"),
        ("e2e-tabB-dir", True, "selected-tab"),
    ], "the second matching child never re-evaluates: exactly ONE pages pair, named by the tabs"
    assert any(n.startswith("file-a-") for n in got) and any(
        n.startswith("file-b-") for n in got
    ), (
        "the untouched real container still pools both tabs' cells - "
        "the parent is evaluated, the axis ran once"
    )

    # Lookahead cost guard: a node with more children than the tab-page
    # ceiling is not a tab stack and pays NO strip probe. The walk reads
    # exactly one role per popped node, so role reads == walked proves
    # the probe read nothing at all for this tree.
    class RoleCounter(FakeBackend):
        def __init__(self, apps):
            super().__init__(apps)
            self.role_reads = 0

        def role(self, n):
            self.role_reads += 1
            return super().role(n)

    wide = app(
        Node(
            "W",
            "frame",
            states=("active",),
            children=[
                Node("wide", "filler", children=[Node(f"c{i}", "filler") for i in range(129)])
            ],
        )
    )
    h, be = hub_for(wide, backend_cls=RoleCounter)
    t3 = {}
    h.interactive("konsole", trace=t3)
    assert be.role_reads == t3["walked"] and t3["prune"]["tabs_unjudged"] == 0, (
        "a 129-child node pops with zero strip probes: role reads equal "
        "the walk's own pops, nothing counted"
    )

    # A single-tab strip is not a tabbed window: no pruning logic runs
    # and not ONE counter moves — konsole's and dolphin's single-tab
    # trees are exactly as untouched as an app with no strip at all.
    h, _ = hub_for(tree(sel_second, n_tabs=1))
    t1 = {}
    got1 = [n.name for n in h.interactive("konsole", trace=t1)]
    assert (
        any(n.startswith("file-a-") for n in got1)
        and any(n.startswith("file-b-") for n in got1)
        and t1["prune"]["off_tabs"] == 0
        and t1["prune"]["tabs_unjudged"] == 0
        and t1["pages"] == []
    ), "one tab: both pages walked, nothing counted, no rows"

    # Non-regression: a tree with no page tab list keeps the identical
    # pool and identical counters the pre-fix walk produced.
    h, _ = hub_for(
        app(
            Node("W", "frame", states=("active",), children=[Node("ok", "push button", ("Press",))])
        )
    )
    t2 = {}
    assert (
        [n.name for n in h.interactive("konsole", trace=t2)] == ["ok"]
        and t2["prune"]["off_tabs"] == 0
        and t2["prune"]["tabs_unjudged"] == 0
        and t2["pages"] == []
    ), "an app with no tab strip: same pool, both tab counters zero, no rows"


def test_the_walk_repolls_until_the_unplaced_count_stops_moving_and_confirms_a_steady_placeholder_after_one_stable_poll():
    """: the count of elements answering
    the (-1,-1,-1,-1) layout placeholder MOVES while the page lays out
    and STOPS moving when it is done. The walk polls that count and
    returns the first pool whose count held — so a still-rendering link
    comes back placed, a parked dropdown (placeholder forever, count
    steady) is confirmed after ONE stable poll, and a page that never
    quiets is capped."""

    class SettlingBackend(FakeBackend):
        """`go` answers the placeholder once, then a real rect;
        `parked` answers the placeholder forever."""

        def rect(self, n):
            if n.name == "go":
                self.seen = getattr(self, "seen", 0) + 1
                return (-1, -1, -1, -1) if self.seen == 1 else (10, 20, 30, 20)
            return super().rect(n)

    def settle_tree(*kids):
        return app(
            Node(
                "W",
                "frame",
                states=("active", "showing", "visible"),
                rect=(0, 0, 200, 100),
                children=list(kids),
            )
        )

    h, _ = hub_for(
        settle_tree(Node("go", "link", ("Press",), rect=(-1, -1, -1, -1))),
        backend_cls=SettlingBackend,
    )
    tr = {}
    got = h.interactive("konsole", trace=tr)
    assert (
        [n.name for n in got] == ["go"]
        and got[0].rect == (10, 20, 30, 20)
        and tr["prune"]["unplaced"] == 0
        and tr["settle_walks"] == 1
    ), (
        "the still-rendering link is kept, counted while unplaced, and "
        "returned placed after one poll"
    )

    waits = []
    h2, _ = hub_for(
        settle_tree(Node("parked", "menu item", ("click",), rect=(-1, -1, -1, -1))),
        sleeper=lambda s: waits.append(s),
    )
    tr2 = {}
    got2 = h2.interactive("konsole", trace=tr2)
    assert (
        [n.name for n in got2] == ["parked"]
        and got2[0].rect is None
        and tr2["prune"]["unplaced"] == 1
        and tr2["settle_walks"] == 1
        and len(waits) == 1
    ), (
        "a steady placeholder count is confirmed by ONE stable poll, not "
        "waited to zero: kept clickable, no chip, counted unplaced"
    )

    class MovingBackend(FakeBackend):
        """`a` holds the placeholder always, `b` answers it on every other
        walk: the count alternates 2/1 and never stabilizes."""

        def rect(self, n):
            if n.name == "a":
                return (-1, -1, -1, -1)
            if n.name == "b":
                self.b_seen = getattr(self, "b_seen", 0) + 1
                return (-1, -1, -1, -1) if self.b_seen % 2 else (10, 20, 30, 20)
            return super().rect(n)

    waits2 = []
    h3, _ = hub_for(
        settle_tree(
            Node("a", "push button", ("Press",), rect=(-1, -1, -1, -1)),
            Node("b", "push button", ("Press",), rect=(-1, -1, -1, -1)),
        ),
        sleeper=lambda s: waits2.append(s),
        backend_cls=MovingBackend,
    )
    tr3 = {}
    got3 = h3.interactive("konsole", trace=tr3)
    assert (
        tr3["settle_walks"] == atspi.SETTLE_WALKS
        and len(waits2) == atspi.SETTLE_WALKS
        and sorted(n.name for n in got3) == ["a", "b"]
        and tr3["prune"]["unplaced"] == 2
    ), (
        "a count that never quiets is capped at SETTLE_WALKS polls, and "
        "the pool still returns every element"
    )
    assert (
        tr3["prune"]["out_of_view"] == 0
        and tr3["prune"]["rects_unjudged"] == tr3["prune"]["unplaced"]
    ), "no placeholder was double-counted by the re-walks"


def test_the_walk_reproduces_the_recorded_offview_classification_of_every_fixture_box():
    """against the recorded VM runs: for every
    tests/fixtures/offview-*.jsonl (header line {"box":...}, then the
    interactive-pool rows the offview measurement (history,
    tests/bench/results/offview-*) classified against that
    box), the walk must reproduce the recorded classification exactly:
    inside/partial/null rows pooled, outside rows culled and counted,
    and the Firefox fixtures keep their measured totals recomputed under
    the 54 (-1,-1,-1,-1) placeholder rows are kept, not culled."""
    paths = sorted(Path(__file__).resolve().parent.glob("fixtures/offview-*.jsonl"))
    if not paths:
        print("NOTE: tests/fixtures/offview-*.jsonl absent - recorded-fixture checks not run")
        return
    for path in paths:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        header = json.loads(lines[0])
        box = tuple(header["box"])
        rows = [json.loads(ln) for ln in lines[1:]]
        app_name = rows[0].get("app") or "firefox"
        leaves = [
            Node(
                name=r.get("name", ""),
                role=r["role"],
                actions=("click",),
                rect=tuple(r["rect"]) if r.get("rect") is not None else None,
                states=("enabled", "showing", "visible"),
            )
            for r in rows
        ]
        #: a NEGATIVE extent is the
        # layout placeholder, not a place — those rows stay pooled
        # (chipless) instead of being culled. In these fixtures every
        # placeholder row is a parked popup menu/menu item holding the
        # count steady, so the settle loop confirms one stable poll and
        # stops: the recorded 26/444 becomes 80 kept / 390 culled.
        sentinel = sum(1 for r in rows if r.get("rect") and (r["rect"][2] < 0 or r["rect"][3] < 0))
        tree = app(
            Node(
                "F",
                "frame",
                states=("active", "showing", "visible"),
                rect=box,
                children=[Node("", "filler", rect=box, children=leaves)],
            ),
            name=app_name,
        )
        h, _ = hub_for(tree)
        tr = {}
        pool = h.interactive(app_name, trace=tr)
        want_pool = sum(1 for r in rows if r.get("class") in ("inside", "partial", "null"))
        want_out = sum(1 for r in rows if r.get("class") == "outside")
        assert len(pool) == want_pool + sentinel, (
            f"{path.name}: pooled == the inside/partial/null rows plus "
            f"the kept placeholder rows ({want_pool + sentinel})"
        )
        assert tr["prune"]["out_of_view"] == want_out - sentinel, (
            f"{path.name}: out_of_view == the outside rows minus the "
            f"placeholders ({want_out - sentinel})"
        )
        assert (
            tr["prune"]["rects_unjudged"]
            == sum(1 for r in rows if r.get("class") == "null") + sentinel
            and tr["prune"]["boxes_unjudged"] == 0
        ), f"{path.name}: nothing unjudged that the bench judged"
        assert tr["prune"]["unplaced"] == sentinel and tr.get("settle_walks") == (
            1 if sentinel else None
        ), (
            f"{path.name}: the placeholder rows are counted unplaced and "
            "confirmed by ONE stable settle poll"
        )
        if "firefox" in path.name.lower():
            # The measured Firefox totals (tests/bench/results/offview-2026-11-29)
            # recomputed under: of 26 kept / 444 culled, 54 culled
            # rows answer the (-1,-1,-1,-1) placeholder and are now kept.
            assert want_pool + sentinel == 80 and want_out - sentinel == 390 and sentinel == 54, (
                f"{path.name}: the measured Firefox totals 80 kept / 390 culled / 54 unplaced"
            )


def test_a_walk_that_reads_empty_states_for_a_floor_of_nodes_accuses_the_client_library_once():
    """deliverable 3: a client-library accessor drift returns empty for
    EVERY node, which is indistinguishable from a toolkit that publishes
    nothing — and it degrades every state rule to walk-all in total silence
    (557/557 empty reads for a month, tests/bench/ATSPI-STATES.md). So a walk that
    read states for a floor of nodes and got nothing says so, once."""

    def wide(n: int):
        return app(
            Node(
                "W", "frame", children=[Node(f"b{i}", "push button", ("Press",)) for i in range(n)]
            )
        )

    line = "every state read came back empty"
    saved = atspi._selftest_logged
    try:
        atspi._selftest_logged = False
        h, _ = hub_for(wide(25))  # no state set anywhere
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            first = len(h.interactive("konsole", trace={}))
        assert first == 25 and err.getvalue().count(line) == 1, (
            "a walk that read states for 25 nodes and got empty every time says so"
        )
        with contextlib.redirect_stderr(err):
            h.interactive("konsole", trace={})
        assert err.getvalue().count(line) == 1, "once per process, not once per walk"

        atspi._selftest_logged = False
        quiet = wide(25)
        quiet.children[0].children[0].states = frozenset({"showing"})
        h2, _ = hub_for(quiet)
        err2 = io.StringIO()
        with contextlib.redirect_stderr(err2):
            h2.interactive("konsole", trace={})
        assert err2.getvalue().count(line) == 0, (
            "one non-empty read in the whole walk and the accusation is withdrawn"
        )

        atspi._selftest_logged = False
        h3, _ = hub_for(wide(3))  # below the floor
        err3 = io.StringIO()
        with contextlib.redirect_stderr(err3):
            h3.interactive("konsole", trace={})
        assert err3.getvalue().count(line) == 0, (
            "a small tree never reaches the floor and never accuses"
        )

        atspi._selftest_logged = False
        h4, _ = hub_for(wide(25), backend_cls=ThrowingStateBackend)
        err4 = io.StringIO()
        with contextlib.redirect_stderr(err4):
            h4.interactive("konsole", trace={})
        assert err4.getvalue().count(line) == 1, (
            "a backend whose every read RAISES is the case the self-test was written for"
        )
    finally:
        atspi._selftest_logged = saved


def test_the_component_rect_reads_the_extents_of_both_client_shapes_and_a_missing_component_answers_nothing():
    """The gate's second signal, pinned against the real accessor shapes:
    `queryComponent().getExtents(DESKTOP_COORDS)` for the pyatspi path,
    `get_component_iface().get_extents(CoordType.SCREEN)` returning a
    (bool, Rect) out-arg tuple for the gi path (atspi_host.py documents it)."""

    class Rect:
        def __init__(self, x, y, w, h):
            self.x, self.y, self.width, self.height = x, y, w, h

    seen = []

    class Comp:
        def getExtents(self, coord):  # noqa: N802 - the real gi Component member name
            seen.append(coord)
            # pyatspi hands the extents back as four values — that is the
            # shape measured at 86-98% rect-ok on the host
            # (tests/bench/ATSPI-STATES.md), and the shape the fake must speak.
            return (7, 8, 900, 600)

    class WithComp:
        def queryComponent(self):  # noqa: N802 - the real pyatspi/gi member name
            return Comp()

    class Vanished:  # live tree: no component interface
        def queryComponent(self):  # noqa: N802 - the real pyatspi/gi member name
            raise NotImplementedError("no component interface")

    class Dead:  # the app died mid-walk
        def queryComponent(self):  # noqa: N802 - the real pyatspi/gi member name
            raise RuntimeError("D-Bus timeout")

    mod = types.ModuleType("pyatspi")
    mod.DESKTOP_COORDS = "desktop"
    saved = sys.modules.get("pyatspi")
    sys.modules["pyatspi"] = mod
    try:
        be = atspi.PyAtspiBackend()
        assert be.rect(WithComp()) == (7, 8, 900, 600) and seen == [mod.DESKTOP_COORDS], (
            "PyAtspiBackend.rect reads the extents as (x, y, w, h)"
        )
        assert be.has_real_component_rect(WithComp()), (
            "has_real_component_rect is the same read, judged"
        )
        assert be.rect(Vanished()) is None and be.has_real_component_rect(Vanished()) is None, (
            "no component interface is NO answer, not a hidden node"
        )
        assert be.rect(Dead()) is None, "a dead app is no answer either"
    finally:
        if saved is None:
            del sys.modules["pyatspi"]
        else:
            sys.modules["pyatspi"] = saved

    class GiComp:
        def get_extents(self, coord):
            seen.append(coord)
            return (True, Rect(3, 4, 5, 6))  # GI out-args: one tuple

    class GiNode:
        def get_component_iface(self):
            return GiComp()

    class NoIface:
        def get_component_iface(self):
            return None

    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    repo = types.ModuleType("gi.repository")
    ns = types.ModuleType("gi.repository.Atspi")
    ns.CoordType = types.SimpleNamespace(SCREEN="screen")
    ns.init = lambda: None
    repo.Atspi = ns
    saved = {k: sys.modules.get(k) for k in ("gi", "gi.repository", "gi.repository.Atspi")}
    sys.modules.update({"gi": gi, "gi.repository": repo, "gi.repository.Atspi": ns})
    try:
        gb = atspi.GiBackend()
        assert gb.rect(GiNode()) == (3, 4, 5, 6) and seen[-1] == ns.CoordType.SCREEN, (
            "GiBackend.rect unwraps the out-arg tuple"
        )
        assert gb.has_real_component_rect(GiNode()) is True, (
            "and has_real_component_rect keeps judging on it"
        )
        assert gb.rect(NoIface()) is None and gb.has_real_component_rect(NoIface()) is None, (
            "a null Component interface is no signal"
        )
    finally:
        for k, v in saved.items():
            if v is None:
                del sys.modules[k]
            else:
                sys.modules[k] = v


def test_the_selection_reads_count_the_page_tab_position_not_the_raw_child_and_clear_before_selecting_on_both_client_shapes():
    """`selected_child_index`, pinned against the REAL Selection surface
    (lying-fake lesson): `querySelection` answering
    `nSelectedChildren` and `getSelectedChild(i)` with the selected CHILD
    NODE for the pyatspi path, `get_selection_iface()` /
    `get_n_selected_children()` / `get_selected_child(0)` for the gi path —
    and the position counted among the ROLE-FILTERED "page tab" children,
    never the raw ones. Every unclear answer is None, so the tab gate's
    axis stays off rather than guessing."""
    t0 = types.SimpleNamespace(getRoleName=lambda: "page tab")
    t1 = types.SimpleNamespace(getRoleName=lambda: "page tab")

    class Sel:
        def __init__(self, kids):
            self.nSelectedChildren = len(kids)
            self._kids = kids

        def getSelectedChild(self, i):  # noqa: N802 - the real pyatspi Selection member name
            return self._kids[i]

    def pstrip(sel):
        """A pyatspi-shaped strip: tab, button, tab, button — a selected
        tab must read as position 1, not raw child index 3."""

        def plain():
            return types.SimpleNamespace(getRoleName=lambda: "push button")

        kids = [t0, plain(), t1, plain()]

        def child(i):
            return kids[i]

        return types.SimpleNamespace(
            querySelection=lambda: sel, childCount=4, getChildAtIndex=child
        )

    mod = types.ModuleType("pyatspi")
    saved = sys.modules.get("pyatspi")
    sys.modules["pyatspi"] = mod
    try:
        be = atspi.PyAtspiBackend()
        assert be.selected_child_index(pstrip(Sel([t1]))) == 1, (
            "PyAtspiBackend reads the Selection surface and counts POSITION among the page tabs"
        )
        assert (
            be.selected_child_index(pstrip(Sel([]))) is None
            and be.selected_child_index(pstrip(Sel([t0, t1]))) is None
        ), "0 or 2 selected children is no answer"
        assert be.selected_child_index(pstrip(Sel(["scroll-left"]))) is None, (
            "a selected child that is not a page tab is no answer"
        )

        def no_iface():
            raise NotImplementedError("no selection interface")

        assert be.selected_child_index(types.SimpleNamespace(querySelection=no_iface)) is None, (
            "no Selection interface is no answer, not index 0"
        )

        def dying():
            raise RuntimeError("D-Bus timeout")

        assert be.selected_child_index(types.SimpleNamespace(querySelection=dying)) is None, (
            "a raising read is no answer either"
        )

        # --- through the fakepkg pyatspi stand-in: the REAL
        # member names (nSelectedChildren, clearSelection, selectChild,
        # get_parent) reached through PyAtspiBackend itself. Loaded from
        # its file because this leg's outer fixture parks a state-constant
        # stub under the name "pyatspi" in sys.modules.
        import importlib.util

        fakepy = Path(__file__).resolve().parents[0] / "fakepkg" / "pyatspi.py"
        spec = importlib.util.spec_from_file_location("_fake_pyatspi", fakepy)
        fp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fp)
        pbe = atspi.PyAtspiBackend(fp)
        assert pbe.selection_state(fp.FILE_VIEW) == 0, (
            "selection_state counts nSelectedChildren through the fake pyatspi Selection interface"
        )
        fp.FILE_VIEW.selected.append(fp.ROW_PHOTO)
        fp.FILE_VIEW.selected.append(fp.ROW_NOTES)
        assert pbe.selection_state(fp.FILE_VIEW) == 2, (
            "two selected reads two (0 and several are honest answers)"
        )
        fp.FILE_VIEW.selected.clear()
        fp.FILE_VIEW.selected.append(fp.ROW_PHOTO)
        idx = pbe.select_via_parent(fp.ROW_NOTES)
        assert (
            idx == 1
            and fp.FILE_VIEW.selected == [fp.ROW_NOTES]
            and fp.SELECT_LOG == [("notes.txt", 1)]
        ), (
            "clearSelection precedes selectChild on the real member "
            "names: the standing selection is replaced, not added to"
        )
        assert pbe.selection_state(fp.FILE_VIEW) == 1, (
            "the readback after that clear-then-select is exactly 1"
        )
        assert pbe.selection_state(fp.BAR) is None, (
            "no Selection interface (querySelection raises) is None"
        )
        assert pbe.selection_state(types.SimpleNamespace(querySelection=dying)) is None, (
            "a raising count is None, never a guess"
        )

        landed = []

        class SelRaiseClear:
            nSelectedChildren = 0  # noqa: N815 - the real pyatspi Selection attribute name

            def clearSelection(self):  # noqa: N802 - the real pyatspi Selection member name
                raise RuntimeError("D-Bus timeout")

            def selectChild(self, i):  # noqa: N802 - the real pyatspi Selection member name
                landed.append(i)
                return True

        rsel = SelRaiseClear()
        rrow = types.SimpleNamespace(
            getParent=lambda: types.SimpleNamespace(
                querySelection=lambda: rsel, childCount=1, getChildAtIndex=lambda i: rrow
            )
        )
        assert pbe.select_via_parent(rrow) == 0 and landed == [0], (
            "a raise in clearSelection does not abort the select — it only means 'could not clear'"
        )
    finally:
        if saved is None:
            del sys.modules["pyatspi"]
        else:
            sys.modules["pyatspi"] = saved

    class GiSel:
        def __init__(self, kids):
            self._kids = kids

        def get_n_selected_children(self):
            return len(self._kids)

        def get_selected_child(self, i):
            return self._kids[i]

    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    repo = types.ModuleType("gi.repository")
    ns = types.ModuleType("gi.repository.Atspi")
    ns.init = lambda: None
    repo.Atspi = ns
    saved = {k: sys.modules.get(k) for k in ("gi", "gi.repository", "gi.repository.Atspi")}
    sys.modules.update({"gi": gi, "gi.repository": repo, "gi.repository.Atspi": ns})
    try:
        gb = atspi.GiBackend()
        tab0 = types.SimpleNamespace(get_role_name=lambda: "page tab")
        scroll = types.SimpleNamespace(get_role_name=lambda: "push button")
        tab1 = types.SimpleNamespace(get_role_name=lambda: "page tab")
        kids = [tab0, scroll, tab1]
        node = types.SimpleNamespace(
            get_selection_iface=lambda: GiSel([tab1]),
            get_child_count=lambda: len(kids),
            get_child_at_index=lambda i: kids[i],
        )
        assert gb.selected_child_index(node) == 1, (
            "GiBackend reads the gi Selection surface and counts "
            "position among the page tabs, not raw children"
        )

        class Dying:
            def get_n_selected_children(self):
                raise RuntimeError("D-Bus timeout")

        assert (
            gb.selected_child_index(types.SimpleNamespace(get_selection_iface=lambda: Dying()))
            is None
        ), "a raising gi read is no answer"
        assert (
            gb.selected_child_index(types.SimpleNamespace(get_selection_iface=lambda: None)) is None
        ), "a null Selection interface is no signal"

        # --- on the gi side: count readback + clear-then-select
        # (gi member `clear_selection`, camel-first lookup like the select).
        assert (
            gb.selection_state(
                types.SimpleNamespace(get_selection_iface=lambda: GiSel([tab0, tab1]))
            )
            == 2
        ), "GiBackend.selection_state counts the gi surface"
        assert (
            gb.selection_state(None) is None
            and gb.selection_state(types.SimpleNamespace(get_selection_iface=lambda: None)) is None
            and gb.selection_state(types.SimpleNamespace(get_selection_iface=lambda: Dying()))
            is None
        ), "gi selection_state: None node, null iface or raising read are all None — never a guess"
        ops = []
        grow = types.SimpleNamespace(
            get_parent=lambda: types.SimpleNamespace(
                get_selection_iface=lambda: types.SimpleNamespace(
                    clear_selection=lambda: ops.append("clear"),
                    select_child=lambda i: ops.append(f"select:{i}"),
                ),
                get_child_count=lambda: 1,
                get_child_at_index=lambda i: grow,
            )
        )
        assert gb.select_via_parent(grow) == 0 and ops == ["clear", "select:0"], (
            "GiBackend clears before selecting (gi clear_selection)"
        )

        def raise_clear():
            raise RuntimeError("D-Bus timeout")

        grow2 = types.SimpleNamespace(
            get_parent=lambda: types.SimpleNamespace(
                get_selection_iface=lambda: types.SimpleNamespace(
                    clear_selection=raise_clear, select_child=lambda i: ops.append(f"select2:{i}")
                ),
                get_child_count=lambda: 1,
                get_child_at_index=lambda i: grow2,
            )
        )
        assert gb.select_via_parent(grow2) == 0 and ops[-1] == "select2:0", (
            "a raising gi clear does not abort the select"
        )
    finally:
        for k, v in saved.items():
            if v is None:
                del sys.modules[k]
            else:
                sys.modules[k] = v


def test_a_walk_with_no_match_lists_the_bus_inventory_and_startup_names_the_resolved_bus_address():
    """: an empty candidate list must not hide WHETHER
    the app was on the bus at all — the trace answers absent-vs-unmatched,
    and startup names the bus it resolved."""
    h, _ = hub_for(
        app(_win("Page"), name="Firefox"), app(name="kate"), app(_win("W"), name="org.kde.dolphin")
    )
    tr = {}
    h.interactive("transmission", trace=tr)
    assert tr["candidates"] == [] and {(b["name"], b["children"]) for b in tr["bus_apps"]} == {
        ("Firefox", 1),
        ("kate", 0),
        ("org.kde.dolphin", 1),
    }, "no match -> the capture names every app on the bus, ghosts too"
    h, _ = hub_for(app(_win("Only"), name="konsole"))
    tr = {}
    h.interactive("konsole", trace=tr)
    assert "bus_apps" not in tr and "bus_apps_total" not in tr, "a matched walk records no bus_apps"
    h, _ = hub_for(*[app(name=f"app{i}") for i in range(45)])
    tr = {}
    h.interactive("nothing-here", trace=tr)
    assert len(tr["bus_apps"]) == atspi._BUS_APPS_CAP and tr["bus_apps_total"] == 45, (
        "the inventory is capped and says how big the bus really was"
    )
    # Startup address line: same runner seam as the IsEnabled write.
    calls, logs = [], []

    def runner(argv, timeout=None, capture_output=None):
        calls.append(argv)
        return types.SimpleNamespace(
            returncode=0, stderr=b"", stdout=b's 24 "unix:path=/run/user/1000/at-spi/bus_0"\n'
        )

    real, atspi._log = atspi._log, logs.append
    try:
        atspi.enable_accessibility(runner)
    finally:
        atspi._log = real
    assert (
        len(calls) == 2
        and calls[0][:2] == ["busctl", "--user"]
        and calls[1][6] == "GetAddress"
        and any("accessibility bus address" in m and "/at-spi/bus_0" in m for m in logs)
    ), "startup writes IsEnabled and then names the bus it resolved"


# --- 8. the state producer: one recalc pipeline, versioned snapshots ---------


class HeldWalks:
    """Wraps a hub's walk so a check can put a change in the middle of one:
    walks are counted, the number in flight is tracked, and every walk waits
    on `release` before it asks the real hub."""

    def __init__(self, hub):
        self.walks = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self._real = hub.interactive
        hub.interactive = self._hold

    def _hold(self, app_name, **walk_kwargs):
        self.walks += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        self.started.set()
        self.release.wait(5.0)
        self.in_flight -= 1
        return self._real(app_name, **walk_kwargs)


class DeadSignals:
    """A change source that never fires: these checks drive `note_change`
    themselves, and none of them may open a bus connection."""

    def __init__(self):
        self.started = 0
        self.stopped = 0

    def start(self) -> None:
        self.started += 1

    def stop(self) -> None:
        self.stopped += 1


def konsole_window() -> Node:
    """One focused window with one actionable element: the tree the producer
    walks for the app name the delivery path asks about."""
    return app(
        Node(
            "Only window",
            "frame",
            children=[Node("New Tab", "push button", ("Press",), rect=(10, 10, 80, 24))],
            states=("active",),
        ),
        name="konsole",
    )


def state_hub(**hub_kwargs):
    """A state producer over the fake tree: the change lane is the check's
    (`note_change`) and every walk is the check's to hold."""
    hub_kwargs.setdefault("focus_reader", lambda: ("konsole", "Only window"))
    hub_kwargs.setdefault("debounce_s", 0.0)
    hub, _be = hub_for(konsole_window(), **hub_kwargs)
    return hub, HeldWalks(hub)


def wait_for(condition, timeout: float = 3.0) -> bool:
    """Poll until the condition holds: walks run on the producer's lane, so a
    check waits on the fact it cares about instead of on a fixed sleep."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def wait_for_valid(hub) -> atspi.AtspiSnapshot:
    """Poll until the capture turns VALID and hand back that snapshot: the
    lane is the capture's only writer, so a check waits on the edge it
    cares about, never on a sleep."""
    assert wait_for(lambda: isinstance(hub.capture_state.value, atspi.AtspiValid)), (
        "the capture turns VALID"
    )
    state = hub.capture_state.value
    assert isinstance(state, atspi.AtspiValid)
    return state.snapshot


def test_a_change_burst_buys_one_walk_and_a_change_arriving_mid_walk_buys_exactly_one_more():
    """The recalc budget: one walk in flight, and the changes that arrive
    while it runs coalesce into exactly one trailing walk — never a queue.
    The capture answers PENDING while the newest change has no walk behind
    it, and VALID only once a walk ended with nothing unhandled."""
    hub, walks = state_hub()
    signals = DeadSignals()
    hub.start(signals=signals, liveness=False)
    assert signals.started == 1 and isinstance(hub.capture_state.value, atspi.AtspiPending), (
        "starting the producer attaches the change lane: PENDING, nothing walked yet"
    )
    hub.note_change()
    assert walks.started.wait(2.0), "a change buys a walk"
    assert isinstance(hub.capture_state.value, atspi.AtspiPending), (
        "while that walk runs, the capture says PENDING"
    )
    for _ in range(4):
        hub.note_change()
    assert walks.walks == 1 and walks.max_in_flight == 1, (
        "the burst behind a walk coalesces, and no second walk runs beside it"
    )
    walks.release.set()
    valid = wait_for_valid(hub)
    time.sleep(0.15)
    assert walks.walks == 2 and walks.max_in_flight == 1, (
        "five changes, two walks, never more than one in flight"
    )
    assert [node.name for node in valid.nodes] == ["New Tab"], (
        "and the VALID snapshot is the folded tree"
    )
    hub.stop()


def test_reads_are_pure_consumption_and_never_ask_the_producer_for_a_walk():
    """The read side of the contract, for every ATSPI leg: a consumer takes
    `capture_state.value` and nothing else. A read never publishes, never
    queues a request, and spends no walk — the PENDING/VALID cycle belongs
    to the change lane alone."""
    hub, walks = state_hub()
    walks.release.set()
    hub.start(signals=DeadSignals(), liveness=False)
    hub.note_change()
    first = wait_for_valid(hub)
    assert walks.walks == 1 and [node.name for node in first.nodes] == ["New Tab"], (
        "one change lands one VALID snapshot"
    )
    for _ in range(5):
        state = hub.capture_state.value
        assert isinstance(state, atspi.AtspiValid), "pure reads see what IS"
    time.sleep(0.15)
    assert walks.walks == 1, (
        "five reads spent zero walks: reads publish nothing, and the bus "
        "stayed silent, so the published tree stands"
    )
    hub.stop()


def test_a_change_that_lands_during_a_walk_holds_the_capture_pending_until_the_fold_lands():
    """The ruling's hard case: the change signal lands AFTER the clamp took
    the in-flight slot. The running walk cannot cover it, so the step's
    capture edge says PENDING, and only the trailing walk — bought by the
    change itself, exactly one, never a queue — may publish VALID, with the
    late subtree inside its tree."""
    frame = Node(
        "Only window",
        "frame",
        states=("active",),
        children=[Node("New Tab", "push button", ("Press",), rect=(10, 10, 80, 24))],
    )
    hub, _be = hub_for(
        app(frame, name="konsole"),
        focus_reader=lambda: ("konsole", "Only window"),
        debounce_s=0.0,
    )
    walks = HeldWalks(hub)
    hub.start(signals=DeadSignals(), liveness=False)
    hub.note_change()
    assert walks.started.wait(2.0), "the first change put a walk in flight"
    assert isinstance(hub.capture_state.value, atspi.AtspiPending), "and the capture is PENDING"
    late = Node("Notes field", "entry", ("Set Focus",), rect=(20, 50, 50, 24))
    late.parent = frame
    frame.children.append(late)  # Gecko adds the subtree DURING that walk
    walks.started.clear()
    hub.note_change()
    assert walks.walks == 1, "the mid-walk change buys no second walk beside the held one"
    walks.release.set()
    assert walks.started.wait(2.0), "exactly one trailing walk follows the held one"
    valid = wait_for_valid(hub)
    assert [node.name for node in valid.nodes] == ["New Tab", "Notes field"], (
        "the fold that covers the change publishes VALID, late subtree in it"
    )
    assert walks.walks == 2 and walks.max_in_flight == 1, (
        "two walks total, never two beside each other"
    )
    hub.stop()


def test_each_change_signal_family_turns_the_capture_pending():
    """Each of the four a11y signal families is one change edge: focus,
    selected, expanded and children-changed all reach the producer through
    the listener's sink, and each one moves the capture to PENDING before
    its walk lands VALID again."""
    hub, walks = state_hub()
    hub.start(signals=DeadSignals(), liveness=False)
    walks.release.set()
    hub.note_change()
    wait_for_valid(hub)
    listener = atspi.A11yChangeSignals(lambda _event: hub.note_change())
    object_events = "org.a11y.atspi.Event.Object"

    def signal(member, body, interface=object_events):
        return types.SimpleNamespace(
            message_type=MessageType.SIGNAL, interface=interface, member=member, body=list(body)
        )

    families = [
        ("Focus", [None], "org.a11y.atspi.Event.Focus"),
        ("StateChanged", ["object", "selected", True, None], object_events),
        ("StateChanged", ["object", "expanded", True, None], object_events),
        ("ChildrenChanged", [0, 1], object_events),
    ]
    for member, body, interface in families:
        walks.release.clear()  # hold this family's walk: PENDING must stick
        listener._on_message(signal(member, body, interface))
        assert wait_for(lambda: isinstance(hub.capture_state.value, atspi.AtspiPending)), (
            f"the {member} signal turns the capture PENDING"
        )
        walks.release.set()
        wait_for_valid(hub)
    hub.stop()


def test_a_read_during_a_walk_answers_pending_at_once_and_spends_no_walk():
    """No waiting door any more: while a walk is in flight the pure read
    answers PENDING immediately — the command it belongs to is cancelled,
    not parked — and only the change's own walks move the capture."""
    hub, walks = state_hub()
    hub.start(signals=DeadSignals(), liveness=False)
    walks.release.set()
    hub.note_change()
    wait_for_valid(hub)
    walks.release.clear()
    walks.started.clear()
    hub.note_change()
    assert walks.started.wait(2.0), "the change started its walk"
    started_at = time.monotonic()
    assert isinstance(hub.capture_state.value, atspi.AtspiPending), (
        "the read answers at once: PENDING is what a held walk leaves"
    )
    assert time.monotonic() - started_at < 0.05, "the read waits for nothing"
    assert walks.walks == 2, "the read spent no walk of its own"
    walks.release.set()
    wait_for_valid(hub)
    assert walks.walks == 2, "and it stays at two after the VALID lands"
    hub.stop()


def test_liveness_is_the_producers_schedule_and_health_names_a_lane_that_cannot_answer():
    """The IsEnabled write and the probe walk belong to the producer's schedule,
    not to a call path, and an empty tree surfaces on the health stream instead
    of as a per-command verdict."""
    writes: list[list[str]] = []

    def busctl(argv, **kwargs):
        writes.append(list(argv))
        return types.SimpleNamespace(
            returncode=0,
            stderr=b"",
            stdout=b's 30 "unix:path=/run/user/1000/at-spi/bus_0"\n',
        )

    idle, idle_walks = state_hub(runner=busctl)
    idle_walks.release.set()
    idle.start(signals=DeadSignals(), liveness=False)
    idle.note_change()
    assert wait_for(lambda: idle_walks.walks >= 1), "the change walked on the lane"
    assert writes == [], "a producer whose schedule is off does no liveness work"
    idle.stop()

    reports: list[atspi.AtspiHealth] = []
    hub, walks = state_hub(runner=busctl)
    walks.release.set()
    hub.health.subscribe(on_next=reports.append)
    hub.start(signals=DeadSignals())
    assert any(argv[:2] == ["busctl", "--user"] for argv in writes), (
        "starting the producer writes IsEnabled on its own schedule"
    )
    assert reports[0].state == atspi.HEALTH_DEAD and reports[0].reason, (
        "before the first walk the lane says it has not walked instead of being silent"
    )
    assert wait_for(lambda: walks.walks >= 1), "an unwalked lane probes itself once"
    assert wait_for(lambda: reports[-1].state == atspi.HEALTH_ALIVE), (
        "a lane that walked a tree with elements in it reports alive"
    )

    empty_reports: list[atspi.AtspiHealth] = []
    empty, _empty_backend = hub_for(
        app(Node("Only window", "frame", states=("active",)), name="konsole"),
        focus_reader=lambda: ("konsole", "Only window"),
        debounce_s=0.0,
    )
    empty_walks = HeldWalks(empty)
    empty_walks.release.set()
    empty.health.subscribe(on_next=empty_reports.append)
    empty.start(signals=DeadSignals())
    assert wait_for(
        lambda: (
            empty_reports
            and empty_reports[-1].state == atspi.HEALTH_DEGRADED
            and "answered empty" in empty_reports[-1].reason
        )
    ), "the zero-nodes tree is a health report, not a mystery"
    empty.stop()


def test_the_change_listener_registers_the_tree_events_and_ignores_the_state_firehose():
    """Which signals count as a change: the registered event names and the
    children/focus members, in both bridges' body shapes — and nothing else,
    because an unfiltered state stream never stops."""
    seen: list[str] = []
    listener = atspi.A11yChangeSignals(seen.append)
    object_events = "org.a11y.atspi.Event.Object"

    def signal(member, body, interface=object_events):
        return types.SimpleNamespace(
            message_type=MessageType.SIGNAL, interface=interface, member=member, body=list(body)
        )

    listener._on_message(signal("StateChanged", ["focused", True, 0, None]))  # Qt shape
    listener._on_message(signal("StateChanged", ["object", "focused", True, None]))  # atk shape
    listener._on_message(signal("StateChanged", ["object", "selected", True, None]))
    listener._on_message(signal("StateChanged", ["object", "expanded", True, None]))
    listener._on_message(signal("ChildrenChanged", [0, 1]))
    listener._on_message(signal("Focus", [None], interface="org.a11y.atspi.Event.Focus"))
    listener._on_message(signal("StateChanged", ["object", "hovered", True, None]))
    listener._on_message(signal("PropertyChange", ["object", "name"]))
    listener._on_message(
        types.SimpleNamespace(message_type=None, interface=object_events, member="Focus", body=[])
    )
    assert seen == [
        "object:state-changed:focused",
        "object:state-changed:focused",
        "object:state-changed:selected",
        "object:state-changed:expanded",
        "childrenchanged",
        "focus",
    ], "the accepted set is the registered set, in both bridge shapes"
    assert listener.events_seen == len(seen), "and the counter counts exactly those"
    assert "object:state-changed" not in atspi.A11Y_CHANGE_EVENTS, (
        "the unfiltered state event is never registered"
    )


def test_the_delivery_path_holds_no_walk_trigger_and_no_liveness_call():
    """One recalc pipeline, by construction: the executor reads the capture
    enum and never a walk, never the deleted read, and startup reaches for
    neither the IsEnabled write nor the wake poke — the producer's schedule
    owns them."""
    executors_source = (
        Path(__file__).resolve().parents[1] / "src/linux_voice_access/executors.py"
    ).read_text(encoding="utf-8")
    daemon_source = (
        Path(__file__).resolve().parents[1] / "src/linux_voice_access/daemon.py"
    ).read_text(encoding="utf-8")
    assert ".interactive(" not in executors_source and ".snapshot(" not in executors_source, (
        "no executor walks the tree and no caller of the deleted read survives"
    )
    assert "capture_state.value" in executors_source, (
        "every ATSPI leg looks at the tree through the enum read and nothing else"
    )
    assert "ensure_enabled" not in daemon_source and "_wake_chromium_frames" not in daemon_source, (
        "the daemon starts no liveness of its own"
    )
