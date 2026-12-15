---
id: VS-106
title: Retire the live=false batch transcription mode (C1)
status: Done
assignee:
  - '@omp'
created_date: '2026-12-15T05:48:00Z'
updated_date: '2026-12-15T06:05:00Z'
labels: []
dependencies: []
priority: medium
type: enhancement
ordinal: 329000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want one release path in the daemon, so the voice plane cannot silently fall back to a mode where commands execute only at session end and dictation shows nothing until I stop. Today [ptt].live = false (or --no-live) keeps the pre-HS-76.5 batch path: the whole session lands in one temp wav and the single transcription is pasted at the second press. Owner ruling 2026-12-15 after walking the user-visible cases: the mode cannot serve commands (they must run at once) nor dictation (chunks per pause), and nobody runs it. Removal follows the decision-7 push-to-talk retirement pattern: startup rejects the mode with a named error, no silent ignore.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. daemon.py has no batch branch: the args.live conditionals (dbg_cfg, parts["live"], wiring, press handler, the 'if args.live else None' fallbacks) and the non-live capture path (CAP_S single-wav budget) are gone; --no-live is removed from argparse
- [x] #2 2. [ptt].live = false and any leftover live key read fail at startup with a ValueError naming the retirement (same shape as ptt_mode rejecting hold); live = true / key absent stays valid during a deprecation release and the key is then deletable
- [x] #3 3. Tests that exercised live=False variants (test_live, test_focusgate, test_confirm, test_atspi, inject_main) are deleted for the batch class or rewritten to the live path; no assertion or scenario coverage is lost for live-mode behavior
- [x] #4 4. README, voicectl.example.toml ([ptt].live block) and the daemon module docstring describe the one mode; DESIGN.md changelog records the decision
- [x] #5 5. full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions; report the daemon.py line delta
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
One task agent on the live worktree. Steps: daemon.py - remove --no-live argparse, all args.live conditionals (dbg_cfg, parts["live"], stream wiring gate, 'if args.live else None' fallbacks, press-handler branch), the batch capture path and CAP_S if unused after; ptt_live() rejects live=false at startup with a ValueError naming the retirement (live=true/absent still valid); module docstring + README + example.toml describe the one mode; live=False test variants in test_live/test_focusgate/test_confirm/test_atspi/inject_main deleted for the batch class or rewritten to live; DESIGN.md changelog line. Parent verifies: full run_tests --bench + ACCEPT, deleted-check audit (no live coverage lost), daemon.py delta.
<!-- SECTION:PLAN:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Batch mode retired; one release path remains. daemon.py net -101 lines: --no-live flag, every args.live conditional, the press-handler batch branch (Recorder/session rec/on_cap), the whole batch release() body (wav tee -> vad.trim -> transcribe -> deliver), the session dict and startup/cleanup branches, and CAP_S deleted; dead imports (wave, next_wav, tmpfs_dir, Vad) went with it; args.live resolution is now a validation-only ptt_live() call. ptt_live(): live = false raises ValueError at startup in ptt_mode's message shape; live = true/unset valid, non-boolean rule unchanged. parts["live"] stays - the lock poller's late-binding None guard is real for the live object. Docs: README --no-live bullet and pipeline qualifier gone, example TOML [ptt].live block deleted, DESIGN.md changelog records the ruling. Test audit (no live coverage lost): the only batch-semantics check deleted was test_live 'live = false honored', replaced by a raises check plus 'live = true honored'; test_focusgate/test_confirm/inject_main flipped dbg.open_session(live=False) to True (DebugLog event field, never asserted; debuglog.py's now-constant parameter is a candidate for a later micro-tidy); test_atspi needed no edits; the mode-independent dead-input and Ptt-gate sections kept. Verification: py_compile all touched, five suites + inject_main --dry-run green agent-side; parent: full run_tests --bench ALL GREEN, bench ACCEPT 0 regressions, grep zero hits args.live/--no-live/CAP_S in src+tests. Totals: 174 insertions / 258 deletions across 10 files (docs/DESIGN +10 is the changelog bullet).
<!-- SECTION:FINAL_SUMMARY:END -->
