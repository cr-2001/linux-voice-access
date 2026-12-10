---
id: VS-16
title: >-
  Window geometry commands: snap halves/corners/thirds, maximize/restore,
  center, move to next screen
status: In Progress
assignee:
  - '@omp'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-10T22:46:00Z'
labels:
  - from-HS-164
milestone: m-3
dependencies: []
priority: medium
ordinal: 224000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want window geometry by voice — `snap left/right/top/bottom`, four corners, thirds and two-thirds, `maximize`/`restore`, `center`, `window to next/previous screen` — so I can tile hands-free without learning KWin shortcuts. Mechanism (owner ruling 2026-12-10, supersedes the pre-ruling split): where KWin exposes a native action (halves, corners, maximize toggle, window-to-next-screen on Plasma 6.x — exact internal names MUST be verified from the guest's kglobalshortcutsrc / kglobalaccel, never assumed), fire it through the existing `kde` invokeShortcut executor (VS-4.3 path, not raw keystrokes); thirds/two-thirds/center are arithmetic on the active window + screen rect via kdotool (getactivewindow internalId — the VS-31 foreign-id silent-no-op trap applies; getwindowgeometry/windowsize/windowmove). Maximize/restore MOVED here from VS-15 (geometry verbs vs lifecycle split). The visual snap-layout picker is split out as its own parked spike. Non-goals: KWin native tiling-mode navigation verbs, swap/stack (cross-window state), resize-by-word deltas, any visual picker (new card).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Every new phrase loads from the audited map with grammar/SHA256SUMS regenerated and the vocab check green; no collisions with the shipped map (loader refuses duplicates anyway — prove none)
- [ ] #2 Unit tests pin executor argv per verb family: invokeShortcut rows name the kwin component + the guest-verified internal name; geometry rows compute the expected rect for halves/thirds/corners/center from a reported screen size; every verb fails loud with no active window (t_move_window idiom)
- [ ] #3 Real-daemon pilot on BOTH VM guests (wayland + x11): snap left, snap right, maximize/restore, and center visibly move a window, screenshots read back as evidence, artifact recorded per VM-PLAYBOOK
- [ ] #4 Corners and thirds fire in the guest pilot with the same evidence, or the fallback that was actually needed is recorded on the card with the reason
- [ ] #5 next/previous-screen verbs resolve to the KWin actions and pass the resolver tests; single-output guests cannot show the move — host pilot by the owner is the remaining live check, recorded on the card
- [ ] #6 Full unit suite green except the pre-existing container dbus-run-session skips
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
1. Read VS-31/VS-3.20/VS-71 patterns (map rows, kde+kdotool executors, t_move_window/t_uinput, SHA256SUMS regen). 2. Guest recon: dump KWin action internal names (kglobalshortcutsrc [kwin], kglobalaccel list) from both stack guests. 3. Add map entries (snap family, corners, thirds, maximize/restore/center, next/prev screen) + aliases. 4. Executors: kde invokeShortcut rows; kdotool geometry path for thirds/center with rect math from screen size. 5. Units: argv pinning + rect math + no-window loud fail. 6. Both-guest real-daemon pilot with deliver() injection + screenshots. 7. Regen SHA256SUMS, vocab check, full suite.
<!-- SECTION:PLAN:END -->
