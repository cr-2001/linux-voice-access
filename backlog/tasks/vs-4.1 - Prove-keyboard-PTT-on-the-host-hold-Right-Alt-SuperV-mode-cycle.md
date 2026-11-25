---
id: VS-4.1
title: Prove keyboard PTT on the host (hold Right-Alt, Super+V mode cycle)
status: To Do
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - user
  - owner-pending
  - split-from-HS-77
  - from-HS-HS-77.1
milestone: m-0
dependencies: []
parent_task_id: VS-4
priority: medium
ordinal: 138000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Prove keyboard PTT on the host, so any pedal purchase rides a proven input path.

The plan sequences keyboard PTT before any pedal purchase.

---
Migrated from probe HS-77.1 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-25T06:11:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 The PTT hotkey and the mode cycle work on the live KDE/X11 session with the daemon running, with no privilege elevation.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Split from HS-77 2026-11-08.

PROGRESS 2026-11-25: PTT hotkey (Pause, hold + toggle) field-proven daily on live KDE/X11 with daemon, no privilege elevation. AC still open on its mode-cycle half — Super+V dictation/command-only cycle ships with HS-77.4.
<!-- SECTION:NOTES:END -->
