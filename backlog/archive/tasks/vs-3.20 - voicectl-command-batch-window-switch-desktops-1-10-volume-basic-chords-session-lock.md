---
id: VS-3.20
title: >-
  voicectl: command batch - window switch, desktops 1-10, volume, basic chords,
  session lock
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T03:04:00Z'
labels:
  - stt
  - commands
  - from-HS-76.21
milestone: m-2
dependencies: []
parent_task_id: VS-3
priority: medium
ordinal: 235000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the approved Tier A command batch on the map (switch window/cycle, pause-as-play-alias, desktop one..ten, next/previous desktop, mute/volume up/volume down, save/find/new tab, lock) so everyday desktop actions are voice-reachable with zero new code. Owner approval 2026-11-25; close tab + quit EXCLUDED (deferred to the separate Low story - destructive until the system proves stable). All mechanisms ship: keys + kde executors (KGlobalAccel invokeShortcut pattern proven by show overview, voicectl e4ef116). KWin target names source-verified from kwin v6.6.6 src/virtualdesktops.cpp: objectNames 'Switch to Desktop 1..10' (always registered, lines 912-920) and 'Switch to Next Desktop'/'Switch to Previous Desktop' (818-819). Spoken forms use number WORDS because vosk transcribes digits as words. NOTE: 'lock' ships while HS-161 (dictation live on lock screen) stays open - owner ruling, hazard recorded.

---
Migrated from probe HS-76.21 2026-11-25 (plan HS-176). Original created 2026-11-25T04:22:00Z, last updated 2026-11-25T04:48:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Map gains the 20 batch commands (35 total); 'pause' merged as alias of 'play' with the standalone XF86AudioPause entry removed; loader parses with zero phrase collisions; grammar/SHA256SUMS re-blessed
- [x] #2 bench/check_map_vocab.py: 100% of map phrases decodable by vosk small-en; bench/rescue_guard_matrix.py rerun on the grown map: noisy 14/14, quiet 10/10, guards 0/2, no new crosstalk >= 0.7
- [x] #3 All headless test suites green (tests/test_*.py via repo venv); README command-map section updated to the new set
- [x] #4 Owner live drill after daemon restart: cycle, desktop three, previous desktop, mute, volume up, save, lock - each fires on first try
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
IMPLEMENTED 2026-11-25 (subagent MapBatch, verified by Main, UNCOMMITTED — owner commits /project/voicectl): map 16->31 commands / 17->41 phrases (card AC#1 said '35 total' — wrong arithmetic, the map is 31 entries: 11 kept + 20 new, pause surviving as alias). play gains also=[pause], XF86AudioPause entry deleted. New: switch window/cycle (Alt+Tab); desktop one..ten -> kwin/Switch to Desktop N; next/previous desktop (+ desktop next/previous/back aliases); mute/volume up/volume down; save/find/new tab; lock (ksmserver/Lock Session, HS-161 hazard noted in map comment). SHA256SUMS re-blessed (43a2093…), sha256sum -c OK. MAIN VERIFICATION (rerun, not inherited): 13/13 suites rc=0; check_map_vocab 41/41; rescue_guard_matrix HEADLINE noisy 14/14, quiet 10/10, guards 0/2 — unchanged from baseline; 'down'/'volume down' 0.533, 'back'/'desktop back' 0.500. Tests test_grammar/test_commands got minimal map-content expectation updates (12->31, 17->41, pause route -> XF86AudioPlay). FUZZY PROBE (Main, real CommandGate.match, new behavior to watch): truncations resolve by best-ratio — 'volume'->volume up (0.80 tie, map order), 'desktop'->desktop one, 'desktop te'->ten, 'desktop nin'->nine; within-family pairs >=0.7 (desktop numbers pairwise, volume up/down exactly 0.700). Effect: garbled/clipped number-word decodes pick a NEARBY desktop or volume direction; harmless+visible actions, consistent with owner's destructive-deferral ruling. If live drills show wrong-desktop fires, follow-up candidate: family-exact rule in commandgate (no fuzzy slack inside number-word families) — owner call. AC#4 owner drill pending.

ROUND-2 DRILL 2026-11-25: owner tested switch window, pause, volume down, next desktop, previous desktop, find, new tab — all fired as expected. Every new phrase now field-verified at least once; volume down specifically cleared the 0.700 fuzzy-boundary risk vs volume up. Batch commit voicectl 91dcf7c.

ACs checked 2026-11-27 by owner attestation: commands work on the host live session (owner ruling in session); cards already Done.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Tier A batch live on the map: 31 commands / 41 phrases (+24 matchable): switch window/cycle, pause-as-play-alias (now routes the working XF86AudioPlay toggle, replacing XF86AudioPause), desktop one..ten, next/previous desktop + aliases, mute, volume up/down, save, find, new tab, lock. Verified: 13/13 suites, vocab 41/41, guard matrix unchanged (14/14/10/10/0/2, no crosstalk >=0.7 across families), sha blessed 43a20935. Owner live drill 2026-11-25 PASSED 7/7 on first try (cycle, desktop three, previous desktop, mute, volume up, save, lock). Known accepted behavior: within-family fuzzy (clipped 'volume'->up, bare 'desktop'->one) — harmless visible actions, owner drill showed no misfire; escape hatch = gate family-exact rule if ever needed. Untested phrases ride the same mechanisms: switch window, desktop 1/2/4-10, next desktop + aliases, volume down, find, new tab. Daemon restarted with new map by owner.
<!-- SECTION:FINAL_SUMMARY:END -->
