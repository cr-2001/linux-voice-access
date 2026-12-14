---
id: VS-100
title: >-
  Back-to-back spoken commands merge into one segment: 0 of 8 fire (fast-speech
  segmentation)
status: To Do
assignee: []
created_date: '2026-12-14T19:53:00Z'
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
- [ ] #1 1. Reproduction pinned: the take scores 0 commands / 1 paste on the baseline scoreboard (VS-95 note 2026-12-14); candidate configs run through tests/bench/run.py offline, no VM
- [ ] #2 2. The tuning space is explored and each experiment recorded on this card with its full-corpus score: end-silence policy (static + dynamic short/long windows), min-speech floor, preroll, rescue behavior for back-to-back bursts
- [ ] #3 3. No-trade rule holds for the chosen config: every expected entry of the other 16 takes keeps its baseline pass/fail verdict, per entry, not per count (diff against the committed baseline scoreboard)
- [ ] #4 4. The take's accepted outcome (possibly N/8 with N<8) is ruled by the owner and encoded in the sidecar's expectation entries plus a defect/notes line stating the ceiling
- [ ] #5 5. The chosen config's full-corpus scoreboard is re-run green (except the known say-up-eight-times entry owned by VS-3.17) and the numbers cited on this card
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
