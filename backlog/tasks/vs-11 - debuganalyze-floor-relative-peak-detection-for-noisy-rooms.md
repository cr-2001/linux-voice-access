---
id: VS-11
title: 'debuganalyze: floor-relative peak detection for noisy rooms'
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-13T08:31:00Z'
labels:
  - stt
  - bug
  - from-HS-158
milestone: m-10
dependencies: []
priority: medium
ordinal: 209000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the missed-speech analyzer to work on my mic, where the noise floor is about -30 dBFS median and speech peaks only 5-8 dB higher. The fixed -45/-55 dBFS thresholds made the entire 260 s owner session read as one covered peak: 'zero missed utterances' was structurally guaranteed, contradicting owner logs; the page-down investigation had to add an ad-hoc floor-relative detector (bench/find_missed_utterances.py) to find the 4-5 real misses. Fix: give debuganalyze an --auto-floor mode (median-of-envelope baseline + margin, mirroring the bench detector) and say so in the report header.

---
Migrated from probe HS-158 2026-11-25 (plan HS-176). Original created 2026-11-24T03:17:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
