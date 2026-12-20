---
id: VS-118
title: 'Demo video: a one-to-two-minute edited feature tour in the README'
status: To Do
assignee: []
created_date: '2026-12-20T00:26:00Z'
updated_date: '2026-12-20T06:54:00Z'
labels:
  - showcase
milestone: m-11
dependencies: []
priority: high
ordinal: 344000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a short edited demo video at the top of the README showing the main capabilities in rapid succession, so visitors can judge the recognition accuracy and latency themselves — almost no interaction with Linux Voice Access leaves lasting visuals on screen, so screenshots alone cannot carry the showcase. This video is the demo capture VS-28 AC #3 asks for. Background music is allowed; every utterance must play out in one continuous take so latency is observable.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A video file committed under docs/assets/ is embedded near the top of README.md and renders on GitHub
- [ ] #2 Runtime <= 2 minutes; covers the command lane (an exact phrase and one one-word command), segment-wise dictation into a real app, and named activation (`what can I click` / `click <name>` / `show numbers`)
- [ ] #3 Each shown utterance is one unedited take from press to paste, so end-to-end latency is observable by eye
- [ ] #4 The soundtrack uses a freely licensed music file (CC0 or equivalent) recorded in the repo or docs/assets license notes, and speech stays clearly audible
- [ ] #5 No personal data in frame: recorded on a guest or clean profile, no real browsing history, file names, or accounts visible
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
Carries the demo-capture requirement inherited from VS-28 AC#3 (closure ruling 2026-12-20): this video is what proves the working loop on the front page.
<!-- SECTION:NOTES:END -->
