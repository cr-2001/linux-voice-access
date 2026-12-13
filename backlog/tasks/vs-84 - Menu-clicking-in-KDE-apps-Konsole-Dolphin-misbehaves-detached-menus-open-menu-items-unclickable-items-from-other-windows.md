---
id: VS-84
title: >-
  Menu clicking in KDE apps (Konsole, Dolphin) misbehaves: detached menus, open
  menu items unclickable, items from other windows
status: Blocked
assignee: []
created_date: '2026-12-12T22:22:00Z'
updated_date: '2026-12-13T22:10:00Z'
labels:
  - bug
  - cannot-repro
milestone: m-5
dependencies: []
priority: low
type: bug
ordinal: 308000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner-reported on the host (Fedora 44 KDE, Wayland), plus VM measurements from 2026-12-12.

Reproduce:
1. Focus Konsole (or Dolphin). Say 'click settings' or 'click view'.
2. Watch where the menu appears.
3. With the menu open, say 'show numbers'.
4. Separately: say 'click <menu item name>' after other apps' menus were used.

Expected:
- The menu opens attached under the clicked menu title.
- 'show numbers' numbers the open menu's items and they can be clicked by name or number.
- A menu click only ever resolves against the focused window's own menu.

Actual:
- The opened menu can appear offset, floating disconnected from the window (owner: never seen that before - likely the coordinates the daemon computes or hands to the click are wrong).
- 'show numbers' never lists the just-opened menu's items; the owner must fall back to arrow keys + Enter.
- Items belonging to OTHER windows' menus can be clicked.

VM evidence (both stacks, Konsole 26.04.3): the popup-menu containers report [0,0,0,0] extents and NO state flags even while their items are visibly on screen (File menu opened through its own ShowMenu action; screenshots /tmp/qmp_filemenu2.png and /tmp/qmp_oneshot.png on the dev box). The VS-78 zero-area gate then prunes every menu subtree, shown or not, so shown menu items never enter the click pool: a live replay of the daemon's own pool query against the open menu returned zero matches. b15's arm legs are red on both stacks since the gate landed (4bfc368).

Related: VS-78 (the gate, closed), VS-41 (GTK3 menu gap, different toolkit), VS-81 (b15 arm legs blocked by this).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Konsole with its File menu open: 'show numbers' lists the open menu's visible items, 'Close Window' among them
- [ ] #2 'click close window' fires the shown menu item and closes only the focused window (KWin list + process table both agree)
- [ ] #3 While app A's menu is open, a menu click in focused app B never fires an item belonging to A
- [ ] #4 A triggered menu (Settings/View/File) opens attached under its title - no detached offset popup, checked with a screenshot on the guest or owner confirmation on the host
- [ ] #5 b15's arm legs pass again on kwin_wayland and kwin_x11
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
OWNER 2026-12-13: no longer reproducible on the host ('actually, I can't even repro VS84 right now'). Blocked pending owner repro; priority dropped High->Low. VM reproduction of the zero-extent popup gate (Konsole 26.04.3, /tmp/qmp_filemenu2.png evidence) predates host KDE updates - re-measure in the guest before any fix work; b15 arm legs stay the standing canary (red = symptom back).

GUEST STATUS RE-CHECKED 2026-12-13 (same day as the cannot-repro ruling): the symptom is HOST-only-gone - b15_confirm_lane FAILS identically on both guests: wayland e2e-runs/b15_confirm_lane-20261213T220215, x11 -T220612 (no ARMED 'Close Window' line ever; panel band zero pixels changed). So the zero-extent popup mechanism is fully alive under our test stack (Konsole 26.04.3, gate 4bfc368) and 'cannot repro' reflects a host-side change (KDE updates), not a fixed daemon. Unblocking decision belongs to the owner: the fix path (pool understands proven-on-screen popups, focused-window restriction, b15 re-green both stacks) stays fully measurable in the guests despite the host silence.
<!-- SECTION:NOTES:END -->
