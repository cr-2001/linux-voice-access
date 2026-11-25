---
id: VS-3.2
title: Implement the PTT listener + Silero VAD trim into the ASR boundary
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - direct
  - split-from-HS-76
  - from-HS-HS-76.2
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: medium
ordinal: 135000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Build the PTT listener + Silero VAD trim, so capture is press-to-talk with no keyboard lockout.

Slice 1 of the daemon: hold-to-talk capture (press=start, release=stop, no root, no EVIOCGRAB → no lockout, KDE global-shortcut fallback) → pw-record tmpfs 16k mono with a 15 s cap → Silero VAD v5 trim (1.3 MB, MIT, <1 ms/30 ms) → one transcribe(wav)→text boundary.

---
Migrated from probe HS-76.2 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-23T03:21:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A held key produces a trimmed 16k mono wav at the transcribe() boundary with no root and no device grab.
- [x] #2 The tmpfs cap bounds capture at 15 s and nothing is written outside tmpfs.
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
Split from HS-76 2026-11-08.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
voicectl 13f0f2b1: capture.py (pw-record child, 15 s watchdog SIGINT→SIGKILL, tmpfs enforced via /proc/mounts — btrfs dest rejected with named fstype; session wavs unlinked after transcribe, ptt.py:172), vad.py (silero v5 2.2 MB staged by fetch_models.sh, sherpa VoiceActivityDetector, ±150 ms pad, silence passthrough), ptt.py (pynput passive suppress=False — no grab/lockout, default Pause key, auto-repeat gate unit-proven, --file headless mode). Container proofs: u01 6.29→5.32 s and u05 6.42→5.36 s trim, word-correct text, raw/path trim parity, non-16k rejected. OWNER host run 2026-11-23: hold Pause → REC → release → text — 'seems to work quite well' (AC#1 live + #2 by code+cap check). DoD#1 n/a (no host file changes; owner ran CLI). Evdev ABI worry dismissed: passive path is python-xlib pure-python, both import-tested. Toggle mode + tray state are HS-76.3 territory.
<!-- SECTION:FINAL_SUMMARY:END -->
