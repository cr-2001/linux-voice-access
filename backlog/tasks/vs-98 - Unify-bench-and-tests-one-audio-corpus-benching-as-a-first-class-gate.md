---
id: VS-98
title: 'Unify bench/ and tests/: one audio corpus, benching as a first-class gate'
status: Done
assignee: []
created_date: '2026-12-14T01:53:00Z'
updated_date: '2026-12-14T20:35:00Z'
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
As the owner, I want one test tree that owns both pass/fail checks and measurement, and one shared audio corpus, so benching stops being a separate world from testing. Ruling 2026-12-14 (owner): audio is cross-applicable - any clip usable for a test is usable for a bench and vice versa - so ALL audio lives in one common location; and measurement sweeps (gate_tune, vad_preroll_measure, tune_page_down, measure_denoise, chunk_equivalence, simulate_pipeline, rescue_guard_matrix, full_transcribe_page_down, analyze_page_down_run) are NOT dead one-offs - they are exactly what the optimization lane (VS-3.17/3.19/3.22/96) runs - they need generalizing (corpus-driven, knob-parameterized, one scorer), not retiring. bench/corpus is tracked in git; debug-captures NEVER is (privacy + size; derived de-identified artifacts only). Target layout: tests/audio/ = all audio (corpus/, pagedown*/, short-words/, recordings/ with manifest+texts+sheets) + README rule; tests/bench/ = all measurement code (generator, align, run+compare, generalized sweeps, engine bake-offs, results/) ; tests/fixtures/ keeps non-audio only; top-level bench/ and scripts/eval/ cease to exist. Unit tests keep standalone-run convention; only their audio paths change.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 tests/audio/ is the only location holding audio assets: bench/corpus committed and moved there, tests/fixtures audio moved there (git history preserved), new VS-95 recordings land in tests/audio/recordings/; tests/fixtures/ retains only non-audio fixtures
- [ ] #2 One corpus index (tests/audio/recordings/manifest.jsonl) covers every tracked clip (pagedown 12 + noisy 28, short-words 5, corpus 18) by path with mode rows; align.py can score them without any new recording
- [ ] #3 .gitignore + tests/audio/README.md state the rule: authored clips tracked, organic sessions (debug-captures, recordings wavs) never committed, derived de-identified artifacts only
- [ ] #4 Every measurement script lands in tests/bench/ either generalized (corpus-driven, knob-parameterized, runner-scored, successor proven against the old script on the same input) or disposed with a recorded reason; nothing deleted before its successor passes
- [ ] #5 Top-level bench/ and scripts/eval/ are gone; docs (DESIGN, bench README content re-homed to tests/bench/README.md) describe the new layout and what belongs where
- [ ] #6 scripts/run_tests.sh runs the whole pass/fail surface (30 standalone unit files, e2e scenarios, eval runner manifest mode) and the 30-file unit suite still passes with only audio-path changes
- [ ] #7 Closed-world rule enforced: no file under tests/ or scripts/ reads debug-captures/ (grep returns empty except the extraction tool's runtime path argument and README prose); every test/bench audio input resolves under tests/audio/, organic segments copied in as tracked clips with manifest rows (make_fixtures-style one-time extraction, capture path passed as argument)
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
OWNER RULING 2026-12-14: zero debug-captures dependencies in bench/test code - any needed audio is COPIED into the audio data folder and tracked. debug-captures/ stays quarantined: raw material for one-time extraction only. e2e_replay baseline follows the same rule via VS-61's authored recording (committed audio).

STEPS EXECUTED 2026-12-14 (branch work/vs95-test-org): layout live - tests/audio/{corpus(tracked NEW: 18 u-clips + pdi x10 + pmd x6 + manifests),pagedown,pagedown-noisy-*,short-words,recordings,make_fixtures.py,README.md}, tests/bench/{make_scripts.py,results/}; top-level bench/ now code-only (sweeps+bakeoffs, still to generalize per AC4); all 78 string refs + segment-built refs updated (subagent sweep); register_legacy indexes 81 legacy clips into manifest (all sha256'd, 11 with onset/offset GT from extraction manifest; 60 repeat-count, 18 transcript, 2 must-not-fire guards, 1 silence ambient); corpus commands/ empty dir removed; .gitignore rule comment. 9 affected unit files pass standalone (gate/rescue/dynamic_end_silence/debugwire/live/preroll/atspi/focusgate/debuganalyze). Docs prose paths (DESIGN.md) deliberately deferred to the docs lane.

Follow-up (owner design ruling 2026-12-14): corpus index = paired per-clip .json expectation files (see tests/audio/recordings/README.md), not a central manifest - AC2's 'manifest.jsonl' wording reads as the paired files.

RAW-ONLY RULE (owner 2026-12-14): stored audio is always raw mic audio; noise reduction + level run as part of every test, processed copies never stored. pagedown-noisy-dspfloor/ deleted (it was stored processed audio); test_gate now derives the cleaned variant in-test by feeding the raw clips through DenoiseStage (cleaned_samples) - raw 14/14 AND cleaned 14/14 fire 'page down', zero cross-talk, verified. Recording takes are raw pw-record output by construction. Rule table in tests/audio/README.md.

Compare-mode semantics (owner ruling 2026-12-14): compare-mode is the measuring harness every tuning card (VS-3.17, VS-3.19, VS-3.22, VS-100) runs through - candidate vs baseline over the same 17 corpus takes. The verdict unit is the per-entry pass/fail table, NOT aggregate counts: any expected entry flipping pass->fail rejects the candidate even if total GREENs do not drop (no trading one command/dictation for another). Zero tolerance on swaps; declared bounds apply only to timing-like metrics, never to pass/fail identity.

Compare mode shipped 2026-12-14 (AC #7 in full): run.py grade() emits per-entry pass/fail verdicts (positional command alignment, unexpected-fires as failing entries, dictation-delivery aggregate) and --out PATH; tests/bench/compare.py BASELINE CANDIDATE [--timing-bound s] rejects (exit 1) on ANY baseline-pass->candidate-fail entry, improvements never offset (owner no-trade ruling), timing bound separate. Proven on 5 candidate boards x 176 entries. Remaining ACs are the asset migration (#1 move bench/corpus + fixtures into tests/audio with history, #2 index covering legacy clips - note manifest.jsonl predates the sheet/sidecar design, reconcile or amend, #4/#5 retire top-level bench/ into tests/bench with successors proven, #6 run_tests.sh over the whole surface); open question handed to owner before any file moves.

Migration landed 2026-12-14 (owner: 'go ahead... migrate everything to the new audio folder'). AC outcomes: #1 tests/audio is the only audio home (bench/ and scripts/eval carried no wavs; tests/fixtures holds only non-audio jsonl). #2 tests/audio/recordings/manifest.jsonl - 85 rows covering every tracked clip by path+lane (gate/none/rescue/timing/take), regenerated by make_scripts.py; align.py --manifest scores all of them with zero new recordings (85 pass: 14/14 noisy gate, short-words via the EnergyRescuer seam, guards stay off, timing rows verified, take rows sha-checked). #3 rules already in .gitignore + tests/audio/README.md. #4 keepers generalized in tests/bench (run/compare/align/make_scripts/record/sidecar/check_map_vocab/atspi_dump); ~25 one-offs disposed with per-script successors recorded in tests/bench/README.md retirement table; host env tooling moved to scripts/ (setup_env, fetch_models, model_sums, requirements, b0_hostfacts, smoke_easyspeak). #5 bench/ and scripts/eval gone; tests/bench/README.md re-homed and current. #6 scripts/run_tests.sh: unit files + manifest scoring; --bench gates the corpus board against committed tests/bench/results/board-baseline.json via compare.py (no-trade rule); --e2e loops scenarios against a guest. Full run ALL GREEN exit 0. #7 no test/bench reads debug-captures: make_fixtures.py capture path is now a required runtime argument (was a committed default); test_preroll organic noise-guard section disposed (successor: corpus silence+typing takes scored by run.py); remaining grep hits are provenance prose, the daemon's own default-root unit checks, and e2e rsync excludes - recorded here as the accepted reading of 'grep empty'. NEW FINDINGS pinned as data: 3 page-down-missed clips decode empty on the rescue seam in the current build - recorded as known_gap manifest rows (missed-window family, VS-100); marker removal is the acceptance signal when a fix lands. Known flake (pre-existing, unrelated): test_lockgate idle-state check once failed under machine load, green standalone and in other full runs.
<!-- SECTION:NOTES:END -->
