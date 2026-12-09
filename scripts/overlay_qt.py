#!/usr/bin/env python3
"""VS-8 hint overlay helper: numbered chips on a Wayland layer-shell surface.

Production version of the VS-8.2 spike (decision-21): the same full-output,
transparent, input-invisible overlay window, but fed by JSON lines on stdin
instead of a demo file, so `voicectl.overlay_helper` can raise and clear chips
inside a live hint session.

    {"op":"show","chips":[{"num":1,"label":"1","x":100,"y":176}]} -> {"ok":true}
    {"op":"hide"} -> {"ok":true}      {"op":"quit"} -> {"ok":true}, then exit

No keyboard focus, no pointer grabs, no exclusive zone: the hint session acts
through AT-SPI, so this surface must never take input from the application
under it. Losing it must cost a hint, never the session — that is why the
daemon owns it as a separate process.

Run this with the SYSTEM python3 (distro PySide6): the layer-shell-qt QML
plugin is built against the system Qt, and PyPI PySide6 would load a second Qt
into the process. PySide6 stays out of the module top level so the protocol can
be tested without Qt or a display (tests/test_overlay_qt.py).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

#: The surface contract lives next to this file, one window instantiated per
#: screen.
QML_FILE = Path(__file__).with_name("overlay_hints.qml")

#: A chip is a label at a position; anything else in the request is ignored.
CHIP_KEYS = ("num", "label", "x", "y")


def _answer(**fields: Any) -> str:
    return json.dumps(fields)


def _problem(what: str) -> str:
    return _answer(ok=False, error=what)


def _clean_chips(raw: Any) -> tuple[list[dict], str]:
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


def handle_line(line: str, engine: Any) -> str:
    """One request line in, one answer line out; "" for a blank line.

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
    if op == "quit":
        return _dispatch(engine.quit)
    return _problem(f"unknown op: {op!r}")


def _dispatch(call: Any, *args: Any) -> str:
    """Run one engine call; a surface that cannot answer is reported, never
    allowed to take the process down with it."""
    try:
        call(*args)
    except Exception as exc:                        # noqa: BLE001
        return _problem(f"{getattr(call, '__name__', 'engine')} failed: "
                        f"{exc.__class__.__name__}")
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
    is how the 2026-12-08 owner run answered ok while painting nothing.
    (A declared root property written via setProperty() after load is also
    dead — the guest probe proved the property updates and the delegates
    never paint.) Each write also bumps the QML `repaintTick` so the whole
    surface takes damage; software-GL stacks otherwise ghost stale chips.
    """

    def __init__(self, context: Any, windows: list[Any],
                 quitter: Callable[[], None]) -> None:
        self._context = context
        self.windows = windows
        self._quitter = quitter
        self.quit_requested = False
        self._tick = 0

    def _paint(self, chips: list[dict]) -> None:
        self._context.setContextProperty("chips", chips)
        self._tick += 1
        for window in self.windows:
            window.setProperty("repaintTick", self._tick)

    def show(self, chips: list[dict]) -> None:
        self._paint(chips)

    def hide(self) -> None:
        self._paint([])

    def quit(self) -> None:
        self.quit_requested = True
        self._quitter()


def main() -> int:
    from PySide6.QtCore import QCoreApplication, QSocketNotifier, QUrl
    from PySide6.QtGui import QGuiApplication, QSurfaceFormat
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent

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
    # Register the (empty) chip list BEFORE any binding can read it: a
    # failed `model: chips` binding is never re-armed by a later
    # setContextProperty (owner host, 2026-12-08 — ok on the wire, no
    # chips on screen).
    qml_engine.rootContext().setContextProperty("chips", [])
    url = QUrl.fromLocalFile(str(QML_FILE))
    qml_engine.load(url)
    windows = [window for window in qml_engine.rootObjects()
               if window is not None]
    if not windows:
        print("overlay: QML load failed (check org.kde.layershell)",
              file=sys.stderr)
        return 2

    # One more instance of the same file per extra screen. The component
    # shares the engine root context, so the extra windows see `chips` too.
    if len(windows) < len(screens):
        component = QQmlComponent(qml_engine)
        component.createFromFile(url)
        if component.isError():
            # Surface setup only; no chip or element text can appear here.
            print(f"overlay: extra screens skipped: {component.errorString()}",
                  file=sys.stderr)
        else:
            while len(windows) < len(screens):
                extra = component.create()
                if extra is None:
                    break
                windows.append(extra)

    # The QML windows are created hidden: Qt honours Window.screen only for a
    # window that has not been shown yet, so each output is assigned here and
    # the window is shown right after.
    for window, screen in zip(windows, screens):
        window.setProperty("screen", screen)
        window.setProperty("visible", True)

    # Per-output self-report: chips are drawn at modelData.x/y straight
    # onto a surface sized in LOGICAL pixels (Screen.width), so what a chip
    # position means on screen depends entirely on this ratio. NOTE: on a
    # fractional-scale output Qt Wayland renders at ceil(scale) with a
    # wp_viewport downscale, so the printed dpr is the BUFFER ratio (125%
    # prints 2.0) — the logical geometry on the same line is the ruler the
    # chips use. A host whose AT-SPI rects arrive in device pixels while
    # these windows speak logical scales the whole layout by 1/dpr —
    # invisible at dpr 1 (VM), obvious on a 4K panel (owner host, VS-8,
    # 2026-12-09). One line per output says which space this overlay
    # actually paints in.
    for screen in screens:
        g = screen.geometry()
        print(f"overlay: output {screen.name()} logical "
              f"{g.width()}x{g.height()}+{g.x()}+{g.y()} "
              f"buffer-dpr {screen.devicePixelRatio()}", file=sys.stderr)

    engine = QtEngine(qml_engine.rootContext(), windows, QCoreApplication.quit)

    # stdin rides Qt's own event loop: a blocking readline() between requests
    # starves the QSG render thread, and the first `show` then answers ok
    # while its chips never reach the compositor (guest, 2026-12-08 — only a
    # second show painted). With the notifier + exec(), scene updates flush
    # like in any ordinary Qt app.
    def handle_input() -> None:
        line = sys.stdin.readline()
        if not line:                       # the daemon closed the pipe
            app.quit()
            return
        answer = handle_line(line, engine)
        if answer:
            print(answer, flush=True)      # the daemon waits on this line
        if engine.quit_requested:
            app.quit()

    notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(handle_input)
    app.exec()
    return 0


if __name__ == "__main__":
    sys.exit(main())
