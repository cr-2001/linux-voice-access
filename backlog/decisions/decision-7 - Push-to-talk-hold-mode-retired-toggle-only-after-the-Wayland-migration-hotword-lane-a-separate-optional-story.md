---
id: decision-7
title: >-
  Push-to-talk hold mode retired: toggle-only after the Wayland migration;
  hotword lane a separate optional story
date: '2026-11-26T19:02:00Z'
status: accepted
---
## Context

The 2026-11-25 gap audits showed the two flagship voice-access products offer
no push-to-talk: Windows Voice Access uses wake phrase + hotkey mic states,
macOS Voice Control is verbatim "No hotword, no push-to-talk". Hold-style PTT
appears only in the dictation-only reference apps (voxd/vocalinux/Dictee) and
in community Talon configs that wire a key/pedal to raw press+release events.
voicectl kept `mode = "hold"` because X11 pynput hands it press+release for
free, but the owner never wanted it and decision-6 already established that
no Plasma 6 shortcut can carry release semantics — so the Wayland migration
would have dropped it anyway, silently.

## Decision

1. **Hold (push-to-talk) is retired.** The Wayland migration's end state is
   **toggle-only** (voice detection: one press arms, VAD segments, second
   press disarms). The migration must include removing the hold code paths,
   config surface, and live docs prose. Owner set the order 2026-11-26:
   the retirement card runs FIRST in the migration — it shrinks the code
   base (single-mode session lifecycle) that the bound-activation card then
   builds against. Removal never strands a running stack: toggle activation
   survives on X11 via pynput throughout; the hard bound is only "done
   before any Wayland session switch". Historical user stories and the
   research/plan record keep their wording (audit trail).
2. **A hotword / wake-phrase lane is added as an optional, separate user
   story** — parity with Windows VA's sleep state ("voicectl wake up") and
   macOS Voice Control's always-on model — explicitly NOT part of the
   Wayland migration project.

## Consequences

- New cards (m-0): hold-mode retirement (High, migration tail) and the
  optional hotword lane (Low, independent).
- Live reference sites for the removal: DESIGN.md §Pipeline wake line,
  README trigger section, voicectl.example.toml `[ptt].mode` comment, and
  the five `src/voicectl` modules named in the retirement card; tests assume
  toggle-only afterwards. `held_s`/`released_by` debug fields change meaning
  or retire — cross-checked against VS-3.19's audit scope.
- AGENTS.md working-style updated same day: docs/tests no longer account for
  the push-to-talk option.
- The hotword story carries an unresolved conflict with privacy invariant
  #3 (mic muted outside active sessions): a wake lane is by definition
  always-open capture. Implementing it requires an explicit invariant
  amendment first; the card records that as a precondition.

