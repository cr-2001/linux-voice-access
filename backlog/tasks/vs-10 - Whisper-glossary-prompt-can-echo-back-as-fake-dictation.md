---
id: VS-10
title: Whisper glossary prompt can echo back as fake dictation
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T17:29:00Z'
labels:
  - stt
  - bug
  - from-HS-157
milestone: m-0
dependencies: []
priority: high
ordinal: 208000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want no path where the daemon pastes text I never said. Evidence 2026-11-24 (page-down tuning sweep): whisper with the bench/glossary.txt prompt occasionally decodes the TAIL OF THE PROMPT ITSELF as transcript text; in the daemon that text is exactly what paste_text would send to the focused app. Today whisper is not the live engine so this is latent, but it becomes live the moment anyone selects whisper with the glossary. Mitigation to evaluate: never feed glossary as initial_prompt (it is echo-prone); per-line matching (initial_prompt is echo-protected per faster-whisper docs) or reject outputs overlapping the prompt; or drop glossary for whisper entirely.

---
Migrated from probe HS-157 2026-11-25 (plan HS-176). Original created 2026-11-24T03:17:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Repro captured + chosen mitigation implemented with a regression test using the recorded echo output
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
OBSOLETED 2026-11-26 by decision-5 (owner ruling): the glossary/initial_prompt lane is retired — [stt].glossary key, Profile plumbing, and the whisper initial_prompt argument removed; whisper stays registered prompt-free. No prompt text can ever reach the decoder, so the echo path does not exist; the echo-filter mitigation (VS-10's chosen fix) is explicitly NOT built — engine-specific output guards rejected. Evidence chain preserved: bench/results/page-down-tuning-2026-11-23.md + openai/whisper#1150 + collabora/WhisperLive#278.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed as obsoleted-by-decision, not fixed: the paste path this bug armed required whisper + a glossary initial_prompt; decision-5 removed both halves of that combination from the codebase (src/voicectl/stt/engines.py, both profile TOMLs). Verification 2026-11-26: no initial_prompt or glossary reference remains under src/voicectl; load_profile ignores a stale glossary key; stt CLI + daemon-wiring tests pass. If a steering mechanism is ever re-benched (hotword transducers are the candidate family), prompt hazards like this one return to scope with it.
<!-- SECTION:FINAL_SUMMARY:END -->
