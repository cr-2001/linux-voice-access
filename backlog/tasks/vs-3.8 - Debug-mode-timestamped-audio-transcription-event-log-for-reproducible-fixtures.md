---
id: VS-3.8
title: >-
  Debug mode: timestamped audio + transcription event log for reproducible
  fixtures
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - from-HS-HS-76.8
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 199000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want an opt-in debug mode that saves every captured clip to a debug directory with timestamps, alongside a matching transcription-event log (segment start/end, preroll applied, transcript text, deliver routing decision: command hit / dictation paste, focus app class), so failures like the dropped 'page' (HS-76.7) become reproducible integration fixtures instead of anecdotes. This is a deliberate, flag-gated exception to the never-persist-transcripts privacy invariant: default OFF, no flag = today's byte-identical behavior; debug files live in a dedicated gitignored directory (voicectl/debug-captures/ or XDG) with a documented retention/cleanup rule. Saved WAVs feed the real-corpus integration-test mechanism already proven in test_live.py (owner-utterance u01/u02 corpus): each bad capture becomes a regression test for the exact failure.

---
Migrated from probe HS-76.8 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated 2026-11-25T06:11:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 CLI flag --debug (and [debug] config table): when off, zero behavior change, proven by existing suites; when on: one WAV per segment (named with start timestamp) + JSONL event log with the fields above, transcript bytes appear ONLY in the debug log
- [x] #2 One captured-bad-utterance WAV becomes a test_live.py-style fixture proving its fix, as the first dogfood (HS-76.7 acceptance uses this)
- [x] #3 README documents the mode, its privacy tradeoff, storage location, and cleanup command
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
1. New src/voicectl/debuglog.py DebugLog(enabled=False -> no-op): when on writes debug-captures/<session-YYYYMMDD-HHMMSS>/: (a) CONTINUOUS capture audio - every raw frame tee-written from _read to chunked WAVs session-*.wav (default chunk 300 s, header patched at chunk close, crash loses at most the open chunk) - the WHOLE session stream incl. everything VAD never fired on (missed-audio corpus is the point); (b) engine-input segment WAVs seg-*.wav (exact samples handed to transcribe(), differ from session slice by VAD padding/preroll); (c) events.jsonl flushed-per-line, ids s7-g3, positions as SAMPLE OFFSETS into the continuous file: session_open(+config snapshot: engine, end_silence_s, preroll, thresholds, frame size), vad_onset/vad_offset(state transitions incl. trailing-silence counter + why emitted or not), segment_emit(start_sample,end_sample,pad_applied), recorder_eof(frame_count), transcribe(latency_ms,text_len,text), deliver(route,cmd action/target/app,error), worker_died(exc) via try/finally, session_close. 2. Analysis entry point python -m voicectl.debuglog analyze <session-dir>: RMS envelope (20 ms windows) over session WAVs -> sustained-peak intervals (duration+level) DIFFED against vad_onset/offset events, printed as a table + envelope CSV export; owner lives in a quiet room so sustained peaks = speech: 'peak with no onset' = missed detection, quantified. Stdlib-only (array/wave), agent-analyzable output. 3. Wire seams daemon.py/LiveSession: tee at _read frames; dbg kwarg seam like paste/emit; make_deliver + non-live path same events. 4. Retention: NO aggressive cleanup, no disk warnings (owner ruling 2026-11-23): --clean-days exists but manual-only; recordings are candidates for permanent integration fixtures - promote-by-copy into tests/ fixtures, never auto-delete. 5. Privacy: off = zero change (5 suites prove byte-identical); on = whole-session audio incl. non-utterances, README states it; transcript bytes stay out of stderr. 6. Tests tests/test_debuglog.py: off = no dir; on(tmp) = chunk rotation, crash sim keeps prior chunk valid, session audio contains frames outside emitted segments (missed-audio proof), sample-offset slice == emitted segment, near-threshold synthetic utterance logs onset/offset transitions, forced worker death logs worker_died; analyze: synthetic session with one injected loud block + no vad event -> peak-vs-event diff names it. 7. README: modes, privacy, size math (~115 MB/h continuous), analyze workflow, manual cleanup.

8. Peak semantics (owner clarification 2026-11-23): a sustained peak with no vad_onset is a CANDIDATE missed-speech clue, not a verdict - bumps, keyboard and notification sounds also produce sustained peaks even in the quiet room. Workflow: analyze ranks candidates by duration/level, human confirms by listening to the sliced window, confirmed misses get promoted to fixtures.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
EVIDENCE 2026-11-25: two field debug sessions (session-20261125T053548/T055023) diagnosed the overview typing bug to root cause from events.jsonl alone — route, probe outcome and focused class all in the log, exactly the card's purpose. debug-captures WAVs underpin test_gate fixtures + bench/rescue_guard_matrix. README documents --debug, privacy tradeoff, debug-captures/ location, retention.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Opt-in --debug / [debug] mode: session dir under debug-captures/ with continuous chunk WAVs + per-segment WAVs + events.jsonl (vad/emit/transcribe/deliver with route, cmd, app class). Default off = byte-identical behavior (suite-proven). The capture-to-fixture loop is proven end to end: today's phantom-method and XSendEvent root causes were read out of field captures without reproducing.
<!-- SECTION:FINAL_SUMMARY:END -->
