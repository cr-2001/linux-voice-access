---
id: VS-75
title: >-
  Visual snap-layout picker: show tiling zones on screen and place the window by
  voice (KWin tiling integration, possible upstream contribution)
status: To Do
assignee: []
created_date: '2026-12-10T22:46:00Z'
labels: []
dependencies: []
priority: low
type: spike
ordinal: 299000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a `show layouts`-style visual picker — snap zones drawn over the screen, spoken number places the focused window — so tiling by voice needs no memorized direction phrases. OWNER RULING 2026-12-10: wanted, explicitly NOT currently planned; filed as this parked spike so the idea is not lost. Shape of the work: the zone overlay can reuse the decision-21 layer-shell chip helper (display-only, proven on the wayland guest); placement should drive KWin 6.2+ native tiling rather than recomputing geometry, so the spike must map what KWin exposes to the outside (invokable actions, scripting D-Bus, kdotool) and name precisely what a picker needs that KWin does not expose today. Where KWin lacks the surface, a KDE source contribution is the expected outcome, not a blocker excuse. Non-goals: replacing the plain snap phrases (VS-16); any X11-only path without a recorded exception.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A spike note (docs/research/ or card comments) maps KWin 6 tiling external surfaces — invokable action names, scripting API, kdotool reach — against what a zone picker needs, with a present/absent verdict per capability
- [ ] #2 Either a proof-of-concept on the wayland guest draws a minimal zone overlay via the layer-shell helper and completes one voice-number placement end to end, or the note names the exact upstream gap with a proposed patch surface and an upstream issue/patch plan
- [ ] #3 An owner ruling recorded on the card: build-out cards, upstream-first, or park indefinitely
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
