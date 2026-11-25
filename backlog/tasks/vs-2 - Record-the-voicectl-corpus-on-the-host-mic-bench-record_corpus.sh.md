---
id: VS-2
title: Record the voicectl corpus on the host mic (bench/record_corpus.sh)
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - host-check
  - user
  - owner-pending
  - from-HS-HS-61
milestone: m-0
dependencies: []
priority: medium
ordinal: 61000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Record the voice corpus on my mic, so STT ranking scores my vocabulary, not leaderboards.

Legacy STT pending row, deliverable 1 of 2: the owner records the corpus (cd ~/src/voicectl/bench && ./record_corpus.sh, scripted ~25 min, no transcription, expected text auto-fills; the read-aloud long_passage.txt replaced the free monologue per owner). B1 env is built (venv 590 MB in the repo .venv, weights on /offload/voicectl/).

---
Migrated from probe HS-61 2026-11-25 (plan HS-176). Original created 2026-11-08T05:00:00Z, last updated 2026-11-23T02:33:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 bench/corpus/ holds ~20 real utterances (≥5 CLI-vocabulary) plus the read-aloud passage, each with its expected text.
- [x] #2 Nothing is transcribed on the host; the corpus is the input for the in-container bench.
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
state.md pending row 15: voicectl B1: record the corpus on the host mic (`cd ~/src/voicectl/bench && ./record_corpus.sh`, scripted ~25 min); then bench matrix = me
Mechanism: user (mic) → me
Priority medium — S-lane perf/upstream (rule); status To Do — default rule

Plan phase (docs/voice-control-plan.md "Next steps" item 1, the on-box benchmark protocol): 20 of YOUR real utterances (at least 5 CLI-vocabulary) scored on Parakeet TDT int8 (sherpa), Moonshine streaming s/m, whisper turbo-q5_0 and Vosk small — WER on YOUR corpus, RTF med/P95, warm/cold, RAM; rank by your vocabulary, not leaderboards. Protocol additions (mode refinements 2026-11-02): 1-minute continuous dictation (segmented stitch) + the term-heavy set through all tiers, and per-segment partial latency (text lands under 1 s after each speech pause).
B1 env is built per the owner's containment ruling: venv 590 MB in the repo .venv; weights on /offload/voicectl/ (Parakeet TDT v3 int8 641 M, KWS gigaspeech 20 M, Vosk small 68 M, whisper turbo-CT2 1.6 G); imports OK, idempotent rerun 3.5 s; two dead model URLs and a mkdir -p layer-leak trap fixed in setup_env.sh. Corpus = bench/record_corpus.sh (~25 min, no transcription, expected text auto-fills; the read-aloud long_passage.txt replaced the free monologue per owner), then the bench matrix runs in-container against bench/corpus/.
Ranking under the open-weights license rule: Parakeet TDT 0.6B v3 int8 = dictation #1 (42× realtime on Zen5-class, LS-clean ~1–2% WER, ~1.5 GB RAM, CC-BY-4.0), Moonshine v2 streaming = the MIT live-partial tier, whisper.cpp turbo = the ONLY prompt-steerable tier (a persistent glossary prompt of ~100–300 personal terms; Parakeet+vocab is ~5× slower and over-corrects), Vosk small = the closed-grammar command lane.

Split 2026-11-08: the bench matrix is the child (runs in-container against bench/corpus/). Evidence: state.md §Pending on the user row (voicectl B1, 2026-11-05) + §Priority project lanes → STT bullet ("Next = owner records the corpus on the host mic … then the bench matrix runs"); decision-158 (B1 containment ruling).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Owner recorded 18/20 sentences (no read-aloud, no command reps) and ruled 2026-11-23: no further recordings — AC#1 quantity scope-adjusted by owner, transcripts+audio gitignored in bench/corpus/. Bench consumed it in-container (AC#2 held: nothing transcribed on the host). Downstream: HS-61.1 closed same day with the engine ranking (parakeet-unified-en-0.6b wins); DECISION.md written. Recorder bugs found+fixed during recording (stdin/EOF, 3f7186c; resume 3f7186c..d245b7b).
<!-- SECTION:FINAL_SUMMARY:END -->
