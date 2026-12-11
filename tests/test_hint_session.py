#!/usr/bin/env python
"""tests/test_hint_session.py — the VS-8 hint session on the daemon side:
`show numbers` tags the walk and draws chips, `click <number>` fires the
tagged element, and a focus change or `hide numbers` tears the session down.

Run:  <venv>/bin/python tests/test_hint_session.py   (plain script, no framework)

The hub is the REAL AtspiHub over the dict-tree fake backend of
tests/test_atspi.py (plus one round trip through the real AT-SPI child
protocol over tests/fakepkg, to pin that `with_rect` crosses the wire). The
overlay is the REAL OverlayHelper over the fake-Popen child of
tests/test_overlay_helper.py — no PySide6, no display. What this file owns
is the session state in executors.py: its building, its click lane, its
dismiss paths, and the X11 stack gate (AGENTS.md #7).
"""
from __future__ import annotations

import importlib.util
import io
import json
import queue
import sys
import tempfile
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import voicectl.executors as ex  # noqa: E402
from voicectl import atspi, hints, atspi_host, identity  # noqa: E402
from voicectl.overlay_helper import OverlayHelper  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"  {'ok' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILS.append(name)


def raises_msg(exc: type, fn, *a, **kw) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        fn(*a, **kw)
    except exc as e:
        return str(e)
    return None


# --- the fake tree (same shape as tests/test_atspi.py, minus the lanes
#     this file does not exercise) ---------------------------------------------

class Node:
    """One node of the fake tree: name/role/actions/children plus the
    component rect the hint lane reads."""

    def __init__(self, name: str = "", role: str = "filler",
                 actions: tuple[str, ...] = (), children: list = (),
                 states: tuple[str, ...] = (),
                 rect: tuple[int, int, int, int] | None = None):
        self.name = name
        self.role = role
        self.actions = list(actions)
        self.children = list(children)
        self.states = frozenset(states)
        self.rect = rect
        self.fired: list[int] = []


class FakeBackend:
    """The duck-typed backend over the dict tree — the hub cannot tell the
    two apart (mirrors tests/test_atspi.py's FakeBackend)."""

    id = "fake"

    def __init__(self, apps: list[Node]):
        self.apps = apps
        self.root = Node(role="desktop", children=list(apps))
        self.fired: list[tuple[str, int]] = []
        self.selected: list[str] = []

    def desktop(self):
        return self.root

    def name(self, n):
        return n.name or ""

    def role(self, n):
        return n.role

    def child_count(self, n):
        return len(n.children)

    def child(self, n, i):
        return n.children[i]

    def actions(self, n):
        return list(n.actions)

    def do_action(self, n, idx: int):
        n.fired.append(idx)
        self.fired.append((n.name, idx))
        return True

    def select_via_parent(self, n):
        """The VS-25 Selection lane (actionless rows): answer 1 — a child
        is selected — and record it like do_action records a press."""
        self.selected.append(n.name)
        return 1

    def rect(self, n):
        return n.rect

    def attributes(self, n):
        return []

    def states(self, n):
        return sorted(n.states)

    def grab_focus(self, n) -> bool:
        return True


def app(*wins, name: str = "konsole") -> Node:
    return Node(name, "application", children=list(wins))


def button(label: str, rect=None) -> Node:
    return Node(label, "push button", ("Press",), rect=rect)


def hub_for(*apps: Node) -> tuple[atspi.AtspiHub, FakeBackend]:
    be = FakeBackend(list(apps))
    hub = atspi.AtspiHub(be, sleeper=lambda s: None, budget_s=10.0,
                         runner=lambda *a, **k: None)
    return hub, be


# --- the fake overlay child (the fake-popener trick from
#     tests/test_overlay_helper.py, with one proc per start) -------------------

class FakeProc:
    """Records stdin lines; answers each request with one canned response.
    No fileno() — _read_answer takes the instant-readline path."""

    def __init__(self, responder=None):
        self.requests: list[dict] = []
        self.dead = False
        self._out: list[str] = []
        self._responder = responder
        self.stdin: object = None
        self.stdout: object = None

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass

    def answer(self, line: str) -> None:
        req = json.loads(line)
        self.requests.append(req)
        if self._responder:
            self._out.append(self._responder(req))
        else:
            self._out.append("{\"ok\":true}\n")


class _Stdin:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def write(self, s: str) -> None:
        for line in s.splitlines():
            if line.strip():
                self.owner.answer(line)

    def flush(self) -> None:
        pass


class _Stdout:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def readline(self):
        return self.owner._out.pop(0) if self.owner._out else ""


class Popener:
    """The subprocess.Popen seam: a fresh FakeProc per spawn, so a dead
    helper's restart is observable as a second proc."""

    def __init__(self, responder=None):
        self.procs: list[FakeProc] = []
        self._responder = responder

    def __call__(self, argv, **kwargs):
        proc = FakeProc(responder=self._responder)
        proc.stdin, proc.stdout = _Stdin(proc), _Stdout(proc)
        self.procs.append(proc)
        return proc


def make_overlay(responder=None) -> tuple[OverlayHelper, Popener]:
    popener = Popener(responder)
    helper = OverlayHelper(python="py", script="s.py", popener=popener,
                           timeout=0.2)
    return helper, popener


class Cmd:
    """Duck-typed routed command, exactly the shape grammar.py hands run()."""

    def __init__(self, action: str, target: str):
        self.action = action
        self.target = target
        self.in_ = {}


def reset() -> None:
    """Module state to zero between tests (the session and the overlay are
    process singletons, like the hub)."""
    ex.dismiss_hint_session("test reset")
    ex.set_overlay(None)
    ex.set_overlay_allowed(True)


def run(sub: str, hub, arg=None, trace=None):
    """One routed atspi command through the real executors.run."""
    ex.run(Cmd("atspi", sub), "konsole", arg=arg, hub=hub, trace=trace)


def tagged_env():
    """Hub over a four-button window (the fourth has no component, so it is
    not taggable) + a fake overlay: returns hub, backend, popener, and the
    tree nodes. Walk order numbers them two=1, save=2, alpha=3 — so a
    spoken "two" addressed by NUMBER picks save, while by NAME it would
    hit the button actually called "two"."""
    alpha = button("alpha", (100, 180, 80, 24))
    two = button("two", (100, 100, 80, 24))
    save = button("save", (100, 140, 80, 24))
    ghost = button("ghost")
    frame = Node("Only window", "frame", states=("active",),
                 children=[two, save, alpha, ghost])
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, be, popener, {"alpha": alpha, "two": two, "save": save,
                              "ghost": ghost}


# --- 1. show_numbers draws chips for the walk ---------------------------------

def t_show_numbers_tags_the_walk():
    reset()
    hub, be, popener, _ = tagged_env()
    tr: dict = {}
    run("show_numbers", hub, trace=tr)
    show = popener.procs[0].requests
    check("the helper was started and shown to",
          len(show) == 1 and show[0]["op"] == "show")
    got = show[0]["chips"]
    check("one chip per taggable element, numbered in walk order",
          [c["num"] for c in got] == [1, 2, 3])
    check("a chip carries label/x/y only",
          all(set(c) == {"num", "label", "x", "y"} for c in got))
    check("chips sit ON their element's top-left (VS-78 owner design)",
          [(c["x"], c["y"]) for c in got] == [(100, 100), (100, 140),
                                              (100, 180)]
          and all(c["label"] == str(c["num"]) for c in got))
    check("trace says tagged, counts only",
          tr["verdict"] == "ONE" and tr["detail"] == "tagged 3 of 4")


def t_show_names_labels_are_names():
    reset()
    hub, be, popener, _ = tagged_env()
    run("show_names", hub)
    got = popener.procs[0].requests[0]["chips"]
    check("names mode labels the chips with the element names",
          [(c["num"], c["label"]) for c in got]
          == [(1, "two"), (2, "save"), (3, "alpha")])
    run("hide_numbers", hub)
    check("one hide phrase dismisses the names session too",
          popener.procs[0].requests[-1] == {"op": "hide"}
          and ex.hint_session() is None)


def t_with_rect_in_process():
    """Step 1 (in-process leg): the walk fills rects through the backend's
    rect() accessor exactly when asked, never otherwise."""
    hub, _ = hub_for(app(Node("W", "frame", states=("active",),
                              children=[button("alpha", (1, 2, 3, 4))])))
    plain = hub.interactive("konsole")
    asked = hub.interactive("konsole", with_rect=True)
    check("a plain walk carries no rect", plain[0].rect is None)
    check("with_rect fills the node's rect in-process",
          asked[0].rect == (1, 2, 3, 4))
    noref = hub_for(app(Node("W", "frame", states=("active",),
                             children=[button("alpha")])))
    check("a node with no component stays rect None when asked",
          noref[0].interactive("konsole", with_rect=True)[0].rect is None)


def t_rect_translation_gecko_origin():
    """Wayland Gecko reports element rects against a STALE constant window
    origin (owner run-log + probe capture 2026-12-09: chips stacked in the
    screen's top-left). show_* translate the walked rects by the KWin
    client-area origin minus the walked frame's own AT-SPI box origin
    (identity.geom() - frame box); with no geometry pushed or no frame box
    the rects travel raw, exactly as before."""
    reset()
    identity.clear()
    alpha = button("alpha", (100, 180, 80, 24))
    save = button("save", (100, 140, 80, 24))
    # the frame's AT-SPI box sits at (45,45) — the lying origin
    # `menus` is the hidden GTK menubar ghost anchored at that origin
    menus = Node("File", "menu", ("Click",), rect=(45, 45, 35, 25))
    frame = Node("Only window", "frame", states=("active",),
                 rect=(45, 45, 620, 420), children=[menus, save, alpha])
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    tr: dict = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[0]["chips"]
    check("no geometry pushed: chips travel raw, no translation, "
          "and the box-gated menu rule still drops the ghost at the "
          "window origin",
          [(c["x"], c["y"]) for c in chips] == [(100, 140), (100, 180)]
          and tr["rect_translation"] == {"delta": [0, 0],
                                         "frame_box": [45, 45, 620, 420],
                                         "client": None})
    check("the log names the missing geometry, never hides delta 0",
          "client UNSET (no SetGeometry received) -> delta (0, 0)"
          in err.getvalue())
    run("hide_numbers", hub)
    # KWin says the window's client area starts at (350,250): delta (305,205)
    identity.geom_process("350,250,620,420")
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[-1]["chips"]
    check("walked rects shift by KWin origin minus frame box origin",
          [(c["x"], c["y"]) for c in chips] == [(405, 345), (405, 385)])
    check("the trace records the shift's sources",
          tr["rect_translation"] == {"frame_box": [45, 45, 620, 420],
                                     "client": [350, 250, 620, 420],
                                     "delta": [305, 205]})
    check("the log prints both origins with the shift",
          "rects frame-box [45, 45, 620, 420] "
          "client [350.0, 250.0, 620.0, 420.0] -> delta (305.0, 205.0)"
          in err.getvalue())
    run("hide_numbers", hub)
    # Fractional client origin, exactly what a 125%-scaled KWin sends
    # (QRectF on the device-pixel grid): the delta and the chips keep
    # their sub-pixels, which the QML delegate accepts (owner host,
    # 2026-12-09 — int() parsing dropped these pushes and every class
    # of window lost its position).
    identity.geom_process("350.75,250.25,620,420")
    tr = {}
    run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[-1]["chips"]
    check("fractional client origin shifts chips by fractional delta",
          [(c["x"], c["y"]) for c in chips] == [(406, 345), (406, 385)]
          and tr["rect_translation"]["delta"] == [305.75, 205.25])
    # The regression that blanked the overlay on the owner's host
    # (2026-12-09): the SHIFTED payload is now fed through the real
    # overlay validator — the one that refused the whole frame with
    # "chip 0 has a non-integer x". It must answer ok and paint.
    spec = importlib.util.spec_from_file_location(
        "overlay_qt_prod", ROOT / "scripts" / "overlay_qt.py")
    overlay_qt_prod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(overlay_qt_prod)

    class _Recorder:
        def __init__(self):
            self.shown = None

        def show(self, chips):
            self.shown = chips

        def hide(self):
            pass

        def quit(self):
            pass

    rec = _Recorder()
    ans = json.loads(overlay_qt_prod.handle_line(
        json.dumps(popener.procs[0].requests[-1]), rec))
    check("the real overlay validator draws the shifted chips",
          ans.get("ok") is True and rec.shown == chips)
    run("hide_numbers", hub)
    # a frame whose own box is unreadable: nothing anchors the shift, raw
    identity.geom_process("350,250,620,420")
    hub2, _ = hub_for(app(Node("Only window", "frame", states=("active",),
                               children=[button("save", (100, 140, 80, 24))])))
    helper2, popener2 = make_overlay()
    ex.set_overlay(helper2)
    tr = {}
    run("show_numbers", hub2, trace=tr)
    chips = popener2.procs[0].requests[0]["chips"]
    check("frame box unreadable: rects raw, trace says delta 0",
          [(c["x"], c["y"]) for c in chips] == [(100, 140)]
          and tr["rect_translation"]["delta"] == [0, 0])
    run("hide_numbers", hub2)
    identity.clear()


def t_visible_box_culls_foreign_windows():
    """VS-69: elements of another window of the same app must not steal the
    tag numbers from the window the walk picked. The picked frame is the one
    the walk will really walk (states, then the KWin caption); its box
    clamps build_tags. Without a readable box nothing may be dropped."""
    reset()
    identity.clear()
    identity.title_process("Main")
    far = button("far", (950, 150, 80, 24))
    here = button("here", (50, 60, 80, 24))
    # two windows share the caption: the title axis walks BOTH (VS-43
    # ambiguity), and the picked frame — the first the caption names — is
    # what the box must tell apart
    main = Node("Main", "frame", rect=(0, 0, 400, 300), children=[here])
    other = Node("Main", "frame", rect=(900, 100, 400, 300),
                 children=[far])
    hub, be = hub_for(app(main, other))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    tr: dict = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    log = err.getvalue()
    check("the caption names the picked frame and the log says so",
          "visible-box: Main" in log
          and sum(1 for f in tr["frames"] if f.get("picked")) == 1
          and tr["frames"][0]["name"] == "Main"
          and tr["frames"][0]["picked"] is True)
    chips = popener.procs[0].requests[0]["chips"]
    check("rows of the other window are never tagged",
          [c["label"] for c in chips] == ["1"]
          and (chips[0]["x"], chips[0]["y"]) == (50, 60))
    check("the trace counts what the box culled",
          tr["rects"] == {"requested": 2, "with": 2, "outside": 1,
                          "visible_box": [0, 0, 400, 300]})
    run("hide_numbers", hub)
    # a picked frame with no readable box: every row stays eligible
    one = Node("Main", "frame",
               children=[button("here", (50, 60, 80, 24)), far])
    hub2, _ = hub_for(app(one))
    helper2, popener2 = make_overlay()
    ex.set_overlay(helper2)
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub2, trace=tr)
    check("no box: the log says unknown and nothing is culled",
          "visible-box: unknown" in err.getvalue()
          and len(popener2.procs[0].requests[0]["chips"]) == 2
          and tr["rects"]["visible_box"] is None
          and tr["rects"]["outside"] == 0)
    run("hide_numbers", hub2)
    identity.clear()


# --- the remote child harness (from tests/test_atspi_host.py) -----------------

class _HostProc:
    def __init__(self, server):
        self.server = server
        self.out: queue.Queue = queue.Queue()
        self.stdin = _HostStdin(self)
        self.stdout = _HostStdout(self)
        self.rc: int | None = None

    def poll(self):
        return self.rc

    def terminate(self):
        self.stop(-15)

    def kill(self):
        self.stop(-9)

    def wait(self, timeout=None):
        return self.rc

    def stop(self, rc: int) -> None:
        if self.rc is None:
            self.rc = rc
            self.out.put(None)

    def receive(self, line: str) -> None:
        req = json.loads(line)
        HOST_POPEN.requests.append(req)
        answer = self.server.handle(req)
        answer["id"] = req.get("id")
        self.out.put(json.dumps(answer) + "\n")


class _HostStdin:
    def __init__(self, proc):
        self._proc = proc

    def write(self, line):
        self._proc.receive(line)

    def flush(self):
        pass


class _HostStdout:
    def __init__(self, proc):
        self._proc = proc

    def __iter__(self):
        while True:
            line = self._proc.out.get()
            if line is None:
                return
            yield line


class _HostPopen:
    def __init__(self, server):
        self.server = server
        self.requests: list[dict] = []

    def __call__(self, argv, **kwargs):
        return _HostProc(self.server)


HOST_POPEN = None  # bound by the wire check below


# --- 2. click <number> fires the tagged node, not the name --------------------

def t_click_number_fires_the_tag():
    reset()
    hub, be, popener, nodes = tagged_env()
    run("show_numbers", hub)
    tr: dict = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two", trace=tr)
    check("the number addressed the TAG, not the element named 'two'",
          be.fired == [("save", 0)] and nodes["two"].fired == [])
    check("verdict FIRED with the action named",
          tr["verdict"] == "FIRED" and tr["action"] == "Press")
    check("the report line references the number",
          "clicked 2 'save'" in err.getvalue())
    check("the chips came down with the session",
          popener.procs[0].requests[-1] == {"op": "hide"}
          and ex.hint_session() is None)


# --- 3./4. everything else keeps today's name path ----------------------------

def t_click_number_without_session():
    reset()
    hub, be, popener, nodes = tagged_env()
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two")
    check("no session: 'two' resolves as a NAME, as today",
          be.fired == [("two", 0)] and nodes["two"].fired)
    check("no overlay traffic", popener.procs == [])
    reset()
    hub2, be2 = hub_for(app(Node("W", "frame", states=("active",),
                                 children=[button("alpha")])))
    msg = raises_msg(RuntimeError, run, "click", hub2, arg="two")
    check("no session and no such name: today's no-match sentence",
          msg is not None and "matches that name" in msg and be2.fired == [])


def t_click_garbage_takes_the_name_path():
    reset()
    hub, be, _, nodes = tagged_env()
    run("show_numbers", hub)
    msg = raises_msg(RuntimeError, run, "click", hub, arg="blue")
    check("a refused decode falls through to name resolution",
          msg is not None
          and msg == 'atspi: nothing clickable in konsole matches that '
                     'name — say "what can I click"')
    check("nothing fired; the miss and its walk took the tags down",
          be.fired == [] and ex.hint_session() is None)
    msg = raises_msg(RuntimeError, run, "click", hub, arg="99")
    check("a number past the tags takes the name path too",
          msg is not None and "matches that name" in msg and be.fired == [])


# --- 5. focus change dismisses -----------------------------------------------

def t_focus_change_dismisses():
    reset()
    hub, be, popener, _ = tagged_env()
    run("show_numbers", hub)
    err = io.StringIO()
    with redirect_stderr(err):
        ex.dismiss_hint_session("focus change")
    check("the chips were hidden",
          popener.procs[0].requests[-1] == {"op": "hide"})
    check("the session is gone and the line names the reason",
          ex.hint_session() is None
          and "hint session dismissed (focus change)" in err.getvalue())
    msg = raises_msg(RuntimeError, run, "click", hub, arg="one")
    check("after the dismiss, 'click one' refuses via the name path "
          "(the stale tag 1 'two' stays unfired)",
          msg is not None and "matches that name" in msg and be.fired == [])


# --- 5b. any other walk invalidates the live tags ------------------------------

def t_new_walk_invalidates_tags():
    reset()
    hub, be, popener, nodes = tagged_env()
    run("show_numbers", hub)
    run("list", hub)  # another walk re-keys the child's node handles
    check("the live tags came down with the new walk",
          ex.hint_session() is None
          and popener.procs[0].requests[-1] == {"op": "hide"})
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two")
    check("the word now resolves as today's name path, never the stale tag",
          be.fired == [("two", 0)] and nodes["save"].fired == [])


# --- 6. the X11 stack gate -----------------------------------------------------

def t_x11_gate():
    reset()
    ex.set_overlay_allowed(False)
    try:
        hub, be, popener, _ = tagged_env()
        msg = raises_msg(RuntimeError, run, "show_numbers", hub)
        check("show_numbers names the stack refusal",
              msg == "hint overlay is not available on X11 yet")
        msg = raises_msg(RuntimeError, run, "show_names", hub)
        check("show_names refuses with the same sentence",
              msg == "hint overlay is not available on X11 yet")
        run("hide_numbers", hub)
        check("hide_numbers is a silent no-op on X11",
              popener.procs == [])
        err = io.StringIO()
        with redirect_stderr(err):
            run("click", hub, arg="alpha")
        check("the click path is untouched on X11: name resolution fires",
              be.fired == [("alpha", 0)])
    finally:
        ex.set_overlay_allowed(True)


# --- 7. a failing overlay is loud and leaves no session ------------------------

def t_show_failure_is_loud():
    reset()
    hub, be, _, _ = tagged_env()
    helper, popener = make_overlay(
        responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    ex.set_overlay(helper)
    tr: dict = {}
    msg = raises_msg(RuntimeError, run, "show_numbers", hub, trace=tr)
    check("an ok:false helper raises with a consumed sentence",
          msg is not None and "hint overlay" in msg)
    check("the session stayed None", ex.hint_session() is None)
    check("trace records the overlay error",
          tr["verdict"] == "ERROR" and "overlay" in tr["detail"])
    reset()
    dead = OverlayHelper(python="py", script="s.py", popener=_boom,
                         timeout=0.2)
    ex.set_overlay(dead)
    msg = raises_msg(RuntimeError, run, "show_numbers", hub)
    check("a helper that cannot start raises too, no session",
          msg is not None and "did not start" in msg
          and ex.hint_session() is None)


def _boom(argv, **kwargs):
    raise OSError("no python for the overlay")


def t_dead_helper_restarts_on_next_show():
    reset()
    hub, be, popener, _ = tagged_env()
    run("show_numbers", hub)
    popener.procs[0].dead = True
    run("show_numbers", hub)
    check("a dead helper is replaced by a fresh spawn",
          len(popener.procs) == 2
          and popener.procs[1].requests[-1]["op"] == "show"
          and ex.hint_session() is not None)
    run("hide_numbers", hub)
    check("hide goes to the live proc",
          popener.procs[1].requests[-1] == {"op": "hide"})


# --- 8. VS-78: the numbered path shares the named path's tier decision --------

# (name, role, tier, word) — one target per role per tier; the actionless
# page tabs ride the VS-25 Selection lane (a tab click IS a select).
TIER_MATRIX = [
    ("open report", "push button", atspi.TIER_SAFE, ""),
    ("close account", "push button", atspi.TIER_ARM, "close"),
    ("format drive", "push button", atspi.TIER_NEVER, "format"),
    ("save as", "menu item", atspi.TIER_SAFE, ""),
    ("delete bookmark", "menu item", atspi.TIER_ARM, "delete"),
    ("log out", "menu item", atspi.TIER_NEVER, "log out"),
    ("vs78tab1", "page tab", atspi.TIER_SAFE, ""),
    ("vs78tab2 close window", "page tab", atspi.TIER_ARM, "close"),
    ("vs78tab3 shutdown now", "page tab", atspi.TIER_NEVER, "shutdown"),
    ("read more", "link", atspi.TIER_SAFE, ""),
    ("discard draft", "link", atspi.TIER_ARM, "discard"),
    ("erase disk", "link", atspi.TIER_NEVER, "erase"),
]


def tier_env():
    """One window carrying every tier matrix row as a rect-carrying element
    (button, menu item, page tab, link) + a fake overlay."""
    actions = {"push button": ("Press",), "menu item": ("Click",),
               "link": ("jump",), "page tab": ()}
    kids = [Node(name, role, actions[role], rect=(40, 40 + 30 * i, 120, 20))
            for i, (name, role, _tier, _word) in enumerate(TIER_MATRIX)]
    frame = Node("Only window", "frame", states=("active",),
                 rect=(0, 0, 400, 500), children=kids)
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, be, popener


def outcome(hub, arg):
    """One click through the real lane: (exception-or-None, trace)."""
    tr: dict = {}
    try:
        with redirect_stderr(io.StringIO()):
            run("click", hub, arg=arg, trace=tr)
        return None, tr
    except Exception as e:                        # noqa: BLE001
        return e, tr


def expect_verdict(tag, hub, be, exc, tr, name, tier, word):
    """The one verdict a tier demands, on either click path, with the
    Selection lane answering for actionless tabs."""
    is_tab = "tab" in name
    if tier == atspi.TIER_SAFE:
        fired_ok = ((be.selected == [name] and tr.get("action")
                     == atspi.SELECTION_ACTION) if is_tab
                    else be.fired == [(name, 0)])
        check(f"{tag} {name!r}: the safe target fires",
              exc is None and fired_ok)
    elif tier == atspi.TIER_ARM:
        check(f"{tag} {name!r}: the dangerous name arms, nothing fires",
              isinstance(exc, atspi.ConfirmRequired)
              and exc.word == word and exc.node.name == name
              and tr.get("verdict") == "ARMED"
              and not be.fired and not be.selected)
    else:
        check(f"{tag} {name!r}: the catalog name stays refused",
              isinstance(exc, atspi.DestructiveActionError)
              and "never-permit word" in str(exc) and word in str(exc)
              and tr.get("verdict") == "REFUSED"
              and not be.fired and not be.selected)


def t_numbered_clicks_share_the_tier_decision():
    """VS-78 AC#2/#3/#4: role x click path x tier. Every path that
    resolves to a dangerous-NAMED element arms the VS-68 lane with the
    real element and word; the never-permit catalog stays refused with no
    arm and no fire; safe targets (tabs included, via Selection) fire
    directly. The decision is the hub's single name_tier ladder — no
    second heuristic on the numbered path."""
    for path in ("named", "numbered"):
        for name, _role, tier, word in TIER_MATRIX:
            reset()
            hub, be, popener = tier_env()
            if path == "numbered":
                run("show_numbers", hub)
                num = next(k for k, n in ex.hint_session().nodes.items()
                           if n.name == name)
                exc, tr = outcome(hub, hints.number_words(num))
            else:
                exc, tr = outcome(hub, name)
            expect_verdict(path, hub, be, exc, tr, name, tier, word)
            if path == "numbered" and tier != atspi.TIER_SAFE:
                # a refusal keeps the chips up (a safer number may follow);
                # an arm takes them down — the panel replaced them and the
                # stored handle fires exactly once
                check(f"numbered {name!r}: session "
                      + ("stays up after the refusal"
                         if tier == atspi.TIER_NEVER
                         else "is gone once the arm is up"),
                      (ex.hint_session() is not None)
                      == (tier == atspi.TIER_NEVER))
    # enumeration pins: the numbered set reaches every role, tabs included
    reset()
    hub, be, popener = tier_env()
    check("the walk pools page tabs at all (INTERACTIVE_ROLES)",
          "page tab" in atspi.INTERACTIVE_ROLES)
    run("show_numbers", hub)
    names = {n.name for n in ex.hint_session().nodes.values()}
    check("buttons, menu items, page tabs and links all get chips",
          names >= {n for n, _r, _t, _w in TIER_MATRIX})
    # confirm = off: an armable number fires on first contact (decision-23),
    # the catalog still refuses
    reset()
    hub, be, _ = tier_env()
    ex.set_confirm_enabled(False)
    try:
        run("show_numbers", hub)
        num = next(k for k, n in ex.hint_session().nodes.items()
                   if n.name == "close account")
        exc, tr = outcome(hub, hints.number_words(num))
        check("confirm = off: the numbered armable fires directly",
              exc is None and be.fired == [("close account", 0)]
              and tr.get("verdict") == "FIRED")
        run("show_numbers", hub)
        num = next(k for k, n in ex.hint_session().nodes.items()
                   if n.name == "format drive")
        exc, tr = outcome(hub, hints.number_words(num))
        check("confirm = off never buys back the catalog on the numbered "
              "path", isinstance(exc, atspi.DestructiveActionError))
    finally:
        ex.set_confirm_enabled(True)


def t_show_numbers_trace_names_the_tags():
    """VS-78: the capture names what each chip numbers (role + name — the
    app's words, the policy the node dump already follows), so a VM
    scenario resolves 'which number is my tab' from events.jsonl."""
    reset()
    hub, be, popener = tier_env()
    tr: dict = {}
    run("show_numbers", hub, trace=tr)
    tagged = tr.get("tagged")
    check("the trace carries one {num, role, name} per chip, chip order",
          tagged is not None
          and [t["num"] for t in tagged] == list(range(1, 13))
          and {t["name"] for t in tagged}
          >= {"vs78tab1", "vs78tab2 close window", "read more"}
          and next(t for t in tagged if t["name"] == "vs78tab1")["role"]
          == "page tab")


# --- the with_rect wire flag (separate popener bookkeeping) --------------------

def t_wire_flag():
    global HOST_POPEN
    sys.path.insert(0, str(ROOT / "tests" / "fakepkg"))
    import pyatspi  # noqa: F401 — fakepy stands in for the client library
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / "config.toml"
        cfg.write_text("[atspi]\nenabled = true\n", encoding="utf-8")
        server = atspi_host.Server(config_path=cfg,
                                   backend=atspi.PyAtspiBackend(pyatspi))
        HOST_POPEN = _HostPopen(server)
        hub = atspi.AtspiHub(config_path=cfg, popen=HOST_POPEN)
        check("remote readiness starts the child",
              hub.reason == "" and len(HOST_POPEN.requests) == 1)
        hub.interactive("firefox")
        nodes = hub.interactive("firefox", with_rect=True)
        reqs = [r for r in HOST_POPEN.requests if r["op"] == "interactive"]
        check("a plain walk asks for no rects",
              len(reqs) == 2 and "with_rect" not in reqs[0])
        check("with_rect crosses the wire as True",
              reqs[1].get("with_rect") is True)
        check("rects come back onto the nodes (fakepy answers None)",
              len(nodes) == 3 and all(n.rect is None for n in nodes))
        rows: list = []
        hub.interactive("firefox", frames=rows)
        check("the walked frame rows cross the wire into the caller's list "
              "(VS-8: the frame box is the translation's anchor)",
              len(rows) >= 1 and all(
                  isinstance(r, dict) and "walked" in r and "box" in r
                  for r in rows))
        HOST_POPEN = None


for _test in (t_show_numbers_tags_the_walk, t_show_names_labels_are_names,
              t_with_rect_in_process, t_rect_translation_gecko_origin,
              t_visible_box_culls_foreign_windows,
              t_click_number_fires_the_tag,
              t_click_number_without_session,
              t_click_garbage_takes_the_name_path,
              t_focus_change_dismisses, t_new_walk_invalidates_tags,
              t_x11_gate, t_show_failure_is_loud,
              t_dead_helper_restarts_on_next_show,
              t_numbered_clicks_share_the_tier_decision,
              t_show_numbers_trace_names_the_tags,
              t_wire_flag):
    print(f"--- {_test.__name__}")
    _test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for f in FAILS:
        print(f"  {f}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
