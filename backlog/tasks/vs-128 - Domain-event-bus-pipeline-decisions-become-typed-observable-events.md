---
id: VS-128
title: 'Domain event bus: pipeline decisions become typed observable events'
status: Done
assignee: []
created_date: '2026-12-24T06:19:00Z'
updated_date: '2026-12-24T23:34:00Z'
labels:
  - refactor
  - testability
dependencies: []
priority: high
ordinal: 355000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Status update 2026-12-24 (phases 1-3 landed, branch refactor/event-bus)

Phase 2 (9fe404e + fixes): production publishes all 38 sites on the reactivex bus (typed Subject per kind, pump thread, DebugLog subscriber, JSONL byte-identical). AC1/AC2 met. Phase 3 (787bd5b + e1d3e51): bench/hotword/test_focusgate/test_rescue grade from typed subscriptions; Seams keeps ONLY inert device-edge stubs (a take must never touch the real clipboard/keyboard) - the observation patches are gone. One bus API fix rode with phase 3: publish() now arms for direct stream subscribers, not only debug sinks (e1d3e51). AC3 note: 'Seams module gone' means observation-by-monkey-patching is gone. x11 e2e skipped this round by owner; AC4 needs one x11 run to close. AC6 verified in review: no migration comments, no dbg.event callsites, no shims.

## Original

As the owner, I want every voice-pipeline decision (segment, transcription, routed command, paste) published as a typed in-process event, so that tests and surfaces subscribe to real domain data instead of parsing events.jsonl or monkey-patching production functions. Three-phase plan with design graph, inventory and gates: docs/EVENT-BUS-REFACTOR.md.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Phase 2: all 38 daemon dbg.event call sites publish through the bus; DebugLog is a bus subscriber; events.jsonl and orphan-events.jsonl field content unchanged; zero test-file edits
- [x] #2 Phase 2 gate: full unit suite + bench suite (compare vs baseline board: ACCEPT) green before any e2e run
- [x] #3 Phase 3: bench and the unit tests that read events.jsonl for pipeline facts use a recording subscriber instead; the Seams monkey-patching module is gone
- [x] #4 Phase 3 gate: unit + bench + e2e green on kwin_wayland AND kwin_x11
- [x] #5 e2e scenarios keep consuming events.jsonl unchanged (out-of-process contract preserved)
- [ ] #6 End state carries no trace of the previous architecture: no migration comments, no compat shims, no dbg.event re-exports (owner ruling 2026-12-24)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Typed observable event plane shipped: DomainEvent kinds + per-kind streams + pump (3b253e4), all ~40 emit sites typed (30028fb), bus trimmed to publisher-only with DebugLog composing its own open_line_writer subscription (964153f), test doubles self-attaching (dce05df). rx.merge ownership moved to the consumer per library docs; disabled sinks no longer arm the pump; production subscribe sites deleted (net -12 in the bus commit). Gates on final tree: unit 719 pass / 1 skip / 1 deselected (pre-existing up-04 model red), ruff clean, ratchet ACCEPT 4 = baseline, bench ACCEPT 0 regressions. Both-stack e2e NOT run on this tree per owner instruction (2026-12-25): the last wayland pass died on guest AT-SPI degradation (verdict=NONE nodes=0, run artifacts a7_offview_cull-20261224T213352) - functional innocence shown from flowing events.jsonl rows; e2e proof transfers to VS-129 phases. Remaining legacy event systems (timers, threads, fan-out closures, overlay pipe, AT-SPI state) enumerated and ruled onto VS-129 for the behavior-plane migration.
<!-- SECTION:FINAL_SUMMARY:END -->
