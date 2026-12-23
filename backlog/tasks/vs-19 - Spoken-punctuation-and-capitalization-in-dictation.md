---
id: VS-19
title: Spoken punctuation and capitalization in dictation
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-23T05:45:00Z'
labels:
  - from-HS-167
milestone: m-13
dependencies: []
priority: medium
ordinal: 227000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want punctuation to be spoken commands — a segment that is just 'period' inserts a period — so that dictated text gains marks precisely, with no risk of the word 'period' inside a sentence ever being swallowed. Design (owner ruling 2026-12-23, replaces the original string-replace story): Parakeet already auto-punctuates inline, and every inline system (Windows, macOS, Gboard, Talon prose) needs a spell-out escape for literal words — whole-utterance command matching removes the ambiguity by construction, at the cost of one utterance per mark, which the owner accepts for precision. Implementation = rows in the command map: a VAD segment equal to the mapped phrase runs the action; any longer utterance flows through as dictation untouched. No post-transcription seam; the VS-54 stage note is superseded for this card. Insertion is exact — glyph only, no auto spacing; an explicit 'space' command composes. v1 suite (spoken -> insert): period|full stop|dot -> . ; comma -> , ; question mark -> ? ; exclamation mark|exclamation point -> ! ; colon -> : ; semicolon -> ; ; ellipsis -> … ; hyphen -> - ; dash|em dash -> — ; open quote -> " ; close quote -> " ; open single quote -> ' ; close single quote -> ' ; open parenthesis -> ( ; close parenthesis -> ) ; open bracket -> [ ; close bracket -> ] ; open brace -> { ; close brace -> } ; new line -> Return ; new paragraph -> Return twice ; at sign -> @ ; slash|forward slash -> / ; backslash -> \ ; underscore -> _ ; asterisk -> * ; percent sign -> % ; pound sign|hashtag -> # ; ampersand -> & ; dollar sign -> $ ; plus sign -> + ; bullet -> • ; space -> space. Deliberately out: angle brackets, pipe, caret, tab (user-adding a grammar row is the extension path), spelling mode, macOS stateful spans, automatic-punctuation guessing, capitalization logic (the engine already capitalizes).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Each v1 punctuation command inserts its exact text (glyph, Return/Return×2, or space) into the focused field on Wayland and on X11.
- [x] #2 An utterance merely containing a punctuation word dictates verbatim ('the colonial period' types 'period' as a word); only exact whole-segment matches insert.
- [x] #3 Insertion adds no extra leading/trailing whitespace; the 'space' command is the only source of spacing.
- [x] #4 New grammar rows load with zero phrase collisions against the existing map; commands reference regenerated; suite ALL GREEN.
- [x] #5 Unit tests deterministic, no live host, no audio fixtures.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research: adopt Apple's verbatim phrase table incl. stateful spans (caps on/off, no space on/off, numeral, roman numeral, tab key) - see macos doc §vocabulary.

IMPLEMENTATION LINK (owner ruling 2026-12-14): keep separate from VS-54 (user-visible features differ) - implement on one seam. Both live in the post-transcription, pre-paste text stage of the dictation lane; VS-54 builds that general deterministic pass first (config table: case-insensitive, longest-phrase-first, applied after the exact-phrase command map). VS-19 then ships as built-in rows of the same stage (punctuation words -> glyphs, capitalization rules), NOT a second pipeline stage. Whoever takes either card first builds/extends the stage so the second is data, not new machinery.

Implemented (PunctuationCmds agent, parent-verified): 32 map rows - 30 insert actions (exact glyph targets, zero implicit whitespace, pinned by tests) + new line/new paragraph as keys rows (Return / Return Return; keys executor now accepts space-separated sequences on both backends). 'space' needed NO new row - the map already has space as the Space keystroke (same effect; duplicate phrase would be rejected). Glyph delivery routes through deliver()'s paste branch so paste gate/caret-confirmation govern glyphs like dictated text; executors refuse insert (no bypass). Command reference regenerated: 86->118 commands, 119->157 phrases, new 'Punctuation and symbols' section with plain-language sentences. README+getting-started: one sentence each (owner doc-scope ruling honored). Suite ALL GREEN 627/12 (13 new tests in tests/test_punctuation.py). Pending owner real-voice test before commit.

AC1 evidence: owner real-hardware test (host run 2026-12-23 - period, dash, parens, at sign, ellipsis, quotes all landed; Windows-muscle 'begin quote' correctly flowed as dictation). AC3: 'space' is the pre-existing Space keystroke row (map already had it; a second row would be a rejected duplicate). DoD2: no perf claims made - pass is pure table routing. Owner reviewed doc scope: README one sentence, full list only in generated reference. decision-46 records the command-based design; DESIGN action list updated (hotword + insert now documented).
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T01:41:00Z

---

Harvest merged (decision-11 / docs/VOXTYPE-MINING.md §2, owner GO 2026-11-28 via story merge): voxtype's shipped mechanism is an ORDERED phrase table (~40 entries) applied in TextProcessor::apply_spoken_punctuation (/tmp/voxtype src/text/mod.rs:416-458) with word-boundary matching so 'new line' never rewrites 'renew lined'. Adopt for VS-19: small ordered table, dictation route ONLY, applied AFTER the exact-phrase command map (grammar keeps priority — a phrase that is also a command stays a command); ordered so longer phrases match first; config-bypassable per the card's AC. This also satisfies the card's own design note ('voxtype ships this... may harvest') and combines with the macOS verbatim-table note already in the implementation notes (stateful spans like caps-on/off ride the same ordered-table design).

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Punctuation ships as 32 whole-utterance commands (30 exact-glyph inserts via a new daemon-owned insert action routed through the paste branch; new line/new paragraph as key rows). No post-transcription pass, no spacing heuristics, no spelling mode - decision-46. Exact-match semantics make literal-word ambiguity impossible. Reference regenerated to 118 commands / 157 phrases; 13 new tests; suite ALL GREEN (627/12). Committed as 6fa6613 after owner hardware test.
<!-- SECTION:FINAL_SUMMARY:END -->
