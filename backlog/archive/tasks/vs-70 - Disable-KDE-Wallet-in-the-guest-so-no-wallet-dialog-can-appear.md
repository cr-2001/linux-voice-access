---
id: VS-70
title: Disable KDE Wallet in the guest so no wallet dialog can appear
status: Done
assignee: []
created_date: '2026-12-08T04:57:00Z'
updated_date: '2026-12-08T05:29:00Z'
labels: []
milestone: m-7
dependencies: []
priority: high
ordinal: 294000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the test harness, I want the guest VM to never raise a KDE Wallet dialog, so that scenarios measure product behavior instead of dialog dismissal. Today the golden image has no wallet configuration, kwalletd pops a modal "create wallet" prompt on the first browser/terminal launch, and b13_paste_gate.py:386 conditions the run on Escape-dismissing it (kit.py:241 dismiss_dialogs). Wallets are not part of any test workflow. Fix at the source: disable the wallet in the golden build recipe (vm/cloud-init/user-data.tmpl, tester user, e.g. kwalletrc [Wallet] Enabled=false plus hiding the kwalletd D-Bus activation service; verify package removal of plasma-wallet is dependency-safe before choosing it) and idempotently in ensure_runtime (tests/e2e/lib/guest.py) so existing clones are covered before the golden rebuild. Then remove dismiss_dialogs from kit.py and its b13 call site - no dismissal fallback stays.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Fresh boot of both stack clones: launching Firefox and Konsole raises no window whose title matches 'KDE Wallet' (wmctrl -lp check), on kwin_wayland and kwin_x11
- [x] #2 kwalletrc reports the wallet disabled and pgrep finds no kwalletd process after browser+terminal launch, both stacks
- [x] #3 dismiss_dialogs is absent from tests/e2e/s2_helpers/kit.py and no scenario references it (grep clean)
- [x] #4 b13_paste_gate runs PASS on both stacks with the dismissal code removed, screenshots free of wallet dialogs
- [x] #5 vm/cloud-init/user-data.tmpl carries the same disable so a rebuilt golden never needs the runtime step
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
Owner ruling 2026-12-08 during VS-7: dialog dismissal encoded in the test is inadequate; the dialog must not appear. Execute only after the running VS-7 harness agent (GateDebug) finishes - it owns kit.py, b13 and the guests right now. Related: VS-7, VS-62.

VERIFIED 2026-12-08, guests reverted to clean first. Mechanism: kwalletrc [Wallet] Enabled=false + per-user Hidden=true D-Bus overrides (kwalletd5/6) + pkill, applied in _disable_wallet() inside ensure_runtime (guest.py; runs every scenario) and baked into user-data.tmpl write_files. Uninstall ruled out by probe: rpm -q plasma-wallet NOT INSTALLED on a wallet-prompting guest - other packages own the service files. b13 PASSES both stacks with dismiss code removed (x11 run 20261208T051022, wayland 20261208T052407), self-report lines live in every inject; post-run probes: KWALLETD5/6-DEAD both stacks, rc-file Enabled=false, x11 wmctrl (DISPLAY=:0 - unset display lies) no wallet window, wayland enumeration = 5 fixture windows only. Screenshots read: no wallet UI anywhere. Note: wayland b13 failed once (run 20261208T051632) at ff-notes - NOT wallet: route=paste, text landed in URL bar, Gecko focus handover raced the unpadded dictation; padded like focus-lost, re-run green, flake id in scenario comment. kdotool search exits 0 on empty matches - window-list checks must inspect output, never the exit code.
<!-- SECTION:NOTES:END -->
