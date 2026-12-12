---
id: VS-79
title: >-
  BUG: confirmation fires for named links on a Firefox page but the link does
  not open (Wikipedia 'Close' page)
status: To Do
assignee: []
created_date: '2026-12-12T03:07:00Z'
updated_date: '2026-12-12T05:33:00Z'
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
- [x] #1 A failing VM reproduction exists FIRST: same page (or a byte-faithful local fixture mirroring the many-close-links structure when the guest has no network), chip, arm, yes, and the observed non-fire captured with daemon log lines.
- [x] #2 Root cause is stated from measurement (which check refuses or which call no-ops) and recorded on the card, not guessed.
- [x] #3 Fix is pinned by a red-first unit or scenario check; the scenario leg then PASSes both kwin stacks, and the b18 danger-link leg stays green.
- [ ] #4 Owner drill: on the real Wikipedia page on the host, click <N> + yes opens the link exactly once.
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
Repro (guest :2202, wayland, scenario b18b_close_link, artifact b18b_close_link-20261212T033957): numbered click on a close-named row of a disambiguation-style list arms "'• Close (TV series)' (list item)" and YES answers outcome FAILED - daemon line: FIRE FAILED ... 'list item' exposes no action to fire and cannot be selected via its list; page-side title proof shows no navigation. Second real-page measurement (b18b_close_link-20261212T035159): the same rows on the live page answer action clickAncestor; YES then reads outcome FIRED - clicked '• Close (Kim Wilde album) , 1988' (list item) via clickAncestor - and the title never moved: the owner's nothing-happens has both spellings.
Root cause (from measurement, not guessed): on a Gecko web document a list entry is pooled as its 'list item' ROW - a container with no action of its own, or only the ancestor-pressing no-op clickAncestor - whose name is bullet plus content, while the actionable link (role link, action jump) sits inside it and loses the chip to the container's rect containment. The confirmation stored the row; revalidation passed; the fire had nothing to press.
Fix (src/voicectl/atspi.py, walk admission): a 'list item' under a document web is eligible only when it offers a real action of its own (ARIA options answer 'select'); rows with no actions or only clickAncestor leave the pool (no new prune axis; outside documents the VS-25 selection lane is untouched). Chips, name resolution and the stored confirmation now land on the link.
Red pins: unit t_web_list_rows in tests/test_atspi.py (red 2/5 checks before the fix) + scenario leg L (fixture list-row, outcome FAILED) and wiki leg; green after: legs W/C/S/L/WIKI [ARMED,FIRED] with navigation, real page chip 28 link 'Close (Kim Wilde album)' -> title 'Close (Kim Wilde album) - Wikipedia'. 29/29 units.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Root cause measured: the walk pooled Gecko list ENTRIES as their list item row (name = bullet + content; only action clickAncestor, which presses an ancestor and no-ops on a row whose clickable content is inside it) and the containment rule gave that row the chip, so the confirmation stored the container - failing loudly ('no action to fire') or lying FIRED while the page never moved. Fix (atspi.py admission): a list item inside a document is pooled only with a real action of its own (ARIA 'select' options stay); outside documents the VS-25 selection lane is untouched. Repro-first with BOTH outcome spellings captured; t_web_list_rows red->green; b18b_close_link adds fixture + REAL-Wikipedia legs: chip->ARMED '(link)'->FIRED->window title moved to the target article, PASS both stacks (e2e-runs/b18b_close_link-20261212T040758 wayland numbered / -20261212T040643 x11 named); b18 stays green. Suite 29/29. AC4 = owner desk drill on the real page after host pull - stays open until drilled.
<!-- SECTION:FINAL_SUMMARY:END -->
