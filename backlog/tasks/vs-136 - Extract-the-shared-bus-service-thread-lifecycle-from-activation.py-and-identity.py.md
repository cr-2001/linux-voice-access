---
id: VS-136
title: >-
  Extract the shared bus-service thread lifecycle from activation.py and
  identity.py
status: To Do
assignee: []
created_date: '2026-12-28T22:13:00Z'
labels: []
dependencies: []
priority: low
type: task
ordinal: 363000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the daemon maintainer, I want the identical asyncio-thread lifecycle in ActivationService.start/stop/_run (activation.py:154-174) and IdentityService.start/stop/_run (identity.py:363-383) merged into one shared bootstrap, so a thread-lifecycle change (ready timeout, join budget, error handling) lands once instead of being hand-mirrored across two D-Bus services.

Context: jscpd (token-based clone scan, min-tokens 100 / min-lines 8, 2026-12-28) reported these two regions as a 21-line class-2 clone: thread launch, ready-wait with 10 s timeout, stop via call_soon_threadsafe + 5 s join, and the _run() loop bootstrap with the same degrade-never-kill error path. The only textual differences are the service name and stderr strings. Same scan found a second, smaller clone in atspi.py (the app_liveness GetChildren preamble duplicated between the two backends at 1060-1082 and 1338-1360, already slightly drifted in its False/None guard); extracting a module-level registry-children helper belongs with that follow-up, not this card.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 ActivationService and IdentityService obtain their thread lifecycle from one shared component; neither file defines its own _run loop bootstrap
- [ ] #2 Per-service strings (thread name, ready-timeout reason, died-message prefix) are supplied by the service, so log lines keep naming the service that failed
- [ ] #3 Existing activation/identity unit tests pass unchanged or with renamed internals only; bus-died behavior still degrades without killing the process
- [ ] #4 A re-run of jscpd at min-tokens 100 / min-lines 8 reports no clone spanning activation.py and identity.py
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
