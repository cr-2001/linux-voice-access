---
id: VS-102
title: >-
  Tidy the detection stack: one transcription-class rule, one raw-ring helper,
  stale-path sweep
status: Done
assignee:
  - '@omp'
created_date: '2026-12-15T04:11:00Z'
updated_date: '2026-12-15T05:15:00Z'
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
- [x] #1 1. The 'speech >= long_after_s is transcription-class' predicate exists in exactly one named function, called by vad._pop_dynamic, decide.segment_route, and the daemon offer gate (replacing vad.py:556-562, decide.py:75, daemon.py:1141); every existing test file stays green UNMODIFIED (the behavior-neutral acceptance bar from the research doc)
- [x] #2 2. One test pins all four long_after_s consumers (dynamic hold, rescuer speech-mode latch, segment_route skip, offer-gate release): flipping the knob moves all four together in the fixture; the test fails if any consumer keeps its own copy
- [x] #3 3. The three bounded-raw-ring implementations (vad.py preroll, rescue.py ring, daemon.py LiveSession raw window) are replaced by one shared helper; tests/test_preroll.py, test_rescue.py, test_live.py green unmodified
- [x] #4 4. README.md matches shipped reality: no '(X11)'/zero-privilege-X11 framing (Wayland-primary per decision-13), no rejected engines (moonshine, KWS) presented as current, no 'B3' status line, every path it names exists; ends with a 'last reviewed against decision-N' line
- [x] #5 5. No user-visible string names a nonexistent path: startup logs say tests/bench or scripts paths that exist (daemon.py:2760, 2791, ptt.py:343), voicectl.example.toml debuganalyze line names voicectl.missed_speech_audit; stale docstring bench/ references re-pointed
- [x] #6 6. Dead symbols removed: executors.get_overlay_allowed, executors.get_confirm_enabled, focusgate.GateDownError; ptt.wav_seconds/stt.cli duplicate folded into one helper; full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions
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

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Behavior-neutral consolidation landed. The transcription-class rule now has one home (decide.is_transcription_class) used by vad._pop_dynamic, decide.segment_route and a new LiveSession._speech_class seam (extracted from _read so the consumer is testable); tests/test_detector_rules.py pins boundary behavior, all three consumers routing through the shared function, and the seam's word-class bound (16 checks, deterministic, no skips). src/voicectl/rawring.py replaces the three bounded-raw-ring mechanics (vad preroll, rescue, daemon gate window) while each site keeps its storage/locks/extra rules - the borrowed-buffer design keeps the pinned tests' object layout untouched. Deleted: executors.get_overlay_allowed, executors.get_confirm_enabled, focusgate.GateDownError, the duplicate wav_seconds (single home stt/engines.py). Every user-visible bench/ path string repointed (daemon, ptt, stt cli/engines, vad, all three handler modules) to scripts/ or tests/bench/ with targets verified on disk. README rewritten to shipped reality (Wayland-primary decision-13, toggle-only decision-7, real paths, 85 commands/114 phrases verified against grammar/commands.toml, decision-33 review line). Verification: run_tests --bench ALL GREEN x2, bench gate ACCEPT 0 regressions, pinned tests green UNMODIFIED. Line accounting honestly: deletion findings net -14, tracked src -4, but the shared ring module (+50) and new pin test (+239) are added code - the card trades lines in src/voicectl (+46 net) for one maintenance point; further shrink needs test-visible restructuring, which the behavior-neutral bar forbids.
<!-- SECTION:FINAL_SUMMARY:END -->
