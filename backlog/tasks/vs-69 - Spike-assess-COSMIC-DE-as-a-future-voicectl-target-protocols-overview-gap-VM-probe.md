---
id: VS-69
title: >-
  Spike: assess COSMIC DE as a future voicectl target (protocols, overview gap,
  VM probe)
status: To Do
assignee: []
created_date: '2026-12-02T03:04:00Z'
labels:
  - spike
dependencies: []
references:
  - https://wayland.app/protocols/cosmic-toplevel-management-unstable-v1
  - https://github.com/pop-os/cosmic-comp/issues/2391
  - https://github.com/pop-os/libcosmic/issues/1098
priority: low
ordinal: 293000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a scored read on whether voicectl could run against COSMIC Wayland protocols so that a future desktop move does not strand voice control.

Context (2026-12-02 research, from the probe session): COSMIC Epoch 1.12 / Pop!_OS 26.04 shipped Dec 2026; Rust DE by System76. Control surface found: cosmic-toplevel-management-v1 v4 (activate/close/min/max/fullscreen; cosmic-comp supports since 1.11), cosmic-workspace-v2 (desktop list+activate), cosmic-toplevel-info (focused window, title, app_id - estin/cos-cli demos the query side). Input injection: uinput keeps working kernel-level; libei EI sockets are the native path (cosmic-osk already uses one). Gaps: no window move/resize or work-area API (cosmic-comp#2391 open with Nov 2026 gap inventory), overview has NO client API (kwin-overview features = reimplementation), AT-SPI immature: libcosmic screen-reader content broken (#1098), bridge eats numpad (#3870), cosmic-atspi-v1 a deprecated temporary keyboard-grab protocol. No upstream voice-control epic exists; #2391 shows appetite for scripting surfaces.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 COSMIC runs in the dev VM (vm.sh); capture the live advertised protocol list and check cosmic-toplevel-info + workspace-v2 presence
- [ ] #2 Prototype window-activate + desktop-switch against cosmic-comp from a tiny client; record what breaks
- [ ] #3 Write voicectl/docs/research/cosmic-de-integration.md: protocol map, gap table vs current command map, go/no-go verdict
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
