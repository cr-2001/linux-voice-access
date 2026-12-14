---
id: VS-3.21
title: >-
  voicectl: 'close tab' and 'quit' voice commands - deferred (destructive until
  stability)
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-11T21:54:00Z'
labels:
  - stt
  - commands
  - from-HS-76.22
milestone: m-2
dependencies: []
parent_task_id: VS-3
priority: low
ordinal: 236000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'close tab' (Ctrl+w) and 'quit' (Ctrl+q) added ONLY after the voice stack is stable, so destructive keystrokes never land while recognition is still maturing. Owner ruling 2026-11-25: deliberately withheld from the approved Tier A batch - these are the first destructive voice commands and wait for field stability. Implementation is two map entries once approved; nothing else is needed.

---
Migrated from probe HS-76.22 2026-11-25 (plan HS-176). Original created 2026-11-25T04:22:00Z, last updated 2026-11-25T04:22:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Owner judges the voice stack stable, then approves; entries added, blessed, guard matrix rerun, live drill
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implementation 2026-12-11 (confirm lane, decision-23): rows `close tab` (+ alias close the tab; keys Ctrl+w, konsole in-override Ctrl+Shift+w) and `quit` (+ quit app / exit app; kde kwin/Window Close), both confirm=true. Map 80 commands / 105 phrases, SHA re-blessed; consumers green (test_grammar, test_commands, check_map_vocab 105/105, rescue_guard_matrix 14/14+10/10+guards 0/2; test_uinput keys-target count 26->27). Measured on BOTH guests first: konsole 26.04.3 tab-close = Ctrl+Shift+W (last tab closes the window AND the process; Ctrl+W unbound - bash erase-word; Ctrl+Q unbound - silent no-op, so the card's Ctrl+q suggestion was rejected); firefox 161.0 /usr/bin/firefox tab-close = Ctrl+W, Ctrl+Shift+W unbound; quit candidates kdotool windowclose AND invokeShortcut Window Close both closed a dedicated window cleanly (window+pid gone) on kwin_x11 AND kwin_wayland - the row rides the shipped kde path, no src action added; multi-tab konsole refuses silent window close (own dialog, measured). Tab oracle = AT-SPI page-tab rows (probe_atspi --app konsole); konsole 26 carries constant extra rows Command/Warnings (1 tab->3 rows, 2->4) so only marker-titled tabs count. Units: t_shipped_close_tab_row_lane + t_shipped_quit_row_lane (shipped bytes through make_deliver: arm / yes fires stored row / gate-less direct-fires / blocklist-still-claims-names shadow proof) + t_shipped_map pins and shadow loop over all three flagged rows. Scenario tests/e2e/scenarios/b17_close_tab_quit.py PASS 23/23 BOTH stacks (e2e-runs/b17_close_tab_quit-20261211T194056 wayland, -20261211T193937 x11). Src change (repro-first: first b17 x11 run -20261211T193158 failed the ARMED-chord step): KWin pushes konsole's identity as desktopFileName 'org.kde.konsole' on both stacks while the daemon's exact-only grammar.resolve_target printed the unresolved default in the ARMED/loud line as executors delivered the override chord; grammar.resolve_target deleted, daemon now arms/logs via text.chord_for_app - the resolver the keystroke itself uses (exact id, then reverse-DNS short name; paste-chord precedent). DESIGN.md changelog entry written; guests left clean.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Approval from owner instruction 2026-12-11. Rows both confirm = true: close tab (+alias) keys Ctrl+w with konsole override Ctrl+Shift+w via the in-table (firefox 161 Ctrl+W yes / Ctrl+Shift+W unbound; konsole 26 Ctrl+Shift+W yes, Ctrl+W eaten by bash, Ctrl+Q unbound - the card's old suggestion died on measurement); quit (+quit app/exit app) -> kde kwin/Window Close (only close-shaped kwin action; last-tab close IS a window close, hence the tier). Fix: deleted exact-identity resolve_target, arm/log/deliver share text.chord_for_app (red-first unit from failing b17 run 1; ARMED now names the resolved chord). Proof: per-row shipped-bytes lane tests + shadow loops; b17_close_tab_quit PASS 23/23 both stacks (marker-titled AT-SPI tab oracle, window+pid double oracle; e2e-runs/b17_close_tab_quit-20261211T194056 / -193937); suite 29/29; 80 commands / 105 phrases, vocab 105/105, guards 0/2, blessed e2da5bf8b99f. No perf claims (DoD2 vacuous); decision-23 governs. Branch confirm-lane fac8a56885.
<!-- SECTION:FINAL_SUMMARY:END -->
