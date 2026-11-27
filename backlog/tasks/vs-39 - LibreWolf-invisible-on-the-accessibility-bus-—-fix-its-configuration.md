---
id: VS-39
title: LibreWolf invisible on the accessibility bus — fix its configuration
status: To Do
assignee: []
created_date: '2026-11-27T07:31:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: high
type: bug
ordinal: 248000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want LibreWolf as clickable by voice as Firefox is. Live evidence 2026-11-28 (debug-captures session-20261127T071312): every 'click ...' in LibreWolf returns 'atspi: nothing clickable for librewolf — either it is not on the accessibility bus or its tree is empty', while Firefox on the same box resolves web content fine. Prime suspects: (1) Flatpak sandbox lacks talk-name=org.a11y.Bus (Flathub Firefox grants it; LibreWolf's manifest may not) — 'flatpak info <id> | grep -A6 permissions', fix 'flatpak override --user --talk-name=org.a11y.Bus <id>'; (2) a hardened pref accessibility.force_disabled=1. Acceptance: python3 bench/probe_atspi.py --list-apps shows a librewolf node with a non-trivial tree, and 'click <name>' activates an element live; the working fix documented (README atspi section + decision or VS-24 note).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
