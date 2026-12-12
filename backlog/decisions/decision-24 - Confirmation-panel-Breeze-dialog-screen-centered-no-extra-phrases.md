---
id: decision-24
title: 'Confirmation panel: Breeze dialog, screen-centered, no extra phrases'
date: '2026-12-12T22:26:00Z'
status: accepted
---
## Context

The VS-68 confirmation panel worked but read as a debug strip ("works, but
it's ugly" — owner, 2026-12-12). A security-relevant prompt should look like
part of the desktop so the user trusts what it shows. VS-81 redesigned the
presentation only; the payload fields and countdown semantics were to stay
pinned.

## Decision

Owner rulings of 2026-12-12, on the approved mockup
(`docs/mockups/vs81-confirm-panel.html`):

1. Re-compose the panel as a Breeze dialog: warning triangle with the bold
   action as the heading, the target as the one detail line, `Say “No”` and
   primary-blue `Say “Yes”` button-shaped mic affordances (pure paint — the
   panel is never clickable), and an "expires in N s" label with a 3 px
   countdown bar turning blue to red in the last 3 s.
2. Fixed 430 px width, screen-centered (follow-up ruling the same day:
   Breeze dialogs center; the old 12 %-from-top y position is gone).
3. The dialog paints no alternative phrase and no instructions: `title`,
   `gesture`, `cancel` stay in the payload but unpainted. The lane still
   answers `yes`, `no`, and the `confirm <label>` phrase.
4. The arm's target line is the app id alone — the "say nothing until it is
   confirmed" sentence is removed from `arm_click` payloads.
5. Palette follows the desktop: the overlay helper resolves
   `QStyleHints.colorScheme()` once before any QML load; anything unreadable
   falls back to dark, and the choice is logged at startup.

## Consequences

- `ConfirmPanel.qml` carries the whole composition; the QML contract unit
  test pins what is painted and forbids a MouseArea, so a future edit cannot
  quietly make the panel clickable or paint a payload field back in.
- Screenshot-band assertions in b15/b16/b17 re-pin to the centered geometry
  (0.30–0.75 of screen height).
- Users who liked reading the alternative phrase on screen lose it; the
  spoken lane is unchanged, and the phrase text remains in the payload for
  any future surface.
