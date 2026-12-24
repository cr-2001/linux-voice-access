// VS-23 numbered pick card: a Breeze dialog card in ConfirmPanel.qml's
// language (same palette, radii, margins and type scale) that lists the
// candidate windows of a `switch to <name>` ambiguity, one numbered row each.
// It asks, in the same fixed words every time: the number dialogue itself
// is the daemon's (executors' focus pick), and any other utterance or a
// focus change takes the card down — this component only paints the rows
// it was given.
//
// `pickCard` is a context property (registered empty before any QML load,
// the chips' lesson — scripts/overlay_qt.py), so an empty `pickCard` means
// "no card" and the whole item is hidden; the item id is `pickCardItem`
// because a context property called `pickCard` must not be shadowed. The
// payload carries `title` and `rows`; a row carries `num` (int) and `text`
// (a window caption — the app's word, elided to one line, never wrapped).
//
// Timing: the DAEMON owns the hold, like ModeToast — appear instantly,
// fade OUT in 120 ms once the payload goes to null. The parent window is
// input-transparent on both stacks; nothing here takes focus or a click.
import QtQuick

Item {
    id: pickCardItem

    // `pickPayload` (not `data`, not `left`): Item declares both FINAL, so
    // a property with either name is a compile error and the whole surface
    // silently fails to load (the ConfirmPanel.qml lesson).
    property var pickPayload: (typeof pickCard !== "undefined" && pickCard
                               && pickCard.title) ? pickCard : null
    readonly property bool shown: pickCardItem.pickPayload !== null
    readonly property var rowList: (pickCardItem.shown && pickCardItem.pickPayload.rows)
                                   ? pickCardItem.pickPayload.rows : []

    // Breeze palette, one palette per run (the `theme` word is written once
    // before this file loads): anything that is not exactly 'light' keeps
    // the dark palette, exactly like ConfirmPanel.
    readonly property bool dark: !(typeof theme !== "undefined"
                                   && theme === "light")
    readonly property string cWindow: dark ? "#31363b" : "#eff0f1"
    readonly property string cBorder: dark ? "#4c5358" : "#bac3ce"
    readonly property string cHeading: dark ? "#eff0f1" : "#232629"
    readonly property string cDetail: dark ? "#b5b9bd" : "#4d5358"

    visible: pickCardItem.shown
    anchors.centerIn: parent
    width: 460
    height: 18 + titleBlock.height + 10 + rows.height + 10 + hint.height + 18

    // Instant show, implicit fast fade-out — the ModeToast pattern and its
    // guest lesson (2026-12-13): `shown` drives opacity directly, the
    // Behavior covers only the hide direction, and no imperative animation
    // restart can strand the card at opacity 0.
    opacity: pickCardItem.shown ? 1 : 0
    Behavior on opacity {
        enabled: !pickCardItem.shown
        NumberAnimation { duration: 120 }
    }

    // Software-GL damage trick, shared with ConfirmPanel and ModeToast:
    // the fill colour alternates with the parent's repaintTick.
    property int repaintTick: 0
    onRepaintTickChanged: fill.color = pickCardItem.repaintTick % 2
                          ? (pickCardItem.dark ? "#f231363b" : "#f2eff0f1")
                          : (pickCardItem.dark ? "#f331363b" : "#f3eff0f1")

    Rectangle {
        id: fill
        anchors.fill: parent
        radius: 8
        color: pickCardItem.dark ? "#f231363b" : "#f2eff0f1"
        border.color: pickCardItem.cBorder
        border.width: 1
    }

    Text {
        id: titleBlock
        anchors.top: parent.top
        anchors.topMargin: 18
        anchors.left: parent.left
        anchors.leftMargin: 20
        anchors.right: parent.right
        anchors.rightMargin: 20
        wrapMode: Text.WordWrap
        text: pickCardItem.shown ? pickCardItem.pickPayload.title : ""
        font.pixelSize: 16
        font.bold: true
        color: pickCardItem.cHeading
    }

    Column {
        id: rows
        anchors.top: titleBlock.bottom
        anchors.topMargin: 10
        anchors.left: parent.left
        anchors.leftMargin: 20
        anchors.right: parent.right
        anchors.rightMargin: 20
        spacing: 4

        Repeater {
            model: pickCardItem.rowList

            Row {
                required property var modelData
                spacing: 10

                Text {
                    width: 30
                    horizontalAlignment: Text.AlignRight
                    text: modelData.num + ":"
                    font.pixelSize: 13
                    font.bold: true
                    color: pickCardItem.cHeading
                }
                Text {
                    width: rows.width - 40
                    elide: Text.ElideRight
                    text: modelData.text
                    font.pixelSize: 13
                    color: pickCardItem.cDetail
                }
            }
        }
    }

    Text {
        id: hint
        anchors.top: rows.bottom
        anchors.topMargin: 10
        anchors.left: parent.left
        anchors.leftMargin: 20
        anchors.right: parent.right
        anchors.rightMargin: 20
        text: "say a number, or 'cancel' to dismiss"
        font.pixelSize: 13
        font.italic: true
        color: pickCardItem.cDetail
    }
}
