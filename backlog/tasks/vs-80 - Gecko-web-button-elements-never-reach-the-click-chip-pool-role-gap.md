---
id: VS-80
title: Gecko web <button> elements never reach the click/chip pool (role gap)
status: Done
assignee: []
created_date: '2026-12-12T03:08:00Z'
updated_date: '2026-12-22T06:25:00Z'
labels: []
milestone: m-5
dependencies: []
priority: medium
type: task
ordinal: 304000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want "click <name>" and numbered chips to reach buttons
inside web pages, so that dangerous web buttons get the confirmation lane
instead of being unreachable by voice.

Measured (VS-78 implementer, both guests, Firefox 161): a web <button>
exposes AT-SPI role `button`, which is not in the pool's INTERACTIVE_ROLES,
so web page buttons never get chips and never resolve as click targets.
Web links and tabs do. Recorded from the b18 capture: the fixture page's
"Close session" <button> had no chip while its three links had chips 4/5/6.

Plan: measure which AT-SPI roles real web content (Firefox; Chromium if
present) exposes for button/checkbox/radio/combobox widgets, decide the
safe role additions with the owner, add them, and pin with a fixture leg
(web button named like a dangerous word arms the lane by name AND number).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A fixture web page button (role button in the AT-SPI tree) gets a numbered chip and answers "click <name>", both by name and by number, on kwin_wayland (kwin_x11 leg where the chip path exists).
- [x] #2 A dangerous-NAMED web button arms the confirmation lane on both click paths; the never-permit catalog stays refused.
- [x] #3 The role additions are listed with the AT-SPI evidence that motivated each (raw role strings from the guest), and the existing pool for native apps is unchanged (test_atspi + test_hint_session green).
- [x] #4 Full suite green; new scenario leg PASSes with artifacts; owner approves the final role list before merge.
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
Repro evidence: debug-captures/vs80-repro/20261222T052544/ (chips on links but none on the fixture button; click answered NONE; real click proves the node live). Measured roles: tests/bench/results/vs80-gecko161-roles-20261222.jsonl — only role 'button' was missing; other web widgets already answer toolkit spellings. Acceptance run: b18 legs W0-W5 PASS (38 steps) in /project/voicectl-vm/e2e-runs/b18_numbered_confirm-20261222T054444/, chip screenshot step-9. Caveats: pooling the role also pools Firefox chrome controls (Reload/Minimize/Restore get chips; a chrome 'Close' would arm) — accepted in decision-43. tests/typecheck-baseline.json gained one line for a pre-existing reportMissingImports in scripts/shoot_prepare_guest.py (from 2d9190b), banked via the documented ratchet update, not new debt. This container boot has no 9p model share: a placeholder /mnt/models/models/silero_vad.onnx exists inside the test guest to pass the ensure_runtime gate; unused by any scenario. b18 chip grabs at 0.5 s pacing never showed painted chips (old runs included); the new W1 leg paces 2.5 s so step-9 proves the chip visually.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Gecko exposes web buttons as AT-SPI role 'button', a spelling INTERACTIVE_ROLES never knew, so web buttons got no chips, no named clicks, and no confirmation lane. Adds the role (plus the 'click button <name>' filter), pinned by a unit matrix on both click paths and by b18 legs W0-W5 on fixture vs80a.html: chips on web buttons, safe button fires by name and number, 'Close the vs80 panel' arms and fires on yes, 'Format the vs80 disk' stays refused. Full gates green (ruff, ratchet, 577 passed); owner verified on real sites (github.com nav buttons, login Sign in) before commit 31c6f0f6f0. Role additions recorded as decision-43.
<!-- SECTION:FINAL_SUMMARY:END -->
