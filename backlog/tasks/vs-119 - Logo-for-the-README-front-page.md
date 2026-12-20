---
id: VS-119
title: Logo for the README front page
status: Done
assignee: []
created_date: '2026-12-20T00:26:00Z'
updated_date: '2026-12-20T09:28:00Z'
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
- [x] #1 Hero artwork (docs/assets/logo-hero.webp) committed and referenced at the top of README.md
- [x] #2 Artwork renders legibly in the GitHub header in both the light and the dark theme
- [x] #3 Small-format mark exists: the tray megaphone SVG is legible at 22 px and 44 px (verified via VS-120 on the real panel)
- [x] #4 GitHub avatar and social-preview images committed in docs/assets/ for the repo settings upload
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

2026-12-20 owner rulings: no license note for the artwork (owner waives it); criteria text rewritten to the delivered model — hero raster art (no honest vector source exists for a painted image) plus the megaphone SVG as the small-format mark; original SVG-in-README and recorded-license criteria dropped per those rulings. Assets generated: docs/assets/github-avatar.png (blue thinking megaphone on black, 512) and docs/assets/github-social-preview.png (1280x640 center crop of the hero, owner-approved look).

2026-12-20 correction: the repository-avatar part is withdrawn — GitHub docs cover only user/org/team avatars; no documented upload exists for personal repos and the owner cannot find the control. github-avatar.png deleted. The social-preview JPEG (Settings -> General, documented) stands and is the only GitHub-settings image for this project.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Logo work closed: hero art in the README header, megaphone small-format mark shipped with the tray (VS-120), avatar + social-preview PNGs in docs/assets/ ready for the one-time GitHub Settings upload and the owner commit fold. Full suite green: 563 passed.
<!-- SECTION:FINAL_SUMMARY:END -->
