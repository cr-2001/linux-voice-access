#!/usr/bin/env python
"""The hint overlay helper: JSON-line protocol and surface contract.

Run: python tests/test_overlay_qt.py (no PySide6 or display needed; one
round trip runs only when both exist).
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
PANEL_QML = SCRIPTS / "overlay_panel.qml"
CONFIRM_QML = SCRIPTS / "ConfirmPanel.qml"
TOAST_QML = SCRIPTS / "ModeToast.qml"

sys.path.insert(0, str(SCRIPTS))

from overlay_qt import QtEngine, handle_line  # noqa: E402

from _support import check, summary  # noqa: E402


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

    def confirm(self, panel: Any) -> None:
        if self._raise_on == "confirm":
            raise RuntimeError("compositor said no")
        self.calls.append(("confirm", panel))

    def toast(self, card: Any) -> None:
        if self._raise_on == "toast":
            raise RuntimeError("compositor said no")
        self.calls.append(("toast", card))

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

def test_a_show_request_answers_ok_and_hands_the_chip_list_to_the_engine_unchanged():
    engine = FakeEngine()
    got = answer(request(op="show", chips=CHIPS), engine)
    check("show answers {\"ok\":true}", got == {"ok": True})
    check("show hands over the chips unchanged", engine.shows == [CHIPS])
    check("chip order survives", [c["num"] for c in engine.shows[0]] == [1, 2])
    empty = answer(request(op="show", chips=[]), engine)
    check("show of no chips answers ok", empty == {"ok": True})
    check("show of no chips reaches the engine", engine.calls[-1] == ("show", []))


def test_hide_and_quit_each_answer_ok_and_reach_the_engine():
    engine = FakeEngine()
    check("hide answers ok", answer(request(op="hide"), engine) == {"ok": True})
    check("hide reaches the engine", engine.calls == [("hide",)])
    check("quit answers ok", answer(request(op="quit"), engine) == {"ok": True})
    check("quit reaches the engine", engine.calls[-1] == ("quit",))


def test_garbage_line_is_answered_not_fatal():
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


def test_bad_requests_name_their_problem():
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
        # The wire stays integer-only on purpose: executors round the
        # fractional-scale shift before building the payload, so a fractional
        # chip here means a producer bug; refusing the frame is the validator
        # doing its job.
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


PANEL = {"title": "Confirm", "action": "Type 40 chars into this window",
         "target": "Google Chrome",
         "gesture": 'say YES  or  say "paste it"',
         "cancel": 'or any other words cancel it — "paste it" in 10 s',
         "seconds": 10}


def test_a_confirm_request_hands_the_panel_over_and_refuses_malformed_panels_naming_the_fault():
    engine = FakeEngine()
    got = answer(request(op="confirm", panel=PANEL), engine)
    check("confirm answers {\"ok\":true}", got == {"ok": True})
    check("confirm hands the panel over unchanged",
          engine.calls == [("confirm", PANEL)])
    check("confirm answers nothing else", len(engine.shows) == 0)
    gone = answer(request(op="confirm", panel=None), engine)
    check("confirm with a null panel answers ok", gone == {"ok": True})
    check("a null panel means hide", engine.calls[-1] == ("confirm", None))
    no_field = answer(request(op="confirm"), engine)
    check("a confirm with no panel field reads as take-it-down",
          no_field == {"ok": True} and engine.calls[-1] == ("confirm", None))
    for bad, name in [({"op": "confirm", "panel": "yes"},
                       "confirm with a string panel"),
                      ({"op": "confirm", "panel": [1, 2]},
                       "confirm with a list panel"),
                      ({"op": "confirm", "panel": {"title": "Confirm"}},
                       "confirm with a panel missing keys")]:
        got = answer(json.dumps(bad), engine)
        check(f"{name} is refused: {got.get('error')}", got.get("ok") is False
              and "panel" in got.get("error", ""))
    check("a refused panel never reaches the engine",
          all(c[0] != "confirm" or c[1] is not PANEL for c in engine.calls[:-1]))
    crashy = FakeEngine(raise_on="confirm")
    got = answer(request(op="confirm", panel=PANEL), crashy)
    check("an engine failure while confirming answers ok:false",
          got.get("ok") is False and "confirm failed" in got.get("error", ""))
    check("the loop survives it",
          answer(request(op="hide"), crashy) == {"ok": True})


CARD = {"heading": "Command mode",
        "detail": "Voice commands only - dictation is off",
        "muted": False}


def test_a_toast_request_hands_the_card_over_and_refuses_malformed_cards_naming_the_fault():
    """The toast op shares the pipe, so it must not disturb chips or
    panel; a bad card is answered and refused like a bad panel."""
    engine = FakeEngine()
    got = answer(request(op="toast", card=CARD), engine)
    check("toast answers {\"ok\":true}", got == {"ok": True})
    check("toast hands the card over unchanged",
          engine.calls == [("toast", CARD)])
    gone = answer(request(op="toast", card=None), engine)
    check("toast with a null card answers ok", gone == {"ok": True})
    check("a null card means hide", engine.calls[-1] == ("toast", None))
    no_field = answer(request(op="toast"), engine)
    check("a toast with no card field reads as take-it-down",
          no_field == {"ok": True} and engine.calls[-1] == ("toast", None))
    one_line = {"heading": "Microphone off", "detail": None, "muted": True}
    check("a null detail is a valid one-line card",
          answer(request(op="toast", card=one_line), engine) == {"ok": True})
    bad_cases = [({"op": "toast", "card": "ready"},
                  "toast with a string card"),
                 ({"op": "toast", "card": [1, 2]},
                  "toast with a list card"),
                 ({"op": "toast",
                   "card": {"detail": "x", "muted": False}},
                  "toast with a card with no heading"),
                 ({"op": "toast", "card": {"heading": "",
                                           "muted": False}},
                  "toast with an empty heading"),
                 ({"op": "toast", "card": {"heading": "Listening",
                                           "detail": 12,
                                           "muted": False}},
                  "toast with a non-string detail"),
                 ({"op": "toast", "card": {"heading": "Listening",
                                           "muted": "true"}},
                  "toast with a non-bool muted")]
    bad_cards = [c.get("card") for c, _ in bad_cases]
    for bad, name in bad_cases:
        got = answer(json.dumps(bad), engine)
        check(f"{name} is refused: {got.get('error')}", got.get("ok") is False
              and "card" in got.get("error", ""))
    check("a refused card never reaches the engine",
          all(c not in bad_cards for c in
              (card for op, card in engine.calls if op == "toast")))
    crashy = FakeEngine(raise_on="toast")
    got = answer(request(op="toast", card=CARD), crashy)
    check("an engine failure while toasting answers ok:false",
          got.get("ok") is False and "toast failed" in got.get("error", ""))
    check("the loop survives it",
          answer(request(op="hide"), crashy) == {"ok": True})


def test_a_grab_request_writes_one_png_per_mapped_window_and_reports_failures_instead_of_faking_ok():
    """The surface photographs itself. kwin_wayland has no safe
    screen-capture tool (grim has no capture protocol and `spectacle -b`
    crashes the compositor), so the helper renders its own window with
    `grabWindow()`; Python does the render and the write, and the answer
    means the PNG is on disk."""
    class Ctx:
        def setContextProperty(self, name, value):
            pass

    class Image:
        def __init__(self, null=False, fails=False):
            self.null = null
            self.fails = fails
            self.saved: list[str] = []

        def isNull(self):
            return self.null

        def save(self, path):
            self.saved.append(path)
            return not self.fails

    def win(visible=True, null=False, fails=False):
        class W:
            def __init__(self):
                self.image = Image(null=null, fails=fails)

            def isVisible(self):
                return visible

            def grabWindow(self):
                return self.image
        return W()

    wins = [win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng)
    check("grab answers {\"ok\":true} only after the file was written",
          got == {"ok": True} and wins[0].image.saved == ["/tmp/panel.png"])
    wins = [win(), win(), win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng)
    check("every mapped screen gets its own file",
          got == {"ok": True}
          and [w.image.saved for w in wins] == [["/tmp/panel.png"],
                                                ["/tmp/panel-2.png"],
                                                ["/tmp/panel-3.png"]])
    hidden = [win(visible=False)]
    eng2 = QtEngine(Ctx(), hidden, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng2)
    check("a surface that is not mapped is reported, not faked",
          got.get("ok") is False and "grab failed" in got.get("error", "")
          and hidden[0].image.saved == [])
    blank = [win(null=True)]
    got = answer(request(op="grab", path="/tmp/panel.png"), QtEngine(Ctx(), blank, lambda: None))
    check("a surface that renders nothing is reported, not faked",
          got.get("ok") is False and "grab failed" in got.get("error", "")
          and blank[0].image.saved == [])
    unwritable = [win(fails=True)]
    got = answer(request(op="grab", path="/tmp/panel.png"),
                 QtEngine(Ctx(), unwritable, lambda: None))
    check("a refused file write is reported and the attempt is visible",
          got.get("ok") is False and "grab failed" in got.get("error", "")
          and unwritable[0].image.saved == ["/tmp/panel.png"])
    for bad, name in [({"op": "grab"}, "grab with no path"),
                      ({"op": "grab", "path": "panel.png"},
                       "grab with a relative path"),
                      ({"op": "grab", "path": "/tmp/panel.jpg"},
                       "grab with a non-png path"),
                      ({"op": "grab", "path": 7}, "grab with a number")]:
        got = answer(json.dumps(bad), FakeEngine())
        check(f"{name} is refused: {got.get('error')}",
              got.get("ok") is False and "grab" in got.get("error", ""))
    qml = CONFIRM_QML.read_text()
    check("the panel does not photograph itself (grabToImage answers nothing "
          "on the software-GL wayland guest)",
          "grabToImage" not in qml and "grabPath" not in qml)
    helper = OVERLAY_PY.read_text()
    check("the helper renders through its own window",
          "window.grabWindow()" in helper and "image.save(target)" in helper)


def test_blank_lines_answer_nothing():
    engine = FakeEngine()
    for blank in ("", "   ", "\n", "\t \n"):
        check(f"blank {blank!r} answers nothing", handle_line(blank, engine) == "")
    check("blank lines never reach the engine", engine.calls == [])


def test_engine_failure_is_reported_not_fatal():
    engine = FakeEngine(raise_on="show")
    got = answer(request(op="show", chips=CHIPS), engine)
    check("engine crash answers ok:false", got.get("ok") is False)
    check("engine crash names the failing call", "show failed" in got.get("error", ""))
    check("engine crash keeps the loop alive",
          answer(request(op="hide"), engine) == {"ok": True})


# --- the surface ------------------------------------------------------------

def test_the_overlay_helper_defers_every_pyside6_import_below_module_level():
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


def test_qt_engine_paints_through_the_context():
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
    eng.toast({"heading": "Listening", "detail": "Press again to stop",
               "muted": False})
    check("toast writes the card through the toast context property",
          ctx.writes[-1] == ("toast", {"heading": "Listening",
                                       "detail": "Press again to stop",
                                       "muted": False}))
    check("toast bumps repaintTick",
          all(w.props.get("repaintTick") == 3 for w in wins))
    eng.toast(None)
    check("a null toast writes the empty payload (the card hides)",
          ctx.writes[-1] == ("toast", {}))
    check("the null toast bumps repaintTick too",
          all(w.props.get("repaintTick") == 4 for w in wins))
    check("toasting never rewrites the chips or the panel",
          [name for name, _ in ctx.writes].count("chips") == 2
          and all(name != "confirm" for name, _ in ctx.writes))


def test_main_registers_the_chips_context_property_before_loading_the_qml():
    """`model: chips` must bind a context property that exists at load:
    Qt raises "chips is not defined" and never re-arms the binding, so
    the wire answers {"ok":true} over an unpainted surface. main()
    registers the EMPTY list via setContextProperty BEFORE
    qml_engine.load, and QtEngine._paint keeps writing that same
    property: the only repaint path that survives both stacks (a
    declared root property written after load never paints)."""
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


def test_main_and_the_qt_engine_wire_the_confirm_panel_through_one_context_property():
    """The panel is painted from three files and one context property.
    The Python writes `confirm` (never a root property; see
    test_main_registers_the_chips_context_property_before_loading_the_qml), ConfirmPanel.qml reads the
    fields the daemon sends, and each compositor host wires the component
    in. A missing needle here is a panel that shows nothing on that
    stack."""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    defined = [n.args[0].value for n in ast.walk(main)
               if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "setContextProperty" and n.args
               and isinstance(n.args[0], ast.Constant)]
    check("main registers the chips, the panel and the theme before the load",
          {"chips", "confirm", "theme"} <= set(defined))
    engine = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    confirm_fn = next(n for n in ast.walk(engine)
                      if isinstance(n, ast.FunctionDef) and n.name == "confirm")
    check("QtEngine.confirm writes the panel through the context",
          any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "setContextProperty" and n.args
              and getattr(n.args[0], "value", None) == "confirm"
              for n in ast.walk(confirm_fn)))
    check("QtEngine.confirm bumps the repaint tick",
          any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "setProperty" for n in ast.walk(confirm_fn)))
    # A surface that fails to compile otherwise looks healthy: the wire
    # keeps answering {"ok":true} over nothing (guest xcb).
    check("main compiles the qml and prints the loader's error lines",
          any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "loadUrl" for n in ast.walk(main))
          and "overlay: qml error:" in ast.get_source_segment(OVERLAY_PY.read_text(), main))
    check("main names the chosen theme on stderr",
          "overlay: theme"
          in ast.get_source_segment(OVERLAY_PY.read_text(), main))


def test_both_compositor_hosts_embed_the_confirm_panel_and_keep_it_click_through():
    hints = OVERLAY_QML.read_text()
    panel_qml = PANEL_QML.read_text()
    check("the wayland host embeds the panel", "ConfirmPanel {" in hints)
    check("the wayland host keeps the panel click-through",
          "WindowTransparentForInput" in hints
          and "KeyboardInteractivityNone" in hints)
    check("the x11 host is a frameless override-redirect window",
          "Qt.FramelessWindowHint" in panel_qml
          and "Qt.WindowStaysOnTopHint" in panel_qml
          and "Qt.WindowTransparentForInput" in panel_qml
          and "Qt.X11BypassWindowManagerHint" in panel_qml)
    check("the x11 host embeds the panel too", "ConfirmPanel {" in panel_qml)


def test_confirm_panel_qml_paints_the_panel_from_the_confirm_property_without_final_overrides():
    confirm_qml = CONFIRM_QML.read_text()
    check("both hosts use the confirm context property",
          "property var arm: (typeof confirm !== \"undefined\" && confirm"
          in confirm_qml)
    # A QQuickItem FINAL property override breaks the surface at compile
    # time, and a surface that fails to compile otherwise looks healthy:
    # the wire keeps answering {"ok":true} over nothing (guest xcb).
    for banned in ("property var data", "property int left", "onDataChanged"):
        check(f"no QQuickItem FINAL property overridden ({banned})",
              banned not in confirm_qml)
    # The dialog paints action, target and seconds only. title, gesture
    # and cancel stay in the payload unpainted: the dialog shape is the
    # confirmation and the "Say Yes"/"Say No" captions are the gestures,
    # so a re-pin here changes what the speaker sees, not the wire
    for field in ("action", "target", "seconds"):
        check(f"ConfirmPanel.qml reads the {field} field",
              f"panel.arm.{field}" in confirm_qml)
    for field in ("title", "gesture", "cancel"):
        check(f"ConfirmPanel.qml does not paint the {field} field",
              f"panel.arm.{field}" not in confirm_qml)
    check("ConfirmPanel.qml reads the guarded theme context property",
          "typeof theme" in confirm_qml
          and "property bool dark:" in confirm_qml)
    check("the two gesture affordances carry their captions",
          '"Say \\u201CNo\\u201D"' in confirm_qml
          and '"Say \\u201CYes\\u201D"' in confirm_qml)
    check("the buttons are affordances, not widgets",
          "MouseArea" not in confirm_qml)
    check("the dialog has the mockup's fixed width",
          "width: 430" in confirm_qml)
    for needle, name in [("Timer {", "a per-second countdown tick"),
                         ("onArmChanged: panel.shownAt = panel.localTick",
                          "a re-arm restarts the bar"),
                         ("visible: panel.shown",
                          "an empty payload hides the panel"),
                         ("repaintTick % 2", "the software-GL damage trick")]:
        check(f"ConfirmPanel.qml has {name}", needle in confirm_qml)


def test_main_and_the_qt_engine_wire_the_mode_toast_through_one_context_property():
    """The toast is painted from three files and one context property.
    main() registers `toast` EMPTY before the load (the chips' and the
    panel's rule: a binding to a context property missing at load is
    never re-armed), QtEngine.toast writes that same property and bumps
    the repaint tick, both host windows embed ModeToast, and ModeToast.qml
    reads the payload in the panel's dialog geometry. A missing needle
    here is a card that shows nothing on that stack."""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    ordered = []
    for node in ast.walk(main):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "setContextProperty" and node.args \
                    and getattr(node.args[0], "value", None) == "toast":
                ordered.append(("define", node.lineno))
            if node.func.attr == "load" and node.lineno:
                ordered.append(("load", node.lineno))
    check("main registers the empty toast context property",
          any(kind == "define" for kind, _ in ordered))
    check("toast is registered before the qml load",
          min(line for kind, line in ordered if kind == "define")
          < min(line for kind, line in ordered if kind == "load"))
    engine = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    toast_fn = next(n for n in ast.walk(engine)
                    if isinstance(n, ast.FunctionDef) and n.name == "toast")
    check("QtEngine.toast writes the card through the context",
          any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "setContextProperty" and n.args
              and getattr(n.args[0], "value", None) == "toast"
              for n in ast.walk(toast_fn)))
    check("QtEngine.toast bumps the repaint tick",
          any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "setProperty" for n in ast.walk(toast_fn)))


def test_both_compositor_hosts_embed_the_mode_toast():
    hints = OVERLAY_QML.read_text()
    panel_qml = PANEL_QML.read_text()
    check("the wayland host embeds the toast", "ModeToast {" in hints)
    check("the x11 host embeds the toast too", "ModeToast {" in panel_qml)


def test_mode_toast_qml_paints_the_card_from_the_toast_property_without_final_overrides():
    toast_qml = TOAST_QML.read_text()
    check("ModeToast.qml reads the guarded toast context property",
          "property var card: (typeof toast !== \"undefined\" && toast"
          in toast_qml)
    # Item declares `data` and `left` FINAL; overriding them breaks the
    # window at compile time (guest xcb).
    for banned in ("property var data", "property int left",
                   "onDataChanged"):
        check(f"ModeToast.qml overrides no QQuickItem FINAL property "
              f"({banned})", banned not in toast_qml)
    check("the toast id does not shadow the context property",
          "id: toast\n" not in toast_qml and "id: toastCard" in toast_qml)
    check("the dialog has the mockup's fixed width",
          "width: 430" in toast_qml)
    for needle, name in [("radius: 8", "the Breeze radius"),
                         ("anchors.leftMargin: 68",
                          "the detail indented to the heading column"),
                         ("width: 34", "the 34px mic glyph"),
                         ("font.pixelSize: 16", "the 16px bold heading"),
                         ("font.pixelSize: 13", "the 13px detail"),
                         ("Behavior on opacity",
                          "the implicit fade (Behavior, not a manual "
                          "restart)"),
                         ("duration: 250", "the 250 ms fade"),
                         ("id: micGlyph",
                          "the bound scene-graph mic glyph (no cached paint)"),
                         ("toastCard.muted", "the muted diagonal-slash rule"),
                         ("repaintTick % 2", "the software-GL damage trick"),
                         ("visible: toastCard.shown",
                          "an empty payload hides the card")]:
        check(f"ModeToast.qml has {name}", needle in toast_qml)


def test_mode_toast_qml_grows_no_timer_no_input_and_no_imperative_fade():
    toast_qml = TOAST_QML.read_text()
    # The daemon owns the hold: the QML must not grow a timer, a
    # self-hide or any input affordance of its own. Only the implicit
    # Behavior may touch the fade: a manually restarted NumberAnimation
    # left the card permanently at opacity 0 with every binding claiming
    # it was shown
    for banned in ("Timer {", "MouseArea", "focus:",
                   "toastCard.opacity =", "onPaint", "requestPaint"):
        check(f"ModeToast.qml has no {banned} (daemon-owned hold, "
              "input-transparent surface, no imperative fade)",
              banned not in toast_qml)


def test_stdin_rides_the_qt_event_loop():
    """main() feeds stdin through a QSocketNotifier and runs app.exec():
    a blocking readline() between requests starves the QSG render thread,
    and the first show then answers ok but never paints until a second
    show"""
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


def test_the_overlay_qml_declares_every_layer_shell_flag_and_chip_binding_the_surface_contract_needs():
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


def test_the_real_helper_process_answers_hide_with_ok_and_exits_zero_after_quit():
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


def test_every_suite_in_this_file_runs_under_a_single_pytest_entry_point():
    """pytest entry point: runs the whole script suite (import-time execution
    would make `pytest -x -q` report "no tests ran" and exit 5)."""
    for _test in (test_a_show_request_answers_ok_and_hands_the_chip_list_to_the_engine_unchanged,
                  test_hide_and_quit_each_answer_ok_and_reach_the_engine,
                  test_garbage_line_is_answered_not_fatal,
                  test_bad_requests_name_their_problem,
                  test_blank_lines_answer_nothing,
                  test_engine_failure_is_reported_not_fatal,
                  test_the_overlay_helper_defers_every_pyside6_import_below_module_level,
                  test_qt_engine_paints_through_the_context,
                  test_main_registers_the_chips_context_property_before_loading_the_qml,
                  test_a_confirm_request_hands_the_panel_over_and_refuses_malformed_panels_naming_the_fault,
                  test_a_toast_request_hands_the_card_over_and_refuses_malformed_cards_naming_the_fault,
                  test_a_grab_request_writes_one_png_per_mapped_window_and_reports_failures_instead_of_faking_ok,
                  test_main_and_the_qt_engine_wire_the_confirm_panel_through_one_context_property,
                  test_both_compositor_hosts_embed_the_confirm_panel_and_keep_it_click_through,
                  test_confirm_panel_qml_paints_the_panel_from_the_confirm_property_without_final_overrides,
                  test_main_and_the_qt_engine_wire_the_mode_toast_through_one_context_property,
                  test_both_compositor_hosts_embed_the_mode_toast,
                  test_mode_toast_qml_paints_the_card_from_the_toast_property_without_final_overrides,
                  test_mode_toast_qml_grows_no_timer_no_input_and_no_imperative_fade,
                  test_stdin_rides_the_qt_event_loop,
                  test_the_overlay_qml_declares_every_layer_shell_flag_and_chip_binding_the_surface_contract_needs,
                  test_the_real_helper_process_answers_hide_with_ok_and_exits_zero_after_quit):
        print(f"--- {_test.__name__}")
        _test()
    summary()


if __name__ == "__main__":
    test_every_suite_in_this_file_runs_under_a_single_pytest_entry_point()
