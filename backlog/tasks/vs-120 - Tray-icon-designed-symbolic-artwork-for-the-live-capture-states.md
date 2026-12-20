---
id: VS-120
title: 'Tray icon: designed symbolic artwork for the live capture states'
status: Done
assignee: []
created_date: '2026-12-20T00:27:00Z'
updated_date: '2026-12-20T09:12:00Z'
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
- [x] #1 Idle and armed states use distinct designed glyphs, recognizable at 22 px on a 1x panel and 44 px on a 2x panel
- [ ] #2 The icon is monochrome symbolic artwork: it follows the system palette in light and dark panels instead of shipping a fixed-color pixmap
- [x] #3 Arm, disarm, and a refused arm update the same repaint path as the tooltip — no state reaches the tray without an icon change
- [x] #4 Design source file committed; artwork license recorded and GPL-3.0-or-later compatible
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
2026-12-20 implementation landed (commit 1dd1394): docs/assets/tray-megaphone.svg source + 44px PNGs in package assets/; tray.py loads per-state PNGs; daemon worker claims think per segment with try/finally restoring rec for any still-open session (blue cannot stick: every per-segment exit re-runs the finally; released sessions end via release()->idle, kills exit the process). 3 new tests; full gate 562 passed. AC#1: states are distinguished by color (gray idle / red listening / blue thinking) per the owner color ruling today — same glyph, colored states; 22/44px renders verified in mock grid. AC#2 (system-palette symbolic) is superseded by that color ruling; native-SNI theming stays future work. AC#3: every set_state() goes through the one repaint path that also retitles. AC#4: SVG committed; artwork original to this project, GPL-3.0-or-later. Remaining before Done: real-daemon pilot in the guest VM — panel screenshot of all three states per pilot doctrine.

2026-12-20 host acceptance: owner ran the live daemon on the real Plasma panel and signed off on the artwork and states (closes the pilot requirement; no VM round needed). Icon enlarged twice en route: pixmap now cropped tight to the glyph (95% height fill) per owner panel reports. DoD: bench artifact N/A (no perf claims made); decision record N/A (color ruling + fill lesson recorded in these notes; no architecture change); DESIGN.md carries no icon-pixel claims, nothing to update.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Megaphone tray icon shipped: SVG source (docs/assets/tray-megaphone.svg) -> three 44px-height PNGs in package assets; tray.py loads per-state images; blue thinking state claimed at speech onset (reader) and released at delivery via a per-segment try/finally, so it cannot stick. States owner-verified on the real panel. Commits 09e7429 + b86a734.
<!-- SECTION:FINAL_SUMMARY:END -->
