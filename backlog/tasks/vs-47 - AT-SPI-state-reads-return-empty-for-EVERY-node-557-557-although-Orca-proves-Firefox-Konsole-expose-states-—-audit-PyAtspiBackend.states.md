---
id: VS-47
title: >-
  AT-SPI state reads return empty for EVERY node (557/557) although Orca proves
  Firefox/Konsole expose states — audit PyAtspiBackend.states
status: Done
assignee: []
created_date: '2026-11-27T19:53:00Z'
updated_date: '2026-11-27T23:07:00Z'
labels:
  - bug
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 257000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Evidence
Capture session-20261127T193553: all 557 pool nodes have states:[] (frames AND elements), while states_api says the STATE_* constants resolved ('pyatspi'). Firefox/Konsole definitely expose VISIBLE/SHOWING/FOCUSED/SELECTED over this bus - every screen reader on Linux depends on those exact state sets - so an all-empty read is our bug, not the toolkit's absence (owner question 2026-11-28: 'do the nodes really not have metadata?' - they do; we fail to read it). Third failure in the same family: queryState (never existed), getStates silence on constant lookup, now all-empty reads despite resolved constants.

## Suspects (verify, no premature conclusions)
S1 resolver accepted a namespace where STATE_* values are None/zero ('has attribute' != 'valid enum'); check what pyatspi.STATE_ACTIVE actually IS on the host (int? Atspi.StateType? None?) and whether StateSet.contains() with that type returns False for everything.
S2 getStates() on this pyatspi returns a StateSet whose iteration/contains need a different call (e.g. contains(Atspi.StateType.VISIBLE) vs the int); the probe one-liner (owner, in progress) prints type + contains results live.
S3 gi-vs-pyatspi enum mismatch: pyatspi.STATE_* are ints while getStates() returns something else; the Konsole probe settles it.

## Deliverables
1. Host facts from bench/results/states-probe.txt (owner ran the one-liner).
2. Fix the accessor in PyAtspiBackend.states (GiBackend path audited too) - a Konsole/Dolphin walk must show non-empty per-node states in bench dumps and debug-capture node rows.
3. Loud self-test: at first traced walk, if the BUS reports zero states for EVERY node across 2+ apps, log one line 'states read empty everywhere - suspect client API drift' (never silent again).
4. Then the visibility gate (design approved-in-principle by owner questioning, build after): prune walk branches by VISIBLE/SHOWING states, fall back to Component.getExtents zero/offscreen when states unusable; this subsumes closed menus + hidden-tab documents + background windows (VS-43 title rule stays as belt-and-braces).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-27T23:07:00Z

---

Host proof closed by owner ruling 2026-11-28: fresh instances of Dolphin, Konsole and Transmission answer the interface click commands correctly on the desktop. The earlier empty results were VS-50 app orphaning, not this feature. Firefox-side evidence already captured (session-20261127T221004: ladder upgrades to active-state, 11 hidden docs + 36 closed menus pruned, real states).

---
<!-- COMMENTS:END -->
