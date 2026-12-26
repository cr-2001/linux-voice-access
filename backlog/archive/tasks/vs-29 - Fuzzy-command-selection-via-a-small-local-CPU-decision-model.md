---
id: VS-29
title: Fuzzy command selection via a small local CPU decision model
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-24T00:57:00Z'
labels:
  - stt
  - from-HS-155
dependencies: []
priority: low
ordinal: 204000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want near-misses ('p down', 'page dovvn', mumbled two-word slurs) to still select the intended command, scored by a small CPU-only decision model over the map phrases (phonetic/edit-distance features or a tiny intent classifier over the audited phrase list - not a general LLM), with confidence below a floor falling back to today's exact-match-only behavior. PARKED STRETCH: nothing here runs until the owner opens the lane. Invariant tension to rule on first: AGENTS.md non-negotiable 2 puts NO LLM in the execution path - a runtime scorer is in the path; the ruling must state the guardrails (audited phrase set stays the only source of actions, scorer only picks among exact-match candidates none of which exist... i.e. the map remains the authority, model only maps utterance->phrase). Sequencing: needs HS-76.8 debug corpus for training/eval and HS-76.7 for clean inputs; after the command lane (HS-77) is stable.

---
Migrated from probe HS-155 2026-11-25 (plan HS-176). Original created 2026-11-23T22:25:00Z, last updated 2026-11-24T06:00:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Owner GO ruling recorded (lane opened) before any code
- [ ] #2 Eval harness scores candidate-pick accuracy on the HS-76.8 debug corpus vs exact-match baseline, model on CPU, <200 ms per utterance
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
EVIDENCE (2026-11-24, bench/results/gate-tune-2026-11-24.md): difflib>=0.7 + restricted grammar is the ONLY rule reaching 14/14 on owner-labeled noisy fixtures; exact/word-prefix cap 13/14; guards stayed 0/2 under difflib at every matrix row. If this card is picked up, the tuned rule + guard forensics are in that report.
<!-- SECTION:PLAN:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-24T00:57:00Z

---

Not planned anymore, no need for this. Fuzzy command resolution is basically implemented. And agentic mode is a separate issue. This is just awakwardly in the middle.

---
<!-- COMMENTS:END -->
