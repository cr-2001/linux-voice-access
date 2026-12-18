# AT-SPI probe runbook (VS-6)

Goal: measure, app by app, whether the AT-SPI tree on THIS host is good enough for
`click <name>` (VS-24) and a numbers overlay (VS-8.2). One host sitting, ~30 min.
Everything runs with **system python3**, not the linux-voice-access venv. Evidence lands in
`tests/bench/results/atspi.md` + the JSON artifact; the ruling is a backlog decision.
`tests/bench/probe_atspi.py` is READ-ONLY except for the explicit `--fire` menu test.

**Repo location:** this repo is a folder shared between the dev container and the
host — container `/project/linux-voice-access` **is** the host repo checkout.
Agent edits appear on the host immediately; no pull/sync step is ever needed.

**v3 (2026-11-27): three research passes over upstream source are folded in.**
**v3.1 (2026-11-27): host-fact correction** — measured on the box:
at-spi2-core **2.58.9** (the 2.61.0 event-registration auto-flip of IsEnabled is
NOT here — IsEnabled stays false on KDE unless something writes it),
qt6-qtbase **6.10.3** (changelog: no ALWAYS_ON entry), Firefox = **Flatpak**
`org.mozilla.firefox` 159.0.1 (sandbox permission now in scope). Consequences:
the enablement contract is an explicit `set-property` write, and §3 tests
whether Qt 6.10 picks that flip up LIVE (open apps, no restart).

## What upstream source settles (do NOT spend host time here)

| Question | Answer (settled) | Source |
|---|---|---|
| Does a client APPEARING wake apps? | **No** — walkers are invisible to the gate. | see next row for what DOES |
| What wakes what? | `IsEnabled` is THE gate; Qt6 enable = `ALWAYS_ON \|\| screenReader \|\| IsEnabled`, watched via `PropertiesChanged`. **Version split (this host = 2.58.9): on ≥2.61 any client that registers EVENTS flips it true; on ≤2.58 (our box) it is a plain writable property and KDE writes nothing — we write it ourselves.** | at-spi2-core NEWS 2.61.0 vs `bus/at-spi-bus-launcher.c` 2.58; qtbase v6.9.0 `src/gui/accessible/linux/dbusconnection.cpp` `checkEnabledState()` |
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
1. The VS-24 daemon WRITES `org.a11y.Status IsEnabled=true` at startup
   (explicit, idempotent — required on this box's at-spi2 2.58.9; when the
   system later moves to ≥2.61 an event listener would suffice, and a listener
   is wanted anyway for VS-7's focused-field signal — do both, the write is
   one D-Bus call).
2. Browsers must start AFTER that enablement exists (registration gate at
   launch) — a daemon-start ordering contract, not per-app config.
3. Drop the earlier `QT_ACCESSIBILITY=1` wrapper idea for Qt targets: Qt 6
   doesn't read it. Chromium rows fall under §4's wake rules instead.

## §0 — package state (MEASURED 2026-11-27: at-spi2-core/at-spi2-atk 2.58.9, qt6-qtbase 6.10.3, no firefox RPM, Firefox = Flatpak org.mozilla.firefox 159.0.1)

```bash
dnf install python3-pyatspi python3-gobject            # probe backends (already present on host)
dnf install accerciser                                  # optional eyeball
flatpak info org.mozilla.firefox | grep -i talk-name    # expect org.a11y.Bus grant; if absent:
#   flatpak override --user --talk-name=org.a11y.Bus org.mozilla.firefox   # then restart Firefox
```

## §1 — session state (runtime facts docs can't give)

```bash
busctl --user call org.a11y.Bus /org/a11y/bus org.a11y.Bus GetAddress   # forces activation
busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled
busctl --user call org.a11y.atspi.Registry /org/a11y/atspi/registry \
  org.a11y.atspi.Registry GetRegisteredEvents                           # who registered what
python3 tests/bench/probe_atspi.py --list-apps   # whole bus incl. plasmashell + toolkit versions
```

Record all four outputs; confirm Firefox `about:config` →
`accessibility.force_disabled` is NOT 1.

## §2 — the matrix (coverage is the measurement)

Enable FIRST (on 2.58 nothing flips it for us), and open everything AFTER the
flip so browsers pass their registration gate at launch: Dolphin, Konsole,
Kate (long-ish text), Firefox (one heavy page; check `accessibility.force_disabled`
≠ 1 in about:config), Chromium/Chrome if installed, one Electron app, a GTK app
as control.

```bash
busctl --user set-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled b true
python3 tests/bench/probe_atspi.py --json tests/bench/results/atspi-$(date +%F).json | tee tests/bench/results/atspi-$(date +%F).txt
```

NOTE 2026-11-30: `probe_atspi.py` now writes IsEnabled itself at startup (same busctl call, one
stderr line on failure), so §2's busctl line is redundant and §3's step (1) is no longer pre-flip.

Record: per-app rows + every WARNING. The numbers that decide the lane:
named% (names vs numbers first), rect-ok% (overlay go/no-go), Text counts.
Firefox row ZERO despite the flip → sandbox: §0's flatpak override, restart it,
re-run `--app firefox`.

## §3 — the live-pickup test (the daemon contract, on at-spi2 2.58.9)

Qt's enable expression reads IsEnabled and Qt subscribes to PropertiesChanged —
but does a 6.10.3 app opened BEFORE the flip connect live, or only at its next
launch? That decides whether VS-24 works on already-open apps. Sequence
(start Konsole BEFORE the §2 flip):

```bash
python3 tests/bench/probe_atspi.py --app konsole        # (1) pre-flip: expect thin/absent
# ... §2 flip happens ...
python3 tests/bench/probe_atspi.py --app konsole        # (2) same window, post-flip: populated?
```

(2) populated → live pickup CONFIRMED (open apps work, no restart).
(2) still thin → quit+relaunch konsole, `--app konsole` again → populated now?
That distinguishes "startup-check only" (bad for UX, fixable via wrapper only)
from a flaky flip. Record (1), (2), and the relaunch row if needed.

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
python3 tests/bench/probe_atspi.py --fire dolphin "Help"     # opens the menu, prints the action
python3 tests/bench/probe_atspi.py --fire dolphin "Delete"   # must REFUSE with blocklist message
```

Dismiss with Escape. Record: the doAction line, the menu opened with zero
keystrokes, and the refusal. That closes AC#1.

## §6 — optional eyeballs (settled rows, sanity only)

Accerciser: Dolphin menu tree visible? plasmashell row: do task buttons have
names (source says yes — confirm rects too, VS-25 uses them)?

**Which window is meant (VS-24).** One program is one application node **per
window** on the bus — the host run measured three konsole rows and six dolphin
rows — so `interactive()` walks only the node whose own state set or whose
frame's state set carries `active`/`focused`. That is what stops `click ok`
from firing a button in a background window. Where a toolkit exposes neither
state, every same-named window is walked and a name found in two of them is
reported as an ambiguity instead of being picked. `--dump-nodes` records
`"frame": "window title|active,showing,visible"` per element line, so a host
dump settles per toolkit how much of the preference is real; replay with
`tests/bench/bench_atspi_resolve.py`.

**Dump line schema** (`--dump-nodes`; the daemon's debug captures reuse the
same line objects — `dump_line` in `src/linux_voice_access/atspi.py`). One JSON object
per interactive node, keys:

| key | meaning |
|---|---|
| `app` | bus application name of the walked app node |
| `frame` | `"window title\|active,showing,visible"` — the window the line belongs to, with its states |
| `name` | element name, whitespace-stripped |
| `role` | AT-SPI role name |
| `actions` | Action-interface names (empty strings dropped) |
| `states` | the element's own ranked states |
| `path` | role breadcrumb, last 3 segments (`frame:Title/panel/push button`) |
| `rect` | `[x, y, w, h]` absolute, or `null` — see below |

**The `rect` convention (added 2026-11-29 for VS-66):** absolute component
extents in desktop/screen coordinates. `null` when no rect could be read —
no Component interface, the read raised, or the toolkit answered (0,0,0,0).
The key is present on EVERY line; `null` is the single "no rect" spelling,
so a consumer never has to distinguish absent from unreadable. The probe
counts the nulls per app (`dumped: N interactive nodes (M rect=null)`) and
in the final footer — an accessor drift shows up as an all-null run, not as
silence (the same lesson `bench/ATSPI-STATES.md` records for states).

## §7 — off-view fractions and rect cost (VS-66)

`bench/measure_offview.py` answers the culling question the rect rows exist
for: per app and per frame, WHAT FRACTION of the interactive pool lies fully
outside the window's own box — `outside` (fully beyond an edge, the cull
candidate) vs `partial` (crosses an edge, kept under any rule) vs `inside`,
with `rect_null` and `unjudged_frame` kept and counted, never dropped. The
frame boxes are read LIVE (the dump records node rects only) through the
probe's own backend machinery; if not one node can be judged the tool exits
1 with an error instead of printing ratios of zeros. It also times every
live rect read and prints the dump's line count, so a human prices
walk-ms/node against the §2 matrix rows. `--out` writes one auditable
classification line per input line into bench/results/.

```bash
# dump first (rects need the 2026-11-29 probe), then measure, per app:
python3 tests/bench/probe_atspi.py --app konsole --dump-nodes /tmp/ov-konsole.jsonl \
  && python3 tests/bench/atspi_dump.py /tmp/ov-konsole.jsonl
# measure_offview.py was retired by VS-98; the per-app off-view findings are
# pinned in tests/bench/results/offview-2026-11-29.md + tests/test_atspi.py.
# firefox / transmission: same one-liner with the app name swapped.
```

## What feeds the decision

| Observation in | Decides |
|---|---|
| §1 GetRegisteredEvents + IsEnabled | coexistence picture (Orca etc.) + daemon startup contract baseline |
| §2 named% | build order: `click <name>` first (high %) vs numbers overlay first (low %) |
| §2 rect-ok% | VS-8.2 go/no-go (overlay labels need rects) |
| §3 (1)→(2) jump | live-pickup of the IsEnabled flip = VS-24 works on already-open Qt apps |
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
