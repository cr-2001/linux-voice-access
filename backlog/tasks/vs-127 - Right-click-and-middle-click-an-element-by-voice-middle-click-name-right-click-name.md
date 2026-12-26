---
id: VS-127
title: >-
  Right-click and middle-click an element by voice (middle click <name>, right
  click <name>)
status: In Progress
assignee:
  - '@omp'
created_date: '2026-12-24T00:42:00Z'
updated_date: '2026-12-26T10:05:00Z'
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

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. uinput: extend the shared device's button set to BTN_LEFT+BTN_RIGHT+BTN_MIDDLE; send_click(button); X11 backend xdotool click 1/2/3. 2. Grammar: map rows 'left click', 'right click', 'middle click' (+also forms) targeting name/number, house verb style; bless SHA256SUMS; regenerate command reference; bump count pins. 3. Grid (grid.py/daemon rule 5): remove terminal auto-click - bare numbers only drill to the depth cap; click-family + number acts at that zone center at current level; session ends after the act, pointer restored; swallow rules extended to the click family. 4. Name/number delivery (executors): resolve through the existing ladder (overlay shown or not); left keeps doAction; right/middle deliver warp-to-element-center + real button event via the pointer backend; refusal by name, zero pointer motion, no degrade to left/doAction. 5. Tests: rewrite the auto-click tests in test_grid.py to the intentional-click contract; new tests for buttons (uinput), grammar rows, grid click family, refusal paths. 6. Docs: DESIGN grid section (intentional-click ruling), getting-started/commands wording; update decision-49 content if it still claims auto-click. 7. VM pilot both stacks (pilot-first doctrine, own scenario only): real daemon + injector; right-click context menu on Firefox and Dolphin (screenshot-read), middle-click background tab in Firefox, coarse-level right click at zone 1, refusal case; both stacks. 8. run_tests.sh once + radon/vulture/indent numbers. No commits.

3b. Depth-cap hover: bare number at the cap warps to that zone's center (grid up, session live); session-start origin recorded once at show grid and never re-armed by hovers; test proves 3 hovers + cancel restores the original point.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Owner ruling 2026-12-26: grid clicks must not be left-click only - right and middle click need grid delivery for opaque surfaces, reusing the decision-49 device/cursor foundation and the shipped VS-131 grid session (grid.py).

OWNER RULING 2026-12-26 (supersedes earlier auto-click design): grid auto-click is REMOVED. Clicks in the grid are intentional only, macOS-style: while a grid session is up, 'click <n>' / 'right click <n>' / 'middle click <n>' act at zone n's center at the CURRENT drill level (any level, coarse allowed); a bare number only drills (never clicks). Grid click grammar is identical to the number overlay's. Vendor evidence (primary docs): macOS 'say any command followed by the grid number' acts immediately at any depth; Android acts on any cell ('long press 8'); Windows moves the pointer and clicks separately. Rejected: queued armed-button (invisible state), bare 'right click' at pointer (no bare-click house style - every click command names its target, better for VAD). AC #7 wording now settled: right click <number> / middle click <number> (plus 'left click <number>'); after a grid click the session ends, pointer restored to session start (AC #6 applies to all three buttons). Left 'click <name>' keeps the AT-SPI ladder unchanged; right/middle NEVER doAction - real button events only, refuse by name, pointer unmoved on refusal.

OWNER RULING addendum 2026-12-26 (2): keep the drill-depth cap. AT THE CAP a bare number 'hovers': warp the pointer to that zone's center, grid stays up, session continues until a click command (for that number or any other) or a dismissal. Teardown then returns the pointer to the SESSION-START position, recorded exactly once at show grid: hover positions are temporary and MUST NEVER overwrite the recorded origin (saying 2-3 hover numbers in a row must not move the restore target). Regression test: cap, hover three different zones, cancel, restore lands on the session-start point, not on any hovered zone.

OWNER RULING addendum 2026-12-26 (3): hover on EVERY bare drill number, not only at the cap - each drill warps the pointer to the new sub-grid's center (the chosen zone's center) as it redraws. One-origin rule unchanged: session start captured once at show grid, hovers never re-arm it. The cap-hover case of addendum (2) remains valid; it is now just the at-cap instance of the general hover.

Pilot complete (b23_vs127_pilot, both stacks PASS: wayland …094744, x11 …095109; parent-read screenshots). BTN_MIDDLE 'wayland gap' CONFIRMED TEST ARTIFACT: cell-06's open context menu (kdotool key unimplemented wayland) grabbed the seat and ate cell-07's click; clean protocol (popups closed via the daemon's own uinput Escape, fresh page, no preceding menu) opens background tab about:blank#gridpoint on wayland, current tab unmoved - product code untouched. Kernel+libinput were never broken (evdev frames captured; libinput 'cap:kp' forwards BTN_MIDDLE seat 1/0). Also live: grid jitter fix (tolerance 1px, 14-read budget - kwin readback jitter ±1px vs old tolerance 0); scenario hardened (Escape close path, both-stack cap cell, name cells both stacks). Depth-cap hover logged live both stacks (zone hovers at depth cap, fire at cap, restore). TAGGED-CHIPS live cell blocked PRE-EXISTING (not VS-127): show-numbers overlay is by-design absent on X11, and Firefox-page capture-PENDING refuses retries on the wayland guest (chips proven live elsewhere - a8/Dolphin); ladder+tag geometry unit-covered. Final gates parent-measured: run_tests ALL GREEN 804/12, radon avg A (4.0217) C-or-worse 44 (flat), vulture 2 vetted only, indent 1.83/18, sums OK, pyright ratchet 4.
<!-- SECTION:NOTES:END -->
