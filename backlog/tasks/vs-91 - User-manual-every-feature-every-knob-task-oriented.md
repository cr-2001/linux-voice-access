---
id: VS-91
title: 'User manual: every feature, every knob, task-oriented'
status: To Do
assignee: []
created_date: '2026-12-14T00:56:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
priority: high
type: enhancement
ordinal: 314000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user (and as the owner six months from now), I want an instruction manual that lists every voice feature that actually ships and every configuration knob that actually exists, so I can run voicectl from a clean Fedora KDE install using the docs alone. Today that knowledge is scattered across backlog cards, docs/DESIGN.md prose and the audited command map; none of it reads as a manual. Content basis 2026-12-14: grammar/commands.toml carries 85 commands / 113 phrases - the manual must cover all of them grouped by capability, plus the config keys (ptt.mode toggle with hold deprecated, exec.confirm tiers, clipboard seam, rescue lane), the tray capture states, the confirm panel workflow, dictation, hints/what-can-I-click, numbered candidates, and the privacy invariants.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A docs/manual/ set exists with one page per capability area (getting started; voice detection and the tray; command map editing and its audit trail; window commands incl. screens/tiling/desktops; media; dictation incl. clipboard seam; hints and click-by-name; confirmation panel; troubleshooting) written to docs/WRITING.md
- [ ] #2 A say-what-happens table covers all shipped grammar rows: every say= string in grammar/commands.toml appears exactly once in the manual, and every manual row exists in the map (script-checked both directions)
- [ ] #3 A configuration reference documents every key the code reads (grep of the config loader), each with default, effect and the shipped default voicectl.toml shown
- [ ] #4 A cold-start walk-through section works on a fresh guest: steps reproduce a working session on a clean Fedora KDE install, with the model download script and the uinput install script by name
- [ ] #5 Push-to-talk (hold) is documented only as deprecated with its retirement note, never taught as the default
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
