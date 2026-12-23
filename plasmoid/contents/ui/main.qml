// The KDE panel surface of the on-screen status: a thin consumer of the
// daemon's session-bus status API (org.linuxvoiceaccess.Status). The widget
// computes nothing and stores nothing: it paints the capture state, the
// router mode, and the last segment exactly as the daemon reports them.
// Transcript text lives in the properties below alone; the only persisted
// setting is the segment width from the widget's own dialog.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami
import org.kde.plasma.workspace.dbus as DBus

PlasmoidItem {
    id: root

    property string captureState: "idle"
    property string routerMode: "default"
    property string lastText: ""
    property string lastKind: ""
    property bool sawCaptureState: false
    property bool sawMode: false
    property bool sawSegment: false

    // The chip shows an abbreviation to keep the box narrow; the tooltip
    // carries the full bus word. A mode the map does not know renders as
    // itself, so a future bus word still displays.
    function chipLabel(mode) {
        const chipLabels = { command: "cmd", dictation: "dict", default: "def" }
        return mode in chipLabels ? chipLabels[mode] : mode
    }

    // The panel layout treats this as a preference and clamps it when the
    // panel is crowded; the segment text elides to fit what remains. It
    // is content-independent, so the box keeps its extent with or
    // without a caption.
    Layout.preferredWidth: plasmoid.configuration.segmentWidth

    // Self-report doctrine: QML console.warn lands in journalctl --user,
    // the intended sink the pilot greps.
    Component.onCompleted: {
        // SignalWatcher receives only signals from subscribe time on, so
        // one snapshot call makes a late start still show truth.
        DBus.SessionBus.asyncCall({
            "service": "org.linuxvoiceaccess.Status",
            "path": "/org/linuxvoiceaccess/Status",
            "iface": "org.linuxvoiceaccess.Status",
            "member": "GetStatus"
        }, (result) => {
            root.captureState = result.values[0]
            root.routerMode = result.values[1]
            root.lastText = result.values[2]
            root.lastKind = result.values[3]
            console.warn("linuxvoiceaccess widget: loaded, GetStatus ok")
        }, (error) => {
            root.captureState = "offline"
            console.warn("linuxvoiceaccess widget: loaded, GetStatus failed")
        })
    }

    // A handler function is called only under the fixed name dbus + the
    // signal member name (upstream components/dbus/dbussignalwatcher.h).
    DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: "org.linuxvoiceaccess.Status"
        path: "/org/linuxvoiceaccess/Status"
        iface: "org.linuxvoiceaccess.Status"
        function dbusCaptureStateChanged(state) {
            root.captureState = state
            if (!root.sawCaptureState) {
                root.sawCaptureState = true
                console.warn("linuxvoiceaccess widget: first signal: CaptureStateChanged")
            }
        }
        function dbusModeChanged(mode) {
            root.routerMode = mode
            if (!root.sawMode) {
                root.sawMode = true
                console.warn("linuxvoiceaccess widget: first signal: ModeChanged")
            }
        }
        function dbusSegmentShown(text, kind) {
            root.lastText = text
            root.lastKind = kind
            if (!root.sawSegment) {
                root.sawSegment = true
                console.warn("linuxvoiceaccess widget: first signal: SegmentShown")
            }
        }
    }

    // The panel's applet container sets a Kirigami scope for the applet's
    // item subtree, so Kirigami.Theme colors follow the panel's color
    // scheme and invert with it. Colors must not be bound to
    // PlasmaCore.ColorScope: Plasma 6 dropped that type, the read resolves
    // to undefined, and the Text items keep Qt's default black —
    // dark-on-dark on a dark panel.
    Rectangle {
        // The extent stays legible with an empty caption, in the spirit
        // of the Desktop Pager's unselected cells: a hairline outline a
        // step off the panel, light on a dark scheme and dark on a light
        // one because it tints the scope's text color.
        anchors.fill: parent
        anchors.margins: Kirigami.Units.smallSpacing
        radius: Kirigami.Units.smallSpacing
        color: "transparent"
        border.width: 1
        border.color: Qt.alpha(Kirigami.Theme.textColor, 0.35)
    }

    RowLayout {
        anchors.fill: parent
        anchors.margins: Kirigami.Units.smallSpacing
        anchors.leftMargin: Kirigami.Units.largeSpacing
        anchors.rightMargin: Kirigami.Units.largeSpacing
        spacing: Kirigami.Units.smallSpacing

        PlasmaCore.ToolTipArea {
            Layout.preferredWidth: megaphone.width
            Layout.preferredHeight: Kirigami.Units.iconSizes.small
            Layout.alignment: Qt.AlignVCenter
            mainText: i18n("Capture state: %1", root.captureState)

            // The tray's own megaphone art with the tray's baked state
            // colors: the fill carries the state (grey idle, red rec, blue
            // think, amber asleep), so there is no opacity trick. Every
            // state other than rec, think and asleep — idle and offline
            // included — draws the idle color, exactly like the tray.
            Image {
                id: megaphone
                anchors.verticalCenter: parent.verticalCenter
                height: Kirigami.Units.iconSizes.small
                width: Math.round(height * 53 / 46) // the art's own aspect
                source: root.captureState === "rec" ? "../images/megaphone-rec.svg"
                      : root.captureState === "think" ? "../images/megaphone-think.svg"
                      : root.captureState === "asleep" ? "../images/megaphone-asleep.svg"
                      : "../images/megaphone-idle.svg"
            }
        }

        PlasmaCore.ToolTipArea {
            id: modeArea
            Layout.alignment: Qt.AlignVCenter
            implicitWidth: modeChip.width
            implicitHeight: modeChip.height
            mainText: i18n("Router mode: %1", root.routerMode)

            // A fill-only pill hugging the abbreviated mode word: no
            // border, and never elided — the caption absorbs every
            // width clamp, so the chip always reads whole.
            Rectangle {
                id: modeChip
                anchors.verticalCenter: parent.verticalCenter
                width: modeChipLabel.implicitWidth + Kirigami.Units.smallSpacing * 2
                height: modeChipLabel.implicitHeight + Kirigami.Units.smallSpacing
                radius: height / 2
                color: Qt.alpha(Kirigami.Theme.textColor, 0.12)

                Text {
                    id: modeChipLabel
                    anchors.centerIn: parent
                    text: root.chipLabel(root.routerMode)
                    color: Kirigami.Theme.textColor
                    font.pixelSize: captionText.font.pixelSize - 2
                }
            }
        }

        Text {
            id: captionText
            Layout.fillWidth: true
            // Shrinkable to nothing: the megaphone and the chip keep
            // their implicit widths, so the caption alone absorbs a
            // crowded panel, at any segmentWidth.
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignVCenter
            // No kind prefix: the chip names the mode. Dictation is the
            // user's own words, so it wears curly quotes; a command is
            // an action the machine ran and stays bare.
            text: {
                if (root.lastText === "")
                    return ""
                return root.lastKind === "dictation"
                    ? "\u201C" + root.lastText + "\u201D"
                    : root.lastText
            }
            // The scheme's neutral text color is a brand accent (orange on
            // Fedora's schemes); the caption is plain text: the same ink
            // as the mode word, light on a dark scheme, dark on a light
            // one.
            color: Kirigami.Theme.textColor
            wrapMode: Text.Wrap
            maximumLineCount: 1
            elide: Text.ElideRight
        }
    }
}
