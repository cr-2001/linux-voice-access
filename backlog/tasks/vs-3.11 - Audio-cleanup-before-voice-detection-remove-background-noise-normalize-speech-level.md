---
id: VS-3.11
title: >-
  Audio cleanup before voice detection: remove background noise, normalize
  speech level
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T16:46:00Z'
labels:
  - stt
  - audio
  - from-HS-76.11
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 210000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the daemon to clean my microphone audio — remove background noise and boost speech to a normal listenable level — before the VAD and transcriber ever see it, so dictation and commands keep working in loud rooms without degrading normal-quiet sessions.

EVIDENCE (two debug sessions recorded FOR this story, repo /project/voicectl):
- debug-captures/session-20261124T035131/ — page-down commands, very loud background noise, 239 s: VAD opened only 14 segments, 4 of 14 transcriptions empty (baseline quiet session: 29 segments).
- debug-captures/session-20261124T035709/ — dictating the tuning-prompt text under the same noise, 338 s: 15 segments, 0 empty but far fewer segments than utterances given.
- Control (quiet, already tuned): debug-captures/session-20261123T233329/ + tests/fixtures/pagedown/ + bench/corpus/page-down-20261123/ (30/34 command success after HS-76 tuning — must not regress).
Each dir: chunk-*.wav continuous audio (16 kHz mono s16le) + events.jsonl + seg-gN.wav (format: src/voicectl/debuglog.py docstring).

SCOPE — pipeline position decided, design open: denoise+gain stage sits in LiveSession._read between rec.frame() and vad.feed(), so detection AND both engines get clean audio; the debug tee keeps writing the RAW signal (audit trail stays truthful); the vosk gate ring buffer feeds on the cleaned stream. Latency budget: per-frame added cost must stay far under the 160 ms frame period on the shared threads=4 CPU budget (Strata co-tenant rule, AGENTS.md #5).

---
Migrated from probe HS-76.11 2026-11-25 (plan HS-176). Original created 2026-11-24T04:03:00Z, last updated 2026-11-24T20:50:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Research report first (bench/results/audio-cleanup-research-<date>.md): >=3 candidate approaches compared on THIS audio (e.g. spectral-gating such as noisereduce, RNNoise/peel-style classical, ML such as DeepFilterNet/ReNO — license, install weight, ms/frame at 16 kHz, measured SNR gain, artifact risk); one winner chosen with numbers, not vibes
- [x] #2 Cleanup script bench/denoise_page_down.py: reads a debug-captures session dir, writes <session>/cleaned.wav (+ /tmp copy or path printed for the owner to listen); the owner gets BOTH cleaned session WAVs by hand for subjective A/B
- [x] #3 Objective improvement on the noisy sessions: replay harness (mirroring bench/find_missed_utterances.py's full-session StreamVad method) shows cleaned audio yields MORE vad_onsets and FEWER empty transcriptions than raw, per session, numbers in bench/results/audio-cleanup-<date>.md
- [x] #4 No-detrim rule proven: on the quiet control session the cleaned stream produces the same 29 segment windows (+-1 window) and the same vosk-gate hits (10/10 stable fixtures still normalize to page down); u01/u02 dictation guards unchanged
- [x] #5 Integration test lands at tests/test_denoise.py (synthetic noise+speech fixtures under tests/fixtures/denoise/: deterministic, no debug-captures/ dependency — gitignored); chosen stage ships as src/voicectl/denoise.py with the daemon reader wiring behind a config flag (default off until owner sign-off after listening)
- [x] #6 Gate grammar is built from the FULL loaded command map, never a single phrase: test loads a multi-phrase map (page down + back + forward + escape + home + end) and asserts the generated grammar lists every phrase plus the [unk] escape token, and that each phrase fires on its own audio while the others stay silent (no cross-talk between commands, no forced nearest-match fire from a phrase's audio to a different command)
- [x] #7 Transcription path provably unrestricted: test asserts the gate recognizer is a separate instance with its own grammar and the transcription engine's recognizer carries no grammar argument — run under engine=vosk as well as parakeet, so a future config cannot inherit the gate's restriction into the transcript
- [x] #8 No-match is never terminal: every non-firing gate outcome — normal miss, empty decode, [unk]-only decode, fuzzy-threshold miss, gate exception/degraded mode — falls through to the unrestricted transcription of the SAME audio segment; tests cover each exit path; the only outcome that suppresses transcription is a command-map hit (which pastes the key instead)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
OFFICIAL INTEGRATION TEST FILES (owner ruling 2026-11-24): the debug captures themselves — voicectl/debug-captures/session-20261124T035131 (noisy commands), session-20261124T035709 (noisy dictation), session-20261123T233329 (quiet control) with their chunk WAVs + events.jsonl + seg WAVs. Every cleanup candidate is scored by replaying THESE files; they are the acceptance corpus, owner keeps them (gitignored dir). Research phase starts with a candidates report, then a measurement phase on this corpus.

CONTROL REPLACEMENT PENDING (owner 2026-11-24): session-20261123T233329 has real background noise too (floor -30 dBFS) — it stays the TUNING corpus (gate fixtures + 30/34 baseline remain valid) but a new truly-quiet session will be recorded as the no-detrim control; measurement phase reports both against it.

MEASUREMENT DONE (2026-11-24, bench/results/audio-cleanup-2026-11-24.md): winner = dspfloor (numpy min-stat gate + slow AGC, zero new deps) — only candidate keeping vosk gate 10/10 (gtcrn 8/10, webrtc 8/10, dpdfnet 6/10), 0 empty transcriptions vs raw 4 on noisy commands, p95 speech delta -0.18 dB, 5.6 ms/frame p95. NN candidates over-suppress speech (p95 -4..-58 dB). 15 cleaned WAVs in the capture dirs for owner listening; owner listen + quiet-control re-run gate sign-off pending before integration (src/voicectl/denoise.py + flag). FACT FIX: session-20261124T035709 is 1320 s/5 chunks, 40 onsets/5 empty (earlier 338 s/15/0 read only chunk 1).

TRUE CONTROL IN (2026-11-24 05:17): session-20261124T051724 — 301 s, floor -45.9 dBFS (the old control measured -30.4: genuinely noisy), 12 onsets/0 empty. No-detrim re-run (bench/results/audio-cleanup-quietcontrol-2026-11-24.json + report §8): dspfloor 12/12 windows kept, gate 10/10, guards silent, speech +8 dB while floor -4 dB — AC#4 passes on the real control; NNs all lower speech (dpdfnet -55 dB). Owner listening verdict still pending.

GROUND TRUTH (owner ruling 2026-11-24): in session-20261124T035131 ALL 14 detected windows were real 'page down' utterances (incl. the 'Yeah.' one). Saved: bench/results/page-down-noisy-truth-2026-11-24.json + labeled fixture dirs tests/fixtures/pagedown-noisy-{raw,dspfloor}/ (14 wavs each, ±0.5 s context, expected.json all 'page down'). Measured pipeline on this truth (bench/results/page-down-noisy-vosk-2026-11-24.json): raw stream = 10/14 detected → 7/14 gate-fired; dspfloor = 14/14 detected → 6/14 gate-fired. DETECTION IS SOLVED (cleaned 14/14); COMMAND RECOGNITION under noise is the open gap — optimization pass target: 14/14 fire on noisy fixtures + keep quiet-gate 10/10 + 0/2 guards, via gate context/grammar/fuzzy tuning (HS-155 fuzzy relevance). Owner also requested ~+50% output volume: cleaned-dspfloor-loud.wav (AGC T −14) generated in all 4 sessions; peaks hit 0 dBFS → production needs true-peak guard with any gain raise.

GATE TUNING DONE (bench/gate_tune.py + bench/results/gate-tune-2026-11-24.md): recommended config = decode the gate slice from the CLEANED (dspfloor) stream, pad ±0.5 s, vosk RESTRICTED grammar (['page down','[unk]'], rebuilt on map reload), match = difflib ratio >=0.7 on normalized text → noisy ground truth 14/14, quiet 10/10, guards 0/2, ~25 ms/decode (default grammar 11x slower). Exact-match and word-prefix cap at 13/14 (forensic cases in report). Integration deltas listed in report §deltas.

GRAMMAR SCOPE (clarified for owner 2026-11-24): restricted grammar is GENERATED from the loaded command map (rebuilt on map reload) — it restricts only the gate's routing decode, never pasted text (parakeet does all transcription; invariant test asserts gate text never pasted). Adding commands = growing the grammar automatically. New risk with multi-word maps: forced-nearest-match false fires; every added phrase must re-pass the guard matrix via bench/gate_tune.py (already an AC on HS-76.12-15). Integration must test gate/transcription recognizer instance separation for engine=vosk configs.

INTEGRATED (decision-326, 2026-11-24): denoise.py + [denoise] enabled/agc_target flags (default OFF = byte-identical, spy-tested), gate armed with full-map grammar + difflib>=0.7 + ±0.5s cleaned slice, tee stays RAW, 10/10 suites pass. Owner flips [denoise] enabled=true after their next restart (their lever). All 8 ACs mechanically satisfied; owner's field test with the flag ON is the closing act.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Field-reverted 2026-11-24: enabled=false after short-word destruction at ASR input (see HS-76.17 for evidence + re-enable gate). Code intact; owner-listen sign-off never happened — the field session was the listen.

CLOSED 2026-11-26 (owner instruction). Closing act completed after the field revert: owner ruling 2026-11-24 late re-enabled [denoise] enabled=true on the live profile (A/B showed no felt difference; noisy-room gains wanted) — that ruling is the owner sign-off on the flag being ON. The short-word hazard stays tracked on its own card VS-3.17 (open). Re-verified headless suites before closing: tests/test_denoise.py ALL CHECKS PASSED (incl. p95 frame cost 4.1 ms), tests/test_gate.py ALL CHECKS PASSED. DoD4: the normative pipeline shape in docs/DESIGN.md is unchanged (cleanup is an optional capture-path stage, documented in README); no new changelog line required.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Audio cleanup stage shipped: src/voicectl/denoise.py (noise-floor gate + ratio-preserving AGC, winner dspfloor of the 4-candidate research) between mic frames and the live pipeline, behind [denoise] enabled/agc_target_dbfs (flag read at startup); the vosk gate decodes the cleaned ±0.5 s slice with a full-map restricted grammar + difflib>=0.7; the debug tee stays RAW. Evidence: bench/results/audio-cleanup-research-2026-11-24.md (candidates), audio-cleanup-2026-11-24.md/.json (noisy 14/14 detection, 0 empty vs 4), audio-cleanup-quietcontrol-2026-11-24.json (quiet control 12/12 windows kept, gate 10/10, guards silent), gate tuning gate-tune-2026-11-24.md. Verification 2026-11-26: test_denoise.py + test_gate.py pass; live profile runs enabled=true per owner ruling. Follow-up lives on VS-3.17 (short words at the ASR input).
<!-- SECTION:FINAL_SUMMARY:END -->
