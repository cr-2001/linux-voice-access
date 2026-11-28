---
id: VS-52
title: Verify model downloads against a SHA256SUMS pin before atomic publish
status: To Do
assignee: []
created_date: '2026-11-28T01:41:00Z'
labels:
  - from-decision-11
milestone: m-0
dependencies: []
priority: medium
ordinal: 262000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Story (owner approved 2026-11-28, from the voxtype mining, decision-11)
As the admin, I want the model download step to verify checksums before a model
becomes active, so a corrupted or tampered download can never be loaded.

## Scope
bench/fetch_models.sh today downloads to a .part file and atomic-renames (good)
with NO verification (gap). Add a models/SHA256SUMS pin file and verify every
download against it before the rename; mismatch = delete the .part, loud error,
nothing published. Same pattern grammar/SHA256SUMS already uses for the model
grammar (see grammar/ validation in src/voicectl/grammar.py). Cite
docs/VOXTYPE-MINING.md §10 (voxtype verifies sha256 before atomic publish,
src/setup/model.rs:1690-1845).

## Acceptance
- fetch aborts loudly on checksum mismatch, no partial model visible to the daemon;
- unit-testable check step (fake file + fake sums; deterministic, no network);
- README/bench docs one-liner on regenerating models/SHA256SUMS.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
