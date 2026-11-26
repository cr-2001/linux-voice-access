---
id: VS-34
title: >-
  Retire hold push-to-talk mode: toggle-only activation after the Wayland
  migration
status: To Do
assignee: []
created_date: '2026-11-26T19:04:00Z'
updated_date: '2026-11-26T19:28:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 243000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Decision-7 (owner ruling 2026-11-26): push-to-talk is removed entirely, not just dropped on Wayland. Audits show neither Windows Voice Access nor macOS Voice Control offers hold; the default mode (voice detection/toggle) is the parity model; no Plasma 6 shortcut can carry release semantics anyway. End state: toggle-only on every stack. SEQUENCE: FIRST in the migration (owner ordering 2026-11-26) - removing the release-edge paths shrinks the session lifecycle to single-mode before VS-33 builds the bound toggle entry against it; removal never strands a running stack because toggle activation survives on X11 via pynput until VS-33 lands. Hard bound: done before any Wayland session switch. Historical cards, docs/voice-control-plan.md, and research docs keep their historical wording; this card removes only LIVE surfaces.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Config: [ptt].mode accepts only "toggle"; "hold" fails at config load with an explicit error naming decision-7; --mode hold on voicectl.ptt CLI removed the same way
- [ ] #2 Code: release-edge session close paths removed from ptt.py/daemon.py (and any dead helpers in vad.py/tray.py/debuglog.py); held_s/released_by debug fields either retire or get redefined for toggle sessions - whichever way, VS-3.19's audit scope is updated in a note on its card before this one closes
- [ ] #3 Docs: README trigger section, voicectl.example.toml [ptt].mode comment block, DESIGN.md wake line updated to toggle-only (the deprecation marker lands here); AGENTS.md working-style already amended 2026-11-26
- [ ] #4 Tests: every suite runs with hold removed (test_live/test_paste/test_lockgate/test_commands at minimum green headless); no test asserts hold behavior any more
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
