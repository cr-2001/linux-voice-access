---
id: VS-25
title: Voice-select taskbar items and list entries via AT-SPI
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T17:31:00Z'
labels:
  - from-HS-173
milestone: m-5
dependencies: []
priority: medium
ordinal: 233000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want taskbar/panel entries always reachable by voice and 'click item 3' in real lists/comboboxes. DESIGN AS RULED 2026-11-28 (owner): every click resolution runs against the focused app PLUS the plasmashell app node — no 'show taskbar' ceremony; a candidate's breadcrumb shows 'panel:' for taskbar/desktop entries so ambiguity listings say which is which; panel entries never outrank focused-app content on a tie. Taskbar entries fire their exposed Press action (probe: Press x68, 80% named). Lists/comboboxes: 'click item N' via the Selection interface (file-view rows are named-but-Actionless — decision-10 evidence). Non-goals: system tray icons (security-sensitive, own ruling), grid coordinate fallback, panel applets (58% rect — keystroke-bound). Acceptance: 'click <app>' raises a window from inside another app; panel-vs-app tie lists both with breadcrumbs; live pick from a combobox and a listbox in two toolkits; suite green; bench artifact.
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

Owner ruling 2026-11-28: plasmashell-always-in-scope design approved; this card carries it (was: 'show taskbar' + numbers). Complements the VS-24 exclusivity work (background windows never clickable; active window = focused app only).
<!-- SECTION:NOTES:END -->
