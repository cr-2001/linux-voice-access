---
id: VS-58
title: >-
  Speech-first answering: counts + groups + spoken-number disambiguation for
  'what can I click' and multi-match names
status: To Do
assignee: []
created_date: '2026-11-28T02:33:00Z'
updated_date: '2026-12-01T00:47:00Z'
labels: []
milestone: m-5
dependencies: []
priority: high
ordinal: 268000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Story
When the owner asks "what can I click", the spoken answer leads with COUNTS and GROUPS ("12 links, 4 buttons, 2 menus here; say a name or a number"), and when a name matches many elements (the 37-menu-items storm from the Firefox capture) the system asks for a NUMBER and clicks the numbered element - the Windows Voice Access "say the number" pattern, but spoken-only.

## The reference behavior (read these before designing)
- Microsoft Voice Access, interact with items: https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-voice-to-interact-with-items-on-the-screen - "Show numbers" numbers items; "Click 12" acts; numbers re-issue on demand.
- Microsoft Voice Access command list: https://support.microsoft.com/en-us/accessibility/windows/voice-access/voice-access-command-list - the "show numbers" / "click <number>" command pair.
- Voicectl-side analysis with per-system sync semantics: docs/DISCOVERABILITY-UX.md §2.3 (Windows) and §4 (option d - this card is its voice tier).

## Scope boundaries
- This card = WHAT the system says and the number→element binding (numbers assigned per walk, valid until the screen changes or the next utterance).
- WHERE answers render is the sibling story ("Answer surface...", same milestone) - this card must work voice-only even if that surface never ships.
- Ordering (visible-first, on-screen ranking) belongs to VS-24.1 ("Rank on-screen candidates first in the AT-SPI resolver") - consume its order, do not reinvent it.
- Destructive blocklist still applies before any numbered click.

## Acceptance
- "what can I click" answers with per-role counts + the few best names, never a silent 15-line dump, for the 314-element Dolphin and 481-element Firefox captures (replay fixtures exist under bench/results/);
- a name matching >3 elements triggers "say a number" and "3" fires the right one (numbering echoed in the answer AND, when the overlay story ships, on screen);
- deterministic unit tests (fake trees), suite green.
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
OWNER RULING 2026-12-01: multi-match UX follows WINDOWS VOICE ACCESS exactly, verified against the MS doc (support.microsoft.com 'use voice to interact with items on the screen'): 'If your command results in multiple items that could be a possible match, voice access attaches a number to each of them and asks you to pick which one you want to interact with' — numbered labels ATTACHED ON THE CANDIDATES themselves (overlay-style), selection by spoken number; overlays dismiss on selection, on any successful voice command, and on mouse/keyboard use. The 'spoken-only' stance in the original story is superseded: candidate numbers must also be VISIBLE (same drawing path decision as VS-57's surface; VS-8's full overlay reuses it later).
<!-- SECTION:NOTES:END -->
