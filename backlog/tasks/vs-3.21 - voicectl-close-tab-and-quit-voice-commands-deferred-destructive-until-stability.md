---
id: VS-3.21
title: >-
  voicectl: 'close tab' and 'quit' voice commands - deferred (destructive until
  stability)
status: To Do
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T16:25:00Z'
labels:
  - stt
  - commands
  - from-HS-76.22
milestone: m-2
dependencies: []
parent_task_id: VS-3
priority: low
ordinal: 236000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'close tab' (Ctrl+w) and 'quit' (Ctrl+q) added ONLY after the voice stack is stable, so destructive keystrokes never land while recognition is still maturing. Owner ruling 2026-11-25: deliberately withheld from the approved Tier A batch - these are the first destructive voice commands and wait for field stability. Implementation is two map entries once approved; nothing else is needed.

---
Migrated from probe HS-76.22 2026-11-25 (plan HS-176). Original created 2026-11-25T04:22:00Z, last updated 2026-11-25T04:22:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Owner judges the voice stack stable, then approves; entries added, blessed, guard matrix rerun, live drill
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
