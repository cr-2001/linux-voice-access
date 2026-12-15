---
id: VS-107
title: 'Naming pass: descriptive full-word names replace short and vague identifiers'
status: To Do
assignee: []
created_date: '2026-12-15T16:02:00Z'
updated_date: '2026-12-15T16:33:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 330000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want every variable and function to carry a descriptive full-word name, so reading the code needs no context guessing. Owner ruling 2026-12-15: this code is written and read by machines; character count costs nothing, so one- and two-character names and clipped names have no justification; multi-word names are expected. docs/WRITING.md rules N1-N3 state the standard; WRITING.md N6 requires renames to land as a code pass with suite verification, never inside VS-92's wording-only diff. VS-103 already caught one class (cfg/g/sid trace fields stay in debug dicts, out of scope).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 1. grep of src/ finds no local variable, parameter, or attribute name of 1-2 characters except the WRITING.md N2 exceptions (math symbols in a pure formula; loop index in a loop body under 5 lines); each surviving exception is listed with its file:line and the exception it uses
- [ ] #2 2. Renames use the language server (or a verified mechanical pass) so every call site and test reference moves with the definition; no rename is done by unreviewed text substitution
- [ ] #3 3. Type-tag suffix names (WRITING.md N3) are renamed or explicitly waived with a one-line reason
- [ ] #4 4. full scripts/run_tests.sh --bench ALL GREEN with bench gate ACCEPT 0 regressions after the renames; tests/ files touched only where they reference a renamed symbol
- [ ] #5 5. Report the count of renames per module and the 10 largest diffs, so a reviewer can spot-check that no behavior rode along with a rename
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
