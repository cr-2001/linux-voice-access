#!/usr/bin/env python
"""tests/test_overlay_qt.py — the hint overlay helper process (VS-8).

Run:  <venv>/bin/python tests/test_overlay_qt.py   (plain script, no framework)

`scripts/overlay_qt.py` is the Qt half of the hint session: it answers the
JSON-line protocol that `voicectl.overlay_helper` speaks and paints chips on a
layer-shell surface. Nothing here needs PySide6 or a display, because the
protocol layer (`handle_line`) is kept apart from the Qt engine on purpose: the
checks below cover the answers the daemon waits for, the fact that a malformed
request is answered instead of fatal, the surface contract in
`overlay_hints.qml` (input-transparent, overlay layer, no exclusive zone), and
— only where PySide6 and a display exist — one real helper round trip.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAY_PY = SCRIPTS / "overlay_qt.py"
OVERLAY_QML = SCRIPTS / "overlay_hints.qml"

sys.path.insert(0, str(SCRIPTS))

from overlay_qt import QtEngine, handle_line  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    if not cond:
        FAILS.append(name)
    print(f"  {'ok' if cond else 'FAIL'}  {name}")


class FakeEngine:
    """Records what the protocol asked the overlay to do."""

    def __init__(self, raise_on: str | None = None) -> None:
        self.calls: list[tuple] = []
        self.shows: list[list[dict]] = []
        self._raise_on = raise_on

    def show(self, chips: list[dict]) -> None:
        if self._raise_on == "show":
            raise RuntimeError("compositor said no")
        self.shows.append(chips)
        self.calls.append(("show", chips))

    def hide(self) -> None:
        if self._raise_on == "hide":
            raise RuntimeError("compositor said no")
        self.calls.append(("hide",))

    def quit(self) -> None:
        self.calls.append(("quit",))


def answer(line: str, engine: Any = None) -> dict:
    """One request line through handle_line, parsed back into a dict."""
    raw = handle_line(line, engine if engine is not None else FakeEngine())
    if not raw:
        return {"ok": False, "error": "<no answer>"}
    try:
        return json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "<answer is not json>"}


def request(**fields: Any) -> str:
    return json.dumps(fields)


CHIPS = [{"num": 1, "label": "1", "x": 100, "y": 176},
         {"num": 2, "label": "Save", "x": 40, "y": 300}]


# --- the protocol -----------------------------------------------------------

def t_show_records_exact_chips():
    engine = FakeEngine()
    got = answer(request(op="show", chips=CHIPS), engine)
    check("show answers {\"ok\":true}", got == {"ok": True})
    check("show hands over the chips unchanged", engine.shows == [CHIPS])
    check("chip order survives", [c["num"] for c in engine.shows[0]] == [1, 2])
    empty = answer(request(op="show", chips=[]), engine)
    check("show of no chips answers ok", empty == {"ok": True})
    check("show of no chips reaches the engine", engine.calls[-1] == ("show", []))


def t_hide_and_quit_dispatch():
    engine = FakeEngine()
    check("hide answers ok", answer(request(op="hide"), engine) == {"ok": True})
    check("hide reaches the engine", engine.calls == [("hide",)])
    check("quit answers ok", answer(request(op="quit"), engine) == {"ok": True})
    check("quit reaches the engine", engine.calls[-1] == ("quit",))


def t_garbage_line_is_answered_not_fatal():
    engine = FakeEngine()
    got = handle_line("show numbers", engine)
    parsed = json.loads(got)
    check("garbage answers exactly one line", "\n" not in got.strip())
    check("garbage answers ok:false", parsed.get("ok") is False)
    check("garbage names the problem", "bad json" in parsed.get("error", ""))
    check("garbage did not reach the engine", engine.calls == [])
    check("next good request still answered",
          answer(request(op="hide"), engine) == {"ok": True})
    check("next good request reached the engine", engine.calls == [("hide",)])


def t_bad_requests_name_their_problem():
    cases = [
        (request(op="wobble"), "wobble", "unknown op names the op"),
        (json.dumps(["op", "hide"]), "not a JSON object", "array rejected"),
        (json.dumps({"chips": CHIPS}), "no op", "missing op named"),
        (request(op="show"), "chips list", "show without chips named"),
        (request(op="show", chips={"num": 1}), "chips list",
         "show with a non-list named"),
        (request(op="show", chips=[{"num": 1, "label": "1", "x": 5}]),
         "misses y", "chip missing a key named"),
        (request(op="show", chips=[{"num": 1, "label": "1", "x": "5", "y": 2}]),
         "non-integer x", "chip with a string x named"),
        # The wire stays integer-only on purpose (VS-8, owner host
        # 2026-12-09): executors round the fractional-scale shift before
        # the payload, so a fractional chip here means a producer bug —
        # refusing the frame is the validator doing its job.
        (request(op="show", chips=[{"num": 1, "label": "1", "x": 5.5,
                                    "y": 2}]),
         "non-integer x", "chip with a fractional x named"),
        (request(op="show", chips=[[1, "1", 5, 2]]), "not an object",
         "chip that is a list named"),
    ]
    for line, needle, name in cases:
        got = answer(line, FakeEngine())
        check(f"{name}: {got.get('error')}", got.get("ok") is False
              and needle in got.get("error", ""))


def t_blank_lines_answer_nothing():
    engine = FakeEngine()
    for blank in ("", "   ", "\n", "\t \n"):
        check(f"blank {blank!r} answers nothing", handle_line(blank, engine) == "")
    check("blank lines never reach the engine", engine.calls == [])


def t_engine_failure_is_reported_not_fatal():
    engine = FakeEngine(raise_on="show")
    got = answer(request(op="show", chips=CHIPS), engine)
    check("engine crash answers ok:false", got.get("ok") is False)
    check("engine crash names the failing call", "show failed" in got.get("error", ""))
    check("engine crash keeps the loop alive",
          answer(request(op="hide"), engine) == {"ok": True})


# --- the surface ------------------------------------------------------------

def t_no_qt_at_module_level():
    """The helper must import without PySide6: that is what makes the
    protocol testable in a container with no Qt and no display."""
    tree = ast.parse(OVERLAY_PY.read_text())
    modules = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    offenders = [name for name in modules if name.split(".")[0] == "PySide6"]
    check("no PySide6 import at module level", not offenders)


def t_qt_engine_paints_through_the_context():
    """QtEngine is Qt-free by design: real class, fake context and windows.
    show/hide must land the list on the shared `chips` context property and
    bump every window's repaintTick so the whole surface takes damage."""
    class FakeWindow:
        def __init__(self):
            self.props: dict[str, object] = {}

        def setProperty(self, name: str, value: object) -> None:
            self.props[name] = value

    class FakeContext:
        def __init__(self):
            self.writes: list[tuple[str, object]] = []

        def setContextProperty(self, name: str, value: object) -> None:
            self.writes.append((name, value))

    ctx = FakeContext()
    wins = [FakeWindow(), FakeWindow()]
    quit_calls: list[bool] = []
    eng = QtEngine(ctx, wins, lambda: quit_calls.append(True))
    chips = [{"num": 1, "label": "1", "x": 5, "y": 6}]
    eng.show(chips)
    check("show writes the chips through the context",
          ctx.writes == [("chips", chips)])
    check("show bumps repaintTick on every window",
          all(w.props.get("repaintTick") == 1 for w in wins))
    eng.hide()
    check("hide clears the chips through the context",
          ctx.writes[-1] == ("chips", []))
    check("hide bumps repaintTick again",
          all(w.props.get("repaintTick") == 2 for w in wins))


def t_chips_defined_before_qml_load():
    """Regression (owner host 2026-12-08): `model: chips` bound to a CONTEXT
    property that did not exist at load; that Qt raised "chips is not
    defined" and never re-armed the binding, so the wire answered
    {"ok":true} over an unpainted surface. The mechanism now: main()
    registers the EMPTY list via setContextProperty BEFORE qml_engine.load,
    and QtEngine._paint keeps writing that same context property (the guest
    proved a declared root property written after load never paints, so a
    later setContextProperty is the only repaint path that survives both
    stacks)."""
    tree = ast.parse(OVERLAY_PY.read_text())
    qml = OVERLAY_QML.read_text()
    main = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    ordered = []
    for node in ast.walk(main):
        if isinstance(node, ast.Call) and isinstance(node.func,
                                                     ast.Attribute):
            if node.func.attr == "setContextProperty" and node.args \
                    and getattr(node.args[0], "value", None) == "chips":
                ordered.append(("define", node.lineno))
            if node.func.attr == "load":
                ordered.append(("load", node.lineno))
    check("main defines the chips context property",
          any(kind == "define" for kind, _ in ordered))
    check("main loads the qml", any(kind == "load" for kind, _ in ordered))
    check("chips is defined before the qml load",
          min(line for kind, line in ordered if kind == "define")
          < min(line for kind, line in ordered if kind == "load"))
    engine = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    paint = next(n for n in ast.walk(engine)
                 if isinstance(n, ast.FunctionDef) and n.name == "_paint")
    attrs = [n.func.attr for n in ast.walk(paint)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    check("QtEngine._paint writes chips through the context",
          "setContextProperty" in attrs)
    check("QtEngine._paint bumps the repaint tick", "setProperty" in attrs)
    check("qml does not declare a chips root property",
          "property var chips" not in qml)
    check("qml declares the repaint tick", "property int repaintTick" in qml)
    check("qml tint rect binds the repaint tick", "repaintTick % 2" in qml)


def t_stdin_rides_the_qt_event_loop():
    """Regression (guest 2026-12-08): the loop blocked on readline() between
    requests, starving the QSG render thread — the first show answered ok
    and never painted until a second show. main() must feed stdin through a
    QSocketNotifier and run app.exec()."""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    attrs = [n.func.attr for n in ast.walk(main)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    check("main runs the Qt event loop", "exec" in attrs)
    names = [n.id for n in ast.walk(main) if isinstance(n, ast.Name)]
    check("main watches stdin with a socket notifier",
          "QSocketNotifier" in names)
    loops = [n for n in ast.walk(main) if isinstance(n, ast.While)
             and isinstance(n.test, ast.Constant) and n.test.value is True]
    check("no blocking while-True loop left in main", not loops)


def t_qml_surface_contract():
    text = OVERLAY_QML.read_text()
    for needle, name in [
        ("WindowTransparentForInput", "pointer pass-through flag"),
        ("org.kde.layershell", "layer-shell import"),
        ("LayerShell.Window.LayerOverlay", "overlay layer"),
        ("KeyboardInteractivityNone", "keyboard non-interactive"),
        ("exclusionZone: -1", "no exclusive zone"),
        ("AnchorTop", "anchored to the top edge"),
        ("AnchorBottom", "anchored to the bottom edge"),
        ("AnchorLeft", "anchored to the left edge"),
        ("AnchorRight", "anchored to the right edge"),
        ("Repeater", "chips repeater"),
        ("model: chips", "repeater bound to the chips property"),
        ("modelData.x", "chip drawn at its own x"),
        ("modelData.y", "chip drawn at its own y"),
        ("color: \"transparent\"", "transparent window"),
    ]:
        check(f"qml has {name}", needle in text)


def t_real_helper_round_trip():
    """One real helper process, one hide, one answer. Needs distro PySide6
    and a compositor; the dev container has neither and takes the skip path."""
    if importlib.util.find_spec("PySide6") is None:
        print("skip (no PySide6)")
        return
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        print("skip (no display)")
        return
    stdin_data = request(op="hide") + "\n" + request(op="quit") + "\n"
    try:
        done = subprocess.run([sys.executable, str(OVERLAY_PY)],
                              input=stdin_data, capture_output=True,
                              text=True, timeout=30)
    except subprocess.TimeoutExpired:
        check("real helper answers within 30s", False)
        return
    answers = []
    for line in done.stdout.splitlines():
        if not line.strip():
            continue
        try:
            answers.append(json.loads(line))
        except ValueError:
            answers.append({"ok": False, "error": "<answer is not json>"})
    answered_ok = any(a.get("ok") is True for a in answers)
    check("real helper answers hide with ok", answered_ok)
    check("real helper exits 0 after quit", done.returncode == 0)
    if not answered_ok or done.returncode != 0:
        print(f"  helper stderr: {done.stderr.strip()[-400:]}")


for _test in (t_show_records_exact_chips, t_hide_and_quit_dispatch,
              t_garbage_line_is_answered_not_fatal,
              t_bad_requests_name_their_problem, t_blank_lines_answer_nothing,
              t_engine_failure_is_reported_not_fatal, t_no_qt_at_module_level,
              t_qt_engine_paints_through_the_context,
              t_chips_defined_before_qml_load,
              t_stdin_rides_the_qt_event_loop,
              t_qml_surface_contract, t_real_helper_round_trip):
    print(f"--- {_test.__name__}")
    _test()

if FAILS:
    print(f"\n{len(FAILS)} CHECK(S) FAILED:")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("\nALL CHECKS PASSED")
