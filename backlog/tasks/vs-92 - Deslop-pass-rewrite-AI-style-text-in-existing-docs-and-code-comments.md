---
id: VS-92
title: 'Deslop pass: rewrite AI-style text in existing docs and code comments'
status: To Do
assignee: []
created_date: '2026-12-14T00:57:00Z'
updated_date: '2026-12-15T15:52:00Z'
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
- [ ] #1 docs/WRITING.md carries a named, enumerable slop-tic checklist (the list above at minimum) so violations are decidable line by line
- [ ] #2 Every prose block in docs/*.md (DESIGN.md changelog included) and every comment in src/, tests/, scripts/, vm/, bench/ is judged against that checklist and each violation is rewritten in place; the diff changes wording only - no behavior, no removed facts
- [ ] #3 Facts survive the pass: a reviewer spot-checks ten evidence-bearing passages (dated measurements, breaker lessons, VS-NN references) and each still names the same files, numbers and dates as before
- [ ] #4 The banned-word list from the style guide greps empty over tracked .md and source comments (exceptions only where a word is a literal identifier)
- [ ] #5 Unit suite green (30/30 standalone) - the pass touched only comments and prose
- [ ] #6 Going forward the pass is cheap: WRITING.md states the rule so new docs and comments are written clean at authoring time, and this card is the one-time cleanup
- [ ] #7 7. Test discoverability (owner ruling 2026-12-15): every unit-suite test function or method starts with 'test' - the t_-prefixed functions in the standalone suites are renamed and their call sites updated; all suites stay green standalone and through scripts/run_tests.sh
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
