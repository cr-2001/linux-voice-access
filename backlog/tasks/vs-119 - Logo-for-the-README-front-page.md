---
id: VS-119
title: Logo for the README front page
status: To Do
assignee: []
created_date: '2026-12-20T00:26:00Z'
updated_date: '2026-12-20T08:03:00Z'
labels:
  - showcase
milestone: m-11
dependencies: []
priority: medium
ordinal: 345000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a small logo at the top of the README, so the project reads as a finished product rather than a loose collection of scripts, and stays recognizable across docs, packaging, and the tray. The README today opens with no artwork; the logo is the one visual that never goes stale the way screenshots do.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A vector source (SVG) committed in the repo is referenced at the top of README.md
- [ ] #2 The mark stays legible at GitHub header size in both the light and the dark theme (checked in both)
- [ ] #3 The artwork license is GPL-3.0-or-later compatible and recorded next to the file (CC0 or CC-BY with an attribution note)
- [ ] #4 The mark survives a monochrome 32 px render (tray and packaging candidate reuse)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-12-20: hero art landed — docs/assets/logo-hero.webp, rendered in the README header. Remaining: small-format icon variants (repo avatar, package icon) and the tray redraw (VS-120).
<!-- SECTION:NOTES:END -->
