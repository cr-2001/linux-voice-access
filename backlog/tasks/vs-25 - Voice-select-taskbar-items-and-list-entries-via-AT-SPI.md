---
id: VS-25
title: Voice-select taskbar items and list entries via AT-SPI
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T05:50:00Z'
labels:
  - from-HS-173
milestone: m-5
dependencies: []
priority: low
ordinal: 233000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'show taskbar' + number selection and 'click item 3' in real lists/comboboxes, matching Windows Voice Access list handling. Scope: AT-SPI list/table traversal + selection actions, taskbar item enumeration; number overlay presentation may reuse the HS-154 overlay machinery if it exists by then. Prerequisites: the named-element card (same pyatspi foundation) and HS-79 findings. Non-goals: system tray icons (security-sensitive, needs its own ruling), grid coordinate fallback. Acceptance: live pick from a combobox and a listbox in two app toolkits; suite unchanged.

---
Migrated from probe HS-173 2026-11-25 (plan HS-176). Original created 2026-11-25T02:33:00Z, last updated 2026-11-25T03:34:00Z.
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
macOS research scope correction: menu/list numbering is the SAME overlay walk as element numbering on macOS (menus always numbered) - fold list/menu numbering into HS-154.2/HS-172; this card keeps ONLY Plasma panel/tray enumeration.

decision-10 evidence: plasmashell exposes task entries (Press x68, 80% named, 10 windows); file-view rows named-but-actionless -> click item N via Selection interface; panel applets thin (58% rect) - applets stay keystroke-bound.
<!-- SECTION:NOTES:END -->
