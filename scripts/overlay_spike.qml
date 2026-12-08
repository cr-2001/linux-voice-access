// VS-8.2 spike surface (decision-21): one full-output, transparent,
// overlay-layer window. Keyboard non-interactive (keyboardInteractivity
// None); pointer pass-through rides Qt.WindowTransparentForInput — on
// Qt 6.10 Wayland that flag sends the compositor an empty input region,
// so every click under this window reaches the app below, chips included.
// Chips are display-only.
import QtQuick
import QtQuick.Window

import org.kde.layershell as LayerShell

Window {
    id: root

    visible: true
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
           | Qt.WindowTransparentForInput

    width: Screen.width
    height: Screen.height

    LayerShell.Window.scope: "voicectl-overlay-spike"
    LayerShell.Window.layer: LayerShell.Window.LayerOverlay
    LayerShell.Window.anchors: LayerShell.Window.AnchorTop
                               | LayerShell.Window.AnchorBottom
                               | LayerShell.Window.AnchorLeft
                               | LayerShell.Window.AnchorRight
    LayerShell.Window.exclusionZone: -1
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone

    Repeater {
        model: spikeChips

        delegate: Rectangle {
            required property var modelData

            x: modelData.x
            y: modelData.y
            width: 36
            height: 24
            radius: 7
            color: "#e03da5d2"
            border.color: "#60ffffff"
            border.width: 1

            Text {
                anchors.centerIn: parent
                text: modelData.label
                color: "white"
                font.pixelSize: 15
                font.bold: true
            }
        }
    }
}
