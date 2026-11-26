---
id: VS-15
title: Close, minimize, maximize and restore the active window by voice
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - from-HS-163
milestone: m-0
dependencies: []
priority: medium
ordinal: 223000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want to say 'close this window', 'minimize', 'maximize', 'restore' so I can run the window lifecycle hands-free. Scope: four map entries + a new 'window' executor action calling kdotool windowclose / windowminimize / windowstate and one inline kwin-script call for maximize (setMaximize - the maximizeMode property is read-only, see docs/research/talon-gap-analysis-2026-11-25.md gap row 1). Works on X11 today and under Plasma Wayland later - kdotool needs no uinput. Non-goals: targeting a window BY NAME (see window-switching card), snapping (separate card). Acceptance: fires reliably in konsole, dolphin and firefox; executor argv unit tests; suite + replay unchanged.

---
Migrated from probe HS-163 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
