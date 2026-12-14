---
id: VS-34
title: >-
  Retire hold push-to-talk mode: toggle-only activation after the Wayland
  migration
status: Done
assignee:
  - '@agent'
created_date: '2026-11-26T19:04:00Z'
updated_date: '2026-11-26T19:48:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 243000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Decision-7 (owner ruling 2026-11-26): push-to-talk is removed entirely, not just dropped on Wayland. Audits show neither Windows Voice Access nor macOS Voice Control offers hold; the default mode (voice detection/toggle) is the parity model; no Plasma 6 shortcut can carry release semantics anyway. End state: toggle-only on every stack. SEQUENCE: FIRST in the migration (owner ordering 2026-11-26) - removing the release-edge paths shrinks the session lifecycle to single-mode before VS-33 builds the bound toggle entry against it; removal never strands a running stack because toggle activation survives on X11 via pynput until VS-33 lands. Hard bound: done before any Wayland session switch. Historical cards, docs/voice-control-plan.md, and research docs keep their historical wording; this card removes only LIVE surfaces.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Config: [ptt].mode accepts only "toggle"; "hold" fails at config load with an explicit error naming decision-7; --mode hold on voicectl.ptt CLI removed the same way
- [x] #2 Code: release-edge session close paths removed from ptt.py/daemon.py (and any dead helpers in vad.py/tray.py/debuglog.py); held_s/released_by debug fields either retire or get redefined for toggle sessions - whichever way, VS-3.19's audit scope is updated in a note on its card before this one closes
- [x] #3 Docs: README trigger section, voicectl.example.toml [ptt].mode comment block, DESIGN.md wake line updated to toggle-only (the deprecation marker lands here); AGENTS.md working-style already amended 2026-11-26
- [x] #4 Tests: every suite runs with hold removed (test_live/test_paste/test_lockgate/test_commands at minimum green headless); no test asserts hold behavior any more
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Map every live hold surface: ptt.py (ptt_mode validation, release-edge close, CLI --mode), daemon.py (hold branches in session lifecycle, rescue interactions), tray.py/vad.py/debuglog.py (mode display, held_s/released_by fields). 2. Config: [ptt].mode only "toggle"; "hold" rejected at load naming decision-7; CLI --mode hold same. 3. Remove release-edge paths; decide held_s/released_by: keep fields redefined for toggle (held_s=armed duration, released_by=disarm cause press|cap|killswitch|lock|abort) - cheapest, keeps lockgate/rescue consumers and test_lockgate green; update VS-3.19 note with the redefinition. 4. Docs: README trigger section, voicectl.example.toml mode block, DESIGN wake line -> plain toggle-only. 5. Full headless suite; then owner X11 sanity (arm/disarm by press) before close.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented 2026-11-26, headless-verified. AC1: ptt_mode() raises on any value != "toggle" (message names decision-7; proven live: [ptt].mode hold -> ValueError), --mode removed from both CLIs (grep count 0). AC2: Ptt is single-mode (no mode param, _held/repeat-hold gate deleted; _down gate + _active keep VS-13 rollback/disarm/engage semantics); LiveSession has no mode param, the three self._mode=="toggle" conditionals collapsed (refusal-rearm, abort-rearm, speech-mode gate skip + rescuer speech_mode_s); held_s/released_by confirmed rescue-domain and UNTOUCHED (VS-3.19 note updated). AC3: README trigger section, voicectl.example.toml + voicectl.toml mode blocks, DESIGN wake line all toggle-only; AGENTS.md amended at ruling time. AC4: all 16 test files green (lockgate hold cases converted to toggle or deleted: lost-keyup disarm test converted, refused-press hold block deleted, t_hold_mode_never_rearms deleted — replaced semantics already covered by toggle tests; rescue hold-control deleted, gate-routing covered by t_rescue_candidate_pastes_command_once); grep proves zero _held/mode= left in tests. PENDING OWNER: X11 sanity (Pause press arms, press again disarms) + diff review before Done/commit.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Push-to-talk retired per decision-7; voice detection (toggle) is the only trigger. Ptt/LiveSession dropped all mode plumbing, ptt_mode() rejects every non-toggle value, --mode gone from both CLIs; held_s/released_by kept as rescue fields (VS-3.19 checked). 16/16 test files green; owner ran the X11 sanity drill on the restarted daemon and committed e9a3f91 as good.
<!-- SECTION:FINAL_SUMMARY:END -->
