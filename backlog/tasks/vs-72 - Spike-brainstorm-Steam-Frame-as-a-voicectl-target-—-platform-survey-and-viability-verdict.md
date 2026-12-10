---
id: VS-72
title: >-
  Spike (brainstorm): Steam Frame as a voicectl target — platform survey and
  viability verdict
status: To Do
assignee: []
created_date: '2026-12-10T05:27:00Z'
labels: []
dependencies: []
references:
  - https://partner.steamgames.com/doc/steamframe/debugging
  - https://developer.valvesoftware.com/wiki/Steam_Frame
priority: low
ordinal: 296000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a documented view of whether voicectl could work on Valve's Steam Frame, so that I can decide later whether a headset voice lane deserves real cards or stays parked.

Brainstorming only — no implementation. Known platform ground (verify and expand, do not assume): Steam Frame is Valve's standalone VR headset (announced 2025); it runs SteamOS, an Arch-based distribution with a developer mode and serial/ssh debugging (Steamworks docs); the gaming session is composited by gamescope (micro-compositor), NOT kwin — so none of the KWin DBus/qdbus scripting, KGlobalAccel, or Plasma tray pieces exist here. Every voicectl subsystem needs a yes/no against the Frame: trigger key routing (controller buttons instead of keyboard?), VAD + mic capture (onboard mic array, PipeWire status on the Frame unverified), delivery (uinput vs Steam Input vs nothing — who owns /dev/uinput in the Frame's session?), a11y for the click lane (AT-SPI likely absent in the VR session), paste target (VR apps have no focused text field — dictation needs a real host/Steam-UI text target), tray/status (no Plasma).

Also answer the framing question: what is voice FOR on a headset — dictation into what, commands over what surface (Steam Big-Picture-like UI, browser overlay, desktop mode if/when it ships). FOSS/no-LLM/privacy non-negotiables carry over unchanged; the 0.6B int8 parakeet model's fit against Frame CPU/RAM is an open number, not a blocker for the survey.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Card comments or a docs/spike note record the Frame runtime facts with sources: OS/session compositor, input stack, audio/mic stack, developer-mode access
- [ ] #2 Gap table exists for the five subsystems (trigger, capture/VAD, delivery, a11y/click, paste target + status UI): present / absent / unknown, each marked
- [ ] #3 Verdict written for both lanes separately: dictation-viable or not on the Frame, command-lane viable or not, with the blocking component named if not
- [ ] #4 Owner ruling recorded: split into build-out cards, park, or drop
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
