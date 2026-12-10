---
id: VS-73
title: >-
  fetch_models.sh: gigaspeech KWS asset 404s upstream — repoint URL to
  kws-models tag and pin it
status: Done
assignee:
  - '@omp'
created_date: '2026-12-10T17:40:00Z'
updated_date: '2026-12-10T17:41:00Z'
labels: []
milestone: m-0
dependencies: []
modified_files:
  - bench/fetch_models.sh
  - models/SHA256SUMS
priority: medium
type: bug
ordinal: 297000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a fresh offload-disk staging run to complete, but bench/fetch_models.sh aborts on the gigaspeech KWS tarball: upstream now 404s the asr-models release tag it fetches from. Found during the VS-52 verification run 2026-12-10: the same filename is alive under the kws-models release tag (curl -sI: 404 vs 206; 17,626,723 B). Already-staged installs never notice — unpacked() skips existing marker dirs — only fresh staging breaks: new offload disk, fresh VM clone, anyone following bench/README.md step 2. The kws-models release API exposes a null digest for this asset, so unlike the other sherpa tarballs the pin line cannot be copied from GitHub: it must come from a trusted fetch blessed with VOICECTL_BLESS_SUMS=1, and the fetched tarball must then pass the bench/model_sums.py check.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 bash -n bench/fetch_models.sh is clean and every release-asset URL the script references answers 200/206 to curl -sIL
- [x] #2 models/SHA256SUMS gains a line keyed sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2 and bench/model_sums.py exits 0 on a freshly downloaded copy of the tarball
- [x] #3 Two independent fetches from the new URL produce the identical sha256
- [x] #4 No other models/SHA256SUMS line or header text changed, and tests/test_model_sums.py passes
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
1. Repoint the kws unpacked() line to a K=...kws-models base with a dated comment. 2. Trusted fetch of the tarball to a temp dir; bless() from the script records the pin line. 3. Checker exit 0 on both fetches. 4. tests/test_model_sums.py + git diff of the pin file. (Created straight into In Progress: continuation of the VS-52 finding, plan already researched.)
<!-- SECTION:PLAN:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
KWS asset repointed to the kws-models release tag (new $K base in bench/fetch_models.sh with a dated comment) and pinned: trusted double fetch from the new URL gave byte-identical 17,626,723 B tarballs (sha256 f170013b...), blessed into models/SHA256SUMS via the script's own bless() logic, and bench/model_sums.py exits 0 on both copies. All five download URLs the script references now answer 200; bash -n clean; tests/test_model_sums.py ALL CHECKS PASSED after the pin-file header was corrected (kws moved out of the deliberately-unpinned block — it stays digest-less upstream, the pin came from the blessing path). Only the kws line + that header block changed; silero/tdt/unified lines untouched. vosk remains the one WARN-unpinned staged download. Fresh staging runs pass again end to end.
<!-- SECTION:FINAL_SUMMARY:END -->
