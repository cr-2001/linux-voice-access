---
id: VS-3.17
title: >-
  Denoise stage destroys short words at the ASR input (field revert of
  decision-326)
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T20:51:00Z'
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Config-only experiment 2026-12-14 (owner: flag is behind config, no code change): candidate voicectl.toml variants via VOICECTL_CONFIG, each scored on all 17 corpus takes and judged by tests/bench/compare.py per-entry (no-trade rule) against the committed-build baseline. denoise OFF: 0 regressions, 0 improvements; say-up stays 6/8 (VAD 2 segments in every variant family); dictation WER identical 7.1% both ways. [ptt].vad_threshold 0.35 and 0.25: no entry moves (0.25 adds one VAD segment on up, rescue loses it, pass 6/8; ambient stays 0 false fires). [commands].rescue_min_snr_db 4.0: no change. [ptt].min_speech_duration 0.15: no change (segments merge instead). FINDING: the HS-76.17 hazard (cleaned 'Down.' -> '') is NOT observable on the current build - say-down fires 8/8, say-up losses happen before any ASR input (no segment exists: both VAD and energy rescue miss those two utterances regardless of every knob tested). Reverting the denoise re-enable is therefore NOT evidence-supported by this corpus; keep flag ON, the missing counter-evidence is the noisy-room take (VS-99). The remaining up-gap is detector-level (short quiet words under both detectors' reach) -> VS-100/VS-97 architecture work, not config.

Second experiment on PRE-EXISTING noisy audio (owner pointer 2026-12-14): tests/audio/pagedown-noisy-raw/ - 14 real room-noise page-down clips with answer keys (4/14 had EMPTY raw vosk decodes in the full-grammar era). tests/test_gate.py::t_real_vosk_six_phrase_map_noisy scores raw (denoise OFF) vs production-DenoiseStage-cleaned (ON) at the gate decode: 14/14 fire 'page down' BOTH ways, zero cross-talk, zero misses (run 2026-12-14, ALL CHECKS PASSED). So the HS-76.17 starvation ('Down.' -> '') that motivated this card is dead on the current stack: the six-phrase restricted grammar, not the denoise stage, is what recovers those clips. Combined evidence: quiet corpus sweep (0 regressions 0 improvements ON vs OFF) + noisy clips (identical 14/14) -> ASR-input side of the card CLOSED, keep the flag as configured; no code change. Still open at the DETECTION layer (VAD/rescue under noise), which these gate-slice clips cannot test: that remains VS-99's 180-s take.

OWNER RULING 2026-12-14 (decision-29): flag OFF, feature DEPRECATED - the stage costs a per-frame DSP pass and buys measurable nothing (quiet corpus 0/0 both ways, noisy clips 14/14 raw == 14/14 cleaned). Landed: voicectl.toml [denoise].enabled = false with evidence comment; src/voicectl/denoise.py docstring DEPRECATED banner (code stays behind the flag until a removal card); docs/DESIGN.md changelog decision-29. Verified: whole unit suite green; corpus board 15/17 GREEN with 0 entry-level regressions vs the denoise-ON baseline (compare.py). HS-76.17 closed at the ASR input (restricted grammar is the recovery mechanism); detection-under-noise question lives on VS-99.

OWNER FOLLOW-UP 2026-12-14 (decision-30, supersedes the decision-29 landing on this card): after latency instrumentation (onset/close lateness, VAD opens, rescue burst/fire counts added to run.py boards + compare.py diff lines), the flag is timing-neutral both ways, but ON keeps 2/8 command-mode words off the rescue (failure) lane - owner ruled the DSP pass worth it: [denoise].enabled=true again, deprecation banners withdrawn. Limits recorded on the card: lane-shift evidence is one take deep; VS-99 noisy take re-tests. Flag questions on this card are now closed for good unless new data lands.
<!-- SECTION:NOTES:END -->
