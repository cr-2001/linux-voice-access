#!/usr/bin/env python3
"""VS-8.2 spike (decision-21): draw sample number chips on a full-output
layer-shell surface that is invisible to input.

Run with the SYSTEM python3 (distro PySide6 is required: the layer-shell-qt
QML plugin is built against the system Qt, and PyPI PySide6 would load a
second Qt into the process). The chips come from a JSON file of
{"label", "x", "y"} records; the QML file names the surface contract.

This is spike scaffolding for the go/no-go verdict, not the shipped helper.
"""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication, QSurfaceFormat
from PySide6.QtQml import QQmlApplicationEngine


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} chips.json overlay_spike.qml", file=sys.stderr)
        return 64

    chips = json.loads(Path(sys.argv[1]).read_text())
    qml_path = Path(sys.argv[2]).resolve()

    fmt = QSurfaceFormat()
    fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QGuiApplication(sys.argv)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("spikeChips", chips)
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        print("overlay spike: QML load failed (check org.kde.layershell)",
              file=sys.stderr)
        return 2

    # Pointer pass-through needs no code here: QML's
    # Qt.WindowTransparentForInput flag makes Qt Wayland send the empty
    # input region. QWindow.setMask is ignored on Wayland — do not add it.
    print("overlay spike: window shown, input-transparent via QML flag",
          file=sys.stderr)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
