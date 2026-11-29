---
id: VS-63
title: 'PARKED: backend parity drill - xdotool vs uinput across the X11 stack'
status: To Do
assignee: []
created_date: '2026-11-29T16:52:00Z'
labels:
  - deferred
  - testing
milestone: m-7
dependencies: []
priority: low
ordinal: 284000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
PARKED by owner 2026-11-29: owner is Wayland-first, no X11 work wanted today. Same scenario suite run twice flipping [delivery].backend xdotool/uinput (and the X11 stack) to make the both-stacks rule executable. Reopen when the owner asks for X11 regression work.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
