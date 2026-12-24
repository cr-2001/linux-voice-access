---
id: VS-127
title: >-
  Right-click and middle-click an element by voice (middle click <name>, right
  click <name>)
status: To Do
assignee: []
created_date: '2026-12-24T00:42:00Z'
updated_date: '2026-12-24T00:42:00Z'
labels: []
milestone: m-5
dependencies: []
priority: high
ordinal: 354000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want middle click <name> to make the app behave as if I physically middle-clicked the named item, so I can open a link in a new browser tab or a new Dolphin tab without touching the mouse. Right click <name> covers the same need for context menus.

Today `click <name>` runs the AT-SPI doAction of the resolved element: app-side, left-click semantics, no button parameter. AT-SPI offers no per-button action; browser remote-debug protocols or the AT-SPI Hyperlink URI solve only part of the case (browser-only, debug port, and nothing for Dolphin), so a real button event is the primitive. Mechanism: extend the existing uinput virtual device with mouse capabilities (EV_REL motion + BTN_MIDDLE/BTN_RIGHT) — kernel level, so both kwin_wayland and kwin_x11 see it exactly like the uinput keyboard already does. The target resolves through the existing named-element ladder or a show-numbers number; the hint session already computes component extents, so the click point is the center of the box the chip was drawn on. Sequence: move the pointer to the element center, press and release the button, return the pointer to its start. X11 fallback: xdotool mousemove + click 2/3 behind the existing delivery-backend gate.

Never fall back to doAction when a buttoned click fails: a middle click that silently became a left click navigates the current tab — worse than a refusal. Refuse by name instead, pointer unmoved.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 On kwin_wayland and kwin_x11, `middle click <name>` over a link in Firefox/LibreWolf opens a new background tab; the current tab does not navigate.
- [ ] #2 Middle click on a named file-list entry in Dolphin opens it in a new tab.
- [ ] #3 `right click <name>` opens the element's context menu at its center; the opened menu is then operable by the existing click/menu commands.
- [ ] #4 Targets resolve through the same ladder and show-numbers numbers as `click <name>`; a name not currently visible or addressable refuses by name with no pointer motion and no button event.
- [ ] #5 The virtual mouse is added to the existing uinput device (kernel-level, both stacks); a failed buttoned click never degrades to doAction or a left click.
- [ ] #6 Runtime probe recorded in notes: whether the current pointer position is readable on Wayland. If readable, the pointer returns to its start after the click; if not, the pointer displacement is documented in the manual and the ruling recorded in a comment.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
