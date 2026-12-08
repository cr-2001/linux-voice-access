---
id: VS-4
title: >-
  Ship command-map v1 as a reviewed, sha256-audited TOML with the per-app-class
  keymap
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-08T16:50:00Z'
labels:
  - stt
  - h
  - user
  - owner-pending
  - from-HS-77
milestone: m-2
dependencies: []
priority: medium
ordinal: 77000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Ship command-map v1 (5-10 intents, per-app-class keymaps), so the common commands just work in each app class.

Legacy B3, deliverable 1 of 3: 5-10 intents (page up/down, scroll, overview/grid, switch window, desktop next/prev, press <key>, launch <app>, media play/pause) as a reviewed TOML; the per-app-class keymap table IS the "just works" layer (EasySpeak's 12 flat keysyms prove the shallow version fails). All zero-privilege X11/KDE.

---
Migrated from probe HS-77 2026-11-25 (plan HS-176). Original created 2026-11-08T05:14:00Z, last updated 2026-11-08T07:44:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 5–10 intents as a reviewed, sha256-audited TOML with the per-app-class keymap table; keyboard PTT proven first, then the ~$30–40 HID pedal purchase decision.
- [ ] #2 command-map v1 exists as a reviewed TOML with a sha256 audit trail and the per-app-class keymap table (Konsole Shift+Prior, browser Prior, reader space, wheel 4/5, kglobalaccel, alt+Tab XTEST, systemd-run --user).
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
Next steps 3: command-map v1 (5–10 phrases incl. overview / page-down / scroll) as a reviewed TOML; the per-app-class keymap table IS the "just works" layer (EasySpeak's 12 flat keysyms prove the shallow version fails).
Decision-locked command set v1 (all zero-privilege X11/KDE): page up/down (Konsole Shift+Prior, browser Prior, reader space), scroll up/down (wheel 4/5), overview / grid view (kglobalaccel invokeShortcut), switch window (alt+Tab XTEST), desktop next/prev (kdotool or kglobalaccel), press <key>, launch <app> (systemd-run --user), media play/pause.
Hotkeys: hold Right-Alt (TBD) = PTT; Super+V cycles off→PTT→hot-mic; Super+Shift+E picks the engine profile (fast / accurate / terms); Super+Shift+X kills.
Next steps 4: pedal purchase decision (~$30–40 HID pedal) after keyboard PTT works; pedal path = systemd-hwdb KEYBOARD_KEY_<scancode>= remap (one-time root edit, no daemon privilege); Stream Deck path = streamdeck-linux-gui (MIT) + one uaccess rule.

Split 2026-11-08: keyboard-PTT proof and the pedal purchase decision are children. Evidence: docs/voice-control-plan.md next steps 3 and 4; the hotkey set (hold Right-Alt = PTT, Super+V cycles off→PTT→hot-mic, Super+Shift+E engine profile, Super+Shift+X kill).

CLOSED by owner ruling 2026-12-08: umbrella complete. Both ACs shipped and test-enforced — grammar/commands.toml (54 commands, reviewed like an outbox script), grammar/SHA256SUMS pinned by test_grammar t_audit, per-app-class [command.in] keymap (reload F5 Konsole/Dolphin etc.) — children VS-4.1/4.2/4.3/4.5/4.6 Done (4.6 concluded not-a-bug via decision-20). Sole open child VS-4.4 (mode cycle dictation vs command-only) stands alone and needs a re-scope: its off→PTT→hot-mic framing predates decision-7's PTT retirement.
<!-- SECTION:NOTES:END -->
