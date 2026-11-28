---
id: VS-12
title: Mine voxtype for dictation implementation details and optimizations
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-28T01:54:00Z'
labels:
  - from-HS-160
milestone: m-6
dependencies: []
priority: low
ordinal: 220000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a low-priority review of peteonrails/voxtype (MIT, local-first Linux dictation, 9 engines incl. Parakeet-on-AMD-GPU via MIGraphX) so that where their dictation implementation beats ours (engine packaging, spoken punctuation/ITN, replacement tables, OSD, meeting recording, .rpm packaging) we harvest the design ideas into voicectl rather than reinventing them. Confirmed 2026-11-25: voxtype has NO voice-command lane (Compositor Keybindings = how you launch voxtype, not commands it issues) - our command half stays ours.

---
Migrated from probe HS-160 2026-11-25 (plan HS-176). Original created 2026-11-25T00:20:00Z, last updated None.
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
created: 2026-11-28T00:11:00Z

---

Research delivered: docs/VOXTYPE-MINING.md (12 areas, both-side citations, privacy/license screen, top-5 harvest list) + decision-11 (accepted, full content). DoD: no code touched (unit tests untouched, green in VS-31 run); no numeric perf claims so no bench artifact owed; decision recorded; DESIGN changelog updated (dc5fdca + changelog entry). Follow-up work candidates await owner story approval per owner ruling - intentionally no cards created.

---

created: 2026-11-28T01:54:00Z

---

Owner verdicts on the harvest (2026-11-28): #1 merged into VS-19; #2 -> VS-54 (configurable general replacements table, generalize the console special case); #3 -> VS-53 scaled to one debug event; #4 -> VS-55 research (auto-pause UX REJECTED by owner, brainstorm only); #5 DROPPED ('Plasma already has a mic indicator - it shows up in our normal usage'); #6 -> VS-52.

---
<!-- COMMENTS:END -->
