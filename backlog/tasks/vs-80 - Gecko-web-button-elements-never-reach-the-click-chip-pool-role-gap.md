---
id: VS-80
title: Gecko web <button> elements never reach the click/chip pool (role gap)
status: To Do
assignee: []
created_date: '2026-12-12T03:08:00Z'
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
- [ ] #1 A fixture web page button (role button in the AT-SPI tree) gets a numbered chip and answers "click <name>", both by name and by number, on kwin_wayland (kwin_x11 leg where the chip path exists).
- [ ] #2 A dangerous-NAMED web button arms the confirmation lane on both click paths; the never-permit catalog stays refused.
- [ ] #3 The role additions are listed with the AT-SPI evidence that motivated each (raw role strings from the guest), and the existing pool for native apps is unchanged (test_atspi + test_hint_session green).
- [ ] #4 Full suite green; new scenario leg PASSes with artifacts; owner approves the final role list before merge.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
