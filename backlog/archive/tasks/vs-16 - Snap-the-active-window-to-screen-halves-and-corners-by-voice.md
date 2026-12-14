---
id: VS-16
title: >-
  Window geometry commands: snap halves/corners/thirds, maximize/restore/center,
  minimize
status: Done
assignee:
  - '@omp'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-11T01:32:00Z'
labels:
  - from-HS-164
milestone: m-3
dependencies: []
priority: medium
ordinal: 224000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want window geometry by voice — `snap left/right/top/bottom`, four corners, thirds and two-thirds, `maximize`/`restore`, `center`, and `minimize` — so I can tile hands-free without learning KWin shortcuts. Mechanism (owner ruling 2026-12-10, supersedes the pre-ruling split): where KWin exposes a native action (halves, corners, maximize toggle, minimize on Plasma 6.x — exact internal names MUST be verified from the guest's kglobalshortcutsrc / kglobalaccel, never assumed), fire it through the existing `kde` invokeShortcut executor (VS-4.3 path, not raw keystrokes); thirds/two-thirds/center are arithmetic on the active window + screen rect via kdotool (getactivewindow internalId — the VS-31 foreign-id silent-no-op trap applies; getwindowgeometry/windowsize/windowmove). Minimize lives HERE (owner ruling 2026-12-10: minimize is not destructive, so it is not confirmation-gated and rides this batch); maximize/restore moved here from VS-15. `window to next/previous screen` was carved out to VS-76. The visual snap-layout picker is split out as VS-75 (parked spike). Non-goals: KWin native tiling-mode navigation verbs, swap/stack (cross-window state), resize-by-word deltas, any visual picker, screen-to-screen moves.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Every new phrase loads from the audited map with grammar/SHA256SUMS regenerated and the vocab check green; no collisions with the shipped map (loader refuses duplicates anyway — prove none)
- [x] #2 Unit tests pin executor argv per verb family: invokeShortcut rows name the kwin component + the guest-verified internal name (halves, corners, maximize toggle, minimize); geometry rows compute the expected rect for halves/thirds/corners/center from a fixed 1920x1080 fixture screen; every verb fails loud with no active window (t_move_window idiom)
- [x] #3 Real-daemon pilot on BOTH VM guests (wayland + x11): snap left, snap right, maximize/restore, center, and minimize visibly act on a real window — minimize verified by the window disappearing AND a documented restore path bringing it back — screenshots read back, artifact recorded per VM-PLAYBOOK
- [x] #4 Corners and thirds fire in the guest pilot with the same evidence, or the fallback that was actually needed is recorded on the card with the reason
- [x] #5 Full unit suite green except the pre-existing container dbus-run-session skips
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Guest-verified KWin action names (from BOTH guests' [kwin] kglobalshortcutsrc, never assumed): halves+corners = Quick Tile actions (corners present but UNBOUND — invoke still fires, guest-proven); maximize toggle = 'Window Maximize'; minimize = 'Window Minimize' (Meta+PgDown both stacks); 'Window Restore' exists ONLY meaningfully on kwin_wayland — x11 invoke is a silent no-op, so it sits behind a _WAYLAND_ONLY_KDE gate and x11 names the refusal (the pilot shows refused restore then 'maximize' toggling back). 'Window Move Center' exists on both but stays unused per owner ruling (center = arithmetic lane). Geometry lane: getactivewindow (internalId, VS-31 trap respected) -> getwindowgeometry -> kscreen-doctor -o with ANSI strip + one-enabled-output rule -> windowsize/windowmove; center is move-only; kdotool v0.2.3 has NO getdisplaygeometry (guest-proven) — hence the kscreen path. 'unmaximize' deliberately not aliased: word is OOV in the vosk gate model. kde invokeShortcut rows cannot detect no-active-window (kglobalacceld always rc 0, KWin drops silently) — pre-existing family trait; loud no-window failure exists in the geometry lane and is tested. Geometry places against the FULL output rect (panel area can be covered) — matches unit-pinned fixture design.
POST-SHIP FIX 2026-12-11 (owner report, uncommitted): two defects found by host use, both fixed + verified. (1) FRACTIONAL PARSE: under Wayland fractional scaling kdotool answers 'Geometry: 1846.4x1676'-style decimals (host capture; guest reproduced at scale 1.25 via kscreen-doctor) — the int-only regex rejected every read, so thirds/two-thirds/center raised 'no Geometry: WxH line'. Fix: optional fractional part in both geometry regexes, round(float) to one int per number before any argv; kscreen-doctor output rect measured integral at every scale (1.1->1164x728 .. 1.75->732x458), decimals there kept as readiness. (2) PRE-EXISTING RACE: windowsize-then-windowmove dropped the move 3/12 at scale 1 (probe race-probe-raw-windowmove.log); fix = move-then-size (0/12) + read-back verify of position AND size within 2px (read-back is new: old verify was size-only, so dropped moves passed silently), one retry then loud fail naming both reads. Proof: stress 120/120 (20 runs x 3 moving verbs x scale 1.25 and 1) e2e-runs/vs16-frac-wayland-20261211T003938/stress-wayland-120runs.csv; pre-fix repro e2e-runs/vs16-frac-pre-fix/unit-before-fix.log; full suite 28/28; map mechanism comment corrected + SHA256SUMS re-blessed (31cbfe34...). Files: src/voicectl/executors.py, tests/test_executors.py, docs/DESIGN.md, grammar/commands.toml+SHA256SUMS.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shipped: 19 map rows / 77 commands, 97 phrases (vocab check green, SHA256SUMS regenerated). Four verb lanes: snap halves+corners and maximize/restore/minimize ride native KWin actions via the kde invokeShortcut executor (names read from the guests); thirds/two-thirds/center ride the new 6th executor 'geometry' doing kdotool rect arithmetic against the one enabled kscreen output, with parse failures raising. 'Window Restore' gated wayland-only (x11 silent no-op). Screen-to-screen verbs REMOVED per owner ruling — VS-76 owns them; minimize added per owner ruling (non-destructive). Verification: 28/28 unit files green re-run at finalization (incl. argv-pinned rect math on a 1920x1080 fixture, colored-kscreen parse, no-window loud failures, output-count refusals, wayland-only gate tests); real-daemon pilots on BOTH stack guests with screenshots read back, fails none — artifacts /project/voicectl-vm/e2e-runs/vs16-geometry-wayland-20261210T235632 and vs16-geometry-x11-20261211T000137 (minimize proof = window gone, restored via kdotool windowactivate, back on screen at known rect). Docs: DESIGN.md changelog paragraph appended. Residual: scripted both-stack e2e scenario NOT written (pilot-level proof only — follow-up card on owner approval); live use on the owner's host remains the field check.
<!-- SECTION:FINAL_SUMMARY:END -->
