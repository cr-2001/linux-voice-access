---
id: VS-15
title: Close the active window by voice (behind the confirmation lane)
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-11T21:54:00Z'
labels:
  - from-HS-163
milestone: m-3
dependencies:
  - VS-68
priority: medium
ordinal: 223000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want `close` for the active window by voice. Owner rulings: 2026-12-10 — maximize/restore moved to the geometry card (VS-16) and minimize moved there too (minimize is NOT destructive, so it is not confirmation-gated); this card is the close verb only. `close` waits on the VS-68 confirmation lane — closing is destructive and the name blocklist refuses it outright until confirm exists. When VS-68 lands: KWin close-window action (internal name verified, not assumed) behind the arm-confirm gesture, plus the VS-3.21 deferred tab-close/quit wording reconsidered in the same light.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
## Implementation notes (2026-12-11, both VM guests measured before shipping)

- Close action, BOTH stacks: kglobalshortcutsrc [kwin] `Window Close=Alt+F4,Alt+F4,Close Window` — the only close-shaped kwin action. Live invoke on the executor's exact path (`qdbus-qt6 org.kde.kglobalaccel /component/kwin org.kde.kglobalaccel.Component.invokeShortcut "Window Close"`) closed the active window on each stack (window gone from the KWin list, process gone, rc=0). Map row: `close window` (+`close the window`/`close this window`), kde/kwin/Window Close, confirm = true — the map's first flagged row. No stack gate needed (registered on both).
- Map counts after the row: 78 commands / 100 phrases; blessed SHA aaf4a9de0caf…; consumers: test_grammar + test_commands green, check_map_vocab 100/100 in vocabulary, rescue_guard_matrix unchanged (noisy 14/14, quiet 10/10, guards 0/2).
- Units: t_shipped_map pins resolver (say+aliases -> kde kwin/Window Close, confirm=True, sole flagged row), normalization variants, no shadowing by the map's other 97 phrases, no verb-prefix capture; t_shipped_close_row_lane routes the audited shipped bytes through make_deliver (lane on: arms, yes fires, alias arms, no/other clear, ARMED/FIRED lines name the target; lane off: fires directly). Full loop: 29/29 test files green.
- src seam (1 line): arm_command's log_line now carries the resolved target -> `ARMED command 'close window' -> kde kwin/Window Close`, so ARMED and FIRED log the same action identity.
- Scenario b16_close_window (both stacks PASS): fixture = dedicated `konsole --nofork` renamed via org.kde.konsole.Session.setTitle(1, "VS15CLOSE") — guest has NO xterm and konsole has NO --caption (measured: "konsole: Unknown option 'caption'"); presence read two independent ways (KWin list via probes.windows + `ps -p <pid>`; window pid == konsole pid asserted per leg); per-leg konsole teardown uses pkill BY NAME (-f self-kills the ssh shell, playbook). Legs: panel baseline-vs-armed changed-band proof (wayland 1273x320 / x11 720x186 px in the panel band), yes -> ARMED+FIRED window GONE both oracles + after-shot, no -> CANCELLED present, silence -> EXPIRED present, confirm=off -> no event, closes first contact. Artifacts: /project/voicectl-vm/e2e-runs/b16_close_window-20261211T180708 (wayland), -20261211T180859 (x11). DESIGN.md changelog entry added.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
close window (2 aliases) -> kde kwin/Window Close, confirm = true: arms the VS-68 lane, yes/phrase/gesture fires after revalidation, no/silence cancel, confirm=off direct-fires. Close action read off both guests and live-invoked on each stack before shipping. Proof: t_shipped_map + t_shipped_close_row_lane on audited bytes; b16_close_window PASS both stacks (panel grabs, window list + ps oracles; e2e-runs/b16_close_window-20261211T180708 / -180859); suite 29/29; vocab 100/100; guards 0/2. No perf claims (DoD2 vacuous); tier governed by decision-23. Branch confirm-lane 591275d1e3; host drill pending owner pull.
<!-- SECTION:FINAL_SUMMARY:END -->
