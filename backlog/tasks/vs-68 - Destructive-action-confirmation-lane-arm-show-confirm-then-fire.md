---
id: VS-68
title: 'Destructive-action confirmation lane: arm, show, confirm, then fire'
status: To Do
assignee: []
created_date: '2026-12-01T00:47:00Z'
updated_date: '2026-12-01T00:49:00Z'
labels:
  - atspi
  - safety
milestone: m-5
dependencies:
  - VS-57
priority: high
ordinal: 292000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner ruling 2026-12-01. Today the AT-SPI blocklist hard-refuses destructive names (only gate). End state is three-tier: safe names fire directly; destructive-detected names never fire without an explicit CONFIRMATION shown on screen ('a confirmation dialogue that pops up whenever a destructive command is detected' - owner); the never-permit class (format/shutdown/empty-trash) stays hard-refused even with confirmation available. HARD RULES: the confirm gesture must not be a spoken word (STT mistrust - cf. the 2026-11-30 'enter' mis-decode that opened a file): keyboard/mouse/number + timeout auto-expire. Same subsystem as VS-3.21 (close tab/quit catalog, deferred 'destructive until stability') and VS-46 (blocklist word-precision refinement - lands WITH this lane, its false-positive cost drops to one extra confirm). Surface rides VS-57 (answer surface) and the number pattern of VS-58. Design once (decision entry: tiers, gesture, expiry, catalog, per-app scoping). Blocks: VS-3.21, VS-46.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Decision entry records tiers/confirm-gesture/expiry/catalog; confirmation is keyboard/mouse/number only, never a spoken word, and auto-expires
- [ ] #2 A detected destructive click arms a visible confirmation naming target + action; without confirm NOTHING fires (wire/trace shows arm, not fire); confirm within expiry fires exactly the original action
- [ ] #3 Never-permit class stays refused even from the confirmation state
- [ ] #4 VM legs both stacks for an arm->expire and an arm->confirm->fire pair; unit tests pin the tier logic
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
