---
id: VS-46
title: >-
  Blocklist rejects tab titles that merely CONTAIN a block word ('...close to
  your users')
status: To Do
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-11-28T01:58:00Z'
labels:
  - needs-research
milestone: m-5
dependencies: []
priority: medium
ordinal: 256000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Symptom (debug-captures/session-20261127T182722)
'click Users' -> REFUSED blocklist word 'close' on page tab 'Deploy app servers close to your users * Fly'. The speaker tried to switch tabs; a marketing slogan in the page TITLE triggered the destructive-action guard. Tab switching is never destructive; title substring matching turns innocuous pages into unclickable ones.

## Decision needed (record before coding)
The guard exists for doAction labels like 'Close Tab'/'Delete'. Options: (a) match the blocklist against the ACTION name, not the element name - action labels are toolkit vocabulary, far fewer false hits; (b) keep element-name matching but require a block word at a name boundary AND a chrome role (page tab/menu item), never web document links; (c) both. Owner rules on scope; whichever lands, page CONTENT names (links) must not be refused for words inside prose.

## Acceptance
'click Users' above fires the tab switch; a real 'Close Tab' stays refused; tests cover title-substring cases (close to your users, delete from search results) vs genuine chrome actions.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T01:58:00Z

---

Owner ruling 2026-11-28: cannot rule a/b/c yet — research and brainstorming first. Required memo before any ruling: map the destructive-guard false-positive/false-negative surface across Qt/GTK/Gecko/Electron (action labels vs element names vs roles; real miss today: tab title 'Deploy app servers close to your users' matched 'close'), evaluate what each of a/b/c would have missed or wrongly allowed, present options + recommendation; owner rules after the memo. Do NOT implement a/b/c before it.

---
<!-- COMMENTS:END -->
