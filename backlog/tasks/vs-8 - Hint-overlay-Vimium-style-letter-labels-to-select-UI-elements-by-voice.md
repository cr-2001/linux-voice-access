---
id: VS-8
title: >-
  Hint overlay: voice element selection via 'show numbers' / 'show names' label
  modes
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-01T00:54:00Z'
labels:
  - stt
  - from-HS-154
milestone: m-5
dependencies: []
priority: high
ordinal: 201000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want clickable UI elements labeled with short letter codes that I can speak to activate - Vimium/qutebrowser hints for the whole desktop - so voice can reach buttons and links that have no keyboard shortcut. Scope note for future agents: this REOPENS the 2026-11-02 DESIGN.md ruling 'screen grids: slow - rejected'. The owner ruling of 2026-11-23 requests letter-hint overlays explicitly; grids stay a disfavored implementation, hints are wanted. Interaction model: enter hint mode (hotkey or spoken 'hint mode'), labeled overlay appears over interactive elements, speak the label (spelling short letter+digit tokens reliably is its own problem - alias/preroll lanes feed it) or type it, element activates. Two delivery lanes as subtasks: browser-first (reuse the browser's own hints - qutebrowser :hint per DESIGN.md 'Later', zero overlay engineering) and desktop-wide (AT-SPI element tree -> screen rects -> transparent overlay window -> AT-SPI doAction/click; Electron reliability per HS-79).

---
Migrated from probe HS-154 2026-11-25 (plan HS-176). Original created 2026-11-23T22:24:00Z, last updated 2026-11-25T03:34:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Owner ruling line exists in the repo DESIGN.md changelog recording the reopen (2026-11-02 rejection superseded)
- [ ] #2 Both lanes scoped in subtasks with go/no-go evidence before any overlay code is written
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
macOS research: overlay design inputs - item-names overlay (getAccessibleName rendering), persistent+fade-after-idle mode (absent from VA AND Talon - genuinely ours to copy), 7x4 grid with unframed-leaf bare-number rule, near-miss 'Suggested Commands' panel (completes HS-155).

OWNER ELEVATION 2026-12-01: 'what can I click' must SHOW its answer (pop-up or labels) — raised to High with VS-57/58/68. Reference behavior researched (both vendors, official docs): NEITHER ships a text list as the answer. Windows Voice Access: 'show numbers' numbers every interactable item on screen ('here'/'everywhere'/'on taskbar' scopes); ambiguity also rides numbered labels on the candidates; grid overlay is the fallback for unnamed regions. macOS Voice Control: 'Show numbers' AND 'Show names' label each onscreen item in place (say the number/name to act; 'Hide ...' off); 'Show grid' drills down by number; only COMMAND HELP ('Show commands') is a text window. CONSEQUENCE FOR DESIGN: the overlay IS the answer surface for discoverability; the VS-57 panel carries counts/status/confirmation instead of name lists. Scheme recommendation (pending owner nod): NUMBERS not letters — Windows+macOS parity, matches the VS-58 ambiguity grammar ('click 12'), avoids a second vocabulary; letters (Vimium habit) would fork the command surface. The macOS 'show names' mode maps straight onto our known UX gap (users cannot see accessible names — VS-24 notes 2026-11-28): a names-mode is the natural second display.

OWNER RULING 2026-12-01 (scheme): LETTERS DEPRECATED — digit words transcribe consistently, letter words (Vimium-style 'a/alpha') do not (STT vocabulary collisions). Adopt the macOS Voice Control model: BOTH 'show numbers' AND 'show names' overlay modes, toggled by voice, dismissed by voice/hit. Title's 'letter labels' is superseded by this ruling.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T02:45:00Z

---

decision-12 (2026-11-28): this story's LETTER-label framing is superseded - the desktop lane (VS-8.2) retargeted to NUMBER tags (voice acoustics; Windows/macOS parity). The overlay endgame itself lives on through VS-8.2 + VS-59; status left open for the owner.

---
<!-- COMMENTS:END -->
