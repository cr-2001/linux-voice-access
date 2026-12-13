---
id: decision-25
title: >-
  Multi-match clicks open a candidate-only number dialogue; bare numbers answer
  it only while it is live
date: '2026-12-12T23:49:00Z'
status: accepted
---
## Context

Since VS-24 an ambiguous `click <name>` died with "that name is ambiguous
(N candidates)". The owner's ruling of 2026-12-01 (card VS-58) adopts the
Windows Voice Access model: number the matches on the spot and let the
speaker say one. VS-8 already owned the chip drawing and the
`click <number>` firing path; the missing pieces were numbering only the
candidates, accepting the bare number as an utterance, and deciding when
the dialogue is not available.

## Decision

Owner ruling 2026-12-12, implemented the same day:

1. An ambiguous `click` with 2..10 candidates opens a dialogue: chips on
   the candidates only, numbered 1..N in walk order, through the same
   `_draw_hints` path `show numbers` uses, and a report line asking for a
   number (element names only, never the speaker's words).
2. While the dialogue is live the daemon gives it precedence over the
   ordinary routes: a whole-transcript number word is routed as the map's
   own `click <number>` row — the tier ladder and the VS-68 confirmation
   lane apply to the pick exactly as to a named click. Any other utterance
   dismisses the chips first (reason "another utterance"), then routes
   exactly as before the dialogue existed.
3. `show numbers` / `show names` sessions are unchanged: there a bare
   number stays prose (decision-22's numbering is an addressing aid, not a
   dialogue). The daemon branches solely on the session mode (`pick`).
4. Refusals stay the refusal: more than 10 candidates, an overlay that
   will not draw, or the X11 stack (owner ruling 2026-12-12 — chips are
   layer-shell; on kwin_x11 an ambiguous name keeps today's "name it more
   precisely" sentence, no spoken-list fallback). An ambiguity under
   `focus on <name>` also keeps today's refusal: the dialogue fires what
   it numbers, and focus did not ask to fire.
5. No timer: the dialogue lives until the pick, a focus change, a new
   walk, or another utterance — the dismissal set of the Windows model
   minus mouse/keyboard input (not implementable without a new privilege;
   AGENTS.md #4).

## Consequences

- `_HintSession` grows a `pick` mode; the click-by-number lane
  (`_activate_hint`) is shared, so a never-permit candidate stays refused
  and a blocklist candidate arms the confirmation panel even when reached
  by number.
- The fresh re-walk before numbering is mandatory: the AT-SPI child keys
  node handles to its last walk, so candidates from the failing walk are
  unactivatable; the dialogue resolves the same words against the fresh
  nodes, and a tree that settled to one candidate fires through the
  ordinary single-match path with no chips.
- e2e doctrine recorded by b19: every inject batch restarts the daemon,
  and the session lives in the daemon process — dialogue and answer must
  be injected in ONE batch; the answer number is predicted from a census
  and re-asserted against the dialogue's own chips.
- The acceptance run measured VS-86: the first walk after a page load can
  cull a candidate whose first rect read is transiently wrong, so the
  dialogue can open with fewer chips right after a load. Its own card.
