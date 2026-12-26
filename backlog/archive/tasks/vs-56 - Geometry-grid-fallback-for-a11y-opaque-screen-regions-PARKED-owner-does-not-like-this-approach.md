---
id: VS-56
title: >-
  Geometry grid fallback for a11y-opaque screen regions (PARKED - owner does not
  like this approach)
status: To Do
assignee: []
created_date: '2026-11-28T02:29:00Z'
updated_date: '2026-12-26T04:50:00Z'
labels:
  - needs-research
  - parked
dependencies: []
priority: low
ordinal: 266000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling 2026-11-28
PARKED on creation: "if there is not already a geometry grid story, I guess we do need to have one on there, but it is parked. I do not like the geometry grid." It stays parked unless the numbered-label overlay (VS-8.2 path) proves unreliable on real regions; the owner decides when or whether it wakes.

## What it would be
Screen split into tiles you name by voice step by step (Windows Voice Access mouse grid: 3x3 tiles 1-9, each step re-splits, 2-4 steps land anywhere; macOS Voice Control 7x4 variant). Needs NO accessibility data at all - pure geometry + coordinate clicks - so it is the only fallback for regions AT-SPI cannot read (canvas apps, remote desktops, broken a11y).

## Why it loses to labels where labels work (recorded so the parking is traceable)
- Coordinate clicks bypass element semantics (no doAction) - the exact reliability failure VS-24/VS-41 rejected for named activation.
- 3-5 phrases per click vs 1-2 for numbers; the memory load is the digit chain (Talon mousegrid community docs; analysis in docs/DISCOVERABILITY-UX.md §2).

## If ever woken
Scope = opaque regions only; tile count/step budget per the research doc; must inherit the snapshot/dismissal semantics of whatever overlay shipped.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Superseded by VS-131 (owner ruling 2026-12-26): the vendor-standard show-grid command covers the a11y-opaque fallback case on demand, so this parked automatic-fallback design is no longer needed. Parking rationale retained in the record.
<!-- SECTION:FINAL_SUMMARY:END -->
