---
id: VS-126
title: Voice discovery of open windows ('show window numbers')
status: To Do
assignee: []
created_date: '2026-12-23T18:48:00Z'
updated_date: '2026-12-24T01:02:00Z'
labels: []
dependencies: []
priority: low
ordinal: 353000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a spoken command that puts numbers on every open window, so that I can switch to windows whose names I do not know without touching the keyboard. Split out of VS-23 (2026-12-23): focus <name> ships without it. Pilot finding from the owner: 'show overview' already covers hands-on-keyboard discovery well enough for now - dictation types into the overview search, arrow keys and enter select a window. Revisit if that proves not enough; decisions owed then: corner chips with short captions vs a numbered list card (covered windows' corner chips show a meaningless bare number), naming ('show windows' vs 'show window numbers'), 10-candidate ceiling, never-guess rule.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
