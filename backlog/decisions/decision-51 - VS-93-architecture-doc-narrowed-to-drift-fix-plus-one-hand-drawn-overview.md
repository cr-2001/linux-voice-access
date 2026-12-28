---
id: decision-51
title: VS-93 architecture doc narrowed to drift fix plus one hand-drawn overview
date: '2026-12-28T23:42:00Z'
status: accepted
---
## Context

VS-93 asked for "one current architecture document" with a generated-diagram
pipeline (AC6/AC7: LSP/pyan3/pydeps generators reproducing every committed
diagram), a module map, an in-doc decision index, and a second document file
(ARCHITECTURE.md or a rewritten DESIGN.md front half). Re-reading the tree at
close time showed the premise mostly stale: `docs/DESIGN.md` is current and
dense (pipeline, router modes, command-map contract, event bus, surfaces,
toolchain), the module map already exists as
`docs/research/vs97-repo-organization.md`, the detection-stack walkthrough as
`docs/research/vs97-architecture-review.md`, and the decision index is a CLI
command (`backlog decision list`). The real defects were two lines of drift
(the process model claimed one process; the AT-SPI walk helper and overlay Qt
helper are supervised child processes, and the e2e harness runs neither the
daemon nor its ears) and the absence of a single overview picture.

## Decision

Owner ruling 2026-12-28: no second document, no module map (duplication of the
vs97 audit), no in-doc decision index (a markdown copy rots; the CLI is the
single source), and no diagram-generation tooling — a generator script
maintained to reproduce four diagrams is standing debt. Shipped instead, on
`docs/DESIGN.md`: corrected process model naming both child processes and the
harness seam, and one hand-drawn mermaid system overview (nine nodes, GitHub
renders natively), validated with mermaid.parse + mermaid.render in headless
Chromium. The first diagram revision was rejected by the owner as confusing
and simplified; no maintenance-notice prose inside the document.

## Consequences

DESIGN.md remains the single architecture doc, plus the research reviews for
depth and `backlog decision list` for history. The overview diagram is
hand-maintained: accepted, because a nine-node spine changes rarely and the
cost of a generator was judged to exceed the cost of touching one block on
the rare redesign. VS-93 closes against this scope.
