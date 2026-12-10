---
id: VS-15
title: Close or minimize the active window by voice
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-10T22:46:00Z'
labels:
  - from-HS-163
milestone: m-3
dependencies:
  - VS-68
priority: medium
ordinal: 223000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want `minimize` and `close` for the active window by voice. Owner ruling 2026-12-10: maximize/restore moved to the geometry card (VS-16); this card keeps the lifecycle verbs only. `minimize` is safe from day one (KWin minimize action via the kde executor). `close` waits on the VS-68 confirmation lane — closing is destructive and the current name blocklist would refuse it outright; ship minimize first if that unblocks earlier review.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
