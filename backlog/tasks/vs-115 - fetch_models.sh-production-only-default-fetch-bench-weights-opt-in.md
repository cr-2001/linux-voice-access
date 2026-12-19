---
id: VS-115
title: 'fetch_models.sh: production-only default fetch, bench weights opt-in'
status: To Do
assignee: []
created_date: '2026-12-19T18:06:00Z'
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
- [ ] #1 Default run stages silero + vosk + parakeet-unified and prints FETCH OK; engine import report after a default fetch marks the parakeet engine ready.
- [ ] #2 A flag (e.g. --all) reproduces today's full staging including whisper, ctc-1.1b, tdt, moonshine, KWS.
- [ ] #3 With bench weights absent, tests/bench runs skip or report missing-model clearly instead of crashing.
- [ ] #4 README install note and the script header sizes match what the default fetch downloads.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
