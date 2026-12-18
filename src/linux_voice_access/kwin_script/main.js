// linux-voice-access-identity (VS-36): push the focused window's app identity to the
// linux-voice-access daemon — at load time once, and on every activation. Loaded
// fresh from the linux-voice-access repo by the daemon at every start via the
// /Scripting DBus API (src/linux_voice_access/kwinscript.py: unloadScript ->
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
// CONTRACT: the callDBus literals below are the wire identity of the daemon
// service and MUST match BUS_NAME, OBJECT_PATH, INTERFACE, METHOD,
// TITLE_METHOD and GEOM_METHOD in src/linux_voice_access/identity.py;
// tests/test_identity.py reads them from this file and fails on drift. Each
// call carries a single plain string (signature s).

function pushGeometry(w) {
    // The active window's client-area rectangle, "x,y,w,h" (VS-8). Wayland
    // toolkits translate their AT-SPI rects against an origin they hold
    // internally, and Gecko's copy goes stale the moment the window is
    // restored — a mid-screen Firefox reports (44,44)-anchored extents no
    // matter where KWin actually put it. The daemon compares the walked
    // frame's AT-SPI box against THIS rectangle and shifts the hint rects
    // by the difference, so every element of the frame moves together.
    // clientGeometry (not geometry) is the client area: the decoration
    // origin would add the titlebar height to every chip.
    if (!w) {
        return;
    }
    const g = w.clientGeometry;
    if (!g) {
        // "no push because the property is absent" must be tellable apart
        // from "no push because the hook never ran": KWin scripting's print
        // lands in the journal (journalctl --user -e), not the run log.
        print("linux-voice-access-identity: no clientGeometry on window, geometry "
              + "not pushed");
        return;
    }
    const payload = g.x + "," + g.y + "," + g.width + "," + g.height;
    print("linux-voice-access-identity: geometry " + payload);
    callDBus("org.linuxvoiceaccess.Identity",
             "/Identity",
             "org.linuxvoiceaccess.Identity",
             "SetGeometry",
             payload);
}

var lastGeometryHook = null;
var signalMissNoted = false;

function hookGeometry(w) {
    // Push the active window's client origin afresh on EVERY activation:
    // the daemon shifts every hint walk's AT-SPI rects by this origin, so
    // a stale one drags chips back to wherever the window that was active
    // at script load sat — the owner's host stuck every window's chips to
    // the launch terminal's geometry (2026-12-09). The previous dedup here
    // keyed on `w.id`, which this KWin scripting does not define: the
    // guard compared undefined === undefined and silently dropped every
    // activation push after the load-time one (guest probe, same Fedora
    // build). The push itself is one cheap D-Bus message and the daemon's
    // cache is last-write-wins, so never gate it; only the signal
    // connect (which KWin cannot disconnect) is deduped, best effort on
    // the window object — duplicate connections just resend identical
    // rects, which is harmless, while missing move updates is not.
    if (!w) {
        return;
    }
    if (w.clientGeometryChanged) {
        if (lastGeometryHook !== w) {
            lastGeometryHook = w;
            w.clientGeometryChanged.connect(function () {
                pushGeometry(w);
            });
        }
    } else if (!signalMissNoted) {
        signalMissNoted = true;
        print("linux-voice-access-identity: geometry-change signal unavailable — "
              + "move/resize while active will not re-push");
    }
    pushGeometry(w);
}

function pushTitle(w) {
    // The active window's caption (VS-43). The AT-SPI walk of a Gecko window
    // exposes no focus state at all, so this string is the only signal that
    // says WHICH of the program's frames the speaker is looking at.
    // `caption` is the spelling this repo's probes use (KWin window.h:394);
    // `title` is what newer KWin scripting calls it — whichever exists wins.
    // Keep-last, same as the identity: a null window or an empty caption says
    // nothing, and the daemon holds the previous caption.
    const title = w.caption || w.title || "";
    if (!title) {
        return;
    }
    callDBus("org.linuxvoiceaccess.Identity",
             "/Identity",
             "org.linuxvoiceaccess.Identity",
             "SetTitle",
             title);
}

function pushIdentity(w) {
    // null window = focus left the workspace (activation.cpp:279 emits with a
    // null pointer), and workspace.activeWindow is null when nothing is
    // active (workspace_wrapper.cpp:82-85). Owner ruling 2026-11-26,
    // keep-last: say nothing, the daemon holds the previous identity.
    if (!w) {
        return;
    }
    pushTitle(w);
    hookGeometry(w);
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
    callDBus("org.linuxvoiceaccess.Identity",
             "/Identity",
             "org.linuxvoiceaccess.Identity",
             "Set",
             id);
}

pushIdentity(workspace.activeWindow);
workspace.windowActivated.connect(pushIdentity);
