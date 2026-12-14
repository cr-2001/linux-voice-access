---
id: VS-46
title: >-
  Blocklist rejects tab titles that merely CONTAIN a block word ('...close to
  your users')
status: Done
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-12-08T18:08:00Z'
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
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
OWNER DESIGN RULING 2026-12-01: NOT low-hanging — the precision question (where may a block word appear before a name counts as destructive?) is genuinely hard and must NOT be solved by simply loosening the match, because the blocklist is currently the ONLY gate between click and destructive activation. The accepted end-state is THREE-TIER: (1) safe names fire directly; (2) destructive-detected names REQUIRE an explicit confirmation shown on screen (owner: 'a confirmation dialogue that pops up whenever a destructive command is detected'); (3) never-permitted names (format/shutdown/empty-trash class) stay hard-refused even then. Under confirmation the false-positive cost drops from refusal to one extra confirm, which is what makes VS-46 solvable — the word-boundary refinement lands WITH the confirmation lane, not before it. Sequencing: confirmation UI rides the answer surface (VS-57) + spoken-number disambiguation (VS-58); the destructive COMMAND catalog (VS-3.21 'close tab'/'quit', currently deferred 'destructive until stability') is the same subsystem and should be designed once, with blocklist hard-refusal kept as the interim regime. Confirmation gesture must survive STT mistrust (see the 2026-11-30 'enter' mishear incident): prefer keyboard/number-confirm + auto-expire over any voice word that alone fires.

SHIPPED 2026-12-08 per owner split ruling. (1) Role-qualified/target-is-a-tab case: the element-NAME guard in activate() now exempts the page-tab role — 'Deploy app servers close to your users * Fly' switches by voice again; the exemption keys on the RESOLVED NODE ROLE, not the phrasing, so the original repro (bare 'click Users' resolving to the tab) is fixed too, while a real 'Close Tab' push button stays refused (its role is push button). Action-name guard stays in force for every role: a tab whose only action is destructive still raises DestructiveActionError. (2) Generic click <name> destructive-name refusals stay exactly as they are until the VS-68 confirmation lane replaces refusal with arm/confirm — ruling recorded on VS-68. Implementation: src/voicectl/atspi.py activate() (role check + comments), 4 new checks in tests/test_atspi.py t_blocklist (tab fires; Close+Press picks Press; only-Close tab refused; menu item still refused); test_executors/test_debugwire/test_atspi_host green. README blocklist paragraph updated.

SCOPE FIX 2026-12-08 (owner correction — first cut wrongly keyed the skip on the resolved role for ALL phrasings): the NAME-guard skip now requires the TAB ROLE WORD IN THE PHRASE. 'click tab <name>' on a page tab consults no name blocklist; bare 'click <name>' resolving to a block-word-titled tab stays refused (this keeps the original 'click Users' repro refusing by design — its half of the ruling is VS-68). Plumbing: executors passes tab_qualified=atspi.names_tab_role(arg); AtspiHub.activate(node, verb, tab_qualified) skips only when flag AND role==page tab; flag crosses the atspi_host JSON boundary (op activate now carries tab_qualified, default false). Tests: test_atspi t_blocklist now pins qualified-fires/bare-refused/action-guard/menu-refused/flag-follows-phrase; test_executors t_tab_qualified_flag pins the executor-side phrase->flag mapping; all fakes take the kwarg. Docs re-worded to the phrase rule (README, DESIGN changelog).
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T01:58:00Z

---

Owner ruling 2026-11-28: cannot rule a/b/c yet — research and brainstorming first. Required memo before any ruling: map the destructive-guard false-positive/false-negative surface across Qt/GTK/Gecko/Electron (action labels vs element names vs roles; real miss today: tab title 'Deploy app servers close to your users' matched 'close'), evaluate what each of a/b/c would have missed or wrongly allowed, present options + recommendation; owner rules after the memo. Do NOT implement a/b/c before it.

---
<!-- COMMENTS:END -->
