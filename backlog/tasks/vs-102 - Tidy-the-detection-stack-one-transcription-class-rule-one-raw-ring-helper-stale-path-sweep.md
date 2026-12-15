---
id: VS-102
title: >-
  Tidy the detection stack: one transcription-class rule, one raw-ring helper,
  stale-path sweep
status: In Progress
assignee:
  - '@omp'
created_date: '2026-12-15T04:11:00Z'
updated_date: '2026-12-15T04:21:00Z'
labels: []
milestone: m-10
dependencies: []
priority: medium
type: enhancement
ordinal: 325000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the duplicated detection-stack rules and stale artifacts consolidated into single homes, so a future field failure is fixed in one code path instead of three copies. VS-97 findings define the scope (docs/research/vs97-architecture-review.md §3.3.1/§4.4, docs/research/vs97-repo-organization.md F-1, X1, X2, R3, T1). Owner ruling 2026-12-15: this card is behavior-neutral - the rescue lane and denoise stay exactly as they are, and no layer retires here.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 1. The 'speech >= long_after_s is transcription-class' predicate exists in exactly one named function, called by vad._pop_dynamic, decide.segment_route, and the daemon offer gate (replacing vad.py:556-562, decide.py:75, daemon.py:1141); every existing test file stays green UNMODIFIED (the behavior-neutral acceptance bar from the research doc)
- [ ] #2 2. One test pins all four long_after_s consumers (dynamic hold, rescuer speech-mode latch, segment_route skip, offer-gate release): flipping the knob moves all four together in the fixture; the test fails if any consumer keeps its own copy
- [ ] #3 3. The three bounded-raw-ring implementations (vad.py preroll, rescue.py ring, daemon.py LiveSession raw window) are replaced by one shared helper; tests/test_preroll.py, test_rescue.py, test_live.py green unmodified
- [ ] #4 4. README.md matches shipped reality: no '(X11)'/zero-privilege-X11 framing (Wayland-primary per decision-13), no rejected engines (moonshine, KWS) presented as current, no 'B3' status line, every path it names exists; ends with a 'last reviewed against decision-N' line
- [ ] #5 5. No user-visible string names a nonexistent path: startup logs say tests/bench or scripts paths that exist (daemon.py:2760, 2791, ptt.py:343), voicectl.example.toml debuganalyze line names voicectl.missed_speech_audit; stale docstring bench/ references re-pointed
- [ ] #6 6. Dead symbols removed: executors.get_overlay_allowed, executors.get_confirm_enabled, focusgate.GateDownError; ptt.wav_seconds/stt.cli duplicate folded into one helper; full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions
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
Isolated-worktree batch, disjoint file ownership: (1) CoreTidy - vad.py/decide.py/rescue.py/daemon.py: one transcription-class predicate in decide.py imported by all three, shared bounded-ring helper module replacing the three ring copies, new tests/test_detector_rules.py pinning long_after_s consumers, X3 strings inside daemon.py/rescue.py. (2) DocsTidy - README.md rewrite vs DESIGN.md decision-13 reality + voicectl.example.toml debuganalyze line. (3) SweepTidy - ptt.py/atspi.py/debuglog.py/executors.py/focusgate.py/stt/cli.py/stt/engines.py: bench/ docstring refs, dead getters + GateDownError deletion, wav_seconds single home. Parent verifies: git diff review, full run_tests --bench, bench ACCEPT, line-count delta; then board + commit. VS-103 runs after VS-102 lands (same files, no parallel).
<!-- SECTION:PLAN:END -->
