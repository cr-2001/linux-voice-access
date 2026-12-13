---
id: VS-84
title: >-
  Menu clicking in KDE apps (Konsole, Dolphin) misbehaves: detached menus, open
  menu items unclickable, items from other windows
status: Blocked
assignee: []
created_date: '2026-12-12T22:22:00Z'
updated_date: '2026-12-13T22:49:00Z'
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

TEST-ARTIFACT FINDING 2026-12-13 (owner: 'makes me think there's a test issue'; owner's host has the classic menu bar enabled via Ctrl+Shift+M, and everything menu-related works there). Guest experiment on konsole 26.04.3 (wayland, screenshots /tmp/pil88/m*.png):
1) GUEST DEFAULT = HAMBURGER, menu bar HIDDEN. Konsole 26 defaults to no traditional menu bar (profile key MenuBar=Disabled; Ctrl+Shift+M toggles). In that shape the bus is a minefield: the hidden menu bar's File item lies (0,0,41,30 phantom), toolbar buttons are not exported, and NO open/closed menu distinction exists - the VS-78 gate pruning everything is CORRECT behavior on that state.
2) OWNER'S SETUP (menu bar visible): open menus report honestly. Closed-vs-open bus dump diff, File menu opened by a REAL uinput pointer click: popup (0,0,0,0) states[enabled,sensitive] -> (0,30,272,289) states[visible,showing,...], items to true coords. Identical diff via the DAEMON's ShowMenu action path with the bar visible. So the daemon sees and can click open menus on this very konsole version - VS-84's 'menus invisible' premise is DEAD; the b15 re-check red was measuring the hidden-menu-bar launch (fixture launches bare 'konsole --nofork').
3) STILL OPEN (the real residue, matches AC1/AC2): 'click close window' must resolve the CLOSED File menu's item (b15 pins CLOSE_NAME='Close Window' menu item, fired via its action WITHOUT opening). The gate prunes closed menus, so that arm lane is unreachable on every stack. Design question for the owner: keep closed-but-actionable menu items in the pool (they answer to actions) or reroute named close to the window-close route (b16 owns kwin Window Close).
4) Note: File reports AT-SPI (0,0,41,30) while on screen at (0,~31..61) - the extents lack the decoration offset; any coordinate (not action) click path must add the window delta - a plausible root of the historic detached-menu misplacement.
Fix for b15/any konsole-menu scenario: send Ctrl+Shift+M after launch (uinput VirtualKeyboard.send_chord works in-guest: cd ~/voicectl && PYTHONPATH=src ~/voicectl/.venv/bin/python ...) or profile MenuBar=Enabled. Coordinate gotcha: screenshots are 1024x640 of a 1280x800 screen - multiply by 1.25 for guest_mouse.py.

HARNESS TRUTH 2026-12-13 (why no scenario fix is committed for this): (a) Ctrl+Shift+M injection is unreliable in the guest - one VirtualKeyboard().send_chord works right after launch, but in the spawn->activate->click->chord sequence the keystroke reaches the terminal as TEXT (echo hi lands, screenshot /tmp/pil88/m9-typetest.png) while the shortcut never fires; kdotool windowactivate alone also leaves the bar hidden. A timing-gated fixture flapped twice - not worth a flaky leg on a Blocked card. (b) No config escape: konsole 26's ONLY persisted menu-bar value is [MainWindow] MenuBar=Disabled in konsolerc (strings, libkonsoleprivate 26.04.3) - 'Enabled' is not accepted, and a profile MenuBar=Enabled did nothing. So b15's konsole-menu arm legs STAY RED on both stacks and measure the hidden-bar default, not the owner's workflow; re-pin when VS-84 unblocks or when the closed-menu arm decision lands.
<!-- SECTION:NOTES:END -->
