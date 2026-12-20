---
id: VS-120
title: 'Tray icon: designed symbolic artwork for the live capture states'
status: To Do
assignee: []
created_date: '2026-12-20T00:27:00Z'
updated_date: '2026-12-20T00:40:00Z'
labels: []
milestone: m-11
dependencies: []
priority: medium
ordinal: 346000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a designed symbolic tray icon, so the capture state reads at a glance — the tray is the only always-visible surface of Linux Voice Access and the current artwork is an unplanned placeholder. The icon reports armed/idle on every toggle and sits above the kill switch, so its legibility is a safety property, not decoration.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Idle and armed states use distinct designed glyphs, recognizable at 22 px on a 1x panel and 44 px on a 2x panel
- [ ] #2 The icon is monochrome symbolic artwork: it follows the system palette in light and dark panels instead of shipping a fixed-color pixmap
- [ ] #3 Arm, disarm, and a refused arm update the same repaint path as the tooltip — no state reaches the tray without an icon change
- [ ] #4 Design source file committed; artwork license recorded and GPL-3.0-or-later compatible
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
