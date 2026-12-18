---
id: VS-114
title: Excise the offload-volume concept from runtime, scripts and docs
status: To Do
assignee: []
created_date: '2026-12-18T05:29:00Z'
labels: []
milestone: m-13
dependencies: []
priority: medium
type: enhancement
ordinal: 337000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user, I want model weights to live in one predictable default directory, so that setup never asks me about an 'offload volume' — a convention that only exists on the owner's machine. The ASR models are small (well under 1 GB), so the special mount is pointless for anyone else.

Scope: remove resolve_offload() from src/voicectl/stt/engines.py and the /run/media/$USER probe; pick one default model dir (e.g. $XDG_CACHE_HOME/voicectl/models) with a single env override; update scripts/fetch_models.sh, setup_env.sh (.env keys), vm.sh (OFFLOAD_ROOT), b0_hostfacts.sh, bench runners and any docs/tests mentioning the offload path. Keep bench model cache working via the new env var.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 grep -rn 'offload' src/ scripts/ returns no path-resolution logic (word may remain only in historical docs/bench notes)
- [ ] #2 resolve_offload and VOICECTL_OFFLOAD are gone; one env var names the model dir and every consumer reads it
- [ ] #3 fetch_models.sh + setup_env.sh produce a working .env with no /run/media probing
- [ ] #4 ./scripts/run_tests.sh ALL GREEN after the change
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
