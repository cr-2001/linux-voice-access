---
id: VS-98
title: 'Unify bench/ and tests/: one audio corpus, benching as a first-class gate'
status: To Do
assignee: []
created_date: '2026-12-14T01:53:00Z'
labels: []
milestone: m-10
dependencies:
  - VS-95
priority: medium
type: enhancement
ordinal: 321000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the split between bench/ and tests/ resolved, so measurement is part of the test system instead of a pile of one-off scripts beside it. History: bench/ was born as the model bake-off kit (B1 engine selection era); today it mixes three different things: (a) legitimate engine bake-off tools (bench_asr, bench_grammar_ab, bench_number_words, fetch_models, model_sums), (b) durable measurement machinery duplicated near tests (floor-relative detector in find_missed_utterances vs VS-11 debuganalyze work, WER scoring in bench_asr, fixture builder make_gate_fixtures writing into tests/fixtures), and (c) ~12 historical one-off scorers for decisions already recorded (analyze_page_down_run, denoise_page_down, full_transcribe_page_down, measure_denoise, tune_page_down, gate_tune, simulate_pipeline, chunk_equivalence, vad_preroll_measure, rescue_guard_matrix, probe_gate). Also untracked: bench/corpus (18 authored utterances with transcripts, 4.5 MB) should be tracked; debug-captures (1.1 GB organic sessions) must stay out of git (privacy + size) with derived, de-identified artifacts committed instead. Existing GOOD recordings to register rather than re-record: pagedown 12+28 clips with expected.json, short-words 5 with expected.json, bench/corpus 18 with transcript text - they join the VS-95 manifest by path (unit tests keep their self-contained fixture dirs; the manifest indexes without moving).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 One corpus index: bench/eval/manifest.jsonl carries rows referencing every tracked real-speech clip (pagedown, pagedown-noisy, short-words, bench/corpus) by path; unit tests still pass standalone with fixtures where they are
- [ ] #2 bench/corpus wavs + transcripts committed to git; debug-captures and bench/eval/wavs stay ignored; .gitignore documents the rule: authored clips tracked, organic sessions never
- [ ] #3 Every one-off scorer in bench/ is dispositioned in writing on this card: absorbed (which runner feature replaces it), bake-off (stays), or retired (deleted after its finding is cited in bench/results/ or docs); no script is deleted before its replacement demonstrably covers it (the VS-95 runner)
- [ ] #4 The surviving bench/ top level reads as: bake-off kit + results/ + eval corpus + README explaining what belongs where; tests/ stays pass/fail only
- [ ] #5 A single command (scripts/run_tests.sh) runs the full pass/fail surface: 30 standalone unit files, the e2e scenario set, and the eval runner in manifest mode - the fd2/pytest-tree quirk contained, not hidden
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
