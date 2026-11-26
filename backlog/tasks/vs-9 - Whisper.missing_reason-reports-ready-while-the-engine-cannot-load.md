---
id: VS-9
title: Whisper.missing_reason() reports ready while the engine cannot load
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - stt
  - bug
  - from-HS-156
milestone: m-0
dependencies: []
priority: medium
ordinal: 207000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want startup diagnostics to be honest so a broken engine never looks ready. The 2026-11-22 venv rebuild silently dropped h11/six/typing_extensions/urllib3 (bench/requirements.txt); Whisper.missing_reason() returns None because it only checks the model-cache dir + the faster_whisper spec, so startup says 'ready' and the first non-live transcription dies at import (huggingface_hub -> httpcore2 -> import h11). The four packages were restored 2026-11-24 by the EngineSweep agent (pip --no-deps, pinned). Fix: missing_reason should actually import (or importlib.util.find_spec the full stack) and report the chain error.

---
Migrated from probe HS-156 2026-11-25 (plan HS-176). Original created 2026-11-24T03:17:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 missing_reason returns the import-chain reason when faster_whisper's deps are broken (simulate with a broken venv copy or monkeypatched import)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
