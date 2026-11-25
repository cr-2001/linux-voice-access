---
id: VS-3.18
title: 'Energy-rescue command lane: map words fire on bursts the VAD never claims'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - commands
  - from-HS-HS-76.18
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 217000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want single-word commands to fire even when the speech detector misses the utterance entirely, so 'down'/'up' work as reliably as the audio allows.

PROVEN FEASIBILITY 2026-11-24: the 11 'up' windows the live VAD never opened (silero misses 100-200 ms words at threshold 0.1 too - probe numbers on HS-76.7) decode as 'up' 11/11 through the existing vosk restricted-grammar gate. Mechanism: energy bursts (floor-relative RMS) that no VAD segment claims within ~300 ms are fed to the gate decode; a map-phrase match (+0.7 fuzzy, gate_tune rule) fires the command; anything else is DROPPED with a count-only debug event - rescue never transcribes, never pastes, never persists audio. Map gains 'down'/'up' entries (targets = page down/page up); full alias mechanism stays HS-77.5. Guard matrix rerun mandatory with the 8-phrase map (crosstalk page-down vs down).

---
Migrated from probe HS-76.18 2026-11-25 (plan HS-176). Original created 2026-11-24T21:11:00Z, last updated 2026-11-25T03:54:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 EnergyCatcher class (floor-tracking, floor+8 dB burst, 250 ms close, <=2.5 s, overlap-suppressed against emitted VAD segments within 300 ms) integrated in LiveSession._read reader loop; rescue payloads ride the existing queue with a rescue flag; worker path = gate decode only -> command route or drop
- [x] #2 Config [commands] energy_rescue (default true) + rescue_min_snr_db (default 8.0, clamp 4-16); rescue OFF = byte-identical today
- [x] #3 tests/test_rescue.py: synthetic state machine (open/drop/suppression/no-transcribe) + REAL vosk decode of 4 checked-in short-word fixtures (4 of the 11 missed 'up' windows) firing 'up' + silence guard firing nothing + 'page down' window never double-fires (VAD-claimed => rescue suppressed)
- [x] #4 Map: 'down' -> page down target, 'up' -> page up target added to grammar/commands.toml; bench/gate_tune guard matrix rerun: noisy 14/14, quiet 10/10, guards 0/2 on the 8-phrase map; crosstalk reported not tuned away
- [x] #5 Owner host acceptance: 'up' x10 and 'down' x10 toggle mode -> >=9/10 command fires each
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
Implementation 2026-11-24 (uncommitted tree): rescue.py EnergyRescuer + daemon wiring ([commands] energy_rescue default TRUE, rescue_min_snr_db 8.0) + map down/up (sha 04b825838905, 8 commands) + fixtures short-words/4ups+silence + test_rescue + bench/rescue_guard_matrix.py. Parent verification: all 8 suites PASS (test_debugwire head-tolerance made preroll-aware by preroll-lane owner — pre-existing gap from the preroll batch, bracket semantics kept); guard matrix reproduced 14/14 / 10/10 / 0/2; crosstalk down=0.615<0.7 cannot steal 'page down'; real vosk 4/4 fixtures decode 'up'; live [commands] resolves (True, 8.0) - restart-only rollout. Owner acceptance 'up'x10 'down'x10 >=9/10 each PENDING.

OWNER FIELD TEST 2026-11-24 21:41-21:44 FAILED, fixed same evening (events.jsonl forensics). Bug 1 double-fire: every 'down' scrolled twice — rescue fires ~0.5 s BEFORE the VAD segment closes, suppression only checked already-emitted segments, gate path re-matched and pasted again (10/10 utterances, 16 events in 42 s session). Bug 2 sentence hijack: single words in the closed grammar are attractors - '[unk] down [unk]' UNK-strips to 'down' and matches 1.0 (T214322: every utterance command, zero transcribes). FIX (uncommitted): (F1) delivered-audio ledger _rescue_delivered + worker skip of word-length segments over delivered audio (segment_skip debug event); (F2) CommandGate.WORD_SPEECH_MAX_S=1.3s - single-word phrases match only word-length speech (speech_s threaded through gate.text; payload 4-tuple carries raw bounds); (F3) single-word strict match (decode==word exactly, no unk neighbours, no fuzzy; multi-word fuzzy untouched - test_gate 'a scape->escape' contract updated to strict). PROOF: all 9 suites green; guard matrix still 14/14/10/10/0/2; FULL-PIPELINE REPLAY of the owner's exact audio (DenoiseStage+VAD+real gate+rescue): T214322 10 commands/9 segment-skips/0 double-fires, T214131 words fire once + 'Test, test' + 'Down, down.' still transcribe, T203048 12 'up' words fire. RESIDUAL RISK (reported to owner): short phrases that ARE mostly the word ('scroll down' with clean pause) can still fire - burst <=1.3 s + exact decode; accepted trial risk, acceptance drill measures it. Daemon currently stopped (owner).

SPEECH-MODE RULE (owner design, 2nd field bug T220323: mid-sentence 'open console' opened konsole x2, sentence eaten): toggle mode now turns command detection off in transcription mode — (1) worker skips the gate for any segment whose speech >= long_after_s 2.0 s (segment_skip reason=speech_mode), it transcribes; (2) EnergyRescuer speech-run latch: loud frames merged <0.4 s gaps, run >=2.0 s -> in_speech_mode, rescue candidates dropped (rescue_suppress reason=speech_mode) until 1.0 s quiet. hold mode byte-identical. PARENT VERIFY: 9 suites green, guard matrix 14/14/10/10/0/2, TOGGLE replay of T220323: double-fires gone, 8 long segments gate-skipped+transcribed, 12 mid-speech candidates dropped, 10 transcribes survive; drills unaffected T214322 10/10, T203048 12/12. Residual: burst arriving right at an unlatched seam between sentences can still fire once (decode must be the exact phrase; closed-grammar attractor cost, owner aware). UNCOMMITTED on work/stt-rescue-2026-11-24 atop 652def8; owner acceptance: restart, mid-sentence 'open console' test + word drill.

OFFER-GATE (3rd field bug T223653: mid-sentence 'open console' + phantom 'page down' fired; sentence survived via speech_mode): rescue candidates now HELD after close, offered only when floor RESCUE_OFFER_DELAY_S=1.0s passed AND StreamVad.in_utterance() False (detector not mid-utterance AND no dynamic-hold pending emission) — 'pipeline released the audio', owner's 'until the sentence is over'. Fixed-timer version PROVED INSUFFICIENT by replay (held segments emit speech_end+1.5-2.5s > any short timer). Frozen speech-mode latch flag at close (latch would unlatch during hold). Pending replaced by newer burst = count-only. PARENT VERIFY: 9 suites green x2 runs, guard matrix intact, ACCEPTANCE REPLAY of T223653: 9 drill words fire once, zero open-console/page-down, 10.8s sentence transcribed; T214322 10/10 no doubles. Latency: normal (VAD-claimed) words unchanged (~0.5-0.7s gate route); true-miss backstop words ~1.25s+. Floor tuning to ~0.4s deferred as separate change (interacts with replaced-path tests). UNCOMMITTED atop 652def8; owner acceptance: restart, mid-sentence 'open console' in a long sentence + word drills.

COMMITTED 451049d on work/stt-rescue-2026-11-24 (atop snapshot 652def8): speech-mode suppression + rescue offer gate + held_s/released_by event evidence (rescue_burst now fires at offer with hold evidence, both outcomes; 10 suites green, guard matrix intact, replay + owner live verified). Owner acceptance: PASSED live 23:04-23:09 (mid-sentence open console x3 clean, standalone instant via gate). Floor audit spun off as HS-76.19 (needs 2-3 more owner sessions with held_s). Remaining to close 76.18: owner call on merging branch to main + board-commit of these records.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Energy-rescue command lane live: EnergyRescuer taps raw pre-denoise frames, fires VAD-missed short words (up/down) through the vosk gate only, never transcribes or pastes. Verified: 10 suites green; guard matrix 14/14 noisy, 10/10 quiet, 0/2 guards, no down/page-down crosstalk (0.615<0.7); rescue fires on 4/4 real VAD-missed fixtures; owner live acceptance PASSED 23:04-23:09 (12/12 command-route deliveries in T230420, rescue fired up+down; 9 command / 8 paste in T230643, zero double-fires). On main via 652def8+451049d. Trial default energy_rescue=true; rollback = set false + restart (byte-identical pre-rescue). Residual: 1.0 s offer floor audits on HS-76.19; short-word denoise damage owned by HS-76.17. DoD#1 n/a (container-direct work, no outbox script); DoD#3 recorded as decision-330.
<!-- SECTION:FINAL_SUMMARY:END -->
