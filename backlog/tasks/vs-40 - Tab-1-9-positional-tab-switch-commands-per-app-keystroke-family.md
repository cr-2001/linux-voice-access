---
id: VS-40
title: 'Tab 1-9: positional tab switch commands (per-app keystroke family)'
status: To Do
assignee: []
created_date: '2026-11-27T07:31:00Z'
labels:
  - commands
milestone: m-5
dependencies: []
priority: medium
ordinal: 249000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'tab 1' ... 'tab 9' to jump to the Nth tab in the focused app. Static phrase family with per-app targets via [command.in] (same mechanism as 'page down'): Konsole Ctrl+1..9, Firefox/LibreWolf Ctrl+1..8 (9 = last-tab behavior: verify on host). Owner ruling 2026-11-28: useful, but NOT sufficient for Firefox workflows with dozens-to-hundreds of tabs — the full solution is the named/numbered tab surface (VS-8.2 overlay lane + role-filtered tab matching); do not let this card imply that problem is solved. Acceptance: live switch proof in konsole + a browser; phrases re-blessed + vocab check green; tests green.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
