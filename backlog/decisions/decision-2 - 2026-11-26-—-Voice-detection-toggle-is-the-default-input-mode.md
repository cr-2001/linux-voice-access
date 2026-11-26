---
id: decision-2
title: 2026-11-26 — Voice detection (toggle) is the default input mode
date: '2026-11-26T01:49:00Z'
status: accepted
---
## Context

Owner ruling 2026-11-26, correcting a wrong assumption in agent-written docs and
bug triage: the daemon on the host runs voice detection — `[ptt].mode = "toggle"`
+ live VAD segmentation (one press arms the mic, the VAD segments each utterance,
a second press disarms). Push-to-talk (`mode = "hold"`) is the alternative, not
the norm. The VS-13 lock-screen wedge reports were both made in voice-detection
mode; earlier triage text had framed them in hold/auto-repeat terms.

## Decision

Voice detection (toggle) is the project's DEFAULT input mode: docs, tests and
triage assume it unless a card says otherwise (voicectl AGENTS.md rule added).
voicectl.toml already pins `mode = "toggle"` explicitly, so the host behavior
does not change. The built-in code default (`ptt.DEFAULT_MODE`) is flipped from
"hold" to "toggle" and the mode docstrings/help texts are reworded to match
(edited by main directly so the documented default is true, not aspirational).

## Consequences

- README, DESIGN.md pipeline step 1, voicectl.toml comments, AGENTS.md, and the
  host's docs/host-profile.md now name voice detection as the default; hot-mic
  is marked a parked design idea, not "owner-chosen primary".
- A config file with no `[ptt].mode` now gets toggle instead of hold — owner is
  the only operator, and their config is explicit, so no silent behavior change
  in the field.
- Bug reports about input handling default to the toggle paths (`_down` repeat
  gate + `_active` session flag), which is where the round-two lock-guard fixes
  are tested.

