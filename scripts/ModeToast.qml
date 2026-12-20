// VS-88 mode-state toast: a Breeze dialog card in ConfirmPanel.qml's
// language (same palette, radii, margins and type scale) that reports the
// daemon's resting state — the router mode after a switch, the mic after an
// arm or a disarm, the daemon once at startup, a microphone failure while
// one is live. It reports, it does not ask: no countdown, no button
// affordances, no color coding — every color is the neutral window/heading/
// detail pair, and the only signal that the mic is off is a diagonal slash
// across the microphone glyph.
//
// `toast` is a context property (registered empty before any QML load, the
// chips' lesson — scripts/overlay_qt.py), so an empty `toast` means "no
// card" and the whole item is hidden; the item id is `toastCard` because a
// context property called `toast` must not be shadowed. The payload carries
// heading, detail and muted, and one optional field: `placement` "top"
// pins the card to the top edge of the primary output (the command toast),
// anything else keeps the shipped screen-centered card. `detail: null`
// renders a one-line card.
//
// Timing: the DAEMON owns every hold (linux_voice_access/toast.py). The card
// appears INSTANTLY, with no fade IN — the first painted frame after a new
// payload is already at full opacity, so delivery and the owner's first
// glance share one frame — and it fades OUT in 120 ms once the payload goes
// to null; no Timer, no self-hide. The parent window is input-transparent on
// both stacks (Wayland KeyboardInteractivityNone, X11
// WindowTransparentForInput) and nothing here takes focus or a click.
import QtQuick

Item {
    id: toastCard

    // `card` (not `data`, not `left`): Item declares both FINAL, so a
    // property with either name is a compile error and the whole surface
    // silently fails to load (the ConfirmPanel.qml lesson, guest xcb
    // 2026-12-11).
    property var card: (typeof toast !== "undefined" && toast
                        && toast.heading) ? toast : null
    // Which output hosts this instance: scripts/overlay_qt.py sets it per
    // window before show. A top-pinned card paints on the primary output
    // alone; a centered card paints everywhere, as it always has.
    property bool primaryScreen: true
    readonly property string placement: (toastCard.card && toastCard.card.placement)
                                        ? toastCard.card.placement : "center"
    readonly property bool shown: toastCard.card !== null
                                  && (toastCard.placement !== "top"
                                      || toastCard.primaryScreen)
    readonly property bool muted: toastCard.shown
                                  && toastCard.card.muted === true
    readonly property string detailText: (toastCard.shown
                                          && toastCard.card.detail)
                                         ? toastCard.card.detail : ""

    // Breeze palette, one palette per run (the `theme` word is written once
    // before this file loads): anything that is not exactly 'light' keeps
    // the dark palette, exactly like ConfirmPanel.
    readonly property bool dark: !(typeof theme !== "undefined"
                                   && theme === "light")
    readonly property string cWindow: dark ? "#31363b" : "#eff0f1"
    readonly property string cBorder: dark ? "#4c5358" : "#bac3ce"
    readonly property string cHeading: dark ? "#eff0f1" : "#232629"
    readonly property string cDetail: dark ? "#b5b9bd" : "#4d5358"

    visible: toastCard.shown
    // Distance from the output's top edge for a top-pinned card (the
    // command toast sits above the work area, not on the panel).
    readonly property int topEdgeMargin: 24
    // Centered cards sit screen-centered, like ConfirmPanel and any Breeze
    // dialog; a top-pinned card keeps `topEdgeMargin` from the top edge.
    // The y binding re-evaluates whenever the content chain changes `height`.
    anchors.horizontalCenter: parent.horizontalCenter
    y: toastCard.placement === "top"
       ? topEdgeMargin : Math.round((parent.height - height) / 2)
    width: 430
    height: 18 + head.height
            + (detailText !== "" ? 12 + detail.height : 0) + 18

    // Instant show, implicit fast fade-out: `shown` drives opacity directly
    // and the Behavior covers only the hide direction — `enabled` goes false
    // exactly while a card shows, so a new payload lands painted at full
    // opacity on its first frame and the removal fades over 120 ms. No
    // imperative writes and no restart dance — the guest lesson
    // (2026-12-13): a manually restarted NumberAnimation left the card at
    // opacity 0 forever while every binding said it was shown, a fully
    // invisible-but-shown surface no stderr line ever named.
    // A card replaced while up stays painted (a re-fade between two cards
    // is a blink, not information); a card going to null fades out while
    // `visible` follows `shown` down.
    opacity: toastCard.shown ? 1 : 0
    Behavior on opacity {
        enabled: !toastCard.shown
        NumberAnimation { duration: 120 }
    }

    // No repaint plumbing anywhere: the glyph below is built from bound
    // Rectangles, so a `muted` change lands on the same frame as the card
    // text. (A Canvas would need a REQUESTED repaint, and a lost request
    // freezes the icon in the previously painted state — that is how the
    // owner's host ended up showing only the slashed mic. The software-GL
    // guests never lost one, so only the host saw it.)

    // Software-GL stacks (llvmpipe guests) can miss damage on a changed
    // payload, so the fill colour alternates with the parent's repaintTick
    // — the same damage trick ConfirmPanel uses (0xf2 / 0xf3, nothing else).
    property int repaintTick: 0
    onRepaintTickChanged: fill.color = toastCard.repaintTick % 2
                          ? (toastCard.dark ? "#f231363b" : "#f2eff0f1")
                          : (toastCard.dark ? "#f331363b" : "#f3eff0f1")

    Rectangle {
        id: fill
        anchors.fill: parent
        radius: 8
        color: toastCard.dark ? "#f231363b" : "#f2eff0f1"
        border.color: toastCard.cBorder
        border.width: 1
    }

    // Head: mic glyph + bold heading, ConfirmPanel geometry (34px icon,
    // 14px gap, 16px bold text); the icon vertical-centres against the
    // heading, so a two-line heading grows the row around it.
    Item {
        id: head
        anchors.top: parent.top
        anchors.topMargin: 18
        anchors.left: parent.left
        anchors.leftMargin: 20
        anchors.right: parent.right
        anchors.rightMargin: 20
        height: Math.max(34, heading.height)

        // Pure scene-graph glyph — Rectangles, not a Canvas: a Canvas
        // repaint is REQUESTED and a lost request freezes the icon in the
        // previously painted state (owner host, 2026-12-13: the card text
        // changed but the mic kept the slashed glyph on a real-GPU
        // desktop; the software-GL guests never lost the repaint, so only
        // the host saw it). A bound color or visibility cannot go stale.
        Item {
            id: micGlyph
            width: 34
            height: 34
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter

            // capsule (mic head); every part follows this one binding
            Rectangle {
                id: micBody
                x: 12; y: 3
                width: 10; height: 16
                radius: 5
                antialiasing: true
                color: toastCard.muted ? toastCard.cDetail : toastCard.cHeading
            }

            // bow (pickup arc): a full ring clipped to its lower half —
            // the ring spans y -9..9 against a clip window of 0..9
            Item {
                x: 8; y: 14
                width: 18; height: 9
                clip: true
                Rectangle {
                    y: -9
                    width: 18; height: 18
                    radius: 9
                    antialiasing: true
                    color: "transparent"
                    border.width: 2
                    border.color: micBody.color
                }
            }

            // stem + base
            Rectangle {
                x: 16; y: 23
                width: 2; height: 5
                color: micBody.color
            }
            Rectangle {
                x: 12; y: 27
                width: 10; height: 2
                radius: 1
                antialiasing: true
                color: micBody.color
            }

            // the muted signal: a diagonal across the glyph, neutral
            // palette — the card never color-codes a state
            Rectangle {
                anchors.centerIn: parent
                width: 29; height: 2.5
                radius: 1.25
                rotation: -45
                antialiasing: true
                color: toastCard.cHeading
                visible: toastCard.muted
            }
        }

        Text {
            id: heading
            anchors.left: micGlyph.right
            anchors.leftMargin: 14
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            wrapMode: Text.WordWrap
            text: toastCard.shown ? toastCard.card.heading : ""
            font.pixelSize: 16
            font.bold: true
            color: toastCard.cHeading
        }
    }

    // Detail: the one line under the heading, indented to the heading's
    // text column (20 + 34 + 14); a null detail leaves a one-line card.
    Text {
        id: detail
        anchors.top: head.bottom
        anchors.topMargin: 12
        anchors.left: parent.left
        anchors.leftMargin: 68
        anchors.right: parent.right
        anchors.rightMargin: 20
        visible: toastCard.detailText !== ""
        wrapMode: Text.WordWrap
        text: toastCard.detailText
        font.pixelSize: 13
        color: toastCard.cDetail
    }
}
