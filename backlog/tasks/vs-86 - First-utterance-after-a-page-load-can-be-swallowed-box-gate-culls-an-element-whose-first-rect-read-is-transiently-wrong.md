---
id: VS-86
title: >-
  Saying 'click' within a few seconds after opening a web page acts as if the
  link were not there
status: To Do
assignee: []
created_date: '2026-12-12T23:40:00Z'
updated_date: '2026-12-13T00:22:00Z'
labels:
  - bug
milestone: m-5
dependencies: []
priority: medium
type: bug
ordinal: 310000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Open a web page, then say "click" for a link you can see within a few
seconds: voicectl answers as if the link did not exist - "nothing clickable
in the app matches that name" - and `show numbers` leaves it unnumbered.
Wait a few seconds and the same command works. Found while accepting VS-58
on the wayland VM guest (b19_disambiguate), 2026-12-12.

Reproduce:
1. Boot the wayland guest; start firefox fresh (own profile) on
   tests/e2e/pages/vs58a.html.
2. Within ~3 s of the page loading, run a walk: say "show numbers", or call
   hub.interactive with a trace.
3. Look for the marker link "VS58 Open report" among the chips.

Expected: every shown, visible interactive element pools, including the link.
Actual: the walk at t=0.1 s after load pooled 14 rows with trace
prune.out_of_view=1 and the link missing (no chip, not clickable by name);
every walk from t=3.2 s pooled 15 rows with the link, stable. Reading the
same link's component extents directly (gi Atspi get_extents) answers
8,254,135,22 - inside the window box [0,0,1280,754] - at all times probed;
the wrong rect reaches only the walk's single read.

User-visible consequence: the first phrase after a page load can be eaten.
`click <link>` answers "nothing clickable in the app matches that name" and
`show numbers` misses the element, for the few seconds until Gecko's read
settles. The cull counts like a real off-window cull, so nothing in the log
names it as a transient.

Mechanism: the VS-66 box gate judges each pooled row from ONE be.rect()
read (src/voicectl/atspi.py, _box_verdict "outside" -> culled). VS-66
already documents Gecko answering container rects wrong; this measures a
pooled CHILD answering transiently wrong right after load (pre-reflow),
which the single read cannot tell from a real off-window element.

Evidence: e2e-runs/b19_disambiguate-20261212T231950 (census leg recorded
rows=check box only); the measured settle series t=0.1 pool=14 oov=1 ->
t>=3.2 pool=15 oov=0, same firefox instance, a walk every 3 s. b19's census
now re-walks until both candidates pool (settle gate) and records the walk
count, which hides the race for the dialogue legs but not for users.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Open a fresh page and say 'click <visible link>' within 2 seconds: the link is clicked, and 'show numbers' numbers it
- [ ] #2 A regression check exists: a unit test on a fake app that answers one wrong rectangle then the right one, or an e2e leg whose first walk after a fresh page load pools every visible element
- [ ] #3 The debug capture says whether a cull was re-checked (transient) or confirmed off-window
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
Fix directions for the owner to rule on: re-read the suspect rect once after a short delay before culling; or cull only when two consecutive reads agree; or trust showing+visible states over the box verdict for pooled children.
<!-- SECTION:NOTES:END -->
