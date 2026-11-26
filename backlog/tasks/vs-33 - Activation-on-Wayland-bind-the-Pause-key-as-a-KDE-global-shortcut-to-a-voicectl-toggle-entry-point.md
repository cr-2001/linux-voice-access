---
id: VS-33
title: >-
  Activation on Wayland: bind the Pause key as a KDE global shortcut to a
  voicectl toggle entry point
status: To Do
assignee: []
created_date: '2026-11-26T18:53:00Z'
updated_date: '2026-11-26T19:28:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 242000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Wayland ruling (decision-6 item 2): the shipped activation listener (ptt.py) is a passive pynput/X11 read of the Pause key and is blind to native Wayland input, so voice detection dies on Wayland unless activation is re-expressed. Ruled route: bind the key in the desktop itself - System Settings custom shortcut (kglobalaccel) invoking a voicectl toggle command - zero device permissions, the sanctioned Wayland pattern (Handy does exactly this; research rec 5 calls D-Bus-service actions the cheapest Wayland insurance). Hold-style push-to-talk is out of scope here (no Plasma 6 shortcut API reports key release; decision-6 item 2) - hold stays with the B5 pedal lane (VS-4.2). The evdev-read alternative was rejected (machine-wide keylog door).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A toggle entry point exists (CLI subcommand and/or user D-Bus method) that arms/disarms a voice-detection session through the SAME gates as a physical press: lockgate refusal fail-closed, tray state update, press/locked debug events; tests cover gate parity headless
- [ ] #2 Config picks the activation source (current pynput listener vs bound-shortcut mode); with the bind source active the daemon must not also act on pynput - one press, exactly one toggle (double-toggle hazard tested)
- [ ] #3 Install docs: exact KDE binding steps (custom shortcut -> command) and an optional importable kshortcutsrc snippet; README states hold-mode needs the pedal on any stack
- [ ] #4 X11 acceptance: with the binding active, one Pause press arms, another disarms, lock-screen refusal still holds (owner host drill); Wayland acceptance follows the first Wayland session on the host
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Sequencing note 2026-11-26 (decision-7): VS-34 (retire hold, toggle-only) runs AFTER this card is accepted - the bound toggle entry point must exist before the hold/release paths come out.

Sequencing REVERSED 2026-11-26 (owner): VS-34 (retire hold) now runs FIRST - build this card against the simplified single-mode (toggle-only) session lifecycle. The earlier "after VS-33" note was over-conservative: pynput toggle keeps X11 covered regardless of order.
<!-- SECTION:NOTES:END -->
