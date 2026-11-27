---
id: VS-38
title: 'Tray menu entry: toggle voice input from the taskbar icon context menu'
status: Done
assignee: []
created_date: '2026-11-27T02:14:00Z'
updated_date: '2026-11-27T02:35:00Z'
labels:
  - tray
  - activation
milestone: m-0
dependencies: []
priority: high
ordinal: 247000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner request 2026-11-27: right-click on the voicectl taskbar icon must offer
"Toggle voice input" — a second, mouse-driven activation door next to the
D-Bus/shortcut one (VS-33). Motivation: belt-and-braces control path; the
desktop binding is one failure mode the owner doesn't want to trust alone.

Design constraints (from reading ptt.py _handlers + activation.py + tray.py):
- ONE toggle brain. Today Ptt._active drives the physical door and
  activation.make_toggle's internal bit drives the D-Bus door; a third door
  attached to either drifts (arm by key, menu-toggle then no-ops "armed").
  The toggle decision must be derived from the live session state itself
  (session_open predicate), matching how the lock-gate already syncs the
  physical door to reality via ptt_engage/ptt_disarm.
- After any non-physical toggle, sync the Ptt gate (engage_session when it
  armed, disarm when disarmed/refused) so the physical door stays honest.
- Tray is pystray/appindicator (tray.py): add a second MenuItem("Toggle
  voice input") beside the kill item; handler runs the shared toggle on the
  tray loop thread (press/release already tolerate foreign threads); result
  logged one line.
- Gate parity: same press()/release() closures => lockgate fail-closed,
  tray state, debug events by construction (AC1 pattern from VS-33).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 tray menu carries 'Toggle voice input'; clicking it arms/disarms through the shared toggle (headless: fake pystray captures the menu; handler -> injected toggle; daemon test pins tray + activation service share the ONE wrapper)
- [x] #2 toggle state derived from live session state (session_open predicate): arm via fake physical door then toggle via menu -> disarms; refused press keeps gate synced (ptt_disarm called); no independent per-door bits
- [x] #3 host drill: right-click tray icon on Plasma -> toggle arms/disarms; locked screen refuses; notes record evidence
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
Owner direction 2026-11-27 (design intent, no scope): voice commands will eventually arm/disarm detection too — the shared reality-derived toggle is the reuse point (command-gate phrase -> same sync_toggle; no new state). Asymmetry for that future card: DISARM via voice is trivial (session is live, mic on); ARM via voice = passive hotword listening, collides with the privacy invariant (mic muted outside sessions) and is the KWS lane HS-76.2 deliberately excluded from the daemon — needs an owner ruling before it gets a card. Many users may ship without any keybind at all; shortcut + tray stay the optional doors.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Tray context menu gains 'Toggle voice input' above the kill switch. All non-physical doors (D-Bus Toggle, menu click) share ONE stateless brain: the toggle decision reads live session state (LiveSession.is_open / capture-session presence) — the same reality the red/grey icon paints from — and per-door 'I think it's open' bits are deleted. After each non-physical toggle the physical listener's gate is synced (engage_session/disarm, the VS-13 seam pattern) so the next key press always does the normal thing. Gate parity by construction: same press/release closures, lockgate refusal fail-closed. Verification: 20/20 suites incl. new tests/test_tray.py (fake-pystray menu order/raise-survival) and predicate/sync seam tests in test_activation; daemon boot walk clean, zero footprint; host drill 2026-11-27: right-click arms/disarms live, kill item unaffected. Follow-up intent recorded: future voice-command door rides the same shared toggle (VS-35 = hotword lane, separate ruling).
<!-- SECTION:FINAL_SUMMARY:END -->
