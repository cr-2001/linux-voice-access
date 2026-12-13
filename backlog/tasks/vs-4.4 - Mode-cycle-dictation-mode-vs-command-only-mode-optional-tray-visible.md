---
id: VS-4.4
title: >-
  Three voice-switched modes: 'command mode', 'default mode', 'dictation mode'
  for the router
status: In Progress
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-13T09:51:00Z'
labels:
  - stt
  - from-HS-77.4
milestone: m-2
dependencies: []
parent_task_id: VS-4
priority: medium
ordinal: 197000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want three spoken mode-switch commands so I can browse hands-free knowing a mis-heard phrase can never type anywhere, and dictate freely knowing no map phrase can hijack my text. Today's single behavior becomes a named mode.

Model (Windows Voice Access parity, owner ruling 2026-12-13). Three modes, each reachable from any other by saying its name (VA also accepts "switch to <mode>"):
- "command mode": map hit fires; map miss is LOGGED ONLY - never typed, never pasted. The hands-free-browsing safety mode.
- "default mode": today's shipped behavior - map hit fires, map miss pastes as dictation. Startup mode at every daemon start (fail-safe, never a silent command mode).
- "dictation mode": router off; EVERY utterance types literally, including phrases that are in the map (e.g. saying "scroll down" types those words).
The three mode names are recognized in every mode and never pass through as text. The tray icon/label names the current mode. The original Super+V chord cycles are dropped from scope (voice is the switch; a tray cycle can be re-added by ruling). Modes hold across sessions until switched; startup resets to default. Command-map impact: the three phrases (plus "switch to" aliases) become reserved commands - record in the map diff like any phrase change.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 1. In command mode: a map phrase still fires, and an unmapped utterance appears NOWHERE on screen (no type, no paste) and is logged once as a refused miss
- [x] #2 2. In dictation mode: uttering a mapped phrase (e.g. 'scroll down') types those literal words and the action does NOT run
- [x] #3 3. In default mode: behavior is exactly today's (map hit fires, miss pastes) - existing command and dictation tests pass unchanged
- [x] #4 4. From every mode, the three mode names switch modes reliably and never appear as typed text
- [x] #5 5. The tray shows the current mode; restarting the daemon starts in default mode regardless of the previous mode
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
Parity scope addendum 2026-11-25 (Windows-VA gap doc G6): the mode machine should include a sleep state on a spoken 'stop listening' / 'start listening' and an always-visible on-screen state cue - explicit state replaces part of the current sentence-vs-command heuristic complexity.

macOS research: draw the mode indicator INSIDE the focused text field at the caret (macOS pattern), not only tray; add recognition earcon + last-command pill confirmation (GOOD-ADDs from macos doc).

PARITY REFERENCE 2026-12-13 (owner: 'Windows Voice Access has something similar' - confirmed): Voice Access ships this exact feature as three voice-switchable modes - 'Commands mode' / 'Dictation mode' / 'Default mode' (both), see support.microsoft.com voice-access-command-list ('Manage voice access and microphone' table). Design deltas worth adopting: switch by VOICE phrases, not only the Super+V chord (fits the project's voice-first plane); keep a default that is commands+dictation (today's router behavior); the 'Type <command word>' escape hatch so dictation can still produce literal command words (vs-46 class collisions get an out); commands-only mode is the hands-free-browsing safety the owner asked for by name. Card stays To Do in HIGH-command-lane.

Branch vs-4.4-three-modes (89b60daf6b core, c2f722fa96 units, ed7fa56801 tray, 2c99f90469 scenario+docs+pilot record, 7afce24709 changelog+pins). Core: deliver() intercepts the reserved switches after the lock guard and the confirmation lane, cancels a live arm, validates the target against ROUTER_MODES; dictation mode demotes every other hit (verb-argument re-match skipped too, route=router_off); command mode refuses the miss lane before the overview probe and the paste (route=dictate_refused, reason=command mode); make_gate_match routes only the switch phrases while dictation holds; the RouterMode holder is built per start at default; executors.run raises on action mode so no router falls through to launch; tray tooltip names the mode via a single _tooltip composer; map +3 rows, SHA256SUMS re-blessed (83 commands, 111 phrases).
Verification: 15 new test_commands checks + 6 test_tray checks; the 13 affected suites all pass per-file, no existing test re-pinned except the legit map-size pins in test_grammar (80->83, 105->111). Real-daemon audio pilot, wayland guest (espeak chunks through the fake-mic shim, real VAD, parakeet, uinput, kwrite readback): all three switches fired, the fox miss refused and absent from the document, page down typed its letters in dictation mode, the default-mode miss pasted - bench/results/vs44-pilot-2026-12-13.md. Scripted b20_three_modes PASS both stacks (wayland 09:45 UTC, x11 09:46 UTC): kate document exactly SEED + one page down + hello, no fox, no mode-name text.
Guest finding recorded: the Xwayland Video Bridge takes activation when a clipboard restore fetches X11-owned content - b20 setup now masks the bridge unit and pre-clears the clipboard. Decision-26 recorded. Awaiting owner: merge of vs-4.4-three-modes into main.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Three voice-switched router modes shipped on branch vs-4.4-three-modes: 'command mode' (miss = log-only refusal), 'default mode' (named today's route, startup mode at every daemon start), 'dictation mode' (router off, everything literal). Switch phrases are reserved map rows (action 'mode', daemon-owned, audit-blessed), recognized from every mode, never text; the tray names the mode; a switch clears a live confirmation arm. Evidence: 21 new unit checks + 13 suites green unchanged; real-daemon wayland audio pilot with document readback; scripted b20_three_modes PASS on both stacks. Merge pending owner word.
<!-- SECTION:FINAL_SUMMARY:END -->
