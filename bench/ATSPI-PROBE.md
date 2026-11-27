# AT-SPI probe runbook (VS-6)

Goal: measure, app by app, whether the AT-SPI tree on THIS host is good enough for
`click <name>` (VS-24) and a numbers overlay (VS-8.2). One host sitting, ~30 min.
Everything runs with **system python3**, not the voicectl venv. Evidence lands in
`bench/results/atspi.md` + the JSON artifact; the ruling is a backlog decision.
`bench/probe_atspi.py` is READ-ONLY except for the explicit `--fire` menu test.

**v3 (2026-11-27): three research passes over upstream source are folded in.**
Enablement is now source-settled end to end; what remains for the host is
*coverage quality* and ONE documented expectation check (§3). Citations at bottom.

## What upstream source settles (do NOT spend host time here)

| Question | Answer (settled) | Source |
|---|---|---|
| Does a client APPEARING wake apps? | **No** — walkers are invisible to the gate. | see next row for what DOES |
| What wakes what on Fedora 43? | at-spi2-core **2.62**: `org.a11y.Status.IsEnabled` goes **true the moment any client REGISTERS EVENTS** (NEWS 2.61.0). Qt6 enable = `ALWAYS_ON \|\| screenReader \|\| IsEnabled`, watched via `PropertiesChanged` → **an event-listening client flips every Qt app's bridge on, at runtime, no restart**. | at-spi2-core NEWS 2.61.0, `bus/at-spi-bus-launcher.c`; qtbase v6.9.0 `src/gui/accessible/linux/dbusconnection.cpp` `checkEnabledState()` |
| `QT_ACCESSIBILITY=1` | **no-op on Qt 6** (zero hits in qtbase v6.9.0 greps; the Qt-docs claim is stale). Qt6 honors only `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` (force-on) and `AT_SPI_BUS_ADDRESS`. **But Chromium reads it** as one of its registration env-gates — so it is a Chromium/atk knob, not a Qt knob. | qtbase `v6.9.0` grep (dbusconnection.cpp, atspiadaptor.cpp, qguiapplication.cpp); Chromium `atk_util_auralinux.cc` |
| Browsers | Gated on `IsEnabled` **at launch** (registration) — flip it BEFORE starting them or restart; then Chromium needs tree-build wake (§4). Firefox additionally hard-blocks if pref `accessibility.force_disabled=1`. No restart needed for Firefox once IsEnabled flips at runtime. | mozilla-central `accessible/atk/Platform.cpp`; Chromium `atk_util_auralinux.cc` |
| Chromium auto-detect | Unknown clients get nothing proactive (tree-build detect = `/proc` scan for a process named exactly `orca`); any `GetRelationSet`/`GetAttributes` call wakes the tree ~0.5 s (our probe walk does this); `--force-renderer-accessibility` = guaranteed lane. | `browser_accessibility_state_impl_auralinux.cc` (`DiscoverOrca`), `ax_platform_node_auralinux.cc:2254`; trycua/cua#2915 #4768 |
| ScreenReaderEnabled property | **Gone in at-spi2-core 2.62** — launcher exposes `IsEnabled` only (stale README contradicts; the source is authoritative). Never write it. | at-spi2-core `bus/at-spi-bus-launcher.c` property handlers; cua#2915 |
| Who starts the bus | D-Bus activation (`org.a11y.Bus.service`) + Fedora also ships user unit `at-spi-dbus-bus.service`. Empty `ps` on idle KDE = normal. Launcher hard-errors without gsettings-desktop-schemas (present on F43 KDE by GTK deps). | at-spi2-core; Fedora spec lines 130-131 |
| System Settings ▸ Accessibility | No app-side gate anywhere in Plasma — that KCM only manages the Orca process (`kded/screenreader` → `systemctl --user … orca.service`). | plasma-desktop `kcms/access/kcmaccess.cpp`, `kded/screenreader/screenreader.cpp` |
| KDE widget apps (Dolphin/Konsole/Kate) | Menu bars/toolbar buttons automatic via the Qt bridge; no KDE env defaults in startplasma (grepped). | qtbase bridge; plasma-workspace greps |
| Konsole terminal text | Exposes AT-SPI **Text** (text, charCount, cursor, selection) + emits text/cursor events — VS-7 paste-gate and VS-20 read-back have a real door in Konsole. | konsole master `src/widgets/TerminalDisplayAccessible.cpp`, `TerminalDisplay.cpp` factory+events |
| plasmashell / taskbar | Task buttons ARE accessible in Plasma 6.5 by source: `Accessible.name=model.display`, role Button, `onPressAction`→click (icontasks = taskmanager code). Rest of panel: names only where bound, largely thin. VS-25 spine: YES. | plasma-desktop `Plasma/6.5 applets/taskmanager/package/contents/ui/Task.qml:149-185` |
| X11 vs Wayland | Tree path is compositor-independent session-bus D-Bus. Historic XWayland-invisibility bug fixed in KWin **6.2.0** (`ce8927c938`) — on this X11 host moot, on future Wayland (6.5) covered. Layer-shell surfaces are invisible to AT-SPI — matters only if VS-8.2's overlay is built as a layer-shell panel on Wayland. | kwin!6492; quickshell#1006 |
| GTK3/GTK4 | Zero config, always exposed; GTK4 keeps `Action."click"`. Control app = sanity check only. | gtk `gtk/a11y/gtkaccessibility.c`, `gtkatspiwidget.c` |

**Design rulings already forced (independent of the remaining measurements):**
1. The VS-24 daemon registers **at least one event listener at startup** (e.g.
   `object:state-changed:focused`) — on at-spi2 ≥2.61 that self-enables every
   Qt/GTK app's bridge via `IsEnabled`, replaces the whole env-var wrapper
   folklore, and the same listener feeds the VS-7 focused-field check.
   (Older at-spi2 fallback if ever needed: write `IsEnabled` true directly.)
2. Browsers must start AFTER that enablement exists (registration gate at
   launch) — a daemon-start ordering contract, not per-app config.
3. Drop the earlier `QT_ACCESSIBILITY=1` wrapper idea for Qt targets: Qt 6
   doesn't read it. Chromium rows fall under §4's wake rules instead.

## §0 — install + package state

```bash
dnf install python3-pyatspi python3-gobject            # probe backends
dnf install accerciser                                  # optional eyeball
rpm -q at-spi2-core at-spi2-atk qt6-qtbase firefox      # what's actually here
rpm -q --changelog qt6-qtbase | grep -i -A2 ALWAYS_ON   # env-var regression check
flatpak list --app 2>/dev/null | grep -i firefox        # Flatpak variant would need --talk-name=org.a11y.Bus
```

## §1 — session state (runtime facts docs can't give)

```bash
busctl --user call org.a11y.Bus /org/a11y/bus org.a11y.Bus GetAddress   # forces activation
busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled
busctl --user call org.a11y.atspi.Registry /org/a11y/atspi/registry \
  org.a11y.atspi.Registry GetRegisteredEvents                           # who registered what
python3 bench/probe_atspi.py --list-apps   # whole bus incl. plasmashell + toolkit versions
```

Record all four outputs; confirm Firefox `about:config` →
`accessibility.force_disabled` is NOT 1.

## §2 — the matrix (coverage is the measurement)

Open the probe targets: Dolphin, Konsole, Kate (long-ish text), Firefox (one heavy
page), Chromium/Chrome if installed, one Electron app, a GTK app as control.

```bash
python3 bench/probe_atspi.py --json bench/results/atspi-$(date +%F).json | tee bench/results/atspi-$(date +%F).txt
```

Record: per-app rows + every WARNING. The numbers that decide the lane:
named% (names vs numbers first), rect-ok% (overlay go/no-go), Text counts.
Note: the walk itself is a pure poller — if Qt rows look thin here, §3 explains
and re-runs after the trigger.

## §3 — the self-enablement chain (documented expectation, confirm it)

Docs predict: a WALK-only client changes nothing; the moment a client REGISTERS
EVENTS, `IsEnabled` flips true and every Qt app connects its bridge — no
restart, no env vars. Confirm the chain on konsole (launched plain):

```bash
python3 bench/probe_atspi.py --app konsole                 # (1) walk-only: expect thin/absent bridge
python3 -c "import pyatspi; pyatspi.Registry.registerEventListener(lambda e: None, 'object:state-changed:focused'); pyatspi.Registry.mainloop.run()" &
sleep 1; python3 bench/probe_atspi.py --app konsole        # (2) listener up: expect populated (the prediction)
busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled   # (3) expect true
kill %1                                                    # optional (4): re-probe — does it thin out again?
```

Record all four. This is the daemon's startup contract tested end to end.
(`Registry.mainloop.run()` idiom [INFERENCE] — if it errors, any blocking
`GLib.MainLoop().run()` after the registration works the same.)

## §4 — Chromium/Electron wake sequence

Registration needs IsEnabled/env **at launch**, so confirm §3(3)=true, then
(relaunch the browser if it predates the flip):

1. `--app chromium` run A — expect a bare frame (~2 nodes).
2. Run it **again** — run A's `GetRelationSet`/`GetAttributes` calls are the wake
   poke. Record run-A vs run-B node counts (cua measured 2 → 183).
3. Still no page content → `chromium --force-renderer-accessibility` → re-run →
   record. That's the guaranteed-lane cost for VS-24 acceptance.
4. Electron app: same walk twice; no flag → document its row as-is.

## §5 — fire test (VS-6 AC#1: doAction without keystrokes)

```bash
python3 bench/probe_atspi.py --fire dolphin "Help"     # opens the menu, prints the action
python3 bench/probe_atspi.py --fire dolphin "Delete"   # must REFUSE with blocklist message
```

Dismiss with Escape. Record: the doAction line, the menu opened with zero
keystrokes, and the refusal. That closes AC#1.

## §6 — optional eyeballs (settled rows, sanity only)

Accerciser: Dolphin menu tree visible? plasmashell row: do task buttons have
names (source says yes — confirm rects too, VS-25 uses them)?

## What feeds the decision

| Observation in | Decides |
|---|---|
| §1 GetRegisteredEvents + IsEnabled | coexistence picture (Orca etc.) + daemon startup contract baseline |
| §2 named% | build order: `click <name>` first (high %) vs numbers overlay first (low %) |
| §2 rect-ok% | VS-8.2 go/no-go (overlay labels need rects) |
| §3 (1)→(2) jump | event-listener startup contract CONFIRMED = VS-24 works on already-open Qt apps |
| §4 run-A→run-B jump | Chromium rows in VS-24 acceptance: wake-poke vs flag-required per app |
| §5 doAction fired | VS-6 AC#1 closes; menu lane green-lights VS-24 scope 1 |
| §2 plasmashell row | VS-25 route confirmed (task spine named+rected?) or dead |

Write `bench/results/atspi.md` (paste tables + findings), then
`backlog decision create "AT-SPI coverage ruling (VS-6)" -s proposed` and fill the
Context/Decision/Consequences body. Close VS-6 with the evidence in notes.

## Sources (research passes 2026-11-27)

qt/qtbase `v6.9.0: src/gui/accessible/linux/dbusconnection.cpp` (`checkEnabledState`),
`atspiadaptor.cpp`; `v5.15.14` lineage. GNOME/at-spi2-core `main`: NEWS 2.61.0,
`bus/at-spi-bus-launcher.c`, `bus/org.a11y.Bus.service.in`, `registryd/registry.c`
(GetRegisteredEvents), `xml/Application.xml`. Fedora rpms/at-spi2-core spec
(2.62.2, unit/service lines). Mozilla-central tip `e740fe6f9be3`
`accessible/atk/Platform.cpp`; bugs 1401980, 1756369. Chromium `main`:
`atk_util_auralinux.cc`, `browser_accessibility_state_impl_auralinux.cc`,
`ax_platform_node_auralinux.cc:2254-2281`; developer.chrome.com Windows-UIA post.
Electron `shell/browser/api/electron_api_app.cc`; Joplin `ElectronAppWrapper.ts:921`.
gtk `gtk-3-24/gtk/a11y/gtkaccessibility.c`, `gtk-4-16/gtk/a11y/gtkatspiwidget.c`.
plasma-desktop `Plasma/6.5 applets/taskmanager/.../Task.qml:149-185`,
`applets/icontasks/metadata.json`, `kcms/access/kcmaccess.cpp`,
`kded/screenreader/screenreader.cpp`; kwin `ce8927c938` (bug 493054, fixed 6.2.0),
bug 472643; KDE bugs 519217/519333/519471. konsole master
`src/widgets/TerminalDisplayAccessible.cpp`. freedesktop.org/wiki/Accessibility/AT-SPI2.
trycua/cua#2915, #4768. Flatpak sandbox-permissions docs (talk-name org.a11y.Bus).
