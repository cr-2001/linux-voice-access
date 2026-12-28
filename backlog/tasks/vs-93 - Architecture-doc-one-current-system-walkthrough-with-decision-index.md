---
id: VS-93
title: 'Architecture doc: one current system walkthrough with decision index'
status: Done
assignee: []
created_date: '2026-12-14T00:57:00Z'
updated_date: '2026-12-28T23:43:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
priority: medium
type: enhancement
ordinal: 316000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a developer evaluating or extending voicectl, I want one current architecture document, so I can see the whole system - capture, VAD, ASR, router, executors, tray, KWin wires - and the decisions that shaped it without reading the source first. docs/DESIGN.md is normative but grew as a spec plus an append-only changelog; it drifted from the shipped build (engine tiers, identity wire, harness, per-stack gates) and is not a walkthrough.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 An ARCHITECTURE.md (or a rewritten front half of DESIGN.md, one or the other, decided on the card) maps every module in src/voicectl/ to its role and data flow, with one diagram per major flow: command utterance, dictation, identity/geometry wire, harness injection. Owner ruling 2026-12-14: diagrams are chart-as-code in any text diagram DSL - mermaid is not mandated; mermaid, Graphviz DOT, PlantUML, D2 and Structurizr are all in scope, chosen by GitHub renderability and by what the chosen generator emits natively
- [ ] #2 A decision index lists decision-1..current with one line each and a link, replacing the need to read changelog prose
- [ ] #3 A per-stack support table (kwin_wayland primary, kwin_x11 secondary) states which lanes differ and where the stack gate lives, matching decision-13 and decision-28
- [ ] #4 Stale statements are corrected against the tree: the doc matches the shipped grammar counts and the actual engine/config behavior; a reviewer can verify each claim by opening the named file
- [ ] #5 Written to docs/WRITING.md
- [ ] #6 Every diagram is generated from the source tree by a recorded command: the tool (or scripts/ generator) plus its invocation is named in the document, and re-running it reproduces the committed diagram; the committed form renders on GitHub without extra hosting (inline mermaid or DOT, or a generated SVG in the repo)
- [ ] #7 Tool selection is recorded on this card as options-considered evidence: pyan3, pydeps, import-linter/grimp, bryanwhiting/pymermaid and the LSP-based script option each get an adopt-or-reject line with the reason, before any diagram ships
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
OWNER DIRECTION 2026-12-14: the mermaid diagrams must be GENERATED from the code, not hand-drawn, and the repo's LSP (pylsp is configured for this codebase) is a sanctioned input - references/calls from the language server, not grep guesses. Research existing Python tools before building anything: PyPI live-checked 2026-12-14 - pyan3 2.9.0 (approximate call graphs, active Oct 2026), pydeps 3.0.9 (module dependency graphs via graphviz, active Oct 2026), import-linter 2.17 (architecture contracts over the grimp import graph, active Nov 2026). The PyPI name 'pymermaid' is an unrelated image renderer; the AST-based Python-to-mermaid sequence generator people cite is the GitHub project bryanwhiting/pymermaid - unvetted, check it. Fallback if none fits: a small scripts/ generator combining grimp or pyan3 graph output with LSP call/reference queries, emitting mermaid; its exact command goes into the doc so the diagrams are reproducible.

OWNER DIRECTION 2026-12-14 (format): mermaid is not required - any text-based diagram DSL counts (Graphviz DOT, PlantUML, D2, Structurizr...). Selection bar: GitHub renders the committed form without plugins or hosted renderers, and the generator emits that format natively rather than through a converter hop.

SCOPE NARROWED BY OWNER (decision-51, 2026-12-28): AC1 module map + generated diagrams, AC2 in-doc decision index, AC6 diagram generator, AC7 tool ledger all dropped — premise stale (DESIGN.md current; module map lives in docs/research/vs97-repo-organization.md; stack detail scattered but present in DESIGN.md sections; decision index = backlog decision list CLI). Shipped instead on main commit 29759ec: corrected process model (atspi_host + overlay_qt child processes, KWin script producer, harness seam at make_deliver) + one hand-drawn nine-node mermaid system overview, render-verified in headless Chromium. AC3 per-stack table left open by owner choice; the facts exist per-section in DESIGN.md.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Delivered at the narrowed scope (decision-51): docs/DESIGN.md process-model drift fixed (two supervised child processes + harness seam named with spawn commands) and a simple mermaid overview added; no new file, no tooling, no map/index copies. Verification: diagram parse+render clean (mermaid.parse/render, 21 KB SVG); doc claims spot-checked against atspi.py helper_argv, overlay_helper.py DEFAULT_SCRIPT, kwinscript.py loader. Follow-ups not taken, on record: per-stack table (AC3) remains available if wanted.
<!-- SECTION:FINAL_SUMMARY:END -->
