---
id: VS-100
title: >-
  Back-to-back spoken commands merge into one segment: 0 of 8 fire (fast-speech
  segmentation)
status: Done
assignee: []
created_date: '2026-12-14T19:53:00Z'
updated_date: '2026-12-14T22:39:00Z'
labels: []
milestone: m-10
dependencies: []
priority: high
type: bug
ordinal: 323000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want commands spoken one after another at natural fast speed to register as separate commands, so that I do not have to pause unnaturally between every voice command. Recorded reality (say-8-commands-as-fast-as-possible, 2026-12-14): eight commands with natural gaps became ONE VAD segment; the speech-mode guard sent the ~9 s span to dictation; 0 commands fired and the whole string pasted as text. Compromise ceiling is expected and acceptable: at the fast end there may be no way to reconcile the command lane and dictation past a certain point, so the card may close with only a documented fraction of the eight firing. What is NOT acceptable: any trade — a config that registers more of these commands by breaking one already-correct command or dictation entry elsewhere in the corpus (owner ruling 2026-12-14; compare-mode semantics on VS-98).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. Reproduction pinned: the take scores 0 commands / 1 paste on the baseline scoreboard (VS-95 note 2026-12-14); candidate configs run through tests/bench/run.py offline, no VM
- [x] #2 2. The tuning space is explored and each experiment recorded on this card with its full-corpus score: end-silence policy (static + dynamic short/long windows), min-speech floor, preroll, rescue behavior for back-to-back bursts
- [x] #3 3. No-trade rule holds for the chosen config: every expected entry of the other 16 takes keeps its baseline pass/fail verdict, per entry, not per count (diff against the committed baseline scoreboard)
- [x] #4 4. The take's accepted outcome (possibly N/8 with N<8) is ruled by the owner and encoded in the sidecar's expectation entries plus a defect/notes line stating the ceiling
- [x] #5 5. The chosen config's full-corpus scoreboard is re-run green (except the known say-up-eight-times entry owned by VS-3.17) and the numbers cited on this card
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
2026-12-14 fix SHIPPED to tree (uncommitted): speech-class release in the rescue offer gate (board decision-31, DESIGN decision-32, report tests/bench/results/vs100-fast-speech-release-2026-12-14.md). Anatomy: all 8 bursts close+gate-match individually but in_utterance veto (True 3.36s->EOF) + offer floor (cadence 0.64-0.8s < hold, 7 replacements) block every offer; flush segment (5.94s) is gate-skipped to dictation (paste unchanged). Experiments on this card: (a) tuning-space sweep of end-silence/preroll/min-speech - already mapped by VS-96 frame work, merging gaps <0.5s is physical, no window config splits it without breaking other takes (rejected); (b) router phrase-split - rejected, decode is 8 DIFFERENT phrases, trap-sentence take exists to fail that matcher; (c) ADOPTED: offer word-class bursts once the open utterance holds >= long_after_s (emission gate-skipped forever, veto/floor protect nothing). Result 0/8 -> 6/8 (down/up miss: closed pre-release, single pending slot); 176/176 entries verdict-identical, ambient silent, compare ACCEPT x2 + parent re-run; run_tests --bench ALL GREEN with the 0.5 floor config in the same tree. Bug caught pre-ship: unmeasurable-span fallback was inf, which PASSES >= long_after_s - pinned t_rescue_offer_waits_for_utterance_release failed, sentinel fixed to -1.0 (fail-closed). AC#4 OPEN pending owner: rule 6/8 as the accepted ceiling (or push multi-slot pending) and encode in the sidecar with the defect line.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Fast back-to-back commands fire as separate commands: the rescue lane now releases word-class bursts once the open utterance is transcription-class (decision-31), 0/8 -> 6/8 on the stress take; owner ruled 6/8 the accepted ceiling (2026-12-14) and it is encoded in the sidecar (six expected command entries + 'down'/'up' defect entries), take GREEN, baseline re-baked (board 16/17), compare ACCEPT 0 regressions 6 improvements, run_tests --bench ALL GREEN. Remaining lever if ever chased: multi-slot pending for the two leading short words.
<!-- SECTION:FINAL_SUMMARY:END -->
