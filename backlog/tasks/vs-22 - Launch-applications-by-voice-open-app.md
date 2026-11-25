---
id: VS-22
title: Launch applications by voice ('open <app>')
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-170
milestone: m-0
dependencies: []
priority: medium
ordinal: 230000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'open firefox', 'open dolphin', 'open konsole' so launching apps is hands-free. Scope: build a launch vocabulary from installed .desktop files (name + normalized spoken forms), new executor action resolving phrase -> desktop entry -> launch, ambiguity (two close names) refused with a log line, per-app map override still wins. Non-goals: opening documents/URLs, 'open file X', window switching (separate card). Acceptance: 5 apps launch live; unit tests for vocabulary build + ambiguity refusal; suite + replay unchanged.

---
Migrated from probe HS-170 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T20:55:00Z.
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
2026-11-25: NOT redundant with the overview type route (owner ruling).
The overview search route (show overview -> speak name -> enter) works and
launches apps, but it is a different, slower UX flow with a different feel;
the owner wants the direct 'open <app>' path. Keep this card's scope as
written: .desktop-derived launch vocabulary + launch executor.
<!-- SECTION:NOTES:END -->
