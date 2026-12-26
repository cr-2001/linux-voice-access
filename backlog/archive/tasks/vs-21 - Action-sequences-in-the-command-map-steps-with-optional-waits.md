---
id: VS-21
title: Action sequences in the command map (steps with optional waits)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-26T04:17:00Z'
labels:
  - from-HS-169
milestone: m-2
dependencies: []
priority: medium
ordinal: 229000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want one map entry to run several actions in order (e.g. 'select line then copy' or move+resize for snapping) so composite voice commands stay auditable data, not code. Scope: optional steps = [...] array of {action,target} with optional wait_ms per step; loader validation (same sha-audited match space), executor executes sequentially, failure mid-sequence logs and stops. Enables the text-editing and window cards. Non-goals: conditionals, loops, variables. Acceptance: loader rejects malformed sequences with precise errors; a steps entry live-tested end to end; existing single-action entries behaviorally identical (suite + replay unchanged).

---
Migrated from probe HS-169 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research: macOS commands are single-action - our sequences card EXCEEDS macOS parity. Add a 'repeat: n' field (macOS 'repeat <count> times' pattern, unique-verified GOOD-ADD).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Won't implement (owner ruling 2026-12-26).

User-level scripting is already covered: an action = "launch" map row runs any command or script (systemd-run --user --collect --, shlex argv), so a third-party user triggers their own bash script from a phrase today, no feature needed. The card's other motivation, move+resize snapping, already exists as the geometry action with verified read-settle placement. macOS Voice Control has no sequence feature, so the card exceeded parity in a direction nobody asked for. Remaining key-chord sequence needs belong to VS-18.
<!-- SECTION:FINAL_SUMMARY:END -->
