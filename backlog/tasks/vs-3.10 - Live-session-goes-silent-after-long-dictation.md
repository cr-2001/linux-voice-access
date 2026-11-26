---
id: VS-3.10
title: Live session goes silent after long dictation
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:52:00Z'
labels:
  - stt
  - bug
  - from-HS-76.10
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 206000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation to keep working through a long session so that I never have to toggle the PTT key to revive a dead capture. Observed 2026-11-23: after a long continuous dictation session voice activation stops responding; toggling PTT off/on fixes it. Code evidence (voicectl, reviewed 2026-11-23): the live worker loop dies on ANY uncaught raise (only transcribe and paste RuntimeError/OSError are caught) and the session stays open = silent until the next press; mid-session pw-record EOF is logged only when frames==0, so an EOF after long use passes silently; both threads respawn per press(), which explains the toggle fix. A wedged clipboard owner can stall the worker only ~7 s/segment (bounded), not permanently. Instrumentation exists now: debug mode (HS-76.8) logs worker_died and recorder_eof events with the whole session audio.

---
Migrated from probe HS-76.10 2026-11-25 (plan HS-176). Original created 2026-11-23T23:32:00Z, last updated 2026-11-24T23:32:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Reproduce on host with --debug and read events.jsonl: the death shape (worker_died, recorder_eof, or neither) is named with evidence
- [ ] #2 Zero-progress detection while a session is open (segment age > N s logs once) or a proven-by-log immunity: silent sessions cannot recur without a logged cause
- [ ] #3 Fix + regression test in the existing suites
- [ ] #4 Owner host soak test: one long dictation session stays responsive
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
CLOSED (duplicate of HS-76.9) by the same owner ruling 2026-11-24: symptom gone after the pipeline changes; reopen if it returns.
<!-- SECTION:FINAL_SUMMARY:END -->
