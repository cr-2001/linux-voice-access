# kwin-finegrained-load.md — flicker-free script loading + the Alt+Tab bug (v6.5.0)

Research agent `KwinFineGrainedLoad` (scout), 2026-11-26, against
`/tmp/kwinres/kwin-6.5.0` (KDE/kwin v6.5.0). Persisted by Main from the
agent's inline report (the scout's toolset has no write capability).
Context: replace `/KWin reconfigure` (host-proven to flash the screen and
destroy Alt+Tab recency WITHOUT a KWin restart — same window uuid
`{dd2d0d01-…}` and pid `2950` across a manual reconfigure) with
fine-grained `/Scripting` operations.

## 1. DBus surface

| Bus object | Interface | Methods | Evidence |
|---|---|---|---|
| service `org.kde.KWin` | | | `dbusinterface.cpp:48`; `Scripting::create` in Workspace ctor `workspace.cpp:264` |
| `/Scripting` | `org.kde.kwin.Scripting` | `loadScript(ss)→i`, `loadDeclarativeScript(ss)→i`, `isScriptLoaded(s)→b`, `unloadScript(s)→b`, `start()` | Q_CLASSINFO `scripting.h:312`; registration `scripting.cpp:636`; signatures `scripting.h:327-330,354` |
| `/Scripting/Script<id>` | `org.kde.kwin.Script` | `run()`, `stop()` — no exported signals | `scripting.cpp:110-111`; XML `src/scripting/org.kde.kwin.Script.xml`; adaptor `CMakeLists.txt:312` |

- `loadScript(path,name)`: 2 QString args, returns int id; `-1` when
  `isScriptLoaded(pluginName)` (`scripting.cpp:815-819`). Always pass both
  args (the C++ default is not modeled over DBus — kdotool does the same).
- `unloadScript` is by NAME (`pluginName`), returns bool.
- ⚠ Script id = `scripts.size()` (`scripting.cpp:821`) — unstable, can
  collide after mid-list unloads. Re-derive `/Scripting/Script<N>` from each
  `loadScript` return; never cache the path across unloads.

## 2. What `loadScript` accepts, and when code runs

- `filePath` must be a **plain JS file**
  (`…/linux-voice-access-identity/contents/code/main.js`), NOT the package directory:
  `Script::loadScriptFromFile` opens the literal path
  (`scripting.cpp:183-190`); a directory → null payload → `deleteLater()` +
  DBus error `org.kde.kwin.Scripting.FileError` (`:199-210`).
- `metadata.json` is ignored on the DBus path (read only by the autoload
  scan `queryScriptsToLoad`, `scripting.cpp:714-716`).
- `loadScript` executes nothing (constructs QJSEngine `:135`, registers
  `:815-826`). Code runs only on `run()`: async file read (`:166-180`,
  QtConcurrent `:179`) → globals installed → `evaluate` (`:276`). A script
  that only registers handlers must be `run()`.
- Autoload calls run: `start()` → load enabled packages → `runScripts()`
  runs every loaded script (`:693, 801-806`); already-running scripts
  no-op (`if (running() || m_starting) return;` `:167-169`).
- Side effect: `start()` also `run()`s DBus-loaded not-yet-run scripts
  (`:801-806`) — we always run immediately after loading, so nobody's
  reconfigure can spring a half-loaded script on us.

## 3. Lifetime

- DBus-loaded scripts are memory-only (`:822-825`); nothing writes kwinrc.
  (linux-voice-access's script registers no shortcuts ⇒ no KGlobalAccel persistence.)
- `unloadScript(name)` → `deleteLater()` (`:789-799`); destruction tears
  down the engine and auto-unregisters `/Scripting/Script<id>`.
- DBus `stop()` IS unload — `AbstractScript::stop()` is `deleteLater()`
  (`scripting.h:68`, `scripting.cpp:125`). "Stop" deletes.
- Load-after-unload of the same name is reliable **across separate qdbus
  round-trips** (each reply ⇒ event-loop spin ⇒ DeferredDelete processed).
  Racy only if pipelined.
- "Same name" = the `pluginName` string, verbatim (`findScript`
  `:778-787`); empty name ⇒ file path is the name (`:104-107`).

## 4. kwinrc watcher — external rewrites never reconfigure

- `Options` watcher `options.cpp:86-96`: reacts only to `[KDE]
  AnimationDurationFactor` and `[Xwayland]` (the latter DOES reconfigure —
  the sole watcher-driven trigger in the tree).
- Wayland-session watcher `main_wayland.cpp:184-186`: `[Wayland]
  InputMethod` only. NightLight: own reconfigure only
  (`plugins/nightlight/nightlightmanager.cpp:68-69`).
- `Scripting` has NO file watcher; it reloads only on
  `Workspace::configChanged` from `slotReconfigure`
  (`workspace.cpp:875` ← DBus `reconfigure` `dbusinterface.cpp:48-49,68-71`),
  which reparses kwinrc (`scripting.cpp:699-704`).
- **Conclusion: our `[Plugins]` key write never disturbs the running
  session, same-value or not — it is persistence for the NEXT KWin start
  (or anyone's reconfigure) only.**

## 5. Autoload persistence re-verified

- Scan: `KPackage::PackageLoader::listPackages("KWin/Script", …)` over
  `kwin-wayland/scripts/` then `kwin/scripts/` across GenericDataLocation
  roots, user before system (`scripting.cpp:711-716`).
- Enable flag: group `Plugins`, key `<pluginId>Enabled`
  (`scripting.cpp:709,718-719`); absent → metadata `EnabledByDefault`.
- Identity = metadata `KPlugin.Id`; autoload hard-builds
  `<folder><pluginId>/contents/code/main.js` (`:737-744`) — **the directory
  name must equal the Id** or the script is silently skipped (`:742-745`).
  Ours matches (`linux-voice-access-identity`).
- API gate: `X-Plasma-API` ∈ {javascript, declarativescript}
  (`:721-725`) — ours `javascript`.
- Disabled + loaded → auto-unload on next start (`:728-733`).
- `start()` is idempotent for loaded scripts (-1 skip; run no-op).

## 6. Active window at load time

- Global `workspace` bound before user code (`scripting.cpp:229-231`,
  evaluate at `:276`); `options`, `QTimer`, `KWin`, `readConfig`,
  `registerShortcut`, … likewise pre-bound (`:218-253`).
- `workspace_wrapper.h:34`
  `Q_PROPERTY(KWin::Window *activeWindow READ activeWindow WRITE setActiveWindow NOTIFY windowActivated)`;
  getter returns `nullptr` when nothing is active
  (`workspace_wrapper.cpp:82-85`). Null-guard required.
- So a top-level null-guarded push in main.js fires at `run()`, and the
  one-shot refresh-script pattern (loadScript → run → idle → unloadScript)
  is the zero-reconfigure way to re-push after a daemon restart.

## 7. Alt+Tab destruction on reconfigure — UPSTREAM BUG, chain verified

1. `qdbus org.kde.KWin /KWin reconfigure` → debounce 200 ms
   (`workspace.cpp:856-859`) → `slotReconfigure` (`:865`).
2. `slotReconfigure`: reparse + `options->updateSettings()` + `configChanged`
   + `m_rulebook->load()`, then **for every window**:
   `window->evaluateWindowRules()` (`workspace.cpp:880-881`).
3. → `Window::applyWindowRules` (`window.cpp:4379-4382`) re-applies
   UNCONDITIONALLY, including `setOnActivities(activities())` (`:4429`).
4. **Culprit**: `Window::setOnActivities` calls `updateActivities(false)`
   even when the list did not change — the `m_activityList != activityList`
   guard (`window.cpp:3207`) covers `doSetOnActivities` only, not the
   `updateActivities` call at `:3214`.
5. `Window::updateActivities` does
   `focusChain()->update(this, FocusChain::MakeFirst)` (`window.cpp:3251`)
   unguarded.
6. `FocusChain::update` → `makeFirstInChain` — global + per-desktop chains
   rewritten (`focuschain.cpp:63-106`).
7. Net effect: the whole MRU chain is rewritten into management order —
   Alt+Tab (FocusChainSwitching default, `tabboxconfig.h:268-270`;
   `tabbox.cpp:262,66-68`; `clientmodel.cpp:147-164`) cycles a static
   order; recency destroyed. Per-desktop chains too (`focuschain.cpp:74-81`).
- `setDesktops(desktops())` (`window.cpp:4427`) is safe (early-return on
  unchanged `:713-717`) — only the activities path leaks. FocusChain itself
  is never cleared; no configChanged receiver touches it.
- Bonus perturbation in the same loop: `applyWindowRules` may call
  `workspace()->activateNextWindow(this)` mid-reconfigure
  (`window.cpp:4444-4447`).
- Black flicker consistent with the decoration reload on the same signal
  (`DecorationBridge::reconfigure` ← `Workspace::configChanged`,
  `workspace.cpp:164`) — [INFERENCE: not separately proven].
- Host proof of no-restart (Fedora 43, Plasma 6.5.x X11): identical
  `uuid: {dd2d0d01-…}` + `caption:` from `queryWindowInfo` before/after a
  manual reconfigure; pid + lstart unchanged; Alt+Tab order lost between.
- Suggested upstream fix shape: make `setOnActivities` skip
  `updateActivities` when nothing changed, or make `applyWindowRules`
  skip no-op re-applies.

## 8. Verdict — the minimal side-effect-free protocol

Nothing on the `/Scripting` load/run/stop path or `kwriteconfig6` reaches
Scene, Compositor, `options->updateSettings()`, ScreenEdges, or
DecorationBridge (all callee bodies read). NEVER call `/KWin reconfigure`
or `/Compositor reinit`.

Daemon start (no persistence write unless needed):
1. `qdbus org.kde.KWin /Scripting isScriptLoaded linux-voice-access-identity`
   → true: done (unless content changed → reload below).
2. `qdbus org.kde.KWin /Scripting loadScript <abs path to installed
   contents/code/main.js> linux-voice-access-identity` → id N (`-1` → dup/race: retry
   after the other load settles).
3. `qdbus org.kde.KWin /Scripting/Script<N> run` → handlers live +
   top-level load-time push of `workspace.activeWindow` (null-safe).
4. Persistence when missing only: `kwriteconfig6 --file kwinrc --group
   Plugins --key linux-voice-access-identityEnabled true` (inert in the running
   session; picked up at next KWin start).

Content reload (no reconfigure): `unloadScript linux-voice-access-identity` →
(wait for its reply; separate round-trips suffice) → `loadScript <path>
linux-voice-access-identity` → `run` the fresh `<N>`.

Caveat: if anyone else triggers a reconfigure, `Scripting::start` re-scans
and reloads our enabled package — harmless (loaded ids skipped, and
`runScripts` runs it, which is what we want anyway).
