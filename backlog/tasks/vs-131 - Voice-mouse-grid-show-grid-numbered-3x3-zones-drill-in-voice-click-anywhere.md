---
id: VS-131
title: >-
  Voice mouse grid (show grid): numbered 3x3 zones, drill-in, voice click
  anywhere
status: To Do
assignee: []
created_date: '2026-12-26T04:41:00Z'
updated_date: '2026-12-26T04:50:00Z'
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
- [ ] #1 On kwin_wayland and kwin_x11, `show grid` paints nine numbered zones over the focused output and `hide grid` clears them with no button event and the pointer returned to its start position.
- [ ] #2 Spoken zone numbers drill one level per utterance (three three two reaches the matching sub-rect); a number outside the shown range re-prompts and fires nothing; an unanswered session expires on the arm timer.
- [ ] #3 At the chosen rect the pointer warps and a left button event fires at its center — verified on Firefox and one Electron/Qt-opaque surface where show-numbers cannot list an element.
- [ ] #4 While the grid is up, only grid grammar fires: map phrases and dictation are swallowed exactly like the window pick card swallows utterances.
- [ ] #5 On multi-monitor, zones cover the focused output only; the other outputs stay untouched.
- [ ] #6 A competing overlay command while the grid is up (show numbers, show names) replaces the grid cleanly: zones cleared, pointer untouched, no button event.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
