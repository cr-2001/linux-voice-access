---
id: VS-123
title: >-
  Config honesty pass: shipped TOML comments and full push-to-talk (hold)
  removal
status: Done
assignee: []
created_date: '2026-12-21T04:12:00Z'
updated_date: '2026-12-21T08:01:00Z'
labels: []
milestone: m-12
dependencies: []
priority: medium
type: enhancement
ordinal: 350000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the shipped config file to advertise only options that actually work and the retired push-to-talk (hold) mode stripped from the project entirely, so a new user never meets a knob or a code path that cannot function.

Details found during the manual draft (2026-12-21, recorded on the user-manual card): linux-voice-access.toml comments advertise [stt].engine moonshine/moonshine-stream (registry: parakeet, whisper, vosk), a [delivery].backend "clipboard" value (code accepts xdotool, uinput), modifier syntax for [ptt].key (the listener takes a pynput attribute name or one printable character), [ptt].end_silence_s as a live value (ignored while dynamic_end_silence = true), and [exec].paste_gate "ask" (code accepts on/off only). Separately, decision-7 retires push-to-talk; this card is its retirement card: remove the remaining hold code paths, validation, tests and doc mentions project-wide.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 linux-voice-access.toml comments match the code: engine list = registry; backend values = xdotool/uinput; [ptt].key comment states the accepted forms; end_silence_s documented only where it applies; paste_gate comment = on/off only
- [x] #2 The README QT_ACCESSIBILITY claim is reconciled with the bench probe result (tests/bench/ATSPI-PROBE.md) - one true statement, not two contradictory ones
- [x] #3 Push-to-talk is gone: [ptt].mode accepts only "toggle" (or the key itself goes), hold-only code paths in src/linux_voice_access/ptt.py and daemon startup are deleted, tests covering hold-only behavior are removed or re-pointed, and grep -ri 'hold' over src/ tests/ grammar/ docs/ finds no live behavior, only at most one retirement note
- [x] #4 docs/manual/configuration.md and voice-detection-and-tray.md match the removal (mode row, end_silence_s row)
- [x] #5 scripts/run_tests.sh is green; the shipped default path (toggle voice detection) is unchanged
- [x] #6 The 'what can I click' phrase is removed: deleted from grammar/commands.toml and every user-facing doc (docs/manual/, docs/manual/commands.md regenerated); the list mode's only remaining entry points are 'show names'/'show numbers' and their hint dialogue; removal follows the audit trail (regenerate the command reference, counts updated in README prose where 114 phrases are quoted)
- [x] #7 Push-to-talk naming is purged project-wide: the [ptt] config table is renamed (chosen: [segmentation]), the ptt.py module and its ptt_* reader functions follow the new name, the pynput listener class and its door are deleted, and no ptt or push-to-talk identifier survives in src/, tests/, scripts/, docs/, grammar/, README.md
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
Owner ruling 2026-12-21 added to scope: 'what can I click' is superseded by 'show names' (determined earlier); remove the phrase entirely with this cleanup.

Owner rulings 2026-12-21 (scope locked, purge doctrine): (a) the pynput X11 listener door is removed entirely - the KWin shortcut works under kwin_x11 too (proven by the e2e X11 stack) and non-KDE X11 binds the D-Bus toggle; [ptt].key and [ptt].source die with it. (b) dynamic_end_silence=false static path, end_silence_s, and the static-vs-dynamic equivalence test are removed - adaptive segmentation is the only path. (c) the paste_gate block synonym translation is deleted, no compatibility shim. (d) push-to-talk NAMING is in scope: [ptt] table renamed (38 files, 90 mentions), ptt.py module and ptt_* readers renamed to match the rename, Ptt listener class deleted; 'everything that is push-to-talk is renamed to current reality or subtractively removed' - no mention of removed things anywhere, tests of removed features deleted not re-pointed. (e) AGENTS.md working-style passage about push-to-talk retirement goes stale; owner-managed, flagged not edited. (f) work happens on branch config-honesty, uncommitted, to be folded into the amended docs commit.

Implemented 2026-12-21 (branch config-honesty, uncommitted, awaiting owner fold into amended docs commit). run_tests.sh ALL GREEN (575 passed, 12 skipped, exit 0; ruff/typecheck/manifest/docs green). AC3 note: 'hold' remains only as live mechanism naming (hold-and-merge segmentation machine, rescue offer-delay hold) - owner ruling keeps names that describe the shipped implementation. AC7 note: live surface (src, tests, scripts, grammar, README, TOMLs, docs prose) has zero ptt/push-to-talk identifiers; dated historical records kept per the repo's standing precedent for superseded files (owner's own ruling in commit 9c2d1dc): tests/bench/results/* dated reports, docs/research/vs97-* pair, VOXTYPE-MINING.md, windows-gap-analysis (its 'PTT-held' describes Windows dictation), backlog/. tests/audio read-all-76-commands-once corpus awaits owner decision (drop recordings vs re-take) - outside this card's AC6 wording. Side fix shipped: LiveSession press/release/teardown serialized with a new lifecycle mutex - pre-existing race, proven on main (3/5 suite failures there vs 5/5 green on branch); reader publish-before-start could let a stop join a never-started thread. e2e scenario re-points land as Wayland-only evidence legs + X11 refusal guards (a1 Konsole group and listing-effect deleted as phrase-only; b18b X11 warm-up now a no-match click walk; b19 X11 leg asserts the shipped hint-lane refusal via deliver g-tag rows). a1_vs24_evidence.py had been over-deleted by an implementer pass and was restored from main, then re-cut surgically.

Full-strength gate 2026-12-21: LINUX_VOICE_ACCESS_MODELS=/offload/linux-voice-access ./scripts/run_tests.sh exit 0 - unit all green, manifest 85/85 pass 0 skip (command-gate clips live-scored against real vosk + new map), real sherpa/vosk sections ran; only skip is test_overlay_qt:763 (distro python3-pyside6 not installed in the run container). Caught+fixed one skip-hidden breakage: tests/test_preroll.py real-stack calls used the retired positional StreamVad window arg (TypeError under skip) and the bare-word helper needed a 2.0 s silence tail for the hold machine's long window - 7/7 green with real models.

Zero-skip gate 2026-12-21: with python3-pyside6 installed in the container (dnf; venv has --system-site-packages) and Xvfb as compositor (DISPLAY set), run_tests.sh is ALL GREEN with NO skips: 575 unit tests incl. real sherpa/vosk/overlay-helper sections, manifest 85/85 live.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shipped TOML and docs now describe voice detection only: pynput listener, ptt.py hold path, static end-silence window and dead keys/synonyms are gone (net -1016 lines, 63 files); daemon gained the session lifecycle mutex fixing the pre-existing press/release race. Suite rebuilt detection-only (587 tests, 12 real-stack files retargeted, hold-and-merge added) and the zero-skip full-strength gate is ALL GREEN: manifest 85/85 live vs real vosk, real sherpa sections, real Qt overlay helper under Xvfb, README lists the test packages. Committed squashed on main as 3ff9f03. Follow-ups owned elsewhere: both-stack guest drill of the re-pointed e2e scenarios, VS-94 README audit AC, vs97 research-pair ruling.
<!-- SECTION:FINAL_SUMMARY:END -->
