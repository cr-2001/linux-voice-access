---
id: VS-17
title: KDE virtual desktop commands by voice
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-165
milestone: m-0
dependencies: []
priority: medium
ordinal: 225000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'go to desktop 2', 'next desktop', 'move window to desktop 3' so multi-desktop work stays hands-free. Scope: three-ish map entries on kdotool set_desktop / set_desktop_for_window / get_num_desktops (talon-gap-analysis gap row 2). Acceptance: live test moving a window across 3 desktops; executor unit tests; suite + replay unchanged.

---
Migrated from probe HS-165 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T06:11:00Z.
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
PROGRESS 2026-11-25: switching half shipped and owner-drilled (round1 7/7, round2 pass): desktop one..ten, next/previous desktop (+ aliases) via kde executor, kwin/Switch to Desktop N objectNames source-verified on v6.6.6; overview digits 1-9 also switch desktops natively. REMAINING: move window to desktop N (kdotool set_desktop_for_window) — never mapped. Also new: overview search + enter/arrows (decision-333) gives a voice window-switching flow that covers part of this lane's intent.
<!-- SECTION:NOTES:END -->
