---
id: VS-106
title: Retire the live=false batch transcription mode (C1)
status: To Do
assignee: []
created_date: '2026-12-15T05:48:00Z'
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
- [ ] #1 1. daemon.py has no batch branch: the args.live conditionals (dbg_cfg, parts["live"], wiring, press handler, the 'if args.live else None' fallbacks) and the non-live capture path (CAP_S single-wav budget) are gone; --no-live is removed from argparse
- [ ] #2 2. [ptt].live = false and any leftover live key read fail at startup with a ValueError naming the retirement (same shape as ptt_mode rejecting hold); live = true / key absent stays valid during a deprecation release and the key is then deletable
- [ ] #3 3. Tests that exercised live=False variants (test_live, test_focusgate, test_confirm, test_atspi, inject_main) are deleted for the batch class or rewritten to the live path; no assertion or scenario coverage is lost for live-mode behavior
- [ ] #4 4. README, voicectl.example.toml ([ptt].live block) and the daemon module docstring describe the one mode; DESIGN.md changelog records the decision
- [ ] #5 5. full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions; report the daemon.py line delta
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
