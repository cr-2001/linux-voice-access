---
id: decision-22
title: >-
  Hint labels are element chips not a grid; spoken-number normalization accepts
  a, and, digits; coordinate clicks not planned
date: '2026-12-08T21:43:00Z'
status: accepted
---
## Context

VS-8.2's GO verdict unblocked the desktop hint lane. Two framings needed owner
clarification before VS-8 implementation: what the labels physically are (the
2026-11-02 screen-grid rejection and VS-8's original letter-code framing both
raise alternatives), and how spoken numbers become element ids. The spike's
demo pools (5-26 tags) had invited the guess that tag count is capped for
legibility.

## Decision

Owner rulings 2026-12-08 (conversation, confirmed same day):

1. Element chips, not a grid. Number labels sit directly on top of the
   clickable items (AT-SPI rect placement, proven by VS-8.2). No grid
   coordinate system; nothing about the feature requires one.
2. Tag count is not capped by legibility — the user reads the number off the
   chip on the thing they are looking at, so any integer is equally readable.
   The binding ceiling is ASR decode accuracy of compound number words, which
   VS-8 measures on-model (bench), not by analogy to other products.
3. The spoken-number resolver must absorb human variation: "a"/"an" as one,
   "and" as filler ("a hundred and two"), digit transcriptions ("click 42"),
   and hyphenation (already folded by grammar.normalize). Unknown word
   sequences refuse with an ask — never a guessed integer.
4. Coordinate/synthetic-pointer clicking is NOT planned. Activation stays on
   the production doAction lane; the elements that expose neither Action nor
   Selection are a future fallback decision, not this feature.

## Consequences

- The resolver is a small deterministic pure function inside the click
  argument lane; the folding of "a"/"and" never touches ordinary map phrases.
- Chip labels and lookup keys are generated from one number-word routine, so
  display and match cannot drift.
- Label-specific engineering (rect dedup, scroll-time rect repoll, dense
  inline de-overlap, per-output surfaces, tag-text privacy) is VS-8 scope and
  is recorded in the VS-8 plan.
- Bench obligations: number-word decode accuracy curve on this model plus
  check_map_vocab for the new phrases, before the tag ceiling ships.


