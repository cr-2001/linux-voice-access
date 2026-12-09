---
id: VS-8.1
title: 'Browser hints lane: drive qutebrowser/Vimium :hint by voice'
status: Blocked
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-09T03:37:00Z'
labels:
  - stt
  - from-HS-154.1
milestone: m-5
dependencies: []
parent_task_id: VS-8
priority: medium
ordinal: 202000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want spoken selection of in-browser hint labels, so web clicking works with zero overlay engineering. The browser owns rendering and activation (qutebrowser :hint, or the Hinting Commands mode - the DESIGN.md Later item): voicectl sends the hotkey to enter hint mode, then types the label keystrokes on a match. The open question is label readability: voicectl cannot SEE the overlay (no screen reading in v0) - so v1 of this card is keyboard-only use (the admin reads labels, speaks nothing) OR OCR of the hint region as a probe (spike, do not commit). Reliability of spoken short tokens (B-two) depends on HS-76.7 + the alias lane.

---
Migrated from probe HS-154.1 2026-11-25 (plan HS-176). Original created 2026-11-23T22:25:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
PARKED by owner 2026-11-28, may return. decision-10 evidence: Firefox/VSCodium expose full named DOM trees over AT-SPI (99% named, jump/click actions), so VS-24 click <name> covers browser voice-clicking directly - Vimium/qutebrowser :hint redundant for voice. Residual value only if: browser a11y disabled (force_disabled=1), non-voice keyboard hint UX, or AT-SPI-less browser. Re-evaluate when VS-24 lands.

Closed superseded, owner ruling 2026-12-09: the VS-8 hint overlay works in Firefox directly (owner: 'works perfectly well inside Firefox') - chips come from the AT-SPI tree with zero browser cooperation, so driving qutebrowser/Vimium :hint adds nothing for voice. Its two blockers (label readability without screen reading, spoken short-token reliability) will not be solved; the card's own residual-value conditions (force_disabled=1, keyboard-only UX, AT-SPI-less browser) are out of scope for the voice plane. Archive records the cancellation.
<!-- SECTION:NOTES:END -->
