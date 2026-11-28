---
id: VS-53
title: Record a dead-input event when an opened capture heard nothing
status: To Do
assignee: []
created_date: '2026-11-28T01:41:00Z'
labels:
  - from-decision-11
milestone: m-0
dependencies: []
priority: low
ordinal: 263000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling 2026-11-28 (scaled from the voxtype dead-input guard, decision-11)
'If it opens up and there is absolutely no microphone input at all — log an event.'
So: NOT an alarm or a new UX state; just make the silent-capture case visible in
the debug events file so a wrong/default-silent device is diagnosable after the fact.

## Scope
When a capture session opens and the complete segment set contains zero non-silent
frames (threshold available from the existing VAD/energy code — see StreamVad /
energy_rescue in src/voicectl/), write one debug event (e.g. ev: dead_input,
duration, sample count, device name from wpctl where cheap). No behavior change,
no toast/speech. Cite docs/VOXTYPE-MINING.md §4 (voxtype input_guard.rs verdict
pattern) as the donor idea.

## Acceptance
- fake-audio unit test: all-silence capture -> exactly one dead_input event; speech
  capture -> none; event lands only in the debug surface (privacy invariant: nothing
  new is written when debug mode is off).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
