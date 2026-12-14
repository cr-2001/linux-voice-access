---
id: VS-3.22
title: >-
  voicectl: FRAME_S quantization experiment - halve the live capture frame,
  measure latency and CPU, adopt or reject
status: To Do
assignee: []
created_date: '2026-11-25T22:23:00Z'
updated_date: '2026-12-14T01:08:00Z'
labels:
  - stt
  - latency
  - from-HS-76.20
milestone: m-10
dependencies:
  - VS-95
parent_task_id: VS-3
priority: high
ordinal: 234000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
---
Migrated from probe HS-76.20 2026-11-25 (plan HS-176). Original created 2026-11-25T04:07:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Bench numbers over frame sizes 160/80/(optional 50) ms: VAD+stage CPU per wall-second, end-to-end speech_end->close delta on >=2 frozen debug sessions, noise-activation count over >=300 s of quiet-room capture (preroll-bench method)
- [ ] #2 One recorded ruling (backlog decision): adopt or revert with the numbers; README + capture.py constant match the decision; if reverted the 160 ms stays documented as accepted cost
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
