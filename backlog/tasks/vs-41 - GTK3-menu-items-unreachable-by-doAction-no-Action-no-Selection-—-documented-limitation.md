---
id: VS-41
title: >-
  GTK3 menu items unreachable by doAction (no Action, no Selection) — documented
  limitation
status: To Do
assignee: []
created_date: '2026-11-27T07:44:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: medium
type: bug
ordinal: 251000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want to know exactly which widgets voice clicking cannot reach. Measured 2026-11-28 on Transmission (transmission-gtk, GTK3, Fedora 43): menu-bar items carry actions:[] and states:[] over the bus (bench dump /tmp/tr.jsonl), and the menu bar exposes no Selection interface (querySelection -> NotImplementedError; selectChild experiment: no menu opened). Same app's toggle buttons DO expose 'click' and stay clickable, so this is scoped to GTK3 menu-bar/menu items only. Qt (ShowMenu/Press) and Gecko (press/jump) are unaffected. Orca activates these menus via synthetic keystrokes — banned for voicectl (decision-10, VS-6 AC: no keystrokes). Consequences to record: README/DESIGN state GTK3 menus are keyboard-lane only (F10/arrow keys via existing keys commands); VS-24 GTK acceptance runs on action-bearing widgets (toggle buttons), not menus. Re-open triggers: a GTK3 app the admin actually uses needs menu clicks by voice (options then: owner-approved exception for keystroke menu-open, or GTK4 migration path).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
