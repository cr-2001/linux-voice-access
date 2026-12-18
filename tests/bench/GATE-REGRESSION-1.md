# GATE-REGRESSION-1 — why Dolphin/Transmission click pools are empty (verdict: B, bus generations)

Date: 2026-11-27. Scope: diagnosis only, no code touched.
Labels: **[CONFIRMED]** = observed in a file/command output cited below;
**[INFERENCE]** = reasoning on top of confirmed facts.

## Verdict

**World B — the apps were genuinely absent from the accessibility bus — with a
specific mechanism: two at-spi bus generations alive on the owner's X11 session.**
Long-running Qt (Dolphin, Konsole) and GTK3 (Transmission) processes registered
their accessibility trees on a bus generation that is now DEAD
(`/run/user/1000/at-spi2-K5L5Y3/socket`, a randomized path no 2.58.9 launcher
creates). Our client resolves and talks to the CURRENT live bus, which never saw
those registrations. Firefox/Codium register and work because they resolved the
live bus. The name-matching/identity chain (World A) is innocent; the two suspect
commits (c1d9cd8, 9264154) changed nothing on the identity/registration path
(World C rejected as root cause, with two code-level trace gaps noted below).
Confidence: **high (~90%)** for B + stale-generation; the ~10% residual is which
component left the dead address behind (launcher restart vs stale X root property)
— the commands in §Confirming settle that, not the verdict.

Owner-host ground truth (probe `--list-apps`, Dolphin + Transmission affirmatively
open on that desktop): bus contains
`xdg-desktop-portal-gtk(0) seapplet(0) Firefox(2) daemon.py(0)`
(`bench/results/apps-list.txt`, 4 lines on disk; the owner's fuller run also showed
`codium(1) kate(0) kate(0)`) and NEITHER dolphin NOR transmission under any
spelling. The same run emitted
`AT-SPI: Unable to open bus connection: Failed to connect to socket
/run/user/1000/at-spi2-K5L5Y3/socket: No such file or directory`. **[CONFIRMED]**
That warning string is libatspi's own, from `handle_get_bus_address`
(`atspi/atspi-misc.c:380`; chain documented in bench/ATSPI-STATES.md §4): the
client saw an app node whose self-reported bus address points at the dead socket.

## Q1 — the matcher would match; the sidecars show it was never the question

`_app_keys` (src/linux_voice_access/atspi.py:2118-2130) returns the identity as-is plus
`identity.short_name` (src/linux_voice_access/identity.py:141-156); `_app_matches`
(atspi.py:2132-2145) accepts equality or either-way containment on
`grammar.normalize` keys (grammar.py:69-83: NFKC, casefold, punctuation → space).
Simulated live with `.venv/bin/python` **[CONFIRMED]**:

    org.kde.dolphin               -> ('org.kde.dolphin', 'dolphin')
        matches 'Dolphin', 'dolphin'                      -> True
    com.transmissionbt.transmission -> ('com.transmissionbt.transmission','transmission')
        matches 'transmission-gtk' (the bus name THIS host used at 12:03 the same
        day), and 'Transmission'                          -> True
    org.kde.konsole               -> ('org.kde.konsole', 'konsole')
        matches 'konsole'                                 -> True

Full sidecar sweep of both broken sessions **[CONFIRMED]**: `session-20261127T221349`
(g4,g5,g6) and `session-20261127T221723` (g0..g4) — EVERY utterance has
`identity` populated (`org.kde.dolphin` / `com.transmissionbt.transmission`),
`candidates: []`, `frames: []`, `walked: 0`, `gate: "unavailable"`, all-zero prune,
verdict NONE with `executors.py:308` ("tree empty or absent"). Not ONE utterance
produced a non-empty candidate set. The identity wire delivered; the matchers were
correct; the bus enumeration simply never offered a nameable app node to match.

Timeline from the same host, same day (sidecar `ts` fields; dir names are UTC) **[CONFIRMED]**:

| UTC      | session          | identity                     | bus node matched        |
|----------|------------------|------------------------------|-------------------------|
| 17:03:59 | transmission+ff  | com.transmissionbt.transmiss.| transmission-gtk (WORK) |
| 17:46:18 | konsole+ff       | org.kde.konsole              | konsole ×3 (WORK)       |
| 22:10:04 | ff (gate works)  | org.kde.konsole (g19)        | NONE — `cands:[], walked:0, ms:1` |
| 22:13:49 | dolphin          | org.kde.dolphin              | NONE (all utterances)   |
| 22:17:23 | transmission     | com.transmissionbt.transmiss.| NONE (all utterances)   |

Konsole was clickable at 12:46 local and produced the identical empty-pool
signature at ~17:10 local — **inside the "Firefox works" session** (g18 fired at
ms=105, g19 konsole candidates `[]` ms=1, g20 firefox fired again). So the
apps-not-on-the-bus condition began sometime in the 12:46→17:10 local window and
hit every non-restarted toolkit app; Firefox kept working throughout **[CONFIRMED]**.

## Q2 — the suspect commits did not touch this path

Diff `c1d9cd8~1..9264154` touches atspi.py (walk/gate), atspi_host.py,
executors.py (message), identity.py, main.js, kwinscript.py. Reading each **[CONFIRMED]**:

- main.js: adds `pushTitle(w)` and calls it INSIDE `pushIdentity` before the
  existing `Set` callDBus (diff hunk at main.js:50); the `Set(...)` wire is
  byte-identical; `workspace.windowActivated.connect(pushIdentity)` unchanged
  (main.js:69-70).
- identity.py: additions are title/probe plumbing; `process()` keep-last and
  `get()` lower-casing bodies unchanged; `short_name` unchanged since VS-36
  (`git log -S 'def short_name'` → 1a5b37f only).
- `_app_matches`/`_app_keys`/ghost-skip untouched since VS-24 (2b78da0);
  `enable_accessibility` since the child-process move (5931a69).
- kwinscript refresh: `refresh_script_source(probe)` (kwinscript.py:149) re-pushes
  identity AND title in one shot (mirrors main.js), `refresh_push` is used only by
  the identity-probe CLI (kwinscript.py:253-257), `refresh_title` (kwinscript.py:276)
  runs the same one-shot and waits on the title-arrival counter. Even if a refresh
  raced, both Set and SetTitle come from the same one-shot source; every broken
  capture's `identity` field proves Set arrived.

Decisive against C: the empty pools happen at BUS ENUMERATION
(`interactive()` candidates loop, atspi.py:1627-1651) — code the two commits did
not change — and the owner's CURRENT probe process (today's code, fresh) still
sees no dolphin/transmission on the bus while seeing Firefox. No walk/gate/title
change can delete a registry entry in another process's connection. Also note the
konsole death (17:10 local) precedes BOTH commit timestamps (19:19, 21:28 local);
the tree was mid-refactor then, but identity/registration code was as described
above **[CONFIRMED / code reading]**.

## Q3 — why Firefox/Codium register and Dolphin/Transmission don't

Registration is a START-TIME, ONE-SHOT act against the a11y bus address each
process resolves at its own launch:

- Bus address resolution (libatspi `atspi_get_a11y_bus`, atspi-misc.c:~1840-1890,
  documented in bench/ATSPI-STATES.md §4): `AT_SPI_BUS_ADDRESS` env → **X11 root
  window property `AT_SPI_BUS`** (whenever `DISPLAY` is set without
  `WAYLAND_DISPLAY` — the owner's X11 session) → session-bus
  `org.a11y.Bus.GetAddress`. The at-spi-bus-launcher rewrites the root property on
  every bus creation (bus/at-spi-bus-launcher.c:601-617).
- 2.58.9's launcher uses the DETERMINISTIC socket
  `$XDG_RUNTIME_DIR/at-spi/bus_<display>` (at-spi-bus-launcher.c:549-575). The
  observed `/run/user/1000/at-spi2-K5L5Y3/socket` therefore CANNOT be created by
  this launcher — it is an address from an older at-spi2 generation still held by
  at least one live app **[CONFIRMED]** (the warning names it; ATSPI-STATES.md §4
  anticipated exactly this: "seeing it means some process or the X root property
  is holding an address from a dead launcher generation").
- Qt6: the bridge registers ONCE — `AtSpiAdaptor::registerApplication()` does the
  registry `Embed` over the `QDBusConnection` resolved at bridge creation
  (qtbase 6.8.3 `src/gui/accessible/linux/atspiadaptor.cpp:1537-1556`, fetched) —
  and there is no re-register/reconnect path if that connection's bus dies. The
  IsEnabled activation is watched live (`checkEnabledState()` in
  `src/gui/accessible/linux/dbusconnection.cpp`, qtbase v6.9.0 — cited already in
  bench/ATSPI-PROBE.md §Q "What wakes what?"), but a live-picked IsEnabled flip
  still rides the generation the app resolved at launch. **[CONFIRMED code /
  INFERENCE which leg failed for Dolphin]**
- GTK3 (Transmission): the atk-bridge module load is decided at `gtk_init` —
  refused entirely when `NO_AT_BRIDGE` is set (mutter's workaround documents the
  semantics: setting it "before opening the GDK display" keeps the ATK bridge from
  loading — gitlab.gnome.org/GNOME/mutter/-/merge_requests/1744), and with the
  historical `org.a11y.Status IsEnabled` / `toolkit-accessibility` start-time
  gating (GNOME wiki AccessibilityOnByDefault, retired wiki; freedesktop.org/wiki
  /Accessibility/AT-SPI2). No late re-registration after a bus generation change
  **[CONFIRMED mechanism class / INFERENCE per-app details]**.
- Browsers: Firefox/Chromium gate registration on IsEnabled AT LAUNCH and are the
  apps people restart most often (bench/ATSPI-PROBE.md §2 row "Browsers": "flip it
  BEFORE starting them or restart"). Codium/Firefox visible + long-running
  Qt/GTK invisible is the exact signature of "registered against a live generation"
  vs "registered against the dead one" **[CONFIRMED observation]**.
- The client keeps working: on that dead per-app connect libatspi logs the warning
  and keeps its OWN live a11y-bus connection (ATSPI-STATES.md §4 step 3) — hence
  "warning + still lists apps" in the same probe run **[CONFIRMED]**.

Third failure mode spotted in the owner's listing (same family, separate card):
`kate(0)` ×2, `xdg-desktop-portal-gtk(0)`, `seapplet(0)`, even our own
`daemon.py(0)` — registered on the live bus with ZERO children. The hub SKIPS
zero-child apps BEFORE recording a candidate (atspi.py:1639-1640, "ghost app:
nothing to do"), so ghosts are indistinguishable from absence in every sidecar.
Same shape as VS-39 LibreWolf. **[CONFIRMED]**

## Q4 — secondary: what the Qt6/GTK3 bridges do with SHOWING/VISIBLE (follow-up card)

- GTK3: `gtk/a11y/gtkwidgetaccessible.c` (gtk-3-24, fetched): VISIBLE added when
  the widget is visible (line ~372); SHOWING additionally requires
  `gtk_widget_get_mapped()` (lines ~374-376), and state-change notifications emit
  SHOWING == mapped (lines ~100-101). So a GtkMenuBar is exposed, but items inside
  an unmapped popup carry no SHOWING until the menu is popped up.
- Qt6: `atspiadaptor.cpp` (6.8.3, fetched) emits `showing` state-change on
  `QAccessible::ObjectShow` / `ObjectHide` (lines ~972-983); window exposure (X11
  map/expose) is what drives those events. Expect frames/panels of a mapped window
  to hold SHOWING the same way Firefox's do.
- Semantics: `STATE_SHOWING` = "the component is visible on the screen"
  (at-spi2-core `atspi/atspi-constants.h`); ATs have historically broken on
  missing SHOWING (GNOME bug 571001, "STATE_SHOWING missing on table items").
  Our gate already treats visible-without-showing as unclickable for the menu
  subtree (session-20261127T221004 rows: menu bar items `states:["visible"]`,
  opened context-menu items `["showing"]`) **[CONFIRMED in capture]**. For the
  Qt/GTK gate audit: verify menubar top-levels keep SHOWING when the window is
  mapped, and that Qt window nodes get SHOWING/VISIBLE after expose — run
  `bench/states_probe.py` (bench/ATSPI-STATES.md deliverable) with Dolphin open,
  once the bus-generation fix from §Confirming lands. Do NOT gate-audit on the
  current broken bus.

## Q5 — the Firefox hamburger in session-20261127T221004

Owner's utterances per sidecar `resolution.query` **[CONFIRMED]**: "url bar"
(g16 NONE), "url" (g17 NONE), "search bar" (g18 NONE), "hamburger menu" (g21 NONE),
"menu" (g22 AMBIG, 37 candidates — all context-menu items and menu-bar menus:
File/Edit/View/History/Bookmarks/Profiles, "Open in New Tab", etc.), "edit" (g23
FIRED). Scanning every node row of every sidecar in the session: NO row named
"Open menu"/"Open Menu"/"Application menu"/hamburger exists anywhere; the whole
pool contains exactly one button-role node ("Firefox View" toggle button).
Firefox's app-menu button is labelled "Open menu" (PanelUI's aria-label — consistent
with the sibling chrome names that DO appear in the pool) **[INFERENCE, name from
Firefox UI; absence from pool is CONFIRMED]**, so no phrasing could have matched:
the hamburger was not in the walked pool at all — the walk (554 nodes, cap 1500,
not truncated) exposed page links, tabs, menu items and only a sliver of toolbar
buttons, so the toolbar-chrome subtree (back/forward/reload/app-menu) needs its own
walk/gate investigation once we can walk a healthy tree.

## Confirming host commands (run in order, on the owner's desktop session)

1. **Decisive behavioral test:** fully quit Dolphin (`killall dolphin`), relaunch
   it, re-run the probe's `--list-apps`. Expect `'dolphin' children>=1` NOW on the
   bus and `click file` working. Repeat for transmission-gtk. If a relaunch fixes
   it, per-app registration state is the whole story — no matcher, walk or gate
   involvement.
2. `xprop -root AT_SPI_BUS` — the X root property's socket path. Compare with 3.
   A `at-spi2-XXXXXX/socket` value = stale generation still advertised on root.
3. `busctl --user call org.a11y.Bus /org/a11y/bus org.a11y.Bus GetAddress` — the
   live generation (expect `/run/user/1000/at-spi/bus_0…` style on 2.58.9); then
   `busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled`.
4. `ls -la /run/user/1000/at-spi* /run/user/1000/at-spi2* 2>&1` — dead randomized
   dir vs live deterministic socket.
5. Launcher history: `systemctl --user show at-spi-dbus-bus.service
   -p ActiveEnterTimestamp; systemctl --user status at-spi-dbus-bus.service;
   journalctl --user -u 'at-spi*' --since yesterday | tail -40` and
   `ps -o pid,lstart,comm -C dolphin,transmission-gtk,konsole` — compare app start
   times with the CURRENT launcher generation's start; check
   `rpm -q --last at-spi2-core at-spi2-atk | head` for an upgrade mid-session.
6. Per-app fingerprint: `pid=$(pgrep -x dolphin | head -1);
   tr '\0' '\n' < /proc/$pid/environ | grep -i spi; ls -l /proc/$pid/fd | grep -i
   at-spi` — does the app still hold the dead socket open / an AT_SPI_BUS_ADDRESS?
7. After a re-login (or `systemctl --user restart at-spi-dbus-bus.service`
   followed by app relaunches), re-run 2-4 + probe: all apps on ONE generation.

## Proposed fix (code-level; NOT applied — assignment forbids src/)

Root cause is environment (app relaunch / re-login after generation change; keep
IsEnabled written before apps launch — ruling 1 already covers daemon ordering).
The code changes make this state loud instead of silent, in priority order:

1. **Trace the whole bus when the wanted app is missing.** In
   `AtspiHub.interactive` candidates loop (src/linux_voice_access/atspi.py:1627-1651): when
   `wanted` is non-empty and `candidates` ends up empty, record
   `trace["bus_apps"] = [{"name", "children"} per desktop child]` — including the
   zero-child ghosts currently dropped at atspi.py:1639-1640. Turns today's
   `candidates: []` into a machine-readable "absent vs ghost" answer per capture.
2. **Actionable error.** executors.py:308-311: when the trace shows the identity
   is absent from `bus_apps`, append "— it is not on the accessibility bus; apps
   register at launch, so relaunch it (bench/ATSPI-PROBE.md)".
3. **Generation forensics at startup.** `enable_accessibility`
   (atspi.py:176, called from atspi_host.py:93): after writing IsEnabled, also log
   the resolved a11y-bus address (`org.a11y.Bus.GetAddress`) once and whether its
   socket path exists — a mismatch with the xprop value names the stale-generation
   scenario from the journal alone.
4. **Docs:** host ops section in bench/ATSPI-PROBE.md — after an
   at-spi2-core package upgrade or launcher restart, running Qt/GTK apps are
   orphaned on the dead generation; re-login or relaunch apps.

## Files read (evidence index)

debug-captures: session-20261127T170359/174618/182722/193553/221004/221349/221723
sidecars + events.jsonl; bench/results/apps-list.txt; bench/ATSPI-PROBE.md;
bench/ATSPI-STATES.md §4+§deliverable; src/linux_voice_access/identity.py, atspi.py
(interactive 1526-1745, _app_keys/_app_matches 2118-2145, enable_accessibility:176,
ghost skip:1639), atspi_host.py, executors.py:308, kwinscript.py:149-292,
kwin_script/main.js; git: c1d9cd8/9264154 diffs + `log -S` history of
_app_matches/short_name/enable_accessibility/cand_states.
External: qtbase 6.8.3 atspiadaptor.cpp (code.qt.io cgit plain), gtk-3-24
gtkwidgetaccessible.c (gitlab.gnome.org), mutter MR 1744, GNOME wiki
AccessibilityOnByDefault, freedesktop AT-SPI2 wiki, at-spi2-core
atspi-constants.h/NEWS (via ATSPI-PROBE/STATES citations).
