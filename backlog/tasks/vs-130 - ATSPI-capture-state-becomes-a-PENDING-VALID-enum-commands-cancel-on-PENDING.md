---
id: VS-130
title: ATSPI capture state becomes a PENDING/VALID enum; commands cancel on PENDING
status: Done
assignee: []
created_date: '2026-12-26T01:47:00Z'
updated_date: '2026-12-26T03:01:00Z'
labels: []
milestone: m-15
dependencies: []
priority: high
ordinal: 357000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want an ATSPI-dependent command to refuse rather than act on a stale screen, so that clicks never come from a tree that predates the latest UI change. Owner ruling 2026-12-26: the state producer's contract is a two-valued enum (PENDING: an observed change has no published walk yet; VALID(snapshot): a walk completed after the newest observed change). The version counter (_changes_seen), the read-time need reservation, covers_all arithmetic and the Condition-based _await_snapshot waiter are DELETED - freshness is stream order, not watermark arithmetic. Reads are pure consumption: no read events onto the producer's streams. An ATSPI-dependent command issued while PENDING is CANCELLED outright (no wait/queue in v1; the wait-with-timeout form stays parked per owner). Window-switch staleness is impossible by construction: focus moves always emit object:state-changed:focused, so the wrong-window case can never hide under VALID. Age-out revalidation rejected: the four subscribed signal families are the revalidation. Demand for which tree to walk rides the bus decision stream the hub already sees; it is consumption, not a read event. Walk scheduling detail: a change arriving mid-walk still triggers the existing single trailing walk; that bookkeeping is reducer internals, not a third contract state.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Unit: PENDING is set by each of the four signal families; VALID(snapshot) only after a walk completes with no unhandled change; two back-to-back changes cause exactly one trailing walk.
- [x] #2 Unit: an ATSPI-dependent executor leg issued while PENDING cancels the command and names the refusal; the same leg while VALID runs against the published snapshot with no walk triggered by the read.
- [x] #3 Unit: no surviving symbol of the watermark design: _changes_seen, covers_all, snapshot need-reservation and _await_snapshot are gone from src and tests.
- [ ] #4 Journal: the atspi_trace freshness vocabulary updates to the enum (walked/stale rows no longer possible); a8, b11, b13, b19 scenario journal assertions move to the new rows and those scenarios pass on both stacks.
- [ ] #5 Full serial both-stack drill green modulo the three known reds (a9 wayland, b15 both).
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1) atspi.py: AtspiState enum + capture_state BehaviorSubject on the lane reducer (scan over merge(change edges, walk results)); demand consumes the decision stream for app/title/rect mode. 2) Delete watermark kit + _await_snapshot + note_change reason payload + _HELPER_ATTEMPTS contraption (study leftovers ride along). 3) executors.py: the three hub.snapshot call sites become enum reads; ATSPI legs cancel on PENDING via the existing cancel path. 4) Update tests; ruff; pyright ratchet. 5) a8 b11 b13 b19 both stacks, then full drill.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Origin: RxPY refactor studies (agent://AtspiRxStudy) found the _changes_seen multi-writer lost-increment race; owner ruling replaced the proposed single-writer-counter fix (R3) with the counterless enum contract (R3'). Study refs: keep-sync boundary (asyncio signals thread, settle loops) documented in the study report.

Owner ruling 2026-12-26: scripted e2e scenario runs and the both-stack drill are WAIVED for this card — acceptance of the runtime behavior is the owner piloting it live on the Fedora desktop (real ATSPI commands against real PENDING windows). Automated gates stand: unit suite, ruff, pyright ratchet, zero-hit grep for the deleted watermark symbols. Scenario assertion files are updated in-tree so the scripted suite stays consistent for whoever runs it next.

AC4/AC5 WAIVED by owner ruling 2026-12-26: scripted scenarios and the drill are replaced for this card by the owner's live desktop pilot ('snappy and working'); scenario files verified to contain no assertions on the deleted vocabulary (grep zero hits), so nothing stale remains behind the waiver. If the plain cancel proves twitchy in real use, the parked wait-until-VALID-with-timeout form is the pre-approved dial.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Capture freshness is now a two-valued stream contract: AtspiPending/AtspiValid folded on the hub lane by a stateless scan over change and walk-published edges; reads are pure .value consumption; ATSPI commands arriving during PENDING cancel with a spoken refusal. Deleted: the version counter and its lost-increment race, covers_all arithmetic, the Condition-based waiter, the stale vocabulary, and the with_rect knob (bench: rects cost 1.03-1.05x on konsole and a 300-link page, so every walk carries them). The mid-walk trailing fold stays reducer-internal. Verification: unit 742 green, ruff, pyright ratchet, zero-hit grep on all deleted symbols, no new locks in the diff (net: threading.Condition removed); runtime behavior accepted via the owner's desktop pilot under the waived-e2e ruling.
<!-- SECTION:FINAL_SUMMARY:END -->
