// voicectl-identity (VS-36): push the focused window's app identity to the
// voicectl daemon — at load time once, and on every activation. Loaded
// fresh from the voicectl repo by the daemon at every start via the
// /Scripting DBus API (src/voicectl/kwinscript.py: unloadScript ->
// loadScript this file -> Script<N> run). Nothing is installed on disk,
// no kwinrc key, and KWin is never reconfigured (owner ruling 2026-11-27;
// the /Scripting path is the flicker-free one, docs/research/
// kwin-finegrained-load.md §8). `uninstall-kwin-script` just unloads it.
//
// The load-time push runs once per run(): the `workspace` global is bound
// before this body evaluates (scripting.cpp:229-231, 276), so it fires
// with whatever window is active right now. Because the daemon re-loads
// (unload + load + run) this script at every start, that push doubles as
// the daemon-start refresh — a restarted daemon sees the current window
// without waiting for the next activation change.
//
// CONTRACT: the four callDBus literals below are the wire identity of the
// daemon service and MUST match BUS_NAME, OBJECT_PATH, INTERFACE and METHOD
// in src/voicectl/identity.py; tests/test_identity.py reads them from this
// file and fails on drift. The single argument is a plain string
// (signature s).

function pushIdentity(w) {
    // null window = focus left the workspace (activation.cpp:279 emits with a
    // null pointer), and workspace.activeWindow is null when nothing is
    // active (workspace_wrapper.cpp:82-85). Owner ruling 2026-11-26,
    // keep-last: say nothing, the daemon holds the previous identity.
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
}

pushIdentity(workspace.activeWindow);
workspace.windowActivated.connect(pushIdentity);
