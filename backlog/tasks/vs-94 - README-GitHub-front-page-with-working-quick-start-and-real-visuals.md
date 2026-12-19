---
id: VS-94
title: 'README: GitHub front page with working quick start and real visuals'
status: In Progress
assignee:
  - '@agent'
created_date: '2026-12-14T00:57:00Z'
updated_date: '2026-12-19T18:08:00Z'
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

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Started 2026-12-19: this commit delivers the clone-to-running path — new README 'Install (Fedora KDE, from a clone)' section (dnf package line, setup_env BEFORE fetch_models (the old order broke the resolver on a venv-less clone), one-time uinput sudo, live shortcut registration, ./run, config overlay pointer) + requirements.txt moved scripts/ -> repo root (setup_env.sh + pyproject + engines.py refs follow) + stale bench/requirements comment fixed. Remaining ACs: #2 real guest visuals under docs/assets/, #1 links into docs/manual/ (needs VS-91), #3 verbatim fresh-environment run.

Second pass: Install section made distro-general (OS-role list + dnf/apt/pacman command blocks for Fedora/Debian+Ubuntu/Arch, python3.14 floor note with LINUX_VOICE_ACCESS_PY escape), new 'Platform support' matrix (tested Plasma vs elsewhere: core loop DE-agnostic; AT-SPI activation untested; trigger binds to 'daemon toggle' anywhere; KWin-only rows), model-download scope documented (~5 GB full research corpus vs ~700 MB production default; trim card VS-115 created under m-11), README 'host' container-era wording removed, fetch_models header size corrected 3.5->5 GB.
<!-- SECTION:NOTES:END -->
