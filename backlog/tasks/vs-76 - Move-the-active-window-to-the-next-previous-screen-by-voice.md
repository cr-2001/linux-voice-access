---
id: VS-76
title: Move the active window to the next/previous screen by voice
status: Done
assignee: []
created_date: '2026-12-10T23:24:00Z'
updated_date: '2026-12-14T00:40:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: enhancement
ordinal: 300000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want `window to next screen` / `window to previous screen` so I can move a window between monitors by voice, the KWin equivalent of Windows Win+Shift+arrow. Carved out of VS-16 by owner ruling 2026-12-10 to be implemented as its own story. Mechanism: KWin exposes screen-to-screen window actions natively — internal names must be verified from the running session (kglobalshortcutsrc / kglobalaccel), then fired through the `kde` invokeShortcut executor; no geometry arithmetic needed. Acceptance reality: the single-output test guests cannot show the move, so resolver/unit proof runs on the guest and the live proof is the owner's host with a second monitor.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 The two phrases load from the audited map with SHA256SUMS regenerated and the vocab check green
- [x] #2 Unit tests pin the invokeShortcut argv to the kwin component + verified internal names for both directions, with a loud no-active-window failure
- [x] #3 2-head guest leg: guest boots with two outputs (numScreens==2 preflight); 'window to next screen' moves the active window's screen 0->1 and 'window to previous screen' 1->0, verified on the KWin scripting wire plus per-head screendump (window absent from head 0, present on head 1)
- [x] #4 Single-output idempotency: both phrases resolve and fire the pinned action on a one-screen session without erroring and without moving anything
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
OWNER RULING 2026-12-13: the host has NO second monitor — the 'host live pilot (second monitor)' evidence path is dead. The live proof becomes the 2-head test guest: vm.sh boots with virtio-vga max_outputs=2 (both heads report connected under the VNC server; QEMU 10.2 screendump takes a head index), preflight asserts numScreens==2 on the KWin scripting wire, then the two phrases must move the active client screen 0 -> 1 -> 0 (wire state + per-head screendump). ACs 3/4 rewritten accordingly; single-output idempotency leg kept.

IMPLEMENTED 2026-12-13 (first increment, mechanism per the card ruling). Names verified SAME DAY on BOTH live guests (kglobalshortcutsrc [kwin]): internal names 'Window to Next Screen' / 'Window to Previous Screen' (the desktop already binds Meta+Shift+Right/Left). Map: two kde rows added (grammar/commands.toml, target 'kwin/<internal name>'), SHA256SUMS re-blessed (a6cd39a9…), vocab 113/113 green. Executor: executors._KDE_NEEDS_ACTIVE pre-checks 'kdotool getactivewindow' (wired focus() seam or live read — the VS-31 pattern) before the D-Bus call, so an empty desktop is a loud refusal, not the silent exit-0 drop the [kwin] actions otherwise are. Units: t_kde_screen_moves pins both argv and the refusal + no-call-before-gate + live-read-gate + per-target scope; t_kde_screen_moves added to the suite runner; test_grammar pins flipped honestly (83->85 commands, 111->113 phrases, carve-out absence check replaced by row pins); suite 30/30 green on the repo venv. AC#4 mechanism half: invokeShortcut fired on BOTH single-output guests through the executor's exact D-Bus path — rc 0, no error, idempotent. REMAINING: AC#4 full (daemon-route single-output leg) and AC#3 (2-head guest: vm.sh virtio-vga max_outputs=2, probes.screenshot head arg, numScreens/client.screen on the KWin wire, new scenario b22 both stacks).

2026-12-14 two-head pilot on the 2-head guest (VM_HEADS=2 cold boot, virtio-vga main + virtio-gpu-pci sec2): AC#3 PASS wayland — layout preflight (KWin supportInformation x-origins [0,1280]) then 'window to next screen' moved the fixture (300,200)->(1580,171) onto screen 2 and 'window to previous screen' returned it (300,200); identity wire logged both hops; per-console QMP screendumps show the window absent from head 0, present on head 1 (e2e-runs/b22_screen_move-20261214T002506). AC#4 PASS wayland (T002634) AND x11 (T003245): both phrases fire the pinned action on one screen, nothing moves, no error. Root cause found for silent no-ops: identical EDIDs make KWin 6.7 auto-MIRROR both outputs at 0,0 while numScreens==2; kscreen-doctor (needs WAYLAND_DISPLAY — its old SIGABRT was only the missing env) applies the side-by-side layout, verified via supportInformation; hand-edits to kwinoutputconfig.json are rewritten at boot. X11 EXCEPTION (recorded per AGENTS #7): rootless Xorg 21.1 cannot span one X screen over two sink-only providers (RRSetProviderOutputSource BadValue, measured) — no x11 two-head layout is buildable in this VM; kwin_x11 DOES register both actions (preflight passed on the 2-head x11 boot) and the single-output route is proven there. 30/30 unit files green. Full record: bench/results/vs76-two-screen-2026-12-14.md.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Map rows + invokeShortcut executor lane (verified kwin internal names, active-window gate) shipped 2026-12-13; live proof 2026-12-14 on the new VM_HEADS=2 guest. Two-head wayland: 'window to next/previous screen' moved the fixture window (300,200)->(1580,171)->(300,200) with per-console framebuffer dumps showing the window absent from head 0 and present on head 1; the trap was KWin 6.7 auto-mirroring identical-EDID outputs, which b22's preflight now un-mirrors via kscreen-doctor and verifies via supportInformation. Single-output idempotency PASS on wayland and x11 (phrases fire the pinned action, nothing moves, no error); 30/30 unit files green. Recorded exception (decision-28): no x11 two-head pixel witness is buildable in the VM (rootless Xorg cannot merge two sink-only providers); route and action registration are proven on both stacks. Evidence: bench/results/vs76-two-screen-2026-12-14.md + e2e-runs T002506/T002634/T003245.
<!-- SECTION:FINAL_SUMMARY:END -->
