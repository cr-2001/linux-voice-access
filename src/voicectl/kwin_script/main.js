// voicectl-identity (VS-36): push the focused window's app identity to the
// voicectl daemon on every activation. Installed and enabled by the daemon
// itself (src/voicectl/kwinscript.py); auto-loaded by KWin on every start
// because kwinrc [Plugins] carries "voicectl-identityEnabled"=true
// (KWin v6.5.0 src/scripting/scripting.cpp:709,720 — configChanged ->
// Scripting::start(), scripting.cpp:637).
//
// CONTRACT: the four callDBus literals below are the wire identity of the
// daemon service and MUST match BUS_NAME, OBJECT_PATH, INTERFACE and METHOD
// in src/voicectl/identity.py; tests/test_identity.py reads them from this
// file and fails on drift. The single argument is a plain string (signature s).

workspace.windowActivated.connect(function (w) {
    // null window = focus left the workspace (activation.cpp:279 emits with a
    // null pointer). Owner ruling 2026-11-26, keep-last: say nothing, the
    // daemon holds the previous identity.
    if (!w) {
        return;
    }
    // desktopFileName wins over resourceClass (KWin's own precedence,
    // window.cpp:1753-1755): "org.kde.konsole(.desktop)" / "org.mozilla.firefox"
    // where set, the WM_CLASS class where not. Lower-casing and short-name
    // resolution happen daemon-side (identity.py) so tables stay one way.
    const id = w.desktopFileName || w.resourceClass || "";
    if (!id) {
        return;
    }
    // No trailing callback: an unreachable daemon drops the call silently
    // (asyncCall without callback, scripting.cpp:350-354) and the next
    // activation re-pushes. A callback would log every drop in the journal.
    callDBus("org.voicectl.Identity",
             "/Identity",
             "org.voicectl.Identity",
             "Set",
             id);
});
