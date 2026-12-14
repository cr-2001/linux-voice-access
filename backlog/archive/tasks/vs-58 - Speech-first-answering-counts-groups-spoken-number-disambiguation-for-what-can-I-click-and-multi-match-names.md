---
id: VS-58
title: >-
  Numbered disambiguation for multi-match names: chips on the candidates, say a
  number, click <number> picks
status: Done
assignee: []
created_date: '2026-11-28T02:33:00Z'
updated_date: '2026-12-12T23:50:00Z'
labels: []
milestone: m-5
dependencies: []
priority: high
ordinal: 268000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Story
As the admin, I want a name that matches several elements to attach visible numbers
to the candidates and let me answer with a number, so an ambiguous click resolves
in-dialogue instead of failing with 'that name is ambiguous'.

## Rescoped by owner ruling 2026-12-09
The original story also covered a spoken COUNTS+GROUPS answer for 'what can I
click'. That half is dropped: real usage shows the phrase is superseded by
`show numbers` / `show names` - the overlay itself is the answer, and a spoken
listing of the same content is unwanted. The command's current behavior stays
as-is; answering design lives no more.

## Scope (the surviving half - owner ruling 2026-12-01, Windows Voice Access)
- `click <name>` / `focus on <name>` resolving to several elements opens the
  VS-8 hint session over THE CANDIDATES ONLY: number chips attached to each
  matching element via the existing layer-shell overlay, spoken prompt asks
  for a number. Bare `click <number>` (or a bare number) then fires exactly
  that candidate. Numbers live only for the dialogue: dismissed on the pick,
  on a focus change, or on any unrelated utterance.
- Click-time validation and the destructive blocklist run unchanged inside the
  dialogue; a blocklisted candidate stays REFUSED even when its number is
  said.
- Threshold: every multi-match (2+) enters the dialogue; if implementation
  shows a cheap lower bound deserves different handling, record the decision
  before shipping.
- Reuse, do not reinvent: the numbering, session state, and dismissal already
  ship (VS-8, merged at 18b8a28); consume VS-24.1 resolver ordering where the
  candidate order matters.

## Out of scope
- Spoken per-role counts / groups for 'what can I click' (dropped, ruling
  above); the phrase's terminal listing (unchanged); ordering research
  (VS-24.1); confirmation lane for destructive actions (VS-68 - this card's
  dialogue is the pattern VS-68 reuses).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 click <name> matching 2+ elements shows chips numbered over exactly the candidates and asks for a number; nothing fires yet
- [x] #2 a spoken number then fires exactly that candidate and dismisses the chips
- [x] #3 focus change or a non-matching utterance during disambiguation dismisses with nothing fired
- [x] #4 blocklisted candidates inside a multi-match stay refused even when their number is spoken
- [x] #5 deterministic unit tests over fake trees; suite green
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
OWNER RULING 2026-12-01: multi-match UX follows WINDOWS VOICE ACCESS exactly, verified against the MS doc (support.microsoft.com 'use voice to interact with items on the screen'): 'If your command results in multiple items that could be a possible match, voice access attaches a number to each of them and asks you to pick which one you want to interact with' — numbered labels ATTACHED ON THE CANDIDATES themselves (overlay-style), selection by spoken number; overlays dismiss on selection, on any successful voice command, and on mouse/keyboard use. The 'spoken-only' stance in the original story is superseded: candidate numbers must also be VISIBLE (same drawing path decision as VS-57's surface; VS-8's full overlay reuses it later).

OWNER RULING 2026-12-09, rescoped: the spoken counts+groups answering of 'what can I click' is DROPPED from this card - in real use the phrase is superseded by show numbers / show names (owner), the overlay is the answer. Scope is now ONLY the multi-match disambiguation dialogue demanded by the 2026-12-01 Windows-Voice-Access ruling. Current behavior to replace: executors.py:563 fails the utterance with 'that name is ambiguous (N candidates)'. The drawing + click <number> path exists since VS-8 (merged 18b8a28); this card wires the resolver into it.

OWNER RULING 2026-12-12: X11 is skipped for this card - chips are Wayland layer-shell only; on kwin_x11 an ambiguous name keeps today's 'name it more precisely' refusal, no spoken-list fallback. ACs verified on kwin_wayland.

ACCEPTED 2026-12-12, both stacks. Units 29/29 (per-file harness; plain 'pytest tests/' INTERNALERRORs at test_debuglog pre-existing). e2e: b19_disambiguate PASS wayland (dialogue: verdict AMBIG '2 candidates, 2 tagged, session up', chips on link+checkbox only, decoy untagged, nothing fired; bare 'one' -> FIRED 'hint 1 -> VS58 Open report (link)', dismiss 'activated', navigation proves the link; dismissal leg: 'note the chips' -> dismiss 'another utterance' then paste route, page untouched; numbering step: dialogue gave the link #1 as the census predicted) and PASS x11 (today's refusal sentence, no chips, nothing fired). b18_numbered_confirm PASS wayland = show-numbers regression green. Scenario fixes: X11 branch moved before the census (show numbers is refused there by the stack gate); legs single-injection (every inject batch restarts the daemon, session dies between batches); census SETTLE gate re-walks until both candidates pool. The settle walk exists because of VS-86 (box-gate transient cull, found here: first post-load walk pools 14 rows oov=1, from ~3.2 s pools 15 - filed as its own bug). Pointer-move dismissal NOT implemented: KWin exposes cursorPosChanged but the kwinscript bridge is a last-write identity cache - a motion feed would need throttling + VS-49 self-report + a fourth pinned wire method; dismissal is already covered by focus change, new walk, and any other utterance. focus-on ambiguity keeps the refusal (the dialogue fires, focus did not ask to fire).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Ambiguous 'click <name>' (2..10 candidates, wayland, overlay up) now numbers the candidates through the shared chip path and answers a spoken number via the map's own click row - tier ladder and VS-68 confirm lane apply to picks unchanged. Bare numbers are accepted only while a pick-mode session is live; show-numbers semantics and all refusal paths (>10, X11, overlay down, focus) are untouched. Verified: 11 new unit groups in test_hint_session (29/29 suite), b19_disambiguate PASS on kwin_wayland and kwin_x11, b18 regression PASS. Design recorded as decision-25; follow-ups on the board: VS-86 (box-gate post-load transient, found by this card's census), mouse-dismissal parity left out deliberately (privilege).
<!-- SECTION:FINAL_SUMMARY:END -->
