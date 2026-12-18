# KWin -> external daemon: per-activation window identity (KWin v6.5.0)

Round 2 follow-up. KWin evidence pinned to KDE/kwin tag `v6.5.0`
(tarball `https://invent.kde.org/plasma/kwin/-/archive/v6.5.0/kwin-v6.5.0.tar.gz`;
paths below are relative to `src/`). `master` used only for cross-checks.
Qt evidence: `qt/qtbase` and `qt/qtdeclarative` tag `v6.9.2`.
kdotool evidence: `github.com/jinliu/kdotool` @ `be03ce9`.
FocusNotifier evidence: `github.com/c-massie/FocusNotifier` @ `master`.

Nothing in `/project/linux-voice-access` was modified. All work happened in `/tmp`.

## 0. Executive summary

* The complete KWin DBus surface contains **no** active-window method or signal (§1).
  `loadScript` is **not** on `org.kde.kwin.Effects`; it is on `org.kde.kwin.Scripting`
  at object path `/Scripting`, and it takes a filesystem path (§2).
* A KWin JavaScript script has a global `callDBus(service, path, interface, method,
  arg1..arg9[, callback])` that performs an **async** session-bus method call from inside
  KWin. This is the only supported way for KWin to push to an external process (§3).
* kdotool needs **nothing installed**. It writes a JS file to a temp path, calls
  `org.kde.KWin /Scripting` `org.kde.kwin.Scripting.loadScript`, then
  `org.kde.KWin /Scripting/Script<id>` `org.kde.kwin.Script.run`, and receives the result
  as an ordinary **method call on its own unique bus name** (`:1.x`) sent by
  `callDBus("...", "/", "", "result", payload)`. The QML/JS side owns no name (§4).
* Ranked verdict (§5): an **installed, kwinrc-enabled JS script that `callDBus`-pushes to a
  name owned by the python daemon** wins. It is the only channel that pushes per activation,
  survives KWin restart, and works unchanged on `kwin_x11` and `kwin_wayland`, because KWin
  6.5 has one `Workspace` and one `Window` class for both stacks.

## 1. Every DBus registration in KWin v6.5.0

`grep -rn "registerService\|registerObject" src/` (v6.5.0) yields the full list below.
Bus connection is `QDBusConnection::sessionBus()` in every case.

The well-known name `org.kde.KWin` is owned once, by `DBusInterface`
(`dbusinterface.cpp:40` `m_serviceName(QStringLiteral("org.kde.KWin"))`, `:47`
`dbus.registerService(m_serviceName)`). `DBusInterface` is constructed in the shared
`Workspace` constructor (`workspace.cpp:166` `new DBusInterface(this);`), so the name and
all objects below exist on both `kwin_wayland` and `kwin_x11`.

Every object registered inside the kwin process without its own `registerService` call is
reachable under `org.kde.KWin` plus that object path.

### 1.1 Core (in libkwin, always present)

| Object path | Interface | Own name? | Registration |
|---|---|---|---|
| `/KWin` | `org.kde.KWin` (`dbusinterface.h:42`) | `org.kde.KWin` | `dbusinterface.cpp:46-47` |
| `/Compositor` | `org.kde.kwin.Compositing` (`dbusinterface.h:104`) | rides on `org.kde.KWin` | `dbusinterface.cpp:232` |
| `/VirtualDesktopManager` | `org.kde.KWin.VirtualDesktopManager` (`dbusinterface.h:180`) | rides | `dbusinterface.cpp:297-299` |
| `/Plugins` | `org.kde.KWin.Plugins` (`dbusinterface.h:251`) | rides | `dbusinterface.cpp:446-448` |
| `/Session` | `org.kde.KWin.Session` | rides | `sm.cpp:310` |
| `/Effects` | `org.kde.kwin.Effects` (`effect/effecthandler.h:115`) | rides | `effect/effecthandler.cpp:153` |
| `/Scripting` | `org.kde.kwin.Scripting` (`scripting/scripting.h:316`) | rides | `scripting/scripting.cpp:636` |
| `/Scripting/Script<id>` | `org.kde.kwin.Script` | rides | `scripting/scripting.cpp:111` |
| `/org/kde/KWin` (note: not `/KWin`) | `org.kde.KWin.TabletModeManager` (`tabletmodemanager.h:23`) | rides | `tabletmodemanager.cpp:122-127` |
| `/ColorPicker` | `org.kde.kwin.ColorPicker` (`plugins/colorpicker/colorpicker.h:24`) | rides | `plugins/colorpicker/colorpicker.cpp:52` |
| `/FTrace` | `org.kde.kwin.FTrace` (`ftrace.h:33`) | rides | `ftrace.cpp:31` |
| `/VirtualKeyboard` | no `Q_CLASSINFO` in `virtualkeyboard_dbus.h`; Qt falls back to the C++ class name `[INFERENCE]` | rides | `virtualkeyboard_dbus.cpp:19-21` |
| `/org/freedesktop/a11y/Manager` | `org.freedesktop.a11y.KeyboardMonitor` (`org.freedesktop.a11y.xml`) | `org.freedesktop.a11y.Manager` | `a11ykeyboardmonitor.cpp:37-38` |
| `/Layouts` | `org.kde.KeyboardLayouts` (`keyboard_layout.h:76`) | `org.kde.keyboard` (`keyboard_layout.cpp:189-190`) | `keyboard_layout.cpp:202-203` |
| `/org/kde/KWin/InputDevice` | `org.kde.KWin.InputDeviceManager` (`backends/libinput/connection.cpp:44`) | rides | `backends/libinput/connection.cpp:62-65` |
| `/org/kde/KWin/InputDevice/<sysname>` | `org.kde.KWin.InputDevice` (`backends/libinput/device.h:57`) | rides | `backends/libinput/device.cpp:475-477` |

Method lists for the XML-driven objects (adaptors are generated from those XML files by
`qt_add_dbus_adaptor`, `src/CMakeLists.txt:312-319`, so the XML is exactly the external
surface - extra `Q_SCRIPTABLE` slots in C++ are **not** exported):

* `org.kde.KWin` (`org.kde.KWin.xml`): `reconfigure` (NoReply), `killWindow` (NoReply),
  `setCurrentDesktop(i)->b`, `currentDesktop()->i`, `nextDesktop`, `previousDesktop`,
  `supportInformation()->s`, `activeOutputName()->s`, `showDebugConsole`, `replace`,
  `queryWindowInfo()->a{sv}`, `getWindowInfo(s)->a{sv}`, `showDesktop(b)` (NoReply);
  property `showingDesktop` (read); signals `reloadConfig`, `showingDesktopChanged(b)`.
* `org.kde.kwin.Compositing` (`org.kde.kwin.Compositing.xml`): **no methods**; properties
  `active`, `compositingPossible`, `compositingNotPossibleReason`, `openGLIsBroken`,
  `compositingType`, `supportedOpenGLPlatformInterfaces`, `platformRequiresCompositing`;
  signal `compositingToggled(b)`. (KWin itself connects to a `reinit` member at
  `dbusinterface.cpp:233-234`, but that name is absent from the XML, so it is not callable
  from outside.)
* `org.kde.KWin.VirtualDesktopManager` (`org.kde.KWin.VirtualDesktopManager.xml`):
  properties `count`, `current` (rw), `rows` (rw), `navigationWrappingAround` (rw),
  `desktops a(iss)`; methods `createDesktop`, `setDesktopName`, `removeDesktop`; signals
  `countChanged`, `rowsChanged`, `currentChanged`, `navigationWrappingAroundChanged`,
  `desktopDataChanged`, `desktopCreated`, `desktopRemoved`.
* `org.kde.KWin.Plugins` (`org.kde.KWin.Plugins.xml`): properties `LoadedPlugins`,
  `AvailablePlugins`; methods `LoadPlugin(s)->b`, `UnloadPlugin(s)`.
* `org.kde.KWin.Session` (`org.kde.KWin.Session.xml`): `setState(u)`, `loadSession(s)`,
  `aboutToSaveSession(s)`, `finishSaveSession(s)`, `quit()`, `closeWaylandWindows()->b`.
* `org.kde.kwin.Effects` (`org.kde.kwin.Effects.xml`): see §2.
* `org.kde.kwin.Script` (`scripting/org.kde.kwin.Script.xml`): `run`, `stop`.
* `org.kde.kwin.Scripting` (no XML; runtime adaptor with
  `ExportScriptableContents | ExportScriptableInvokables`): `loadScript(s,s)->i`,
  `loadDeclarativeScript(s,s)->i`, `isScriptLoaded(s)->b`, `unloadScript(s)->b`,
  `start()`; no signals. Slots come from `scripting.h:322-325` and `:346`.
* `org.freedesktop.a11y.KeyboardMonitor` (`org.freedesktop.a11y.xml`): `GrabKeyboard`,
  `UngrabKeyboard`, `WatchKeyboard`, `UnwatchKeyboard`,
  `SetKeyGrabs(au, a(uu))`; signal `KeyEvent(b,u,u,u,q)`.
* `org.kde.KeyboardLayouts` (`keyboard_layout.h:89-98`, exported with
  `ExportAllSlots | ExportAllSignals`): `switchToNextLayout`, `switchToPreviousLayout`,
  `setLayout(u)->b`, `getLayout()->u`, `getLayoutsList()`; signals `layoutChanged(u)`,
  `layoutListChanged()`.
* `org.kde.KWin.TabletModeManager` (`tabletmodemanager.h:23-26`): properties
  `tabletModeAvailable`, `tabletMode`; exported with `ExportAllProperties |
  ExportAllSignals | ExportAllSlots` (`tabletmodemanager.cpp:124-127`).
* `org.kde.KWin.InputDeviceManager` (`backends/libinput/connection.cpp:44-65`): property
  `devicesSysNames`, signals `deviceAdded(s)`, `deviceRemoved(s)`. Note
  `connection.cpp:70` unregisters a different path (`/org/kde/KWin/InputDeviceManager`),
  so cleanup does not match registration.
* `org.kde.kwin.ColorPicker`: `pick()` (`colorpicker.h:39`).
* `org.kde.kwin.FTrace`: `setEnabled(bool)` (`ftrace.h:62`).
* `/VirtualKeyboard` (`virtualkeyboard_dbus.h:21-46`): properties `available`, `enabled`,
  `active`, `visible`, `activeClientSupportsTextInput`; slots `willShowOnActive()`,
  `forceActivate()`; signals `enabledChanged`, `activeChanged`, `visibleChanged`,
  `availableChanged`, `activeClientSupportsTextInputChanged`.

### 1.2 Plugins (same bus connection, loaded only if the plugin is enabled)

| Object path | Interface | Own name? | Registration |
|---|---|---|---|
| `/org/kde/KWin/ScreenShot2` | `org.kde.KWin.ScreenShot2` | `org.kde.KWin.ScreenShot2` | `plugins/screenshot/screenshotdbusinterface2.cpp:132-134, 203-204` |
| `/org/kde/KWin/NightLight` | `org.kde.KWin.NightLight` | `org.kde.KWin.NightLight` | `plugins/nightlight/nightlightdbusinterface.cpp:104-105` |
| `/org/kde/KWin/Effect/WindowView1` | `org.kde.KWin.Effect.WindowView1` | `org.kde.KWin.Effect.WindowView1` | `plugins/windowview/windowvieweffect.cpp:24-25, 38-39` |
| `/org/kde/KWin/HighlightWindow` | `org.kde.KWin.HighlightWindow` | `org.kde.KWin.HighlightWindow` | `plugins/highlightwindow/highlightwindow.cpp:30-34` |
| `/org/kde/KWin/BlendChanges` | `org.kde.KWin.BlendChanges` | rides | `plugins/blendchanges/blendchanges.cpp:24-27` |
| `/org/kde/KWin/Effect/OutputLocator1` | `org.kde.KWin.Effect.OutputLocator1` | rides | `plugins/outputlocator/outputlocator.cpp:59-62` |
| `/org/kde/KWin/Effect/SystemBell1` | `org.kde.KWin.Effect.SystemBell1` | rides | `plugins/systembell/systembell.cpp:49-52` |
| `/ColorPicker` | `org.kde.kwin.ColorPicker` | rides | see §1.1 |
| `/WindowsRunner` | `org.kde.KWin.WindowsRunner` (`plugins/krunner-integration/windowsrunnerinterface.h:30`) | calls `registerService("org.kde.KWin")` at `windowsrunnerinterface.cpp:32` (fails harmlessly; kwin already owns it) | `windowsrunnerinterface.cpp:31-32` |
| `/modules/kded_touchpad` | (scriptable contents) | `org.kde.touchpad` | `plugins/touchpadshortcuts/touchpadshortcuts.cpp:20-21` |
| `/org/kde/KWin/EIS/RemoteDesktop` | `org.kde.KWin.EIS.RemoteDesktop` | rides | `plugins/eis/eisbackend.cpp:96` |
| `/org/kde/KWin/EIS/InputCapture` | `org.kde.KWin.EIS.InputCaptureManager` | rides | `plugins/eis/eisinputcapturemanager.cpp:133` |
| per-session path (`m_dbusPath`) | `org.kde.KWin.EIS.InputCapture` | rides | `plugins/eis/eisinputcapture.cpp:118` |

Method lists: `ScreenShot2` (`org.kde.KWin.ScreenShot2.xml`) `CaptureWindow`,
`CaptureActiveWindow`, `CaptureArea`, `CaptureScreen`, `CaptureActiveScreen`,
`CaptureInteractive`, `CaptureWorkspace`. `NightLight`
(`org.kde.KWin.NightLight.xml`) `inhibit`, `uninhibit`, `preview`, `stopPreview` plus 12
read-only properties. `WindowView1` (`org.kde.KWin.Effect.WindowView1.xml`) `activate`.
`WindowsRunner` is a krunner1 adaptor: `Match(s)`, `Run(id, actionId)`, `Actions()`,
generated from `plugins/krunner-integration/org.kde.krunner1.xml`
(`plugins/krunner-integration/CMakeLists.txt`).

### 1.3 Names owned by other processes in the same tree

* `org.kde.KWinWrapper` - readiness marker of the `kwin_wrapper` restart helper
  (`helpers/wayland_wrapper/kwin_wrapper.cpp:169`, comment at `:10-19`: it keeps the
  Wayland socket across a kwin restart and relaunches kwin). No object path registered.
* `org.kde.kappmenuview` - service name only, registered when the title-bar app-menu
  button is enabled (`appmenu.cpp:25` `s_viewService`, `:57` registerService,
  `:61` unregisterService). KWin is otherwise a *client* of `org.kde.kappmenu`
  (`org.kde.kappmenu.xml` is compiled with `qt_add_dbus_interface`,
  `src/CMakeLists.txt:328`).

### 1.4 What the surface does not offer

* No active-window method and no active-window signal anywhere on the bus. The only
  routes to identity are `queryWindowInfo` (starts an interactive crosshair pick; error
  `org.kde.KWin.Error.UserCancel` on cancel, `org.kde.KWin.Error.InvalidWindow` for
  unmanaged windows - `dbusinterface.cpp:157-174`), `getWindowInfo(uuid)`
  (`dbusinterface.cpp:176-184`, needs the UUID, returns `{}` for an unknown UUID),
  `ScreenShot2.CaptureActiveWindow` (pixels, no identity), and `WindowsRunner.Match`
  (search-term ranked list, only if the krunner plugin is enabled).
* `clientToVariantMap` (`dbusinterface.cpp:117-149`) is the payload of both window-info
  calls: `resourceClass`, `resourceName`, `desktopFile`, `role`, `caption`,
  `clientMachine`, `localhost`, `type`, `x`, `y`, `width`, `height`, `desktops`,
  `minimized`, `fullscreen`, `keepAbove`, `keepBelow`, `noBorder`, `skipTaskbar`,
  `skipPager`, `skipSwitcher`, `maximizeHorizontal`, `maximizeVertical`,
  `uuid` (= `c->internalId().toString()`, `dbusinterface.cpp:144`), `activities`
  (conditional), `layer`. There is no `pid` here, unlike the scripting API (§3).
* `master` is identical for this question: `src/org.kde.KWin.xml` and
  `src/org.kde.kwin.Effects.xml` diff clean against v6.5.0, and `master`
  `scripting/scripting.h` still has exactly `loadScript`/`loadDeclarativeScript`/
  `isScriptLoaded`/`unloadScript`/`start` as the `Q_SCRIPTABLE` surface (lines 316-346).

## 2. `org.kde.kwin.Effects` in v6.5.0: no script loading

The XML is `src/org.kde.kwin.Effects.xml`; the implementation is
`effect/effecthandler.h:115` (`Q_CLASSINFO("D-Bus Interface", "org.kde.kwin.Effects")`) plus
the slots at `effecthandler.h:1063-1073`, adaptor registered at
`effect/effecthandler.cpp:153`.

Full external surface: properties `activeEffects`, `loadedEffects`, `listOfEffects`;
methods `reconfigureEffect(s)`, `loadEffect(s)->b`, `toggleEffect(s)`, `unloadEffect(s)`,
`isEffectLoaded(s)->b`, `isEffectSupported(s)->b`, `areEffectsSupported(as)->ab`,
`supportInformation(s)->s`, `debug(s,s)->s`.

**There is no `loadScript` on this interface.** The only loading call is
`loadEffect(name)`, and `name` is an *installed package/plugin id*, never a path:

* `EffectsHandler::loadEffect` just forwards to the loader
  (`effect/effectloader.cpp:456-464`), which asks each sub-loader in turn.
* Scripted (JS/QML) effects are resolved by `ScriptedEffectLoader::findEffect`
  (`effectloader.cpp:231-249`) through
  `KPackage::PackageLoader::listPackages("KWin/Effect", "kwin-wayland/effects")` and
  `"kwin/effects"` (`effectloader.cpp:227-230`). A name is matched case-insensitively
  against `KPluginMetaData::pluginId()`. So the effect must already be installed with a
  `metadata.json` declaring `"KPackageStructure": "KWin/Effect"` and `"X-Plasma-API"`.
* Native C++ effects are resolved by `PluginEffectLoader::findAllEffects` =
  `KPluginMetaData::findPlugins("kwin/effects/plugins")`
  (`effectloader.cpp:406-409`, `:398-400`).

Return values:

* Already loaded -> `false`, plus a journal line `"<name> already loaded"`
  (`effectloader.cpp:124-127` for scripted, `:356-359` for plugins).
* Unknown name -> `false` (invalid `KPluginMetaData`: `effectloader.cpp:108-114`;
  plugin loader logs `Plugin info is not valid`, `effectloader.cpp:345-348`).
* Bad `X-Plasma-API` -> `false` + `qCWarning` naming the allowed values
  (`effectloader.cpp:136-141`).

**Nothing in this DBus path writes configuration, so `loadEffect` does not survive a KWin
restart.** Persistence lives only in `kwinrc` group `[Plugins]`, key
`<effectId>Enabled`, read at startup by `AbstractEffectLoader::readConfig`
(`effectloader.cpp:51-71`) and consumed by `queryAndLoadAll`
(`effectloader.cpp:206-225` for scripted, `:397-404` for plugins). The KCM writes that key
(`kcms/common/effectsmodel.cpp:543-547` calls `loadEffect`/`unloadEffect` on the interface
in addition to writing config).

The one DBus entry point that accepts an arbitrary filesystem path is on the *scripting*
interface, not the effects interface:

* `int loadScript(const QString &filePath, const QString &pluginName = QString())` -
  `scripting/scripting.h:322`, `Q_SCRIPTABLE Q_INVOKABLE`, exported on `/Scripting`
  (interface `org.kde.kwin.Scripting`, `scripting.h:316`, registration
  `scripting/scripting.cpp:636`). `loadDeclarativeScript` (`scripting.h:323`) is the QML
  twin.
* Implementation `scripting/scripting.cpp:815-826`: it does **not** install or package
  anything. It refuses (`return -1`) if a script with the same `pluginName` is already
  loaded (`:817-819`), otherwise `id = scripts.size()` (`:820`) and a `KWin::Script` object
  is created for that file. `loadDeclarativeScript` (`:828-838`) is identical with a
  `DeclarativeScript`.
* Each script object registers `/Scripting/Script<id>` with interface
  `org.kde.kwin.Script` (`scripting.cpp:110-112`, adaptor from
  `scripting/org.kde.kwin.Script.xml` = `run` + `stop`).
* The file is read lazily in `run()`, off the main thread
  (`scripting.cpp:168-180` -> `loadScriptFromFile` `:182-189`). Failure modes:
  unreadable/empty file -> error reply `org.kde.kwin.Scripting.FileError` with
  `"Could not open <file>"` and the script object is dropped
  (`scripting.cpp:205-215`); JS syntax/runtime error at top level ->
  `qCWarning(KWIN_SCRIPTING, "%s:%d: error: %s", ...)` and `deleteLater()`
  (`scripting.cpp:284-290`), i.e. the script silently disappears while the DBus call
  still reports success.
* `stop` is destructive: `AbstractScript::stop()` is `deleteLater()`
  (`scripting.cpp:123-126`). `run` on an already-running script is a no-op
  (`scripting.cpp:169-171`). So `run` then `stop` (what kdotool does) is correct for a
  one-shot and fatal for a long-lived pusher.
* DBus default arguments: the second parameter's default is a C++ default. The Qt DBus
  meta-object generator for exported objects has no notion of default arguments
  (`qtbase` `v6.9.2` `src/dbus/qdbusmetaobject.cpp` builds one slot signature per method;
  grep for default handling finds none), so send both arguments. kdotool does exactly that
  (see §4) and it is the shape this report recommends; a one-argument call was not tested
  here. `[INFERENCE]`

## 3. KWin scripting API v6.5.0: `callDBus`, window identity, activation signal

### 3.1 `callDBus` exists for JavaScript scripts

Signature (`scripting/scripting.h:112-121`):

```cpp
Q_INVOKABLE void callDBus(const QString &service, const QString &path,
                          const QString &interface, const QString &method,
                          const QJSValue &arg1 = QJSValue(), ... const QJSValue &arg9 = QJSValue());
```

It is injected as a **global function** for every JS script: the global list
`{"readConfig", "callDBus", "registerShortcut", ...}` is copied from the `Script` object
onto the engine's global object (`scripting/scripting.cpp:235-249`), next to the globals
`workspace`, `options`, `KWin`, `QTimer` (`scripting.cpp:216-233`).
Documented in `scripting/documentation-global.xml:128-130`.

Implementation (`scripting/scripting.cpp:300-373`):

* Session bus only: `QDBusMessage::createMethodCall(service, path, interface, method)`,
  sent with `QDBusConnection::sessionBus().asyncCall(message)` (`:350-352`). No timeouts,
  no blocking.
* Up to 9 arguments, converted with `QJSValue::toVariant()` (`:343-346`). Trailing
  **callable** argument is treated as a callback, not as a D-Bus argument
  (`:338-341`).
* Return: `undefined`. With a callback, the reply arguments are passed to it; on error the
  only observable effect is a journal warning
  `qCWarning(KWIN_SCRIPTING) << "Received D-Bus message is error:"` (`:357-366`).
  Without a callback the `QDBusPendingCall` is dropped, so a failed push (dead daemon) is
  **silently discarded with no journal output** (`:351-354`).
* Thread: everything runs on the KWin main/GUI thread. The `QJSEngine` belongs to the
  `Script` object (`scripting.cpp:133-146`), the `Scripting` singleton is created in the
  `Workspace` constructor (`workspace.cpp:264`, unconditional), and the `QDBusConnection`
  used is the kwin main-thread session bus connection.
* A script **cannot** own a D-Bus name and **cannot** subscribe to D-Bus signals: there is
  no API for either in `scripting/`. It can only make outbound calls.
* QML/declarative scripts get the equivalent as a type instead of a global:
  `qmlRegisterType<DBusCall>("org.kde.kwin", 3, 0, "DBusCall")`
  (`scripting/scripting.cpp:653`), class in `scripting/dbuscall.h` - properties `service`,
  `path`, `dbusInterface`, `method`, `arguments`, slot `call()`, signals `finished` /
  `failed` (documented at `dbuscall.h:19-64`: always session bus, always async). The
  `failed` signal is the only scripting-visible push error.

### 3.2 Workspace wrapper (`scripting/workspace_wrapper.h`)

`WorkspaceWrapper` (`:29`) is exposed to JS as the global `workspace`
(`scripting/scripting.cpp:222-225`, instance `QtScriptWorkspaceWrapper` created in the
`Scripting` constructor, `scripting.cpp:631`) and to QML as singleton `Workspace` of module
`org.kde.kwin` 3.0 (`scripting.cpp:661-664`, class `DeclarativeScriptWorkspaceWrapper`,
`workspace_wrapper.h:449-461`).

Q_PROPERTYs (`:30-63`): `desktops`, `currentDesktop` (rw), **`activeWindow`**
(`KWin::Window *`, READ activeWindow WRITE setActiveWindow NOTIFY windowActivated, `:32`),
`desktopGridSize`, `desktopGridWidth`, `desktopGridHeight` (rw), `workspaceWidth`,
`workspaceHeight`, `workspaceSize`, `activeScreen`, `screens`, `screenOrder`,
`currentActivity` (rw), `activities`, `virtualScreenSize`, `virtualScreenGeometry`,
`stackingOrder`, `cursorPos`. QML-only extra: `windows` list property
(`workspace_wrapper.h:452-453`).

Signals (`:70-152`): **`windowActivated(KWin::Window *window)` (`:74`)**,
`windowAdded(Window*)`, `windowRemoved(Window*)`, `desktopsChanged`, `desktopLayoutChanged`,
`screensChanged`, `screenOrderChanged`, `currentActivityChanged(QString)`,
`activitiesChanged(QString)`, `activityAdded(QString)`, `activityRemoved(QString)`,
`virtualScreenSizeChanged`, `virtualScreenGeometryChanged`,
`currentDesktopChanged(VirtualDesktop *previous)` (`:141`), `cursorPosChanged`.

Methods: `Q_INVOKABLE screenAt(QPointF)`, `tilingForScreen` (x2, deprecated 6.3),
`rootTile(output, desktop)`, `raiseWindow(Window*)`, `constrain`/`unconstrain` (new in 6.5,
`:270-290`), `windowAt(QPointF, count=1)`, `isEffectActive(pluginId)`;
`Q_SCRIPTABLE clientArea` (3 overloads), `createDesktop(int, QString)`,
`removeDesktop`, `moveDesktop`, `supportInformation()`;
`Q_SCRIPTABLE getClient(qulonglong windowId)` **only under `#if KWIN_BUILD_X11`**; and the
JS-only `Q_INVOKABLE QList<KWin::Window *> windowList()` on `QtScriptWorkspaceWrapper`
(`:437-447`). Plus the ~40 `public Q_SLOTS` binding actions (`slotWindowClose`,
`slotSwitchDesktopNext`, ...).

Signal wiring and stack coverage: `scripting/workspace_wrapper.cpp:39-41` forwards
`Workspace::windowAdded/windowRemoved/windowActivated` unchanged. The single emitter is
`activation.cpp:279` `Q_EMIT windowActivated(m_activeWindow);` inside the shared
`Workspace::setActiveWindow` path - one code path for X11 clients and Wayland windows.
It can emit with a null pointer (focus left the workspace), so scripts must null-check.
`WorkspaceWrapper::activeWindow()` is `workspace()->activeWindow()`
(`workspace_wrapper.cpp:82-84`); the setter is `workspace_wrapper.cpp:231`.

`master` cross-check: `activeWindow` property and `windowActivated(KWin::Window *)` are
unchanged (`master src/scripting/workspace_wrapper.h:64` and `:182`).

### 3.3 Window wrapper: the scripting window type is `KWin::Window`

There is no separate `window_wrapper.h` in 6.5.0; the scripting/QML window type is the
unified `KWin::Window` (`src/window.h`, registered with
`qmlRegisterAnonymousType<KWin::Window>("org.kde.kwin", 3)` at
`scripting/scripting.cpp:668`). Identity fields a script can read per window:

| Property | Line | Notes |
|---|---|---|
| `resourceClass` (QString) | `window.h:128` | NOTIFY `windowClassChanged` |
| `resourceName` (QString) | `window.h:127` | same notify |
| `desktopFileName` (QString) | `window.h:516` | NOTIFY `desktopFileNameChanged` |
| `internalId` (**QUuid**) | `window.h:272` | `CONSTANT`; `QUuid m_internalId` (`:1782`), assigned `QUuid::createUuid()` per window (`window.cpp:62`) |
| `pid` (int) | `window.h:279` | `CONSTANT` |
| `caption` / `captionNormal` | `window.h:394` / `:399` | title |
| `windowRole` | `window.h:129` | |
| `tag` / `description` | `window.h:567` / `:572` | |
| `active` | `window.h:303` | NOTIFY `activeChanged` |
| `desktops`, `onAllDesktops`, `activities`, `output`, `windowType`, `layer`, `minimized`, `fullScreen`, `skipTaskbar`, `keepAbove/Below`, `frameGeometry`, `opacity`, `closeable`, `icon` | `:124-560` | the rest of the ~90 property surface |

Only one `Q_INVOKABLE` on the window itself: `setMaximize(bool,bool,restore)`
(`window.h:1057`); everything else is property-based (e.g. `w.closeWindow()` used by
kdotool resolves through the exported `closeWindow` slot, `window.h` public slots).

`internalId` as a string: KWin's own DBus surface uses the **braced** UUID form,
`{QStringLiteral("uuid"), c->internalId().toString()}` (`dbusinterface.cpp:144`), and parses
it back with `QUuid::fromString(uuid)` (`dbusinterface.cpp:178`). kdotool's README states
the same shape: `window id ... looks like a UUID (`{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}`)`.
In JS the property arrives as a wrapped `QVariant` (no `QUuid` special-casing in
`qtdeclarative` `v6.9.2` - greps of `src/qml/jsapi/qjsengine.cpp`-level API plus
`src/qml/jsruntime/qv4engine.cpp` and `qv4variantobject.cpp` show no `QUuid` branch);
kdotool compares it against a string with `==` and stringifies it, and that is the pattern
to copy; prefer `String(w.internalId)` when inserting into JSON. `[INFERENCE]`

Where the identity values come from, per stack (all via
`Window::setResourceClass(name, class)` `window.cpp:178-182`, which emits
`windowClassChanged`):

* X11: `x11window.cpp:3097` from `WM_CLASS` (`windowClassName`/`windowClassClass`);
  `desktopFileName` from `_KDE_NET_WM_DESKTOP_FILE` (`events.cpp:370`,
  `x11window.cpp:451`).
* Wayland xdg-shell: `xdgshellwindow.cpp:993` `setResourceClass(resourceName(), appId)` ->
  `resourceClass` is the app id (e.g. `org.kde.dolphin`); `desktopFileName` defaults to the
  app id (`xdgshellwindow.cpp:997`).
* Wayland xx-pip: `xxpipv1window.cpp:117-118` (app id).
* Wayland surface without shell: `waylandwindow.cpp:167` uses the executable file name for
  both name and class.

`resourceName`/`resourceClass` comments say "it is always lowercase" (`window.h:2082-2090`),
but the X11 path stores the raw `WM_CLASS` strings, so normalise case on our side.

## 4. kdotool: how the existing xdotool-alike does it, and the push precedent

Repo: `github.com/jinliu/kdotool` (Rust), commit `be03ce9`, `version = "0.3.0"`
(`Cargo.toml:3`). DBus client crate `dbus = "0.9.10"` (`Cargo.toml:33`).

### 4.1 Nothing is installed

There is no KWin script package, no KWin plugin, no D-Bus configuration file, no
name owned by kdotool. The only runtime requirement is
`KDE_SESSION_VERSION == "6"` (`src/lib.rs:68-72`) plus kwin's built-in scripting API.
Per invocation kdotool writes the generated JS to a temp file
(`src/lib.rs:141-143`, `tempfile::NamedTempFile::with_prefix("kdotool-")`).

### 4.2 The call sequence (every kdotool command)

From `run_script` (`src/lib.rs:110-190`):

1. A dedicated listen connection is opened first so its address can be baked into the
   script: `let self_conn = SyncConnection::new_session()?;` and
   `context.dbus_addr = self_conn.unique_name().to_string();`
   (`src/lib.rs:84-85`). `dbus_addr` is therefore a **unique name** like `:1.42`.
2. JS is rendered from handlebars templates (`src/lib.rs:90-99`;
   `templates.rs` `SCRIPT_HEADER`, the `STEP_*` bodies, `SCRIPT_FOOTER`).
3. Load: proxy `"org.kde.KWin"` + `"/Scripting"` (`src/lib.rs:113-115`), then
   `method_call("org.kde.kwin.Scripting", "loadScript", (path, script_name))`
   -> `script_id: i32` (`src/lib.rs:145-149`). Both arguments are always sent.
   `script_id < 0` is reported as "Failed to load script. A script with the same name may
   already exist." (`src/lib.rs:150-154`).
4. Run: proxy `"org.kde.KWin"` + `format!("/Scripting/Script{script_id}")`, then
   `method_call("org.kde.kwin.Script", "run", ())` and immediately
   `method_call("org.kde.kwin.Script", "stop", ())` (`src/lib.rs:157-163`).
5. Receive: a method-call receiver on its own connection -
   `self_conn.start_receive(MatchRule::new_method_call(), ...)` matching member names
   `result` / `error` (`src/lib.rs:117-138`) - pumped with
   `self_conn.process(Duration::from_millis(100))` until a 5 s timeout
   (`src/lib.rs:164-182`).
6. Cleanup: best-effort `method_call("org.kde.kwin.Scripting", "unloadScript",
   (script_name,))` (`src/lib.rs:183-186`).

The reverse channel is created entirely by the script side (`templates.rs`
`SCRIPT_HEADER`):

```js
function output_result(message) { ... callDBus("{{{dbus_addr}}}", "/", "", "result", message.toString()); }
function output_error(message) { ... callDBus("{{{dbus_addr}}}", "/", "", "error", message.toString()); }
```

and the footer always closes with
`callDBus("{{{dbus_addr}}}", "/", "", "finished", "{{{marker}}}")`
(`templates.rs:78`). So: **object path `/`, empty interface, method name = the verb**.
The QML/JS side never registers a name; the external process is the callee.
No `dbus-monitor`, no eavesdropping, no bus policy change.

`src/lib.rs` carries a comment on the reply payload handling: JSON arrives "escaped" and
`parse_active_window_info` retries parsing as a JSON string literal (`src/lib.rs:192-204`),
a workaround for a quoting round-trip through the scripting layer.

### 4.3 The three commands asked about

* `getactivewindow` -> `STEP_GETACTIVEWINDOW` (`src/main.rs:120-124`); the library entry
  point uses `STEP_ACTIVE_WINDOW_INFO` (`src/lib.rs:38-53`), which does
  `workspace_activeWindow()` (a wrapper for the `workspace.activeWindow` property,
  `templates.rs` header), then
  `JSON.stringify({id: w.internalId, title: w.caption, class_name: w.resourceClass,
  pid: w.pid, x: w.x, y: w.y, width: w.width, height: w.height})`
  and `output_result(...)`.
* `getwindowclassname` -> the action map entry
  `"getwindowclassname" => "output_result(w.resourceClass);"`
  (`templates.rs`, `WINDOW_ACTIONS`). Same property as §3.3.
* `windowactivate` -> `"windowactivate" => "workspace_setActiveWindow(w);"`, i.e.
  `workspace.activeWindow = window` (`templates.rs` header + `WINDOW_ACTIONS`), which
  lands in `WorkspaceWrapper::setActiveWindow` (`scripting/workspace_wrapper.cpp:231`)
  and therefore in the same `Workspace::setActiveWindow` / `activation.cpp:279` path that
  emits `windowActivated`.
* Window selection by id in every action path: `STEP_ACTION_ON_WINDOW_ID` iterates
  `workspace_windowList()` and matches `w.internalId == "{{{window_id}}}"`
  (`templates.rs`).
* `--shortcut` mode registers a KWin global shortcut bound to the generated `run` function
  instead of executing it (`templates.rs` footer), which is the closest kdotool gets to a
  push hook.

### 4.4 Precedent assessment

Copy: the outbound-`callDBus`-to-callee transport (no name ownership needed by KWin, no
bus policy, works on both stacks, plain method calls).
Avoid: per-invocation script load/run/stop. It is one-off by design, so it cannot deliver
per-activation events; it has a documented race in this area (`CHANGELOG.md` v0.3.0:
"search result randomly lost due to race conditions in DBus handling"), and it depends on
`stop`/`unloadScript` housekeeping (`src/lib.rs:157-163, 183-186`) that a long-lived pusher
must not use, because `stop` is `deleteLater()` (`scripting/scripting.cpp:123-126`).

Second precedent, push-shaped (`github.com/c-massie/FocusNotifier`, `master`):
an **installed** KWin JS script
(`metadata.json`: `"Id": "FocusNotifier"`, `"X-Plasma-API": "javascript"`,
`"KPackageStructure": "KWin/Script"`; code `contents/code/main.js`) whose entire body is:

```js
let windowActivated = workspace.windowActivated ?? workspace.clientActivated;
windowActivated.connect(function(client) {
    var output = `§pid: ${client.pid} §wname: ${client.resourceName}
                  §wclass: ${client.resourceClass} §wcaption: ${client.caption} §end`;
    callDBus("scot.massie.FocusNotifier", "/scot/massie/FocusNotifier",
             "scot.massie.FocusNotifier", "notifyOfFocus", output);
})
```

The receiving side does **not** own that name: a systemd user service
(`helpers/services/scot.massie.FocusNotifier.listener.service`) runs a bash loop over
`dbus-monitor "destination=scot.massie.FocusNotifier,path=...,interface=..."`
(`helpers/bashscripts/FocusNotifierListener.sh`) and writes state to `/tmp/FocusNotifier/*.txt`
for an `activewindow` CLI. Its README documents install into `~/.local/share/kwin/scripts/`
plus enabling through System Settings, and states it "works across Wayland and X11".
Weak points to improve on: eavesdropping via `dbus-monitor` instead of owning the name,
line-oriented payload instead of JSON, and no resync after the listener restarts.

A third tool with the same architecture as kdotool is `github.com/SpinningVinyl/kwst`
("generating JS scripts on the fly, registering them with KWin, running them and receiving
responses") per its README snippet; not source-verified in this pass. `[not verified]`

## 5. Verdict: viable channels for "KWin -> python daemon, per-activation identity push"

Baseline constraint: python 3, asyncio, stdlib first, FOSS only. Python's stdlib has no
D-Bus implementation, so any channel where KWin *pushes* to us costs one new dependency:
`dbus-fast` (pure Python, MIT, asyncio-native, can own a name and export a service).
`pydbus` needs the GLib main loop and fights asyncio. `sd-bus` through `ctypes` avoids a
new package but means reimplementing marshalling - not worth it. Only the pure-pull
channels (C3/C5) can run with zero new deps by spawning `gdbus call` / `qdbus6` via
`asyncio.subprocess`.

### C1. Installed, enabled KWin JS script that `callDBus`-pushes to a daemon-owned name  (RANK 1)

* Mechanism: ship `~/.local/share/kwin/scripts/<id>/metadata.json`
  (`"KPackageStructure": "KWin/Script"`, `"X-Plasma-API": "javascript"`, `"Id": "<id>"`)
  plus `contents/code/main.js`. KWin auto-loads it because `queryScriptsToLoad` scans
  `kwin-wayland/scripts/` and `kwin/scripts/` (`scripting/scripting.cpp:712-715`,
  `:728-731`) gated on `kwinrc` `[Plugins] <id>Enabled` (`scripting.cpp:709, 719-721`).
  The script body: `workspace.windowActivated.connect(function(w){ if(!w) return;
  callDBus("<our.name>", "/<path>", "<iface>", "FocusChanged", JSON.stringify({...})) })`.
  The daemon owns `<our.name>` and exports that method.
* New python deps: `dbus-fast` only.
* Install footprint: 2 script files + one `kwriteconfig6 --file kwinrc --group Plugins
  --key "<id>Enabled" true` write + optional systemd user unit. **No D-Bus config file**
  (session bus, same uid: any client may own a name). Never pick an `org.kde.*` name for
  ourselves - `windowsrunnerinterface.cpp:32` shows a plugin silently failing to register
  `org.kde.KWin` because kwin owns it, and that failure mode is invisible.
* KWin restart: survives automatically. `Scripting::start()` is wired to
  `Workspace::configChanged` and `Workspace::workspaceInitialized`
  (`scripting/scripting.cpp:637-638`), so after a restart (including the `kwin_wrapper`
  relaunch, `helpers/wayland_wrapper/kwin_wrapper.cpp:10-19`) the enabled script is
  reloaded with no external action. To apply an install/enable without restarting kwin:
  write the config key, then call the exported `start()`
  (`org.kde.kwin.Scripting` on `/Scripting`, `scripting.h:346`).
* Daemon restart: pushes fired while the name is absent are dropped **silently** - the
  scripting call is `asyncCall` and without a callback the pending call is discarded
  (`scripting/scripting.cpp:350-354`). A resync is therefore mandatory:
  `unloadScript("<id>")` then either `loadScript(path, "<id>")` + `run` or `start()`.
  `loadScript` alone is not enough because the file is only evaluated in `run()`
  (`scripting.cpp:168-180`) and `start()` re-evaluates it (`scripting.cpp:690-696`).
  A fresh script's top-level code can then push the current active window immediately.
* Script load errors: bad path -> `org.kde.kwin.Scripting.FileError` reply; JS error ->
  `qCWarning(KWIN_SCRIPTING, "%s:%d: error: %s", ...)` and the script is dropped
  (`scripting.cpp:284-290`). Journal spam risk: a retry loop that re-injects a broken
  script logs one warning per attempt; `qCDebug` chatter also appears per load attempt
  ("Could not find script file for ..." `scripting.cpp:737`). Mitigate by validating the
  JS at install time and by backing off on failure instead of polling.
* Other sharp edges: never call `stop` (it is `deleteLater()`, `scripting.cpp:123-126`);
  do not rely on `isScriptLoaded` before `run` (a not-yet-run script is still "loaded");
  `loadScript` returns `-1` on a duplicate name (`scripting.cpp:817-819`); the
  `/Scripting/Script<id>` id is `scripts.size()` (`scripting.cpp:820`) and is reused after
  an unload, so never cache that path; `start()` also *unloads* any installed script whose
  `Enabled` key is false (`scripting.cpp:723-727`), so our own key must stay `true`.
* Headless testability: best of all. The daemon handler is a plain coroutine over a dict;
  test it under `dbus-run-session` with a fake KWin that performs the identical method
  call (`bus.call(MethodCall("<our.name>", "/<path>", "<iface>", "FocusChanged", payload))`).
  The 10-line JS asset is a static string - review, not test. No kwin needed.

### C2. Daemon-injected long-lived script via `/Scripting` (kdotool transport, persistent session)  (RANK 2)

* Mechanism: identical script body, but delivered by
  `loadScript("/run/user/.../linux-voice-access.js", "linux-voice-access-bridge")` + `run` on
  `/Scripting/Script<id>`, with no `stop` and no `unload`.
* New python deps: `dbus-fast` (needs to *call* kwin and own a name; `asyncio.subprocess`
  + `gdbus call` could do the caller half, but not the callee half).
* Install footprint: zero files in `~/.local/share/kwin/`; a temp/`$XDG_RUNTIME_DIR` JS
  file; daemon owns a name.
* Failure modes: nothing survives a kwin restart, so the daemon must watch
  `NameOwnerChanged` for `org.kde.KWin` and re-inject; `/Scripting` can be absent for
  seconds after the name appears; concurrent injectors collide on the plugin name (`-1`);
  if a broken script is injected, kwin logs the warning and the script vanishes while the
  DBus replies still said "ok" (`scripting.cpp:284-290`) - a silent failure loop;
  kdotool's own CHANGELOG records D-Bus result races in this design.
* Headless testability: same as C1 for the python side, plus the injection client is
  unit-testable against a fake `org.kde.KWin` exposing
  `loadScript`/`run`/`unloadScript`. Slightly more moving parts than C1.

### C3. On-demand pull with kdotool (or our own one-shot script) at trigger time  (RANK 3)

* Mechanism: no push at all. When something else tells us "focus may have changed"
  (a shortcut, an `inotify`/uinput event, a fixed-interval tick), run
  `kdotool getactivewindow getwindowclassname` or our own generated one-shot script,
  or `kdotool kwinscript --inline ...` (README "Custom Scripts").
* New python deps: **none** - `asyncio.subprocess` only (kdotool is a separate binary;
  packaging it adds a Rust binary, i.e. a non-python dependency instead).
* Install footprint: nothing in kwin dirs, no name owned.
* Failure modes: needs an external trigger (there is none on the bus), so it is either
  polling (latency or CPU) or coupled to whatever the trigger is; per-call cost is a
  script load/run/unload round trip; `stop` immediately after `run` means nothing can be
  cached kwin-side; kdotool requires `KDE_SESSION_VERSION=6` in the environment
  (`src/lib.rs:68-72`), which systemd user services do not always carry.
* Headless testability: the parsing/mapping layer is trivially testable (kdotool itself
  only unit-tests its JSON parse, `src/lib.rs:207-226`); the kdotool call is mocked as a
  subprocess.
* Keep this as the **control** path (activate/raise/close) and as a self-check fallback:
  `windowactivate` and friends are exactly what our daemon needs to *send*, and building
  them ourselves would duplicate kdotool (§4.3).

### C4. Eavesdropped calls / `dbus-monitor` (FocusNotifier's receiver shape)  (RANK 4)

* Mechanism: script calls a name nobody owns; receiver shells out to `dbus-monitor` with a
  match rule and parses text (c-massie/FocusNotifier `FocusNotifierListener.sh`).
* New python deps: none for the bus part (subprocess + text parsing), still no deps if
  combined with C3.
* Failure modes: privileged eavesdropping is denied to ordinary users on modern
  `dbus-daemon`, so this pattern is fragile by design; an unroutable call produces an
  error reply kwin discards silently (`scripting.cpp:350-354`); text parsing of a
  multi-field payload; loses messages while the listener is down, same as C1 but with no
  clean resync API. Rejected as a primary channel.

### C5. Pure bus polling without kdotool  (RANK 5, and C6 dead)

* `org.kde.KWin /WindowsRunner` `Match("window")` (`windowsrunnerinterface.cpp:31-33`,
  interface `org.kde.KWin.WindowsRunner`) yields a window list (titles, ids, desktops)
  without scripting - but only if the `krunnerintegration` plugin is enabled
  (`plugins/krunner-integration/CMakeLists.txt`, installed for krunner), the payload is
  search-oriented (`RemoteMatches`), and `active` is not among the reported fields, so
  "which one is focused" is not answered. Usable as a cross-check, not as the source.
* `/KWin getWindowInfo(uuid)` requires an id we do not have; the only way to get an id
  interactively is `queryWindowInfo`, which grabs a crosshair pick and errors on cancel
  (`dbusinterface.cpp:157-174`) - unusable in a daemon. `activeOutputName` returns the
  focused *output*, not the window.
* Screen-share/EIS interfaces (`plugins/eis/*`) enumerate screens and capture streams, not
  focus.
* Dead end, listed for completeness: no signal on the whole bus announces focus.

### C7. Non-DBus / effect-based alternatives (rejected here)

* Scripted *effect* instead of script: `org.kde.kwin.Effects.loadEffect` needs the effect
  already installed (§2), gives no per-activation signal that scripting does not already
  give, and its loaded state is not persisted by the DBus call at all
  (`effectloader.cpp:51-71`). No advantage.
* QML (declarativescript) variant of C1 via `loadDeclarativeScript` (`scripting.h:323`)
  with `DBusCall` (`scripting.cpp:653`, `dbuscall.h`): identical transport, plus a
  `failed` signal on the push itself - the only variant where a dead daemon is visible to
  KWin. Worth keeping as a debugging build of the same script. `[design note]`
* Wayland `org.kde.kwin.plasma_window_management` protocol: needs a libwayland client and
  a compositor-side extension; breaks the stdlib-first rule and is untestable headless.

### 5.1 Ranking and the both-stacks answer

1. **C1** installed + enabled script, pushing to a daemon-owned name. Only channel that is
   push-based, survives kwin restart without a watchdog, and costs two files plus one
   kwinrc key.
2. **C2** same script injected over DBus. Choose it only if writing under
   `~/.local/share/kwin/` or touching `kwinrc` is unacceptable; it buys that with a
   required kwin-restart watchdog and one more silent-failure path.
3. **C3** pull on demand / kdotool. Keep for activation control (`windowactivate`) and as
   a manual self-test; never as the focus source.
4. **C4** eavesdrop. Fragile, no resync, rejected.
5. **C5/C6/C7** polling and effect variants: useful cross-checks only; `getWindowInfo`
   polling is a dead end.

"One implementation, both stacks" **is** achievable with C1, and the reason is structural
rather than incidental in KWin 6.5.0:

* One `Workspace` serves both backends, and it unconditionally creates both the bus
  interface (`workspace.cpp:166` `new DBusInterface(this);`, i.e. `org.kde.KWin` exists on
  `kwin_x11` too) and scripting (`workspace.cpp:264` `Scripting::create(this);`, outside
  any `#if KWIN_BUILD_X11` guard).
* The activation signal has a single emitter, `activation.cpp:279`
  `Q_EMIT windowActivated(m_activeWindow);`, forwarded verbatim to the scripting wrapper
  (`scripting/workspace_wrapper.cpp:41`). There is no X11 branch in that path (the only
  X11-specific work nearby is `rootInfo()->setActiveClient(...)`,
  `activation.cpp:273-277`).
* The scripting window type is the unified `KWin::Window` (§3.3), whose identity
  properties live in the shared base (`window.h:127-128, 272, 279, 516`) and are fed by
  per-backend setters (`x11window.cpp:3097` for `WM_CLASS`, `xdgshellwindow.cpp:993` for
  the Wayland app id, `waylandwindow.cpp:167` for shell-less surfaces).
* Script discovery is backend-independent: both `kwin/scripts/` and `kwin-wayland/scripts/`
  are scanned in either session (`scripting/scripting.cpp:712-715`).
* X11-only extras in scripting are additive (`getClient(qulonglong)` under
  `#if KWIN_BUILD_X11`, `workspace_wrapper.h`), so scripts written against `Window`
  properties need no `#ifdef`-equivalent.

The only per-stack work is semantic mapping, not plumbing: `resourceClass` is `WM_CLASS`
instance/class on X11 and the app id on Wayland (`firefox` vs `org.mozilla.firefox`),
`desktopFileName` comes from `_KDE_NET_WM_DESKTOP_FILE` on X11 (`events.cpp:370`) but
defaults to the app id on Wayland (`xdgshellwindow.cpp:997`), and X11 may deliver
mixed-case classes despite the "always lowercase" comment (`window.h:2082-2090`).
Normalise (`lower()`, strip the `org.` prefix where needed) in our own identity table and
keep `internalId` (braced UUID string) as the per-window key.

### 5.2 Concrete shape for the recommended channel (C1)

```js
// ~/.local/share/kwin/scripts/linux-voice-access-bridge/contents/code/main.js
const IFACE = "org.example.linuxvoiceaccess";
let last = workspace.activeWindow;      // resync-on-restart: push the current state now
function payload(kind, w) {
    return JSON.stringify({
        kind: kind, uuid: String(w.internalId), class: w.resourceClass || "",
        name: w.resourceName || "", desktopFile: w.desktopFileName || "",
        caption: w.caption || "", pid: w.pid });
}
function push(kind, w) {
    callDBus(IFACE, "/org/example/linux_voice_access/Kwin", IFACE + ".Kwin", "FocusChanged", payload(kind, w));
}
workspace.windowActivated.connect(function (w) {
    if (w) { last = w; push("focus", w); } else { push("unfocus", last); }
});
if (last) { push("focus", last); }
```

Daemon side: own `org.example.linuxvoiceaccess`, export
`org.example.linuxvoiceaccess.Kwin.FocusChanged(s)`, watch `NameOwnerChanged` on `org.kde.KWin`
(restart => nothing to do if C1 is installed, re-inject if C2), and on daemon start call
`unloadScript("linux-voice-access-bridge")` + `start()` on `org.kde.KWin /Scripting` so the fresh
script re-pushes current state. Install: copy the package, `kwriteconfig6 --file kwinrc
--group Plugins --key "linux-voice-access-bridgeEnabled" true`, then `start()`.

Resync caveat: `unloadScript` schedules `deleteLater()` (`scripting.cpp:789-798`,
`scripting.cpp:123-126`), so an immediate `start()`/`loadScript` can still see the old
script in `scripts` and return `-1` (`scripting.cpp:817-819`). Treat `-1` as "retry next
loop turn", not as an error.



