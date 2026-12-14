---
id: VS-9
title: Whisper.missing_reason() reports ready while the engine cannot load
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T17:41:00Z'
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
- [x] #1 missing_reason returns the import-chain reason when faster_whisper's deps are broken (simulate with a broken venv copy or monkeypatched import)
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
1. missing_reason: keep cache-dir + find_spec fast gates; add real import probe (subprocess sys.executable -c 'import faster_whisper', timeout 120) when top-level present; reason = last stderr line + setup_env.sh hint. Subprocess because startup_diagnostics probes EVERY engine every boot — an in-process import would load ctranslate2 natives on parakeet boots. 2. Regression test tests/test_engine_ready.py: simulate the 2026-11-22 drift via PYTHONPATH shim importing a nonexistent module; assert not-ready + module named + fix named; real-env case; probe-never-imports-into-daemon tripwire.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented 2026-11-26, headless-verified: tests/test_engine_ready.py ALL CHECKS PASSED (6/6, incl. the simulated h11-class drift now reported as 'faster_whisper import chain broken: ModuleNotFoundError: No module named _vs9_missing_dep'); daemon startup_diagnostics() live run: parakeet/vosk/whisper all report ready, probe cost absorbed in subprocess; tests/test_commands.py ALL CHECKS PASSED. Diff pending owner review before commit (owner request).

Closing 2026-11-26: AC1 satisfied via PYTHONPATH-shim simulation (imports a nonexistent module — same shape as the h11 incident); DoD2 unchecked (no perf claim made); DoD3 unchecked (bug fix, no decision recorded — behavior documented in the code comment + test docstring); DoD4 holds (diagnostics only, no architecture change). Owner reviewed the diff and approved commit.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
missing_reason() now probes the real import chain instead of trusting top-level find_spec: after the cache + find_spec fast gates, a throwaway interpreter runs 'import faster_whisper' (timeout 120 s); failure reports the last stderr line + setup_env.sh hint. Subprocess deliberately — startup_diagnostics() checks every engine every boot, so an in-process import would load the whisper natives on parakeet boots. Regression test tests/test_engine_ready.py (6 checks, ALL CHECKS PASSED) simulates the 2026-11-22 drift and pins reason content + no-in-process-import; daemon startup_diagnostics() exercised live; test_commands.py passes. Vosk/parakeet checks unchanged (same-class hole noted to owner, not in card scope).
<!-- SECTION:FINAL_SUMMARY:END -->
