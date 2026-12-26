// Confirmation surface for the stacks where layer-shell does not exist
// (X11). scripts/overlay_qt.py loads this file instead of overlay_hints.qml
// when QGuiApplication.platformName() is not "wayland": org.kde.layershell is a
// Wayland protocol extension, so the plain window below is the only shape
// available, and the hint chips stay Wayland-only behind the daemon's stack
// gate (AGENTS.md #7).
//
// Input-transparent and frameless: the confirmation is spoken, so this window
// must never take a click or keyboard focus from the application under it.
// X11BypassWindowManagerHint keeps it out of the window manager's focus
// handling entirely (override-redirect, always above), which is the X11
// equivalent of the layer-shell window's KeyboardInteractivityNone.
//
// Like the chip surface, `confirm` is a context property registered before this
// file loads, and ConfirmPanel hides itself when it is empty.
import QtQuick
import QtQuick.Window

Window {
    id: root

    // Bumped by the helper on every paint (scripts/overlay_qt.py) so a
    // software-GL stack cannot keep a stale frame.
    property int repaintTick: 0

    // Set per window by scripts/overlay_qt.py before show: the one output
    // allowed to paint a top-pinned toast card (ModeToast.qml).
    property bool primaryScreen: false

    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
           | Qt.WindowTransparentForInput | Qt.X11BypassWindowManagerHint

    width: Screen.width
    height: Screen.height

    // Hidden until shown: Qt honours Window.screen only for a window that has
    // not been shown yet, so the helper assigns this instance to its output
    // first and shows it afterwards.
    visible: false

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

    // The numbered pick card. The daemon's stack gate keeps the
    // focus pick Wayland-only (no card on X11, a refusal by caption
    // instead), so on this surface the card simply never arrives; the
    // component is instantiated for symmetry of the protocol.
    PickCard {
        repaintTick: root.repaintTick
    }

    // The voice-mouse grid. Unlike the focus pick, the grid is drawn on
    // this plain window too — its click path is xdotool, not layer-shell
    // (grid.py refuses by name if either half is unavailable).
    GridCard {
        repaintTick: root.repaintTick
    }
}
