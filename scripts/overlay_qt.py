#!/usr/bin/env python3
# PySide6 is host-only (KDE overlay); the dev container has no Qt bindings.
# pyright: reportMissingImports=false
"""Hint overlay helper: numbered chips on a Wayland layer-shell surface.

Production version of the spike: the same full-output,
transparent, input-invisible overlay window, but fed by JSON lines on stdin
instead of a demo file, so `linux_voice_access.overlay_helper` can raise and clear chips
inside a live hint session.

    {"op":"show","chips":[{"num":1,"label":"1","x":100,"y":176}]} -> {"ok":true}
    {"op":"hide"} -> {"ok":true}      {"op":"quit"} -> {"ok":true}, then exit
    {"op":"confirm","panel":{"title":"Confirm","action":"Close window",
                             "target":"Dolphin","gesture":"say YES or ...",
                             "cancel":"say NO to cancel","seconds":10}}
      -> {"ok":true}
    {"op":"confirm","panel":null} -> {"ok":true}   (panel down, chips untouched)
    {"op":"toast","card":{"heading":"Command mode","detail":"Voice commands
              only - dictation is off","muted":false}}   (no answer line)
    {"op":"toast","card":{"heading":"page down","detail":null,"muted":false,
              "placement":"top"}}   (no answer line)
      (an optional `placement` of "center" or "top"; "top" pins the card to
      the primary output's top edge — the command toast, ModeToast.qml)
    {"op":"toast","card":null}   (card down, panel untouched; no answer line)
    {"op":"grab","path":"/tmp/panel.png"} -> {"ok":true}
      (renders every mapped surface to that path; the PNG exists when the
      answer arrives, one file per screen: `-2`, `-3` ... before `.png`)

The `grab` op exists for the evidence path: kwin_wayland offers no
screen-capture protocol to `grim`, and the usual fallback `spectacle -b` is the
tool that crashes kwin_wayland, so the only safe photograph of the panel is one
the surface takes of itself.

The `confirm` panel is the confirmation surface: the
daemon times the armed window, this process only paints the countdown it was
given, and the panel coexists with the chips — a hint session and an arm can
be up at the same time.

The `toast` card is the mode-state surface: a mode switch, a mic
arm/disarm, the startup card or a microphone failure names itself here. The
DAEMON owns every hold (`linux_voice_access.toast.ModeToast`), so this process never
hides a card by itself — it paints the card it was given, and only
`card: null` takes it down. The toast answers nothing: the daemon writes it
without waiting (overlay_helper's `_write`), and every other op's answer is
read one-for-one, so a toast that printed a line would have that line read
back as the NEXT request's answer.

The `pick` card is the numbered window-choice surface
(`switch to <name>`): a small centered panel listing `1: <caption>` ... one
row per candidate window. Like the toast, this process paints the card
it is given and only `card: null` takes it down; the spoken-number
dialogue — a number, `cancel`, a focus change, or the timeout — is the
daemon's (executors' focus pick), and the card comes down when one of
those lands.

The `grid` card is the voice-mouse grid surface (`show grid`): nine
numbered zones over the focused output, each zone an absolute rect the
daemon computed (`zones`: `{"num": int, "x", "y", "w", "h"}`). Like the
pick card, this process only paints the payload it is given and only
`card: null` takes it down; the drill dialogue, the drill math, the click
and the timeout are the daemon's (grid.py). Zones never take input: the
surface stays click-through on both stacks, exactly like every other
card here.

No keyboard focus, no pointer grabs, no exclusive zone: the hint session acts
through AT-SPI and the confirmation is spoken, so this surface must never take
input from the application under it. Losing it must cost a hint or an arm,
never the session — that is why the daemon owns it as a separate process.

Run this with the SYSTEM python3 (distro PySide6): the layer-shell-qt QML
plugin is built against the system Qt, and PyPI PySide6 would load a second Qt
into the process. PySide6 stays out of the module top level so the protocol can
be tested without Qt or a display (tests/test_overlay_qt.py).

Per-stack surface (AGENTS.md #7): on Wayland both the chips and the panel ride
the layer-shell window (`KeyboardInteractivityNone`, so mapping it cannot steal
focus). On X11 layer-shell does not exist, so `main()` loads the plain
frameless, input-transparent window instead (`overlay_panel.qml`) and only the
panel is drawn there — the hint chips stay Wayland-only behind the daemon's
stack gate.
"""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path
from typing import Protocol
from collections.abc import Callable


class ChipEngine(Protocol):
    """The engine surface handle_line uses: QtEngine in production, a
    recorder in tests — the protocol the handle_line docstring promised."""

    def show(self, chips: list[dict[str, object]]) -> None: ...
    def hide(self) -> None: ...
    def confirm(self, panel: dict[str, object] | None) -> None: ...
    def toast(self, card: dict[str, object] | None) -> None: ...
    def pick(self, card: dict[str, object] | None) -> None: ...
    def grid(self, card: dict[str, object] | None) -> None: ...
    def grab(self, path: str) -> None: ...
    def quit(self) -> None: ...


class GrabbedImage(Protocol):
    """What QtEngine.grab reads off a grabbed surface (a QImage in
    production: PySide6 is untyped, so the shapes we rely on are named).
    The method names mirror Qt's API — structural typing needs them
    spelled exactly as PySide6 spells them, which N802 cannot know."""

    def isNull(self) -> bool: ...  # noqa: N802
    def save(self, path: str) -> bool: ...


class OverlaySurface(Protocol):
    """One layer-shell window as the engine uses it: repaint nudges,
    visibility, and a rendered grab. Qt spelling, see GrabbedImage."""

    def setProperty(self, name: str, value: object) -> bool: ...  # noqa: N802
    def isVisible(self) -> bool: ...  # noqa: N802
    def grabWindow(self) -> GrabbedImage: ...  # noqa: N802


class QmlRootContext(Protocol):
    """The root context as the engine uses it: context properties only.
    Qt spelling, see GrabbedImage."""

    def setContextProperty(self, name: str, value: object) -> None: ...  # noqa: N802


#: The surface contract lives next to this file, one window instantiated per
#: screen: the layer-shell file on Wayland, the plain window where layer-shell
#: does not exist (X11) — `main()` picks by `QGuiApplication.platformName()`.
QML_FILE = Path(__file__).with_name("overlay_hints.qml")
PANEL_FILE = Path(__file__).with_name("overlay_panel.qml")

#: A chip is a label at a position; anything else in the request is ignored.
CHIP_KEYS = ("num", "label", "x", "y")

#: The confirmation panel's fields: strings plus an int countdown.
CONFIRM_KEYS = ("title", "action", "target", "gesture", "cancel")
CONFIRM_SECONDS = "seconds"

#: The toast card's optional placement values: "center" (the shipped
#: card) or "top" (the command toast, primary output's top edge).
TOAST_PLACEMENTS = ("center", "top")

#: The pick card's fields: a string title plus numbered rows, each row an
#: int and a string.
PICK_KEYS = ("title", "rows")
PICK_ROW_KEYS = ("num", "text")

#: The grid card's fields: nine numbered zones, each an absolute rect in
#: global coordinates (the daemon's arithmetic; the QML subtracts the
#: output origin like it does for chips).
GRID_KEYS = ("zones",)
GRID_ZONE_KEYS = ("num", "x", "y", "w", "h")


def _resolve_theme() -> str:
    """'dark' or 'light' for the confirmation panel: the desktop's
    own colour-scheme hint, resolved once, before any QML loads. The panel
    binds its whole Breeze palette to this one word. Qt only grew
    QStyleHints.colorScheme() in 6.8; anything older, any unexpected value
    and any error falls back to 'dark', the palette KDE ships with, so the
    helper never dies over a missing hint. Must be called after the
    QGuiApplication exists."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light:
            return "light"
    except Exception:
        pass
    return "dark"


def _answer(**fields: object) -> str:
    return json.dumps(fields)


def _problem(what: str) -> str:
    return _answer(ok=False, error=what)


def _clean_chips(raw: object) -> tuple[list[dict[str, object]], str]:
    """Validate the chip payload: (chips, "") or ([], named problem).

    Shapes are checked, values are not: a chip off-screen is the compositor's
    business, a chip with no coordinates is a broken request.
    """
    if not isinstance(raw, list):
        return [], "show needs a chips list"
    for i, chip in enumerate(raw):
        if not isinstance(chip, dict):
            return [], f"chip {i} is not an object"
        missing = [key for key in CHIP_KEYS if key not in chip]
        if missing:
            return [], f"chip {i} misses {', '.join(missing)}"
        for key in ("num", "x", "y"):
            if not isinstance(chip[key], int):
                return [], f"chip {i} has a non-integer {key}"
        if not isinstance(chip["label"], str):
            return [], f"chip {i} has a non-string label"
    return raw, ""


def _clean_confirm(raw: object) -> tuple[dict[str, object] | None, str]:
    """Validate the confirmation panel payload: (panel, "") or (None, named
    problem). `null` means "take the panel down" and is a valid request, not a
    problem. Names the field and never the value — the panel's strings are the
    speaker's transient content (AGENTS.md #3) and an error line rides the pipe
    into the daemon's stderr, where logs keep counts and fixed words only."""
    if raw is None:
        return None, ""
    if not isinstance(raw, dict):
        return None, "confirm needs a panel object or null"
    missing = [key for key in CONFIRM_KEYS if not isinstance(raw.get(key), str)]
    if missing:
        return None, f"panel misses string field(s): {', '.join(missing)}"
    seconds = raw.get(CONFIRM_SECONDS)
    if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0:
        return None, f"panel field {CONFIRM_SECONDS} must be an int >= 0"
    return raw, ""


def _clean_toast(raw: object) -> tuple[dict[str, object] | None, str]:
    """Validate the toast card: (card, "") or (None, named problem).
    `null` means "take the card down" and is a valid request, not a problem.
    Like `_clean_confirm`, an error names the field and never the value —
    the discipline stays one rule: the pipe's error lines ride into the
    daemon's stderr. `placement` is optional (an absent field means the
    shipped centered card); a value outside TOAST_PLACEMENTS is contract
    vocabulary, not content, so naming the legal words is safe."""
    if raw is None:
        return None, ""
    if not isinstance(raw, dict):
        return None, "toast needs a card object or null"
    if not isinstance(raw.get("heading"), str) or not raw.get("heading"):
        return None, "card field heading must be a non-empty string"
    detail = raw.get("detail")
    if detail is not None and not isinstance(detail, str):
        return None, "card field detail must be a string or null"
    if not isinstance(raw.get("muted"), bool):
        return None, "card field muted must be a bool"
    placement = raw.get("placement")
    if placement is not None and placement not in TOAST_PLACEMENTS:
        return None, 'card field placement must be "center" or "top"'
    return raw, ""


def _clean_pick(raw: object) -> tuple[dict[str, object] | None, str]:
    """Validate the pick card: (card, "") or (None, named problem).
    `null` means "take the card down". Like the other panel payloads an
    error names the field and never the value: the rows carry window
    captions (the apps' transient words) and the pipe's error lines ride
    into the daemon's stderr, where logs keep counts and fixed words."""
    if raw is None:
        return None, ""
    if not isinstance(raw, dict):
        return None, "pick needs a card object or null"
    missing = [key for key in PICK_KEYS if key not in raw]
    if missing:
        return None, f"card misses field(s): {', '.join(missing)}"
    if not isinstance(raw["title"], str) or not raw["title"]:
        return None, "card field title must be a non-empty string"
    rows = raw["rows"]
    if not isinstance(rows, list) or not rows:
        return None, "card field rows must be a non-empty list"
    for position, row in enumerate(rows):
        if not isinstance(row, dict):
            return None, f"row {position} is not an object"
        missing_row = [key for key in PICK_ROW_KEYS if key not in row]
        if missing_row:
            return None, f"row {position} misses {', '.join(missing_row)}"
        num = row["num"]
        if not isinstance(num, int) or isinstance(num, bool) or num < 1:
            return None, f"row {position} has a bad num"
        if not isinstance(row["text"], str):
            return None, f"row {position} has a non-string text"
    return raw, ""


def _clean_grid(raw: object) -> tuple[dict[str, object] | None, str]:
    """Validate the grid card: (card, "") or (None, named problem).
    `null` means "take the grid down". Coordinates and counts are the only
    fields the pipe ever carries here — a zone is a rect and a number,
    never words — so the error lines stay as safe as the payload."""
    if raw is None:
        return None, ""
    if not isinstance(raw, dict):
        return None, "grid needs a card object or null"
    missing = [key for key in GRID_KEYS if key not in raw]
    if missing:
        return None, f"card misses field(s): {', '.join(missing)}"
    zones = raw["zones"]
    if not isinstance(zones, list) or not zones:
        return None, "card field zones must be a non-empty list"
    for position, zone in enumerate(zones):
        if not isinstance(zone, dict):
            return None, f"zone {position} is not an object"
        missing_zone = [key for key in GRID_ZONE_KEYS if key not in zone]
        if missing_zone:
            return None, f"zone {position} misses {', '.join(missing_zone)}"
        num = zone["num"]
        if not isinstance(num, int) or isinstance(num, bool) or num < 1:
            return None, f"zone {position} has a bad num"
        for key in ("x", "y", "w", "h"):
            value = zone[key]
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return None, f"zone {position} has a non-numeric {key}"
    return raw, ""


def _clean_grab(raw: object) -> tuple[str, str]:
    """Validate a grab request: (path, "") or ("", named problem). The path is
    a fixture path the caller chose, not content, so naming it in an error is
    fine; it must be absolute and end in .png so a typo cannot overwrite
    something by accident."""
    if not isinstance(raw, str) or not raw.startswith("/") or not raw.endswith(".png"):
        return "", "grab needs an absolute path ending in .png"
    return raw, ""


def handle_line(line: str, engine: ChipEngine) -> str:
    """One request line in, one answer line out; "" for a blank line and
    for a toast, which is one-way and never answers (see the toast
    branch).

    `engine` is anything with `show(chips)`, `hide()` and `quit()`: `QtEngine`
    in production, a recorder in tests. A bad request is answered and the loop
    keeps serving, because throwing away the overlay over one malformed pipe
    line would cost every later hint in the session.
    """
    if not line.strip():
        return ""
    try:
        request = json.loads(line)
    except ValueError as exc:
        return _problem(f"bad json: {exc.__class__.__name__}")
    if not isinstance(request, dict):
        return _problem("request is not a JSON object")
    if "op" not in request:
        return _problem("request has no op")

    op = request["op"]
    if op == "show":
        chips, problem = _clean_chips(request.get("chips"))
        if problem:
            return _problem(problem)
        return _dispatch(engine.show, chips)
    if op == "hide":
        return _dispatch(engine.hide)
    if op == "confirm":
        panel, problem = _clean_confirm(request.get("panel"))
        if problem:
            return _problem(problem)
        return _dispatch(engine.confirm, panel)
    if op == "toast":
        # One-way like the daemon's send (overlay_helper writes a toast
        # and never reads): every toast outcome is silent, because an
        # answer line here would be read by the NEXT request's _request
        # and desync the one-to-one pairing. A malformed card or a
        # raising paint is dropped like the daemon drops the whole
        # surface: cards are indication, never contract.
        card, problem = _clean_toast(request.get("card"))
        if problem:
            return ""
        with contextlib.suppress(Exception):
            engine.toast(card)
        return ""
    if op == "pick":
        card, problem = _clean_pick(request.get("card"))
        if problem:
            return _problem(problem)
        return _dispatch(engine.pick, card)
    if op == "grid":
        card, problem = _clean_grid(request.get("card"))
        if problem:
            return _problem(problem)
        return _dispatch(engine.grid, card)
    if op == "grab":
        path, problem = _clean_grab(request.get("path"))
        if problem:
            return _problem(problem)
        return _dispatch(engine.grab, path)
    if op == "quit":
        return _dispatch(engine.quit)
    return _problem(f"unknown op: {op!r}")


def _dispatch(call: Callable[..., object], *args: object) -> str:
    """Run one engine call; a surface that cannot answer is reported, never
    allowed to take the process down with it."""
    try:
        call(*args)
    except Exception as exc:
        return _problem(f"{getattr(call, '__name__', 'engine')} failed: {exc.__class__.__name__}")
    return _answer(ok=True)


class QtEngine:
    """The real engine: one layer-shell window per screen, all fed by the
    shared `chips` context property.

    Qt never appears here: `main()` injects the root context, the windows
    and the quit callable, so this class is just the chip surface of the
    protocol. The windows are kept in a list on purpose — Qt deletes a QML
    object once Python's last reference goes away, and a deleted window
    means no overlay.

    Writes go through setContextProperty, and `main()` registers the empty
    list BEFORE loading the QML: a `model: chips` binding that raises
    "chips is not defined" at instantiation is never re-armed later, which
    is how a run can answer ok while painting nothing.
    (A declared root property written via setProperty() after load is also
    dead — the guest probe proved the property updates and the delegates
    never paint.) Each write also bumps the QML `repaintTick` so the whole
    surface takes damage; software-GL stacks otherwise ghost stale chips.
    """

    def __init__(
        self, context: QmlRootContext, windows: list[OverlaySurface], quitter: Callable[[], None]
    ) -> None:
        self._context = context
        self.windows = windows
        self._quitter = quitter
        self.quit_requested = False
        self._tick = 0

    def _paint(self, chips: list[dict[str, object]]) -> None:
        self._context.setContextProperty("chips", chips)
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def show(self, chips: list[dict[str, object]]) -> None:
        self._paint(chips)

    def hide(self) -> None:
        self._paint([])

    def confirm(self, panel: dict[str, object] | None) -> None:
        """Draw (or, with None, take down) the confirmation panel. Same
        discipline as the chips: the context property is written, then every
        window's `repaintTick` bumps so a software-GL stack cannot ghost the
        old frame. The countdown is the panel's own field — the daemon owns the
        deadline and this process only paints what it was told."""
        self._context.setContextProperty("confirm", panel or {})
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def toast(self, card: dict[str, object] | None) -> None:
        """Draw (or, with None, take down) the mode-state card. Same
        discipline as `confirm`: the context property is written, then every
        window's `repaintTick` bumps so a software-GL stack cannot ghost the
        old frame. A card may carry `placement` ("top" pins it to the
        primary output's top edge — the command toast); this process still
        only paints what it was given, and the hold is the daemon's."""
        self._context.setContextProperty("toast", card or {})
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def pick(self, card: dict[str, object] | None) -> None:
        """Draw (or, with None, take down) the numbered pick card. Same
        discipline as `toast`: the context property is written, then every
        window's `repaintTick` bumps so a software-GL stack cannot ghost
        the old frame. The number dialogue is the daemon's; this process
        only paints the rows it was given."""
        self._context.setContextProperty("pickCard", card or {})
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def grid(self, card: dict[str, object] | None) -> None:
        """Draw (or, with None, take down) the voice-mouse grid. Same
        discipline as `pick`: the context property is written, then every
        window's `repaintTick` bumps so a software-GL stack cannot ghost
        the old frame. The zones arrive as absolute rects; the QML
        subtracts each output's origin, so the grid covers the output it
        lands on and nothing else. The drill dialogue, the drill math and
        the click are the daemon's (grid.py); this process only paints."""
        self._context.setContextProperty("gridCard", card or {})
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def grab(self, path: str) -> None:
        """Render every mapped surface into a PNG and return when the files exist.

        Why here instead of a screenshot tool: the picture is evidence for a
        card that must run on kwin_wayland, where the compositor offers no
        screen-capture protocol to `grim` and the fallback (`spectacle -b`) is
        the tool that crashes kwin_wayland (AGENTS.md #7). `grabWindow()` renders
        this window's own scene graph, so it needs no compositor cooperation.
        It is also the only render-to-file path that answers at all on the
        software-GL wayland guest —
        `QQuickItem.grabToImage` never calls back there, on either surface host.

        One screen per file: the panel draws on every screen, so the first
        mapped surface writes `path` and the others insert `-2`, `-3` ... before
        the extension.
        """
        mapped = [window for window in self.windows if window.isVisible()]
        if not mapped:
            raise RuntimeError("no visible surface to grab")
        for index, window in enumerate(mapped, start=1):
            target = path if index == 1 else f"{path[:-4]}-{index}.png"
            image = window.grabWindow()
            if image.isNull():
                raise RuntimeError(f"the surface rendered nothing for {target}")
            if not image.save(target):
                raise RuntimeError(f"the surface could not write {target}")

    def quit(self) -> None:
        self.quit_requested = True
        self._quitter()


def main() -> int:
    from PySide6.QtCore import QCoreApplication, QSocketNotifier, QUrl
    from PySide6.QtGui import QGuiApplication, QSurfaceFormat
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

    # Imported for its effect on the type system, not for a name: PySide6
    # registers QQuickWindow's Python wrapper when this module is imported, and
    # without it `rootObjects()` hands back plain QWindow wrappers, which have
    # no `grabWindow` for the `grab` op below.
    # RUF100 joined in: the F401 suppression is live only under the repo's
    # full rule set, where F is selected; the wave rule set sees a stale noqa.
    from PySide6.QtQuick import QQuickWindow  # noqa: F401,RUF100 - side-effect import

    # Chip fill is translucent; without an alpha buffer the compositor hands
    # back an opaque surface (the spike's fix, kept for the same reason).
    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QGuiApplication(sys.argv)
    screens = list(QGuiApplication.screens())
    if not screens:
        print("overlay: no screen", file=sys.stderr)
        return 2

    qml_engine = QQmlApplicationEngine()
    # The panel's palette: one word, read once from the style hints,
    # registered before the load like `chips` and `confirm` below, and named
    # on stderr so the log says which palette the run painted.
    theme = _resolve_theme()
    print(f"overlay: theme {theme}", file=sys.stderr)
    qml_engine.rootContext().setContextProperty("theme", theme)
    # Register the (empty) chip list BEFORE any binding can read it: a
    # failed `model: chips` binding is never re-armed by a later
    # setContextProperty (ok on the wire, no
    # chips on screen).
    qml_engine.rootContext().setContextProperty("chips", [])
    # Same rule for the confirmation panel: registered empty before the
    # load, so its bindings are live from the first frame and a later
    # setContextProperty only has to deliver data.
    qml_engine.rootContext().setContextProperty("confirm", {})
    # Same rule again for the mode-state toast: registered empty before
    # any QML load, and only ever written through QtEngine.toast.
    qml_engine.rootContext().setContextProperty("toast", {})
    # Same rule a third time for the numbered pick card: registered empty
    # before any QML load, and only ever written through QtEngine.pick.
    qml_engine.rootContext().setContextProperty("pickCard", {})
    # Same rule a fourth time for the voice-mouse grid: registered empty
    # before any QML load, and only ever written through QtEngine.grid.
    qml_engine.rootContext().setContextProperty("gridCard", {})
    # Per-stack surface: layer-shell exists only under a Wayland compositor,
    # so off Wayland the panel is drawn by the plain input-transparent window.
    wayland = QGuiApplication.platformName() == "wayland"
    qml_path = QML_FILE if wayland else PANEL_FILE
    print(
        f"overlay: surface {qml_path.name} on platform {QGuiApplication.platformName()}",
        file=sys.stderr,
    )
    url = QUrl.fromLocalFile(str(qml_path))
    # A surface that never loads would otherwise look like a working overlay:
    # the wire still answers {"ok":true}. Compile the file once and print the
    # loader's own words, so a QML typo is a line of stderr, not silence.
    probe = QQmlComponent(qml_engine)
    probe.loadUrl(url)
    if probe.isError():
        for err in probe.errors():
            print(f"overlay: qml error: {err.toString()}", file=sys.stderr)
    qml_engine.load(url)
    windows = [window for window in qml_engine.rootObjects() if window is not None]
    if not windows:
        print(
            f"overlay: QML load failed for {qml_path.name} (on Wayland check org.kde.layershell)",
            file=sys.stderr,
        )
        return 2

    # One more instance of the same file per extra screen. The component
    # shares the engine root context, so the extra windows see `chips` too.
    if len(windows) < len(screens):
        # createFromFile vanished from the PySide6 bindings in 6.11; loadUrl
        # is its synchronous equivalent and present in every 6.x.
        component = QQmlComponent(qml_engine)
        component.loadUrl(url)
        if component.isError():
            # Surface setup only; no chip or element text can appear here.
            print(f"overlay: extra screens skipped: {component.errorString()}", file=sys.stderr)
        else:
            while len(windows) < len(screens):
                extra = component.create()
                if extra is None:
                    break
                windows.append(extra)

    # The QML windows are created hidden: Qt honours Window.screen only for a
    # window that has not been shown yet, so each output is assigned here and
    # the window is shown right after. `primaryScreen` tells the QML which
    # single window may paint a top-pinned card (the command toast,
    # ModeToast.qml); the centered cards keep painting on every output.
    primary_name = QGuiApplication.primaryScreen().name()
    for window, screen in zip(windows, screens, strict=False):  # create() can fail: fewer windows
        window.setProperty("screen", screen)
        window.setProperty("primaryScreen", screen.name() == primary_name)
        window.setProperty("visible", True)

    # Per-output self-report: chips are drawn at modelData.x/y straight
    # onto a surface sized in LOGICAL pixels (Screen.width), so what a chip
    # position means on screen depends entirely on this ratio. NOTE: on a
    # fractional-scale output Qt Wayland renders at ceil(scale) with a
    # wp_viewport downscale, so the printed dpr is the BUFFER ratio (125%
    # prints 2.0) — the logical geometry on the same line is the ruler the
    # chips use. A host whose AT-SPI rects arrive in device pixels while
    # these windows speak logical scales the whole layout by 1/dpr —
    # invisible at dpr 1 (VM, obvious on a 4K panel (owner host,
    # ). One line per output says which space this overlay
    # actually paints in.
    for screen in screens:
        g = screen.geometry()
        print(
            f"overlay: output {screen.name()} logical "
            f"{g.width()}x{g.height()}+{g.x()}+{g.y()} "
            f"buffer-dpr {screen.devicePixelRatio()}",
            file=sys.stderr,
        )

    engine = QtEngine(qml_engine.rootContext(), windows, QCoreApplication.quit)

    # stdin rides Qt's own event loop: a blocking readline() between requests
    # starves the QSG render thread, and the first `show` then answers ok
    # while its chips never reach the compositor (only a
    # second show painted). With the notifier + exec(), scene updates flush
    # like in any ordinary Qt app.
    def handle_input() -> None:
        line = sys.stdin.readline()
        if not line:  # the daemon closed the pipe
            app.quit()
            return
        answer = handle_line(line, engine)
        if answer:
            print(answer, flush=True)  # the daemon waits on this line
        if engine.quit_requested:
            app.quit()

    notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(handle_input)
    app.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main())
