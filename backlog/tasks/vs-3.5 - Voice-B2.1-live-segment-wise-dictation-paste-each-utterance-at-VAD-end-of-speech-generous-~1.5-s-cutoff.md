---
id: VS-3.5
title: >-
  Voice B2.1: live segment-wise dictation - paste each utterance at VAD
  end-of-speech (generous ~1.5 s cutoff)
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-76.5
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 192000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want toggle-mode dictation to transcribe and paste each utterance the moment I finish speaking (Silero VAD end-of-speech, ~1.5 s silence cutoff, configurable), so that I can dictate long multi-sentence sessions with pauses and without key presses, closing the session with a second keypress. Today text lands only at release/un-toggle. Endpointing budget: Soniox production default 2000 ms max-endpoint-delay; conversational endpointers use ~800 ms (too eager for dictation) - default 1.5 s, tunable 0.8-3.0 s via [ptt] end_silence_s; [ptt] live = true is the new default for hold and toggle alike; release/flush finalizes the partial tail.

---
Migrated from probe HS-76.5 2026-11-25 (plan HS-176). Original created 2026-11-23T05:11:00Z, last updated 2026-11-23T07:13:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Toggle: press key, speak sentence, stop talking ~1.5 s -> text is pasted WITHOUT any keypress; speak again -> next segment appends; press key again -> session closes with any partial tail flushed and pasted
- [x] #2 Hold mode still pastes on release (live segments already pasted are not duplicated at release)
- [x] #3 [ptt] end_silence_s = 0.8..3.0 changes the cutoff; default 1.5; live = false reproduces today's release-only behavior exactly
- [x] #4 Synthetic test: fake PCM stream + stub engine + stub paste proves ordering, cutoff timing, tail flush; py_compile clean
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
capture.py: Recorder gains a stdout-pipe stream mode (pw-record -> PCM frames, no tmpfs wav in live mode)

vad.py: streaming feed() that yields completed segments on >= end_silence_s trailing silence, plus flush() for the tail

daemon.py: LiveSession state machine (capture->vad->queue->engine->paste worker, single worker keeps order), driven by existing ptt callbacks; config [ptt] live/end_silence_s

voicectl.toml.example + README: document live mode defaults
<!-- SECTION:PLAN:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-25T22:21:00Z

---

Implemented, voicectl 9fe509b: [ptt] live=true default; StreamVad segment on end_silence_s (default 1.5 s, clamp 0.8-3.0); single worker transcribe+paste in order with trailing joining space; stop press flushes mid-sentence tail; live=false + --no-live keeps old path. Toggle press/press verified against the existing auto-repeat gate (report wording about hold semantics was a mischaracterization; wiring is press-open/press-close). Synthetic suite tests/test_live.py 51/51 re-run green. Kept In Progress pending owner host test: cd ~/ai/agent/voicectl && git pull? (no remote - owner copies via bind path, already visible), restart daemon, toggle, dictate 2-3 sentences with pauses.

---

created: 2026-11-25T22:21:00Z

---

Host breakage root-caused and fixed (voicectl 738692c): live capture spawned pw-record on /dev/stdout.raw, a path that cannot exist on a real host (/dev not user-writable) -> recorder died at spawn -> zero frames -> nothing detected, silently. Container missed it (no PipeWire). Now /dev/stdout (extension-less => raw PCM per pw-record's format-by-extension rule), zero-frame path logs, spawn-target regression test added. Real-corpus integration tests (u01/u02 through full LiveSession + real sherpa) prove onset detection, 1.5 s closing, tail flush, first-word coverage on BOTH sherpa 2.0.1 and 2.0.3 - version skew was NOT the mechanism (pinning stays as hygiene, b8eb8e3). Host next: run the cleanup script (venv completes on pins), restart daemon, dictate.

---

created: 2026-11-25T22:21:00Z

---

Second host defect fixed (voicectl 637a285): live capture no longer pipes — plain temp .wav + tail-read, same pw-record file spawn proven since B1 (libsndfile rejects pipe writes; '-' format varies by pipewire version). Cleanup script now hides user-site from pip (PYTHONNOUSERSITE=1, the real cause of the 'already satisfied' skips that stranded vosk/faster-whisper), asserts all 9 engine modules resolve inside .venv, and runs bench/verify_capture.py (real 3 s capture) as a gate before --clean. Suites green on both venvs; host command unchanged: re-run the cleanup script (no args), expect VERIFY + selftest PASS lines, then --clean, then restart daemon.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Live segment-wise dictation shipped and owner-verified on host 2026-11-23. Pipeline: toggle/hold press -> Recorder.stream() (pw-record -> vc-live-*.wav temp file, tail-read) -> StreamVad (silero, [ptt] end_silence_s 1.5s default, clamp 0.8-3.0) -> single ordered worker -> paste per utterance + trailing space; stop press flushes mid-sentence tail; live=false + --no-live = release-only path. Two host defects fixed en route: dead pw-record pipe spawn (tempfile design, 637a285) and pip user-site shadowing (PYTHONNOUSERSITE=1, b8eb8e3/637a285). Host boundary selftest bench/verify_capture.py PASSES on the real machine (22 frames/3.09s, cleanup ok); test_live.py green in both venvs incl. real-sherpa corpus integration. Owner acceptance: paste-per-utterance works in Kate; terminals blocked by HS-76.6 paste chord (next card).
<!-- SECTION:FINAL_SUMMARY:END -->
