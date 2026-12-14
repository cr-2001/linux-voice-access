---
id: VS-48
title: >-
  User story: make 'what can I click' actually usable (research Mac/Windows
  discoverability UX, then pick a model)
status: Done
assignee: []
created_date: '2026-11-27T22:30:00Z'
updated_date: '2026-11-28T02:45:00Z'
labels:
  - needs-research
  - ux
milestone: m-5
dependencies: []
priority: high
ordinal: 258000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner story (2026-11-28)
When the owner asks 'what can I click', they get a short truncated list (15 of 481) that only appears in the terminal - hard to use, and after the visibility gate it is still capped. This card owns making clickable-element discovery genuinely usable.

## Scope - requirements first, implementation later
1. Requirements: how the owner works (eyes on screen vs terminal? speech? headless?), what they need to know (names? positions? categories?), how many items are humanly usable per screen, per-toolkit realities (Qt/GTK/Gecko naming quality differs wildly).
2. Research how the incumbents do it: macOS Voice Control (numbered grid overlays / 'show numbers', item naming), Windows Voice Access (numbered overlay grid for every element, 'show numbers 1-2', list commands), Talon (speech shortcuts on visible text, mousegrid), NVDA/Voice Notebook for comparison. Note which need overlay drawing (our Wayland-safe constraint + KDE/X11 stack gate!) vs pure speech/listing.
3. Evaluate options for voicectl: (a) copy a model wholesale, (b) hybrid (speech grouped by region 'links on the page: 12, say more'), (c) the VS-8 letter-overlay endgame as the real answer - link it here and decide whether VS-8.2 graduates to be this card's implementation, (d) terminal/console improvements only.
4. Deliverable: requirements doc + compared options table + recommendation + follow-up implementation card(s). Owner picks before anything builds.

## Acceptance
Doc lands in docs/ or decision recorded via backlog decision; follow-up implementation card(s) created with owner sign-off; VS-8/VS-8.2 status reconciled with the chosen path.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T02:45:00Z

---

Closed: research doc (f9c1898), owner picked the two-tier model via story rulings 2026-11-28, follow-ups approved and created (VS-57 surface, VS-58 speech answering, VS-59 persistence; VS-8.2 retargeted to numbers; VS-56 parked grid fallback; VS-45 acceptance extended). Model recorded as decision-12. VS-8 parent: letter framing superseded per decision-12, card status left to owner.

---
<!-- COMMENTS:END -->
