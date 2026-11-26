---
id: VS-5
title: 'Voice B4: whole-loop latency harness (key-release → text on screen ≤500 ms)'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T16:46:00Z'
labels:
  - stt
  - h
  - direct
  - from-HS-78
milestone: m-0
dependencies: []
priority: medium
ordinal: 78000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Build the whole-loop latency harness, so key-release-to-text-on-screen <=500 ms is measured, not hoped.

Work item from the docs/voice-control-plan.md plan of record.

---
Migrated from probe HS-78 2026-11-25 (plan HS-176). Original created 2026-11-08T05:14:00Z, last updated 2026-11-08T07:44:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A harness measures key-release → text-on-screen for the whole loop; the target is ≤500 ms, with per-segment partial latency under 1 s for segmented dictation.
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
Next steps 2: whole-loop latency harness — key-release → text-on-screen, target ≤500 ms; commercial-pack reference 189–1149 ms.
Benchmark protocol additions (mode refinements 2026-11-02): 1-minute continuous dictation (segmented stitch) + the term-heavy set through all tiers; measure per-segment partial latency — target text lands <1 s after each speech pause.
Long audio = VAD segmentation, not one-pass: >15 s degradation applies to unsegmented passes; pipeline = continuous capture → Silero VAD 5–15 s segments → per-segment ASR → stitch. Proof: 164.5 s LS test-clean at 0.91% WER (segmented Parakeet int8); Moonshine pays +1.5–2% WER when VAD stays enabled on pre-segmented clips → tune per engine.

Migration provenance (wave 2, plan docs): source docs/voice-control-plan.md, phase .

Phase detail (restored from pre-rewrite description): B4 / measurement
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed 2026-11-26 by owner ruling — superseded by the live dictation pipeline (HS-76.5/HS-76.16). The harness this card demanded exists: bench/latency_breakdown.py + bench/results/latency-2026-11-24.md — deterministic per-stage latency record over five real debug sessions, decode 40-50 ms, post-close compute (close->deliver) 66 ms med / 819 ms p95, full speech_end->deliver with the deliberate end_silence_s window broken out. The AC's literal 'key-release' anchor predates live mode (utterance-end is the VAD, not the key release; release now only flushes the tail), and the sub-1s 'partials' clause is B4 streaming partials — a future streaming model pick per docs/DESIGN.md, tracked outside this card. AC left unchecked deliberately: the literal thresholds are not met as written (total ~1.8 s med is the configured silence window, not compute). Sibling measurement card VS-3.16 already Done.
<!-- SECTION:FINAL_SUMMARY:END -->
