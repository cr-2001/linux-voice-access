---
id: VS-14
title: >-
  Replace xdotool key delivery with a uinput executor (Wayland survival
  prerequisite)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T15:51:00Z'
labels:
  - from-HS-162
milestone: m-0
dependencies: []
priority: high
ordinal: 222000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voicectl to inject keystrokes through a uinput virtual keyboard instead of xdotool so every key command keeps working when Plasma moves to Wayland. Evidence + full mechanics: docs/research/wayland-voice-control-feasibility-2026-11-25.md (xdotool = X11 XTEST, dead under Wayland; uinput is the only compositor-agnostic injector; PTT lane already runs uinput, same permission door). Scope: new executor in src/voicectl/executors.py (keys target -> uinput key events incl. chords Alt+Left etc.); keep xdotool as config-selectable fallback for X11; keep kdotool for KDE shortcut actions (unchanged - kdotool does KDE shortcuts + window ops, never keys). Verify keysym-to-keycode table incl. media keys (play/pause currently ride xdotool). Acceptance: all 15 phrases fire under X11 as today (live pass), unit tests for the keycode table, config key delivery.backend = xdotool|uinput, replay + suite unchanged, docs updated incl. uinput udev/group requirement (HS-161 lock-screen gate becomes MORE important once injection is universal - cross-ref).

---
Migrated from probe HS-162 2026-11-25 (plan HS-176). Original created 2026-11-25T02:26:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
