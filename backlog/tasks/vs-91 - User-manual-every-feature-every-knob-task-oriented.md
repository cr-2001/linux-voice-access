---
id: VS-91
title: 'User manual: every feature, every knob, task-oriented'
status: Done
assignee: []
created_date: '2026-12-14T00:56:00Z'
updated_date: '2026-12-21T04:10:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-89
priority: high
type: enhancement
ordinal: 314000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user (and as the owner six months from now), I want an instruction manual that lists every voice feature that actually ships and every configuration knob that actually exists, so I can run voicectl from a clean Fedora KDE install using the docs alone. Today that knowledge is scattered across backlog cards, docs/DESIGN.md prose and the audited command map; none of it reads as a manual. Content basis 2026-12-14: grammar/commands.toml carries 85 commands / 113 phrases - the manual must cover all of them grouped by capability, plus the config keys (ptt.mode toggle with hold deprecated, exec.confirm tiers, clipboard seam, rescue lane), the tray capture states, the confirm panel workflow, dictation, hints/what-can-I-click, numbered candidates, and the privacy invariants.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A docs/manual/ set exists with one page per capability area (getting started; voice detection and the tray; command map editing and its audit trail; window commands incl. screens/tiling/desktops; media; dictation incl. clipboard seam; hints and click-by-name; confirmation panel; troubleshooting) written to docs/WRITING.md
- [x] #2 A say-what-happens table covers all shipped grammar rows: every say= string in grammar/commands.toml appears exactly once in the manual, and every manual row exists in the map (script-checked both directions)
- [x] #3 A configuration reference documents every key the code reads (grep of the config loader), each with default, effect and the shipped default voicectl.toml shown
- [x] #4 Push-to-talk (hold) is documented only as deprecated with its retirement note, never taught as the default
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
Draft pass 2026-12-21 (owner commissioned a draft for review): eleven pages under docs/manual/ — index, getting-started, voice-detection-and-tray, confirmation-panel, troubleshooting (12 entries, every symptom a real log string), window-commands, media, dictation, hints-and-click-by-name, command-map-editing, configuration (all nine shipped TOML tables, defaults from code literals with reader file cited per key). Tone per docs/WRITING.md W1-W7 + owner's directness ruling. Every phrase/key/line traceable to code. ACs stay unchecked until the owner's read pass and the AC #2 script check / AC #4 fresh-guest run. Writers surfaced shipped-doc drift for a later ruling (details in notes below): QT_ACCESSIBILITY README-vs-probe contradiction; [exec].paste_gate comment offers 'ask' but code accepts on/off; shipped TOML comments advertise moonshine engines not in the registry, a [delivery].backend clipboard value not in BACKENDS, modifier syntax for [ptt].key the listener will not accept, and [ptt].end_silence_s listed though dynamic_end_silence=true ignores it.

AC #2 both-directions check passed 2026-12-21 (throwaway script): 114 map phrases = 114 doc phrases in commands.md, none duplicated, none missing, none extra.

Owner ruling 2026-12-21: AC #4 (cold-start walk-through on a fresh guest) removed - the owner skips it; install steps were already proven on their own machine. Card closed.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Eleven-page user manual under docs/manual/ (index, getting started, voice detection and tray, confirmation panel, window commands, media, dictation, hints and click-by-name, command-map editing, configuration, troubleshooting), written to docs/WRITING.md and the owner's directness rulings. Every phrase, config key, default, and log string traced to the code; configuration.md documents all nine shipped TOML tables with the reader file per key. The say-what-happens table (commands.md, generated) verified both directions: 114 map phrases, none missing, none extra, none duplicated. Shipped-config comment drift (five items) and the QT_ACCESSIBILITY contradiction are recorded for separate fixes.
<!-- SECTION:FINAL_SUMMARY:END -->
