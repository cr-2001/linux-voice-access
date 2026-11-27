---
id: VS-49
title: >-
  Capture the bus app inventory when a name matches nothing
  (indistinguishable-failure class, owner ruling 2026-11-28)
status: To Do
assignee: []
created_date: '2026-11-27T22:30:00Z'
labels:
  - bug
milestone: m-5
dependencies: []
priority: high
ordinal: 259000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling
'If you can't diagnose it just from those logs, you have another logging gap.' Correct: in the Dolphin/Transmission regression the sidecar showed candidates:[] - but 'app absent from the bus' and 'our matcher rejects a present app' look IDENTICAL. Only a manual probe --list-apps run could tell them apart (result: apps genuinely absent - World B).

## Fix (small)
When a walk's candidate list is EMPTY, enumerate the desktop app nodes (name + child_count, already how candidates are found) and put them in the trace as 'bus_apps': [{name, children}] - bounded (cap ~40, plus a '...N more' count). The capture then says outright whether the target was missing or merely unmatched. Trace-only (untraced walks unchanged); sidecar header carries bus_apps (daemon whitelist). Test: fake desktop with unmatched apps -> header lists them; matching app -> no bus_apps key.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
