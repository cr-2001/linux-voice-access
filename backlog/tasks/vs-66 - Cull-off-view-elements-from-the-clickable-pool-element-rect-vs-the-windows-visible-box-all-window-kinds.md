---
id: VS-66
title: >-
  Cull off-view elements from the clickable pool: element rect vs the window's
  visible box, all window kinds
status: To Do
assignee: []
created_date: '2026-11-29T21:41:00Z'
labels:
  - atspi
  - visibility
milestone: m-5
dependencies: []
priority: high
ordinal: 287000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner direction 2026-11-29 (follow-up to the VS-62 A2 finding).

The VS-47 rule says: what the speaker cannot see is never interactable. Today the pool enforces it with two signals only: the toolkit's showing+visible states and a w>0,h>0 rect fallback (atspi.py _on_screen). Neither signal means INSIDE THE WINDOW BOX. A page scrolled below the fold keeps showing|visible and a positive rect, so every below-the-fold link is in the clickable pool. Consequences: (1) invisible links eat the walk budget - the A2 article page (~3000 nodes) truncated at 1500 partly on links nobody could see; culling to the box shrinks real pools and pages fit more often; (2) a voice name can fire a click on an element the user has never seen, which contradicts the ruling.

Scope: ALL window kinds, not just browsers - clipped dialogs, panels, off-screen-anchored subwindows, Qt/GTK scrolled areas behave like the browser case; the rule belongs in the shared walk, not a per-toolkit hack.

Known facts to build on: the backend already exposes an absolute rect reader (PyAtspiBackend.rect / GiBackend.rect, documented as the visibility gate's fallback signal); the corpus dump (bench/results/firefox-full.jsonl, 4293 rows) recorded NO rects, so step 1 is making the bench probe persist rects and measuring the off-view fraction per app before deciding anything. Do not double-cull: hidden-tab documents and closed menus are already pruned by states - box-culling is the missing third axis, its trace key must stay separate (e.g. pruned_out_of_view).

Open design questions the implementation must answer with measurements, not taste: which box (KWin client geometry via the existing kdotool/scripting probes vs the frame node's own component rect - the two differ by CSD shadows; Wayland and X11 respectively); whether nested scroll containers get clipped per-container (Gecko already clips its viewport via states? measure) or window-box only; what happens when the rect signal is unavailable (unjudged: keep the element and COUNT it, mirroring docs_unjudged today); cost (one rect read per candidate node - price it on the host before adopting, the bench's role-read pricing precedent at atspi.py _DOCUMENT-scan comments shows the style expected).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Bench probe persists per-node rects; a re-dump quantifies the off-view fraction for Firefox, Konsole, and one GTK app (numbers in the task notes)
- [ ] #2 Walk culls nodes whose rect lies fully outside the window's visible box; trace reports the count under its own key; hidden-tab/closed-menu pruning unchanged and still counted separately
- [ ] #3 Rect unreadable => element stays in the pool and the miss is counted (never silently dropped)
- [ ] #4 Contract tests in tests/test_atspi.py pin: fully-outside culled, partially-inside kept, unjudged kept+counted, per-stack geometry source proven on kwin_x11 AND kwin_wayland (e2e scenario or unit over recorded fixture)
- [ ] #5 A long scrolled page's pool loses its below-the-fold links and the A2-style walk no longer truncates on them
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
