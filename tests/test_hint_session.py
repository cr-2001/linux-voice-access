#!/usr/bin/env python
"""tests/test_hint_session.py — the hint session on the daemon side:
`show numbers` tags the walk and draws chips, `click <number>` fires the
tagged element, `right/middle click <number>` delivers the real button at
the tag's center (VS-127), and a focus change or `hide numbers` tears the
session down.
Plus the dialogue on top of that session: a multi-match `click <name>`
numbers the candidates, a bare number word answers through the router, and
any other utterance ends it.

Run:  <venv>/bin/python tests/test_hint_session.py   (plain script, no framework)

The hub is the REAL AtspiHub over the dict-tree fake backend of
tests/test_atspi.py (plus one round trip through the real AT-SPI child
protocol over tests/fakepkg, to pin the wire rows' rects). The
overlay is the REAL OverlayHelper over the fake-Popen child of
tests/test_overlay_helper.py — no PySide6, no display. What this file owns
is the session state in executors.py: its building, its click lane, its
dismiss paths, and the X11 stack gate (AGENTS.md #7).
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import queue
import sys
import tempfile
import types
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from linux_voice_access import daemon  # noqa: E402
import linux_voice_access.executors as ex  # noqa: E402
from linux_voice_access import atspi, hints, atspi_host, identity  # noqa: E402
from linux_voice_access.grammar import load_map  # noqa: E402
from linux_voice_access.overlay_helper import OverlayHelper  # noqa: E402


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

    def __init__(
        self,
        name: str = "",
        role: str = "filler",
        actions: tuple[str, ...] = (),
        children: list = (),
        states: tuple[str, ...] = (),
        rect: tuple[int, int, int, int] | None = None,
    ):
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
        """The Selection lane (actionless rows): answer 1 — a child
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
    hub = atspi.AtspiHub(be, sleeper=lambda s: None, budget_s=10.0, runner=lambda *a, **k: None)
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
            self._out.append('{"ok":true}\n')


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
    helper = OverlayHelper(python="py", script="s.py", popener=popener, timeout=0.2)
    return helper, popener


class Cmd:
    """Duck-typed routed command, exactly the shape grammar.py hands run()."""

    def __init__(self, action: str, target: str):
        self.action = action
        self.target = target
        self.in_ = {}


def reset() -> None:
    """Module state to zero between tests (the session, the overlay and the
    hub are process singletons, like in the daemon)."""
    ex.dismiss_hint_session("test reset")
    ex.set_overlay(None)
    ex.set_overlay_allowed(True)
    ex.set_hub(None)
    ex.set_pointer_backend(None)


class Published:
    """Stands for the producer's lane in front of a bare hub: every read
    answers VALID with a freshly walked snapshot of the hub's tree, the
    way the lane would after its walk. Reads still walk NOTHING in the
    leg — this seam publishes; the leg only looks."""

    def __init__(self, hub):
        self._hub = hub

    def __getattr__(self, name):
        return getattr(self._hub, name)

    @property
    def capture_state(self):
        frames: list[dict] = []
        trace: dict = {}
        # The same key the daemon's focus reader hands the producer: app
        # and the caption KWin last pushed for the active window.
        nodes = self._hub.interactive(
            "konsole", trace=trace, active_title=identity.active_window_title(), frames=frames
        )
        return types.SimpleNamespace(
            value=atspi.AtspiValid(
                atspi.AtspiSnapshot(nodes=tuple(nodes), frames=tuple(frames), trace=trace)
            )
        )


def run(sub: str, hub, arg=None, trace=None):
    """One routed atspi command through the real executors.run. A bare
    AtspiHub gets a published capture in front of it; a wrapper that
    already publishes (RewalkHub) passes through untouched."""
    if isinstance(hub, atspi.AtspiHub):
        hub = Published(hub)
    ex.run(Cmd("atspi", sub), "konsole", arg=arg, hub=hub, trace=trace)


def shifted_env():
    """Hub + fake overlay over a frame whose AT-SPI box lies: the frame box
    sits at (45,45), the stale origin Wayland Gecko reports its element rects
    against, and `menus` is the hidden GTK menubar ghost anchored there too.
    Returns the hub and the overlay popener recorder."""
    alpha = button("alpha", (100, 180, 80, 24))
    save = button("save", (100, 140, 80, 24))
    menus = Node("File", "menu", ("Click",), rect=(45, 45, 35, 25))
    frame = Node(
        "Only window",
        "frame",
        states=("active",),
        rect=(45, 45, 620, 420),
        children=[menus, save, alpha],
    )
    hub, _backend = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, popener


def load_production_overlay():
    """The shipped scripts/overlay_qt.py module, loaded from source."""
    spec = importlib.util.spec_from_file_location(
        "overlay_qt_prod", ROOT / "scripts" / "overlay_qt.py"
    )
    overlay_qt_prod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(overlay_qt_prod)
    return overlay_qt_prod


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
    frame = Node("Only window", "frame", states=("active",), children=[two, save, alpha, ghost])
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, be, popener, {"alpha": alpha, "two": two, "save": save, "ghost": ghost}


# --- 1. show_numbers draws chips for the walk ---------------------------------


def test_show_numbers_draws_one_chip_per_taggable_element_in_walk_order():
    reset()
    hub, _be, popener, _ = tagged_env()
    tr = {}
    run("show_numbers", hub, trace=tr)
    show = popener.procs[0].requests
    assert len(show) == 1 and show[0]["op"] == "show", "the helper was started and shown to"
    got = show[0]["chips"]
    assert [c["num"] for c in got] == [1, 2, 3], (
        "one chip per taggable element, numbered in walk order"
    )
    assert all(set(c) == {"num", "label", "x", "y"} for c in got), "a chip carries label/x/y only"
    assert [(c["x"], c["y"]) for c in got] == [(100, 100), (100, 140), (100, 180)] and all(
        c["label"] == str(c["num"]) for c in got
    ), "chips sit ON their element's top-left (VS-78 owner design)"
    assert tr["verdict"] == "ONE" and tr["detail"] == "tagged 3 of 4", (
        "trace says tagged, counts only"
    )


def test_show_names_labels_each_chip_with_the_element_name_and_one_hide_phrase_dismisses_it():
    reset()
    hub, _be, popener, _ = tagged_env()
    run("show_names", hub)
    got = popener.procs[0].requests[0]["chips"]
    assert [(c["num"], c["label"]) for c in got] == [(1, "two"), (2, "save"), (3, "alpha")], (
        "names mode labels the chips with the element names"
    )
    run("hide_numbers", hub)
    assert popener.procs[0].requests[-1] == {"op": "hide"} and ex.hint_session() is None, (
        "one hide phrase dismisses the names session too"
    )


def test_the_in_process_walk_fills_rects_on_every_walk():
    """Step 1 (in-process leg): every walk fills rects through the backend's
    rect() accessor; a node whose component cannot answer stays None."""
    hub, _ = hub_for(
        app(Node("W", "frame", states=("active",), children=[button("alpha", (1, 2, 3, 4))]))
    )
    first = hub.interactive("konsole")
    again = hub.interactive("konsole")
    assert first[0].rect == (1, 2, 3, 4), "a walk fills the node's rect in-process"
    assert again[0].rect == (1, 2, 3, 4), "and so does every later walk, unasked"
    noref = hub_for(app(Node("W", "frame", states=("active",), children=[button("alpha")])))
    assert noref[0].interactive("konsole")[0].rect is None, (
        "a node with no component stays rect None"
    )


def test_show_leaves_the_walked_rects_raw_and_logs_the_missing_client_area():
    reset()
    identity.clear()
    hub, popener = shifted_env()
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[0]["chips"]
    assert [(c["x"], c["y"]) for c in chips] == [(100, 140), (100, 180)] and tr[
        "rect_translation"
    ] == {"delta": [0, 0], "frame_box": [45, 45, 620, 420], "client": None}, (
        "no geometry pushed: chips travel raw, no translation, "
        "and the box-gated menu rule still drops the ghost at the "
        "window origin"
    )
    assert "client UNSET (no SetGeometry received) -> delta (0, 0)" in err.getvalue(), (
        "the log names the missing geometry, never hides delta 0"
    )


def test_show_shifts_walked_rects_by_the_client_area_origin_minus_the_frame_box_origin():
    """Wayland Gecko reports element rects against a STALE constant window
    origin (owner run-log + probe capture 2026-12-09: chips stacked in the
    screen's top-left). show_* translate the walked rects by the KWin
    client-area origin minus the walked frame's own AT-SPI box origin
    (identity.active_window_geometry() - frame box); with no geometry pushed or no frame box
    the rects travel raw, exactly as before."""
    reset()
    identity.clear()
    hub, popener = shifted_env()
    # KWin says the window's client area starts at (350,250): delta (305,205)
    identity.push_window_geometry("350,250,620,420")
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[-1]["chips"]
    assert [(c["x"], c["y"]) for c in chips] == [(405, 345), (405, 385)], (
        "walked rects shift by KWin origin minus frame box origin"
    )
    assert tr["rect_translation"] == {
        "frame_box": [45, 45, 620, 420],
        "client": [350, 250, 620, 420],
        "delta": [305, 205],
    }, "the trace records the shift's sources"
    assert (
        "rects frame-box [45, 45, 620, 420] "
        "client [350.0, 250.0, 620.0, 420.0] -> delta (305.0, 205.0)" in err.getvalue()
    ), "the log prints both origins with the shift"
    identity.clear()


def test_a_fractional_client_origin_shifts_the_chips_by_a_fractional_delta():
    reset()
    identity.clear()
    hub, popener = shifted_env()
    # Fractional client origin, exactly what a 125%-scaled KWin sends
    # (QRectF on the device-pixel grid): the delta and the chips keep
    # their sub-pixels, which the QML delegate accepts; int parsing once
    # dropped these pushes and every class
    # of window lost its position.
    identity.push_window_geometry("350.75,250.25,620,420")
    tr = {}
    run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[-1]["chips"]
    assert [(c["x"], c["y"]) for c in chips] == [(406, 345), (406, 385)] and tr["rect_translation"][
        "delta"
    ] == [305.75, 205.25], "fractional client origin shifts chips by fractional delta"
    identity.clear()


def test_the_real_overlay_validator_draws_the_shifted_chip_payload():
    reset()
    identity.clear()
    hub, popener = shifted_env()
    identity.push_window_geometry("350.75,250.25,620,420")
    run("show_numbers", hub)
    chips = popener.procs[0].requests[-1]["chips"]
    # The regression that blanked the overlay on the owner's host
    #: the SHIFTED payload is now fed through the real
    # overlay validator — the one that refused the whole frame with
    # "chip 0 has a non-integer x". It must answer ok and paint.
    overlay_qt_prod = load_production_overlay()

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
    ans = json.loads(overlay_qt_prod.handle_line(json.dumps(popener.procs[0].requests[-1]), rec))
    assert ans.get("ok") is True and rec.shown == chips, (
        "the real overlay validator draws the shifted chips"
    )
    identity.clear()


def test_an_unreadable_frame_box_leaves_the_rects_raw_and_reports_delta_zero():
    reset()
    identity.clear()
    # a frame whose own box is unreadable: nothing anchors the shift, raw
    identity.push_window_geometry("350,250,620,420")
    hub, _ = hub_for(
        app(
            Node(
                "Only window",
                "frame",
                states=("active",),
                children=[button("save", (100, 140, 80, 24))],
            )
        )
    )
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    tr = {}
    run("show_numbers", hub, trace=tr)
    chips = popener.procs[0].requests[0]["chips"]
    assert [(c["x"], c["y"]) for c in chips] == [(100, 140)] and tr["rect_translation"][
        "delta"
    ] == [0, 0], "frame box unreadable: rects raw, trace says delta 0"
    identity.clear()


def test_rows_outside_the_picked_frames_visible_box_are_never_tagged_and_an_unknown_box_culls_nothing():
    """: elements of another window of the same app must not steal the
    tag numbers from the window the walk picked. The picked frame is the one
    the walk will really walk (states, then the KWin caption); its box
    clamps build_tags. Without a readable box nothing may be dropped."""
    reset()
    identity.clear()
    identity.push_window_title("Main")
    far = button("far", (950, 150, 80, 24))
    here = button("here", (50, 60, 80, 24))
    # two windows share the caption: the title axis walks BOTH    # ambiguity), and the picked frame — the first the caption names — is
    # what the box must tell apart
    main = Node("Main", "frame", rect=(0, 0, 400, 300), children=[here])
    other = Node("Main", "frame", rect=(900, 100, 400, 300), children=[far])
    hub, _be = hub_for(app(main, other))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub, trace=tr)
    log = err.getvalue()
    assert (
        "visible-box: Main" in log
        and sum(1 for f in tr["frames"] if f.get("picked")) == 1
        and tr["frames"][0]["name"] == "Main"
        and tr["frames"][0]["picked"] is True
    ), "the caption names the picked frame and the log says so"
    chips = popener.procs[0].requests[0]["chips"]
    assert [c["label"] for c in chips] == ["1"] and (chips[0]["x"], chips[0]["y"]) == (50, 60), (
        "rows of the other window are never tagged"
    )
    assert tr["rects"] == {
        "requested": 2,
        "with": 2,
        "outside": 1,
        "visible_box": [0, 0, 400, 300],
    }, "the trace counts what the box culled"
    run("hide_numbers", hub)
    # a picked frame with no readable box: every row stays eligible
    one = Node("Main", "frame", children=[button("here", (50, 60, 80, 24)), far])
    hub2, _ = hub_for(app(one))
    helper2, popener2 = make_overlay()
    ex.set_overlay(helper2)
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("show_numbers", hub2, trace=tr)
    assert (
        "visible-box: unknown" in err.getvalue()
        and len(popener2.procs[0].requests[0]["chips"]) == 2
        and tr["rects"]["visible_box"] is None
        and tr["rects"]["outside"] == 0
    ), "no box: the log says unknown and nothing is culled"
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
        answer = self.server.handle_request(req)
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


def test_clicking_a_number_fires_the_tagged_node_not_the_element_named_by_that_word():
    reset()
    hub, be, popener, nodes = tagged_env()
    run("show_numbers", hub)
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two", trace=tr)
    assert be.fired == [("save", 0)] and nodes["two"].fired == [], (
        "the number addressed the TAG, not the element named 'two'"
    )
    assert tr["verdict"] == "FIRED" and tr["action"] == "Press", (
        "verdict FIRED with the action named"
    )
    assert "clicked 2 'save'" in err.getvalue(), "the report line references the number"
    assert popener.procs[0].requests[-1] == {"op": "hide"} and ex.hint_session() is None, (
        "the chips came down with the session"
    )


# --- 3./4. everything else keeps today's name path ----------------------------


def test_without_a_hint_session_a_number_resolves_as_an_element_name():
    reset()
    hub, be, popener, nodes = tagged_env()
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two")
    assert be.fired == [("two", 0)] and nodes["two"].fired, (
        "no session: 'two' resolves as a NAME, as today"
    )
    assert popener.procs == [], "no overlay traffic"
    reset()
    hub2, be2 = hub_for(app(Node("W", "frame", states=("active",), children=[button("alpha")])))
    msg = raises_msg(RuntimeError, run, "click", hub2, arg="two")
    assert msg is not None and "matches that name" in msg and be2.fired == [], (
        "no session and no such name: today's no-match sentence"
    )


def test_an_unreadable_click_argument_falls_through_to_the_name_path_and_takes_the_tags_down():
    reset()
    hub, be, _, _nodes = tagged_env()
    run("show_numbers", hub)
    msg = raises_msg(RuntimeError, run, "click", hub, arg="blue")
    assert (
        msg is not None
        and msg == 'atspi: nothing clickable in konsole matches that name — say "show numbers"'
    ), "a refused decode falls through to name resolution"
    assert be.fired == [] and ex.hint_session() is None, (
        "nothing fired; the miss and its walk took the tags down"
    )
    msg = raises_msg(RuntimeError, run, "click", hub, arg="99")
    assert msg is not None and "matches that name" in msg and be.fired == [], (
        "a number past the tags takes the name path too"
    )


# --- 5. focus change dismisses -----------------------------------------------


class ButtonSeat:
    """The pointer as the buttoned click lane (VS-127) sees it: reads answer
    from a scripted position, warp moves and records, click records the
    button — the test_grid.py fake's shape on the executors' seam."""

    def __init__(self, cursor=(10.0, 10.0)):
        self.cursor = cursor
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[str, int, int]] = []
        self.fail_warp: str | None = None
        self.fail_click: str | None = None

    def read_cursor(self):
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


def test_right_click_on_a_tag_fires_the_button_at_the_chips_center_and_not_a_do_action():
    reset()
    hub, back, popener, _nodes = tagged_env()
    run("show_numbers", hub)  # tags: 1=two (100,100,80,24), 2=save, 3=alpha
    seat = ButtonSeat()
    ex.set_pointer_backend(seat)
    try:
        err = io.StringIO()
        with redirect_stderr(err):
            run("right_click", hub, arg="one")
    finally:
        ex.set_pointer_backend(None)
    assert back.fired == [], "a right click never becomes the AT-SPI doAction"
    assert seat.clicks == [("right", 140, 112)], "BTN_RIGHT at the center of tag 1's rect"
    assert seat.moves == [(140, 112), (10, 10)], "warp to the tag, then the pointer returns"
    assert "right-clicked 1 'two'" in err.getvalue(), "the report names the tag and the button"
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the chips came down with the act"
    )


def test_middle_click_on_a_tag_is_the_middle_button_and_the_number_beats_the_name():
    reset()
    hub, back, _popener, _nodes = tagged_env()
    run("show_numbers", hub)
    seat = ButtonSeat()
    ex.set_pointer_backend(seat)
    try:
        with redirect_stderr(io.StringIO()):
            run("middle_click", hub, arg="two")
    finally:
        ex.set_pointer_backend(None)
    assert back.fired == [], "no doAction on this lane, for any button"
    assert seat.clicks == [("middle", 140, 152)], (
        "'two' decoded as the tag (the same address rule the left click uses): "
        "BTN_MIDDLE at tag 2's center, the element named 'two' untouched"
    )


def test_a_destructive_tag_refuses_the_buttoned_lane_before_any_pointer_motion():
    reset()
    alpha = button("alpha", (100, 180, 80, 24))
    delete = button("Delete", (100, 100, 80, 24))
    frame = Node("Only window", "frame", states=("active",), children=[delete, alpha])
    hub, back = hub_for(app(frame))
    helper, _popener = make_overlay()
    ex.set_overlay(helper)
    run("show_numbers", hub)  # 1 = Delete, 2 = alpha
    seat = ButtonSeat()
    ex.set_pointer_backend(seat)
    try:
        msg = raises_msg(atspi.DestructiveActionError, run, "middle_click", hub, arg="one")
        assert msg is not None and "Delete" in msg, "the refusal is by name"
        assert seat.moves == [] and seat.clicks == [] and back.fired == [], (
            "refused by name: zero pointer motion, zero button events, no doAction — "
            "and the confirmation lane is closed here, so no arm either"
        )
        assert ex.hint_session() is not None, "a refused act leaves the tags up"
    finally:
        ex.set_pointer_backend(None)


def test_a_focus_change_hides_the_chips_and_stale_numbers_then_refuse_via_the_name_path():
    reset()
    hub, be, popener, _ = tagged_env()
    run("show_numbers", hub)
    err = io.StringIO()
    with redirect_stderr(err):
        ex.dismiss_hint_session("focus change")
    assert popener.procs[0].requests[-1] == {"op": "hide"}, "the chips were hidden"
    assert (
        ex.hint_session() is None and "hint session dismissed (focus change)" in err.getvalue()
    ), "the session is gone and the line names the reason"
    msg = raises_msg(RuntimeError, run, "click", hub, arg="one")
    assert msg is not None and "matches that name" in msg and be.fired == [], (
        "after the dismiss, 'click one' refuses via the name path "
        "(the stale tag 1 'two' stays unfired)"
    )


# --- 5b. any other walk invalidates the live tags ------------------------------


def test_a_new_walk_takes_the_live_tags_down_so_the_next_click_never_uses_a_stale_handle():
    reset()
    hub, be, popener, nodes = tagged_env()
    run("show_numbers", hub)
    run("list", hub)  # another walk re-keys the child's node handles
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the live tags came down with the new walk"
    )
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", hub, arg="two")
    assert be.fired == [("two", 0)] and nodes["save"].fired == [], (
        "the word now resolves as today's name path, never the stale tag"
    )


# --- 6. the X11 stack gate -----------------------------------------------------


def test_the_hint_phrases_refuse_on_x11_while_hide_stays_a_no_op_and_click_behaves_normally():
    reset()
    ex.set_overlay_allowed(False)
    try:
        hub, be, popener, _ = tagged_env()
        msg = raises_msg(RuntimeError, run, "show_numbers", hub)
        assert msg == "hint overlay is not available on X11 yet", (
            "show_numbers names the stack refusal"
        )
        msg = raises_msg(RuntimeError, run, "show_names", hub)
        assert msg == "hint overlay is not available on X11 yet", (
            "show_names refuses with the same sentence"
        )
        run("hide_numbers", hub)
        assert popener.procs == [], "hide_numbers is a silent no-op on X11"
        err = io.StringIO()
        with redirect_stderr(err):
            run("click", hub, arg="alpha")
        assert be.fired == [("alpha", 0)], (
            "the click path is untouched on X11: name resolution fires"
        )
    finally:
        ex.set_overlay_allowed(True)


# --- 7. a failing overlay is loud and leaves no session ------------------------


def test_an_overlay_that_refuses_or_cannot_start_raises_loudly_and_leaves_no_session():
    reset()
    hub, _be, _, _ = tagged_env()
    helper, _popener = make_overlay(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    ex.set_overlay(helper)
    tr = {}
    msg = raises_msg(RuntimeError, run, "show_numbers", hub, trace=tr)
    assert msg is not None and "hint overlay" in msg, (
        "an ok:false helper raises with a consumed sentence"
    )
    assert ex.hint_session() is None, "the session stayed None"
    assert tr["verdict"] == "ERROR" and "overlay" in tr["detail"], "trace records the overlay error"
    reset()
    dead = OverlayHelper(python="py", script="s.py", popener=_boom, timeout=0.2)
    ex.set_overlay(dead)
    msg = raises_msg(RuntimeError, run, "show_numbers", hub)
    assert msg is not None and "did not start" in msg and ex.hint_session() is None, (
        "a helper that cannot start raises too, no session"
    )


def _boom(argv, **kwargs):
    raise OSError("no python for the overlay")


def test_the_next_show_replaces_a_dead_overlay_helper_with_a_fresh_spawn():
    reset()
    hub, _be, popener, _ = tagged_env()
    run("show_numbers", hub)
    popener.procs[0].dead = True
    run("show_numbers", hub)
    assert (
        len(popener.procs) == 2
        and popener.procs[1].requests[-1]["op"] == "show"
        and ex.hint_session() is not None
    ), "a dead helper is replaced by a fresh spawn"
    run("hide_numbers", hub)
    assert popener.procs[1].requests[-1] == {"op": "hide"}, "hide goes to the live proc"


# --- 8.: the numbered path shares the named path's tier decision --------

# (name, role, tier, word) — one target per role per tier; the actionless
# page tabs ride the Selection lane (a tab click IS a select).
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
    # VS-80: Gecko's web-button role — the tier is the NAME's, not the
    # toolkit's: a web button arms, fires and refuses on the same ladder.
    ("open the vs80 report", "button", atspi.TIER_SAFE, ""),
    ("close the vs80 panel", "button", atspi.TIER_ARM, "close"),
    ("format the vs80 disk", "button", atspi.TIER_NEVER, "format"),
]


def tier_env():
    """One window carrying every tier matrix row as a rect-carrying element
    (button, menu item, page tab, link) + a fake overlay."""
    actions = {
        "push button": ("Press",),
        "button": ("press",),
        "menu item": ("Click",),
        "link": ("jump",),
        "page tab": (),
    }
    kids = [
        Node(name, role, actions[role], rect=(40, 40 + 30 * i, 120, 20))
        for i, (name, role, _tier, _word) in enumerate(TIER_MATRIX)
    ]
    frame = Node("Only window", "frame", states=("active",), rect=(0, 0, 400, 500), children=kids)
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, be, popener


def outcome(hub, arg):
    """One click through the real lane: (exception-or-None, trace)."""
    tr = {}
    try:
        with redirect_stderr(io.StringIO()):
            run("click", hub, arg=arg, trace=tr)
        return None, tr
    except Exception as e:
        return e, tr


def expect_verdict(tag, hub, be, exc, tr, name, tier, word):
    """The one verdict a tier demands, on either click path, with the
    Selection lane answering for actionless tabs."""
    is_tab = "tab" in name
    if tier == atspi.TIER_SAFE:
        fired_ok = (
            (be.selected == [name] and tr.get("action") == atspi.SELECTION_ACTION)
            if is_tab
            else be.fired == [(name, 0)]
        )
        assert exc is None and fired_ok, f"{tag} {name!r}: the safe target fires"
    elif tier == atspi.TIER_ARM:
        assert (
            isinstance(exc, atspi.ConfirmRequiredError)
            and exc.word == word
            and exc.node.name == name
            and tr.get("verdict") == "ARMED"
            and not be.fired
            and not be.selected
        ), f"{tag} {name!r}: the dangerous name arms, nothing fires"
    else:
        assert (
            isinstance(exc, atspi.DestructiveActionError)
            and "never-permit word" in str(exc)
            and word in str(exc)
            and tr.get("verdict") == "REFUSED"
            and not be.fired
            and not be.selected
        ), f"{tag} {name!r}: the catalog name stays refused"


def test_a_numbered_click_makes_the_same_tier_decision_as_the_named_click_for_every_role():
    """AC#2/#3/#4: role x click path x tier. Every path that
    resolves to a dangerous-NAMED element arms the lane with the
    real element and word; the never-permit catalog stays refused with no
    arm and no fire; safe targets (tabs included, via Selection) fire
    directly. The decision is the hub's single name_tier ladder — no
    second heuristic on the numbered path."""
    for path in ("named", "numbered"):
        for name, _role, tier, word in TIER_MATRIX:
            reset()
            hub, be, _popener = tier_env()
            if path == "numbered":
                run("show_numbers", hub)
                num = next(k for k, n in ex.hint_session().nodes.items() if n.name == name)
                exc, tr = outcome(hub, hints.number_to_words(num))
            else:
                exc, tr = outcome(hub, name)
            expect_verdict(path, hub, be, exc, tr, name, tier, word)
            if path == "numbered" and tier != atspi.TIER_SAFE:
                # a refusal keeps the chips up (a safer number may follow);
                # an arm takes them down — the panel replaced them and the
                # stored handle fires exactly once
                assert (ex.hint_session() is not None) == (tier == atspi.TIER_NEVER), (
                    f"numbered {name!r}: session "
                    + (
                        "stays up after the refusal"
                        if tier == atspi.TIER_NEVER
                        else "is gone once the arm is up"
                    )
                )
    # enumeration pins: the numbered set reaches every role, tabs included
    reset()
    hub, be, _popener = tier_env()
    assert "page tab" in atspi.INTERACTIVE_ROLES, (
        "the walk pools page tabs at all (INTERACTIVE_ROLES)"
    )
    run("show_numbers", hub)
    names = {n.name for n in ex.hint_session().nodes.values()}
    assert names >= {n for n, _r, _t, _w in TIER_MATRIX}, (
        "buttons, menu items, page tabs and links all get chips"
    )
    # confirm = off: an armable number fires on first contact
    # the catalog still refuses
    reset()
    hub, be, _ = tier_env()
    ex.set_confirm_enabled(False)
    try:
        run("show_numbers", hub)
        num = next(k for k, n in ex.hint_session().nodes.items() if n.name == "close account")
        exc, tr = outcome(hub, hints.number_to_words(num))
        assert (
            exc is None and be.fired == [("close account", 0)] and tr.get("verdict") == "FIRED"
        ), "confirm = off: the numbered armable fires directly"
        run("show_numbers", hub)
        num = next(k for k, n in ex.hint_session().nodes.items() if n.name == "format drive")
        exc, tr = outcome(hub, hints.number_to_words(num))
        assert isinstance(exc, atspi.DestructiveActionError), (
            "confirm = off never buys back the catalog on the numbered path"
        )
    finally:
        ex.set_confirm_enabled(True)


def test_the_show_numbers_trace_names_the_role_and_element_behind_every_chip():
    """: the capture names what each chip numbers (role + name — the
    app's words, the policy the node dump already follows), so a VM
    scenario resolves 'which number is my tab' from events.jsonl."""
    reset()
    hub, _be, _popener = tier_env()
    tr = {}
    run("show_numbers", hub, trace=tr)
    tagged = tr.get("tagged")
    assert (
        tagged is not None
        and [t["num"] for t in tagged] == list(range(1, len(TIER_MATRIX) + 1))
        and {t["name"] for t in tagged}
        >= {"vs78tab1", "vs78tab2 close window", "read more", "close the vs80 panel"}
        and next(t for t in tagged if t["name"] == "vs78tab1")["role"] == "page tab"
        and next(row for row in tagged if row["name"] == "close the vs80 panel")["role"] == "button"
    ), "the trace carries one {num, role, name} per chip, chip order"


# --- the wire rows' rects (separate popener bookkeeping) ----------------------


def test_every_wire_walk_answers_rects_and_the_frame_rows_cross_back_into_the_callers_entries():
    global HOST_POPEN
    sys.path.insert(0, str(ROOT / "tests" / "fakepkg"))
    import pyatspi

    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / "config.toml"
        cfg.write_text("[atspi]\nenabled = true\n", encoding="utf-8")
        server = atspi_host.Server(config_path=cfg, backend=atspi.PyAtspiBackend(pyatspi))
        HOST_POPEN = _HostPopen(server)
        hub = atspi.AtspiHub(config_path=cfg, popen=HOST_POPEN)
        assert hub.reason == "" and len(HOST_POPEN.requests) == 1, (
            "remote readiness starts the child"
        )
        hub.interactive("firefox")
        nodes = hub.interactive("firefox")
        interactive_requests = [
            request for request in HOST_POPEN.requests if request["op"] == "interactive"
        ]
        assert len(interactive_requests) == 2 and all(
            "with_rect" not in request for request in interactive_requests
        ), "no read asks for rects: the flag is gone and every walk carries them"
        assert len(nodes) == 3 and all(n.rect is None for n in nodes), (
            "rects come back onto the nodes (fakepy answers None)"
        )
        rows = []
        hub.interactive("firefox", frames=rows)
        assert len(rows) >= 1 and all(
            isinstance(r, dict) and "walked" in r and "box" in r for r in rows
        ), (
            "the walked frame rows cross the wire into the caller's list "
            "(VS-8: the frame box is the translation's anchor)"
        )
        HOST_POPEN = None


# --- 9.: a multi-match click becomes a number dialogue ------------------


def pick_env(*specs: tuple[str, str]):
    """Hub over one window holding the given (name, role) specs, stacked
    60 px apart with readable rects, plus a fake overlay.

    Same-name candidates must differ in ROLE: `atspi.resolve` de-duplicates
    identical name+role pairs (the same toolbar in six windows is one
    candidate), so the ambiguity a dialogue exists for is the same words on
    two different kinds of element — "OK" as a push button and as a toggle
    button, exactly the shape the named path already refuses.
    Returns hub, backend, popener, frame, nodes (walk order)."""
    nodes = [
        Node(name, role, ("Press",), rect=(100, 100 + 60 * i, 80, 24))
        for i, (name, role) in enumerate(specs)
    ]
    frame = Node("Only window", "frame", states=("active",), children=nodes)
    hub, be = hub_for(app(frame))
    helper, popener = make_overlay()
    ex.set_overlay(helper)
    return hub, be, popener, frame, nodes


class RewalkHub(Published):
    """Published, plus bookkeeping for the checks: count the capture reads
    and run a hook between two reads — how a check proves what the dialogue
    read (the chips are placed from the snapshot's rects, and a capture
    without them cannot answer a chip)."""

    def __init__(self, hub, before_rewalk=None):
        super().__init__(hub)
        self.reads: list[int] = []
        self._before_rewalk = before_rewalk

    @property
    def capture_state(self):
        if self.reads and self._before_rewalk is not None:
            self._before_rewalk()
        self.reads.append(len(self.reads) + 1)
        return super().capture_state


def test_an_ambiguous_click_chips_only_the_candidates_and_asks_for_a_number():
    """AC#1: 2..10 candidates get chips on THE CANDIDATES ONLY and a
    prompt for a number; nothing fires and the dialogue is a pick session."""
    reset()
    hub, be, popener, _, (ok_button, ok_toggle, decoy) = pick_env(
        ("OK", "push button"), ("OK", "toggle button"), ("Decoy", "push button")
    )
    rew = RewalkHub(hub)
    tr = {}
    err = io.StringIO()
    with redirect_stderr(err):
        run("click", rew, arg="ok", trace=tr)
    reqs = popener.procs[0].requests
    chips = reqs[0]["chips"]
    assert len(reqs) == 1 and reqs[0]["op"] == "show" and len(chips) == 2, (
        "the ambiguous click drew chips instead of refusing"
    )
    assert (
        [(c["num"], c["label"], c["x"], c["y"]) for c in chips]
        == [(1, "1", 100, 100), (2, "2", 100, 160)]
        and decoy.rect == (100, 220, 80, 24)
        and all(c["y"] != decoy.rect[1] for c in chips)
    ), "exactly the candidates are numbered, on their own rects"
    assert (
        be.fired == []
        and ok_button.fired == []
        and ok_toggle.fired == []
        and {k: n.node for k, n in ex.hint_session().nodes.items()} == {1: ok_button, 2: ok_toggle}
    ), "nothing fired and the chips carry the candidate nodes"
    assert ex.hint_session().mode == ex.PICK_MODE, (
        "the session is a pick session (a bare number may answer it)"
    )
    assert len(rew.reads) == 2, (
        "the named path and the dialogue each read the capture once: a read "
        "walks nothing, and the published snapshot carries the rects"
    )
    assert (
        tr["verdict"] == "AMBIG" and "2 candidates" in tr["detail"] and "session up" in tr["detail"]
    ), "the trace says AMBIG with the count and the session state"
    assert [(t["num"], t["name"], t["role"]) for t in tr["tagged"]] == [
        (1, "OK", "push button"),
        (2, "OK", "toggle button"),
    ], "the capture names what each chip numbers"
    assert "say a number" in err.getvalue() and "1 OK (push button)" in err.getvalue(), (
        "the report line prompts for a number in the app's words"
    )


def test_an_ambiguity_past_the_readability_cap_keeps_the_plain_refusal_and_spends_no_second_walk():
    """More candidates than a speaker can read (ten)
    keeps today's refusal: no chips, no session, no second walk."""
    reset()
    roles = (
        "push button",
        "toggle button",
        "check box",
        "radio button",
        "menu item",
        "link",
        "list item",
        "page tab",
        "combo box",
        "slider",
        "entry",
    )
    hub, be, popener, _, _ = pick_env(*(("OK", role) for role in roles))
    rew = RewalkHub(hub)
    tr = {}
    msg = raises_msg(RuntimeError, run, "click", rew, arg="ok", trace=tr)
    assert msg is not None and msg.startswith("atspi: that name is ambiguous (11):"), (
        "11 candidates keep today's ambiguity sentence"
    )
    assert (
        popener.procs == [] and ex.hint_session() is None and len(rew.reads) == 1 and be.fired == []
    ), "no chips, no session, and no read spent on a dialogue"
    assert tr["verdict"] == "AMBIG" and tr["detail"] == "11 candidates", (
        "the refusal still records AMBIG with the count"
    )


def test_a_rewalk_that_settles_to_one_match_fires_the_fresh_handle_instead_of_numbering():
    """The two walks can disagree (the tree changed under the first one).
    A fresh walk answering ONE element is fired by the ordinary single-match
    path — the fresh handle is the only one the child can still activate —
    and never numbered."""
    reset()
    hub, be, popener, frame, (ok_button, ok_toggle) = pick_env(
        ("OK", "push button"), ("OK", "toggle button")
    )

    def settled():
        frame.children.remove(ok_toggle)

    rew = RewalkHub(hub, before_rewalk=settled)
    tr = {}
    with redirect_stderr(io.StringIO()):
        run("click", rew, arg="ok", trace=tr)
    assert ok_button.fired == [0] and ok_toggle.fired == [] and be.fired == [("OK", 0)], (
        "the fresh single match fired, once, and the stale one did not"
    )
    assert popener.procs == [] and ex.hint_session() is None, (
        "no chips and no session for a name that stopped being ambiguous"
    )
    assert tr["verdict"] == "FIRED" and tr["action"] == "Press", (
        "the verdict is the ordinary fired one"
    )


def test_an_ambiguous_click_on_x11_keeps_the_pre_dialogue_refusal_without_chips_or_a_second_walk():
    """The stack gate (AGENTS.md #7) is a per-stack implementation, not a
    degradation: on X11 an ambiguous name behaves EXACTLY as it did before
    — the same sentence, no chips, no dialogue to be stuck in."""
    reset()
    ex.set_overlay_allowed(False)
    try:
        hub, be, popener, _, _ = pick_env(("OK", "push button"), ("OK", "toggle button"))
        rew = RewalkHub(hub)
        tr = {}
        msg = raises_msg(RuntimeError, run, "click", rew, arg="ok", trace=tr)
        assert (
            msg is not None
            and msg.startswith("atspi: that name is ambiguous (2): OK (push button @ ")
            and "OK (toggle button @ " in msg
            and msg.endswith("— name it more precisely")
        ), "X11 keeps today's ambiguity sentence unchanged"
        assert (
            popener.procs == []
            and ex.hint_session() is None
            and len(rew.reads) == 1
            and be.fired == []
        ), "X11 spends no second read, no chips and no session"
        assert tr["verdict"] == "AMBIG" and tr["detail"] == "2 candidates", (
            "the refusal records AMBIG with the count"
        )
    finally:
        ex.set_overlay_allowed(True)


def test_a_refused_dialogue_candidate_keeps_the_chips_up_so_a_safer_number_can_follow():
    """The safety ladder is the named click's, on the number path too: a
    never-permit candidate answered by number stays REFUSED with the session
    up, so the safer number can still be said afterwards."""
    reset()
    hub, be, popener, _, (fmt, backup) = pick_env(
        ("format drive", "push button"), ("backup drive", "menu item")
    )
    run("click", hub, arg="drive")
    assert ex.hint_session().mode == ex.PICK_MODE and {
        k: n.node for k, n in ex.hint_session().nodes.items()
    } == {1: fmt, 2: backup}, "the two candidates are up as 1 and 2"
    exc, tr = outcome(hub, "one")
    assert (
        isinstance(exc, atspi.DestructiveActionError)
        and "never-permit word 'format'" in str(exc)
        and tr["verdict"] == "REFUSED"
        and be.fired == []
    ), "the catalog candidate by number is refused, nothing fires"
    assert ex.hint_session() is not None and popener.procs[0].requests[-1]["op"] == "show", (
        "the chips stayed up for the safer number"
    )
    exc, tr = outcome(hub, "two")
    assert exc is None and backup.fired == [0] and fmt.fired == [] and tr["verdict"] == "FIRED", (
        "the safe number then fires exactly its candidate"
    )
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the pick took the chips down as activated"
    )


def test_a_dialogue_the_overlay_refuses_to_draw_falls_back_to_the_ambiguity_sentence():
    """A chip-less dialogue is worse than the refusal: when the overlay
    refuses to draw, the speaker hears today's ambiguity sentence, the
    session stays down, and the trace says both what was counted and why
    there are no chips."""
    reset()
    hub, be, _popener, _, _ = pick_env(("OK", "push button"), ("OK", "toggle button"))
    helper, _ = make_overlay(responder=lambda req: '{"ok":false,"error":"no screen"}\n')
    ex.set_overlay(helper)
    tr = {}
    msg = raises_msg(RuntimeError, run, "click", hub, arg="ok", trace=tr)
    assert msg is not None and msg.startswith("atspi: that name is ambiguous (2):"), (
        "a refused draw keeps today's ambiguity sentence"
    )
    assert ex.hint_session() is None and be.fired == [], "no session, nothing fired"
    assert (
        tr["verdict"] == "AMBIG"
        and tr["detail"] == "2 candidates"
        and "overlay" in tr.get("chips_error", "")
    ), "the trace keeps the refusal's count and names the chips failure"


def test_a_blocklisted_dialogue_candidate_answered_by_number_arms_the_panel_and_takes_the_chips_down():
    """A blocklist-tier candidate answered by number raises ConfirmRequiredError
    with THAT element and takes the chips down first ("armed") — the
    panel replaces them and fires the stored handle exactly once."""
    reset()
    hub, be, popener, _, (dangerous, _safe) = pick_env(
        ("close account", "push button"), ("closed issues", "menu item")
    )
    run("click", hub, arg="close")
    num = next(k for k, n in ex.hint_session().nodes.items() if n.name == "close account")
    exc, tr = outcome(hub, hints.number_to_words(num))
    assert (
        isinstance(exc, atspi.ConfirmRequiredError)
        and exc.word == "close"
        and exc.node.name == "close account"
        and exc.node.node is dangerous
        and tr["verdict"] == "ARMED"
        and be.fired == []
    ), "the armable candidate arms with its own node"
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the chips came down for the panel, with the reason"
    )
    reset()
    hub, be, popener, _, (dangerous, _safe) = pick_env(
        ("close account", "push button"), ("closed issues", "menu item")
    )
    ex.set_confirm_enabled(False)
    try:
        run("click", hub, arg="close")
        exc, tr = outcome(hub, "one")
        assert exc is None and dangerous.fired == [0] and tr["verdict"] == "FIRED", (
            "confirm = off: the armable candidate fires on first contact"
        )
    finally:
        ex.set_confirm_enabled(True)


# --- the daemon route for the dialogue (bare numbers, other utterances) ------

MAP = """\
version = 1

[[command]]
say = "click"
action = "atspi"
target = "click"
args = true

[[command]]
say = "show numbers"
action = "atspi"
target = "show_numbers"

[[command]]
say = "hide numbers"
action = "atspi"
target = "hide_numbers"
"""


def loaded_map(body: str = MAP):
    """The map loaded for real, audit file included (load_map refuses bytes
    it cannot match, so the reviewed-row route is what gets tested)."""
    d = Path(tempfile.mkdtemp())
    path = d / "commands.toml"
    path.write_text(body, encoding="utf-8")
    (d / "SHA256SUMS").write_text(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  commands.toml\n", encoding="utf-8"
    )
    return load_map(path)


class StubConfirm:
    """The gate surface deliver uses: no arm is ever live, and every
    requested arm is recorded (the panel itself is test_confirm's lane)."""

    def __init__(self) -> None:
        self.armed: list[dict] = []

    def handle_utterance(self, text):
        return None

    def arm(self, **kwargs):
        self.armed.append(kwargs)


@contextlib.contextmanager
def patched(**attrs):
    """Set module attributes (daemon.paste_text, ...) and put them back."""
    saved = {}
    for name, value in attrs.items():
        module, attr = name.rsplit(".", 1)
        obj = sys.modules[module]
        saved[(obj, attr)] = getattr(obj, attr)
        setattr(obj, attr, value)
    try:
        yield
    finally:
        for (obj, attr), value in saved.items():
            setattr(obj, attr, value)


def dialogue_env(*specs: tuple[str, str], confirm_gate=None):
    """The whole route for one utterance: a pick-capable tree, the fake
    overlay, and the daemon's deliver() on the REAL executors lane (the hub
    is the module singleton, as in the daemon). Returns deliver, popener,
    backend, nodes, and the logged lines / pasted text of `say()`."""
    hub, be, popener, _, nodes = pick_env(
        *specs or [("OK", "push button"), ("OK", "toggle button")]
    )
    ex.set_hub(Published(hub))  # the module singleton, as in the daemon, with
    # a published capture in front of it: the legs read VALID, never PENDING
    gate = StubConfirm() if confirm_gate else None
    deliver = daemon.make_deliver(loaded_map(), 750, "ctrl+v", {}, confirm_gate=gate)
    log: list[str] = []
    pasted: list[str] = []

    def say(*phrases: str) -> None:
        err = io.StringIO()
        with (
            patched(
                **{
                    "linux_voice_access.daemon.paste_text": lambda text, **kw: pasted.append(text),
                    "linux_voice_access.daemon.focused_window_class": lambda: "konsole",
                }
            ),
            redirect_stderr(err),
        ):
            for phrase in phrases:
                deliver(phrase)
        log.append(err.getvalue())

    return deliver, popener, be, nodes, say, log, pasted, gate


def test_a_bare_number_word_fires_the_dialogue_candidate_under_that_chip_once():
    """AC#2 through the router: the utterance is exactly the word "two", the
    candidate under that chip fires once, the chips come down, and the route
    is the map's own `click` row (so the tier ladder and the reporting are
    the named click's)."""
    reset()
    _deliver, popener, be, (ok_button, ok_toggle), say, log, pasted, _ = dialogue_env()
    say("click ok")
    assert ex.hint_session() is not None and len(popener.procs[0].requests[0]["chips"]) == 2, (
        "the dialogue is up before the answer"
    )
    say("two")
    assert be.fired == [("OK", 0)] and ok_toggle.fired == [0] and ok_button.fired == [], (
        "the number word fired exactly its candidate, once"
    )
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the chips came down with the pick"
    )
    assert "command 'click' -> atspi click" in log[-1] and pasted == [], (
        "the answer routed as the map's click command and was not pasted"
    )
    assert "clicked 2 'OK' (toggle button)" in log[-1], (
        "the report line is the click's own, naming the element"
    )


def test_a_dialogue_number_arms_the_confirm_panel_with_the_stored_element():
    """The dialogue hands a blocklist candidate to the lane through the
    router, not just the executor: the number arms the panel with THAT
    element, and the stored handle is what the confirmation fires."""
    reset()
    _deliver, popener, be, (dangerous, safe), say, _log, _pasted, gate = dialogue_env(
        ("close account", "push button"), ("closed issues", "menu item"), confirm_gate=True
    )
    say("click close")
    assert len(popener.procs) == 1 and ex.hint_session().mode == ex.PICK_MODE, (
        "both candidates are up"
    )
    say("one")
    assert (
        len(gate.armed) == 1
        and gate.armed[0]["kind"] == "click"
        and gate.armed[0]["label"] == "close"
        and be.fired == []
    ), "the armable candidate armed the panel, nothing fired"
    assert ex.hint_session() is None and popener.procs[0].requests[-1] == {"op": "hide"}, (
        "the chips came down for the panel"
    )
    gate.armed[0]["fire"]()
    assert dangerous.fired == [0] and safe.fired == [] and be.fired == [("close account", 0)], (
        "the confirmation fires the stored element exactly once"
    )


def test_any_other_utterance_dismisses_the_dialogue_before_it_takes_its_ordinary_route():
    """AC#3: anything that is not a number ends the dialogue — the chips come
    down with the reason, and the utterance then takes its ordinary route.
    The line never carries what was said (AGENTS.md #3)."""
    reset()
    _deliver, popener, be, _, say, log, pasted, _ = dialogue_env()
    say("click ok")
    assert ex.hint_session() is not None, "dialogue up"
    say("open the pod bay doors")
    assert (
        ex.hint_session() is None
        and popener.procs[0].requests[-1] == {"op": "hide"}
        and "hint session dismissed (another utterance)" in log[-1]
    ), "the chips came down before the utterance routed"
    assert pasted == ["open the pod bay doors"] and be.fired == [], (
        "the utterance then took the dictation route as usual"
    )
    assert "pod bay" not in log[-1].split("dismissed")[0], (
        "nothing in the log repeats the utterance"
    )


def test_a_show_numbers_session_treats_a_bare_number_as_prose_and_only_click_addresses_it():
    """Only the dialogue accepts a bare number. A `show numbers` session
    keeps 's rule: the number is prose, the session stays up, and
    `click <number>` remains the only numbered address there."""
    reset()
    _deliver, _popener, be, _, say, _log, pasted, _ = dialogue_env()
    say("show numbers")
    assert ex.hint_session() is not None and ex.hint_session().mode == "numbers", (
        "a show session is up, and it is not a pick session"
    )
    say("two")
    assert pasted == ["two"] and ex.hint_session() is not None and be.fired == [], (
        "the bare number stayed prose, the session and chips stayed up"
    )
    say("click two")
    assert be.fired == [("OK", 0)] and ex.hint_session() is None, (
        "the addressed form still fires it"
    )
