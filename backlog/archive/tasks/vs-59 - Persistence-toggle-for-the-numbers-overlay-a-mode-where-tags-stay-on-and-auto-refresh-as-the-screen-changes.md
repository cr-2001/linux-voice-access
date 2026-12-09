---
id: VS-59
title: >-
  Persistence toggle for the numbers overlay: a mode where tags stay on and
  auto-refresh as the screen changes
status: To Do
assignee: []
created_date: '2026-11-28T02:44:00Z'
updated_date: '2026-12-09T03:39:00Z'
labels: []
milestone: m-5
dependencies: []
priority: medium
ordinal: 269000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner story (2026-11-28)
"Make the behavior around persistence optional. There should be a toggle mode where you can turn numbers on and they just refresh automatically as you change pages. This would make using the numbers feature much faster."
Default stays the safe snapshot (VS-8.2 semantics: dismiss on change). The toggle opts into PERSISTENT numbers: say "numbers on", the tags stay and track the screen; "numbers off" ends it.

## Design questions the implementation must answer (bounded, not open research)
- Refresh trigger: what event says "the screen changed" cheaply - KWin script activation/focus events + AT-SPI focus/object events (the daemon is already an AT client per decision-10) vs. timed re-walk? Re-walk cost is the 1.5 s budget (src/voicectl/atspi.py) - a persistent mode that re-walks the whole page on every event would melt the desktop; scope refresh to the focused window/document, debounce, and cap concurrent walks.
- Number stability: does "3" stay "3" across a refresh when the element is the same (validation via the walked-path check from VS-8.2), and do re-numbering jumps announce themselves ("numbers changed") so a half-spoken "click f—" cannot hit a rebound number?
- Safety unchanged: click-time validation and the destructive blocklist run in BOTH modes; persistent mode may widen exposure to stale states, so the validation is non-negotiable there.
- Toggle surface: voice phrase pair ("numbers on" / "numbers off", vocab-gated) + config default; NO new always-on UI (owner's mic-indicator bar).

## Acceptance
- "numbers on" in Firefox: scrolling and opening a new tab keeps tags truthful or correctly clears them within one refresh interval; "numbers off" restores snapshot behavior;
- no measurable input lag while persistent mode is armed (bench note in bench/results/ with the chosen refresh trigger's cost);
- tests cover: same element keeps its number across a refresh, changed tree renumbers + refuses stale, toggle phrases route correctly.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
NOT PLANNED - owner ruling 2026-12-09, closed after VS-8 landed: real usage showed dense number/name chips already make screen content hard to read, so a mode that keeps them permanently on and auto-refreshes would make the worst property constant. The dismiss-on-change snapshot semantics (VS-8.2) stay the only behavior; toggle phrases, refresh triggers, and number-stability machinery are all moot. Archived to record the cancellation; the design questions above stay as context if readability ever changes character (e.g. sparse per-region tagging).
<!-- SECTION:NOTES:END -->
