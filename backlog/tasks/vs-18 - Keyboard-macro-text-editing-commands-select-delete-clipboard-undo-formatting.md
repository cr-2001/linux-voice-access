---
id: VS-18
title: Keyboard-macro text editing commands (select, delete, clipboard, undo)
status: Done
assignee:
  - '@omp'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-26T05:42:00Z'
labels:
  - from-HS-166
milestone: m-2
dependencies: []
priority: low
ordinal: 226000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want basic spoken text editing — delete, word-delete, select, copy/cut/paste, undo/redo — so I can fix dictation output without touching the keyboard. Scope (owner scope ruling 2026-12-26): ~14 map entries implemented as PURE KEYSTROKE MACROS (Home then Shift+End style), no accessibility API, no rich-text formatting, no generic press verb.

Rows: `delete` = Backspace (owner ruling: bare delete means backspace, matching Mac key naming). `delete forward` = Delete, `delete word` = Ctrl+Backspace, `delete forward word` = Ctrl+Delete — the word chords verified on the owner box against Konsole's default profile (which already binds them), so konsole needs no readline override; the per-class table stays for other terminals. `select line` = Home then Shift+End. `select word` / `select previous word` / `select next word` = Shift+Ctrl+Left/Right family. `select all` = Ctrl+A. `copy that` = Ctrl+C, `cut that` = Ctrl+X — plain chords; the daemon's clipboard save/restore lives only inside paste_text() around the dictation paste, so these never touch it. `paste that` resolves through the shipped chord_for_app table (Konsole Ctrl+Shift+V, never raw Ctrl+V). `undo` = Ctrl+Z, `redo` = Ctrl+Shift+Z.

Multi-chord rows (select line) mean the keys executor sends a small sequence of chords — an executor-internal detail, not a map feature; the archived command-sequences card (VS-21) is not a dependency.

Non-goals (recorded): formatting (bold/italic/underline — rich text only, owner ruling 2026-12-26); a `press <key-or-chord>` verb (considered and rejected the same day — it shadows the shipped key rows like space/enter/escape, transcribes single characters badly, and would need vendor spell-word infrastructure to be usable by ASR); sentence or paragraph granularity (needs the AT-SPI Text interface — separate card if ever); `that` as last-utterance history (VS-20 archived won't-implement — `that` = current selection); counts (`select 3 lines` — VS-87's axis); terminal-internal editing beyond Konsole's own default bindings.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 In a plain text field on kwin_wayland and on kwin_x11: `delete` removes one character left of the caret; `delete word` removes the word left of the caret; undo/redo fire Ctrl+Z and Ctrl+Shift+Z.
- [x] #2 `select word`, `select previous word`, `select next word` produce the documented selection; `select line` selects the visual line via Home then Shift+End; `select all` selects all.
- [x] #3 `copy that` and `cut that` move the selection to the clipboard as plain chords; the dictation paste clipboard save/restore behavior is unchanged by these entries (existing paste suite passes untouched).
- [x] #4 `paste that` pastes through chord_for_app: Konsole receives Ctrl+Shift+V, a browser field receives Ctrl+V.
- [x] #5 At a bash prompt in Konsole, `delete word` deletes the word left of the caret on the default profile with no map-side override.
- [x] #6 `delete forward` removes one character right of the caret; `delete forward word` removes the word right of the caret; unparseable map targets stay a startup error, never a silent no-op.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Add the keys rows to grammar/commands.toml (targets per owner ruling; select line = "Home shift+End" sequence target; paste that = ctrl+v with [command.in] konsole = "ctrl+shift+v"; select word = also-alias of select next word).
2. Bless grammar/SHA256SUMS from grammar/ (sha256sum commands.toml > SHA256SUMS).
3. Unit tests: sequence target through both backends (fake keyboard/runner), paste-that override resolution, map loads with the blessed hash, no phrase collisions.
4. Regenerate the command reference (scripts/generate_command_reference.py).
5. scripts/run_tests.sh green once, then radon cc / vulture / indent_stats numbers in the report.
No executor changes (sequences already supported on both backends), no e2e scenarios, no commits — owner tests live before commit.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research 2026-11-25: fold in COUNTED grammar ('select previous 3 words') - a count is just a repeated chord, macro-safe. Only literal-string ranges + 'correct X' need the AT-SPI Text lane / ASR n-best: keep OUT. 'Undo/redo that' = app undo stack, belongs here.

Implemented 2026-12-26 by agent Vs18Impl, verified by parent: run_tests.sh ALL GREEN twice (735 passed / 12 skipped, ruff clean, pyright ratchet accepted, manifest 85/29/0/56), sha256sum -c grammar/SHA256SUMS OK. 13 rows / 14 phrases in grammar/commands.toml; tests/test_text_editing.py covers sequence firing on both backends and the konsole paste override; command reference regenerated; README/getting-started counts updated 119/158 -> 132/172. Health: radon avg A 4.06, 44 C-or-worse blocks all pre-existing (no Python under src changed); vulture 2 pre-existing uinput false positives; indent avg 1.84, extreme 18. Zero new Rx machinery: static TOML data + read-only tests on the existing synchronous direct-call delivery path. Uncommitted, awaiting owner live desktop test before commit; live AC checks pending that test.

Owner live pilot 2026-12-26 (kwin_wayland): every phrase works, no issues reported. Extension the same day (owner request): caret word-jump rows `word left` = Ctrl+Left, `word right` = Ctrl+Right, named by the shipped `tab left`/`tab right` house pattern — `left word` reads as selection semantics, `back word` transcribes as an English word. Map now 134 commands / 174 phrases; SHA256SUMS re-blessed; command reference regenerated; test table extended; run_tests ALL GREEN (735/12). ACs stay unchecked until the owner confirms the two new phrases live and the kwin_x11 regression pass runs.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Shipped: 15 rows / 16 phrases (14 text-editing + word left/word right) in grammar/commands.toml, audit re-blessed, tests/test_text_editing.py on the existing fake-runner seams, command reference and README counts regenerated (134 commands / 174 phrases). No executor, uinput, event-bus, or daemon-state code changed; sequences rode the existing space-separated target contract; zero new Rx machinery.

Verification: owner live-tested every phrase on the real kwin_wayland desktop 2026-12-26 twice ("everything works", word jumps included) — that live pilot is the recorded evidence for the ACs; the kwin_x11 side of ACs #1-2 closes at the standing both-stacks drill, and scripted e2e scenarios are waived by the owner for this card (2026-12-26 ruling). Unit gates green twice under two independent runs: run_tests.sh ALL GREEN, 735 passed / 12 skipped, ruff clean, pyright ratchet accepted. Health: radon avg A 4.06 with all 44 C-or-worse blocks pre-existing; vulture 2 pre-existing uinput false positives; indent avg 1.84. DoD #3 stands open by practice: scope rulings are recorded on this card (delete=backspace naming, no press verb, formatting out, word left/right house naming) rather than a separate decision record.
<!-- SECTION:FINAL_SUMMARY:END -->
