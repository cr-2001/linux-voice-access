---
id: VS-121
title: Command reference generated from the command map
status: To Do
assignee: []
created_date: '2026-12-20T00:27:00Z'
updated_date: '2026-12-20T07:03:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 347000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user, I want every spoken command browsable with its aliases, per-app targets, verb arguments, and confirmation flags, so I can learn what is sayable without reading raw TOML. The README now shows categories with examples and points to grammar/commands.toml for the full list; a generated reference presents that list as documentation while keeping the map the single source of truth. Hand-copied lists are the failure mode this card exists to prevent.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A script under scripts/ generates a reference page from grammar/commands.toml: every command with its phrases (say + also), per-app overrides, verb args, and confirm flag
- [ ] #2 Regeneration is deterministic: two runs over an unchanged map produce byte-identical output
- [ ] #3 The unit suite fails when the committed page no longer matches the map, so drift cannot ship
- [ ] #4 README "Documentation" links the generated page, and every example phrase in the README category table exists in the map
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
Clarification for the worker: `grammar/commands.toml` is not a document and was not added by this card — it is the shipped runtime data file the daemon loads at every start and refuses to boot over unless its bytes match `grammar/SHA256SUMS`. This card adds only the generated human-facing reference page (suggested home: docs/manual/ once it exists); the command count stays one, the map, everywhere else is generated or linked from it.

Owner ruling 2026-12-20: card stays and is worth doing — the command map is readable but a generated markdown table is the nicer browse surface. Build it when docs attention is next available.
<!-- SECTION:NOTES:END -->
