---
id: VS-4.4
title: 'Mode cycle: dictation mode vs command-only mode (optional, tray-visible)'
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - from-HS-HS-77.4
milestone: m-0
dependencies: []
parent_task_id: VS-4
priority: medium
ordinal: 197000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want an optional keyboard shortcut (the HS-77.1 Super+V) to cycle between dictation mode (today: miss = paste) and command-only mode (miss = log only, never touches the clipboard), so I can browse with voice commands knowing a mis-heard phrase cannot type anywhere. The paste target and the app class shown in the log are the X INPUT FOCUS - the 2026-11-23 session log shows every command annotated (app mullvad-vpn) while the owner believed they were in a browser/terminal, so the tray/mode indicator is also the honest place to show where commands land. Command-only mode: map hit fires exactly as now; miss logs one line; tray icon/label shows the mode; default stays dictation mode at every start (fail-safe, never a silent command mode).

---
Migrated from probe HS-77.4 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated 2026-11-25T03:34:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Super+V (configurable) cycles mode with tray state updated; restart returns to dictation mode
- [ ] #2 Command-only miss runs no executor, no clipboard write, one stderr log line
- [ ] #3 Dictation mode byte-identical to today; test_commands.py extended for both modes
- [ ] #4 HS-77.1 mode-cycle AC reuses this wiring (cross-check before closing 77.1)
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
Parity scope addendum 2026-11-25 (Windows-VA gap doc G6): the mode machine should include a sleep state on a spoken 'stop listening' / 'start listening' and an always-visible on-screen state cue - explicit state replaces part of the current sentence-vs-command heuristic complexity.

macOS research: draw the mode indicator INSIDE the focused text field at the caret (macOS pattern), not only tray; add recognition earcon + last-command pill confirmation (GOOD-ADDs from macos doc).
<!-- SECTION:NOTES:END -->
