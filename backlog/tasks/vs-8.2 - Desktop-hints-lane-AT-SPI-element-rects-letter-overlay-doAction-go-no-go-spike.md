---
id: VS-8.2
title: >-
  Desktop hints lane: AT-SPI element rects -> NUMBER overlay -> doAction
  (go/no-go spike)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-28T02:44:00Z'
labels:
  - stt
  - from-HS-154.2
milestone: m-5
dependencies:
  - VS-6
parent_task_id: VS-8
priority: low
ordinal: 203000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Amended 2026-11-28 by owner ruling (was: letter overlay)
Owner asked "so numbers are better than letters?" - answered yes for voice (letter confusion B/D/P/T/V/E/Z under a small-vocabulary STT; number words are proven through this repo's vocab gate by the shipped desktop-number verbs; Windows Voice Access and macOS Voice Control both chose numbers; letters persist in Vimium only because TYPING disambiguates them). Story retargeted to NUMBERS.

## Spike question (unchanged): can we draw numbered tags over clickable elements and click them?
Take the walk's element rects (VS-45 chrome acceptance now guarantees Firefox toolbar/links are reachable), draw number tags next to each interactive element via the KWin-script surface (src/voicectl/kwin_script/), and fire doAction on "click <number>".

## Semantics to validate (research findings baked in, docs/DISCOVERABILITY-UX.md §2.3/§4)
- SNAPSHOT, not live: the tags are one walk's answer; they are DISMISSED on activation change / focus change (KWin script already receives these events) - never left pointing at stale geometry.
- Click-time validation: before doAction, re-check the numbered element is still the one walked (tree re-read of just that path); mismatch = refuse + "say show numbers again".
- Number words must clear bench/check_map_vocab.py (extend the one..ten ladder; document the ceiling the spike finds, e.g. how high numbering goes before phrases get unreliable).
- Destructive blocklist applies before any numbered click.

## Acceptance (spike verdict, go/no-go with evidence)
- Tagged Firefox page (chrome + content) and Dolphin; "click <n>" fires the right element >= the bar VS-24 set for named clicks;
- dismissal + click-time validation demonstrably prevent stale clicks (unit-replay of a changed tree);
- verdict note recorded; persistence mode is explicitly OUT of scope (separate story, VS-59).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
decision-10 evidence: rects fine for menus/toolbars (86-100%) but kcalc 30% rect/36% named and 3000-node trees walk <1s -> overlay must generate short labels for unnamed nodes and scope per region (show numbers here semantics). Selection interface (not Action) for list rows per VS-25 note.
<!-- SECTION:NOTES:END -->
