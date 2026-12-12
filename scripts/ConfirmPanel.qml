// VS-81 confirmation panel (re-composed VS-68 / decision-23): a Breeze
// confirmation dialog. The bold action is the heading beside a warning
// triangle, the target is the one detail line, the countdown is an
// "expires in N s" label plus a 3px bar on the bottom edge, and the two
// spoken gestures are painted as two button-shaped affordances with a
// microphone glyph. They are affordances only: the parent window is input-
// transparent (Wayland KeyboardInteractivityNone, X11
// WindowTransparentForInput) and nothing here takes focus or a click.
//
// Painted fields: action, target, seconds. The title ("Confirm"), the
// gesture ("say YES or \"confirm <label>\"") and the cancel string stay in
// the payload unpainted (owner ruling 2026-12-12): the dialog shape is the
// confirmation, the "Say Yes"/"Say No" captions are the gestures, and the
// lane still accepts every phrase without adding words to the dialog.
// scripts/overlay_qt.py feeds the payload through the `confirm` context
// property; the daemon owns the deadline and this component only paints
// the seconds it was given.
//
// `confirm` and `theme` are context properties (registered before any QML
// loads, the chips' lesson): an empty `confirm` means "no arm up", so the
// whole panel is hidden and the surface stays click-through; `theme` is
// the string 'dark' or 'light' resolved once at startup from the desktop
// style hint, and it selects which of the two Breeze palettes paints.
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

    // Breeze palette, one palette per run: `theme` is written once, before
    // this file loads, and never rewritten. Anything that is not exactly
    // 'light' — including a missing or empty value, the typeof guard the
    // `confirm` read already proves works — keeps the dark palette.
    readonly property bool dark: !(typeof theme !== "undefined"
                                   && theme === "light")
    readonly property string cWindow: dark ? "#31363b" : "#eff0f1"
    readonly property string cBorder: dark ? "#4c5358" : "#bac3ce"
    readonly property string cHeading: dark ? "#eff0f1" : "#232629"
    readonly property string cDetail: dark ? "#b5b9bd" : "#4d5358"
    readonly property string cTimer: dark ? "#93979b" : "#6c7176"
    readonly property string cBtnBg: dark ? "#4f565c" : "#fcfcfc"
    readonly property string cBtnBorder: dark ? "#687076" : "#c8ccd0"
    readonly property string cBtnText: dark ? "#eff0f1" : "#232629"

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
    // Screen-centered (owner ruling 2026-12-12, like a Breeze dialog). The y
    // binding re-evaluates whenever the content chain changes `height`.
    anchors.horizontalCenter: parent.horizontalCenter
    y: Math.round((parent.height - height) / 2)
    width: 430
    // height = content chain (head + detail + foot, measured top-down below)
    // + the foot's 15px bottom padding + 1px border.
    height: foot.y + foot.height + 16

    // Software-GL stacks (llvmpipe guests) can miss damage on a changed
    // delegate, so the fill colour alternates with the parent's repaintTick —
    // the same damage trick the chip surface uses. The two fills differ by
    // one alpha step (0xf2 / 0xf3) and nothing else.
    property int repaintTick: 0
    onRepaintTickChanged: fill.color = panel.repaintTick % 2
                          ? (panel.dark ? "#f231363b" : "#f2eff0f1")
                          : (panel.dark ? "#f331363b" : "#f3eff0f1")

    function paintWarning(canvas) {
        // The Breeze warning triangle of the mockup (32-unit box): orange
        // fill, dark-orange join-softening stroke, and the exclamation
        // (rounded bar + dot) cut out in the window colour.
        var ctx = canvas.getContext("2d")
        ctx.clearRect(0, 0, canvas.width, canvas.height)
        ctx.save()
        ctx.scale(canvas.width / 32, canvas.height / 32)
        ctx.beginPath()
        ctx.moveTo(16, 3.5)
        ctx.lineTo(29.5, 27.5)
        ctx.lineTo(2.5, 27.5)
        ctx.closePath()
        ctx.fillStyle = "#f67423"
        ctx.fill()
        ctx.strokeStyle = "#c25a17"
        ctx.lineWidth = 1.2
        ctx.lineJoin = "round"
        ctx.stroke()
        ctx.fillStyle = panel.cWindow
        ctx.beginPath()
        ctx.arc(16, 12.9, 1.4, Math.PI, 0)
        ctx.lineTo(17.4, 19.1)
        ctx.arc(16, 19.1, 1.4, 0, Math.PI)
        ctx.closePath()
        ctx.fill()
        ctx.beginPath()
        ctx.arc(16, 23.6, 1.7, 0, 2 * Math.PI)
        ctx.fill()
        ctx.restore()
    }

    function paintMic(canvas, glyphColor, alpha) {
        // The mockup's microphone (16-unit box): filled capsule, stroked
        // cradle, stem and base, in the button's text colour.
        var ctx = canvas.getContext("2d")
        ctx.clearRect(0, 0, canvas.width, canvas.height)
        ctx.save()
        ctx.scale(canvas.width / 16, canvas.height / 16)
        ctx.globalAlpha = alpha
        ctx.fillStyle = glyphColor
        ctx.strokeStyle = glyphColor
        ctx.lineWidth = 1.4
        ctx.lineCap = "round"
        ctx.beginPath()
        ctx.arc(8, 3.2, 2.2, Math.PI, 0)
        ctx.lineTo(10.2, 7.2)
        ctx.arc(8, 7.2, 2.2, 0, Math.PI)
        ctx.closePath()
        ctx.fill()
        ctx.beginPath()
        ctx.arc(8, 7, 4.2, 0, Math.PI)
        ctx.stroke()
        ctx.beginPath()
        ctx.moveTo(8, 11.2)
        ctx.lineTo(8, 14.6)
        ctx.moveTo(5.6, 14.6)
        ctx.lineTo(10.4, 14.6)
        ctx.stroke()
        ctx.restore()
    }

    Rectangle {
        id: fill
        anchors.fill: parent
        radius: 8
        color: panel.dark ? "#f231363b" : "#f2eff0f1"
        border.color: panel.cBorder
        border.width: 1

        // Head: warning triangle + bold action, like a Breeze dialog's
        // icon + text block. The icon vertical-centres itself against the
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

            Canvas {
                id: warningIcon
                width: 34
                height: 34
                antialiasing: true
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                onPaint: panel.paintWarning(warningIcon)
            }
            Text {
                id: heading
                anchors.left: warningIcon.right
                anchors.leftMargin: 14
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                wrapMode: Text.WordWrap
                text: panel.shown ? panel.arm.action : ""
                font.pixelSize: 16
                font.bold: true
                color: panel.cHeading
            }
        }

        // Detail: the target only, indented to the heading's text column
        // (20 + 34 + 14). No gesture, no cancel, no instructions.
        Text {
            id: detail
            anchors.top: head.bottom
            anchors.topMargin: 12
            anchors.left: parent.left
            anchors.leftMargin: 68
            anchors.right: parent.right
            anchors.rightMargin: 20
            wrapMode: Text.WordWrap
            text: panel.shown ? panel.arm.target : ""
            font.pixelSize: 13
            color: panel.cDetail
        }

        // Foot: the countdown words left, the two spoken gestures right.
        Item {
            id: foot
            anchors.top: detail.bottom
            anchors.topMargin: 16
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: 20
            anchors.rightMargin: 20
            height: 34

            Text {
                id: timerText
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                font.pixelSize: 12
                color: panel.remaining > 3 ? panel.cTimer : "#ed1515"
                text: panel.shown
                      ? qsTr("expires in %1 s").arg(panel.remaining) : ""
            }
            Rectangle {
                id: noButton
                anchors.right: yesButton.left
                anchors.rightMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                width: 36 + noMic.width + 8 + noLabel.width
                height: 34
                radius: 6
                color: panel.cBtnBg
                border.color: panel.cBtnBorder
                border.width: 1

                Canvas {
                    id: noMic
                    width: 15
                    height: 15
                    antialiasing: true
                    x: 18
                    anchors.verticalCenter: parent.verticalCenter
                    onPaint: panel.paintMic(noMic, panel.cBtnText, 0.85)
                }
                Text {
                    id: noLabel
                    x: noMic.x + noMic.width + 8
                    anchors.verticalCenter: parent.verticalCenter
                    // Font.pixelSize is int — 14 is the mockup's 13.5px.
                    font.pixelSize: 14
                    font.bold: true
                    color: panel.cBtnText
                    text: "Say \u201CNo\u201D"
                }
            }
            Rectangle {
                id: yesButton
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 36 + yesMic.width + 8 + yesLabel.width
                height: 34
                radius: 6
                color: "#3daee9"
                border.color: "#2fa4dd"
                border.width: 1

                Canvas {
                    id: yesMic
                    width: 15
                    height: 15
                    antialiasing: true
                    x: 18
                    anchors.verticalCenter: parent.verticalCenter
                    onPaint: panel.paintMic(yesMic, "#ffffff", 1.0)
                }
                Text {
                    id: yesLabel
                    x: yesMic.x + yesMic.width + 8
                    anchors.verticalCenter: parent.verticalCenter
                    font.pixelSize: 14
                    font.bold: true
                    color: "#ffffff"
                    text: "Say \u201CYes\u201D"
                }
            }
        }

        // The countdown bar on the bottom edge (KMessageWidget-style): no
        // track, the blue fill simply shrinks; Breeze red for the last 3 s,
        // the same rule the countdown words use.
        Rectangle {
            id: bar
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            height: 3
            radius: 1.5
            width: panel.total
                   ? Math.max(0, Math.round(panel.width * panel.remaining
                                            / panel.total)) : 0
            color: panel.remaining > 3 ? "#3daee9" : "#ed1515"
        }
    }

    Timer {
        interval: 1000
        running: panel.shown && panel.remaining > 0
        repeat: true
        onTriggered: panel.localTick += 1
    }
}
