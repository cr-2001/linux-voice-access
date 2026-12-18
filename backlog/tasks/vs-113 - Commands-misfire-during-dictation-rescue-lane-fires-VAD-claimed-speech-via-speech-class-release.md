---
id: VS-113
title: >-
  Commands misfire during dictation: rescue lane fires VAD-claimed speech via
  speech-class release
status: Done
assignee:
  - '@owner'
created_date: '2026-12-18T01:27:00Z'
updated_date: '2026-12-18T02:32:00Z'
labels:
  - bug
  - regression
  - detection
dependencies: []
priority: high
type: bug
ordinal: 336000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Reproduce (owner host, Fedora 44 KDE Wayland, daemon --debug, toggle mode, engine parakeet, default rescue config energy_rescue=true rescue_min_snr_db=8.0):
1. Arm voice detection and dictate connected sentences into Konsole.
2. A random map command fires mid-dictation: keys go to the focused app (Return, Alt+Right, Ctrl+Tab, Ctrl+s) or the hint overlay opens (show numbers), while the dictation itself still pastes. Nothing in the utterance sounds like the whole command phrase; the owner reports it as random and intermittent.
3. Three debug runs on 2026-12-18 caught 8 fires: debug-captures/session-20261218T011018, T011153, T011320. Every fired candidate carries rescue_burst released_by "utterance".

Expected: no command fires while a dictation utterance is open and its audio is destined for paste.
Actual: 8 fires; every fire window overlaps a dictation utterance's claimed audio.

Evidence (seconds are positions inside that run's chunk-000.wav = session-relative capture):
- T011018 (repeated-sentence dictation of 'I am of a split mind on this'): 'show numbers' fired 4x at 14.86-15.84 s, 26.06-27.36 s, 32.46-33.60 s, 39.98-40.96 s; each burst overlaps the onset region of the following utterance (onsets 15.28, 26.58, 33.04, 40.50 s).
- T011153: 'hit enter' (cmd enter -> Return to konsole) fired at 24.62-26.56 s, inside the single 11.44-27.08 s dictation utterance ending '... the main target of this program is Edge Compute.'
- T011320: 'go forward' (Alt+Right) at 70.22-71.20 s inside 'Before we get into that, I have a bug report.' onset 70.32 s; 'previous tab' (Ctrl+Tab) at 107.02-108.16 s inside 'But ... the previous debug run ...' onset 106.52 s; 'save' (Ctrl+s) at 147.98-148.96 s inside 'And this seems to have led to' onset 146.80 s.

Mechanism (verified in code):
- The only guard against firing on dictation speech is the EnergyRescuer speech-mode latch (rescue.py: latches on a merged loud run >= speech_mode_s, unlatches on SPEECH_MODE_END_S = 1.0 s of sub-floor quiet; daemon wires speech_mode_s = long_after_s = 2.0 s, daemon.py:812). The latch state is frozen at burst close (daemon.py _read_frames_and_queue_segments: pending_speech). Misfire bursts close before the 2.0 s latch trips (held_s 0.0-1.6, all slices 0.98-1.4 s), or after a >= 1.0 s energy dip mid-sentence unlatched it, so the frozen value is False.
- The speech-class release then offers the candidate immediately as soon as the open utterance reaches long_after_s of speech (the VS-100 fast path, commit d032a55, 2026-12-14: comment 'Offer now, back to back, so every command of a run-on burst train fires'). All 8 fires show released_by "utterance". The pre-VS-100 slow path kept the candidate pending until the utterance ENDED, where the emitted-segment overlap ring (_rescue_emitted, RESCUE_SUPPRESS_PRE/POST_S) dropped it as VAD-owned audio; the fast path bypasses that suppression for exactly the audio the VAD claims.
- Gate matching is loose for short slices: multi-word phrases accept a partial decode via difflib >= FUZZY_RATIO 0.7 (plausible 'previous ...' -> 'previous tab' at ratio 0.8, inference - decode text is not logged, privacy), and the single-word strict rule only adds the WORD_SPEECH_MAX_S = 1.3 s length guard, which a 1.14 s burst slice passes ('save').

Fix direction (open, decide with owner): the run-on command train of VS-100 fires inside long open utterances by design, so a blanket no-fire-in-utterance would regress it. Candidates to evaluate: (a) never offer a candidate whose burst overlaps an open VAD utterance UNLESS the decode is strict (exact single-word, or full phrase at ratio 1.0) - dictation onsets mishear fuzzily, clean commands decode exactly; (b) make the latch VAD-backed: while vad.in_utterance() the latch cannot unlatch or be bypassed for non-strict decodes; (c) require a quiet gap >= X before the burst for in-utterance offers (dictation onsets follow >= 1 s of silence; train words follow ~0.2 s). Replay the three captured runs through the production detector to count fires before/after (missed_speech_audit-style).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Replay the three captured runs (chunk-000.wav + events.jsonl) through the production detector to reproduce all 8 fires deterministically. 2. Evaluate the three fix candidates (strict-decode-only in-utterance / VAD-backed latch / pre-burst quiet gap) against the replay + the VS-100 fast-speech bench artifact; pick with owner. 3. Implement the chosen gate change with unit tests over a fake VAD/energy feed. 4. Verify: replay shows 0 fires; VS-100 train score unchanged; full suite green.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Replay verified (container): feeding chunk-000.wav (raw stream) through production EnergyRescuer(min_snr_db=8.0, speech_mode_s=2.0) reproduces every burst window sample-exact vs events.jsonl for all three runs. 011153 trace: latch ON 13.28s; OFF 17.76s because a 7.4 s sub-threshold run (16.80-24.16s, soft connected speech) sits INSIDE the open VAD utterance 11.44-27.08s - 1.0 s of energy-quiet unlatches, and the re-latch (2.0 s merged loud, 0.4 s gap merge) never trips again before the Edge-Compute burst closes 26.56s. So the guard was down from 17.76s to EOF while VAD held the utterance; the misfire burst began 13.7 s after utterance onset. GAP: the speech-class release condition itself requires open_speech_s >= long_after_s (13.7 s of known dictation) yet _offer_rescue consults only the energy-latch frozen at burst close - no live vad.in_utterance()/open_speech_s() check anywhere on the offer path. Coupling (tests/bench/results/vs100-fast-speech-release-2026-12-14.md): all eight fast-train bursts ALSO close with latch False and sit inside one open utterance - a strict live-utterance suppression (owner rule) also blocks the train; per-burst open_speech at close: first ~3 bursts fire before the 2.0 s mark, bursts after onset+2.0 s (page up, next desktop, cycle, overview, new tab) would be suppressed. Fix decision open: F1 strict live-utterance suppress (absolute dictation guarantee, fast-train degrades, score the loss on the train corpus) vs F2 exact-decode-only fire while utterance open (keeps train, blocks fuzzy mishears, not absolute - depends on whether the Edge-Compute decode was exact; 'hit enter' is a registered alias of enter so exactness is possible).

Root cause proven from the captures: the VS-100 speech_class release (d032a55) offered word-class bursts while the utterance was open; the only guard (energy latch) decays mid-speech. Fix: release deleted, in_utterance veto unconditional; open_speech_s seam removed. Decision-36 records the ruling incl. the accepted say-8 6/8 -> 0/8 regression. Regression coverage: tests/test_vs113_misfires.py (capture replay: sample-exact burst fidelity, no in-utterance fire, every in-utterance offer suppressed, no-veto control fires) + a seam-decoy pin in tests/test_rescue.py. say-8 expectations now all-defect; baseline timing counts await owner host --bench re-baseline. Gate: run_tests.sh ALL GREEN (568 passed, manifest 85/85).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Rescue offer gate is now an unconditional veto: while the VAD owns an utterance no energy candidate is offered (VS-100 speech_class release and the StreamVad.open_speech_s seam deleted). Post-pop offers and the emission-overlap suppression are unchanged; the diff is strictly subtractive, so isolated-command dispatch latency (normal-lane emission; rescue floor 0.5 s path) is unchanged by construction and pinned by tests/test_rescue.py timing tests. Verification: the three captured misfire sessions replay through the production pipeline with zero in-utterance fires (23 offers, all suppressed vad_overlap; no-veto control fires every burst) - tests/test_vs113_misfires.py + bench artifact tests/bench/results/vs113-dictation-owns-audio-veto-2026-12-18.md; decision-36 records the ruling incl. the accepted say-8 merged-train regression 6/8 -> 0/8. Full gate run_tests.sh ALL GREEN (568 passed, manifest 85/85). Follow-up: owner host --bench re-baseline of the say-8 placeholder timing counts; capture fixtures are owner-local (organic-session rule) so the replay suite skips with a reason elsewhere.
<!-- SECTION:FINAL_SUMMARY:END -->
