---
id: VS-90
title: 'License: choose GPL-3.0 vs AGPL-3.0 and apply it tree-wide'
status: To Do
assignee: []
created_date: '2026-12-14T00:56:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
priority: medium
type: enhancement
ordinal: 313000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want one chosen copyleft license applied across the tree, so publishing (VS-28) happens on terms I actually endorse: GPL-3.0-or-later or AGPL-3.0-or-later, decided on recorded reasons, not by default. Context that must enter the decision: dictation/donor sources are AGPL (vocalinux, voxd, Dictee, neru) - if any of their code was ever copied rather than only read, AGPL becomes a legal requirement, and that audit must be part of the decision; AGPL adds a network-service clause for a daemon that runs purely locally; KDE itself is mostly GPL/LGPL.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A backlog decision records the choice with: the donor-code audit result (did any AGPL donor file ever contribute copied lines - check git log + docs/research notes), the network-use clause reasoning for a local-only daemon, and compatibility with the libraries voicectl links (KF6 LGPL-3, Python stdlib)
- [ ] #2 LICENSE file added at repo root matching the decision verbatim
- [ ] #3 Every first-party source file in src/, tests/, scripts/, bench/ and vm/ carries an SPDX header line matching the decision; grammar/commands.toml and docs/ carry the notice where the format allows
- [ ] #4 README badge + one sentence on the chosen license (README card consumes it)
- [ ] #5 grep -L for the SPDX identifier over tracked python files returns empty
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
