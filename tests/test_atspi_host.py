#!/usr/bin/env python
"""tests/test_atspi_host.py — the AT-SPI child process (crash isolation).

Run:  <venv>/bin/python tests/test_atspi_host.py   (plain script, no framework)

Why this exists: libatspi 2.58.9 aborts the owner's daemon — double-free SIGABRT
in `_atspi_dbus_handle_event` while a walk read a role name (host core dump
2026-11-28) — and no `try` in Python can catch a native abort. So the client
library moved into a child process, `src/voicectl/atspi_host.py`, and
`AtspiHub` talks to it over JSON lines. These checks cover both sides of that
pipe:

  1. the protocol, in one process: a fake Popen hands each request to the real
     `atspi_host.Server` over the fake pyatspi in tests/fakepkg, so the round
     trip, the node-id map, the trace passthrough and the blocklist refusal are
     all shipped code at both ends;
  2. crash handling: a helper lost mid-request is restarted once and the
     request still succeeds; one that hangs is killed, restarted and reported;
     the restart error is named once per 30 s; a helper with no client library
     is not respawned;
  3. a REAL subprocess smoke test: `sys.executable -m voicectl.atspi_host` with
     PYTHONPATH at src + tests/fakepkg — ping, walk, activate, then kill the
     child and ask again, which is the crash case with a real process.

Nothing here needs a display, an accessibility bus or a native library.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import queue
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "fakepkg"))

import pyatspi                                  # tests/fakepkg: the stand-in
from voicectl import atspi, atspi_host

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


# --- the fake child -----------------------------------------------------------

class _Stdin:
    def __init__(self, proc):
        self._proc = proc

    def write(self, line):
        self._proc.receive(line)

    def flush(self):
        pass


class _Stdout:
    """Response lines, yielded as they appear; ends when the process stops (the
    channel reads this in its own thread)."""

    def __init__(self, proc):
        self._proc = proc

    def __iter__(self):
        while True:
            line = self._proc.out.get()
            if line is None:
                return
            yield line


class FakeProc:
    """One `python -m voicectl.atspi_host`, answering from the real Server.

    `mode` picks the misbehaviour: "ok" answers, "die_on_walk" aborts (signal 6)
    on anything but the ping, "hang" takes the request and never answers."""

    def __init__(self, server, mode: str = "ok") -> None:
        self.server, self.mode = server, mode
        self.out: queue.Queue = queue.Queue()
        self.stdin, self.stdout = _Stdin(self), _Stdout(self)
        self.rc: int | None = None
        self.requests: list[dict] = []
        self.stopped = False

    # the Popen surface the channel uses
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
            self.stopped = True
            self.out.put(None)

    def receive(self, line: str) -> None:
        req = json.loads(line)
        self.requests.append(req)
        if self.mode == "hang":
            return
        if self.mode == "die_on_walk" and req.get("op") != "ping":
            self.stop(-6)
            return
        answer = self.server.handle(req)
        answer["id"] = req.get("id")
        self.out.put(json.dumps(answer) + "\n")


class FakePopen:
    """The spawn seam: hands out one FakeProc per start, with one mode each."""

    def __init__(self, server, modes=("ok",)) -> None:
        self.server, self.modes = server, list(modes)
        self.procs: list[FakeProc] = []
        self.argvs: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        self.argvs.append(list(argv))
        mode = self.modes[min(len(self.procs), len(self.modes) - 1)]
        proc = FakeProc(self.server, mode)
        self.procs.append(proc)
        return proc


# --- the fixture --------------------------------------------------------------

def temp_config() -> tuple[tempfile.TemporaryDirectory, Path]:
    """A [atspi] table of our own, so no repo config can change these answers."""
    d = tempfile.TemporaryDirectory(prefix="voicectl-host-")
    path = Path(d.name) / "config.toml"
    path.write_text('[atspi]\nenabled = true\n', encoding="utf-8")
    return d, path


def hub_with(modes=("ok",), **kwargs):
    """A remote-mode hub whose child is a fake Popen over the real Server."""
    d, cfg = temp_config()
    server = atspi_host.Server(config_path=cfg,
                               backend=atspi.PyAtspiBackend(pyatspi))
    factory = FakePopen(server, modes)
    hub = atspi.AtspiHub(config_path=cfg, popen=factory, **kwargs)
    return hub, factory, (d, cfg, server)


def named(nodes, name):
    return next(n for n in nodes if n.name == name)


# --- 1. the protocol ----------------------------------------------------------

def t_protocol_round_trip():
    """A walk over the pipe returns the same elements, the same trace, and node
    ids the activation can point at."""
    hub, factory, keep = hub_with()
    check("startup readiness starts the helper and pings it",
          hub.reason == "" and len(factory.procs) == 1
          and [r["op"] for r in factory.procs[0].requests] == ["ping"])
    tr: dict = {}
    nodes = hub.interactive("firefox", trace=tr)
    check("the walk crosses the pipe as plain data",
          [n.name for n in nodes] == ["Home", "Page One", "Delete profile"])
    check("the client's UINode carries a node id instead of a live handle",
          all(isinstance(n.node, int) for n in nodes)
          and named(nodes, "Home").role == "push button"
          and named(nodes, "Page One").frame.startswith("Fake — Mozilla Firefox|"))
    check("the frame rule still runs inside the helper (active frame walked)",
          [(r["name"], r["walked"], r["reason"]) for r in tr["frames"]]
          == [("Fake — Mozilla Firefox", True, "active-state")])
    check("the trace arrives with the shape the capture already writes",
          {"identity", "candidates", "frames", "picked_frame", "walked",
           "nodes", "truncated", "ms", "states_api", "helper_ms",
           "helper_restarts"} <= set(tr)
          and tr["identity"] == "firefox" and tr["walked"] == 6
          and tr["helper_restarts"] == 0)
    check("and it names the state-constant namespace it used",
          tr["states_api"] == "pyatspi")
    check("the capture rows keep the probe's dump schema, wire fields aside",
          {"app", "frame", "name", "role", "actions", "states", "path"}
          == set(tr["nodes"][0]) and len(tr["nodes"]) == 3)
    probe = atspi_host.Server(config_path=keep[1],
                              backend=atspi.PyAtspiBackend(pyatspi))
    answer = probe.handle({"op": "interactive", "app": "firefox"})
    check("while the wire rows carry the node id an activation points at",
          all("id" in row for row in answer["nodes"])
          and len(answer["nodes"]) == 3)
    fired = hub.activate(named(nodes, "Home"), verb="click")
    check("activation travels as an id and comes back as the action fired",
          fired == "Press"
          and pyatspi.DO_ACTION_LOG == [("Home", 0)]
          and factory.procs[0].requests[-1]["op"] == "activate"
          and factory.procs[0].requests[-1]["verb"] == "click")
    check("a node with no focus path reports False over the wire too",
          hub.focus(named(nodes, "Home")) is False)
    check("`what can I click` still lists from the walked data",
          len(hub.describe(nodes)[0]) == 3)
    pyatspi.DO_ACTION_LOG.clear()


def t_with_rect_over_the_wire():
    """VS-8.2: `with_rect` adds `rect` to every row — the hint overlay
    places its numbered tags from it — and without the flag rows stay
    exactly as they were."""
    _hub, _factory, keep = hub_with()
    probe = atspi_host.Server(config_path=keep[1],
                              backend=atspi.PyAtspiBackend(pyatspi))
    plain = probe.handle({"op": "interactive", "app": "firefox"})
    tagged = probe.handle({"op": "interactive", "app": "firefox",
                           "with_rect": True})
    check("a plain row still carries no rect",
          all("rect" not in row for row in plain["nodes"]))
    check("with_rect adds the key to every row",
          all("rect" in row for row in tagged["nodes"]))
    check("a toolkit with no Component answers None, never a guess",
          all(row["rect"] is None for row in tagged["nodes"]))


def t_destructive_refusal_over_the_wire():
    """The blocklist refuses in the helper, and the client still raises the
    exception executors catch — with the element's name in it."""
    hub, factory, keep = hub_with()
    nodes = hub.interactive("firefox")
    danger = named(nodes, "Delete profile")
    msg = raises_msg(atspi.DestructiveActionError, hub.activate, danger,
                     verb="click")
    check("the refusal crosses the wire as DestructiveActionError",
          msg is not None and "Delete profile" in msg)
    check("and nothing was fired", pyatspi.DO_ACTION_LOG == [])
    answer = factory.procs[0].server.handle({"op": "activate", "node": danger.node})
    check("the wire form of the refusal is the documented one",
          answer["error"] == "DestructiveActionError:Delete profile"
          and "blocklist" in answer["detail"])


def t_selection_over_the_wire():
    """VS-25 increment 1: a named file row with no Action interface is
    activated inside the helper through its list's own Selection interface,
    and the wire answer carries the pseudo-action name and the index it
    selected — the same judgement as the in-process hub, one fired thing.
    Increment 2 (VS-25.1): the `selection-count` op reads that list's
    nSelectedChildren back over the same pipe, int or honest null."""
    real = pyatspi.Registry.getDesktop
    pyatspi.Registry.getDesktop = lambda index=0: pyatspi.DOLPHIN_DESKTOP
    try:
        hub, factory, keep = hub_with()
        nodes = hub.interactive("dolphin")
        row = named(nodes, "notes.txt")
        fired = hub.activate(row, verb="click")
        check("the actionless row answers with the selection lane",
              fired == "Selection"
              and pyatspi.SELECT_LOG == [("notes.txt", 1)]
              and pyatspi.DO_ACTION_LOG == []
              and pyatspi.FILE_VIEW.selected == [pyatspi.ROW_NOTES])
        answer = factory.procs[0].server.handle({"op": "activate",
                                                 "node": row.node})
        check("the wire form of the selection activation is the documented one",
              answer["ok"] is True and answer["action"] == "Selection"
              and answer["index"] == 1)

        # VS-25.1: the selection-count readback crosses the same pipe,
        # as an int or an honest null — the Return gate's only evidence.
        check("the client reads the parent list's count over the pipe",
              hub.selection_state(row) == 1)
        wire_req = factory.procs[0].requests[-1]
        check("the request is the pinned op, addressed by node id",
              wire_req["op"] == "selection-count"
              and wire_req["node"] == row.node)
        check("the Server answers the stored node's parent, int-shaped",
              factory.procs[0].server.handle(
                  {"op": "selection-count", "node": row.node})
              == {"ok": True, "count": 1})
        saved_sel = pyatspi.FILE_VIEW.selected
        pyatspi.FILE_VIEW.selected = None   # the list stops answering
        try:
            check("an unreadable parent crosses as null — never a guessed 1",
                  hub.selection_state(row) is None
                  and factory.procs[0].server.handle(
                      {"op": "selection-count", "node": row.node})["count"]
                  is None)
        finally:
            pyatspi.FILE_VIEW.selected = saved_sel
        check("a stale node id is refused on the new op too",
              factory.procs[0].server.handle(
                  {"op": "selection-count", "node": 9999})["error"]
              == "unknown node id")
    finally:
        pyatspi.Registry.getDesktop = real
        pyatspi.SELECT_LOG.clear()
        pyatspi.FILE_VIEW.selected.clear()


def t_unknown_node_id():
    """A node id from a helper that has since been restarted or re-walked is
    refused, not guessed at."""
    hub, factory, keep = hub_with()
    node = named(hub.interactive("firefox"), "Home")
    factory.procs[0].server.refs.clear()
    msg = raises_msg(RuntimeError, hub.activate, node, verb="click")
    check("a stale node id raises with the helper's reason",
          msg is not None and "restarted or re-walked" in msg)
    check("and the wire error names the condition",
          factory.procs[0].server.handle({"op": "activate",
                                          "node": node.node})["error"]
          == "unknown node id")


def t_enable_enabled_over_the_wire():
    """Startup hands the IsEnabled write to the child, because the child owns
    the bus connection."""
    hub, factory, keep = hub_with()
    calls: list[int] = []
    real = atspi_host.enable_accessibility
    atspi_host.enable_accessibility = lambda runner=None: calls.append(1)
    try:
        hub.ensure_enabled()
        check("the write is asked for in the child", calls == [1]
              and factory.procs[0].requests[-1]["op"] == "ensure_enabled")
    finally:
        atspi_host.enable_accessibility = real
    d, cfg = temp_config()
    cfg.write_text('[atspi]\nenabled = false\n', encoding="utf-8")
    calls.clear()
    off = atspi.AtspiHub(config_path=cfg, popen=FakePopen(
        atspi_host.Server(config_path=cfg, backend=atspi.PyAtspiBackend(pyatspi))))
    off.ensure_enabled()
    check("disabled in config means no child is started at all",
          calls == [] and off._helper is None)


# --- 2. crash handling --------------------------------------------------------

def t_helper_dies_mid_request():
    """The crash case: the child aborts while answering. The hub notices,
    restarts once, and the utterance still gets its tree."""
    hub, factory, keep = hub_with(("die_on_walk", "ok"))
    check("the ping finds a healthy child", hub.reason == "")
    tr: dict = {}
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        nodes = hub.interactive("firefox", trace=tr)
    check("the crash itself is one visible line naming the signal",
          "died on signal 6" in err.getvalue()
          and err.getvalue().count("restarting it") == 1)
    check("a helper lost mid-request is restarted once",
          hub._helper_restarts == 1 and len(factory.procs) == 2)
    check("the dead one was killed and the request retried on the new one",
          factory.procs[0].stopped and [n.name for n in nodes]
          == ["Home", "Page One", "Delete profile"])
    check("the capture records the restart", tr["helper_restarts"] == 1)
    fired = hub.activate(named(nodes, "Home"))
    check("so activation works against the restarted helper",
          fired == "Press")
    pyatspi.DO_ACTION_LOG.clear()


def t_helper_hangs_is_killed_and_reported():
    """A helper stuck in native code is not waited on forever: the request
    times out, the child is killed, and the failure is reported honestly."""
    hub, factory, keep = hub_with(("hang", "hang"), helper_timeout_s=0.2)
    tr: dict = {}
    check("a hung helper yields no elements, not a hung daemon",
          hub.interactive("firefox", trace=tr) == [])
    check("the hung child was killed", factory.procs[0].stopped
          and factory.procs[0].rc in (-15, -9))
    check("the trace says so, with the timeout in it",
          "within 0.2 s" in tr.get("helper_error", "")
          and hub._helper_restarts == 1)
    first = raises_msg(RuntimeError, hub.activate,
                       atspi.UINode(name="Home", role="push button",
                                    actions=("Press",), path="p", node=1))
    check("activation names the restart", first == atspi.HELPER_RESTARTED)
    second = raises_msg(RuntimeError, hub.activate,
                        atspi.UINode(name="Home", role="push button",
                                     actions=("Press",), path="p", node=1))
    check("and does not repeat it every utterance",
          second == atspi.HELPER_UNAVAILABLE)
    check("reason reports the helper rather than claiming success",
          "helper" in hub.reason)


def t_helper_restart_gate_uses_wall_clock():
    """The 30 s gate is a rate, not a one-shot: after the window the restart is
    named again."""
    hub, factory, keep = hub_with(("hang", "hang"), helper_timeout_s=0.1)
    node = atspi.UINode(name="Home", role="push button", actions=("Press",),
                        path="p", node=1)
    hub._helper_reported = time.monotonic()
    check("inside the window the message is the quiet one",
          raises_msg(RuntimeError, hub.activate, node)
          == atspi.HELPER_UNAVAILABLE)
    hub._helper_reported = time.monotonic() - atspi.HELPER_RESTART_REPORT_S
    check("once the window passes, the restart is named again",
          raises_msg(RuntimeError, hub.activate, node)
          == atspi.HELPER_RESTARTED)


def t_helper_without_a_client_is_not_respawned():
    """A box with no AT-SPI library: the child answers once, and the hub stops
    spawning it instead of failing per utterance."""
    real = atspi_host.make_backend
    atspi_host.make_backend = lambda: None
    try:
        d, cfg = temp_config()
        server = atspi_host.Server(config_path=cfg, backend=None)
        f2 = FakePopen(server)
        hub2 = atspi.AtspiHub(config_path=cfg, popen=f2)
        why = hub2.reason
        check("the reason comes from inside the child",
              why == atspi.NO_CLIENT_REASON)
        check("and is asked once, not re-spawned per utterance",
              hub2.reason == why and len(f2.procs) == 1)
        check("so the walk does not even try", hub2.interactive("firefox") == [])
    finally:
        atspi_host.make_backend = real
        d.cleanup()


def t_argv_names_the_helper_and_the_config():
    """The spawn line is what makes the child inherit this interpreter."""
    hub, factory, keep = hub_with()
    check("readiness is what spawns it", hub.reason == "")
    argv = factory.argvs[0]
    check("the child is this interpreter running voicectl.atspi_host",
          argv[0] == sys.executable and argv[1:3] == ["-m", "voicectl.atspi_host"])
    check("and it is given the same [atspi] table the daemon read",
          argv[3:5] == ["--config", str(keep[1])])


# --- 3. the real child process ------------------------------------------------

def t_real_subprocess_smoke():
    """End-to-end with a real process: spawn, ping, walk, activate, then kill
    it and ask again — the crash case, with no fake in sight."""
    if not Path(sys.executable).exists():
        check("real subprocess smoke test SKIPPED (no sys.executable)", True)
        return
    d, cfg = temp_config()
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "src"), str(ROOT / "tests" / "fakepkg")]
        + ([old] if old else []))
    try:
        hub = atspi.AtspiHub(config_path=cfg)
        started = time.monotonic()
        check("a real helper answers the readiness ping",
              hub.reason == "" and time.monotonic() - started < 10)
        tr: dict = {}
        nodes = hub.interactive("firefox", trace=tr)
        check("the real child walked the fake tree",
              [n.name for n in nodes] == ["Home", "Page One", "Delete profile"]
              and tr["walked"] == 6 and tr["helper_restarts"] == 0)
        check("the real child reports its own state-constant namespace",
              tr["states_api"] == "pyatspi" and tr["helper_ms"] >= 0)
        check("and the real activation fired in it",
              hub.activate(named(nodes, "Home"), verb="click") == "Press")
        proc = hub._helper._proc
        pid_alive = proc.poll() is None
        proc.kill()
        nodes2 = hub.interactive("firefox")
        check("killing the child is survivable: the next walk restarts it",
              pid_alive and [n.name for n in nodes2]
              == ["Home", "Page One", "Delete profile"]
              and hub._helper._proc is not proc
              and hub._helper._proc.poll() is None)
        second = hub._helper._proc
        hub._helper.stop()
        check("stopping it leaves nothing behind",
              hub._helper._proc is None and second.poll() is not None)
    finally:
        if old is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old
        d.cleanup()


def t_active_title_over_the_wire():
    """VS-43 across the pipe: the caption the daemon holds travels down, the
    window rows the helper decided travel back, and a caption that names
    nothing is re-read once and the walk asked for again — with the child, not
    the daemon, holding the tree."""
    real_registry = pyatspi.Registry

    def frame(title: str, label: str):
        # Gecko on this box: a frame with no state set at all — nothing for the
        # toolkit rule to bite on, which is why the caption is needed.
        return pyatspi.Accessible(title, "frame", children=[
            pyatspi.Accessible(label, "push button", ("Press",))])

    class TwoWindows:
        @staticmethod
        def getDesktop(index=0):
            return pyatspi.Accessible("", "desktop", children=[
                pyatspi.Accessible("firefox", "application", children=[
                    frame("Probe Item - Wikipedia — Mozilla Firefox", "Open menu"),
                    frame("Cat - Wikipedia — Mozilla Firefox", "Close tab")])])

    pyatspi.Registry = TwoWindows
    try:
        hub, factory, keep = hub_with(
            title_refresher=lambda: "Cat - Wikipedia — Mozilla Firefox")
        tr: dict = {}
        nodes = hub.interactive("firefox", trace=tr,
                                active_title="A page that has since loaded")
        walks = [r for r in factory.procs[0].requests
                 if r["op"] == "interactive"]
        check("the walk request carries the caption the daemon holds",
              [r.get("active_title") for r in walks]
              == ["A page that has since loaded",
                  "Cat - Wikipedia — Mozilla Firefox"])
        check("a caption naming no window is re-read once and the walk asked "
              "for again", len(walks) == 2)
        check("only the window the fresh caption names is walked, in the child",
              [n.name for n in nodes] == ["Close tab"])
        check("the capture says the retry happened and what the child picked",
              tr["title_refreshed"] is True
              and [(r["name"], r["walked"], r["title"]) for r in tr["frames"]]
              == [("Cat - Wikipedia — Mozilla Firefox", True, "matched"),
                  ("Probe Item - Wikipedia — Mozilla Firefox", False, "matched")])
        answer = atspi_host.Server(
            config_path=keep[1],
            backend=atspi.PyAtspiBackend(pyatspi)).handle(
                {"op": "interactive", "app": "firefox",
                 "active_title": "Probe Item - Wikipedia — Mozilla Firefox"})
        check("an untraced walk still answers with the window rows — the "
              "client's no-match cue",
              [(r["name"], r["walked"], r["reason"]) for r in answer["frames"]]
              == [("Probe Item - Wikipedia — Mozilla Firefox", True,
                   "active-title"),
                  ("Cat - Wikipedia — Mozilla Firefox", False, "background")])
    finally:
        pyatspi.Registry = real_registry


def t_docs_over_the_wire():
    """VS-44 across the pipe: the page identity the CHILD reads ships inside
    the trace the client captures — and a mapping-shaped GetAttributes (what a
    pyatspi build that hands back a dict gives) keeps its values on the way."""
    real_registry = pyatspi.Registry
    doc = pyatspi.Accessible("Web Content", "document web",
                             children=[pyatspi.Accessible(
                                 "Open menu", "push button", ("Press",))])
    doc.getAttributes = lambda: {"url":
                                 "https://example.org/wiki/Probe_Item"}
    page = pyatspi.Accessible("Probe Item - Mozilla Firefox", "frame",
                              states=("active", "showing"), children=[doc])

    class OneDocument:
        @staticmethod
        def getDesktop(index=0):
            return pyatspi.Accessible("", "desktop", children=[
                pyatspi.Accessible("firefox", "application", children=[page])])

    pyatspi.Registry = OneDocument
    try:
        hub, factory, keep = hub_with()
        tr: dict = {}
        nodes = hub.interactive("firefox", trace=tr)
        check("the child's document rows arrive in the client's trace",
              tr["docs"] == [{"role": "document web", "name": "Web Content",
                              "uri": "https://example.org/wiki/Probe_Item"}])
        check("and the walk still returns its elements",
              [n.name for n in nodes] == ["Open menu"])
    finally:
        pyatspi.Registry = real_registry


# --- runner ------------------------------------------------------------------

for _test in (t_protocol_round_trip, t_with_rect_over_the_wire,
              t_destructive_refusal_over_the_wire,
              t_selection_over_the_wire,
              t_unknown_node_id, t_enable_enabled_over_the_wire,
              t_active_title_over_the_wire, t_docs_over_the_wire,
              t_helper_dies_mid_request, t_helper_hangs_is_killed_and_reported,
              t_helper_restart_gate_uses_wall_clock,
              t_helper_without_a_client_is_not_respawned,
              t_argv_names_the_helper_and_the_config,
              t_real_subprocess_smoke):
    print(f"--- {_test.__name__}")
    _test()

if FAILS:
    print(f"\n{len(FAILS)} CHECK(S) FAILED:")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("\nALL CHECKS PASSED")
