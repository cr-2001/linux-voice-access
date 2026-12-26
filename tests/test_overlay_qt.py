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

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAY_PY = SCRIPTS / "overlay_qt.py"
OVERLAY_QML = SCRIPTS / "overlay_hints.qml"
PANEL_QML = SCRIPTS / "overlay_panel.qml"
CONFIRM_QML = SCRIPTS / "ConfirmPanel.qml"
TOAST_QML = SCRIPTS / "ModeToast.qml"

sys.path.insert(0, str(SCRIPTS))

from overlay_qt import QtEngine, handle_line  # noqa: E402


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

    def confirm(self, panel: dict[str, object] | None) -> None:
        if self._raise_on == "confirm":
            raise RuntimeError("compositor said no")
        self.calls.append(("confirm", panel))

    def toast(self, card: dict[str, object] | None) -> None:
        if self._raise_on == "toast":
            raise RuntimeError("compositor said no")
        self.calls.append(("toast", card))

    def pick(self, card: dict[str, object] | None) -> None:
        if self._raise_on == "pick":
            raise RuntimeError("compositor said no")
        self.calls.append(("pick", card))

    def grid(self, card: dict[str, object] | None) -> None:
        if self._raise_on == "grid":
            raise RuntimeError("compositor said no")
        self.calls.append(("grid", card))

    def quit(self) -> None:
        self.calls.append(("quit",))


def answer(line: str, engine: object = None) -> dict:
    """One request line through handle_line, parsed back into a dict."""
    raw = handle_line(line, engine if engine is not None else FakeEngine())
    if not raw:
        return {"ok": False, "error": "<no answer>"}
    try:
        return json.loads(raw)
    except ValueError:
        return {"ok": False, "error": "<answer is not json>"}


def request(**fields: object) -> str:
    return json.dumps(fields)


CHIPS = [
    {"num": 1, "label": "1", "x": 100, "y": 176},
    {"num": 2, "label": "Save", "x": 40, "y": 300},
]

# --- the protocol -----------------------------------------------------------


def test_a_show_request_answers_ok_and_hands_the_chip_list_to_the_engine_unchanged():
    engine = FakeEngine()
    got = answer(request(op="show", chips=CHIPS), engine)
    assert got == {"ok": True}, 'show answers {"ok":true}'
    assert engine.shows == [CHIPS], "show hands over the chips unchanged"
    assert [c["num"] for c in engine.shows[0]] == [1, 2], "chip order survives"
    empty = answer(request(op="show", chips=[]), engine)
    assert empty == {"ok": True}, "show of no chips answers ok"
    assert engine.calls[-1] == ("show", []), "show of no chips reaches the engine"


def test_hide_and_quit_each_answer_ok_and_reach_the_engine():
    engine = FakeEngine()
    assert answer(request(op="hide"), engine) == {"ok": True}, "hide answers ok"
    assert engine.calls == [("hide",)], "hide reaches the engine"
    assert answer(request(op="quit"), engine) == {"ok": True}, "quit answers ok"
    assert engine.calls[-1] == ("quit",), "quit reaches the engine"


def test_garbage_line_is_answered_not_fatal():
    engine = FakeEngine()
    got = handle_line("show numbers", engine)
    parsed = json.loads(got)
    assert "\n" not in got.strip(), "garbage answers exactly one line"
    assert parsed.get("ok") is False, "garbage answers ok:false"
    assert "bad json" in parsed.get("error", ""), "garbage names the problem"
    assert engine.calls == [], "garbage did not reach the engine"
    assert answer(request(op="hide"), engine) == {"ok": True}, "next good request still answered"
    assert engine.calls == [("hide",)], "next good request reached the engine"


def test_bad_requests_name_their_problem():
    cases = [
        (request(op="wobble"), "wobble", "unknown op names the op"),
        (json.dumps(["op", "hide"]), "not a JSON object", "array rejected"),
        (json.dumps({"chips": CHIPS}), "no op", "missing op named"),
        (request(op="show"), "chips list", "show without chips named"),
        (request(op="show", chips={"num": 1}), "chips list", "show with a non-list named"),
        (
            request(op="show", chips=[{"num": 1, "label": "1", "x": 5}]),
            "misses y",
            "chip missing a key named",
        ),
        (
            request(op="show", chips=[{"num": 1, "label": "1", "x": "5", "y": 2}]),
            "non-integer x",
            "chip with a string x named",
        ),
        # The wire stays integer-only on purpose: executors round the
        # fractional-scale shift before building the payload, so a fractional
        # chip here means a producer bug; refusing the frame is the validator
        # doing its job.
        (
            request(op="show", chips=[{"num": 1, "label": "1", "x": 5.5, "y": 2}]),
            "non-integer x",
            "chip with a fractional x named",
        ),
        (request(op="show", chips=[[1, "1", 5, 2]]), "not an object", "chip that is a list named"),
    ]
    for line, needle, name in cases:
        got = answer(line, FakeEngine())
        assert got.get("ok") is False and needle in got.get("error", ""), (
            f"{name}: {got.get('error')}"
        )


PANEL = {
    "title": "Confirm",
    "action": "Type 40 chars into this window",
    "target": "Google Chrome",
    "gesture": 'say YES  or  say "paste it"',
    "cancel": 'or any other words cancel it — "paste it" in 10 s',
    "seconds": 10,
}


def test_a_confirm_request_hands_the_panel_over_and_refuses_malformed_panels_naming_the_fault():
    engine = FakeEngine()
    got = answer(request(op="confirm", panel=PANEL), engine)
    assert got == {"ok": True}, 'confirm answers {"ok":true}'
    assert engine.calls == [("confirm", PANEL)], "confirm hands the panel over unchanged"
    assert len(engine.shows) == 0, "confirm answers nothing else"
    gone = answer(request(op="confirm", panel=None), engine)
    assert gone == {"ok": True}, "confirm with a null panel answers ok"
    assert engine.calls[-1] == ("confirm", None), "a null panel means hide"
    no_field = answer(request(op="confirm"), engine)
    assert no_field == {"ok": True} and engine.calls[-1] == ("confirm", None), (
        "a confirm with no panel field reads as take-it-down"
    )
    for bad, name in [
        ({"op": "confirm", "panel": "yes"}, "confirm with a string panel"),
        ({"op": "confirm", "panel": [1, 2]}, "confirm with a list panel"),
        ({"op": "confirm", "panel": {"title": "Confirm"}}, "confirm with a panel missing keys"),
    ]:
        got = answer(json.dumps(bad), engine)
        assert got.get("ok") is False and "panel" in got.get("error", ""), (
            f"{name} is refused: {got.get('error')}"
        )
    assert all(c[0] != "confirm" or c[1] is not PANEL for c in engine.calls[:-1]), (
        "a refused panel never reaches the engine"
    )
    crashy = FakeEngine(raise_on="confirm")
    got = answer(request(op="confirm", panel=PANEL), crashy)
    assert got.get("ok") is False and "confirm failed" in got.get("error", ""), (
        "an engine failure while confirming answers ok:false"
    )
    assert answer(request(op="hide"), crashy) == {"ok": True}, "the loop survives it"


CARD = {
    "heading": "Command mode",
    "detail": "Voice commands only - dictation is off",
    "muted": False,
}


def test_a_toast_hands_the_card_over_silently_and_drops_malformed_cards_without_a_line():
    """The toast is one-way: the daemon writes it and reads nothing, and
    every other op's answer is read one-for-one, so a toast answers no
    line at all — a printed line would be read back as the NEXT
    request's answer. A malformed card is dropped, not answered, and a
    raising engine is swallowed: cards are indication, never contract."""
    engine = FakeEngine()
    assert handle_line(request(op="toast", card=CARD), engine) == "", "a toast answers no line"
    assert engine.calls == [("toast", CARD)], "toast hands the card over unchanged"
    assert handle_line(request(op="toast", card=None), engine) == "", "a null card, still no line"
    assert engine.calls[-1] == ("toast", None), "a null card means hide"
    assert handle_line(request(op="toast"), engine) == "", "a toast with no card field hides"
    assert engine.calls[-1] == ("toast", None), "no card field reads as take-it-down"
    one_line = {"heading": "Microphone off", "detail": None, "muted": True}
    assert handle_line(request(op="toast", card=one_line), engine) == "", (
        "a null detail is a valid one-line card"
    )
    bad_cases = [
        ({"op": "toast", "card": "ready"}, "toast with a string card"),
        ({"op": "toast", "card": [1, 2]}, "toast with a list card"),
        (
            {"op": "toast", "card": {"detail": "x", "muted": False}},
            "toast with a card with no heading",
        ),
        ({"op": "toast", "card": {"heading": "", "muted": False}}, "toast with an empty heading"),
        (
            {"op": "toast", "card": {"heading": "Listening", "detail": 12, "muted": False}},
            "toast with a non-string detail",
        ),
        (
            {"op": "toast", "card": {"heading": "Listening", "muted": "true"}},
            "toast with a non-bool muted",
        ),
    ]
    bad_cards = [c.get("card") for c, _ in bad_cases]
    for bad, name in bad_cases:
        assert handle_line(json.dumps(bad), engine) == "", (
            f"{name} is dropped without a line: a one-way op answers nothing, even problems"
        )
    assert all(
        c not in bad_cards
        for c in (card for operation, card in engine.calls if operation == "toast")
    ), "a dropped card never reaches the engine"
    crashy = FakeEngine(raise_on="toast")
    assert handle_line(request(op="toast", card=CARD), crashy) == "", (
        "an engine failure while toasting is swallowed: no line, no crash"
    )
    assert answer(request(op="hide"), crashy) == {"ok": True}, "the loop survives it"


def test_a_toast_placement_crosses_the_validator_untouched_and_an_unknown_one_is_dropped():
    """The command card carries placement "top"; the field is optional (the
    shipped state cards carry none, so their wire shape never changed) and
    a value outside the contract vocabulary is dropped by the validator —
    silently, like every toast outcome."""
    engine = FakeEngine()
    top_card = dict(CARD, placement="top")
    assert handle_line(request(op="toast", card=top_card), engine) == "", (
        "the top-pinned command card validates and answers nothing"
    )
    assert engine.calls[-1] == ("toast", top_card), (
        "the placement field reaches the engine unchanged"
    )
    centered = dict(CARD, placement="center")
    assert handle_line(request(op="toast", card=centered), engine) == "", (
        '"center" is the explicit default'
    )
    assert engine.calls[-1] == ("toast", centered), "an explicit center reaches the engine too"
    assert handle_line(request(op="toast", card=dict(CARD, placement="left")), engine) == "", (
        "a placement outside center|top is dropped: no line on a one-way op"
    )
    assert all(
        card.get("placement") != "left"
        for operation, card in engine.calls
        if operation == "toast" and card
    ), "the refused card never reaches the engine"
    assert handle_line(request(op="toast", card=CARD), engine) == "" and engine.calls[-1] == (
        "toast",
        CARD,
    ), "the field stays optional: the shipped cards carry no placement"


PICK_CARD = {
    "title": "Focus which window?",
    "rows": [{"num": 1, "text": "Konsole"}, {"num": 2, "text": "Konsole Settings"}],
}


def test_a_pick_request_hands_the_numbered_card_over_and_refuses_malformed_cards_naming_the_fault():
    """The pick card shares the pipe like the toast; a bad card is
    answered and refused, and the refusal names the field — never a
    caption, because the rows carry the apps' transient words."""
    engine = FakeEngine()
    got = answer(request(op="pick", card=PICK_CARD), engine)
    assert got == {"ok": True}, 'pick answers {"ok":true}'
    assert engine.calls == [("pick", PICK_CARD)], "pick hands the card over unchanged"
    gone = answer(request(op="pick", card=None), engine)
    assert gone == {"ok": True} and engine.calls[-1] == ("pick", None), "a null card means hide"
    no_field = answer(request(op="pick"), engine)
    assert no_field == {"ok": True} and engine.calls[-1] == ("pick", None), (
        "a pick with no card field reads as take-it-down"
    )
    bad_cases = [
        ({"op": "pick", "card": "which"}, "pick with a string card"),
        ({"op": "pick", "card": [PICK_CARD]}, "pick with a list card"),
        ({"op": "pick", "card": {"rows": PICK_CARD["rows"]}}, "pick with no title"),
        ({"op": "pick", "card": {"title": "", "rows": PICK_CARD["rows"]}}, "pick with empty title"),
        ({"op": "pick", "card": {"title": "Which?", "rows": []}}, "pick with no rows"),
        ({"op": "pick", "card": {"title": "Which?"}}, "pick with no rows field"),
        (
            {"op": "pick", "card": {"title": "Which?", "rows": [{"num": 1}]}},
            "pick with a row missing its text",
        ),
        (
            {"op": "pick", "card": {"title": "Which?", "rows": [{"num": "one", "text": "x"}]}},
            "pick with a non-integer num",
        ),
        (
            {"op": "pick", "card": {"title": "Which?", "rows": [{"num": 0, "text": "x"}]}},
            "pick with row zero — the rows are spoken numbers, they start at one",
        ),
        (
            {"op": "pick", "card": {"title": "Which?", "rows": [{"num": True, "text": "x"}]}},
            "pick with a bool num",
        ),
    ]
    for bad, name in bad_cases:
        got = answer(json.dumps(bad), engine)
        error = got.get("error", "")
        assert got.get("ok") is False and ("row" in error or "card" in error), (
            f"{name} is refused, naming the field: {error!r}"
        )
        assert "Konsole" not in error, "the error never carries a caption"
    crashy = FakeEngine(raise_on="pick")
    got = answer(request(op="pick", card=PICK_CARD), crashy)
    assert got.get("ok") is False and "pick failed" in got.get("error", ""), (
        "an engine failure while picking answers ok:false"
    )
    assert answer(request(op="hide"), crashy) == {"ok": True}, "the loop survives it"


def test_a_pick_paint_writes_the_pick_card_context_property_and_bumps_every_window():
    """Same discipline as confirm and toast: the property is written and
    the damage trick runs, or a software-GL stack ghosts the old card."""
    props: dict[str, object] = {}
    bumps: list[int] = []

    class Ctx:
        def setContextProperty(self, name: str, value: object) -> None:  # noqa: N802 - Qt name
            props[name] = value

    class Win:
        def setProperty(self, name: str, value: int) -> None:  # noqa: N802 - Qt name
            bumps.append(value)

    wins = [Win(), Win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    eng.pick(PICK_CARD)
    assert props["pickCard"] == PICK_CARD, "the card reaches the pickCard property"
    assert bumps == [1, 1], "both windows take damage on the new frame"
    eng.pick(None)
    assert props["pickCard"] == {}, "None paints the empty card (hidden)"
    assert bumps == [1, 1, 2, 2], "the hide damages too"


GRID_CARD = {
    "zones": [
        {"num": 1, "x": 0, "y": 0, "w": 426, "h": 266},
        {"num": 2, "x": 427, "y": 0, "w": 426, "h": 266},
    ]
}


def test_a_grid_request_hands_the_zones_over_and_refuses_malformed_cards_naming_the_field():
    """The grid card shares the pipe like the pick card; a zone is a rect
    and a number, so every refusal names a field and none can carry
    words."""
    engine = FakeEngine()
    got = answer(request(op="grid", card=GRID_CARD), engine)
    assert got == {"ok": True}, "grid answers ok"
    assert engine.calls == [("grid", GRID_CARD)], "grid hands the zones over unchanged"
    gone = answer(request(op="grid", card=None), engine)
    assert gone == {"ok": True} and engine.calls[-1] == ("grid", None), "a null card means hide"
    bad_cases = [
        ({"op": "grid", "card": "zones"}, "grid with a string card"),
        ({"op": "grid", "card": []}, "grid with an empty list"),
        ({"op": "grid", "card": {}}, "grid with no zones field"),
        ({"op": "grid", "card": {"zones": []}}, "grid with no zones"),
        ({"op": "grid", "card": {"zones": [{"num": 1, "x": 0}]}}, "grid zone missing keys"),
        (
            {"op": "grid", "card": {"zones": [{"num": 0, "x": 0, "y": 0, "w": 1, "h": 1}]}},
            "grid zone zero — the zones are spoken numbers, they start at one",
        ),
        (
            {"op": "grid", "card": {"zones": [{"num": 1, "x": "0", "y": 0, "w": 1, "h": 1}]}},
            "grid zone with a string coordinate",
        ),
    ]
    for bad, name in bad_cases:
        got = answer(json.dumps(bad), engine)
        assert got.get("ok") is False and ("zone" in got.get("error", "") or "card" in got.get("error", "")), (
            f"{name} is refused, naming the field: {got!r}"
        )
    crashy = FakeEngine(raise_on="grid")
    got = answer(request(op="grid", card=GRID_CARD), crashy)
    assert got.get("ok") is False and "grid failed" in got.get("error", ""), (
        "an engine failure while gridding answers ok:false"
    )
    assert answer(request(op="hide"), crashy) == {"ok": True}, "the loop survives it"


def test_a_grid_paint_writes_the_zone_context_property_and_bumps_every_window():
    """Same discipline as pick: the property is written and the damage
    trick runs — a drilled grid that ghosts its old zones would aim the
    speaker at zones the screen no longer shows."""
    props: dict[str, object] = {}
    bumps: list[int] = []

    class Ctx:
        def setContextProperty(self, name: str, value: object) -> None:  # noqa: N802 - Qt name
            props[name] = value

    class Win:
        def setProperty(self, name: str, value: int) -> None:  # noqa: N802 - Qt name
            bumps.append(value)

    wins = [Win(), Win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    eng.grid(GRID_CARD)
    assert props["gridCard"] == GRID_CARD, "the zones reach the gridCard property"
    assert bumps == [1, 1], "both windows take damage on the new frame"
    eng.grid(None)
    assert props["gridCard"] == {}, "None paints the empty card (hidden)"
    assert bumps == [1, 1, 2, 2], "the hide damages too"


def test_a_grab_request_writes_one_png_per_mapped_window_and_reports_failures_instead_of_faking_ok():
    """The surface photographs itself. kwin_wayland has no safe
    screen-capture tool (grim has no capture protocol and `spectacle -b`
    crashes the compositor), so the helper renders its own window with
    `grabWindow()`; Python does the render and the write, and the answer
    means the PNG is on disk."""

    class Ctx:
        def setContextProperty(self, name, value):  # noqa: N802 - Qt name the helper calls
            pass

    class Image:
        def __init__(self, null=False, fails=False):
            self.null = null
            self.fails = fails
            self.saved: list[str] = []

        def isNull(self):  # noqa: N802 - Qt name the helper calls
            return self.null

        def save(self, path):
            self.saved.append(path)
            return not self.fails

    def win(visible=True, null=False, fails=False):
        class W:
            def __init__(self):
                self.image = Image(null=null, fails=fails)

            def isVisible(self):  # noqa: N802 - Qt name the helper calls
                return visible

            def grabWindow(self):  # noqa: N802 - Qt name the helper calls
                return self.image

        return W()

    wins = [win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng)
    assert got == {"ok": True} and wins[0].image.saved == ["/tmp/panel.png"], (
        'grab answers {"ok":true} only after the file was written'
    )
    wins = [win(), win(), win()]
    eng = QtEngine(Ctx(), wins, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng)
    assert got == {"ok": True} and [w.image.saved for w in wins] == [
        ["/tmp/panel.png"],
        ["/tmp/panel-2.png"],
        ["/tmp/panel-3.png"],
    ], "every mapped screen gets its own file"
    hidden = [win(visible=False)]
    eng2 = QtEngine(Ctx(), hidden, lambda: None)
    got = answer(request(op="grab", path="/tmp/panel.png"), eng2)
    assert (
        got.get("ok") is False
        and "grab failed" in got.get("error", "")
        and hidden[0].image.saved == []
    ), "a surface that is not mapped is reported, not faked"
    blank = [win(null=True)]
    got = answer(request(op="grab", path="/tmp/panel.png"), QtEngine(Ctx(), blank, lambda: None))
    assert (
        got.get("ok") is False
        and "grab failed" in got.get("error", "")
        and blank[0].image.saved == []
    ), "a surface that renders nothing is reported, not faked"
    unwritable = [win(fails=True)]
    got = answer(
        request(op="grab", path="/tmp/panel.png"), QtEngine(Ctx(), unwritable, lambda: None)
    )
    assert (
        got.get("ok") is False
        and "grab failed" in got.get("error", "")
        and unwritable[0].image.saved == ["/tmp/panel.png"]
    ), "a refused file write is reported and the attempt is visible"
    for bad, name in [
        ({"op": "grab"}, "grab with no path"),
        ({"op": "grab", "path": "panel.png"}, "grab with a relative path"),
        ({"op": "grab", "path": "/tmp/panel.jpg"}, "grab with a non-png path"),
        ({"op": "grab", "path": 7}, "grab with a number"),
    ]:
        got = answer(json.dumps(bad), FakeEngine())
        assert got.get("ok") is False and "grab" in got.get("error", ""), (
            f"{name} is refused: {got.get('error')}"
        )
    qml = CONFIRM_QML.read_text()
    assert "grabToImage" not in qml and "grabPath" not in qml, (
        "the panel does not photograph itself (grabToImage answers nothing "
        "on the software-GL wayland guest)"
    )
    helper = OVERLAY_PY.read_text()
    assert "window.grabWindow()" in helper and "image.save(target)" in helper, (
        "the helper renders through its own window"
    )


def test_blank_lines_answer_nothing():
    engine = FakeEngine()
    for blank in ("", "   ", "\n", "\t \n"):
        assert handle_line(blank, engine) == "", f"blank {blank!r} answers nothing"
    assert engine.calls == [], "blank lines never reach the engine"


def test_engine_failure_is_reported_not_fatal():
    engine = FakeEngine(raise_on="show")
    got = answer(request(op="show", chips=CHIPS), engine)
    assert got.get("ok") is False, "engine crash answers ok:false"
    assert "show failed" in got.get("error", ""), "engine crash names the failing call"
    assert answer(request(op="hide"), engine) == {"ok": True}, "engine crash keeps the loop alive"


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
    assert not offenders, "no PySide6 import at module level"


def test_qt_engine_paints_through_the_context():
    """QtEngine is Qt-free by design: real class, fake context and windows.
    show/hide must land the list on the shared `chips` context property and
    bump every window's repaintTick so the whole surface takes damage."""

    class FakeWindow:
        def __init__(self):
            self.props: dict[str, object] = {}

        def setProperty(self, name: str, value: object) -> None:  # noqa: N802 - Qt name the helper calls
            self.props[name] = value

    class FakeContext:
        def __init__(self):
            self.writes: list[tuple[str, object]] = []

        def setContextProperty(self, name: str, value: object) -> None:  # noqa: N802 - Qt name the helper calls
            self.writes.append((name, value))

    ctx = FakeContext()
    wins = [FakeWindow(), FakeWindow()]
    quit_calls: list[bool] = []
    eng = QtEngine(ctx, wins, lambda: quit_calls.append(True))
    chips = [{"num": 1, "label": "1", "x": 5, "y": 6}]
    eng.show(chips)
    assert ctx.writes == [("chips", chips)], "show writes the chips through the context"
    assert all(w.props.get("repaintTick") == 1 for w in wins), (
        "show bumps repaintTick on every window"
    )
    eng.hide()
    assert ctx.writes[-1] == ("chips", []), "hide clears the chips through the context"
    assert all(w.props.get("repaintTick") == 2 for w in wins), "hide bumps repaintTick again"
    eng.toast({"heading": "Listening", "detail": "Press again to stop", "muted": False})
    assert ctx.writes[-1] == (
        "toast",
        {"heading": "Listening", "detail": "Press again to stop", "muted": False},
    ), "toast writes the card through the toast context property"
    assert all(w.props.get("repaintTick") == 3 for w in wins), "toast bumps repaintTick"
    eng.toast(None)
    assert ctx.writes[-1] == ("toast", {}), "a null toast writes the empty payload (the card hides)"
    assert all(w.props.get("repaintTick") == 4 for w in wins), (
        "the null toast bumps repaintTick too"
    )
    assert [name for name, _ in ctx.writes].count("chips") == 2 and all(
        name != "confirm" for name, _ in ctx.writes
    ), "toasting never rewrites the chips or the panel"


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
    main = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
    ordered = []
    for node in ast.walk(main):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                node.func.attr == "setContextProperty"
                and node.args
                and getattr(node.args[0], "value", None) == "chips"
            ):
                ordered.append(("define", node.lineno))
            if node.func.attr == "load":
                ordered.append(("load", node.lineno))
    assert any(kind == "define" for kind, _ in ordered), "main defines the chips context property"
    assert any(kind == "load" for kind, _ in ordered), "main loads the qml"
    assert min(line for kind, line in ordered if kind == "define") < min(
        line for kind, line in ordered if kind == "load"
    ), "chips is defined before the qml load"
    engine = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    paint = next(
        n for n in ast.walk(engine) if isinstance(n, ast.FunctionDef) and n.name == "_paint"
    )
    attrs = [
        n.func.attr
        for n in ast.walk(paint)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    assert "setContextProperty" in attrs, "QtEngine._paint writes chips through the context"
    assert "setProperty" in attrs, "QtEngine._paint bumps the repaint tick"
    assert "property var chips" not in qml, "qml does not declare a chips root property"
    assert "property int repaintTick" in qml, "qml declares the repaint tick"
    assert "repaintTick % 2" in qml, "qml tint rect binds the repaint tick"


def test_main_and_the_qt_engine_wire_the_confirm_panel_through_one_context_property():
    """The panel is painted from three files and one context property.
    The Python writes `confirm` (never a root property; see
    test_main_registers_the_chips_context_property_before_loading_the_qml), ConfirmPanel.qml reads the
    fields the daemon sends, and each compositor host wires the component
    in. A missing needle here is a panel that shows nothing on that
    stack."""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
    defined = [
        n.args[0].value
        for n in ast.walk(main)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "setContextProperty"
        and n.args
        and isinstance(n.args[0], ast.Constant)
    ]
    assert {"chips", "confirm", "theme"} <= set(defined), (
        "main registers the chips, the panel and the theme before the load"
    )
    engine = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    confirm_fn = next(
        n for n in ast.walk(engine) if isinstance(n, ast.FunctionDef) and n.name == "confirm"
    )
    assert any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "setContextProperty"
        and n.args
        and getattr(n.args[0], "value", None) == "confirm"
        for n in ast.walk(confirm_fn)
    ), "QtEngine.confirm writes the panel through the context"
    assert any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "setProperty"
        for n in ast.walk(confirm_fn)
    ), "QtEngine.confirm bumps the repaint tick"
    # A surface that fails to compile otherwise looks healthy: the wire
    # keeps answering {"ok":true} over nothing (guest xcb).
    assert any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "loadUrl"
        for n in ast.walk(main)
    ) and "overlay: qml error:" in ast.get_source_segment(OVERLAY_PY.read_text(), main), (
        "main compiles the qml and prints the loader's error lines"
    )
    assert "overlay: theme" in ast.get_source_segment(OVERLAY_PY.read_text(), main), (
        "main names the chosen theme on stderr"
    )


def test_both_compositor_hosts_embed_the_confirm_panel_and_keep_it_click_through():
    hints = OVERLAY_QML.read_text()
    panel_qml = PANEL_QML.read_text()
    assert "ConfirmPanel {" in hints, "the wayland host embeds the panel"
    assert "WindowTransparentForInput" in hints and "KeyboardInteractivityNone" in hints, (
        "the wayland host keeps the panel click-through"
    )
    assert (
        "Qt.FramelessWindowHint" in panel_qml
        and "Qt.WindowStaysOnTopHint" in panel_qml
        and "Qt.WindowTransparentForInput" in panel_qml
        and "Qt.X11BypassWindowManagerHint" in panel_qml
    ), "the x11 host is a frameless override-redirect window"
    assert "ConfirmPanel {" in panel_qml, "the x11 host embeds the panel too"


def test_confirm_panel_qml_paints_the_panel_from_the_confirm_property_without_final_overrides():
    confirm_qml = CONFIRM_QML.read_text()
    assert 'property var arm: (typeof confirm !== "undefined" && confirm' in confirm_qml, (
        "both hosts use the confirm context property"
    )
    # A QQuickItem FINAL property override breaks the surface at compile
    # time, and a surface that fails to compile otherwise looks healthy:
    # the wire keeps answering {"ok":true} over nothing (guest xcb).
    for banned in ("property var data", "property int left", "onDataChanged"):
        assert banned not in confirm_qml, f"no QQuickItem FINAL property overridden ({banned})"
    # The dialog paints action, target and seconds only. title, gesture
    # and cancel stay in the payload unpainted: the dialog shape is the
    # confirmation and the "Say Yes"/"Say No" captions are the gestures,
    # so a re-pin here changes what the speaker sees, not the wire
    for field in ("action", "target", "seconds"):
        assert f"panel.arm.{field}" in confirm_qml, f"ConfirmPanel.qml reads the {field} field"
    for field in ("title", "gesture", "cancel"):
        assert f"panel.arm.{field}" not in confirm_qml, (
            f"ConfirmPanel.qml does not paint the {field} field"
        )
    assert "typeof theme" in confirm_qml and "property bool dark:" in confirm_qml, (
        "ConfirmPanel.qml reads the guarded theme context property"
    )
    assert '"Say \\u201CNo\\u201D"' in confirm_qml and '"Say \\u201CYes\\u201D"' in confirm_qml, (
        "the two gesture affordances carry their captions"
    )
    assert "MouseArea" not in confirm_qml, "the buttons are affordances, not widgets"
    assert "width: 430" in confirm_qml, "the dialog has the mockup's fixed width"
    for needle, name in [
        ("Timer {", "a per-second countdown tick"),
        ("onArmChanged: panel.shownAt = panel.localTick", "a re-arm restarts the bar"),
        ("visible: panel.shown", "an empty payload hides the panel"),
        ("repaintTick % 2", "the software-GL damage trick"),
    ]:
        assert needle in confirm_qml, f"ConfirmPanel.qml has {name}"


def test_main_and_the_qt_engine_wire_the_mode_toast_through_one_context_property():
    """The toast is painted from three files and one context property.
    main() registers `toast` EMPTY before the load (the chips' and the
    panel's rule: a binding to a context property missing at load is
    never re-armed), QtEngine.toast writes that same property and bumps
    the repaint tick, both host windows embed ModeToast, and ModeToast.qml
    reads the payload in the panel's dialog geometry. A missing needle
    here is a card that shows nothing on that stack."""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
    ordered = []
    for node in ast.walk(main):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                node.func.attr == "setContextProperty"
                and node.args
                and getattr(node.args[0], "value", None) == "toast"
            ):
                ordered.append(("define", node.lineno))
            if node.func.attr == "load" and node.lineno:
                ordered.append(("load", node.lineno))
    assert any(kind == "define" for kind, _ in ordered), (
        "main registers the empty toast context property"
    )
    assert min(line for kind, line in ordered if kind == "define") < min(
        line for kind, line in ordered if kind == "load"
    ), "toast is registered before the qml load"
    engine = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "QtEngine")
    toast_fn = next(
        n for n in ast.walk(engine) if isinstance(n, ast.FunctionDef) and n.name == "toast"
    )
    assert any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "setContextProperty"
        and n.args
        and getattr(n.args[0], "value", None) == "toast"
        for n in ast.walk(toast_fn)
    ), "QtEngine.toast writes the card through the context"
    assert any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "setProperty"
        for n in ast.walk(toast_fn)
    ), "QtEngine.toast bumps the repaint tick"


def test_both_compositor_hosts_embed_the_mode_toast():
    hints = OVERLAY_QML.read_text()
    panel_qml = PANEL_QML.read_text()
    assert "ModeToast {" in hints, "the wayland host embeds the toast"
    assert "ModeToast {" in panel_qml, "the x11 host embeds the toast too"


def test_mode_toast_qml_paints_the_card_from_the_toast_property_without_final_overrides():
    toast_qml = TOAST_QML.read_text()
    assert 'property var card: (typeof toast !== "undefined" && toast' in toast_qml, (
        "ModeToast.qml reads the guarded toast context property"
    )
    # Item declares `data` and `left` FINAL; overriding them breaks the
    # window at compile time (guest xcb).
    for banned in ("property var data", "property int left", "onDataChanged"):
        assert banned not in toast_qml, (
            f"ModeToast.qml overrides no QQuickItem FINAL property ({banned})"
        )
    assert "id: toast\n" not in toast_qml and "id: toastCard" in toast_qml, (
        "the toast id does not shadow the context property"
    )
    assert "width: 430" in toast_qml, "the dialog has the mockup's fixed width"
    for needle, name in [
        ("radius: 8", "the Breeze radius"),
        ("anchors.leftMargin: 68", "the detail indented to the heading column"),
        ("width: 34", "the 34px mic glyph"),
        ("font.pixelSize: 16", "the 16px bold heading"),
        ("font.pixelSize: 13", "the 13px detail"),
        ("Behavior on opacity", "the implicit fade (Behavior, not a manual restart)"),
        ("enabled: !toastCard.shown", "the pop-in rule — no fade while showing"),
        ("duration: 120", "the 120 ms fade-out"),
        ("id: micGlyph", "the bound scene-graph mic glyph (no cached paint)"),
        ("toastCard.muted", "the muted diagonal-slash rule"),
        ("repaintTick % 2", "the software-GL damage trick"),
        ("visible: toastCard.shown", "an empty payload hides the card"),
    ]:
        assert needle in toast_qml, f"ModeToast.qml has {name}"


def test_mode_toast_qml_grows_no_timer_no_input_and_no_imperative_fade():
    toast_qml = TOAST_QML.read_text()
    # The daemon owns the hold: the QML must not grow a timer, a
    # self-hide or any input affordance of its own. Only the implicit
    # Behavior may touch the fade: a manually restarted NumberAnimation
    # left the card permanently at opacity 0 with every binding claiming
    # it was shown
    for banned in (
        "Timer {",
        "MouseArea",
        "focus:",
        "toastCard.opacity =",
        "onPaint",
        "requestPaint",
    ):
        assert banned not in toast_qml, (
            f"ModeToast.qml has no {banned} (daemon-owned hold, "
            "input-transparent surface, no imperative fade)"
        )


def test_stdin_rides_the_qt_event_loop():
    """main() feeds stdin through a QSocketNotifier and runs app.exec():
    a blocking readline() between requests starves the QSG render thread,
    and the first show then answers ok but never paints until a second
    show"""
    tree = ast.parse(OVERLAY_PY.read_text())
    main = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
    attrs = [
        n.func.attr
        for n in ast.walk(main)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    assert "exec" in attrs, "main runs the Qt event loop"
    names = [n.id for n in ast.walk(main) if isinstance(n, ast.Name)]
    assert "QSocketNotifier" in names, "main watches stdin with a socket notifier"
    loops = [
        n
        for n in ast.walk(main)
        if isinstance(n, ast.While) and isinstance(n.test, ast.Constant) and n.test.value is True
    ]
    assert not loops, "no blocking while-True loop left in main"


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
        ('color: "transparent"', "transparent window"),
    ]:
        assert needle in text, f"qml has {name}"


def test_the_real_helper_process_answers_hide_with_ok_and_exits_zero_after_quit():
    """One real helper process, one hide, one answer. Needs distro PySide6
    and a compositor; the dev container has neither and takes the skip path."""
    if importlib.util.find_spec("PySide6") is None:
        pytest.skip("real helper needs distro PySide6")
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        pytest.skip("real helper needs a compositor (DISPLAY or WAYLAND_DISPLAY)")
    stdin_data = request(op="hide") + "\n" + request(op="quit") + "\n"
    try:
        done = subprocess.run(
            [sys.executable, str(OVERLAY_PY)],
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired as timed_out:
        raise AssertionError("real helper answers within 30s") from timed_out
    answers = []
    for line in done.stdout.splitlines():
        if not line.strip():
            continue
        try:
            answers.append(json.loads(line))
        except ValueError:
            answers.append({"ok": False, "error": "<answer is not json>"})
    answered_ok = any(a.get("ok") is True for a in answers)
    assert answered_ok, "real helper answers hide with ok"
    assert done.returncode == 0, "real helper exits 0 after quit"
    if not answered_ok or done.returncode != 0:
        print(f"  helper stderr: {done.stderr.strip()[-400:]}")
