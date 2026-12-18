# kwin-reconfigure-scope.md — what `/KWin reconfigure` actually does (v6.5.0)

Research agent `KwinReconfigureScope` (scout), 2026-11-26, against
`/tmp/kwin-v6.5.0` (KDE/kwin tag v6.5.0). Paths relative to `src/` unless
noted. Persisted by Main from the agent's inline report (the scout's toolset
has no write capability). Context: our daemon poked `reconfigure` at every
startup; the owner observed a black-screen flicker + Alt+Tab recency loss
from that command by hand, while `pidof kwin_x11` + `ps -o lstart=` proved
the process did not restart.

## 1. WHO calls `Workspace::reconfigure`

Complete caller set (repo-wide grep: only two direct `workspace()->reconfigure()` call sites):

| Path | Evidence |
|---|---|
| (a) DBus `org.kde.KWin /KWin` method `reconfigure` (Q_NOREPLY) | `org.kde.KWin.xml:5-7`; adaptor generated `CMakeLists.txt:313`; `DBusInterface::reconfigure()` → `Workspace::self()->reconfigure()` `dbusinterface.cpp:64-67`; registration `dbusinterface.cpp:43-48` |
| (a2) DBus signal `reloadConfig` (used by kded/ksmserver) | `org.kde.KWin.xml:18`; connect `dbusinterface.cpp:48-49`; `slotReloadConfig` → `reconfigure()` `workspace.cpp:851-855` |
| (b) KConfigWatcher on kwinrc — EXISTS but FILTERED | `options.cpp:86` watcher on kwinrc; callback `options.cpp:87-93`: `[KDE]/AnimationDurationFactor` → animationSpeedChanged only; **`[Xwayland]` group only → `workspace()->reconfigure()`** (`options.cpp:91-92`) |
| (b2) second kwinrc watcher (Wayland only) | `main_wayland.cpp:184-186`; handler handles only `[Wayland]/InputMethod` (`:175-181`) — never reconfigure |
| (c) `org.kde.KDEPlatformTheme /KDEPlatformTheme refreshFonts` → reconfigure | `workspace.cpp:247-252` — Plasma theme/font change triggers full reconfigure |
| (c2) kdeglobals watcher → Xwayland scale only | `workspace.cpp:282-288` |
| (c3) kwininputrc watcher (not kwinrc) | `input.cpp:2936-2938` |

**Answer for linux-voice-access:** KWin does **NOT** auto-reconfigure when an external
process rewrites kwinrc; the watcher reacts only to `[Xwayland]`. Writing
`[Plugins]`/`[Script-*]`/`[Keys]` produces no reaction — the explicit
`/KWin reconfigure` was the only activation trigger (and it is debounced:
200 ms single-shot, `workspace.cpp:856-859`, `:240-243`).

## 2. SCOPE of `Workspace::slotReconfigure` (`workspace.cpp:865-897`)

- `:867` `qCDebug(KWIN_CORE) << "Workspace::slotReconfigure()"` (hidden by default, see §5)
- `:872` `kwinApp()->config()->reparseConfiguration()` — reread kwinrc
- `:873` `options->updateSettings()` = `loadConfig(); Q_EMIT configChanged();` (`options.cpp:629-633`); per-option re-emits only on actual change (`options.cpp:101-107`)
- `:179` `Options::configChanged` → `ScreenEdges::reconfigure`
- `:875` `Q_EMIT Workspace::configChanged()`; consumers (exhaustive, grep `&Workspace::configChanged`):
  - `workspace.cpp:164` → `DecorationBridge::reconfigure` (`decorations/decorationbridge.cpp:135-175`): recreates decorations **only if decoration plugin/theme/no-plugin changed**, else value reload only
  - `decorations/settings.cpp:38` → `SettingsImpl::readSettings`
  - `scripting/scripting.cpp:637` → `Scripting::start` (see 2.iii)
  - `tabbox/tabbox.cpp:285` → `TabBox::reconfigure` (body 465-503: `[TabBox]`/`[TabBoxAlternative]` + border reservations; **no window order touched**)
  - `tiles/tile.cpp:33` → per-`Tile` `windowGeometryChanged` emit
- `:876` `m_userActionsMenu->discard()`
- `:878-883` `m_rulebook->load()` + `evaluateWindowRules()` per window
- `:885-893` borderless-maximized compensation

### (i) Compositing / scene / GL
**Untouched.** Zero connections from `compositor.cpp` to configChanged/reconfigure;
`compositingModeChanged`/`allowTearingChanged` have no in-process consumers
(`options.h:845,848`). No compositor re-init, no scene reset, no forced
repaint. A black frame is not reachable except via decoration re-creation
(only on decoration plugin/theme change — a daemon writing `[Plugins]` never
does that).

### (ii) Effects
**`/KWin reconfigure` does not reconfigure or restart effects in 6.5.0.**
EffectsHandler listens only to `Options::animationSpeedChanged` →
`reconfigureEffects()` (`effecthandler.cpp:155`; body 1254-1260). Full
`EffectsHandler::reconfigure()` → `queryAndLoadAll()` (`:351-354`) runs only
from the constructor (`:292`). The C++ `Effect::reconfigure(flags)` hook
(`effect/effect.h:587`) and scripted effects' `configChanged`
(`scripting/scriptedeffect.cpp:632-638`) are reachable only from
animation-speed change or per-effect DBus `/Effects reconfigureEffect(name)`
(`org.kde.kwin.Effects.xml:8-11`; `effecthandler.cpp:1262-1270`). No
shader/texture reload on the `/KWin reconfigure` path.

### (iii) Scripting
`configChanged → Scripting::start` (`scripting.cpp:637`, body 676-698):
- `queryScriptsToLoad()` (`:700-762`) reparses config and enumerates installed `KWin/Script` packages; a script whose `[Plugins] …Enabled` flipped false is stopped (`:731` → `deleteLater`, `:789-798`).
- Still-enabled loaded scripts: `loadScript` **returns -1, does nothing** when already loaded (`:815-820`); `Script::run()` early-returns `if (running() || m_starting)` (`:165-168`).
→ Already-running scripts are **skipped entirely** — no stop/restart, no shortcut un-register flicker. DBus-injected scripts (kdotool transport) are not in the package enumeration and untouched by reconfigure.

### (iv) Activation / Alt+Tab order
**Nothing under reconfigure can reset it.** KWin-5 `activationListForDesktop`/
`globalActivationList` are gone (zero hits). The Alt+Tab recency order is
Workspace's FocusChain (`focuschain.cpp`), mutated only via
`update(window, MakeFirst)` at activation (`activation.cpp:250`,
`window.cpp:758, 3251`); TabBox reads it (`tabbox.cpp:68,73,78`).
`focuschain.cpp` has **no clear()/reconfigure()/configChanged connection**.
→ Alt+Tab order loss implies the KWin process restarted (fresh empty
FocusChain). Reconfigure cannot cause it.

## 3. Side-effect-free alternative (`/Scripting` DBus)

- `/Scripting` registered `ExportScriptableContents|ExportScriptableInvokables` (`scripting.cpp:636`); Q_SCRIPTABLE surface: `loadScript`, `loadDeclarativeScript`, `isScriptLoaded`, `unloadScript` (`scripting.h:327-330`) + `start` (`:354`).
- Each script is `/Scripting/Script<id>`, interface `org.kde.kwin.Script`, methods exactly `run`/`stop` (`scripting.cpp:109-111`; XML `scripting/org.kde.kwin.Script.xml:5-8`; adaptor `CMakeLists.txt:312`). Script id = `scripts.size()` at load (`:822`) → ids reuse after unload (kdotool v0.3.0 race note).
- Reachable code is scripting-only: `loadScript` (815-827) → `Script` ctor (136-163: QJSEngine) → `run()` (165-179: async file read) → `slotScriptLoadedFromFile` (192-291: globals + evaluate) → `stop` = `deleteLater` (123-125). **No compositor/scene/effect symbol referenced anywhere on this path.**
- Logging: successful load/run/stop — none. Syntax error → `qCWarning(KWIN_SCRIPTING)` (`:289-293`), visible by default. Unreadable file → DBus error `org.kde.kwin.Scripting.FileError` (`:198-207`).

## 4. JS `workspace` global at load time

- Bound at `scripting.cpp:229-231` inside `slotScriptLoadedFromFile` **before** the body evaluates (`:276`) → a top-level `workspace.activeWindow` read at load time is valid.
- `scripting/workspace_wrapper.h:34`: `Q_PROPERTY(KWin::Window *activeWindow READ activeWindow WRITE setActiveWindow NOTIFY windowActivated)` (READ `workspace_wrapper.cpp:82-85`). **Can be null** (`workspace.cpp:254` init; null path exists) → guard in JS.
- kdotool's `workspace_activeWindow()` is kdotool's own template helper
  (`src/templates.rs` SCRIPT_HEADER: `workspace_activeWindow = () => workspace.activeWindow;`), not KWin-provided.

## 5. Observability

- Only reconfigure-path log: `qCDebug(KWIN_CORE) << "Workspace::slotReconfigure()"` (`workspace.cpp:867`). Both KWIN_CORE (`utils/common.cpp:24`) and KWIN_SCRIPTING (`scripting/scripting_logging.cpp:10`) default to QtWarningMsg → debug OFF, absent from `journalctl --user` by default. Enabling: `QT_LOGGING_RULES=kwin_core.debug=true` at kwin start.
- Restart vs reconfigure: journal shows unit stop/start + new PID on a
  kwin_x11 restart; plain reconfigure shows nothing. Strongest no-env test:
  **window uuids** — `Window::internalId` is a per-Window `QUuid::createUuid()`
  (`window.cpp:62`; CONSTANT `window.h:272`; DBus `uuid` `dbusinterface.cpp:144`).
  A KWin restart changes every uuid while X11 XIDs survive; same uuid ⇒ no
  restart. A script cannot observe its own host's restart (dies with KWin).
- An X11 `kwin_x11` restart visibly: WM_S0 takeover, all windows reparented,
  decorations destroyed+rebuilt, brief unmap/remap black flash, focus reset,
  Alt+Tab chain empty — matching the owner's symptom set, which per §2 the
  reconfigure path cannot produce. Unresolved at research time: the owner's
  pid was stable, so "restart" was not confirmed either; discriminating test
  = uuid probe before/after a manual `qdbus org.kde.KWin /KWin reconfigure`.

## Direct answers to the linux-voice-access questions

1. KWin will not pick up our `[Plugins]` key by itself; explicit `reconfigure`
   was the only trigger — which is exactly what must be avoided.
2. `/Scripting loadScript` + `run` (+ `stop`/`unloadScript`) is provably
   scripting-only: zero scene/compositor/effect contact — the flicker-free
   load path for VS-36 v3.
3. A load-time `workspace.activeWindow` push in main.js is valid (global
   bound before body eval), with a null guard.
4. If the manual-reconfigure flicker+chain-loss is real without a restart,
   v6.5.0's reconfigure path contains behavior beyond this source reading —
   worth an upstream report; our v3 design is unaffected either way because
   it never calls `reconfigure`.
