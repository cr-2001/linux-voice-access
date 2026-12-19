---
id: VS-116
title: 'Desktop-backend seams: identity, window ops, and shortcuts swappable per DE'
status: To Do
assignee: []
created_date: '2026-12-19T18:41:00Z'
labels: []
milestone: m-14
dependencies: []
priority: medium
type: enhancement
ordinal: 339000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a contributor porting linux-voice-access to a non-KDE desktop, I want desktop-specific behavior behind selectable backends, so that adding a desktop means adding a backend instead of editing the daemon. The 2026-12-19 audit found clean seams already exist for key delivery ([delivery].backend), clipboard (clipboard_tool()), tray (live-flag ladder), overlay (helper pipe + capability gate), capture (PipeWire) and AT-SPI; five surfaces have none: the KWin identity producer (kwinscript.py, kwin_script/main.js — receiver half is DE-neutral), the kde executor (kglobalaccel), window ops (kdotool + kscreen-doctor inside executors.py), KWin Overview detection (text.py), and hint-rect translation. Structural blocker: daemon.py hard-imports kwinscript (daemon.py:39, 2233, 2369, 2387).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
