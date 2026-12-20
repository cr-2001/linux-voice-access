---
id: VS-121
title: Command reference generated from the command map
status: Done
assignee:
  - '@agent'
created_date: '2026-12-20T00:27:00Z'
updated_date: '2026-12-20T10:18:00Z'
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
- [x] #1 A script under scripts/ generates a reference page from grammar/commands.toml: every command with its phrases (say + also), per-app overrides, verb args, and confirm flag
- [x] #2 Regeneration is deterministic: two runs over an unchanged map produce byte-identical output
- [x] #3 The unit suite fails when the committed page no longer matches the map, so drift cannot ship
- [x] #4 README "Documentation" links the generated page, and every example phrase in the README category table exists in the map
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. scripts/generate_command_reference.py: stdlib-only generator; reads grammar/commands.toml with tomllib, renders a plain-language markdown reference grouped into fixed sections derived from the row's action (never from the phrase), every effect sentence derived from action+target with a closed-vocabulary fallback; deterministic bytes, no timestamps.
2. docs/manual/commands.md: the committed generated page (new docs/manual/ home per the card note).
3. tests/test_command_reference.py: committed page == fresh regeneration (drift cannot ship); every map phrase rendered; every example phrase in the README category table exists in the map (verb rows match as prefix).
4. README.md: Documentation bullet and Commands sentence link the page instead of saying in progress; README stays under 300 lines. Grammar map and SHA256SUMS untouched.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Clarification for the worker: `grammar/commands.toml` is not a document and was not added by this card — it is the shipped runtime data file the daemon loads at every start and refuses to boot over unless its bytes match `grammar/SHA256SUMS`. This card adds only the generated human-facing reference page (suggested home: docs/manual/ once it exists); the command count stays one, the map, everywhere else is generated or linked from it.

Owner ruling 2026-12-20: card stays and is worth doing — the command map is readable but a generated markdown table is the nicer browse surface. Build it when docs attention is next available.

Implemented 2026-12-20. scripts/generate_command_reference.py (stdlib-only, runs on python3.11+): reads grammar/commands.toml with tomllib, groups sections by the action field only (keys split from media keys by the XF86 target prefix), renders every effect sentence from action+target through closed vocabularies with generic fallbacks, deterministic bytes. Page committed at docs/manual/commands.md (85 commands, 114 phrases; sha256 stable across three runs). tests/test_command_reference.py pins page==fresh-render byte-for-byte, every say/also phrase present, and every README category-table example resolves to a map phrase or an args-verb prefix; mutation-checked both directions (a hypothetical map entry flips the render, a synced map does not). README Documentation bullet and Commands sentence now link the page; README still 298 lines. grammar/ and SHA256SUMS untouched. run_tests.sh ALL GREEN (ruff, typecheck ratchet no-growth, 566 passed 15 skipped). Readability rulings applied: terms defined in-page ('the window you are using', the yes/no panel, extra-word commands), banned jargon list enforced (daemon, keysym, AT-SPI, D-Bus, KWin, Plasma, Wayland/X11) with zero page hits. Owner review pending: page wording and the args-flag rendering choice (click/focus say what to add in their effect text; no separate column).

Owner review rulings 2026-12-20 applied to the generator: page frame cut to title + one sentence (owner wording verbatim; no header paragraph, no regeneration instructions, no counts, no How-to-read section). Table is two columns: Say | What happens — the also-phrases merge into the Say cell as a comma-separated backtick list, primary phrase first (owner: the also-say column was almost always empty). Committed page regenerated (sha256 3ffaf4b6..., byte-stable across runs); frame matches the owner's hand edit exactly, only table rows changed. Gates green: ruff, typecheck ratchet, 566 unit tests passed / 15 skipped (one transient non-reproducing failure in the first rerun, not in the new files; two following full runs green).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Generated command reference shipped. scripts/generate_command_reference.py renders docs/manual/commands.md (85 commands, 114 phrases, 8 plain-language sections) entirely from grammar/commands.toml data; layout rulings (single-sentence frame, two-column tables with all phrases in the Say cell) are the owner's 2026-12-20 review. tests/test_command_reference.py pins the committed page to a fresh regeneration byte-for-byte, checks every phrase renders, and checks every README category-table example against the map; drift-proofing mutation-checked both directions. README links the page at 298 lines. Verification: scripts/run_tests.sh ALL GREEN (ruff, basedpyright ratchet no growth, 566 passed / 15 skipped); generator output byte-stable across runs (sha256 3ffaf4b6...). DoD #2 not checked: no perf or accuracy claims on this card, so no bench artifact applies. Decision-40 records the generation and layout rulings.
<!-- SECTION:FINAL_SUMMARY:END -->
