---
id: VS-41
title: >-
  GTK3 menu items expose no Action over AT-SPI on Fedora 43 — research the
  solution space
status: To Do
assignee: []
created_date: '2026-11-27T07:44:00Z'
updated_date: '2026-11-27T21:02:00Z'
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
