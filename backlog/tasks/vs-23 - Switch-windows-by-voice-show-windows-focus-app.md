---
id: VS-23
title: Switch windows by voice ('show windows', 'focus <app>')
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T16:25:00Z'
labels:
  - from-HS-171
milestone: m-3
dependencies: []
priority: medium
ordinal: 231000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'show windows' to list open windows and 'focus firefox' to raise one, so window switching needs no alt-tab. Scope: window enumeration + activation via kdotool windowlist/windowactivate (KWin-backed, works Plasma-Wayland later); spoken-form generation from window captions; deterministic tie-breaks; log the raised window id. Non-goals: element targeting, taskbar overlay (AT-SPI cards), minimize/close (lifecycle card). Acceptance: focus <app> succeeds for 5 running apps live; ambiguous caption behavior defined + tested; suite + replay unchanged.

---
Migrated from probe HS-171 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
