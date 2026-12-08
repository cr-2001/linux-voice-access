---
id: VS-45
title: >-
  Firefox never gets the 6000-node document allowance: walked=1500 truncated,
  article links unreachable
status: Done
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-12-08T17:27:00Z'
labels:
  - needs-host
  - superseded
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
CLOSED superseded (owner housekeeping 2026-12-08): the fix shipped as c1d9cd8 (walk active window, give Firefox document room — VS-43/VS-45), refined by 412769a (VS-62.2 Done): the walk raises its own allowance WALK_CAP 1500 -> _CAP_DOCUMENT 6000 when it pops an on-screen document (atspi.py; the old walked=1500 truncated shape is the named failure). Added acceptance met and scenario-proven both-stack: a2_resolver_corpus keeps 'chrome + tab strip + visible page' in the pool, a7_offview_cull (VS-66 Done) fails loudly on chrome-only measurement and content-gates EVERY named article link the page HTML guarantees. The needs-host label predates the VM harness that carries these runs. Nothing pulled in: the future 'show numbers' overlay (VS-8) consumes exactly this walked set.
<!-- SECTION:NOTES:END -->
