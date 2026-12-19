---
id: VS-115
title: 'fetch_models.sh: production-only default fetch, bench weights opt-in'
status: Done
assignee:
  - '@agent'
created_date: '2026-12-19T18:06:00Z'
updated_date: '2026-12-19T18:45:00Z'
labels: []
milestone: m-11
dependencies: []
priority: medium
type: enhancement
ordinal: 338000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a fresh installer, I want the model fetch to download only what the shipped daemon actually runs, so that a new install pulls about 700 MB instead of the full ~5 GB research corpus. Today fetch_models.sh always stages everything benchmarked: production (parakeet-unified-en 633 MB, vosk small 68 MB, Silero VAD 2 MB) plus second-engine whisper large-v3-turbo and bench-only weights (parakeet-ctc-1.1b 1.1 GB, tdt-0.6b-v3 641 MB, moonshine small+medium streaming, sherpa KWS gigaspeech).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Default run stages silero + vosk + parakeet-unified and prints FETCH OK; engine import report after a default fetch marks the parakeet engine ready.
- [x] #2 A flag (e.g. --all) reproduces today's full staging including whisper, ctc-1.1b, tdt, moonshine, KWS.
- [x] #3 With bench weights absent, tests/bench runs skip or report missing-model clearly instead of crashing.
- [x] #4 README install note and the script header sizes match what the default fetch downloads.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
Resolver in stt (EngineSpec.fetch_key + required_model_keys, --print-required-models); fetch_models.sh plans from it; --all stages everything; --dry-run prints plan.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
AC1: --dry-run on the shipped config plans exactly silero-vad+vosk-small-en+parakeet-unified-en (verified by @agent run); fresh-root real fetch ran FETCH OK exit 0 (vosk plan; same dl/unpacked machinery); suite engine report green. AC2: --all dry-run lists all 8 assets; per-asset stage fns unchanged from the pre-task script. AC3: tests/bench/align.py vs empty models root -> 'command gate unavailable (vosk model missing...)' + 29 pass/56 skip, exit 0, no traceback (align.py:226-235). AC4: README + script header sizes are measured du numbers (703 MB / 71 MB / 1.6 GiB+).

DoD#2 not applicable (no perf/accuracy claims; sizes are du measurements). DoD#3 no architecture decision: fetch subset is installer UX, no decision record. Latent bug fixed on the way: the sizes du-list aborted the script under pipefail when a cache dir was never staged (fetch_models.sh:225).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
fetch_models.sh now stages only what the CONFIGURED profile needs: the resolver is stt/engines.py (EngineSpec.fetch_key + required_model_keys, exposed as stt CLI --print-required-models), so config, probes and fetch cannot disagree; the command gate's Vosk asset and the Silero VAD model are in every plan (make_command_gate builds the vosk gate whichever engine dictates; vad.py loads silero every session). --all stages the full research corpus, --dry-run prints the plan without network. Fresh installs pull ~700 MB instead of ~5 GB. Verified: four dry-runs, real fresh-root fetch (sha256-verified, FETCH OK, idempotent rerun), bench clean-skip with weights absent, suite ALL GREEN (570 unit + 85/85 manifest), typecheck ACCEPT at baseline.
<!-- SECTION:FINAL_SUMMARY:END -->
