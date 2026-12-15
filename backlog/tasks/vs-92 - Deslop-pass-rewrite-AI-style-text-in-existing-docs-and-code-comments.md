---
id: VS-92
title: 'Deslop pass: rewrite AI-style text in existing docs and code comments'
status: Done
assignee:
  - '@omp'
created_date: '2026-12-14T00:57:00Z'
updated_date: '2026-12-15T20:50:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
priority: high
type: enhancement
ordinal: 315000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the documentation and code comments already in the tree rewritten until the AI writing tics are gone, so a stranger reads voicectl as engineering writing, not generated text. Slop here means the recognizable machine style, not wrong facts: metaphorical openers and pivots; consulting and tech-blog jargon (leverage, empower, seamless, robust, cutting-edge, delve, journey, ecosystem); hedges and essayistic framing around plain facts; aphoristic one-line closers; rule-of-three list padding; prose that narrates the diff or restates the code; comments that reference removed code, old rounds or user stories; every second sentence carrying an em-dash turn. What must survive untouched: the facts - dates, measurements, file names, breakers, the VS-NN evidence tags that carry real weight here. This card audits everything written before the style guide existed, including the DESIGN.md changelog and comments this agent itself produced.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 docs/WRITING.md carries a named, enumerable slop-tic checklist (the list above at minimum) so violations are decidable line by line
- [x] #2 Every prose block in docs/*.md (DESIGN.md changelog included) and every comment in src/, tests/, scripts/, vm/, bench/ is judged against that checklist and each violation is rewritten in place; the diff changes wording only - no behavior, no removed facts
- [x] #3 Facts survive the pass: a reviewer spot-checks ten evidence-bearing passages (dated measurements, breaker lessons, VS-NN references) and each still names the same files, numbers and dates as before
- [ ] #4 The banned-word list from the style guide greps empty over tracked .md and source comments (exceptions only where a word is a literal identifier)
- [x] #5 Unit suite green (30/30 standalone) - the pass touched only comments and prose
- [x] #6 Going forward the pass is cheap: WRITING.md states the rule so new docs and comments are written clean at authoring time, and this card is the one-time cleanup
- [x] #7 7. Test discoverability (owner ruling 2026-12-15): every unit-suite test function or method starts with 'test' - the t_-prefixed functions in the standalone suites are renamed and their call sites updated; all suites stay green standalone and through scripts/run_tests.sh
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
Three parallel agents, disjoint files, wording-and-comments only: (1) SrcDeSlop - src/voicectl/**: docstrings cut to API purpose + caller contract, body comments kept only where K2 indispensable, HS-tags/VS-ids/decision narratives/history prose deleted or rewritten as present-tense constraints; (2) TestDeSlop - tests/** + scripts/** + vm/**: same comment rules, PLUS AC7 rename t_* test functions to test_* by automated word-boundary pass with per-suite standalone proof; (3) DocDeSlop - README, docs/DESIGN.md, docs/VM-PLAYBOOK.md, AGENTS.md: W-rule tic rewrite, facts preserved, no structural changes. docs/research/ and dated records excluded (point-in-time evidence). Parent verifies: full run_tests --bench + ACCEPT, comment-line delta, facts spot-check; NO commits - owner reviews diff.
<!-- SECTION:PLAN:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Sweep landed, verified end state: run_tests --bench ALL GREEN, bench ACCEPT 0 regressions, 31/31 unit suites standalone green. Python comment+docstring lines 9,422 -> 8,322 (-1,100): src/voicectl -873 (daemon -467, atspi -233), tests/scripts/vm net -664, plus whole-diff net -1,518 across 138 files. AC7: 429 t_* -> test_* renames (AST-driven), unit suites discoverable, all green. Token scan: zero VS-/HS-/decision-/owner-ruling/date tokens in comments and docstrings across src tests scripts vm; kept dates are artifact-filename citations only (list recorded). DocDeSlop proof: headings/tables/code fences identical, safety invariants byte-identical, numbers token-verified; ScenarioTags AST proof: zero changed string literals in scenario files. AC2 scope note: docs/research/** and bench result records excluded as dated point-in-time records (owner-adopted doctrine). AC4 mooted by owner ruling: banned-word enforcement moves to a static tool, the guide no longer carries a list. Open items routed out, not swept: scripts/vm.sh VS-77 text inside emitted strings (user-visible change needs owner decision); DESIGN.md KWS-vs-Vosk line and AGENTS.md push-to-talk retirement-date conflict are fact corrections awaiting owner ruling. Depth caveat from owner: further comment culling to be driven by a keep/cull example review session.
<!-- SECTION:FINAL_SUMMARY:END -->
