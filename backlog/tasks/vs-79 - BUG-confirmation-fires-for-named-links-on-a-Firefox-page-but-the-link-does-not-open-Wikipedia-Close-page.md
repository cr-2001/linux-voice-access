---
id: VS-79
title: >-
  BUG: confirmation fires for named links on a Firefox page but the link does
  not open (Wikipedia 'Close' page)
status: To Do
assignee: []
created_date: '2026-12-12T03:07:00Z'
labels: []
milestone: m-2
dependencies: []
priority: high
type: bug
ordinal: 303000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Reported by the owner on the host (Fedora 44, kwin_wayland, Firefox), 2026-12-12.

Reproduce:
1. Open https://en.wikipedia.org/wiki/Close in Firefox.
2. Say "show numbers" — the many links containing the word "close" get numbered chips.
3. Say "click <N>" for one of those links -> the confirmation panel arms (correct).
4. Say "yes" (or the shown confirm phrase).

Expected: the link opens once.
Actual: nothing happens; the link is never clicked. Confirmations for other
targets (buttons/menu items/tabs, and the b15/b17/b18 scenario legs) do fire,
so the arm/answer path works - the failure is specific to these links.

Environment: owner's host desktop; the shipped code is the VS-68/VS-78
confirmation lane. Contrast evidence already in the repo: b18's fixture-page
danger link ("Cancel account") DOES arm and fire on yes both stacks, so the
gap is between the fixture page and real web content (candidates to measure,
not assume: revalidation census drift on a long lazy Gecko tree, off-screen
rect after panel focus, action name handling on real pages).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A failing VM reproduction exists FIRST: same page (or a byte-faithful local fixture mirroring the many-close-links structure when the guest has no network), chip, arm, yes, and the observed non-fire captured with daemon log lines.
- [ ] #2 Root cause is stated from measurement (which check refuses or which call no-ops) and recorded on the card, not guessed.
- [ ] #3 Fix is pinned by a red-first unit or scenario check; the scenario leg then PASSes both kwin stacks, and the b18 danger-link leg stays green.
- [ ] #4 Owner drill: on the real Wikipedia page on the host, click <N> + yes opens the link exactly once.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
