---
id: VS-94
title: 'README: GitHub front page with working quick start and real visuals'
status: To Do
assignee: []
created_date: '2026-12-14T00:57:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
  - VS-90
  - VS-91
priority: medium
type: enhancement
ordinal: 317000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a README that works as the GitHub front page, so a visitor understands in two minutes what voicectl is (fully local voice control for KDE Plasma - no cloud, no LLM in the execution path), sees it works, and can start it. Visuals come from the VM harness (per-console screendumps, panel/toast grabs) - no stock art, no mockups. This card is the last docs card: it links the manual, states the chosen license, and follows the style guide; VS-28 (publish) starts when this is done.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 README.md at repo root: what it is + what it is not (privacy invariants, no-LLM rule, both-stack status), hardware/software requirements, install (models script + uinput rule script by name), a quick start that lands on the first working command, a feature table linking into docs/manual/, license section, and a status/pilot-real note - written to docs/WRITING.md, kept under 300 lines with details pushed to the manual
- [ ] #2 Visual assets are real captures from the test guests (panel confirm, toast, tray states; one short demo clip if feasible), committed under docs/assets/ and rendering in GitHub's markdown preview
- [ ] #3 The quick start was executed verbatim on a fresh Fedora KDE environment (guest or clean VM) and worked; every command in it exists in the tree
- [ ] #4 All internal links resolve (manual pages, license, design docs) and the banned-word grep from the style pass stays empty
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
