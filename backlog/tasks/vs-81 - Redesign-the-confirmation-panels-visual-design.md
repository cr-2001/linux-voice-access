---
id: VS-81
title: Redesign the confirmation panel's visual design
status: In Progress
assignee:
  - '@omp'
created_date: '2026-12-12T03:08:00Z'
updated_date: '2026-12-12T22:27:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: task
ordinal: 305000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want the confirmation panel to look like a considered
part of the desktop, so that a security-relevant prompt reads as one and I
can trust what it shows at a glance.

The VS-68 panel is functionally complete and both-stack proven (headline,
action, target, gestures, countdown bar) but visually plain — owner
verdict 2026-12-12: "works, but it's ugly". Redesign the QML presentation
only: ConfirmPanel.qml + the overlay surface that hosts it, no semantics
change (counts-only privacy, shown-phrase text, timeout bar behavior stay
pinned by today's units). Deliver mockups to the owner BEFORE implementing.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A visual design proposal (rendered mockup screenshots of the panel, armed state, at least one danger-tier variant) is shown to and approved by the owner BEFORE implementation starts.
- [x] #2 Implemented panel renders identically composed on kwin_wayland and kwin_x11 (screenshot evidence in the scenario artifacts).
- [ ] #3 All existing lane semantics unchanged: b15/b16/b17/b18 PASS unmodified except screenshot-band assertions, units pin the same fields, counts-only privacy intact.
- [x] #4 Suite green; DESIGN.md visual spec section updated.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Mockup for owner approval (AC #1): docs/mockups/vs81-confirm-panel.html — Breeze-dialog composition in dark+light, three arm variants (map row, blocklist click, paste ask). AWAITING OWNER APPROVAL.
2. Implement in scripts/ConfirmPanel.qml (+ hosting surfaces) keeping the confirm payload fields and countdown semantics untouched.
3. Re-run b15/b16/b17/b18 on both stacks; update screenshot-band assertions only.
4. Update DESIGN.md visual spec; record the owner design ruling as a decision.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
OWNER RULING 2026-12-12 on mockup v2: the panel paints NO alternative phrase (`confirm <label>` stays accepted by the lane, unseen) and NO instructions — drop 'say nothing until it is confirmed' from arm_click's target string (daemon.py:1857; target for a click arm becomes the app id alone). Detail line names only what the action is and where. Units pin gesture/cancel matching, not their display. Mockup at docs/mockups/vs81-confirm-panel.html re-rendered to match.

IMPLEMENTED + VERIFIED 2026-12-12. Files: scripts/ConfirmPanel.qml (full repaint, mockup-faithful), scripts/overlay_qt.py (theme resolve+log+context property), daemon.py arm_click target -> app id, b15 PANEL_PAYLOAD re-pin, test_overlay_qt QML contract. Evidence: offscreen renders both palettes; units 29/29 (.venv 3.14; /opt/venv is 3.11 = environment noise); b15 panel-renders leg green both stacks (T200430/T200434); b16 22/22 + b17 23/23 both stacks, b18 27/27 wayland + 6/6 x11 (T201219..T201642). AC #2 met (screenshot evidence), AC #4 met. AC #3 partial by an unrelated blocker below. Also fixed today: b15 pyside_installed() install branch never ran on fresh guests; both clones now snapshot vs81-b15 with python3-pyside6-6.10.3-1.fc43 inside.

CENTERING VERIFIED 2026-12-12: owner approved screen-centered dialog; b16 22/22 + b17 23/23 re-passed BOTH stacks after the change (e2e-runs/*-20261212T203042 .. T203508). Card stays In Progress pending owner host-look.

ARM-ARMED OUTCOME 2026-12-12: owner-ruled b15 test update MEASURED out as a product gap, not a test bug. Measured on kwin_wayland (QMP screenshots in /tmp/qmp_filemenu2/qmp_oneshot.png on the dev box): konsole 26.04.3 popup-menu containers report [0,0,0,0] extents EVEN WHILE SHOWN (File opened via its own ShowMenu atspi action; QMenu items carry no state flags), so the VS-78 surface gate prunes every menu subtree, shown or not, both stacks; no profile key restores a visible menu bar. Shown Close Window therefore never enters the click pool: 'click close window' fails even with the menu open. b15 aligned to VS-81 + documented-fair in f59711d; arm target needs an owner product decision (candidates: relax the surface gate for menu roles; arm a visible toolbar control; accept menu items unclickable). Owner host-look still pending.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-12T20:22:00Z

---

BLOCKER on the remaining b15 legs, NOT this card: since 4bfc368 (VS-78, 2026-12-11 21:52) the zero-area-surface gate prunes konsole's hidden menu bar, so b15's arm control 'Close Window' (menu item) never reaches the clickable pool (trace menus_closed 0->6); last green b15 (2026-12-11 18:52) predates the gate — the fixture redesign (arm through a realized control: visible-menu-bar profile, or a different on-screen destructive element) needs its own card. Requesting owner OK to file it.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Panel visuals re-composed as a screen-centered Breeze dialog (commits e886270 + f59711d): warning triangle + bold action heading, target detail line, Say-No / Say-Yes mic affordances (pure paint), countdown bar; palette follows the desktop theme. Only action/target/seconds are painted (title/gesture/cancel unpainted per owner ruling); arm_click target is the app id alone. Verified: units 29/29; offscreen renders both palettes; b16 22/22 + b17 23/23 BOTH stacks after centering (e2e-runs/*-20261212T203042..T203508); b18 27/27 wayland + 6/6 x11; b15 panel-renders leg green both stacks. AC #3 stays open for one item: full b15 PASS is blocked by the broken menu clicking (VS-84), a defect that predates this card (last green b15 predates 4bfc368); VS-84's fix turns b15 green honestly. DoD #2 not applicable (no perf claims). Design rulings recorded as decision-24. Owner saw the centered panel 2026-12-12: 'the centering looks good'.
<!-- SECTION:FINAL_SUMMARY:END -->
