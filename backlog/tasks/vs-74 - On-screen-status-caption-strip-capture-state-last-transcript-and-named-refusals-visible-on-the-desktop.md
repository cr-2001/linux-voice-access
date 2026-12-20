---
id: VS-74
title: >-
  On-screen status/caption strip: capture state, last transcript, and named
  refusals visible on the desktop
status: In Progress
assignee: []
created_date: '2026-12-10T19:39:00Z'
updated_date: '2026-12-20T06:54:00Z'
labels: []
milestone: m-2
dependencies: []
priority: high
type: feature
ordinal: 298000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a persistent on-screen strip showing that the mic is live and what the engine just heard, so that I can verify capture state and misheard utterances at a glance without opening the app to see what landed there. Windows Voice Access parity gap (owner request 2026-12-10): Voice Access shows a top bar with listening/sleep state and dictation caption previews; voicectl today signals state only via the tray icon, spd-say, and notifications — no transcript is ever displayed, so a mishear stays invisible until it pastes. Today the paste-gate refusal reasons surface only as stderr lines (VS-7). Mechanisms that exist: the decision-21 layer-shell PySide6 chip-overlay helper (display-only, both-flag behavior measured on Wayland), and decision-11 harvested voxtype's `status --follow` JSON line for external panels as adopted-for-consideration (never implemented). Live streaming previews stay deferred with B4 (parakeet-unified-en is a non-streaming export) — this card covers the post-utterance caption shape that works without streaming. OWNER STEERING NOTE (2026-12-10): before building, look at making this a real DE integration — e.g. a Plasma Shell (plasmasmart/plasmoid) tray or panel item talking to the daemon over D-Bus — rather than only a standalone layer-shell strip; the card must answer which is the primary implementation on both stacks. Privacy: on-screen transcripts are never persisted (display stays in memory), but they become screenshot- and shoulder-surfing-visible; that exposure change is the owner's to accept explicitly, not assumed.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 The strip shows live capture state matching the tray indicator, updating within one second of any toggle, on kwin_wayland and kwin_x11 (or per-stack implementations behind a stack gate named in the recorded decision)
- [ ] #2 After each finished utterance the strip shows its transcript caption for a configurable duration, held only in process memory; after expiry nothing remains on disk
- [ ] #3 With paste_gate=block, a refused paste surfaces its named refusal reason on the strip
- [ ] #4 A recorded decision compares DE-integrated placement (Plasma plasmoid/tray/panel item over the daemon D-Bus surface) against a standalone layer-shell strip — D-Bus access, both-stack viability, install footprint, maintenance — and the owner picks the primary; the chip overlays reuse-or-not is settled in the same record
- [ ] #5 A recorded owner ruling explicitly accepts transcript visibility in screenshots and shoulder-surfing before the caption lane is enabled by default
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
Priority raised to High (owner ruling 2026-12-20): the README screenshot work is blocked because command-lane actions leave no on-screen trace — a screenshot cannot show state, transcript, or a refusal that was never drawn. The strip is what makes the visuals capturable. Autoplay-GIF hero was considered and rejected (GitHub size/length limits, and mute removes the narration the strip would otherwise provide).
<!-- SECTION:NOTES:END -->
