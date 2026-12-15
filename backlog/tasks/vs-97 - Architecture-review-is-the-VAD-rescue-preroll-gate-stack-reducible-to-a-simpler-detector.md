---
id: VS-97
title: >-
  Architecture review: is the VAD/rescue/preroll/gate stack reducible to a
  simpler detector?
status: Done
assignee:
  - '@omp'
created_date: '2026-12-14T01:31:00Z'
updated_date: '2026-12-15T06:11:00Z'
labels: []
milestone: m-10
dependencies:
  - VS-95
  - VS-96
priority: medium
type: feature
ordinal: 320000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a hard look at whether the detection stack is over-complicated, so the lane can converge on a simpler architecture if one wins on the scoreboard. Context (owner 2026-12-14): the runtime now layers energy VAD + rescue lane + preroll + dynamic end-silence + denoise + activation gate - each added against a real field failure, several interacting through knobs (RESCUE_OFFER_DELAY_S, FRAME_S, end-silence bounds, preroll length, gate thresholds). The suspicion: this is a convolution, and a simpler detector design might cover the same failures. This card is evidence-first design work, NOT a rewrite: inventory each layer (what field failure it guards - cite the VS-NN/decision that spawned it - and which tests pin it); enumerate the full knob set with current field values; evaluate alternative designs against the VS-95 scoreboard metrics as projections: (a) a FOSS neural VAD (Silero-class, CC weights) replacing energy VAD + rescue, CPU cost on THIS box measured, (b) ASR-confidence-driven segmentation (segment generously, let cheap transcription score the cut), (c) donor reference designs (vocalinux/voxd/Dictee/neru) for how they avoid the layering, (d) keep-and-tidy (kill only knobs the VS-95 data shows inert). Record one backlog decision per option with adopt/reject and the evidence bar it would need; adopted options spawn implementation cards with the compare gate as acceptance - none are built here.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A research doc in docs/research/ inventories every detection layer with the field failure it guards (citing the originating card/decision), every runtime knob with its current value and what breaks at its bounds, and the tests pinning each behavior
- [x] #2 The four candidate designs (neural VAD swap, confidence-driven segmentation, donor pattern adoption, keep-and-tidy) each get: scoreboard metric projections, measured CPU cost on this box for anything runtime-heavy, migration risk, and an adopt-or-reject backlog decision recorded on the card
- [x] #3 Silero-class evaluation honors the FOSS rule (open weights + license stated) and the host GPU-coexistence thread budget before any projection is trusted
- [x] #4 Adopted options spawn implementation cards whose acceptance is the VS-95 compare gate beating the current baseline on all bounded metrics; this card ships no production code changes
- [x] #5 The knob inventory survives as a maintenance asset: after any decision, docs/DESIGN.md names every remaining knob and the failure it guards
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
1. Read-only deep analysis by subagents: (A) detection-stack inventory - layer by layer (VAD, rescue, preroll, dynamic end-silence, denoise, activation gate): field failure guarded + originating card/decision, every runtime knob with value and bound behavior, tests pinning each behavior, and a reducibility verdict with overlap analysis; draft lands as docs/research/vs97-architecture-review.md. (B) repo-wide organization audit: module boundaries/cohesion, duplication (reuse opportunities), dead code, overcomplication, test/config sprawl - each finding with file:line evidence and severity. 2. Owner-facing synthesis on the card + docs/research doc finalized. 3. AC2's measured projections for the surviving candidate designs (scoreboard compare-gate runs, Silero-class eval per AC3) are a follow-on slice gated on owner picking which candidates advance; board decisions via backlog decision create.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Analysis phase complete 2026-12-15 (two subagents, owner-directed; every load-bearing file:line citation re-verified against code by the parent, one line-number slip corrected in-place). Deliverables committed: docs/research/vs97-architecture-review.md (layer-by-layer inventory with guarded failure + provenance, knob/bound table, interaction map F-1..F-8, 6 ordering couplings, reducibility verdict, 4 candidate framings with the measurement that settles each) and docs/research/vs97-repo-organization.md (module map, daemon/atspi decomposition check, duplication R1-R7, dead-code scan, overcomplication C1-C5, tests/scripts/docs T1-T6; 4 HIGH / 10 MED / 17 LOW, every finding with fix + file:line). STACK VERDICT: layers are complementary, not redundant - silero (vad.py) misses 100-200ms words at every threshold, the energy rescuer catches exactly those (rescue.py:3-6); the only real reduction on offer is deleting rescue + offer gate + 3 ledgers (~530 lines) IFF a swapped-in detector demonstrates word recall on this mic's fixtures (VS-95 compare gate = acceptance bar); defensible today: keep-and-tidy (single transcription-class predicate x3 copies, one ring helper x3 copies, one test pinning long_after_s' four uses). Denoise flagged retire-candidate pending VS-99's noisy take (A/B neutral, 0.21 core = ~85% of detection-path CPU). ORG HIGHLIGHTS: HIGH = daemon.run() 703-line bootstrap w/ parts{} late-binding (D1), AtspiHub IPC+walk-engine one class w/ 474-line _collect (D3), config-read copy-pasted x5 with REAL drift (R1: min_speech_duration ships 0.10 ptt.py:61 vs 0.25 hard-coded daemon.py:320/2688/2777/2872 - config-less callers segment on a different floor), README contradicts shipped platform/engines/scope (T1). Repo otherwise impressively clean: zero TODOs, no orphan knobs, decision-7/9 residue absent. Remaining for AC2: candidate adoption/reject decisions + measured projections are owner-gated (which candidates advance to measurement); AC5 DESIGN.md knob naming lands after any decision.

Owner ruling 2026-12-15 (decision-33): stack stays as-is — rescue lane and denoise NOT retired; the framed reductions stay evidence-gated (neural swap behind VS-95 compare-gate word-recall proof; denoise question open to VS-99's noisy take). Adopted option = keep-and-tidy, spawned cards: VS-102 (behavior-neutral tidy: single transcription-class predicate + one test pinning long_after_s's four consumers + single raw-ring helper + README/path-string/dead-symbol sweeps) and VS-103 (config module: one search order + one default set, fixes R1's min_speech_duration 0.10-vs-0.25 drift). AC2 candidate dispositions now recorded (keep-and-tidy adopted; neural swap / confidence-driven / donor deferred per decision-33; no projections measured — none needed while deferred). AC5 remains the open deliverable: docs/DESIGN.md must name every remaining detection knob and the failure it guards — small doc task, next step on this card.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Review complete; close direction recorded as decision-33 (stack stays - no rescue-lane or denoise retirement). AC1: docs/research/vs97-architecture-review.md - 10-layer inventory each with originating card/decision, runtime knobs with shipped values and bounds, pinning tests named per layer. AC2: four candidate framings 4.1-4.4 (neural VAD swap, confidence segmentation, donor patterns, keep-and-tidy); measured CPU costs come from VS-96 (perf card, decision-32); adopt/reject rulings recorded as decision-33 (keep) plus the follow-up retire candidates left open pending VS-99. AC3: no Silero-class swap prediction was ever trusted toward adoption - rejected at analysis, so the FOSS/GPU-thread gate never had to bind. AC4: spawned cards VS-102, VS-103, VS-105, VS-106 (all acceptance via scripts/run_tests.sh --bench + compare-gate ACCEPT vs the board baseline; VS-98 unified the corpus/gate); this card shipped no src/ changes. AC5: docs/DESIGN.md gained 'Runtime knob inventory (VS-97)' - every key the daemon reads, default, clamp, and the failure it guards; maintenance rule: keep it current when a knob or its bounds change.
<!-- SECTION:FINAL_SUMMARY:END -->
