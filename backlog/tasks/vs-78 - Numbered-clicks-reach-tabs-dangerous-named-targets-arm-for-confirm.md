---
id: VS-78
title: Numbered clicks reach tabs; dangerous-named targets arm for confirm
status: To Do
assignee: []
created_date: '2026-12-11T17:54:00Z'
updated_date: '2026-12-11T18:02:00Z'
labels: []
milestone: NORMAL-m2
dependencies: []
priority: high
type: task
ordinal: 302000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want the "show numbers" chips to number browser and
Konsole tabs too, and any numbered target whose name looks dangerous — a tab,
a link, or a button — to arm the confirmation panel instead of firing blind,
so that I can reach tabs with "click seven" and confirm the false positives of
the dangerous-name check from what the panel actually shows me.

Today "click <number>" hits the enumerated chip targets, tabs are clickable by
name ("click tab three") but not reliably numbered with the chips, and the
dangerous-name arm path covers named clicks; whether the numbered path arms
for a dangerous-named target must be pinned per element class (tab/link/button)
by the implementer, not assumed.

Plan:
- Measure the chip enumeration set (scripts/overlay_qt.py + atspi target
  enumeration) on Konsole and Firefox both stacks: which roles get chips
  today, whether page tabs are in it, what "click N" resolves to.
- Include page tabs in the numbered set (and keep names/aliases working).
- Route every click path (named AND numbered) that resolves to a
  dangerous-named element through the VS-68 lane: panel names the real target,
  yes / shown phrase fires once, no cancels, timeout expires. The panel showing
  the true target is the false-positive escape the owner asked for.
- Never-permit catalog stays refused on every path, numbered included.
- Pins: unit matrix (role x path x tier), both-stack VM legs on real Firefox +
  Konsole windows (active-tab check as the oracle, screenshot pair for the
  armed panel), suite + bench green.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 show numbers puts numbered chips on Konsole AND Firefox tabs (both stacks): unit pins the enumeration includes the page-tab role; VM scenario shows the chip overlay desktop shot and fires "click seven" (or the fixture tab count) selecting that tab — the active tab is the oracle, checked by AT-SPI structure, before and after.
- [ ] #2 A numbered click resolving to a dangerous-NAMED element (a tab, a link, or a button whose name matches the dangerous set) does not fire: the confirmation panel appears naming the real target (screenshot pair baseline-vs-armed); yes fires it once; no cancels; silence expires it — on both stacks.
- [ ] #3 The same dangerous target named directly (click close) and by number arms identically — no click path bypasses the lane (unit matrix: element role x click path x tier); map confirm = true rows and safe targets are unaffected by the change.
- [ ] #4 A never-permit catalog name stays REFUSED on the numbered path too — no arm, no fire, counts-only log line.
- [ ] #5 Full unit suite green; bench pair green; the new VM scenario PASSes both kwin stacks with artifacts; no new privileges; map re-blessed via SHA256SUMS if it changes.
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
Owner ruling 2026-12-11: numbered clicks keep the element's own click action (tab = select). Do NOT add close semantics to numbered clicks unless the chip actually sits on a close button element. The 'close tab seven' phrase is NOT in scope. Deferred later candidate the owner called possibly good: enumerate each tab's own close (x) button so a numbered chip lands on top of it, making 'click N' close that tab through the confirmation lane naturally.
<!-- SECTION:NOTES:END -->
