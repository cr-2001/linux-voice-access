---
id: VS-127
title: >-
  Right-click and middle-click an element by voice (middle click <name>, right
  click <name>)
status: To Do
assignee: []
created_date: '2026-12-24T00:42:00Z'
updated_date: '2026-12-26T07:10:00Z'
labels: []
milestone: m-5
dependencies: []
priority: high
ordinal: 354000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want middle click <name> to make the app behave as if I physically middle-clicked the named item, so I can open a link in a new browser tab or a new Dolphin tab without touching the mouse. Right click <name> covers the same need for context menus.

Today `click <name>` runs the AT-SPI doAction of the resolved element: app-side, left-click semantics, no button parameter — verified at spec and source level (org.a11y.atspi.Action DoAction(i->b); Qt doAction(actionName); no button anywhere in the protocol). Middle-click new-tab behavior is implemented by apps as a physical BTN_MIDDLE handler (Firefox whereToOpenLink, Chromium IsOnlyMiddleMouseButton, Dolphin itemMiddleClicked -> tabRequested), so the only universal delivery is a real button event. Mechanism: extend the existing uinput virtual device with mouse capabilities (EV_REL motion + BTN_MIDDLE/BTN_RIGHT) — kernel level, so both kwin_wayland and kwin_x11 see it exactly like the uinput keyboard already does; this is the same route ydotool, dotool and the Talon Wayland bridge take, and the only alternative on KDE-grade stacks. The target resolves through the existing named-element ladder or a show-numbers number; the hint session already computes component extents, so the click point is the center of the box the chip was drawn on. Sequence: read the start position (KWin scripting workspace.cursorPos, read-only, already a loaded channel), move the pointer to the element center, press and release the button, return the pointer to the start. X11 fallback: xdotool mousemove + click 2/3 behind the existing delivery-backend gate.

Never fall back to doAction when a buttoned click fails: a middle click that silently became a left click navigates the current tab — worse than a refusal. Refuse by name instead, pointer unmoved.

Alternatives researched and rejected as the primitive (2026-12-24 scout report, source-cited): AT-SPI Hyperlink GetURI + browser CLI (firefox -new-tab URL / chromium --new-tab) is a real input-free fast path for browser links only, with same-profile/flatpak caveats — optional later enhancement, not this card; Qt ShowMenu is exposed only for tool-buttons that own a QMenu and ActionsContextMenu widgets, not context menus generally; Dolphin has no --new-tab CLI (its new-tab-on-open is a user setting); KWin scripting cannot inject input, only read cursor position.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 On kwin_wayland and kwin_x11, `middle click <name>` over a link in Firefox/LibreWolf opens a new background tab; the current tab does not navigate.
- [ ] #2 Middle click on a named file-list entry in Dolphin opens it in a new tab.
- [ ] #3 `right click <name>` opens the element's context menu at its center; the opened menu is then operable by the existing click/menu commands.
- [ ] #4 Targets resolve through the same ladder and show-numbers numbers as `click <name>`; a name not currently visible or addressable refuses by name with no pointer motion and no button event.
- [ ] #5 The virtual mouse is added to the existing uinput device (kernel-level, both stacks); a failed buttoned click never degrades to doAction or a left click.
- [ ] #6 The pointer returns to its start after the click: KWin 6 scripting exposes read-only `workspace.cursorPos` and the repo already loads a KWin script, so the start position is read via that channel; verify the read works under kwin_wayland and kwin_x11 in the pilot.
- [ ] #7 Grid delivery: while the voice-mouse grid is up, a button grammar (exact wording an implementation ruling on this card) selects BTN_RIGHT or BTN_MIDDLE for the grid terminal click; default stays left; the same refusal-by-name and pointer-restore rules apply.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Owner ruling 2026-12-26: grid clicks must not be left-click only - right and middle click need grid delivery for opaque surfaces, reusing the decision-49 device/cursor foundation and the shipped VS-131 grid session (grid.py).
<!-- SECTION:NOTES:END -->
