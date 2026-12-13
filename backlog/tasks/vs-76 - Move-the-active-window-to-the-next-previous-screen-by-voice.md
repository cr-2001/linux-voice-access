---
id: VS-76
title: Move the active window to the next/previous screen by voice
status: To Do
assignee: []
created_date: '2026-12-10T23:24:00Z'
updated_date: '2026-12-13T08:37:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: enhancement
ordinal: 300000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want `window to next screen` / `window to previous screen` so I can move a window between monitors by voice, the KWin equivalent of Windows Win+Shift+arrow. Carved out of VS-16 by owner ruling 2026-12-10 to be implemented as its own story. Mechanism: KWin exposes screen-to-screen window actions natively — internal names must be verified from the running session (kglobalshortcutsrc / kglobalaccel), then fired through the `kde` invokeShortcut executor; no geometry arithmetic needed. Acceptance reality: the single-output test guests cannot show the move, so resolver/unit proof runs on the guest and the live proof is the owner's host with a second monitor.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 The two phrases load from the audited map with SHA256SUMS regenerated and the vocab check green
- [ ] #2 Unit tests pin the invokeShortcut argv to the kwin component + verified internal names for both directions, with a loud no-active-window failure
- [ ] #3 Guest check: both phrases resolve and fire the pinned action idempotently on a single-output session without erroring; host live pilot (second monitor) recorded by the owner as the remaining evidence
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
