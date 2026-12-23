---
id: decision-46
title: >-
  Punctuation delivered as whole-utterance commands, not a post-transcription
  pass
date: '2026-12-23T05:44:00Z'
status: Approved
---
## Context

VS-19's original story was a post-transcription string-replace pass: dictated
"period" becomes "." everywhere in the output. That design mirrors Windows,
macOS, Gboard and Talon's dictation mode — and all of them need a
spell-out/say escape hatch, because replacing words in flowing text also
eats the literal word ("the colonial period"). Our dictation engine
(Parakeet) already inserts punctuation automatically, which would make an
inline replace redundant and double-marking-prone. The command map matches
whole utterances before dictation, and VAD segmentation already isolates
short standalone phrases.

## Decision

Punctuation is ordinary command-map rows: a whole utterance equal to the
phrase inserts the mark ("period" -> ".", "open parenthesis" -> "("). Any
longer utterance flows through as dictation untouched — "the colonial
period" keeps the word, no spelling mode needed. Insertion is exact: the
glyph and nothing else; spacing is the user's explicit `space` keystroke
command. `new line`/`new paragraph` are key rows (Enter, Enter twice). New
daemon-owned `insert` action pastes through the dictation paste branch, so
paste-gate and caret-confirmation govern glyphs exactly like dictated text.
Precision and predictability over speed: one utterance per mark, owner-ruled.
Not adopted: post-transcription passes, automatic-spacing heuristics,
capitalization logic (the engine does it), spelling mode, macOS-style
stateful caps/no-space spans, automatic-punctuation guessing.

## Consequences

30 insert rows + 2 key rows in the shipped map (118 commands / 157 phrases);
the auto-generated command reference is the only full list, README carries
one sentence. Windows-style muscle memory ("begin quote") is not aliased —
users learn `open quote`; adding such aliases later is grammar rows only.
Quotes ship as typographic (smart) pairs (" " ' ') as the agent implemented,
confirmed in use by the owner — plain-quote variants would be a two-row
change. Dictation-mode demotion applies: in dictation mode, a lone "comma"
pastes the word, matching every other command. VS-54's replacement table
now clearly needs its own post-transcription stage; VS-19 no longer
pre-builds it.

