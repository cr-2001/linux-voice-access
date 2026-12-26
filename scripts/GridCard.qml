// Voice-mouse grid: nine numbered zones over the focused output, painted
// in ConfirmPanel.qml's Breeze language (same palettes, resolved once at
// startup). `show grid` opens it and a spoken number narrows it — the
// dialogue itself is the daemon's (grid.py), and this component only
// paints the zones it was given. Nothing here is chrome: quiet zones and
// one big number each, so the content under the grid stays readable and
// the narrowing of the zones IS the drill feedback.
//
// `gridCard` is a context property (registered empty before any QML load,
// the chips' lesson — scripts/overlay_qt.py), so an empty `gridCard`
// means "no grid" and the whole item is hidden; the item id is
// `gridCardItem` because a context property called `gridCard` must not be
// shadowed. Each zone carries an absolute rect (num, x, y, w, h); like
// the chips, a delegate subtracts its own output origin, so zones land on
// the output that owns them and clip away everywhere else.
//
// The parent window is input-transparent on both stacks; a zone never
// takes a click or focus — the daemon warps the pointer and fires the
// button itself.
import QtQuick

Item {
    id: gridCardItem

    property var gridPayload: (typeof gridCard !== "undefined" && gridCard
                               && gridCard.zones) ? gridCard : null
    readonly property bool shown: gridCardItem.gridPayload !== null
    readonly property var zoneList: (gridCardItem.shown && gridCardItem.gridPayload.zones)
                                    ? gridCardItem.gridPayload.zones : []

    // Breeze palette, one palette per run (the `theme` word is written
    // once before this file loads): anything that is not exactly 'light'
    // keeps the dark palette, exactly like ConfirmPanel.
    readonly property bool dark: !(typeof theme !== "undefined"
                                   && theme === "light")
    readonly property string cHeading: dark ? "#eff0f1" : "#232629"

    visible: gridCardItem.shown
    anchors.fill: parent

    // Instant show, implicit fast fade-out — the ModeToast pattern:
    // `shown` drives opacity directly, the Behavior covers only the hide
    // direction, and no imperative animation restart can strand the card
    // at opacity 0.
    opacity: gridCardItem.shown ? 1 : 0
    Behavior on opacity {
        enabled: !gridCardItem.shown
        NumberAnimation { duration: 120 }
    }

    // Software-GL damage trick, shared with ConfirmPanel and PickCard:
    // the zone fill alternates one alpha step with the parent's
    // repaintTick, so a drilled (moved or removed) zone cannot ghost.
    property int repaintTick: 0

    Repeater {
        model: gridCardItem.zoneList

        delegate: Rectangle {
            required property var modelData

            x: modelData.x - Screen.virtualX
            y: modelData.y - Screen.virtualY
            width: modelData.w
            height: modelData.h
            // The zone itself: near-invisible fill so the content below
            // stays readable, and a primary-blue hairline so the nine
            // edges are unmistakable. One alpha step alternates with the
            // repaint tick (the damage trick, same shape as the chips'
            // tint rect).
            color: gridCardItem.repaintTick % 2 ? "#0a31363b" : "#0b31363b"
            border.color: "#b33daee9"
            border.width: 1

            Text {
                anchors.centerIn: parent
                text: modelData.num
                // Big and legible at every depth: the number scales with
                // the smaller zone edge, floor 28 px, cap 96 px — a zone
                // of any size still shows one number you can read at a
                // glance. The outline keeps it legible over any content.
                font.pixelSize: Math.max(28, Math.min(96,
                    Math.min(parent.width, parent.height) * 0.32))
                font.bold: true
                color: gridCardItem.cHeading
                style: Text.Outline
                styleColor: gridCardItem.dark ? "#cc232629" : "#cceff0f1"
            }
        }
    }
}
