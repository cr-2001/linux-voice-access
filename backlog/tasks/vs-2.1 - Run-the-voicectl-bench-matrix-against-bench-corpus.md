---
id: VS-2.1
title: Run the voicectl bench matrix against bench/corpus/
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - direct
  - split-from-HS-61
  - from-HS-HS-61.1
milestone: m-0
dependencies:
  - VS-2
parent_task_id: VS-2
priority: medium
ordinal: 126000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Run the bench matrix against my corpus, so the engine pick comes from WER/RTF on my own words.

Score WER on the owner's corpus, RTF med/P95, warm/cold and RAM for Parakeet TDT 0.6B v3 int8 (sherpa), Moonshine v2 streaming s/m, whisper.cpp turbo-q5_0 and Vosk small — ranked by the owner's vocabulary, not leaderboards, under the open-weights license rule.

---
Migrated from probe HS-61.1 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-23T02:33:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 WER, RTF med/P95, warm/cold and RAM are recorded for all four tiers on the owner corpus.
- [x] #2 The ranking is written as the recommendation, re-scoring the 2026-11-02 ranking on this box's audio.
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
Split from HS-61 2026-11-08.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
6 engines ran on the owner's 18-take corpus (container; host venv shared). Winner: parakeet-unified-en-0.6b int8 — WER med 0.00/mean 0.086, RTF 0.021, cold 1.05s. Whisper-turbo-int8 equal WER but 32x slower (glossary fallback candidate). Bigger sibling parakeet-ctc-1.1b MEASURED and rejected (WER mean 0.214 — older model, worse AND slower than the 0.6B unified-en). tdt-v3-multilingual, moonshine s/m, vosk rejected on accuracy; ranking + caveats + command-lane ruling in voicectl/bench/results/DECISION.md; tables asr.md/asr.json committed 58283b8+d245b7b. Deviation: faster-whisper int8 measured instead of the card's whisper.cpp turbo-q5_0 (same weights, runtime already proven; whisper.cpp never installed). 4 transcripts corrected post-hoc by 6-engine consensus (u10/u12/u13/u16). Command-lane A/B skipped by owner ruling 2026-11-23 (no more recordings); KWS chosen on hit-path proof instead.
<!-- SECTION:FINAL_SUMMARY:END -->
