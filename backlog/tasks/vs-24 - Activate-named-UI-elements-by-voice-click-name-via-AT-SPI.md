---
id: VS-24
title: Activate named UI elements by voice ('click <name>') via AT-SPI
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-172
milestone: m-0
dependencies: []
priority: medium
ordinal: 232000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'click <element name>' (and 'focus on <name>') to press real buttons and toggles in any app so I can operate dialogs and settings hands-free. Scope: AT-SPI2 walk (pyatspi) resolving name + role with Voice-Access-style partial matching + Action.doAction/Toggle; the mechanics and Linux exposure caveats (Qt lazy bridge, Chromium/Electron --force-renderer-accessibility, name quality) are documented in docs/research/windows-voice-access-gap-analysis-2026-11-25.md G1. HARD PREREQUISITE: HS-79 probe results (bridge present? which apps expose what?) - do not start before it closes; its findings may resize this card. Non-goals: numbered overlay and grid fallback (HS-154.2), mouse coordinates. Acceptance: press named elements live in a GTK app, a Qt app and Firefox behind the flag; unit tests against a fixture AT-SPI tree; suite + replay unchanged.

---
Migrated from probe HS-172 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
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
macOS research: AX->AT-SPI mapping is 1:1 (AXPress/doAction, getExtents, Text; AT-SPI even exposes action NAMES for free matching). Real deltas: Chromium/Electron need --force-renderer-accessibility on Linux (auto on macOS) + no per-character extents guarantee. Leave a slot for a later offline re-ranker (Apple Intelligence-style 'tap the blue button').
<!-- SECTION:NOTES:END -->
