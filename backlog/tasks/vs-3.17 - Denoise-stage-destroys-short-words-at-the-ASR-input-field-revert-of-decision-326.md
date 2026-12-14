---
id: VS-3.17
title: >-
  Denoise stage destroys short words at the ASR input (field revert of
  decision-326)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T01:08:00Z'
labels:
  - stt
  - audio
  - hazard
  - from-HS-76.17
milestone: m-10
dependencies:
  - VS-95
parent_task_id: VS-3
priority: high
ordinal: 216000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation to transcribe every word the engine can hear, so no cleanup stage ever eats my speech before the ASR does.

FIELD EVIDENCE 2026-11-24 (owner acceptance sessions, debug-captures/session-20261124T203001): segments g2/g3/g6 opened with real 'down' words (energy-verified 240-280 ms, SNR 11-12 dB) yet parakeet returned empty on all three; replaying the SAME capture window: raw audio -> 'Down.', denoise-cleaned (what the engine actually received) -> '' — 3/3 reproduced, deterministic. The denoise bench (bench/results/audio-cleanup-2026-11-24.md) validated speech retention only on sustained 'page down' phrases; short words were never in the acceptance corpus. [denoise] has been set enabled=false in voicectl.toml (backup kept); code untouched — this card gates re-enabling.

RELATED: denoise also suppresses RMS at the VAD input (decision-326 path), plausibly contributing to the 3/13 VAD misses of bare 'down' (raw VAD replays open them). NOT the cause of the 'up' misses (those fail raw too — separate silero short-word floor problem, energy-gated command lane card to follow).

---
Migrated from probe HS-76.17 2026-11-25 (plan HS-176). Original created 2026-11-24T20:50:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Root-cause which dspfloor component kills short words (noise-gate hang time? AGC attack window? high-pass transient?) with A/B measurement on the three g2/g3/g6 windows + the HS-76.11 noisy corpus
- [ ] #2 Fix candidate passes BOTH: (a) the g2/g3/g6 raw windows transcribe 'Down' after cleanup, (b) the HS-76.11 non-regression holds (quiet control 12/12 windows, gate 10/10, 14/14 noisy detection) — no short-word regression anywhere
- [ ] #3 Re-enable config flip with the fixed stage; owner field session: single-word 'down' x10 -> zero empty transcriptions
- [ ] #4 HS-76.11 acceptance corpus extended: short/bare-word fixtures join the objective replay set permanently (bench script)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
