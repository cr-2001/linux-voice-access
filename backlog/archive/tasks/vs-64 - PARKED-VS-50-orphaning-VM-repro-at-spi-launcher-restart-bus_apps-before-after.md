---
id: VS-64
title: >-
  PARKED: VS-50 orphaning VM repro - at-spi launcher restart, bus_apps
  before/after
status: To Do
assignee: []
created_date: '2026-11-29T16:52:00Z'
updated_date: '2026-11-29T22:49:00Z'
labels:
  - deferred
  - testing
  - atspi
milestone: m-7
dependencies: []
priority: low
ordinal: 285000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
PARKED by owner 2026-11-29: unproven whether orphaning recurs. The VM scenario (restart the a11y bus launcher under a running app, diff bus_apps inventories per VS-49) was VS-51 AC#2; it splits out here. Root-cause work stays on VS-50; this card is only the VM repro harness if it reopens.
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
Owner ruling 2026-11-29: archive together with cancelled VS-50 - a repro harness for a won't-fix observation funds nothing.
<!-- SECTION:NOTES:END -->
