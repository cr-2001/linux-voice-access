---
id: VS-114
title: Excise the offload-volume concept from runtime, scripts and docs
status: Done
assignee:
  - '@agent'
created_date: '2026-12-18T05:29:00Z'
updated_date: '2026-12-18T23:57:00Z'
labels: []
milestone: m-13
dependencies: []
priority: medium
type: enhancement
ordinal: 337000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user, I want model weights to live in one predictable place that follows how the app is installed, so that setup never asks me about an 'offload volume' — a convention that only exists on the owner's machine.

Resolution order for the models dir (owner ruling 2026-12-18, replaces the XDG-cache default originally proposed):
1. $LINUX_VOICE_ACCESS_MODELS if set (owner box -> offload volume; VM guests already pass --setenv).
2. <repo>/models/ when running from a git checkout (walk up for pyproject.toml; dir gitignored). Clone-and-run default, whisper.cpp/ComfyUI convention: nothing lands in the home folder.
3. $XDG_DATA_HOME/linux-voice-access/models fallback for packaged/read-only installs (future VS-111).
Internal layout keeps today's structure: models/, cache/hf, cache/moonshine_voice. Single resolver in stt/engines.py (models_dir); scripts call it via python -m linux_voice_access.stt --print-models-dir instead of re-probing. No compatibility shim for /run/media or /offload paths.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 - [ ] #1 grep -rn 'offload' src/ scripts/ returns no path-resolution logic (word may remain only in historical docs/bench notes)
- [x] #2 resolve_offload and LINUX_VOICE_ACCESS_OFFLOAD are gone; models_dir + LINUX_VOICE_ACCESS_MODELS are the single names every consumer reads
- [x] #3 fetch_models.sh + setup_env.sh produce a working .env with no /run/media or /offload probing
- [x] #4 running from a git clone with no env set resolves the models dir to <repo>/models/ and writes nothing under $HOME
- [x] #5 ./scripts/run_tests.sh ALL GREEN after the change
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. engines.py: replace resolve_offload with models_dir() implementing env -> repo models/ -> XDG data fallback; export in stt/__init__; keep the test monkeypatch hook
2. Add --print-models-dir to the stt CLI; whisper_engine HF_HOME, parakeet, daemon/ptt/cli error strings follow the new names
3. scripts: fetch_models.sh, setup_env.sh use the single resolver call; vm.sh MODELS_ROOT + 9p tag rename; e2e_replay.py, tests/e2e lib + scenarios b11/b21 env var rename
4. .gitignore models/; docs: DESIGN.md, README/example config env mentions, VM-PLAYBOOK/host setup
5. Tests: conftest + test_engine_ready wording; full run_tests green
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Verified 2026-12-18: repo-wide grep for resolve_offload/LINUX_VOICE_ACCESS_OFFLOAD and for offload path-logic in src/+scripts/ = empty. --print-models-dir: no env -> /project/voicectl/models (exit 0, HOME untouched, cwd-independent); env override and packaged-install XDG tier exercised. scripts/setup_env.sh runs end-to-end: SETUP OK, all 6 model-presence checks via the new resolver. ./scripts/run_tests.sh: unit all green, manifest 85 rows 85 pass 0 fail. Dev container maps its staged weights via gitignored models/models + models/cache symlinks (decision-38). DoD #2 N/A: no perf/accuracy claim in this card.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Replaced the four copies of the /run-media-probe with one models_dir() in stt/engines.py: $LINUX_VOICE_ACCESS_MODELS -> <repo>/models/ in a checkout (gitignored except the SHA256SUMS audit file) -> $XDG_DATA_HOME fallback for read-only installs (decision-38). Scripts resolve via python -m linux_voice_access.stt --print-models-dir; vm.sh 9p share renamed linux-voice-access-models; e2e guests mount /mnt/models; user-facing guidance names the new env var. No shim for old paths. Suite green with and without staged models (56 skips = the fresh-clone shape; with the container symlinks back: 85/85).
<!-- SECTION:FINAL_SUMMARY:END -->
