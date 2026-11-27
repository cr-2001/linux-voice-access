#!/usr/bin/env python
"""tests/test_atspi.py — VS-24 named activation, headless proof.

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
     preference, dangerous actions skipped), the destructive blocklist,
     focus, the IsEnabled write, and the [atspi] config validation;
  4. executors: what each of the three sub-commands reports — one match
     fires, anything else raises so deliver stays loud-and-consumed;
  5. deliver: a prefix hit consumes the utterance (never a paste), a miss
     still dictates, and a static phrase outranks a verb prefix;
  6. import purity with DISPLAY unset (no gi, no pyatspi, no bus).
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.daemon as daemon
import voicectl.executors as executors
from voicectl import atspi
from voicectl.grammar import Command, CommandMap, load_map

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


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

    def __init__(self, name: str = "", role: str = "filler",
                 actions: tuple[str, ...] = (), children: list["Node"] = (),
                 grow_on_poke: list["Node"] | None = None,
                 focusable: bool = True, raise_on_fire: bool = False,
                 states: tuple[str, ...] = ()):
        self.name = name
        self.role = role
        self.actions = list(actions)
        self.children = list(children)
        self.grow_on_poke = grow_on_poke or []
        self.focusable = focusable
        self.raise_on_fire = raise_on_fire
        self.states = frozenset(states)
        self.fired: list[int] = []
        self.pokes = 0
        self.focus_calls = 0

    def grab_focus(self) -> bool:
        self.focus_calls += 1
        return self.focusable


class FakeBackend:
    """The duck-typed backend pair's method set over a dict tree (see
    bench/probe_atspi.py:63/:160 — a hub cannot tell the two apart)."""

    id = "fake"

    def __init__(self, apps: list[Node]):
        self.apps = apps
        self.root = Node(role="desktop", children=list(apps))
        self.fired: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def desktop(self):
        return self.root

    def name(self, n) -> str:
        return n.name or ""

    def role(self, n) -> str:
        return n.role

    def child_count(self, n) -> int:
        return len(n.children)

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

    def rect_ok(self, n):
        return True

    def attributes(self, n):
        n.pokes += 1
        if n.grow_on_poke:                      # Chromium: the tree appears
            n.children.extend(n.grow_on_poke)
            n.grow_on_poke = []
        return ["toolkit:fake"]

    def grab_focus(self, n) -> bool:
        return bool(n.grab_focus())

    def states(self, n):
        return sorted(n.states)


class NoStateBackend(FakeBackend):
    """A client that exposes no state set at all — the fallback path: the
    hub must walk every same-named window and let resolve() report the
    duplicates instead of picking one."""

    states = None


class ThrowingStateBackend(FakeBackend):
    """A state query that raises mid-walk must degrade the same way."""

    def states(self, n):
        raise RuntimeError("D-Bus timeout")


def app(*names_nodes, name: str = "konsole") -> Node:
    """An application node named `name` with the given children."""
    return Node(name=name, role="application", children=list(names_nodes))


def hub_for(*apps: Node, sleeper=None, cap: int = atspi.WALK_CAP,
            budget_s: float = 10.0, config_path: Path | None = None,
            runner=None, backend_cls=FakeBackend
            ) -> tuple[atspi.AtspiHub, FakeBackend]:
    be = backend_cls(list(apps))
    hub = atspi.AtspiHub(be, sleeper=sleeper or (lambda s: None), cap=cap,
                         budget_s=budget_s, config_path=config_path,
                         runner=runner or (lambda *a, **k: None))
    return hub, be


def t_focused_window():
    """One program is several application nodes on the bus (one per window),
    so the state set — not the walk order — has to decide which window a
    name belongs to. When no toolkit says, the merged walk reports duplicates
    instead of guessing."""
    def win(title, states=(), label="New Tab"):
        return Node(title, "frame", children=[Node(label, "push button",
                                                   ("Press",))],
                    states=states)

    bg = app(win("Background window"), name="konsole")
    act = app(win("Active window", ("active",)), name="konsole")
    h, _ = hub_for(bg, act)                       # background first on the bus
    nodes = h.interactive("konsole")
    check("the active window's tree is the one walked",
          len(nodes) == 1 and "frame:Active window" in nodes[0].path)
    h, _ = hub_for(act, bg)                       # and in the other bus order
    nodes = h.interactive("konsole")
    check("bus order cannot outvote the active state",
          len(nodes) == 1 and "frame:Active window" in nodes[0].path)
    h, _ = hub_for(app(win("Only window"), name="konsole"))
    check("the window title lands in the path, so a report says WHERE",
          h.interactive("konsole")[0].path
          == "application/frame:Only window/push button")
    h, _ = hub_for(app(win("Background window"), win("Active window",
                                                     ("focused",)),
                       name="konsole"))
    check("inside one app node the focused window is walked first",
          "frame:Active window" in h.interactive("konsole")[0].path)
    h, _ = hub_for(app(win("A"), win("B"), name="konsole"))   # no states
    check("no state anywhere -> both windows walked (never a guess)",
          len(h.interactive("konsole")) == 2)
    h, _ = hub_for(bg, act, backend_cls=NoStateBackend)
    check("a client with no state accessor falls back the same way",
          len(h.interactive("konsole")) == 2)
    h, _ = hub_for(bg, act, backend_cls=ThrowingStateBackend)
    check("a state query that raises degrades to the merged walk",
          len(h.interactive("konsole")) == 2)
    quiet = app(Node("w", "frame", states=("showing", "visible"),
                     children=[Node("Tab", "push button", ("Press",))]),
                name="konsole")
    h, be = hub_for(quiet)
    check("showing/visible alone is not mistaken for active",
          atspi._rank(h.backend(), be.apps[0]) == 0
          and len(h.interactive("konsole")) == 1)


N = atspi.UINode


def ui(name, role="push button", actions=("Press",), path="tool bar"):
    return N(name=name, role=role, actions=actions, path=path, node=object())


# --- 1. grammar: args = true, match_prefixed -----------------------------------

VERB = Command(say="click", raw="click", action="atspi", target="click",
               args=True)
FOCUS = Command(say="focus on", raw="focus on", action="atspi",
                target="focus", args=True)
ENTER = Command(say="enter", raw="enter", action="keys", target="Return",
                aliases=("press enter",))
WHAT = Command(say="what can i click", raw="what can I click", action="atspi",
               target="list", aliases=("list clickable",))
STATIC_ON = Command(say="focus on", raw="focus on", action="keys",
                    target="Alt+grave")
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x",
                 commands=(VERB, FOCUS, ENTER, WHAT))


def t_match_prefixed():
    check("verb + argument captured, normalized",
          MAP.match_prefixed("Click the Save As… button")
          == (VERB, "the save as button"))
    check("'click save as' -> (click, 'save as')",
          MAP.match_prefixed("click save as") == (VERB, "save as"))
    check("bare verb answers with an empty argument",
          MAP.match_prefixed("click") == (VERB, ""))
    check("'clicky thing' matches no verb (word boundary)",
          MAP.match_prefixed("clicky thing") is None)
    check("a sentence that merely contains the verb matches nothing",
          MAP.match_prefixed("please click the ok button later") is None)
    check("multi-word verb captures its own argument",
          MAP.match_prefixed("focus on the url bar") == (FOCUS,
                                                         "the url bar"))
    check("'what can i click' stays an exact-match command",
          MAP.match("what can I click!") is WHAT
          and MAP.match("list clickable") is WHAT
          and MAP.match("what can you click") is None)
    check("non-verb entries never answer a prefix query",
          MAP.match_prefixed("enter the room") is None)
    check("the longest verb wins when two could match",
          CommandMap(path=Path("/t"), sha256="",
                     commands=(Command(say="focus", raw="focus",
                                       action="atspi", target="focus",
                                       args=True),
                               Command(say="focus on", raw="focus on",
                                       action="atspi", target="focus",
                                       args=True))
                     ).match_prefixed("focus on url bar")
          == (FOCUS, "url bar"))
    check("a static phrase's words give no verb (only args=true answers)",
          CommandMap(path=Path("/t"), sha256="", commands=(VERB, STATIC_ON)
                     ).match("focus on") is STATIC_ON
          and CommandMap(path=Path("/t"), sha256="", commands=(VERB, STATIC_ON)
                         ).match_prefixed("focus on url bar") is None)
    check("phrases() still lists a verb (the vocab check must see it)",
          "click" in MAP.phrases() and "what can i click" in MAP.phrases())
    check("match() still answers the exact verb phrase",
          MAP.match("click") is VERB)


# --- 2. resolve: the ladder ---------------------------------------------------

TREE = [
    ui("Save As…", "menu item", ("Press",), "menu bar/file"),
    ui("Save", "menu item", ("Press",), "menu bar/file"),
    ui("New Tab", "push button", ("Press",), "tool bar"),
    ui("URL Bar", "entry", (), "tool bar/navigator"),
    ui("OK", "push button", ("press", "Toggle"), "dialog/button box"),
    ui("OK", "push button", ("press",), "dialog/button box"),     # duplicate
    ui("Search and Address Bar", "entry", (), "tool bar/navigator"),
    ui("First Tab", "page tab", ("Press",), "notebook/tab list"),
    ui("Revert to Saved", "menu item", ("Press",), "menu bar/file"),
]


def r(names_or_nodes, query, aliases=None):
    nodes = names_or_nodes if isinstance(names_or_nodes, list) else TREE
    return [(n.name, n.role) for n
            in atspi.resolve(nodes, query,
                             atspi.BUILTIN_ALIASES if aliases is None
                             else aliases)]


def t_resolve_ladder():
    check("rung 1 exact name wins over every later rung",
          r(TREE, "Save") == [("Save", "menu item")])
    check("rung 2 exact after normalize (case)",
          r(TREE, "new TAB") == [("New Tab", "push button")])
    check("rung 3 name starts with the query (best first, all of them)",
          r(TREE, "sav") == [("Save As…", "menu item"),
                             ("Save", "menu item")])
    check("rung 4 every query word in the name, any order",
          r(TREE, "tab new") == [("New Tab", "push button")])
    check("rung 5 difflib slack at 0.8", r(TREE, "okk") == [("OK",
                                                             "push button")])
    check("no rung answers -> [] (never a guess)",
          r(TREE, "zzzz teleport") == [])
    check("identical name+role entries collapse to one candidate",
          r(TREE, "ok") == [("OK", "push button")])
    check("empty query is no query", r(TREE, "   ") == [])


def t_ellipsis():
    check("'save as' finds Save As… (ellipsis is punctuation)",
          r(TREE, "save as") == [("Save As…", "menu item")])
    check("a run-together 'saveas' is what the slack rung is for",
          r(TREE, "saveas") == [("Save As…", "menu item"),
                                ("Save", "menu item")])


def t_aliases():
    check("built-in alias 'address bar' reaches the exposed name",
          r(TREE, "address bar") == [("Search and Address Bar", "entry")])
    check("'url bar' resolves to the entry named URL Bar",
          r(TREE, "url bar") == [("URL Bar", "entry")])
    check("a config alias adds a name without touching the built-ins",
          r(TREE, "the green button", {"the green button": ("New Tab",)})
          == [("New Tab", "push button")]
          and r(TREE, "address bar") == [("Search and Address Bar", "entry")])


def t_role_filter():
    check("role word filters the pool: 'tab' means the page tab",
          r(TREE, "tab") == [("First Tab", "page tab")])
    check("a role word that is part of the name still resolves",
          r(TREE, "new tab") == [("New Tab", "push button")])
    check("'menu save' prefers menu items over the button fallback",
          r(TREE, "menu save") == [("Save", "menu item")])
    check("'button save' finds the name even in the wrong role (fallback)",
          r(TREE, "button save") == [("Save", "menu item")])
    check("a bare role word lists that role, de-duplicated",
          r(TREE, "button") == [("New Tab", "push button"),
                                ("OK", "push button")])


# --- 3. the hub over the fake tree --------------------------------------------

def t_app_matching():
    button = Node("New Tab", "push button", ("Press",))
    frame = Node("Window", "frame", children=[button])
    h, _ = hub_for(app(frame, name="konsole"),
                   Node(name="Dolphin", role="application",
                        children=[Node("Home", "push button", ("Press",))]),
                   Node(name="ghost", role="application"))
    check("identity name finds its app on the bus",
          [(n.name, n.role) for n in h.interactive("konsole")]
          == [("New Tab", "push button")])
    check("bus name case does not matter",
          [n.name for n in h.interactive("dolphin")] == ["Home"])
    check("reverse-DNS identity matches by short name",
          [n.name for n in h.interactive("org.kde.dolphin")] == ["Home"])
    check("an app with no windows is a ghost: []",
          h.interactive("ghost") == [])
    check("an app not on the bus is []", h.interactive("firefox") == [])
    check("no focused identity is [] (never walk everything)",
          h.interactive(None) == [] and h.interactive("") == [])


def t_walk_bounds_and_roles():
    deep = Node("Deep", "menu item", ("Press",))
    frame = Node("Window", "frame", children=[
        Node("Toolbar", "tool bar", children=[Node("Save", "push button",
                                                   ("Press",), [deep])]),
        Node("Label", "label", children=[Node("Static text", "text")]),
    ])
    h, _ = hub_for(app(frame))
    nodes = h.interactive("konsole")
    check("interactive roles are walked, non-interactive ones are not",
          [n.name for n in nodes] == ["Save", "Deep"])
    check("path is a short role breadcrumb",
          nodes[0].path.endswith("frame/tool bar") or "tool bar" in
          nodes[0].path)
    capped, _ = hub_for(app(frame), cap=2)
    check("the node cap bounds the walk", len(capped.interactive("konsole"))
          <= 2)


def t_wake_poke():
    late = Node("Reload", "push button", ("Press",))
    frame = Node("firefox", "frame", grow_on_poke=[late])
    h, be = hub_for(app(frame, name="firefox"))
    slept: list[float] = []
    h._sleeper = slept.append
    check("a thin tree is empty before the poke",
          [n.name for n in h._collect(be, be.apps[0], 100, 1e9)[0]] == [])
    nodes = h.interactive("firefox")
    check("the poke + one re-walk finds the Chromium tree",
          [n.name for n in nodes] == ["Reload"])
    check("exactly one wait, sized for the tree build (~1 s)",
          len(slept) == 1 and 0.5 <= slept[0] <= 2.0)
    check("the frames were poked with getAttributes", frame.pokes == 1)
    frame2 = Node("firefox", "frame")
    h2, _ = hub_for(app(frame2, name="firefox"), sleeper=lambda s: None)
    h2.interactive("firefox")
    check("a tree that stays thin is poked once, never looped",
          frame2.pokes == 1)
    fat = Node("firefox", "frame", children=[Node("Save", "push button",
                                                 ("Press",))])
    slept2: list[float] = []
    h3, _ = hub_for(app(fat, name="firefox"), sleeper=slept2.append)
    h3.interactive("firefox")
    check("a tree with content is never poked or slept",
          fat.pokes == 0 and slept2 == [])


def t_action_choice():
    def fired(actions, verb=None, name="Thing"):
        node = Node(name, "push button", actions)
        h, _ = hub_for(app(Node("w", "frame", children=[node])))
        return h.activate(atspi.UINode(name=name, role="push button",
                                       actions=tuple(actions), path="p",
                                       node=node), verb=verb)

    check("the real Qt verb fires (case-insensitive hint)",
          fired(["Toggle", "Press", "SetFocus"], verb="press") == "Press")
    check("no hint: press before click before toggle",
          fired(["Toggle", "Press", "ClickAncestor"]) == "Press")
    check("Gecko's jump is preferred over clickAncestor",
          atspi._choose_action(["clickAncestor", "jump", "select"], None)
          == "jump")
    check("a dangerous action is skipped, the safe one fires",
          fired(["Clear", "Press"]) == "Press")
    check("SetFocus is never an activation verb",
          fired(["SetFocus", "Toggle"]) == "Toggle")
    check("the first safe action is the last resort",
          fired(["Zoom In", "Zoom Out"]) == "Zoom In")
    msg = raises_msg(atspi.DestructiveActionError, fired, ["Empty Trash"])
    check("a node whose only action is destructive is refused",
          msg is not None and "blocklist" in msg)
    msg = raises_msg(RuntimeError, fired, [])
    check("no Action interface is an honest failure",
          msg is not None and "no action" in msg)


def t_blocklist():
    def fire(name, actions=("Press",)):
        node = Node(name, "menu item", actions)
        h, _ = hub_for(app(Node("w", "frame", children=[node])))
        return h.activate(atspi.UINode(name=name, role="menu item",
                                       actions=actions, path="menu",
                                       node=node))

    for bad in ("Delete", "Delete…", "Empty Trash", "Close Tab", "Quit",
                "Log out", "Force reload", "Restart", "Format…",
                "Are you sure you want to clear these?"):
        msg = raises_msg(atspi.DestructiveActionError, fire, bad)
        check(f"blocklist refuses {bad!r}", msg is not None)
    good = Node("Delete Line Break", "menu item", ("Press",))
    check("the blocklist is word-bounded, not a substring veto",
          good.actions == ["Press"] and atspi.build_dangerous().search(
              "Selected") is None)
    msg = raises_msg(atspi.DestructiveActionError, fire, "OK")
    check("a safe name is not refused", msg is None)


def t_focus():
    sf = Node("Filter", "entry", ("Press", "SetFocus"))
    gf = Node("Document View", "document frame", ())
    nofocus = Node("Panel", "panel", (), focusable=False)
    h, be = hub_for(app(Node("w", "frame", children=[sf, gf, nofocus])))
    node_sf = atspi.UINode(sf.name, sf.role, tuple(sf.actions), "p", sf)
    node_gf = atspi.UINode(gf.name, gf.role, tuple(gf.actions), "p", gf)
    node_no = atspi.UINode(nofocus.name, nofocus.role, (), "p", nofocus)
    check("focus uses the SetFocus action",
          h.focus(node_sf) is True and sf.fired == [1])
    check("without a SetFocus action it takes grabFocus",
          h.focus(node_gf) is True and gf.focus_calls == 1)
    check("a widget that refuses focus reports False",
          h.focus(node_no) is False)


def t_ensure_enabled():
    class Runner:
        def __init__(self, rc=0, error=None, stderr=b""):
            self.calls = []
            self.rc, self.error, self.stderr = rc, error, stderr

        def __call__(self, argv, timeout=None, capture_output=False):
            self.calls.append((list(argv), {"timeout": timeout,
                                            "capture_output": capture_output}))
            if self.error:
                raise self.error
            return types.SimpleNamespace(returncode=self.rc, stdout=b"",
                                         stderr=self.stderr)

    ok = Runner()
    h, _ = hub_for(runner=ok)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        h.ensure_enabled()
    check("startup writes org.a11y.Status IsEnabled=true through busctl",
          ok.calls == [(["busctl", "--user", "set-property", "org.a11y.Bus",
                         "/org/a11y/bus", "org.a11y.Status", "IsEnabled",
                         "b", "true"],
                        {"timeout": 5.0, "capture_output": True})])
    bad = Runner(rc=1, stderr=b"Transport endpoint is not connected")
    h2, _ = hub_for(runner=bad)
    with contextlib.redirect_stderr(err):
        h2.ensure_enabled()
    check("a failed enablement is one logged line, never a raise",
          "could not enable the accessibility bus" in err.getvalue()
          and "Transport endpoint" in err.getvalue())
    boom = Runner(error=FileNotFoundError("busctl not found"))
    h3, _ = hub_for(runner=boom)
    with contextlib.redirect_stderr(err):
        h3.ensure_enabled()
    check("a missing busctl is logged and tolerated too",
          "FileNotFoundError" in err.getvalue())
    off = Path(tempfile.mkdtemp()) / "voicectl.toml"
    off.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    quiet = Runner()
    h4 = atspi.AtspiHub(object(), config_path=off, runner=quiet)
    h4.ensure_enabled()
    check("disabled in config means no busctl call at all", quiet.calls == [])
    check("and the reason says so",
          "disabled in config" in h4.reason
          and raises_msg(RuntimeError, executors._run_atspi, h4, "click",
                         "konsole", "ok").startswith("atspi: atspi disabled"))


def t_config():
    def cfg(text: str) -> atspi.AtspiConfig:
        path = Path(tempfile.mkdtemp()) / "voicectl.toml"
        path.write_text(text, encoding="utf-8")
        return atspi.atspi_config(path)

    d = cfg("")
    check("absent table = enabled, no extra words, built-in aliases only",
          d.enabled and d.extra_destructive == ()
          and "address bar" in d.aliases)
    one = cfg('[atspi]\nenabled = false\nextra_destructive = ["nuke it"]\n'
              'aliases = { "the big button" = "New Tab" }\n')
    check("the table reads through",
          one.enabled is False and one.extra_destructive == ("nuke it",)
          and one.aliases["the big button"] == ("new tab",)
          and one.dangerous().search("please nuke it now"))
    for bad, why in (("[atspi]\nenabled = \"no\"\n", "enabled"),
                     ("[atspi]\nextra_destructive = \"nuke\"\n",
                      "extra_destructive"),
                     ("[atspi]\nextra_destructive = [\"\"]\n",
                      "extra_destructive"),
                     ("[atspi]\nextra_destructive = [\"(unclosed\"]\n",
                      "extra_destructive"),
                     ("[atspi]\naliases = 3\n", "aliases"),
                     ("[atspi]\n[atspi.aliases]\nbig = []\n", "aliases")):
        msg = raises_msg(ValueError, cfg, bad)
        check(f"{why!r} typo raises naming the key",
              msg is not None and why in msg)
    saved = os.environ.get("VOICECTL_CONFIG")
    path = Path(tempfile.mkdtemp()) / "voicectl.toml"
    path.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    os.environ["VOICECTL_CONFIG"] = str(path)
    try:
        check("$VOICECTL_CONFIG is the table's search order too",
              atspi.atspi_config().enabled is False)
    finally:
        if saved is None:
            os.environ.pop("VOICECTL_CONFIG", None)
        else:
            os.environ["VOICECTL_CONFIG"] = saved


def t_readiness():
    ok, why = atspi.readiness(finder=lambda name: None)
    check("no AT-SPI client importable -> not ready, package named",
          ok is False and why == atspi.NO_CLIENT_REASON
          and "python3-pyatspi" in why)
    check("a present client module is enough for readiness",
          atspi.readiness(finder=lambda name: "spec") == (True, ""))
    off = Path(tempfile.mkdtemp()) / "voicectl.toml"
    off.write_text("[atspi]\nenabled = false\n", encoding="utf-8")
    check("disabled in config is reported before any import probe",
          atspi.readiness(off, finder=lambda name: "spec")
          == (False, atspi.DISABLED_REASON))
    h, _ = hub_for()
    check("a wired hub decides readiness",
          executors.available("atspi", hub=h) == (True, ""))
    check("and a hub that cannot activate explains why",
          executors.available("atspi", hub=types.SimpleNamespace(
              reason=atspi.DISABLED_REASON))
          == (False, f"atspi: {atspi.DISABLED_REASON}"))
    check("the module probe never imports a client",
          atspi.backend_available(finder=lambda name: None) is False)


# --- 4. the executor's reports ------------------------------------------------

class FakeHub:
    """The hub surface executors uses, with the answers a test wants."""

    def __init__(self, nodes=(), reason="", aliases=None, fire_result="Press",
                 focus_ok=True, described=([], 0)):
        self.nodes = list(nodes)
        self.reason = reason
        self.aliases = aliases or {}
        self.fire_result = fire_result
        self.focus_ok = focus_ok
        self.described = described
        self.activated: list[tuple[str, str | None]] = []
        self.focused: list[str] = []
        self.walked: list[str | None] = []

    def interactive(self, app_name):
        self.walked.append(app_name)
        return list(self.nodes)

    def activate(self, node, verb=None):
        self.activated.append((node.name, verb))
        return self.fire_result

    def focus(self, node):
        self.focused.append(node.name)
        return self.focus_ok

    def describe(self, nodes, limit=15):
        return self.described


def Cmd(action="atspi", target="click", in_=None):
    return types.SimpleNamespace(action=action, target=target,
                                 in_=in_ or {}, say=target, raw=target)


def run_atspi(target, arg, hub, app_class="konsole") -> str:
    """One executor call, returning its stderr log."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        executors.run(Cmd(target=target), app_class, arg=arg, hub=hub)
    return err.getvalue()


def t_executor_reports():
    one = [ui("New Tab", "push button", ("Press",), "tool bar")]
    hub = FakeHub(nodes=one)
    log = run_atspi("click", "new tab", hub)
    check("a single match is activated with the verb as hint",
          hub.activated == [("New Tab", "click")]
          and "clicked 'New Tab' (push button) via Press" in log)
    hub = FakeHub()
    msg = raises_msg(RuntimeError, run_atspi, "click", "nope", hub)
    check("no match is loud and says what to say instead",
          msg is not None and "nothing clickable in konsole matches" in msg
          and "what can I click" in msg and hub.activated == [])
    check("a miss never quotes the spoken name back into the journal",
          msg is not None and "nope" not in msg)
    two = [ui("OK", "push button", path="dialog"),
           ui("OK", "toggle button", path="toolbar")]
    hub = FakeHub(nodes=two)
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", hub)
    check("an ambiguous name fires nothing and names the candidates",
          msg is not None and "ambiguous (2)" in msg and "dialog" in msg
          and "toggle button" in msg and hub.activated == [])
    hub = FakeHub(nodes=one, reason="atspi: no client")
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", hub)
    check("an unavailable hub is reported, not crashed on",
          msg is not None and msg.startswith("atspi:") and hub.walked == [])
    hub = FakeHub(nodes=one)
    msg = raises_msg(RuntimeError, run_atspi, "click", None, hub)
    check("the bare verb asks for a name instead of guessing",
          msg is not None and "needs a name" in msg)
    msg = raises_msg(RuntimeError, run_atspi, "click", "ok", None)
    check("no hub wired is a named daemon bug, not a silent no-op",
          msg is not None and "no hub wired" in msg)
    msg = raises_msg(ValueError, run_atspi, "explode", "ok", FakeHub())
    check("a target outside click|focus|list is a map error",
          msg is not None and "must be one of" in msg)
    hub = FakeHub(nodes=one)
    log = run_atspi("focus", "new tab", hub)
    check("focus focuses, and reports it",
          hub.focused == ["New Tab"] and "focus -> 'New Tab'" in log)
    hub = FakeHub(nodes=one, focus_ok=False)
    msg = raises_msg(RuntimeError, run_atspi, "focus", "new tab", hub)
    check("an unfocusable widget is an honest failure",
          msg is not None and "no way to focus" in msg)
    hub = FakeHub(described=([ "1) Save (push button) tool bar",
                              "2) Stop (push button) tool bar"], 41))
    log = run_atspi("list", None, hub)
    check("list prints the count and the lines",
          "2 of 41 clickable in konsole" in log and "1) Save" in log)
    hub = FakeHub(described=([], 0))
    msg = raises_msg(RuntimeError, run_atspi, "list", None, hub)
    check("an empty tree is reported as such",
          msg is not None and "nothing clickable" in msg)
    hub = FakeHub(nodes=one)
    run_atspi("click", "new tab", hub, app_class="firefox")
    check("the executor walks the focused app it was given",
          hub.walked == ["firefox"])


# --- 5. deliver: the router's side --------------------------------------------

DELIVER_MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x",
                         commands=(VERB, ENTER, WHAT))


class Seams:
    """The make_deliver seams, recorded and restored (test_commands.py's
    pattern) plus the executors hub singleton."""

    def __init__(self, hub):
        self.pastes: list[str] = []
        self.runs: list[tuple] = []
        self.hub = hub
        self._saved: dict = {}

    def __enter__(self):
        for mod, name in ((daemon, "paste_text"),
                          (daemon, "focused_window_class"),
                          (daemon, "overview_active"),
                          (daemon, "text_probe_status"),
                          (executors, "run")):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.paste_text = lambda text, **kw: self.pastes.append(text)
        daemon.overview_active = lambda: False
        daemon.text_probe_status = lambda: "test"
        daemon.focused_window_class = lambda: "konsole"

        def run(cmd, app_class, **kw):
            self.runs.append((cmd.raw, app_class, kw.get("arg")))
            if cmd.raw == "click" and getattr(self, "raise_on_click", False):
                raise RuntimeError("atspi: nothing clickable in konsole "
                                   "matches that name")
        executors.run = run
        self._saved_hub = executors.get_hub()
        executors.set_hub(self.hub)
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        executors.set_hub(self._saved_hub)
        return False


def say(text: str, cmap=DELIVER_MAP, hub=None,
        raise_on_click: bool = False) -> tuple[str, Seams]:
    """One utterance through the real make_deliver; (stderr, seams)."""
    err = io.StringIO()
    with Seams(hub or FakeHub()) as s:
        s.raise_on_click = raise_on_click
        with contextlib.redirect_stderr(err):
            daemon.make_deliver(cmap, 750, "ctrl+v", {})(text)
    return err.getvalue(), s


def t_deliver_routing():
    out, s = say("click save as")
    check("a prefix hit routes the command with its argument",
          s.runs == [("click", "konsole", "save as")] and not s.pastes)
    check("the log names command + action, never the spoken argument",
          "command 'click' -> atspi click" in out and "save as" not in out)
    out, s = say("click ok", raise_on_click=True)
    check("a failed prefix command is loud and consumed, never pasted",
          not s.pastes and "FAILED" in out
          and "nothing clickable in konsole matches" in out
          and "ok" not in out.split("FAILED")[1])
    out, s = say("write a click on the table")
    check("a sentence that merely contains the verb is dictation",
          s.pastes == ["write a click on the table"] and not s.runs)
    _, s = say("press enter")
    check("a static phrase still outranks a verb prefix",
          s.runs == [("enter", "konsole", None)] and not s.pastes)
    _, s = say("what can I click")
    check("the list command routes with no argument",
          s.runs == [("what can I click", "konsole", None)])
    shipped = load_map(daemon._REPO_ROOT / "grammar" / "commands.toml")
    _, s = say("click the url bar", cmap=shipped)
    check("the shipped map routes 'click <name>' through the same seam",
          s.runs == [("click", "konsole", "the url bar")])
    _, s = say("clicky thing", cmap=shipped)
    check("the shipped map keeps a near-verb word as dictation",
          s.pastes == ["clicky thing"] and not s.runs)


# --- 6. import purity ---------------------------------------------------------

def t_backend_states():
    # Host truth 2026-11-28: pyatspi Accessible exposes getStates(), not
    # queryState(). The wrong name silently emptied every state read, so
    # focused-window ranking degraded to walk-all on the real host while all
    # fake-backend checks stayed green. This test pins the REAL API name by
    # injecting a fake `pyatspi` module — the fakes in the rest of this file
    # speak our own duck-type and cannot catch such a mismatch.
    class StateSet:
        def __init__(self, consts):
            self._c = set(consts)

        def contains(self, c):
            return c in self._c

    class Good:                                    # pyatspi as it really is
        def getStates(self):
            return StateSet((1, 4))

        def queryState(self):                      # must NOT exist; prove order
            raise AttributeError("queryState")

    class Legacy:                                  # a future/alt binding
        def getStates(self):
            raise AttributeError("getStates")

        def queryState(self):
            return StateSet((2,))

    mod = types.ModuleType("pyatspi")
    mod.STATE_ACTIVE, mod.STATE_FOCUSED = 1, 2
    mod.STATE_SHOWING, mod.STATE_VISIBLE = 4, 8
    saved = sys.modules.get("pyatspi")
    sys.modules["pyatspi"] = mod
    try:
        be = atspi.PyAtspiBackend()
        check("PyAtspiBackend.states reads getStates() (real pyatspi name)",
              be.states(Good()) == frozenset({"active", "showing"}))
        check("PyAtspiBackend.states falls back to queryState()",
              be.states(Legacy()) == frozenset({"focused"}))
    finally:
        if saved is None:
            del sys.modules["pyatspi"]
        else:
            sys.modules["pyatspi"] = saved


def t_import_purity():
    saved = os.environ.pop("DISPLAY", None)
    try:
        try:
            import importlib
            importlib.reload(atspi)
            ok, why = True, ""
        except Exception as e:                      # a raise IS the failure
            ok, why = False, f": {e}"
        check("atspi re-imports with no DISPLAY (no gi, no bus)" + why, ok)
    finally:
        if saved is not None:
            os.environ["DISPLAY"] = saved
    code = ("import sys; sys.path.insert(0, 'src');"
            "import voicectl.grammar, voicectl.executors, voicectl.atspi;"
            "import voicectl.daemon;"
            "print('clean')")
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    proc = subprocess.run([sys.executable, "-c", code], env=env,
                          capture_output=True, text=True, timeout=120,
                          cwd=str(Path(__file__).resolve().parents[1]))
    check("grammar/executors/atspi/daemon all import with DISPLAY unset "
          f"({proc.stderr.strip()[-120:]})",
          proc.returncode == 0 and "clean" in proc.stdout)
    check("no AT-SPI library was pulled in by any of them",
          not any(m in sys.modules for m in ("gi", "pyatspi",
                                             "gi.repository")))


for test in (t_match_prefixed, t_resolve_ladder, t_ellipsis, t_aliases,
             t_role_filter, t_app_matching, t_walk_bounds_and_roles,
             t_focused_window, t_wake_poke, t_action_choice, t_blocklist,
             t_focus, t_ensure_enabled, t_config, t_readiness,
             t_executor_reports, t_deliver_routing, t_backend_states,
             t_import_purity):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
