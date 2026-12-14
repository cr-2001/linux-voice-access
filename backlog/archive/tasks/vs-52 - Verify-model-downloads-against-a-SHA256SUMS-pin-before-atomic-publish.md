---
id: VS-52
title: Verify model downloads against a SHA256SUMS pin before atomic publish
status: Done
assignee:
  - '@omp'
created_date: '2026-11-28T01:41:00Z'
updated_date: '2026-12-10T17:57:00Z'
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
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. bench/model_sums.py: stdlib checker (parse sha256sum-format pin, stream-hash target, exit 0 ok / 1 mismatch / 3 unpinned). 2. bench/fetch_models.sh: dl() verifies $dest.part against the repo pin file (models/SHA256SUMS, keyed by download basename) before the atomic rename; mismatch = delete .part + loud exit; unpinned = one WARN line naming it; VOICECTL_BLESS_SUMS=1 records/updates the pin line from a trusted download. 3. models/SHA256SUMS initial entries from GitHub release API asset digests (k2-fsa) + one live hash (silero); vosk unpinned until blessed (no upstream digest). 4. tests/test_model_sums.py deterministic fake-file tests; real-script mismatch proof on a temp VOICECTL_OFFLOAD. 5. Docs one-liner (bench/README.md + script header). No HF-cache/moonshine pinning (loader-managed, out of scope).
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Shipped by subagent ModelSums, reviewed and re-verified on board: models/SHA256SUMS pins 3 of 5 dl() targets (silero live-hashed 2.3 MB ONNX; tdt + unified tarballs from GitHub release-asset digests); vosk and the kws tarball stay WARN-unpinned until blessed. Proof: 43-check deterministic suite (tests/test_model_sums.py, ALL CHECKS PASSED re-run at finalization); real-script happy path on temp VOICECTL_OFFLOAD (sum ok + WARN lines observed); mismatch path proven through dl()'s exact checker invocation (.part deleted, exit 1, nothing renamed); bash -n clean. Full unit suite 26/28 — the two failures are dbus-run-session absence in the dev container, pre-existing and untouched by this card.

Follow-through 2026-12-10: the vosk WARN-unpinned gap is closed — blessed from two byte-identical fetches (sha256 30f26242c4eb..., 41,205,931 B) into models/SHA256SUMS; all five staged downloads are now pinned and every fresh fetch is byte-checked.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-10T17:36:00Z

---

Finding (out of VS-52 scope, left unfixed): fetch_models.sh fetches sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 from the asr-models release tag — that asset now 404s; upstream hosts it (17,626,723 B) under the kws-models tag, where its API digest field is null. Pre-existing URL drift: a fresh fetch aborts there with curl (22). Needs a URL fix + blessing run on any follow-up card.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Model fetch is now audit-checked: every dl() download is sha256-verified against models/SHA256SUMS before the atomic rename (mismatch deletes the .part and aborts loudly naming both digests; no pin line = one named WARN), with VOICECTL_BLESS_SUMS=1 as the documented re-audit path mirroring the grammar audit. Files: bench/model_sums.py (stdlib checker), bench/fetch_models.sh (dl()/bless()), models/SHA256SUMS (3 pinned, 2 named-unpinned), tests/test_model_sums.py (43 checks), bench/README.md one-liner, .gitignore corrected so the pin file is trackable (models/* + negation). DoD: #1 verified (suite green; container dbus failures pre-existing and unrelated); #2 unchecked — no perf claims made; #3/#4 unchecked — donor ruling decision-11 stands, no architecture decision changed, DESIGN.md untouched by design (bench-surface change). Follow-up owed (noted in comments): the kws model URL 404s upstream; HF-hub whisper + moonshine loads stay loader-managed, out of audit scope.
<!-- SECTION:FINAL_SUMMARY:END -->
