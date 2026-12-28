---
id: VS-26
title: >-
  KWin overview: numbered window tiles for voice selection (overview effect
  patch)
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-27T01:42:00Z'
labels:
  - from-HS-174
milestone: m-5
dependencies: []
priority: low
ordinal: 237000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want every window tile in the overview to show a number so that I can say a number instead of a window name and never fight dictation over app spellings. Source analysis 2026-11-25 (kwin v6.6.6 src/plugins/overview): the QML has no item numbers and KWin scripting cannot draw inside the overview scene — this is a patch to the effect's QML (Main.qml grid + WindowHeapDelegate) or an upstream feature request. Build environment: /project/kde-dev. Companion facts: overview already handles digits 1-9 for DESKTOP switching (conflict to resolve in the design), search-field-first flow ships via the 2026-11-25 enter/arrows batch; windowactivate-by-class is tracked on HS-171.

---
Migrated from probe HS-174 2026-11-25 (plan HS-176). Original created 2026-11-25T05:23:00Z, last updated 2026-11-25T05:28:00Z.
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
RETIRED NOT-PLANNED (owner ruling 2026-12-27): with window switching, snap, desktops, counts, and the grid shipped, numbered overview tiles add no reach the shipped commands lack; reconsider only if KDE adoption of voicectl grows.
<!-- SECTION:NOTES:END -->
