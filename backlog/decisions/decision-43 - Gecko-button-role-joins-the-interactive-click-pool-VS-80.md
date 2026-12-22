---
id: decision-43
title: Gecko button role joins the interactive click pool (VS-80)
date: '2026-12-22T06:25:00Z'
status: accepted
---
## Context

VS-80 measured on both test guests (Firefox 161): a web `<button>` and a
`<div role="button">` expose the AT-SPI role `button`, a spelling the
pool's INTERACTIVE_ROLES never knew — it lists the toolkit names
(`push button`, `toggle button`). No web-page button ever reached the
chip pool, so web buttons had no numbered chip, no named click, and no
confirmation lane; the dangerous web button in the fixture sat unreachable
while its links took chips. A full widget inventory walked in-guest
(tests/bench/results/vs80-gecko161-roles-20261222.jsonl) showed this is
the only gap: Gecko already answers the toolkit spellings for checkbox
(`check box`), radio (`radio button`), select (`combo box`), text
(`entry`) and range (`slider`).

## Decision

Add the role `button` to INTERACTIVE_ROLES, and let the role-word filter
for `click button <name>` accept it beside `push button`/`toggle button`.
No per-toolkit gate: the role string itself is the discriminator, and the
action preference already fires Gecko's real `press` while `_INERT_ACTIONS`
keeps `clickAncestor` unfired. The danger tiers are unchanged — they key
off the element name, so a web button named "close ..." arms the panel
and a catalog name stays refused on both click paths.

## Consequences

+ Web-page buttons answer `click <name>` and bare chip numbers on both
  stacks (chips only where the hint overlay is gated on), and
  dangerous-NAMED web buttons get the VS-68 lane — the original VS-80
  safety motivation.
+ Side effect from the role being honest: Firefox's own chrome controls
  use the same spelling in 161, so Reload, window Minimize/Restore and
  friends now get chips too; a chrome control named "Close" arms the
  confirmation like any other button. Accepted.
+ Pools `button` for any other toolkit that ever adopts the spelling;
  the unit matrix in tests/test_hint_session.py pins role x path x tier,
  so a surprise there fails loudly rather than silently firing.
