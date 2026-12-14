---
id: VS-11
title: 'debuganalyze: floor-relative peak detection for noisy rooms'
status: Done
assignee:
  - '@omp'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-14T23:22:00Z'
labels:
  - stt
  - bug
  - from-HS-158
milestone: m-10
dependencies: []
priority: medium
ordinal: 209000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want the missed-speech analyzer to work on my mic, where the noise floor is about -30 dBFS median and speech peaks only 5-8 dB higher. The fixed -45/-55 dBFS thresholds made the entire 260 s owner session read as one covered peak: 'zero missed utterances' was structurally guaranteed, contradicting owner logs; the page-down investigation had to add an ad-hoc floor-relative detector (bench/find_missed_utterances.py) to find the 4-5 real misses. Fix: give debuganalyze an --auto-floor mode (median-of-envelope baseline + margin, mirroring the bench detector) and say so in the report header.

---
Migrated from probe HS-158 2026-11-25 (plan HS-176). Original created 2026-11-24T03:17:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented 2026-12-14 per owner direction (rename + production reuse, no copy-paste): debuganalyze renamed to missed_speech_audit (src+tests+README+denoise+debugwire refs); own envelope/find_peaks detector deleted; audio_candidates() now replays the WAV through production rescue.EnergyRescuer (p20 floor + min_snr_db clamp 4..16, speech-mode latch OFF via speech_mode_s=0, +4 silence frames at EOF so a trailing held burst still closes); report/CSV expose floor_db and the detector model line; join semantics (COVERED/CANDIDATE/late>300ms) unchanged. Evidence: debug-captures/session-20261124T203048 now reports 11 CANDIDATE bursts incl. the documented page-down misses at ~4/9/15/28 s (old fixed -45 dBFS read the whole -40.3 dBFS-floor session as one covered peak).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Renamed debuganalyze -> voicectl.missed_speech_audit (owner ruling: the name must say what it does; stale re-implementation banned) and deleted its own envelope/peak detector: the tool now replays the session WAV through the production voicectl.rescue.EnergyRescuer (p20 floor + --snr-db margin, clamped 4..16; speech-mode latch OFF; 13-frame warmup primer so the first 2 s of the capture stay audible; EOF silence tail closes a held burst). The events join keeps its semantics (COVERED/CANDIDATE, late_onset >300 ms) and gained closed-interval coverage: a burst wholly inside an onset->offset pair is COVERED even when the rescuer re-opens across intra-word pauses; an unclosed onset covers nothing (session tail = where misses live). Deviations are stated in every report header. Evidence: tests/test_missed_speech_audit.py ALL CHECKS PASSED (floor-relative gating proves a mid-level tone under floor+8 dB is invisible where the old fixed -45 dBFS threshold saw everything); test_debugwire real-StreamVad checks pass; run_tests.sh --bench ALL GREEN, bench gate ACCEPT 0 regressions; report artifact tests/bench/results/missed-speech-audit-2026-12-14.md shows session-20261124T203048 (floor -40.3 dBFS) now yields 10 ranked CANDIDATEs incl. the documented ~9/15/28 s misses plus a COVERED first word (+116 ms onset) - the old fixed threshold structurally reported 'zero missed utterances' there. DoD #3/#4 vacuous: no runtime architecture decision changed (DESIGN.md never documented this tool); the reuse principle lives in the module docstring.
<!-- SECTION:FINAL_SUMMARY:END -->
