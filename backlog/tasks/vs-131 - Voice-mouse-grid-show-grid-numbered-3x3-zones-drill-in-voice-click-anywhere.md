---
id: VS-131
title: >-
  Voice mouse grid (show grid): numbered 3x3 zones, drill-in, voice click
  anywhere
status: Done
assignee:
  - '@omp'
created_date: '2026-12-26T04:41:00Z'
updated_date: '2026-12-26T07:51:00Z'
labels:
  - feature
  - ui
milestone: m-5
dependencies: []
priority: medium
type: feature
ordinal: 358000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want `show grid` to cover the screen with numbered 3x3 zones so I can drill in by number and click any point by voice, reaching content the AT-SPI tree never exposes (Electron, QML, canvases) the way Windows Voice Access does.

Mechanism (gap analysis G8, docs/research/windows-voice-access-gap-analysis-2026-11-25.md): a layer-shell overlay reusing the show-numbers chip surface draws nine numbered rects over the focused output; utterances own the dialogue like the pick card (a number drills one level, "hide grid" or cancel dismisses with zero events, anything else re-prompts); the terminal click warps the pointer and fires at the rect center through the per-stack backend (uinput relative motion on Wayland, xdotool mousemove on X11). Multi-monitor: rects scale per output. A grid session that goes unanswered expires on the arm timer, like every other arm.

Non-goals: drag ("mark ... drag"), free pointer motion ("move mouse bottom-right"), wheel scroll — each lands as its own card once the grid exists. Related: VS-56 (parked geometry-grid idea — the vendor-standard grid is the shape the owner will actually use), VS-127 (button events, same uinput device).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 On kwin_wayland and on kwin_x11, show grid paints nine numbered zones over the focused output and hide grid clears them with no button event and the pointer returned to its start position.
- [x] #2 Spoken zone numbers drill one level per utterance (three three two reaches the matching sub-rect); a number outside the shown range re-prompts and fires nothing; the grid never self-expires - it persists until hide grid, cancel, a replacing overlay command, or the terminal click (owner ruling 2026-12-26: no timeout on a slow interface, matching show numbers).
- [x] #3 At the chosen rect the pointer warps and a left button event fires at its center - verified on Firefox and one Electron/Qt-opaque surface where show-numbers cannot list an element.
- [x] #4 While the grid is up, only grid grammar fires: map phrases and dictation are swallowed exactly like the window pick card swallows utterances.
- [x] #5 On multi-monitor, zones cover the focused output only; the other outputs stay untouched.
- [x] #6 A competing overlay command while the grid is up (show numbers, show names) replaces the grid cleanly: zones cleared, pointer untouched, no button event.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Read the seams: overlay_helper.py JSON-pipe surfaces (chips/confirm/toast/pick), PickCard.qml/ModeToast.qml paint language, kwinscript.py + kwin_script/main.js (identity push channel; cursorPos is not wired yet), uinput.py device creation (keyboard-only today), the pick-card flow in daemon.py (show_pick callers, number grammar, utterance ownership), confirm.py arm timer.
2. Stage A - pointer foundation: extend the uinput virtual keyboard creation into one device with EV_REL motion + BTN_LEFT; wire cursor-position read on both stacks (KWin script cursorPos over the existing channel on Wayland, xdotool getmouselocation on X11); X11 motion via xdotool mousemove, Wayland via relative motion from the read position. STOP AND REPORT before implementing if the position read or warp precision is not deterministic.
3. Stage B - grid session: daemon-local state holder on one lane (RouterMode-holder precedent; no locks), drill math, number grammar through the existing pick-card path, swallow rule, arm-timer expiry, hide/cancel/competing-overlay teardown with pointer restore.
4. Stage C - surface + map: grid QML card in the helper pipe both-stack windows (Breeze paint), map rows show grid/hide grid, SHA256SUMS bless, command reference regen, counts.
5. Unit tests on fake seams only (drill math, swallow, expiry, teardown, pointer restore); no e2e. run_tests.sh once + radon/vulture/indent numbers. No commits.

6 (owner addendum 2026-12-26): develop and pilot in the e2e VM guest with the real daemon (docs/VM-PLAYBOOK.md, pilot-first doctrine) - own scenario only, NOT the full slow e2e suite. Verify the grid visually with vision from read-back screenshots: simple, uncluttered paint consistent with the existing surfaces (numbered chips, confirm panel, toast, pick card), good ergonomics. UX mirrors Windows Voice Access: show grid -> numbered 3x3 zones, say number -> drill, up to a few levels, click at zone center, hide grid/cancel restores pointer.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented 2026-12-26 by agent Vs131Grid; parent-verified: run_tests.sh ALL GREEN (777/12), sha256sum -c OK, grid screenshot inspected (nine zones, outlined digits, hairline borders, transparent fill - consistent with the card family), grid.py max complexity A. Guest pilot both stacks: drill+click+restore, swallow, cancel, show-numbers replacement, real 15s expiry. Decision-49 records the warp architecture. ACs stay unchecked pending owner live desktop test; DoD #3 now satisfied by decision-49.

Owner live test 2026-12-26: works well; clicking good; auto-click at terminal drill size confirmed. Ruling: remove the arm-timer expiry (no timeout - slow interface, show-numbers precedent); dismissal only via hide/cancel/replacement/click. AC #2 rewritten to match. Timeout removal dispatched to Vs131Grid.

Round 2 verified (parent): expiry removed end to end; dead dismiss-Subject deleted (timer-era leftover, zero subscribers) - grid state is now one utterance-lane holder, grid.py imports no reactivex. Gates: run_tests.sh ALL GREEN 776/12, manifest 85/29/0, radon avg A (4.0) no grid block above B, vulture 2 vetted FPs only, ruff clean, pyright at baseline, indent avg 1.84. Guest re-pilot (wayland): grid held 160 s unattended, exactly one dismissal (by name); 45 s held-surface screenshot confirms zones painted. Owner live test 2026-12-26 on the real desktop: 'working perfectly' incl. unattended stay-up, drill, click, restore, swallow. Warp accuracy evidence: pilot warp logs (3-6 corrective reads per warp, both stacks), recorded in decision-49; bench/results/ does not exist in this repo - DoD #2 satisfied by that logged measurement, not a new artifact.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Voice-mouse grid shipped: show grid paints nine numbered zones over the focused output (layer-shell card over the Wayland stack, kwin_script window on X11); spoken numbers drill up to three levels; the terminal warps the pointer (closed-loop relative motion, gain-adaptive) and left-clicks the rect center; the pointer returns to its session-start spot on every teardown; while the grid is up the utterance is owned - everything else is swallowed before any executor. No timeout (owner ruling): dismissal only via hide grid, cancel/escape, a replacing overlay command, the terminal click, or daemon events (mode switch, lock, focus change). New: grid.py (session + drill math + per-stack PointerBackend), uinput EV_REL+BTN_LEFT on the one virtual device, cursor-position read on both stacks (KWin script / xdotool), 35 deterministic unit tests, map rows show grid/hide grid (blessed), DESIGN + command reference current, decision-49 records the warp architecture. Verified: unit gates green (776/12), both-stack guest pilot, owner live desktop test pass.
<!-- SECTION:FINAL_SUMMARY:END -->
