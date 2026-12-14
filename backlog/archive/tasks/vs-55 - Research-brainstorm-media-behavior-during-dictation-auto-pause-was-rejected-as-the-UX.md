---
id: VS-55
title: >-
  Research/brainstorm: media behavior during dictation (auto-pause was rejected
  as the UX)
status: Done
assignee: []
created_date: '2026-11-28T01:54:00Z'
updated_date: '2026-12-10T22:31:00Z'
labels:
  - needs-research
  - from-decision-11
milestone: m-0
dependencies: []
priority: low
ordinal: 265000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling 2026-11-28
The voxtype candidate (auto-pause media via MPRIS at dictation start, resume only what we paused) got: 'I kind of see the idea, but I don't really like what that solution is.' So the PROBLEM stands (media drowns dictation; dictation while music plays is degraded), the shipped-in-voxtype SOLUTION is not wanted. This card is research + brainstorming only, low priority.

## Known implementations / adjacent facts to start from
- voxtype (donor, MIT): src/audio/media.rs:1-14 - MPRIS Pause over session bus before capture, Play after for only-the-players-it-paused (docs/VOXTYPE-MINING.md §5).
- Our own VS-30 (open, LOW): XF86AudioPlay keysym reaches the last-clicked player, not the focused window - shows per-app media targeting is unsolved on this desktop either way.
- Adjacent tools: playerctl (-p per focused app), KDE global media keys, WirePlumber per-application volume ducking (lower media while mic live - no pause semantics at all), Plasma tray showing the media + mic state.
- Owner already rejected candidate #5 (status --follow JSON for panels) with the reason 'Plasma's mic indicator already shows in normal usage' - any solution that ADDS UI surface faces that same bar; prefer invisible behavior or zero behavior.

## Deliverable
Short memo: options table (auto-pause / per-focused-app playerctl / ducking / manual-only / hotword-free heuristics like 'only duck when transcription confidence drops'), each with UX cost, fragility (MPRIS coverage gaps: browsers need flags), and what breaks when the daemon dies mid-pause (music must not stay paused - watchdog question); recommendation; owner decides; implementation card only on approval.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
CLOSED won't-fix by owner ruling 2026-12-10 — the memo is this record. Problem restated: media played through SPEAKERS during a dictation session is captured by the mic and transcribed as speech. Options weighed, each against the owner's standing bar ('prefer invisible behavior or zero behavior'): auto-pause via MPRIS — rejected earlier by owner ('don't really like what that solution is'), fragile (browsers need flags, daemon-death watchdog, per-app targeting unsolved per VS-30); per-focused-app playerctl — same targeting gap; WirePlumber ducking — adds behavior surface for a use case the owner's setup doesn't produce; speaker-echo cancellation — PipeWire/WirePlumber module-echo-cancel makes real AEC one config line, so not exotic, but AEC processing degrades exactly what this product measures: parakeet WER is 0.00 med / 0.086 mean on clean corpus audio and feeding AEC-mangled frames risks that baseline; heuristic confidence-triggered anything — complexity machine for a nonexistent use case. Decision: zero code; the supported configuration is mic + headphones (no speaker->mic path exists). Residual accepted degradation: loud speaker output transcribes as speech; documented in README usage section (one-liner added at close). Escape hatch for a future speaker user, not implemented: WirePlumber echo-cancel or ducking is a user-side config choice, not a daemon feature. DoD left unchecked: no tests/bench/decision-record owed by a card closed with zero implementation.
<!-- SECTION:FINAL_SUMMARY:END -->
