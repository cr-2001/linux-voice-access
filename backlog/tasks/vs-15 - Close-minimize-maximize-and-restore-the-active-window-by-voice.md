---
id: VS-15
title: Close the active window by voice (behind the confirmation lane)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-10T23:24:00Z'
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
As the admin, I want `close` for the active window by voice. Owner rulings: 2026-12-10 — maximize/restore moved to the geometry card (VS-16) and minimize moved there too (minimize is NOT destructive, so it is not confirmation-gated); this card is the close verb only. `close` waits on the VS-68 confirmation lane — closing is destructive and the name blocklist refuses it outright until confirm exists. When VS-68 lands: KWin close-window action (internal name verified, not assumed) behind the arm-confirm gesture, plus the VS-3.21 deferred tab-close/quit wording reconsidered in the same light.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
