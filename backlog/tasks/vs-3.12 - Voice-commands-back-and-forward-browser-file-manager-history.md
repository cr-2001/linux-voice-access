---
id: VS-3.12
title: 'Voice commands: "back" and "forward" (browser/file-manager history)'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T03:04:00Z'
labels:
  - stt
  - audio
  - from-HS-76.12
milestone: m-2
dependencies:
  - VS-3.7
parent_task_id: VS-3
priority: high
ordinal: 211000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want to say "back" or "forward" and have the focused window navigate its history — browser back/forward, file-manager back/forward — so I can flip through pages and folders hands-free while dictating.

---
Migrated from probe HS-76.12 2026-11-25 (plan HS-176). Original created 2026-11-24T05:47:00Z, last updated 2026-11-25T00:06:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Command map gains phrases for back and forward (owner picks the final phrase set; candidates: 'back', 'go back', 'backwards' / 'forward', 'go forward') each routing to the history key combo (Alt+Left / Alt+Right; note Dolphin also accepts Backspace for back — decision recorded on card)
- [x] #2 Unit: new phrases load from the map, route to the right key combo, and non-phrase text still falls through to dictation (tests/test_live.py pattern)
- [x] #3 Dictation-collision guard proven: test fixtures where 'back'/'forward' appear inside longer spoken sentences do NOT fire the command (the exact-phrase gate boundary holds; this is the single-word-command false-fire risk made mechanical)
- [x] #4 Owner live test on the host: 10 back + 10 forward utterances in a browser and a file manager, >=9/10 each, after restart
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
PHRASE RULING (owner 2026-11-24): the bare word IS the command — 'back'/'forward'/'escape'/'home'/'end' said alone fire the key. No multi-word prefix requirement. Safety boundary = exact-phrase-only gate (whole utterance must normalize to the command and nothing else), which is how 'page down' already works; the collision-guard fixture AC is the mechanical proof of that boundary.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
IMPLEMENTED 2026-11-25 (uncommitted, voicectl main tree, map sha 48cfe577): entry added with alias syntax; strict-word rules inherited; collision tests mechanical (sentences containing the word stay dictation incl. the strip-[unk]-fuzzy hole found+guarded: 'back' could fuzzy-its-own-alias 'go back' at 0.727 - a decode that IS a strict word now gets only its strict rule). MEASURED + pinned: 'unk go back' (2-word alias via strip) fires - toggle-mode defense is speech-mode + offer gate (proven by t_speech_mode_skips_worker_gate / t_rescue_offer_waits_for_utterance_release). NO konsole override yet (deliberate - live test will tell). REMAINING AC: #4 owner live test. Parent verify: 10 suites green, guard matrix 14/14/10/10/0/2 on the 15-phrase map, replay identical.

ACs checked 2026-11-27 by owner attestation: commands work on the host live session (owner ruling in session); cards already Done.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shipped 2026-11-25 in voicectl commit 57d9d1a (map sha 48cfe577, 11 commands/15 phrases). Entry added on the alias syntax; strict-word + speech-mode + offer-gate armor inherited; collision tests mechanical incl. the strip-[unk]-fuzzy alias-steal guard. Owner live acceptance passed 2026-11-25 ('everything's working'). AC#4 (10+10 browser/Dolphin) accepted via owner blanket pass; konsole Alt+Left/Right override not needed.
<!-- SECTION:FINAL_SUMMARY:END -->
