// Hint overlay surface: one full-output, transparent, overlay-layer
// window per screen. scripts/overlay_qt.py instantiates this file once per
// output and feeds it through the `chips` context property.
//
// The `chips` context property MUST be registered (even as an empty list)
// before this file is loaded: a binding that raises "chips is not defined"
// at instantiation is never re-armed by a later setContextProperty — the
// wire answers ok over an unpainted surface.
// Keyboard non-interactive (KeyboardInteractivityNone); pointer pass-through
// rides Qt.WindowTransparentForInput — on Qt 6.10 Wayland that flag sends the
// compositor an empty input region, so every click under this window reaches
// the app below, chips included. Chips are display-only: the hint session
// activates elements through AT-SPI, never through this surface.
import QtQuick
import QtQuick.Window

import org.kde.layershell as LayerShell

Window {
    id: root

    // Bump with every show/hide (scripts/overlay_qt.py). The tint rect below
    // changes colour on each bump: software-GL stacks (llvmpipe guests) can
    // miss damage for a moved or removed delegate and leave a ghost chip
    // painted in its old position; this repaints the whole surface.
    property int repaintTick: 0

    // Set per window by scripts/overlay_qt.py before show: the one output
    // allowed to paint a top-pinned toast card (ModeToast.qml).
    property bool primaryScreen: false

    Rectangle {
        anchors.fill: parent
        color: root.repaintTick % 2 ? "#01000000" : "#02000000"
    }

    // Hidden until shown: Qt honours Window.screen only for a window that has
    // not been shown yet, so the helper assigns this instance to its output
    // first and shows it afterwards.
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
           | Qt.WindowTransparentForInput

    width: Screen.width
    height: Screen.height

    LayerShell.Window.scope: "linux-voice-access-hint-overlay"
    LayerShell.Window.layer: LayerShell.Window.LayerOverlay
    LayerShell.Window.anchors: LayerShell.Window.AnchorTop
                               | LayerShell.Window.AnchorBottom
                               | LayerShell.Window.AnchorLeft
                               | LayerShell.Window.AnchorRight
    LayerShell.Window.exclusionZone: -1
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone

    // One delegate per chip. Coordinates arrive desktop-wide (AT-SPI rects),
    // so each window subtracts its own output origin: a chip belonging to
    // another screen lands outside this window and is clipped rather than
    // painted twice.
    Repeater {
        model: chips

        delegate: Rectangle {
            required property var modelData

            x: modelData.x - Screen.virtualX
            y: modelData.y - Screen.virtualY
            // 36x24 is hints.CHIP_W / CHIP_H, the box the daemon de-overlaps
            // chips in; a longer label (names mode) widens the chip only.
            width: Math.max(36, label.implicitWidth + 12)
            height: 24
            radius: 7
            color: "#e03da5d2"
            border.color: "#60ffffff"
            border.width: 1

            Text {
                id: label
                anchors.centerIn: parent
                text: modelData.label
                color: "white"
                font.pixelSize: 15
                font.bold: true
            }
        }
    }

    // The confirmation panel, fed by the same
    // `confirm` context property and hidden while no arm is up. It shares this
    // window with the chips on purpose: the layer-shell surface is the only
    // Wayland surface here that cannot steal focus (KeyboardInteractivityNone),
    // and a mapped normal window would move the next dictation paste.
    ConfirmPanel {
        repaintTick: root.repaintTick
    }

    // The mode-state toast (a Breeze card in the same dialog
    // language, fed by the `toast` context property and hidden while it is
    // empty). A mode switch, a mic arm/disarm, the startup card or a
    // microphone failure names itself here instead of only on stderr; the
    // daemon owns the hold, this component only fades in.
    ModeToast {
        repaintTick: root.repaintTick
        primaryScreen: root.primaryScreen
    }

    // The numbered pick card (a Breeze card fed by the `pickCard`
    // context property, hidden while it is empty). `focus <name>` numbers
    // the candidate windows here when more than one answers the name; the
    // spoken number and its dismissal are the daemon's, this component
    // only paints the rows.
    PickCard {
        repaintTick: root.repaintTick
    }

    // The voice-mouse grid (a full-output Breeze-painted zone grid fed by
    // the `gridCard` context property, hidden while it is empty). `show
    // grid` opens it, a spoken number narrows it and the daemon fires the
    // click; this component only paints the zones.
    GridCard {
        repaintTick: root.repaintTick
    }
}
