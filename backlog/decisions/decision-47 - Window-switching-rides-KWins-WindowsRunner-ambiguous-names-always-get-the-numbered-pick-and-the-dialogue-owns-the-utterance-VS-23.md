---
id: decision-47
title: >-
  Window switching rides KWin's WindowsRunner; ambiguous names always get the
  numbered pick, and the dialogue owns the utterance (VS-23)
date: '2026-12-24T00:23:00Z'
status: Approved
---
## Context

`switch to <name>` must raise a named window on both kwin_wayland and
kwin_x11 without keystroke injection. The earlier ideas died on runtime
probes: `kdotool windowlist` does not exist and the TabBox object is not
exported over D-Bus; `/WindowsRunner` Match/Run is, and works on both
stacks (one kwin binary). The hard part is vocabulary: several windows can
answer one spoken name, and a wrong activation is worse than a refusal.
Round-6 owner testing then showed the opposite hazard: while the numbered
card waited, random utterances routed as commands or pasted as dictation,
and the short "one" got lost among them; round 7 showed the command gate
can also steal a dialogue word by fuzzy-matching a mis-decode onto a short
map phrase (cancel -> console -> open console).

## Decision

The lane resolves the spoken name against KWin's own window list
(`/WindowsRunner` Match, `Run(id)` activation, no synthesized Alt+Tab),
filtered to the current desktop and activity before the VS-22 normalized
ladder (exact, unique prefix, named refusal) runs over captions and app
names. Two or more candidates always raise the numbered pick card (max 10)
— never a guess, even at exactly two; zero candidates refuses by name with
no launch fallback; X11 refuses by caption because the card cannot draw.
A missed name is retried space-and-punctuation-free, then under the user's
app alias (`[apps].aliases`, shared with `open_app`; the bare-word map-row
shortcut and its gate attractor are deleted).

While the card is up the dialogue owns the utterance: a whole-transcript
number within the shown range activates through the map's own verb row,
`cancel`/`escape` take the card down and fire nothing, and everything else
is swallowed with the card kept — only the reserved mode/hotword phrases
reach through. An unanswered card expires on a timer, like the
confirmation lane.

## Consequences

Window switching never injects keys and never changes a window on refusal.
Ambiguity becomes a visible, cancelable dialogue instead of a coin flip or
a refusal. The dialogue is immune to stray speech: nothing fires and
nothing pastes while it waits, at the price of one rule users must learn
(say the number, or say cancel). App vocabulary lives in config, not in
map phrases, so the command gate never sees the short words that invite
fuzzy grabs. The numbered-card contract is now the house shape for future
voice dialogues (chips lane may follow).
