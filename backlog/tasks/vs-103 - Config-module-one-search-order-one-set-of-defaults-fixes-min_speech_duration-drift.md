---
id: VS-103
title: >-
  Config module: one search order, one set of defaults (fixes
  min_speech_duration drift)
status: Done
assignee:
  - '@omp'
created_date: '2026-12-15T04:12:00Z'
updated_date: '2026-12-15T05:41:00Z'
labels: []
milestone: m-10
dependencies: []
priority: high
type: enhancement
ordinal: 326000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the config-file search order and shipped defaults to live in exactly one place, so every caller reads the same values. Today the same resolution is copy-pasted five times (stt/engines.py:91, ptt.py:178, activation.py:95, daemon.py:1459 + ten accessors, atspi.py:960) and the copies have already drifted: [ptt].min_speech_duration ships 0.10 (ptt.py:61) while daemon fallbacks hard-code 0.25 (daemon.py:320, 2688, 2777, 2872), so config-less callers - the e2e injector - segment speech on a different floor than the daemon (VS-97 finding R1, docs/research/vs97-repo-organization.md §3).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. A voicectl/config.py owns the path search (explicit path, else $VOICECTL_CONFIG, else repo voicectl.toml), table loading, and the default constants; all five call sites import it and their private copies are deleted; _REPO_ROOT exists once
- [x] #2 2. A test pins the drift class: the LiveSession/run-level default floor equals the shipped ptt default (0.10) read from one constant - with no config present, a bare LiveSession segments on the shipped floor; the test fails if any 0.25 literal returns
- [x] #3 3. Explicit/env-pointed config that does not exist raises FileNotFoundError for every reader (engines.py semantics unified across the five, closing the lenient-copy drift); repo-default-missing stays optional - test_engine_ready config cases green unmodified; the lenient-reader pins in test_live/test_activation/test_debugwire/test_paste/test_confirm re-pinned to the unified semantics
- [x] #4 4. activation.py keeps its pynput-free import rule: importing voicectl.activation pulls neither pynput nor the GUI stack (verify by import probe); the shared config module is stdlib-only (tomllib + pathlib)
- [x] #5 5. tests/e2e/lib/inject_main.py resolves its config path through the shared module instead of its mirrored search-order copy; grep of src + tests/e2e finds no hard-coded copies of shipped config defaults (0.10/0.25 floor, 1.0 preroll, 2.0 long_after)
- [x] #6 6. full scripts/run_tests.sh --bench ALL GREEN, bench gate ACCEPT 0 regressions; both kwin stacks unaffected (config reading is stack-independent)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
One task agent (no worktree isolation available - fuse blocked, VS-104 tracks the host fix). Steps: new src/voicectl/config.py (search order, load_table, shipped defaults); migrate the five readers (stt/engines.py load_profile, ptt.py _ptt_table, activation.py _ptt_table keeping its pynput-free rule, daemon.py _config_path + the ten same-shape accessors, atspi.py config block); replace daemon's hard-coded min_speech_duration 0.25 fallbacks with the shipped default constant; _REPO_ROOT single home; e2e inject_main resolves defaults through the shared module; new drift-pin test. Parent verifies: full run_tests --bench + ACCEPT, pynput-free import probe, grep sweep for leftover literals, honest AC accounting.
<!-- SECTION:PLAN:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Single source landed. src/voicectl/config.py (78 lines, stdlib-only): config_path search order, load_table with engines.load_profile's pinned semantics now unified across all five readers (explicit/env-pointed missing raises, repo default optional - the four previously-lenient copies now raise too; six suites' config cases re-pinned accordingly, engine.py's own suite untouched), REPO_ROOT single home, all shipped [ptt] defaults + clamp constants. Readers migrated: engines.load_profile, ptt._ptt_table (DEFAULT_* re-exported so existing importers unchanged), activation._ptt_table (pynput-free import probe green in fresh subprocess), daemon _config_path deleted + ten accessors via load_table, atspi config block, inject_main path resolution. Drift fix: LiveSession ctor defaults (0.25 floor -> DEFAULT_MIN_SPEECH_DURATION 0.10 plus six siblings) and all seven getattr fallback literals in run() now reference config constants; main() catches (ValueError, FileNotFoundError) preserving exit-2. tests/test_config_single_source.py: 13 checks - signature defaults == constants, no 0.25 default literal in src (documented exception: vad.StreamVad keeps sherpa's own 0.25, always passed explicitly by the daemon), search order through both surfaces, pynput-free probe. DESIGN.md changelog line added. Verification: run_tests --bench ALL GREEN + ACCEPT 0 regressions x2, inject_main --dry-run WIRING OK, targeted 14 suites green.
<!-- SECTION:FINAL_SUMMARY:END -->
