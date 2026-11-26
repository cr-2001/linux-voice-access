---
id: VS-32
title: >-
  Dictation clipboard seam: session-type backend switch (xclip on X11, wl-copy
  on Wayland)
status: To Do
assignee: []
created_date: '2026-11-26T18:53:00Z'
labels: []
milestone: m-0
dependencies: []
priority: medium
ordinal: 241000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Wayland ruling (decision-6 item 3): dictation text must reach the clipboard on both stacks. wl-copy speaks the compositor data-control protocol and cannot work on X11; xclip needs X selections and only half-works under Wayland via the XWayland bridge. Runtime selection: daemon startup reads XDG_SESSION_TYPE, picks the tool behind the one seam in the text executor, logs the chosen tool at startup like the engine diagnostics. No neutral clipboard library (none exists). Evidence: docs/research/wayland-voice-control-feasibility-2026-11-25.md rows 15 + per-component table; Handy documents the same per-desktop switch.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Backend picked at startup from XDG_SESSION_TYPE (wayland -> wl-copy, x11 -> xclip) and named in one startup line; unknown value degrades to xclip with a visible warning
- [ ] #2 wl-copy presence + version >= 2.3.0 checked at startup on Wayland with an honest missing_reason-style line naming the fix (VS-9 pattern); a failed check disables the paste route visibly, never silently
- [ ] #3 X11 behavior byte-identical to today (paste route unchanged, replay suite unchanged); unit test covers the switch decision + version gate with a stubbed environment
- [ ] #4 Wayland acceptance: owner drill on a Plasma Wayland session - dictated text lands in Konsole via wl-copy + paste chord (blocked until a Wayland session exists on the host; record in bench/results)
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
