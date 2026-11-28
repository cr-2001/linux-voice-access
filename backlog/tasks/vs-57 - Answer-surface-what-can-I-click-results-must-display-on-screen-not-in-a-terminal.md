---
id: VS-57
title: >-
  Answer surface: 'what can I click' results must display on screen, not in a
  terminal
status: To Do
assignee: []
created_date: '2026-11-28T02:33:00Z'
labels:
  - needs-research
  - ux
milestone: m-5
dependencies: []
priority: high
ordinal: 267000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner story (2026-11-28)
"The answer format is a completely separate story. Because we need to define how the answer format will be displayed. It is not good UX that it is displaying in a terminal. It needs a pop-up or something or some kind of Plasma bar element."
Today results print to the daemon stderr (visible only because the owner runs the daemon in a terminal). That is the accepted surface no more.

## Scope - decide the surface FIRST, then build
Candidate surfaces to evaluate (research, then owner picks):
1. Plasma desktop widget/applet the daemon pushes to (native feel; but a custom applet is real Plasma QML work).
2. Transient on-screen panel drawn via the existing KWin script surface (src/voicectl/kwin_script/ - already the repo-established drawing path; dismissal semantics can match the future "show numbers" overlay so the two merge cleanly).
3. System notification with text (cheap; length-limited; no click-through to a number).
4. A small standalone always-there window (violates the no-frameworks lean; last resort).
Constraints: works under kwin_x11 now and does not worsen the kwin_wayland port (decision-9 both-stack rule); nothing on screen when idle (owner's mic-indicator bar: surfaces must earn their pixels); content is the ANSWER (names/counts), never a status duplicate.
Depends on: the speech-first answer card (what is spoken) - this card is where it is SHOWN; VS-24.1 ranking decides the order.

## Acceptance
- Owner can read a full answer after "what can I click" with no terminal in the loop, in both a browser and a file manager;
- surface dismisses on its own (timeout or next utterance) and never covers the thing being clicked;
- chosen surface recorded as a backlog decision before implementation.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
