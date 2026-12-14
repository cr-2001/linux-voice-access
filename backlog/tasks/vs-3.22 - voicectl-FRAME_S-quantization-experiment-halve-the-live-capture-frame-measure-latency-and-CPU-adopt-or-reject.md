---
id: VS-3.22
title: >-
  voicectl: FRAME_S quantization experiment - halve the live capture frame,
  measure latency and CPU, adopt or reject
status: Done
assignee: []
created_date: '2026-11-25T22:23:00Z'
updated_date: '2026-12-14T21:19:00Z'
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
- [x] #1 Bench numbers over frame sizes 160/80/(optional 50) ms: VAD+stage CPU per wall-second, end-to-end speech_end->close delta on >=2 frozen debug sessions, noise-activation count over >=300 s of quiet-room capture (preroll-bench method)
- [x] #2 One recorded ruling (backlog decision): adopt or revert with the numbers; README + capture.py constant match the decision; if reverted the 160 ms stays documented as accepted cost
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Experiment run + closed 2026-12-14 (subagent harness work, verified by main): corpus 17 takes replayed at 160/80/50 ms via new tests/bench/run.py --frame-ms, compare.py no-trade gate, CPU columns added to boards. All sizes: 166/176 entries, 0 regressions, ambient takes zero VAD activity; close latency identical or 1-9 ms off, CPU -8-9% at 80 ms (replay-path). Owner ruling: keep the 160 ms default - measured against the alternatives and as good on every user-visible axis. Ruling recorded as backlog decision decision-29 (board namespace); evidence tests/bench/results/frame-quant-2026-12-14.md. AC#1 ran on corpus takes per owner blessing (closed-world rule replaces the card's debug-session wording). Harness changes committed with the closing batch.
<!-- SECTION:NOTES:END -->
