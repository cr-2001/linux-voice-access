---
id: VS-97
title: >-
  Architecture review: is the VAD/rescue/preroll/gate stack reducible to a
  simpler detector?
status: To Do
assignee: []
created_date: '2026-12-14T01:31:00Z'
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
- [ ] #1 A research doc in docs/research/ inventories every detection layer with the field failure it guards (citing the originating card/decision), every runtime knob with its current value and what breaks at its bounds, and the tests pinning each behavior
- [ ] #2 The four candidate designs (neural VAD swap, confidence-driven segmentation, donor pattern adoption, keep-and-tidy) each get: scoreboard metric projections, measured CPU cost on this box for anything runtime-heavy, migration risk, and an adopt-or-reject backlog decision recorded on the card
- [ ] #3 Silero-class evaluation honors the FOSS rule (open weights + license stated) and the host GPU-coexistence thread budget before any projection is trusted
- [ ] #4 Adopted options spawn implementation cards whose acceptance is the VS-95 compare gate beating the current baseline on all bounded metrics; this card ships no production code changes
- [ ] #5 The knob inventory survives as a maintenance asset: after any decision, docs/DESIGN.md names every remaining knob and the failure it guards
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
