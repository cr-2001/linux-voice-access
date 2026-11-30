---
id: decision-17
title: >-
  Selection-based activation for actionless named rows (VS-25 increment 1)
date: '2026-11-30T19:31:00Z'
status: accepted
---
## Context

File managers and list views name their rows but expose NO Action interface
on them: the live Dolphin probe (2026-11-30, wayland guest) measured
500 file cells with `actions: []`, while their parent list exposes
Selection, and `querySelection().selectChild(index)` moves the selection
(nSelectedChildren 0→1, status bar follows). Before this, `click file-…` on
such a row raised "exposes no action to fire" — the file-clicking story
(VS-25) could not ship without a second activation lane. The owner ruled
increment 1 ships together with the VS-67 gate ("no point fixing the tab
bug if I still cannot click files").

## Decision

- **One fallback, strictly gated**: a node with NO safe fire action whose
  role is in {list item, table cell, page tab} activates through its
  DIRECT parent's Selection interface — `selectChild` at the node's own
  child index (index found by identity, then role+name equality fallback).
  Press beats Selection always: the fallback only replaces the old
  no-action ERROR site; nodes with actions are untouched.
- **The fired lane is named**: the answer is the pseudo-action "Selection"
  — one thing fired, the trace records `action: "Selection",
  action_index: null`, the executor prints `via Selection`. The subprocess
  wire answers {"ok":true,"action":"Selection","index":N}.
- **Safety order unchanged**: the destructive-name blocklist refuses BEFORE
  any selection attempt; a failed selection RAISES (message extended "and
  cannot be selected via its list"), never falls back or no-ops.
- **Refusal of off-tab names is the pool gate's job**: the probe showed
  selectChild SUCCEEDS on a hidden tab's list — the toolkit will happily
  select invisible rows. Decision-16's pool gate is what makes
  `click <hidden name>` a refusal; selection must never be widened to
  roles outside the set (unit-pinned).
- **Same-day increment 2 (VS-25.1, owner ruling): `selectChild` ADDs to
  the selection** — successive clicks accumulated a multi-selection; the
  lane now CLEARS the parent selection before selecting (a failed clear
  means "could not clear", never an aborted select). And **click means
  open**: after a selection click on a `list item`, Return is pressed
  through the daemon's uinput keyboard — but ONLY on CERTAINTY, read back
  from the bus after the select: `selection_count == 1` (null/unreadable
  or N blocks), plus the row took focus. `page tab` and `table cell`
  never receive Return (switching is the tab's open; Enter edits a
  spreadsheet cell). Skips name their reason on the executor line and in
  the trace (`selection_count`/`key`/`open_note`, on the strict debuglog
  atspi event contract). a8 both stacks: consecutive clicks stay
  single-selected, folder clicks navigate the tab.

## Consequences

- Voice can click files and SWITCH TABS BY NAME (`click <tab dir>` — page
  tab joins the selectable roles), and the next click lands in the switched
  tab: a8's tab-switch leg, both stacks, Vision-reviewed (selected.png /
  switched.png).
- Past-fold rows stay unfireable (decision-15 cull): a8's fold leg shows
  AMBIG/NONE refusals — Voice clicks what a sighted user can see.
- Remaining VS-25 scope is untouched by this increment: plasmashell
  taskbar entries, `click item N` ordinals, breadcrumb disambiguation.
- GTK3 menu items (VS-41) do NOT gain anything from this lane — measured
  to have no Selection interface either; that card's lanes are unaffected.
