// VS-68 confirmation panel (decision-23): the on-screen arm that names the
// destructive action about to happen, the target, BOTH spoken confirmation
// gestures and the countdown of the armed window. scripts/overlay_qt.py feeds
// it through the `confirm` context property; the daemon owns the deadline and
// this component only paints the seconds it was given.
//
// Display-only: the parent window is input-transparent (Wayland
// KeyboardInteractivityNone, X11 WindowTransparentForInput) and the
// confirmation is spoken, so nothing here takes focus or a click.
//
// `confirm` is a context property (registered empty before any QML loads, the
// chips' lesson): an empty object means "no arm up", so the whole panel is
// hidden and the surface stays click-through.
import QtQuick

Item {
    id: panel

    // The panel is up when the payload carries a title; the daemon clears it
    // by writing an empty object, which hides the whole item.
    // `arm` (not `data`) and `remaining` (not `left`): Item declares `data`
    // and `left` FINAL, so a property with either name is a compile error and
    // the whole surface silently fails to load (guest, xcb, 2026-12-11).
    property var arm: (typeof confirm !== "undefined" && confirm
                       && confirm.title) ? confirm : null
    readonly property bool shown: panel.arm !== null

    // Countdown bookkeeping. `localTick` advances once per second while the
    // panel is up; `shownAt` anchors it to 0 every time the payload changes,
    // so a re-arm restarts the bar instead of resuming the old one.
    property int localTick: 0
    property int shownAt: 0
    readonly property int total: panel.shown && panel.arm.seconds
                             ? panel.arm.seconds : 0
    readonly property int remaining: Math.max(0, panel.total
                                              - (panel.localTick - panel.shownAt))

    onArmChanged: panel.shownAt = panel.localTick

    visible: panel.shown
    // A panel that is not shown must not even have an item in the tree:
    // `visible: false` is enough here because the parent window is
    // input-transparent for every child anyway.
    anchors.horizontalCenter: parent.horizontalCenter
    y: Math.round(parent.height * 0.12)
    width: Math.min(720, Math.max(360, Math.round(parent.width * 0.6)))
    height: column.height + 36

    // Software-GL stacks (llvmpipe guests) can miss damage on a changed
    // delegate, so the fill colour alternates with the parent's repaintTick —
    // the same damage trick the chip surface uses.
    property int repaintTick: 0
    onRepaintTickChanged: fill.color = panel.repaintTick % 2 ? "#f2262626" : "#f3262626"

    Rectangle {
        id: fill
        anchors.fill: parent
        radius: 14
        color: "#f2262626"
        border.color: "#ffffb300"
        border.width: 3

        Column {
            id: column
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            width: parent.width - 40

            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: panel.shown ? panel.arm.title : ""
                color: "#ffffb300"
                font.pixelSize: 22
                font.bold: true
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: panel.shown ? panel.arm.action : ""
                color: "white"
                font.pixelSize: 26
                font.bold: true
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: panel.shown ? panel.arm.target : ""
                color: "#ffdcdcdc"
                font.pixelSize: 18
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                text: panel.shown ? panel.arm.gesture : ""
                color: "#ff9cff9c"
                font.pixelSize: 18
                font.bold: true
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: panel.shown ? panel.arm.cancel : ""
                color: "#ffff9c9c"
                font.pixelSize: 16
            }
        }
    }

    // The countdown: seconds and a bar, both driven by the local tick, so the
    // speaker can see the window closing without the daemon writing per second.
    Row {
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 8
        anchors.horizontalCenter: parent.horizontalCenter
        spacing: 10

        Rectangle {
            width: 260
            height: 8
            radius: 4
            anchors.verticalCenter: parent.verticalCenter
            color: "#55ffffff"

            Rectangle {
                width: panel.total ? Math.max(0, parent.width * panel.remaining / panel.total) : 0
                height: parent.height
                radius: parent.radius
                color: panel.remaining > 3 ? "#ff9cff9c" : "#ffff6b6b"
            }
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: panel.remaining + "s"
            color: "#ffdcdcdc"
            font.pixelSize: 15
        }
    }

    Timer {
        interval: 1000
        running: panel.shown && panel.remaining > 0
        repeat: true
        onTriggered: panel.localTick += 1
    }
}
