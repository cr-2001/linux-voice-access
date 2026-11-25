---
id: VS-3.6
title: >-
  Dictation paste chord: terminals ignore Ctrl+V (Konsole pastes with
  Ctrl+Shift+V) - make the chord configurable
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-76.6
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 193000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation output to land in terminal emulators too, so that the transcript works where I actually work. Observed 2026-11-23 (B2 acceptance): paste lands fine in Kate, nothing appears in Konsole (the terminal hosting omp). Diagnosis: text.py pastes by synthesizing Ctrl+V via XTEST; Konsole binds paste to Ctrl+Shift+V and Ctrl+V is unmapped/readline quoted-insert in the shell, so the keystroke is silently ignored. Fix: [exec] paste_keys config for a global chord plus per-app overrides by window class (seed of the command-lane app map v1). Acceptance: dictation pastes into Kate AND Konsole; unknown apps keep Ctrl+V default.

---
Migrated from probe HS-76.6 2026-11-25 (plan HS-176). Original created 2026-11-23T05:11:00Z, last updated 2026-11-23T17:12:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. text.py: pure parse_chord (ctrl/shift/alt/meta + one key token) + chord_for_app(app_class, default, overrides); built-in defaults paste_keys=ctrl+v, paste_keys_by_class={konsole: ctrl+shift+v}. 2. text.py: focused_window_class() via python-xlib (pynput dep, lazy import): X input focus get_wm_class -> class lower; _NET_ACTIVE_WINDOW fallback; never raises, degrades to default chord (latched one-line stderr note). 3. paste_text gains paste_keys/paste_keys_by_class args; _send_ctrl_v becomes _send_chord(chord, controller=None) with injectable controller (headless test seam); clipboard save/restore untouched. 4. daemon.py: exec_paste_keys() config loader ([exec].paste_keys + [exec].paste_keys_by_class merged over built-ins, parse-validated at startup -> rc 2 on typo); wire both paste call sites; --restore-ms help reworded. 5. voicectl.example.toml [exec] docs (xprop WM_CLASS hint). 6. tests/test_paste.py headless: parser, resolver merge rules, no-DISPLAY honesty, exact press/tap/release sequence via fake controller, paste_text wiring konsole->ctrl+shift+v with stubbed xclip. 7. DESIGN.md pipeline 6 line + changelog. Owner acceptance: restart daemon, dictate into Konsole AND Kate.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented (voicectl, uncommitted): text.py gains parse_chord/chord_for_app/focused_window_class + _send_chord (replaces _send_ctrl_v; injectable controller = headless seam); paste_text resolves chord per paste from WM_CLASS class; daemon exec_paste_keys() loads+validates [exec].paste_keys/[exec].paste_keys_by_class at startup (rc 2 on typo, message names the key); built-in defaults ctrl+v + konsole=ctrl+shift+v (no host config edit needed). X focus via python-xlib (pynput dep, lazy, never raises, latched one-line note). tests/test_paste.py 42/42 headless green; test_live.py regression green; bad-chord startup rc 2 verified. Owner host acceptance: restart the voicectl user unit, dictate into Konsole (lands) AND Kate (lands, still ctrl+v).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Per-app paste chord shipped (voicectl 9223d2f) and owner-verified on the host 2026-11-23: dictation pastes into Konsole (Ctrl+Shift+V built-in seed) AND Kate (default Ctrl+V unchanged); unknown apps keep the default. Mechanism: text.py resolves the chord per paste from the focused window's WM_CLASS class (python-xlib input focus, lazy import, degrades to the global default with one latched note); [exec].paste_keys + [exec].paste_keys_by_class config merged over built-ins, parse-validated at startup (rc 2, names the key) — the by-class table is the seed of the HS-77 app map. Proof: tests/test_paste.py 42/42 headless (parser, resolution, event sequence, config merge), test_live.py regression green. No new host package (python-xlib rides pynput). No host config edit needed. Decision-324 recorded; state.md + host-profile.md refreshed; voice-control-plan.md demoted to research record.
<!-- SECTION:FINAL_SUMMARY:END -->
