---
id: VS-8.1
title: 'Browser hints lane: drive qutebrowser/Vimium :hint by voice'
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:52:00Z'
labels:
  - stt
  - from-HS-154.1
milestone: m-0
dependencies: []
parent_task_id: VS-8
priority: medium
ordinal: 202000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want spoken selection of in-browser hint labels, so web clicking works with zero overlay engineering. The browser owns rendering and activation (qutebrowser :hint, or the Hinting Commands mode - the DESIGN.md Later item): voicectl sends the hotkey to enter hint mode, then types the label keystrokes on a match. The open question is label readability: voicectl cannot SEE the overlay (no screen reading in v0) - so v1 of this card is keyboard-only use (the admin reads labels, speaks nothing) OR OCR of the hint region as a probe (spike, do not commit). Reliability of spoken short tokens (B-two) depends on HS-76.7 + the alias lane.

---
Migrated from probe HS-154.1 2026-11-25 (plan HS-176). Original created 2026-11-23T22:25:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
