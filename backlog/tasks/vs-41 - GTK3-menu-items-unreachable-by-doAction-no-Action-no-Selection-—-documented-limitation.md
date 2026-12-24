---
id: VS-41
title: >-
  GTK3 menu items expose no Action over AT-SPI on Fedora 43 — research the
  solution space
status: To Do
assignee: []
created_date: '2026-11-27T07:44:00Z'
updated_date: '2026-12-24T02:48:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: low
type: bug
ordinal: 251000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Status update 2026-12-24 (a9 both-stack run, fresh Fedora 44 guests)
The a9_transmission_menus repro gate did NOT reproduce the closed-menu signature on a fresh kwin_wayland guest (closed_named_item_none=False) and DID reproduce it on kwin_x11 the same day. Owner reading (2026-12-24): the likely cause is a Wayland-only accessibility path — GTK apps may offer extra a11y information when they run natively on Wayland — so which stack the app runs on is a research variable, not noise. No test fix wanted; record the per-stack state with every future evidence pass. Artifacts (wayland, negative repro): /project/voicectl-vm/e2e-runs/a9_transmission_menus-20261224T014329 (raw dumps + per-command sidecars).

## Status update 2026-11-28 (VS-47 root cause landed: bench/ATSPI-STATES.md)
The all-empty state reads are now CONFIRMED our bug (PyAtspiBackend.states called Accessible.getStates - nonexistent in gi-based pyatspi 2.58.2; silent AttributeError). This did NOT cause the menu-item actions:[] finding (queryAction is a working accessor - GTK3 really reports no actions for un-realized items). But it blinded the diagnosis: SHOWING/VISIBLE + getExtents are exactly the metadata that distinguishes closed from open menus and realized from un-realized items.

## Re-probe AFTER the VS-47 fix lands
1. Probe Transmission menus with working states: record per menu/menu-item: role, actions, states, rect. Expectation: closed-menu items actions:[] (lazy realization, VS-41 v1 finding stands), open-menu items carry actions, menus expose SHOWING/rect.
2. If confirmed, the implementable strategy (candidate design, unverified until re-probe): item without actions + menu not SHOWING -> doAction the parent menu node -> re-walk just that subtree -> item now has actions -> doAction the item. Menu-node identity via VS-24.1-style path keys.
3. Also re-check the Selection interface on open menus (VS-25 Selection-lane dependency).

## Original v1 findings (2026-11-27, kept)
GTK3 menu items on Fedora 43 expose actions:[] and no Selection over AT-SPI while menu items in open menus and toggle items work; probe evidence in bench/ results from 2026-11-27. Six hypotheses were listed; lazy realization is now the primary (H-menu), pending the state-instrumented re-probe above.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Re-probe step 1 RUN 2026-11-30 (a5 scenario, wayland guest F43, transmission-gtk 4.1.4, states working post-VS-47): artifact /project/voicectl-vm/e2e-runs/a5_gtk3_menus-20261130T163053 (menu-matrix-transmission.jsonl). All 5 menu-bar items (File/Edit/Torrent/View/Help, role 'menu item', states showing+visible): has_action=true but action_count=0, action_names=[] — the MENU-BAR ITEM ITSELF is unfireable, so 'click file' cannot even open the menu. The card's candidate strategy step 1 (doAction the parent menu node) is DEAD as written: there is no action to call on the menu-bar item. The open-menu contrast (items under an OPENED menu carrying actions — the lazy-realization signature) is being measured by new scenario a9_transmission_menus (in-guest inject: closed-menu click, open, re-walk, re-click). Coverage findings: file-roller (org.gnome.FileRoller) and eog expose 0 menu-bar items (headerbar migration — expected VS-41 data); mousepad has no F43 guest package (dnf install fails). a5 scenario PASS-gate (>=2 menued apps) unmet — gate needs a menued-app list fix (not this card's scope).

RESEARCH COMPLETE (VM, transmission-gtk 4.1.4, wayland guest, scenario tests/e2e/scenarios/a9_transmission_menus.py — run a9_transmission_menus-20261130T173845; the scenario's FAIL is the finding, its dumps are the evidence). Full measured chain, production seam (inject at deliver()) + raw probe dumps agreeing:
1. CLOSED menu: bar items File/Edit/Torrent/View/Help named, role 'menu item', has_action=true action_count=0, NO focus path ('exposes no way to focus it'). click <label> -> ERROR no-action; click <item> -> NONE (not on the bus).
2. OPENING: no AT-SPI route exists (no action, no focus). WORKS via keyboard into the focused window — uinput alt+f opened the File menu THROUGH THE DAEMON'S OWN VirtualKeyboard (opened_by 'fixture-keyboard (uinput alt+f)'). xdotool/XTEST attempts error on wayland (dead channel, per uinput.py header — confirmed live twice).
3. OPENED menu: six 'menu item' rows realized under panel/panel, states focused?/showing/visible, actions ['click'] — but NAME EMPTY on the bus (production sidecar AND the pinned raw probe agree) and NO label child rows in the dump. So a name-based resolver can NEVER match 'open torrent' even with the menu open: verdict_difference measured closed:NONE -> open:NONE.
Solution-space consequence: the 2026-11-28 candidate design (open parent, re-walk, doAction the item) dies at the NAME step, not the action step. Implementable shapes left: (a) read the label from the Text interface on realized items (untested — probe has queryText; next probe question) and inherit it as the node name when name=='' ; (b) positional menu navigation (voice names the BAR item which IS named, then uinput Down* k + Return — no names needed; pairs with VS-58 spoken-number UX); (c) declare GTK3 menus out of the atspi lane and document the keyboard-lane design. (a)+(b) combo is the likely winner. Card stays open pending owner ruling on which lane to build.

DEEP RESEARCH COMPLETE 2026-11-30 (2 agents; full evidence local://vs41-gtk3-web-research.md + local://vs41-gtk3-bus-probe.md incl. activation PoC). SCOPE: the gap follows the MECHANISM, not the app — model-driven GMenu surfaces are affected (transmission-gtk GTK3 AND file-roller GTK4 popovers measured empty-named); classic widget menus are fine (eog popover: role button, named, click FIRED). Code-wide: gtkmenuitemaccessible.c identical gtk-3-22/3-24, no Fedora a11y patches. Upstream will not fix: ebassi 2026-04-27 'extremely unlikely ... frozen toolkit like GTK3'; 3.24.52 NEWS = crash-fixes-only, ~final GTK3 Mar 2027; !6790 (GTK3 menubar focus, Wayland) open since 2024-06 zero replies.
NAME='' IS REAL (our stale-cache theory REFUTED live): arrows move focused state correctly across realized items, names stay empty, app emits zero accessible-name signals; getVisibleName/getLocalizedName/Text/LABELLED_BY all dead; label children never exist under items (children = one unnamed panel). Orca-equivalent reads would fail on these items too.
THE WORKING CHANNEL (measured, GO): org.gtk.Menus.Start on the SESSION bus (/com/transmissionbt/transmission/menus/menubar; Wayland: derive from app id, bus name com.transmissionbt.Transmission) returns the whole menu tree CLOSED — labels, mnemonics (_Open), action ids (win.open-torrent), ACCELS (<control>O). org.gtk.Actions activation DEAD on transmission (DescribeAll empty app root AND window/1 — actions live in a private SimpleActionGroup). ACTIVATION PROVEN two ways: (A) accel keystroke uinput Ctrl+O with menu CLOSED -> 'Open a Torrent' window; (B) Alt+F opens (consecutive runs stable; F10+Down too), then doAction('click') on the realized item at the MODEL INDEX (model order == realized order CONFIRMED File 6/6, Edit 3/3, items identified via getKeyBinding since names empty) — worked with and WITHOUT accel (Preferences). DESIGN CONSEQUENCES: read from the model; activate accel-first, positional-doAction fallback; re-verify the index mapping per menu family (separator handling caveat); verify effects with GLOBAL window+atspi diffs — transmission's Open dialog belongs to xdg-desktop-portal-kde, invisible to app-scoped checks; one unreproducible focus flake (all keys inert after windowactivate) logged. RECOMMENDED LANE (pending owner ruling): org.gtk.Menus menu lane (model read + mnemonic open + accel/positional fire); AT-SPI menu walking declared dead; keyboard-only fallback stays for non-GTK/opaque apps.

OWNER RULING 2026-11-30: PARK — do not build the org.gtk.Menus workaround. Rationale (owner): implementing the workaround would be supporting GTK maintainers whose recorded posture (quotes above) is neglect; owner rarely uses GTK apps. Full research + proven lane design stay on this card for future revival — revive trigger: user demand. If revived, design = org.gtk.Menus model read + mnemonic-open + accel/positional-doAction (all measured GO on this card + local://vs41-gtk3-bus-probe.md §activation-PoC); also reconsider org.gtk.Actions.Activate per-app (works wherever actions ARE exported, unlike transmission's private win group).
SCOPE EXTENSION (owner live test 2026-11-30, Fedora 44 desktop): the GNOME Files app (nautilus, GTK4) does not work AT ALL with our click commands — not just menus. Card scope is therefore GENERAL GTK-app compatibility, Transmission merely the probe species. Lab agreement: file-roller (GTK4) menu popovers measured empty-named too (bus probe Q3). Status parked, priority Low.
<!-- SECTION:NOTES:END -->
