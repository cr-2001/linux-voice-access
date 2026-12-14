---
id: VS-99
title: 'Ambient corpus gap: record the 180 s tv-or-fan-noise take'
status: To Do
assignee: []
created_date: '2026-12-14T19:44:00Z'
labels: []
milestone: m-10
dependencies: []
priority: low
type: task
ordinal: 322000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a 180 s TV/fan room-noise take graded in the detection corpus, so that zero-false-activation behavior is measured in a real noisy room, not only in a quiet one. Recording deferred by owner 2026-12-14; the sheet and sidecar already exist (sheets/record-180s-tv-or-fan-noise.md, expected/...toml) and the take is graded with zero expectations.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 1. tests/bench/record.sh record-180s-tv-or-fan-noise produces wavs/record-180s-tv-or-fan-noise.wav (>=180 s)
- [ ] #2 2. tests/bench/align.py fills the sidecar (sha256; no [[expected]] entries by design)
- [ ] #3 3. tests/bench/run.py --only report: 0 segments, 0 commands (or segments all refused), GREEN
- [ ] #4 4. full-corpus scoreboard re-run and the new line cited on this card
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
