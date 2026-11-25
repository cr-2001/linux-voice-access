---
id: VS-3.4
title: >-
  Run the ASR engine tiers behind one transcribe() boundary (Parakeet int8,
  Moonshine streaming, whisper.cpp)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - direct
  - split-from-HS-76
  - from-HS-HS-76.4
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: medium
ordinal: 137000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want one transcribe() boundary so engine swaps follow the bench, not rewrites.

Post-B1 scope (decision-322, DECISION.md): registry of CPU-only adapters behind one call — parakeet-unified-en-0.6b int8 (tier-1 dictation, default), faster-whisper turbo int8 (optional glossary pass), Vosk small (cheap lane, kept for completeness). KWS command adapter arrives with HS-76.2; the moonshine-streaming and whisper.cpp tiers this card named pre-bench are dropped/replaced. Thread pinning via sched_setaffinity/taskset so dictation never fights Strata for cores. Streaming partials later attach as a second entry point on this same registry (unified-en is a non-streaming export — the streaming lane is a future model pick, not a rewrite).

---
Migrated from probe HS-76.4 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-23T02:57:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 One transcribe(wav)→text boundary serves all tiers, switchable per profile, with the threads pinned via AllowedCPUs/taskset.
- [x] #2 Full stack stays ~3 GB resident and off the GPU while Strata is loaded.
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
Split from HS-76 2026-11-08.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
src/voicectl/stt/ shipped (voicectl b9a93f6 + DESIGN.md e22f2b3): one get_engine(profile).transcribe(wav|raw16k)->text boundary; registry parakeet(default)/whisper(glossary, air-gap, vad_filter)/vosk; voicectl.toml [stt] profiles with cpus pinning (sched_setaffinity + OMP before load); resident cache; 16k enforced. Owner host test 2026-11-23 with Strata loaded: pinned --pin 8-15 run, 2 files correct in ~2s, RSS 866 MiB (AC#2 ~3GB budget, GPU untouched — provider=cpu everywhere). Container-side: vosk+whisper tiers exercised, non-16k ValueError, affinity verified. DoD#1 n/a: no host file changes (owner ran CLI directly). KWS adapter deferred to HS-76.2 per re-scoped card.
<!-- SECTION:FINAL_SUMMARY:END -->
