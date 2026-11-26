---
id: VS-14
title: >-
  Replace xdotool key delivery with a uinput executor (Wayland survival
  prerequisite)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T18:53:00Z'
labels:
  - from-HS-162
milestone: m-2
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Correction + scope ruling 2026-11-26 (owner conversation). (1) The description claim "PTT lane already runs uinput, same permission door" is FALSE for shipped code: ptt.py:6 shows the live PTT/toggle listener is a passive pynput X11 (python-xlib/XRecord) read of the Pause key - no evdev, no uinput, no swallow. That line described the planned B5 hardware lane, not the host. (2) Consequence: under Plasma Wayland the activation lane is ALSO dead (pynput is blind to native Wayland key events), not just key injection. Full-system Wayland survival needs BOTH device doors: /dev/input/event* read for activation, /dev/uinput write for injection. (3) OWNER RULING (2026-11-26): the migration must leave the entire system working on Wayland, explicitly including the PTT/voice-detection toggle keybind. Open design decision to settle before implementation: activation route = evdev read of the key (opens the machine-wide keylog door) vs binding the key in Plasma itself via kglobalaccel to a voicectl CLI/D-Bus call (needs NO device permission; matches research rec 5 "prefer D-Bus-service actions"; Handy documents the same workaround). (4) Stale count: AC says "all 15 phrases"; grammar/commands.toml currently has 25 action=keys commands.

OWNER OK 2026-11-26 (AGENTS.md #4 recorded): uinput delivery route selected. Permission mechanism = uaccess tag only: one rule file /etc/udev/rules.d/99-voicectl-uinput.rules ("KERNEL==\"uinput\", TAG+=\"uaccess\"") + /etc/modules-load.d/voicectl-uinput.conf; grant follows the active console seat, revoked on logout/seat change. REJECTED for this deployment: input-group membership (machine-wide keylog + inject grant), private-group pinning. NOT granted: /dev/input/event* read — the activation-lane decision (evdev read vs kglobalaccel-bound toggle) stays open per earlier note and does not block the keys executor. Installer: scripts/install-uinput-rule.sh (idempotent, root, prints resulting ACL; run once on the host; no user/group changes).

Activation-route decision RESOLVED 2026-11-26 (owner, decision-6 item 2): Pause becomes a KDE global shortcut (kglobalaccel) to a voicectl toggle entry point - new card created under m-0. Hold-mode push-to-talk on Plasma 6 is impossible via shortcuts, now with evidence: kglobalaccel/custom shortcuts fire on activation (press edge) only; KWin filters auto-repeat (KeyboardKeyState::Repeated) out of shortcut processing (src/keyboard_input.cpp), and the official KWin 6.0 scripting API page lists NO key-press/release signals (the KWin5-era inputDevice/readInput API did not survive into 6) - so not even a KWin script can detect release. Only clean press+release sources: evdev read (rejected - keylog door), HID pedal (B5, uaccess upstream - VS-4.2), InputCapture portal (future, watch). DoD3 decision entry exists: decision-6 (also records the uaccess grant, clipboard switch, no-screen-capture rulings).
<!-- SECTION:NOTES:END -->
