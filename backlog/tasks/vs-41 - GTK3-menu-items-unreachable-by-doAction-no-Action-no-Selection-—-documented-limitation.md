---
id: VS-41
title: >-
  GTK3 menu items expose no Action over AT-SPI on Fedora 43 — research the
  solution space
status: To Do
assignee: []
created_date: '2026-11-27T07:44:00Z'
updated_date: '2026-11-27T07:53:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: medium
type: bug
ordinal: 251000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voice clicks on GTK3 app menus too. SOLID EVIDENCE (2026-11-28, Transmission GTK3, Fedora 43, at-spi2-core 2.58.9): menu-bar item nodes carry name+role correctly but actions:[] and states:[] over the bus (dump captured via bench/probe_atspi.py --dump-nodes); the menu bar exposes no Selection interface (querySelection -> NotImplementedError; selectChild experiment: no menu opened, no exception beyond that). Same app's TOGGLE BUTTONS expose 'click' and ARE clickable by voice live ('click Statistics' works), so the daemon's reader is proven functional on this toolkit; the gap is scoped to menu-bar/menu-item nodes. Qt (Press/ShowMenu) and Gecko (press/jump) unaffected. CONSTRAINT: synthetic keystrokes are not an acceptable fix for voicectl (decision-10 / VS-6 AC).

SOLUTION SPACE NOT YET EXPLORED — this card is open research, not a limitation write-up. Hypotheses to test: (1) LAZY MENUS: GTK builds menu item widgets when a menu is first opened — actions/states may be empty until realized; test: open File via keyboard, then re-run --dump-nodes (actions appear?); (2) actions on the child 'menu' object rather than the menu-bar item, or only on items of a popup menu that exists once parent opened; (3) raw D-Bus org.a11y.atspi.Action GetActions on the item path directly (is atk-bridge not registering, or is pyatspi not asking?); (4) GTK version dependency — check gtk3 version + upstream GtkMenuItemAccessible/GTK3 atk action implementation (does gtkmenuitemaccessible implement AtkAction at all?); (5) what Orca ACTUALLY does for these menus (source check: AtkAction 'click' vs doSynthKeyActivation fallback — if Orca fires doAction on some GTK3, our probe is wrong somewhere); (6) other GTK3 apps as controls (gnome-disks? file-roller? whatever is installed) to rule out app-specific laziness.

Deliverable: findings appended here; then either (a) a daemon fix (e.g. realize-then-act, or corrected interface query), or (b) a decision record stating what remains unreachable and why, with the keyboard-lane workaround documented.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
