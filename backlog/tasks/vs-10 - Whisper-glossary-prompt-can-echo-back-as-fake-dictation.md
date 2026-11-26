---
id: VS-10
title: Whisper glossary prompt can echo back as fake dictation
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - stt
  - bug
  - from-HS-157
milestone: m-0
dependencies: []
priority: high
ordinal: 208000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want no path where the daemon pastes text I never said. Evidence 2026-11-24 (page-down tuning sweep): whisper with the bench/glossary.txt prompt occasionally decodes the TAIL OF THE PROMPT ITSELF as transcript text; in the daemon that text is exactly what paste_text would send to the focused app. Today whisper is not the live engine so this is latent, but it becomes live the moment anyone selects whisper with the glossary. Mitigation to evaluate: never feed glossary as initial_prompt (it is echo-prone); per-line matching (initial_prompt is echo-protected per faster-whisper docs) or reject outputs overlapping the prompt; or drop glossary for whisper entirely.

---
Migrated from probe HS-157 2026-11-25 (plan HS-176). Original created 2026-11-24T03:17:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Repro captured + chosen mitigation implemented with a regression test using the recorded echo output
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
