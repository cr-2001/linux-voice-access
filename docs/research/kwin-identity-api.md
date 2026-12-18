# KWin /KWin DBus identity API — source-verified report

Refs pinned: **KDE/kwin tag v6.5.0** (target: Fedora 43 Plasma 6.5.x), cross-checked against **master**.
Supporting sources: **qttools v6.9.2** (qdbus CLI), **qtbase v6.9.2** (QVariant/qmetatype, xcb platform plugin),
**KDE/kwindowsystem master** (NETWinInfo, the WM_CLASS reader KWin links), **KDE/kde-workspace master** (KWin 4 history),
**KDE/kwin Plasma/5.27** (KWin 5 cross-check). Read-only research; no repo file modified.

> **Headline finding (invalidates the task premise).** `activeWindow()` and `informationFromWindowId(QString)`
> **do not exist** on `org.kde.KWin /KWin` — not in v6.5.0, not in Plasma 5.27, not in KWin 4, and nowhere in the
> 45-commit history of the interface XML (verified: full commit list for `src/org.kde.KWin.xml` and the
> pre-move `org.kde.KWin.xml`; plus `grep -r informationFromWindowId src/` → 0 hits in v6.5.0 and 5.27).
> The real DBus identity surface is **`queryWindowInfo()` (interactive pick)** and
> **`getWindowInfo(s uuid) → a{sv}`** where the string is a **QUuid**, not an `"0x..."`/`"wayland:<n>"` id.
> And no `org.kde.KWin` method returns the *active* window — that has to come from elsewhere (Q2, Q6).

---

## Q1. Interface + signatures

Service `org.kde.KWin`, object `/KWin` — registered unconditionally by the common `Workspace`
ctor, i.e. in **both kwin_x11 and kwin_wayland**:

- `src/workspace.cpp:166` (v6.5.0): `new DBusInterface(this);`
- `src/dbusinterface.cpp:41`: `, m_serviceName(QStringLiteral("org.kde.KWin"))`
- `src/dbusinterface.cpp:46-47`: `dbus.registerObject(QStringLiteral("/KWin"), this); dbus.registerService(m_serviceName);`
- `src/dbusinterface.h:41`: `Q_CLASSINFO("D-Bus Interface", "org.kde.KWin")`

Introspection XML `src/org.kde.KWin.xml` (v6.5.0; **byte-identical on master** — diffed):

| Method | Signature | XML lines |
|---|---|---|
| reconfigure | `()` no-reply | 5-7 |
| killWindow | `()` no-reply | 8-10 |
| setCurrentDesktop | `(i)→b` | 11-14 |
| currentDesktop | `()→i` | 15-17 |
| nextDesktop / previousDesktop | `()` | 18-19 |
| reloadConfig | signal | 20 |
| supportInformation | `()→s` | 21-23 |
| activeOutputName | `()→s` | 24-26 |
| showDebugConsole / replace | `()` | 27-28 |
| **queryWindowInfo** | `()→a{sv}` | 29-32 |
| **getWindowInfo** | `(s in)→a{sv}` | 33-37 |
| showingDesktop | property `b`, read | 39 |
| showDesktop | `(b)` no-reply | 40-42 |
| showingDesktopChanged | signal `(b)` | 43-45 |

The two a{sv} methods carry the Qt type annotation making the generated C++ signature `QVariantMap`:

```xml
29    <method name="queryWindowInfo">
30      <annotation name="org.qtproject.QtDBus.QtTypeName.Out0" value="QVariantMap"/>
31      <arg type="a{sv}" direction="out"/>
33    <method name="getWindowInfo">
34      <annotation name="org.qtproject.QtDBus.QtTypeName.Out0" value="QVariantMap"/>
35      <arg type="s" direction="in"/>
36      <arg type="a{sv}" direction="out"/>
```

Adaptor: there is no checked-in `src/orgkdekwinadaptor.*` — it is **generated at build time**:
`src/CMakeLists.txt:313`: `qt_add_dbus_adaptor(kwin_dbus_SRCS org.kde.KWin.xml dbusinterface.h KWin::DBusInterface)`
(qdbusxml2cpp output `orgkdekwinadaptor.cpp/.h`; the generated slot bodies just forward to the `DBusInterface`
methods below). Implementation: `src/dbusinterface.h:77` `QVariantMap queryWindowInfo();`,
`src/dbusinterface.h:86` `QVariantMap getWindowInfo(const QString &uuid);`.

`getWindowInfo`'s input contract is documented verbatim at `src/dbusinterface.h:79-85`:
"Returns a map with information about the window. … `@param uuid is a QUuid from Window::internalId()`."

Where the assumed names come from: the file-history of `org.kde.KWin.xml` (45 commits, 2006→2025) shows
`queryWindowInfo` added 2018-02-12 (`1d71292e13` "Add a method to dbus interface to query information about a
window") and `getWindowInfo` added 2018-12-08 (`9993c6d674` "Add a dbus method getWindowInfo returning same data as
queryWindowInfo"); no commit ever adds/removes `activeWindow`/`informationFromWindowId`. The KWin 4 interface
(`kde-workspace master:kwin/org.kde.KWin.xml`, lines 5-37) also never had them. They are not KWin DBus API in any
release. (Legacy *C++* `KWin::activeWindow()` existed only in the KDE-3-era `KWin::Info` API in kdecore,
api.kde.org legacy classref — unrelated to DBus.)

## Q2. Active-window string format

There is **no window-id string** in this API. Ids are random UUIDs minted per `Window`:

- `src/window.h:272`: `Q_PROPERTY(QUuid internalId READ internalId CONSTANT)` (getter 899-902, member 1782)
- `src/window.cpp:62` (ctor): `, m_internalId(QUuid::createUuid())`
- Map key: `src/dbusinterface.cpp:144`: `{QStringLiteral("uuid"), c->internalId().toString()}` →
  `QUuid::toString()` format **with braces**: `{xxxxxxxx-xxxx-…}`.

`getWindowInfo` input is parsed by `QUuid::fromString` and compared, no hex/`wayland:` parsing exists:

- `src/dbusinterface.cpp:176-184`:
  ```cpp
  QVariantMap DBusInterface::getWindowInfo(const QString &uuid)
  {
      const auto window = workspace()->findWindow(QUuid::fromString(uuid));
      if (window) { return clientToVariantMap(window); } else { return {}; }
  }
  ```
- `src/workspace.h:112` `Window *findWindow(const QUuid &internalId) const;`
- `src/workspace.cpp:1897-1902`: linear scan comparing `internalId == l->internalId()`.

`grep -riE "windowIdString|to_id_string|window_to_id|\"wayland:\"" src/` → **0 hits** in v6.5.0.
`"0x…"`-style ids and `window_to_id_string` are **not KWin concepts** (the latter is a GNOME/mutter-ism); the X11
window id stays internal (`X11Window`, `Window::frame`), never exported on `/KWin`.

Active window:
- C++ only: `Workspace::activeWindow() → Window *` (`src/workspace.h:152`, inline 775).
- Scripting (JS/QML in-process, **not DBus**): `src/scripting/workspace_wrapper.h:34`
  `Q_PROPERTY(KWin::Window *activeWindow READ activeWindow …)`, `src/scripting/workspace_wrapper.cpp:82-84`.
- `queryWindowInfo` is an **interactive pick**, not an active-window getter
  (`src/dbusinterface.cpp:153-173`: delayed reply + `kwinApp()->startInteractiveWindowSelection(...)`;
  user cancel → error `org.kde.KWin.Error.UserCancel`, unmanaged window → `org.kde.KWin.Error.InvalidWindow`).
- On X11 the only external source of the active window id is the EWMH root property `_NET_ACTIVE_WINDOW`
  (KWin implements EWMH activation; see `src/activation.cpp:60`).

## Q3. The map: `clientToVariantMap` — every key, with types

The builder is a **file-static** function in the DBus layer, `src/dbusinterface.cpp:117-151`
(`QVariantMap clientToVariantMap(const Window *c)`), not `Scripting::windowToVariantMap` — that function does not
exist in v6.5.0 (0 grep hits across `src/`; also absent in Plasma/5.27 scripting files). Keys, in source order;
C++ types resolve as listed (v6.5.0):

| Key | Value expression (dbusinterface.cpp) | DBus type | Backing (window.h unless noted) |
|---|---|---|---|
| resourceClass | :121 `c->resourceClass()` | `s` | QString, inl. 2086-2090 (`// it is always lowercase` — stale, see below) |
| resourceName | :122 `c->resourceName()` | `s` | QString, inl. 2081-2085 (same comment) |
| desktopFile | :123 `c->desktopFileName()` | `s` | QString, getter 1246-1249, Q_PROPERTY 516 |
| role | :124 `c->windowRole()` | `s` | QString (X11 WM_WINDOW_ROLE; empty on Wayland) |
| caption | :125 `c->captionNormal()` | `s` | QString (window title) |
| clientMachine | :126 `c->wmClientMachine(true)` | `s` | QString, window.cpp:165-176 (local X11 → `"localhost"`) |
| localhost | :127 `c->isLocalhost()` | `b` | bool, 814 |
| type | :128 `int(c->windowType())` | `i` | `enum class WindowType` `src/effect/globals.h:307` (Undefined=-2, Unknown=-1, **Normal=0**, Desktop=1, Dock=2, Toolbar=3, Menu=4, Dialog=5, Override=6, TopMenu=7, Utility=8, Splash=9, DropdownMenu=10, PopupMenu=11, Tooltip=12, Notification=13 …) |
| x / y / width / height | :129-132 | `d` | **qreal** (window.h:632-635) |
| desktops | :133 `c->desktopIds()` | `as` | QStringList of desktop-id strings, 783 |
| minimized | :134 `c->isMinimized()` | `b` | bool, 1029 |
| fullscreen | :135 `c->isFullScreen()` | `b` | bool, 1041 |
| keepAbove / keepBelow | :136-137 | `b` | bool, 951 |
| noBorder | :138 | `b` | bool, 1202 |
| skipTaskbar | :139 | `b` | bool, 913 |
| skipPager / skipSwitcher | :140-141 | `b` | bool |
| maximizeHorizontal / maximizeVertical | :142-143 `c->maximizeMode() & MaximizeHorizontal` | **`i`** (bitwise-and → int, prints 0/1, NOT bool) | enum MaximizeMode |
| uuid | :144 `c->internalId().toString()` | `s` | QUuid string **with braces** |
| activities | :145-147, wrapped in `#if KWIN_BUILD_ACTIVITIES` | `as` | QStringList, 793 (absent from the map when built without Activities) |
| layer | :148 `c->layer()` | `i` | `enum Layer` globals.h:160-175 (UnknownLayer=-1, DesktopLayer=0, BelowLayer=1, **NormalLayer=2**, …); default normal window → NormalLayer (window.cpp:536-544, 556-607) |

**Keys the task assumed that do not exist**: `app_id`, `wm_class` (list), `window_class`, `name`, `desktopfile`,
`pid`. There is **no pid in the map** (`Window::pid()` exists, window.h:815, but is not exported here).
`resourceClass`/`resourceName` are the legacy KWin4-era keys and are the only class-ish identity, each a **single
QString** — no `QStringList`, no res_class/res_instance list.

`AbstractClient::appId()` does not exist in v6.5.0 (0 hits in `src/window.h`/`src/window.cpp`). `appId` survives in
only two places, neither on `/KWin` DBus:
- Wayland protocol state: `XdgToplevelInterface::appId()` — `src/wayland/xdgshell.cpp:613-616` (raw `d->appId`), `xdgshell.h:284`.
- KWin's own nested-session extension: `PlasmaWindow::setAppId` — `src/wayland/plasmawindowmanagement.h:113`;
  its fill rule is KWin's own identity precedence, `src/window.cpp:1753-1755`:
  `w->setAppId(m_desktopFileName.isEmpty() ? resourceClass() : m_desktopFileName);`

How `resourceClass`/`resourceName`/`desktopFile` get their values per stack:

**X11 (kwin_x11):**
- `X11Window::getResourceClass()` `src/x11window.cpp:3095-3098`:
  `setResourceClass(QString::fromLatin1(info->windowClassName()), QString::fromLatin1(info->windowClassClass()));`
  — i.e. **resourceName = WM_CLASS instance, resourceClass = WM_CLASS class**, stored via
  `Window::setResourceClass` (`src/window.cpp:178-183`, plain assignment, **no case transformation**).
  `info` is kwindowsystem `NETWinInfo` (`src/x11window.h:383`), which also stores WM_CLASS **raw**:
  kwindowsystem `src/platforms/xcb/netwm.cpp:4506-4514` (`p->class_name = nstrdup(list.at(0)…); p->class_class = nstrdup(list.at(1)…)`; no `toLower` anywhere in netwm.cpp).
  ⇒ The "always lowercase" comments (window.h:2081-2090, identical in 5.27) are a **stale invariant** — KWin 6.5.0
  forwards WM_CLASS verbatim. Qt 6 apps happen to be lowercase: the xcb plugin sets WM_CLASS =
  (RESOURCE_NAME env or argv0 basename, **`QCoreApplication::applicationName()` as-is**) —
  qtbase v6.9.2 `src/plugins/platforms/xcb/qxcbintegration.cpp:524-549`; Konsole's applicationName is
  `konsole`, so both parts read lowercase on X11 for Qt6 Konsole. Non-Qt apps set whatever they like
  (classic Firefox WM_CLASS is `Navigator`/`Firefox`-style) — so the parser must lowercase, see Q6.
- `desktopFile` chain (`src/x11window.cpp:438-451`, re-read on atom change via `src/events.cpp:368-371`):
  `_KDE_NET_WM_DESKTOP_FILE` → fallback `_GTK_APPLICATION_ID` → legacy fallback: first
  `KApplicationTrader` entry whose `StartupWMClass` equals `resourceName()` case-insensitively →
  its `desktopEntryName`; then `setDesktopFileName(rules()->checkDesktopFile(...))`. May stay empty.

**Wayland (kwin_wayland), xdg_toplevel (incl. flatpak):**
- ctor: `XdgToplevelWindow : XdgSurfaceWindow : WaylandWindow` (xdgshellwindow.h:118, 59; waylandwindow.h:14);
  the `WaylandWindow` ctor (`src/waylandwindow.cpp:46`) calls `updateResourceName()` (:162-168) which sets
  **resourceName = resourceClass = basename of the client's executable path** (from `wl_client` credentials).
- then every app_id change (`src/xdgshellwindow.cpp:990-998`, connected at :452):
  ```cpp
  const QString applicationId = m_shellSurface->appId();
  setResourceClass(resourceName(), applicationId);
  ...
  setDesktopFileName(applicationId);
  ```
  ⇒ **resourceClass = app_id verbatim** (e.g. `org.mozilla.firefox` for flatpak Firefox — no case folding, no
  flatpak-prefix stripping anywhere in the chain), **desktopFile = app_id**, **resourceName = executable basename**
  (e.g. `konsole`, `firefox`). XWayland-ext surfaces behave the same (`src/xxpipv1window.cpp:117`).
- `Window::setDesktopFileName` (`src/window.cpp:2977-2986`) only runs window-rule override + emit; no normalization.

**Master deltas (not in v6.5.0):** `clientToVariantMap` gained 3 keys — `decorationPolicy` (i),
`excludeFromCapture` (b), `hasTransientParent` (b) (master `src/dbusinterface.cpp:138,149,150`). The XML and
method signatures are unchanged. Parse spec must ignore unknown keys.

## Q4. How `informationFromWindowId`… i.e. `getWindowInfo` converts

There is no separate scripting path, no `*Info::toVariant*`, no KWin4 `WorkspaceClientInfo` compat builder.
Exact chain (v6.5.0):

```
qdbus / DBus client
  → build-time generated adaptor orgkdekwinadaptor.cpp (qt_add_dbus_adaptor, src/CMakeLists.txt:313)
    qt_metacall dispatch by method name
  → KWin::DBusInterface::getWindowInfo(const QString&)   src/dbusinterface.cpp:176
      → Workspace::findWindow(QUuid::fromString(uuid))  src/workspace.cpp:1897   (Window* by internalId compare)
      → clientToVariantMap(const Window*)               src/dbusinterface.cpp:117-151   ← the ONLY builder
  → QVariantMap returned through the adaptor as a{sv}
```

`queryWindowInfo` (dbusinterface.cpp:153-173) ends in the same `clientToVariantMap(t)` (line 167). So the key set
received over DBus is **exactly the Q3 table** (26 keys on Fedora builds; minus `activities` without Activities;
master adds the 3 keys noted above). `Scripting::windowToVariantMap` (an old KWin≤5.x JS-compat function) never
fed the DBus path: commit `9993c6d674` (2018-12-08) introduced `getWindowInfo` "returning same data as
queryWindowInfo", both backed by the dbusinterface-local builder from day one.

## Q5. qdbus print format (qttools v6.9.2 `src/qdbus/qdbus/qdbus.cpp`)

Note Qt6 relocated the tool from `tools/qdbus` to **`src/qdbus/qdbus/qdbus.cpp`**.

Printer `printArg` (lines 48-84), reply loop 373-376, `--literal` flag 27/49-52/436:
- **Reply a{sv}**: arrives as `QVariant(QVariantMap)` (branch 60-68) or, if undecoded, `QDBusArgument` with
  `currentSignature()=="a{sv}"` → `qdbus_cast<QVariantMap>` (73-80). Map rendering: for each entry
  `printf("%s: ", key)` then recurse into the value (67). **Iteration is `QMap` order = ascending UTF-16
  code-point key order** (case-sensitive: `resourceClass` sorts *before* `resourceName`). No indentation,
  no nesting depth, no braces anywhere.
- **QStringList** (`as`, e.g. `desktops`, `activities`): header line `desktops:` (the `"%s: "` print plus the
  element-less recursion produces `"desktops:"` with the value branch printing nothing before the element lines
  only if the list is empty; non-empty = header line **then one element per line**, no brackets, no commas,
  no indent (55-58)).
- **Empty QString**: final branch `printf("%s\n", v.toString())` (81-82) → line is `key: ` + empty →
  **`key: ` with a trailing space and nothing after**.
- **Empty QStringList**: **zero lines** after the header — indistinguishable from "header then next key".
- **bool**: `QVariant(bool).toString()` → **"true"/"false"** (qtbase v6.9.2 `src/corelib/kernel/qmetatype.cpp:1187-1188`
  `result = source ? QStringLiteral("true") : QStringLiteral("false");`).
- **int** `type`/`layer`/`maximize*`: plain decimal; **qreal** `x/y/width/height`: shortest `"g"` form
  (e.g. `100`, `0`). Empty QVariantMap → **no output at all**, exit status 0
  (`getWindowInfo` with a bad uuid returns `{}` → prints nothing).
- `--literal`: single line per top-level reply arg via `QDBusUtil::argumentToString` (51) — Qt debug format,
  not line-oriented.

Realistic rendered reply for `qdbus org.kde.KWin /KWin getWindowInfo "{b5f1c0d4-...}"` — **(a) X11 Konsole**
(6.5.0 key set; values marked with † are machine-dependent, see Q7; `activities: ` here shows the single
empty-string element meaning "all activities" — EWMH convention):

```
activities: 
caption: user@fedora: ~
clientMachine: localhost
desktopFile: org.kde.konsole.desktop†
desktops:
{2f6a93a0-1a2b-4c3d-9e8f-7a6b5c4d3e2f}
fullscreen: false
height: 600
keepAbove: false
keepBelow: false
layer: 2
localhost: true
maximizeHorizontal: 0
maximizeVertical: 0
minimized: false
noBorder: false
resourceClass: konsole†
resourceName: konsole
role: 
skipPager: false
skipSwitcher: false
skipTaskbar: false
type: 0
uuid: {b5f1c0d4-77aa-42de-9c11-0f3e5d6a7b8c}
width: 800
x: 100
y: 100
```

**(b) Wayland Firefox flatpak** (app_id `org.mozilla.firefox`; `clientMachine`/`localhost` render as
unset/false because no code path marks a wayland Window's `ClientMachine` local — flag in Q7):

```
activities: 
caption: Tracker — Mozilla Firefox
clientMachine: 
desktopFile: org.mozilla.firefox
desktops:
{2f6a93a0-1a2b-4c3d-9e8f-7a6b5c4d3e2f}
fullscreen: false
height: 900
keepAbove: false
keepBelow: false
layer: 2
localhost: false
maximizeHorizontal: 1
maximizeVertical: 1
minimized: false
noBorder: false
resourceClass: org.mozilla.firefox
resourceName: firefox
role: 
skipPager: false
skipSwitcher: false
skipTaskbar: false
type: 0
uuid: {a01d77c3-2b4e-4f56-8d22-3c6b9e0a1f55}
width: 1600
x: 0
y: 0
```

**Parsing hazards (confirmed from printer code):** multi-word values are **unquoted and raw**
(`caption: user@fedora: ~`) — fine for "first `: ` splits, rest is value", but a caption containing a newline
breaks line-based parsing entirely; `role: `/`clientMachine: ` carry a **trailing space**; empty lists
(`activities`, `desktops`) emit nothing after the header; `maximize*` are ints (`0`/`1`) not `true`/`false`;
key set grows on master (ignore unknown keys).

## Q6. Parse spec (line-based) + identity precedence

```
# reply = stdout of: qdbus org.kde.KWin /KWin getWindowInfo "<uuid>"
KEYS = {activities caption clientMachine desktopFile desktops fullscreen height
        keepAbove keepBelow layer localhost maximizeHorizontal maximizeVertical
        minimized noBorder resourceClass resourceName role skipPager skipSwitcher
        skipTaskbar type uuid width x y}                 # v6.5.0 set; ignore unknown keys
LISTS = {activities, desktops}                           # the only multi-line values

parse(lines):
    map = {}; key = None
    for line in lines:
        m = match ^(keyname):(.*)$  where keyname in KEYS   # longest-prefix, anchored
        if m and (key == None or key not in LISTS or is_start):
            key, rest = m.key, strip_one_leading_space(m.rest)   # "key: v" -> "v"
            map[key] = [] if key in LISTS else rest
        elif key in LISTS:  map[key].append(line)               # continuation = list element
    # empty list == header line with no following continuation (zero elements)

identity(window):                       # KWin's own rule, window.cpp:1753-1755 + Q3 values
    id = window.desktopFile or window.resourceClass            # desktopFile wins
    id = lower(id).remove_suffix(".desktop")
    id = id.split(":")[-1] if id starts with "_gtk:"           # _GTK_APPLICATION_ID form
    short = LAST reverse-DNS component of id                   # org.kde.konsole -> konsole
    return table[lower(window.resourceClass)] or table[lower(window.resourceName)] or table[id] or table[short]
```

Outcomes against lower-cased WM_CLASS-keyed tables (`konsole`, `firefox`):

| Scenario | desktopFile | resourceClass | resourceName | Resolved |
|---|---|---|---|---|
| X11 Konsole (Qt6) | `org.kde.konsole(.desktop)`† | `konsole`† | `konsole` | **konsole** (class hit, lower-cased) |
| Wayland Konsole flatpak | `org.kde.konsole` | `org.kde.konsole` | `konsole` | **konsole** (flatpak short-name hit; fallback resourceName `konsole`) |
| X11 Firefox | `firefox` or empty† | `Firefox`/`Navigator`-pair† | `Navigator`† | **firefox** only via `lower(resourceClass)`; resourceName alone would MISS |
| Wayland Firefox flatpak | `org.mozilla.firefox` | `org.mozilla.firefox` | `firefox` | **firefox** (short-name hit; fallback resourceName `firefox`) |

Two consequences for the tables: lowercase before lookup (KWin does not do it), and index them by
**last reverse-DNS component** too, because Wayland gives `org.kde.konsole`/`org.mozilla.firefox`.

**How to get the ACTIVE window at all (the API has no such call):**
- X11 stack: don't go through KWin — read `_NET_ACTIVE_WINDOW` on the root window, then WM_CLASS /
  `_KDE_NET_WM_DESKTOP_FILE` on it (same raw values KWin would report, Q3).
- Wayland stack: a KWin scripted effect is the only in-KWin source
  (`workspace.activeWindow`, `src/scripting/workspace_wrapper.h:34`; `Window` Q_PROPERTIES expose
  `resourceClass`, `desktopFileName`, `internalId` — window.h:128, 516, 272); it must push identity to linux-voice-access's
  own DBus service. `queryWindowInfo`'s uuid is only useful post-hoc with `getWindowInfo`.
- Prefer direct DBus calls (pydbus/C++) over qdbus text scraping; the parse spec above is the fallback contract.

## Q7. Residual risk — only runtime-settleable items

1. Actual WM_CLASS strings of the target apps on Fedora 43 (Qt passes applicationName verbatim; GTK/XUL apps set their own): `xprop WM_CLASS` on an X11 Konsole and X11 Firefox.
2. Whether X11 Konsole/Firefox set `_KDE_NET_WM_DESKTOP_FILE`/`_GTK_APPLICATION_ID` or fall through to StartupWMClass (x11window.cpp:438-451) — `xprop` both atoms + one `getWindowInfo` reply.
3. `clientMachine`/`localhost` values for Wayland windows (no setter found in the xdg path) and `resourceName` when the client's executable path is unreadable (then `""`): one live `getWindowInfo` on a Wayland window (uuid via `queryWindowInfo` picker).
4. Whether the JS/QML scripting bridge surfaces `QUuid internalId` (window.h:272) as a string in KWin 6.5 scripting (needed for the scripted-effect push design): load a test script that logs `workspace.activeWindow.internalId`.
5. That Fedora 43's kwin 6.5.x build enables `KWIN_BUILD_ACTIVITIES` (key `activities` present/absent): one `getWindowInfo` reply or `rpm -q kwin-wayland && qdbus ... introspect`.

Nothing else is left open: interface, key set, formats, printer behavior, and precedence chain are fully settled
from source (v6.5.0; master deltas listed in Q3/Q4).
