---
id: VS-45
title: >-
  Firefox never gets the 6000-node document allowance: walked=1500 truncated,
  article links unreachable
status: To Do
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-11-28T02:33:00Z'
labels:
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 255000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
null

## Added acceptance (owner OK 2026-11-28, discoverability research P4)
Whatever the budget fix lands as, the walked set must INCLUDE Firefox chrome (nav-bar buttons like 'Open menu') and article links reachable by voice naming - the future 'show numbers' overlay (docs/DISCOVERABILITY-UX.md §4) numbers only what the walk found, so a fix that stops short of the chrome subtree blocks the overlay story too.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
