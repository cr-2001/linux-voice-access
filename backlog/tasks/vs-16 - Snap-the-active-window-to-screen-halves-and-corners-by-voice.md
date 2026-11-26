---
id: VS-16
title: Snap the active window to screen halves and corners by voice
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - from-HS-164
milestone: m-0
dependencies: []
priority: medium
ordinal: 224000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'snap left', 'snap right', 'snap top-left' style commands so I can tile windows hands-free. Scope: directional snap grammar mapped via KWin tiling global shortcuts (Meta+arrows / Meta+shift+arrows, verify exact names on this host) fired through kdotool shortcut, or geometry arithmetic via kdotool getwindowgeometry + windowsize + windowmove where shortcuts fall short (kdotool has no maximized_horz/vert, per talon-gap-analysis gap row 4). Non-goals: a visual snap-layout picker - Windows Voice Access has none either (see windows-voice-access gap doc). Acceptance: snap left/right/top-left/top-right live-tested in the four apps I use most; suite + replay unchanged.

---
Migrated from probe HS-164 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
