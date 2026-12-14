---
id: VS-96
title: >-
  Detection pipeline perf profile: per-stage CPU/memory budgets, frame-deadline
  misses, hot-path flamegraphs
status: To Do
assignee: []
created_date: '2026-12-14T01:31:00Z'
labels: []
milestone: m-10
dependencies:
  - VS-95
priority: high
type: enhancement
ordinal: 319000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the detection/transcription pipeline profiled and budgeted, so optimization of the CODE (CPU, memory, hung paths) happens on measurements like everything else in this lane - not on guesses. Scope (owner extension 2026-12-14): the tuning lane optimizes timing windows AND code quality. Deliverables: per-stage CPU and RSS accounting collected during the standard VS-95 scoreboard run (capture, VAD, rescue, preroll, denoise, ASR, router, executors), captured with in-process counters plus external sampling (py-spy) - no new production dependencies; flamegraphs committed to bench/results/; frame-budget instrumentation counting every time the capture loop overruns its frame deadline, with the blocking stack captured (that is a hung-path finding, and VS-71 already proved stack dumps on stall are the way); a committed per-stage budget artifact (this much CPU per wall-second, this much RSS, this many deadline misses is the bar); VS-95 compare gate extended so a candidate config that raises CPU/RSS/misses beyond its bound fails even when accuracy improves.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A standard profiling run produces, per pipeline stage: CPU time per wall-second, RSS over a 30 min session, and ASR thread occupancy, honoring the host GPU-server thread-pinning rule (taskset/OMP_NUM_THREADS as configured)
- [ ] #2 Frame-deadline monitor counts every capture-loop overrun over the frame budget and dumps the blocking stack for each - zero unexplained misses in a clean run
- [ ] #3 Flamegraphs + raw profiles committed under bench/results/ with the exact capture commands recorded
- [ ] #4 A committed budget artifact states the passing numbers; scripts/e2e_replay/runner compare mode gains perf metrics so any tuning candidate regressing CPU/RSS/misses beyond its bound fails the gate
- [ ] #5 Every hung-path finding is filed as a labeled bug line in the task notes with its stack trace, or the run demonstrates none
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
