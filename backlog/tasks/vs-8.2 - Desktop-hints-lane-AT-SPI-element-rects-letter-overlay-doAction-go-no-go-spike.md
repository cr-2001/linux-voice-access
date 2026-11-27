---
id: VS-8.2
title: >-
  Desktop hints lane: AT-SPI element rects -> letter overlay -> doAction
  (go/no-go spike)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T05:50:00Z'
labels:
  - stt
  - from-HS-154.2
milestone: m-5
dependencies:
  - VS-6
parent_task_id: VS-8
priority: low
ordinal: 203000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the Vimium hint experience outside the browser. Mechanic: enumerate interactive AT-SPI descendants of the focused window (role filter: push button, link, menu item...), map each to a screen rect via the component interface, render a transparent override-redirect overlay with letter labels, then activate by AT-SPI doAction (preferred, keystroke-free) or synthesized click at the rect center. Go/no-go evidence this card must produce BEFORE building: in Kate, Dolphin, Firefox and one Electron app - how many actionable elements expose usable rects, and what fraction of Electron trees are opaque. If Electron is opaque and GTK/Qt coverage is thin, record the verdict and leave only the browser lane.

---
Migrated from probe HS-154.2 2026-11-25 (plan HS-176). Original created 2026-11-23T22:25:00Z, last updated None.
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
decision-10 evidence: rects fine for menus/toolbars (86-100%) but kcalc 30% rect/36% named and 3000-node trees walk <1s -> overlay must generate short labels for unnamed nodes and scope per region (show numbers here semantics). Selection interface (not Action) for list rows per VS-25 note.
<!-- SECTION:NOTES:END -->
