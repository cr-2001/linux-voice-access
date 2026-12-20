---
id: VS-122
title: >-
  One documented config file: merge the annotated example into the shipped
  config
status: Done
assignee: []
created_date: '2026-12-20T00:27:00Z'
updated_date: '2026-12-20T01:17:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 348000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
The repo ships two overlapping config documents: `linux-voice-access.toml`, which the daemon actually loads, and `linux-voice-access.example.toml`, a fully annotated copy nothing reads. They have drifted — the shipped file sets different `source`, `vad_threshold`, `[denoise]`, and dynamic-end-silence values — and the shipped file still carries machine facts in its comments (a local-LLM-server note, an offload volume path, decision and probe references). As the owner, I want exactly one tracked config file that doubles as the reference, so the README can point at one thing and the override story stays two files: shipped defaults plus the gitignored `.local.toml`. Keep `linux-voice-access.toml` (annotated reference + shipped defaults) and the `.local.toml` overlay; delete `linux-voice-access.example.toml` (only docs reference it, no code or test loads it).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 The repo ships exactly one tracked config file, `linux-voice-access.toml`, commenting every key the daemon reads — what it does, its default, its valid range — including the [commands] energy-rescue family, [ptt] preroll_s, min_speech_duration, and the dynamic-end-silence family
- [x] #2 `linux-voice-access.example.toml` is deleted and no user-facing file references it
- [x] #3 The drifted keys (activation source, vad_threshold, denoise, dynamic end-silence) carry an intentional shipped-file state: either the value is set with a comment explaining the choice, or the key is commented at the built-in default
- [x] #4 The shipped-file comments are free of machine facts: no host paths, no local-service names, no decision or probe references
- [x] #5 A unit test enumerates the keys the loader reads and fails on any key absent from the shipped config, so drift cannot ship
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
One tracked config file: linux-voice-access.toml rewritten as the annotated reference + shipped defaults (concise comments, no board ids, host facts, or code-path notes); linux-voice-access.example.toml deleted (only internal research docs still name it). vad_threshold 0.3 moved to the gitignored .local.toml overlay so the host keeps its mic tuning; dynamic_end_silence/denoise/source stay set as shipped defaults with short comments. grammar/commands.toml comments rewritten (all 85 entries verified parsed-identical to HEAD; SHA256SUMS re-blessed). New tests/test_config_documented.py: every key the loader reads must appear in the shipped file, live keys must be known keys, and config comments must stay free of VS/HS/decision/owner/host references. Also fixed two gate failures inherited from the e2e session (proven failing at pristine HEAD): N2 short-name sites in tests/e2e renamed (c/p/g/fh/ok/m to words), run_scenario.py UP037 quotes dropped, scripts/e2e_replay.py gets the file-level reportMissingImports pragma. run_tests.sh: ALL GREEN (559 passed).
<!-- SECTION:FINAL_SUMMARY:END -->
