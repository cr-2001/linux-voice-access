---
id: VS-4.2
title: Decide the HID pedal purchase (~$30-40) after keyboard PTT works
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T18:53:00Z'
labels:
  - stt
  - h
  - user
  - decision-needed
  - owner-pending
  - split-from-HS-77
  - from-HS-77.2
milestone: m-6
dependencies: []
parent_task_id: VS-4
priority: medium
ordinal: 139000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Rule on the HID pedal purchase, so the pedal ships only after keyboard PTT works.

docs/voice-control-plan.md next steps 4: the pedal path is a systemd-hwdb KEYBOARD_KEY_<scancode> remap (one-time root edit, no daemon privilege); the Stream Deck path is streamdeck-linux-gui (MIT) + one uaccess rule.

---
Migrated from probe HS-77.2 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-23T17:21:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Owner ruling recorded: buy the pedal (with the remap step) or stay on keyboard PTT.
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
Split from HS-77 2026-11-08.

Wayland weight added 2026-11-26 (decision-6): on Wayland the pedal is the ONLY press+release activation source that needs no new permission (joystick-class evdev nodes already carry uaccess from upstream 70-uaccess.rules) - bound-shortcut activation (new m-0 card) covers toggle mode only. If hold-style push-to-talk is to survive the Wayland migration, this purchase decision is the path.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Owner ruling recorded in-session 2026-11-23: staying on keyboard PTT — no HID pedal purchase. Keyboard trigger work continues under HS-77.1 (Right-Alt hold + mode cycle, still to be proven once the command lane exists).
<!-- SECTION:FINAL_SUMMARY:END -->
