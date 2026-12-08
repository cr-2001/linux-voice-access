---
id: VS-53
title: Record a dead-input event when an opened capture heard nothing
status: Done
assignee: []
created_date: '2026-11-28T01:41:00Z'
updated_date: '2026-12-08T17:23:00Z'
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
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
SHIPPED 2026-12-08. Mechanism: reader-loop RAW tap tracks the per-session |sample| peak until the first frame > DEAD_INPUT_PEAK_S16 (4) clears it (one bool test per frame afterwards); at session end, frames>0 + >= DEAD_INPUT_MIN_S (1.0 s) of audio + still-dead -> one stderr line (frames, seconds, peak, wpctl source name via default_source_name(), ''-safe without pipewire) + one dead_input debug event (contract added to debuglog.EVENTS: sid/frames/samples/peak/duration_s/device). Files: src/voicectl/daemon.py (constants, tap, session-end verdict, default_source_name helper), src/voicectl/debuglog.py (EVENTS entry). Tests: tests/test_live.py t_dead_input_logging (line once with peak/seconds/device; silent-but-loud, sub-second and zero-frame sessions never log); tests/test_debugwire.py t_dead_input_event (event fields + sid, and loud flow writes NO dead_input) + no-event check in t_debug_live_flow. Check-runner matrix green across all modules; test_activation/test_identity/test_focusgate/test_engine_ready fail identically on HEAD in this container (missing dbus_fast, live session bus, model) — pre-existing, unrelated. Privacy: stderr line is counts+device only; nothing new on disk with debug mode off. Docs: README debug-mode paragraph, DESIGN changelog.

HOST PILOT 2026-12-08 (owner, real desktop): mic muted on the host, armed a session — the DEAD INPUT line logged. First field use confirmed.
<!-- SECTION:NOTES:END -->
