---
id: VS-134
title: X11 parity for numbered hint overlay and focus pick
status: To Do
assignee:
  - '@agent'
created_date: '2026-12-27T03:01:00Z'
labels: []
milestone: m-14
dependencies: []
priority: high
ordinal: 361000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner of KDE machines running kwin_x11, I want the numbered hint
overlay (show numbers / show names) and the overlay focus-pick to work on
X11 instead of raising the named refusal, so that the secondary stack can
reach every window interaction the Wayland stack can without saying
control names verbatim.

Today (measured 2026-12-27): executors.py:1734 gates show_numbers/show_names
with "hint overlay is not available on X11 yet" because the overlay helper
maps a Wayland layer-shell surface; executors.py:1347 raises
_focus_x11_refusal for multi-candidate focus picks. b18 pins both refusals
plus the named-path equivalence on X11. AGENTS.md rule 5 wants both stacks
to work or a per-stack implementation behind a stack gate (the
clipboard_tool()/delivery-backend pattern) - this card is that port.

Design space (needs a research step first): Qt xcb top-level
override-redirect / utility window from the same overlay helper process
(same pipe protocol, per-stack window-manager hints), or a KWin X11
window-rule route. Focus-pick reuses whichever wins.

Placed after the current end-to-end optimization run (owner ruling
2026-12-27).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 show numbers on kwin_x11 draws numbered chips over the focused app's clickable elements (chip screenshot in artifacts), no named refusal
- [ ] #2 click <number> on kwin_x11 resolves the same element as on Wayland and arms confirm (ARMED then FIRED in the debug events)
- [ ] #3 focus on X with several candidates on kwin_x11 shows the pick overlay and activates the chosen window; the _focus_x11_refusal path is gone
- [ ] #4 the overlay never steals keyboard focus and fires no click by itself under kwin_x11 (no passive key listening)
- [ ] #5 b18 and b18b still pass on kwin_wayland unchanged; b18 x11 refusal pins are replaced by parity pins
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
