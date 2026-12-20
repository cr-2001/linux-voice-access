# Discoverability UX: making "what can I click" usable (VS-48 research)

Status: research deliverable for VS-48. No implementation is decided here; the owner picks
follow-up cards from §4. Every incumbent claim cites a source that was opened while writing
(§5); every linux-voice-access claim cites a repo path.

## 1. Requirements

### 1.1 What must be answerable

The owner story (VS-48, 2026-11-28): asking "what can I click" returns a truncated 15-of-481
list that only appears in the terminal — hard to use, and still capped after the visibility
gate (`backlog/tasks/vs-48*`). The answer a user needs has three parts:

- **Which names?** The names the resolver will actually accept, not the raw a11y names: the
  ladder + `[atspi].aliases` table already make "what you see" and "what you say" diverge
  (`src/linux_voice_access/atspi.py:225-241` — `address bar`, `hamburger → open menu`). The list must be
  speakable, i.e. generated from the same resolver path a later `click <name>` will use —
  exactly what `describe()` already does (`src/linux_voice_access/atspi.py:2131-2143`).
- **Where?** A name alone is not enough when it matches 37 nodes (ambiguity storm, VS-48
  evidence) or when the same name exists 40 screens away (`backlog/tasks/vs-24.1*`: "click
  Corsair" ambiguity, 8 candidates). The answer must carry position/region: which window, and
  on-screen vs scrolled-away (VS-24.1's visible-first ranking is the resolver half of this).
- **How many?** Honest totals ("12 links, 5 buttons") beat silent truncation. Today
  `describe()` reports `shown of total` honestly (`src/linux_voice_access/executors.py:388-390`) but the
  viewer still cannot use 481 items at once.

### 1.2 Modality constraints

- **Voice-only output** must remain possible: the spd-say / notification feedback lane exists
  (`docs/DESIGN.md` §"Feedback"), so a spoken answer ("I see 12 links...") is not new plumbing.
- **Voice + eyes** is the owner's real working mode (eyes on screen, terminal is an afterthought
  — VS-48 owner story). A terminal-only answer is explicitly unacceptable as the sole surface.
- **On-screen output must clear the status-UI bar.** The owner rejected status UI duplicating
  Plasma (mic-indicator precedent, owner ruling 2026-11-28). A discoverability surface is not
  status: it answers a question nothing on the desktop answers. That is the test any overlay
  must pass — utility, not decoration. GNOME itself is precedent for the narrow reading: the
  platform owns the microphone/camera indicator, not the app
  (`https://release.gnome.org/45/` — camera indicator "joins the pre-existing microphone
  indicator").
- Everything the owner reads on screen must be short-lived and spoken-triggerable, or it
  duplicates ambient UI.

### 1.3 Scale facts

- Real pages are hundreds of nodes: 314+ clickable in a file-manager window, 481 in the owner
  story, a Firefox walk that died at the 1500 cap with all 577 reached nodes in web content and
  zero chrome reached (`src/linux_voice_access/atspi.py:99-109`, `backlog/tasks/vs-45*`).
- Humans act on roughly a dozen things per glance. The incumbents encode this directly: the
  macOS voice-control grid is deliberately 7×4 = 28 cells, and drilling down replaces the
  screen with 5×5 = 25 (`support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08`).
  Vimium only ever hints the viewport, never the document (`link_hints.js` §5).
- Implication: any surface must *chunk* (paging, regions, drill-down) or *rank* (on-screen
  first); a flat list of hundreds fails regardless of where it is drawn.

### 1.4 Per-stack and platform constraints

- Works on X11 now; must not make the Wayland port worse. Every feature works on both stacks
  or ships per-stack behind a gate (backlog decision-9; AGENTS.md
  non-negotiable 5).
- The only established on-screen drawing path is the repo-loaded KWin script
  (`src/linux_voice_access/kwinscript.py`, `src/linux_voice_access/kwin_script/main.js`, VS-36). Today main.js only
  *pushes* identity/title over DBus (70 lines, no drawing); an overlay is new code in that
  pattern, and the KWin script already delivers the activation-change events an overlay needs
  for invalidation (`main.js` `pushIdentity`/`pushTitle` fire on every activation).
- Screen capture is ruled out (decision-6 "clipboard-no-screen-capture"), which bans the
  Talon-style magnified-screenshot panel (`core/mouse_grid/mouse_grid.py` `screen.capture_rect`)
  and forces any grid to be pure geometry.
- KWin scripting cannot draw inside the overview scene (`backlog/tasks/vs-26*`), so numbered
  surfaces are for normal windows, not the overview.

### 1.5 Privacy / performance ceilings

- No LLM in execution; transcripts never leave the machine (DESIGN.md safety invariants). A
  discoverability answer must come from the AT-SPI walk, not screen analysis.
- Walk budget is per utterance: 1500 nodes / 1.5 s, 6000 / 3.0 s inside a document
  (`src/linux_voice_access/atspi.py:97-110`). A continuously-refreshing chip overlay would re-walk
  forever; nothing here may turn the ~1.5 s one-shot walk into a busy loop. This is the single
  hardest constraint against a "live" overlay.
- The destructive blocklist (`src/linux_voice_access/atspi.py:711-712`) applies to every numbered surface:
  a chip that says `7` must not be a path around the blocklist — refuse at activation time by
  the same regex, not by hiding chips (a hidden Delete is still clicked by number if the
  mapping shifts).

### 1.6 Naming quality is the real ceiling

Names are good where trees are exposed (Qt 94-100 %, Gecko web content 99 % named,
decision-10 / `bench/results/atspi.md`), but kcalc reads 30 % with usable rects and 36 % named
(`backlog/tasks/vs-8.2*`), GTK3 menu items expose no Action (`backlog/tasks/vs-41*`), and
Firefox chrome never entered the pool at all until VS-45 (`src/linux_voice_access/atspi.py:236-240`).
Any model must degrade to a name-free fallback (grid/position) exactly where names fail — the
incumbents all ship one (macOS frames grid numbers "when an item's name isn't apparent", same
Apple page; Windows: "If a UI item ... does not have a numbered label ... use the grid
overlay", `support.microsoft.com/.../use-voice-to-interact-with-items-on-the-screen`).

## 2. Incumbent deep-dive

### 2.1 macOS Voice Control — item numbers + numbered grid

**What is shown/spoken.** Two overlays, never both: *item numbers* (a number next to each
item) and a *numbered grid* (a geometric mesh over the screen). Item names are a third mode:
"Say 'Show names' or 'Show numbers' ... display a name or number next to each item on the
screen" ([mh40719](https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/14.0/mac/14.0)).
The grid is explicitly the fallback "when an item's name isn't apparent or you need to interact
with a precise area"
([mchl26854b08](https://support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08/13.0/mac/13.0)).

**How triggered.** Spoken "Show numbers", "Show grid", "Show window grid" (grid over the active
window only), "Hide numbers/Hide grid". "Show numbers continuously" / "Show grid continuously"
flip the persistent Overlay *setting* (None / Item Numbers / Numbered Grid) — the system can be
left in permanent overlay mode, which is also what makes menu numbering automatic ("Numbers are
always shown for items in a menu")
([mchl26854b08](https://support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08/13.0/mac/13.0)).

**How chosen/numbered/ordered.** Item numbers go on items — menu-bar and window controls appear
numbered in the docs' screenshots; the exact pick rules are internal to the AX layer and not
published (documented: items in a menu are always numbered). The grid is fixed geometry: 7×4=28
cells over the whole screen; saying a cell number drills down — the region is replaced by a
5×5=25 grid — repeatedly; "When an area can't be drilled into further, the numbers are no
longer framed and saying a number performs the Click command"
([mchl26854b08](https://support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08/13.0/mac/13.0)).
Commands then take either channel: "Click 24", "Double click 9", "Drag 10 to 15",
"Start drag 10 ... Drop 9".

**Sync with screen changes.** Numbers/names are drawn by the OS itself from the live
accessibility layer, and the "continuously" setting means they persist across screen changes —
which only works if the OS re-labels as the UI changes ([INFERENCE] — Apple documents that
overlays can be shown continuously and that transient labels "disappear after you say the
command", not the internal refresh mechanism). Transient mode is self-clearing: "The item names
or numbers disappear after you say the command"
([mh40719](https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/14.0/mac/14.0)).

**Known failure modes.** Custom-drawn or a11y-opaque UI gets no item numbers at all — that is
the grid's documented reason to exist (Apple page above). Numbers compete with dictation (a
spoken number is also dictation content; Apple solves it with Command mode: "Words and
characters that aren't commands are ignored"
([mh40719](https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/14.0/mac/14.0))).

Adjacent and important for §3(c): macOS also keeps a *Commands window* ("Say 'Show commands'" —
a list of the commands that are legal *right now*, varying per app/context) and a feedback
window suggesting near-miss phrases
([mh40719](https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/14.0/mac/14.0)).

### 2.2 Windows Voice Access — number overlays + 3×3 grid

**What is shown/spoken.** "Number overlays": "the items on the screen are tagged with numbered
labels, and then you can say the number corresponding to the item"
([items-on-screen](https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-voice-to-interact-with-items-on-the-screen)).
Grid overlay: a 3×3 mesh whose tiles are numbered 1-9
([mouse-with-voice](https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-the-mouse-with-voice)).
Items with no numbered label are directed to the grid: an explicit two-tier design (element
numbering first, geometry as fallback, same as macOS).

**How triggered.** Spoken "Show numbers", with scope as part of the grammar: "Show numbers
here" (focused app), "Show numbers everywhere", "Show numbers on Notepad", "Show numbers on
taskbar"; dismissed by "Hide numbers" / "Cancel"
([command list](https://support.microsoft.com/en-us/accessibility/windows/voice-access/voice-access-command-list)).
Grid: "Show grid" / "Show grid here" / "Show grid everywhere" / "Show window grid", "Hide grid".

**How chosen/numbered/ordered.** Numbers attach to actionable items the overlay enumerates;
selection is just "<number>" or "Click <number>"; double/right-click variants exist. Microsoft
does not publish a numbering order — re-saying "Show numbers" rebuilds the set
[INFERENCE: undocumented]. The grid is deterministic: say "One" → pointer moves to that tile's
center and "the grid is then redrawn in the specified tile" — per-step 3×3 convergence; "Mouse
grid <n> <n> <n> <n> <n>" chains up to five steps in one utterance, "Undo" backs out
([command list](https://support.microsoft.com/en-us/accessibility/windows/voice-access/voice-access-command-list)).
Crucially for the ambiguity storm (§1.1): when a *name* command matches multiple items, Voice
Access "attaches a number to each of them and asks you to pick which one"
([items-on-screen](https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-voice-to-interact-with-items-on-the-screen))
— numbers as a disambiguation micro-flow, not only a full-screen overlay.

**Sync with screen changes.** Documented semantics are *conservative dismissal*: "Number
overlays get automatically dismissed when you select a numbered item. They also get dismissed if
you perform a successful voice command or use your mouse or keyboard"
([items-on-screen](https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-voice-to-interact-with-items-on-the-screen)).
Rather than keeping numbers truthful through a scroll, Windows kills them on any intervening
input; the user re-asks. Auto-renewal after scrolling is not documented anywhere in the
official pages opened for this document [INFERENCE: treat "Show numbers" as
snapshot-per-request].

**Known failure modes.** Number and grid overlays "work best on the primary monitor" and show
an error on secondary displays (both Microsoft pages above) — even Microsoft shipped the
overlay as single-display-first. Name matching is partial-word ("Click privacy" finds
"Privacy & security"), which is the matching model VS-24 already mirrors
(`backlog/tasks/vs-24*`).

### 2.3 Talon — mousegrid (converging geometry) and show-numbers (element labels)

**What is shown/spoken.** Two independent systems:

1. *Mouse grid* (the community one, `core/mouse_grid/mouse_grid.py` in
   [talonhub/community](https://github.com/talonhub/community)): a transparent full-screen
   canvas overlay draws a 3×3 grid of the current region with digits 1-9 in each cell (row-major,
   optional phone/numpad order). Saying a digit replaces the region with its middle third,
   redraws, and moves the mouse to the region's center. After two narrowings it switches to a
   magnified screenshot panel (one third of the screen, centered) so digits stay legible.
   Commands from `core/mouse_grid/mouse_grid_always.talon` (read from the same repo):
   `mouse grid`, `grid win` (start on the active window's rect), `grid screen <n>`, and
   `grid <digits>+` which chains several digits in one utterance. `grid back`/`grid reset` exist
   as actions; `grid back` carries a code-level FIXME "need window and screen tracking".
   Convergence cost per click, from the integer-thirds subdivision: each digit buys a third of
   the region per axis — 4K screen: 1 digit = 1280×720, 2 = 427×240, 3 = 142×80, 4 = 47×26 px —
   so a typical hit is 3-4 digits plus a click, or one chained phrase + `touch`
   ([mouse_grid.py](https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid.py)).
   Talon 1.0 also ships a built-in labels grid (`show [the] grid` → `labels.grid()`): saying a
   label "makes the grid around the region with the mouse grid label" — same convergence idea,
   spoken short labels instead of digits
   ([Talon default commands](https://talonvoice.com/docs/reference/voice-control.html),
   [mouse_grid_showing.talon](https://talonvoice.com/docs/reference/source.voice.mouse_grid_showing.talon.html),
   which also defines `drag from <a> to <b>`, `click at <a>`, `show menu for <a>` acting on the
   label).
2. *Labeled controls* — the incumbent "show numbers" ported into the open set:
   `show names [once]` / `show numbers [once]` → "Label accessible controls by name/number
   until one is selected", plus `show menu numbers` → "Label visible menu items by number", on
   both macOS and Windows contexts
   ([Talon default commands](https://talonvoice.com/docs/reference/voice-control.html)).

**How triggered.** Spoken (grid shown/hidden by phrase), or bound by the user. No keyboard
shortcut is part of the design; the whole point is hands-free.

**How chosen/numbered/ordered.** The community grid numbers pure geometry — nothing is chosen
from the UI tree; the grid has zero knowledge of elements ("courtesy of https://github.com/timo/"
header, and the drawing code only divides rects). Built-in labels.grid uses a spoken
`<labels.target>` list; labeled-controls labels come from the platform accessibility layer.

**Sync with screen changes.** The community grid syncs with nothing — it never touches elements,
so nothing goes stale except the magnified screenshot panel, which re-captures on demand
(`update_screenshot()`). It cannot click a "gone" button because it never targeted a button: it
clicks a coordinate, exactly like the mouse. Labels, by contrast, are labeled "until one is
selected" — transient by contract
([Talon default commands](https://talonvoice.com/docs/reference/voice-control.html)).

**Known failure modes.** 3-5 phrases per cold click (§above) is the tax of the grid-only model.
Clicking coordinates (xdotool-style) misses what AT-SPI activation would hit — the failure mode
the VS-41 GTK menu bug and the no-coordinates ruling in VS-24 exist to avoid. hamma (a community
mousegrid that swaps digit-narrowing for spoken cell codes) is named in the VS-48 brief, but its
canonical repository could not be resolved while writing this [INFERENCE — treat its
contribution as "letter-coded cells", already covered by Talon's built-in labels.grid]; design
claims above are sourced to Talon 1.0 docs and talonhub/community code, both opened.

### 2.4 GNOME / Orca — the adjacent designs (flat review, mouse review)

Not voice products, but the two GNOME designs that answer "what is on this screen, here" for
Linux, and they encode the cheapest sync strategy in this document.

**What is shown/spoken.** Orca Flat Review: "Orca's Flat Review feature allows you to spatially
review the contents, both text and widgets, of the active window ... treats the window as if it
were a two-dimensional sheet of text" — navigated by line/word/character/object, and "you can
perform a left-click or right-click on the object being reviewed"
([Orca flat review](https://help.gnome.org/orca/howto_flat_review.html)). Mouse Review: Orca
"presents the object under the mouse pointer", crossing window bounds
([Orca mouse review](https://help.gnome.org/orca/howto_mouse_review.html)).

**How triggered.** Keyboard-bound modes (Flat Review toggle; Mouse Review off by default
because "enabling Mouse Review causes Orca to listen for, and then process, all changes in the
position of the Mouse Pointer" — i.e. GNOME itself prices continuous pointer-tracking as too
expensive to ship on by default, same cost argument as §1.5).

**How chosen/ordered.** Flat review flattens the visible tree into spatial order — "it is
created when you first enter Flat Review and only contains those objects which are visible";
off-screen content is unreachable by design
([flat review](https://help.gnome.org/orca/howto_flat_review.html)).

**Sync with screen changes.** The honest-cheap model: "if the window's contents change of their
own accord, the Flat Review context will not automatically be updated. You can cause a new
context to be built by toggling Flat Review off and back on." Build-on-demand, visible-only,
no auto-refresh, explicit rebuild — exactly the semantics a linux-voice-access walk budget can afford
([flat review](https://help.gnome.org/orca/howto_flat_review.html)). Flat Review also cannot
coexist with focus tracking: moving focus kicks you out — precedent for a *mode* boundary
around a discoverability surface.

**Known failure modes.** Invisible (off-screen) content is invisible to the model; a11y-opaque
toolkits give a flat review that is as thin as their tree (documented generally by Orca's
requirement that apps support AT-SPI — [orca.gnome.org](https://orca.gnome.org/) front page).
GNOME's own status affordances (mic/camera indicators) confirm the division: the platform draws
ambient state; apps may only draw answers
([GNOME 45 notes](https://release.gnome.org/45/)). Note: a GNOME "pointer annotation" feature
as named in the VS-48 brief was not found in the official GNOME 45/47 release notes or GNOME
Help opened for this doc; the two Orca review modes above are the official adjacent designs
this document could source [INFERENCE that the brief meant pointer-location highlighting,
which is a Settings toggle, not a discoverability surface].

### 2.5 Browser find-by-text — Vimium (the web-native analogue, and VS-8's namesake)

**What is shown/spoken.** `f` / `F` ("open a link in the current tab / in a new tab"
([README](https://github.com/philc/vimium))) drops letter labels ("hints") on clickable
elements. There is no numbering-by-position by default: hint strings come from a configurable
character set, are generated in code, and are deliberately *shuffled* — "Shuffle the hints so
that they're scattered; hints starting with the same character and short hints of 1-character
length are spread out"
([link_hints.js](https://github.com/philc/vimium/blob/main/content_scripts/link_hints.js)).
The shuffle is anti-confusion engineering: adjacent elements never share a prefix.

**How chosen/ordered.** Only *visible and clickable* elements get hints, and the computed rect
is viewport-relative ("Returns an array of LocalHints if the element is visible and clickable,
and computes the rect which bounds this element in the viewport", same file). The document
below the fold is not hinted — the browser solves the hundreds-of-nodes problem by scoping to
the viewport at activation time, the same scoping Flat Review and VS-24.1 use.

**Find-by-text mode.** The second half of the analogue: "filter links by their text" mode
(`filterLinkHints`) — as the user types text, markers filter live
(`updateVisibleMarkers`, matching-prefix highlighting), survivors get renumbered by
`generateHintString(linkHintNumber++)`, then a digit selects
([link_hints.js](https://github.com/philc/vimium/blob/main/content_scripts/link_hints.js)).
This "type a word, then a number" cascade is the cheapest known pattern for hundreds→one, and
for linux-voice-access it maps onto a *spoken* word: say "what can I click" → name a substring → a
Windows-style number disambiguates the survivors (§3(c)). Vimium's find mode (`/` then n/N to
cycle matches, README) is the text-navigation twin.

**Sync.** Hints are a snapshot of the viewport at activation; the mode exits on click or
Escape (`exitOnEscape: true, exitOnClick: true` in the same file). Vimium does not chase
elements as the page scrolls; scroll-into-view on activation is handled at activation
(`reason === "Scroll."` → tell the scroller to scroll the element into view before acting).

### 2.6 Comparison table

| System / mode | Surface | Input cost to one click | Memory load (what you must hold) | Sync strategy vs screen change | Fit for AT-SPI + KWin-script linux-voice-access |
|---|---|---|---|---|---|
| macOS Voice Control — item numbers | Numbers beside each item (transient; or persistent via setting) | 1 phrase ("Click 12") | Number seen on screen — zero | OS-live (continuous mode); transient clears after command [docs silent on refresh internals] | High: same data we walk; needs a drawing surface (KWin script); per-frame truth unsourced |
| macOS Voice Control — grid | 7×4 numbered mesh, drill to 5×5 | 1-3 phrases (drill, then click) | Last-seen grid numbers | Pure geometry — never stale | Medium: geometry-only overlay is cheap; loses doAction (mouse click only) |
| Windows VA — number overlays | Numbered tags on actionable items, scopes (here/everywhere/on taskbar) | 1-2 phrases ("show numbers", "click 3") | Number seen on screen | Snapshot; auto-dismiss on any other input/command; re-ask | High: snapshot semantics match our per-utterance walk; dismissal-on-activation event we already receive |
| Windows VA — grid | 3×3 numbered tiles, re-drawn per step, chainable "mouse grid 3 2 4" | 1-5 phrases (chain mitigates) | Tile digits | Pure geometry | Medium: same as macOS grid; screenshot magnifier banned by decision-6 |
| Talon community mousegrid | 3×3 overlay, region narrowing, magnified panel after 2 steps | 3-5 phrases (or 1 chained) | Digit sequence held across glances | None — geometry only; coordinate click | Low-medium: zero element value added, coordinate clicks are exactly the reliability VS-24/VS-41 reject |
| Talon labeled controls (`show numbers/names`) | Number/name label per accessible control until one is selected | 2 phrases | Label seen | "Until one is selected" — transient | High: proves the model works outside OS-owned a11y; needs live a11y tree = what VS-24 now has |
| Orca Flat Review | Speech over a flattened visible-only copy of the window, line/word/object nav + click | Many keystroke steps (review-cursor walking) | Position in an invisible buffer | Build on demand, visible-only, NEVER auto-refresh, rebuild by toggle | High (as semantics): the one sync model a 1.5 s walk budget can pay for |
| Orca Mouse Review | Speech for object under pointer, any window | Passive (off by default — event cost) | None | Live per-pointer-move (priced too high to ship on) | Low: continuous event stream violates §1.5 |
| Vimium hints (incl. filter-by-text) | Letter chips on visible clickables; type word → survivors renumber | 1 key + word + 1 char | Chip text or typed word | Viewport snapshot at activation; exit on click/esc | High (as semantics): viewport scoping + shuffle + text→number cascade, all implementable on our tree |

## 3. Options for linux-voice-access, scored against §1

Scoring is coarse (fits / strains / violates) against the requirement paragraphs above.

### 3(a) Copy the numbered-overlay model ("show numbers" chips + "click 7")

Numbered chips drawn by the KWin script over the visible actionable nodes; say "click 7".

- Fits: name-free discovery (works on unnamed nodes by number alone); one-phrase activation;
  muscle memory identical to Windows VA and macOS. The number→node map is the resolver pool we
  already build for `describe()`.
- Strains: sync. Chips are drawn from one walk; every scroll, resize, or reflow moves the rects
  and no bus event says so (Gecko scroll moves rects silently). What breaks when stale: number
  7 lands on a different button — misclick by design, the worst possible failure for a voice
  mouse; number over nothing — user says "7", nothing fires. Mitigations all cost: continuous
  re-walk violates §1.5 outright; rect-change polling is screen analysis; so the honest design
  is Windows semantics — a *snapshot* overlay invalidated (auto-hidden) by the activation/title
  push we already receive from `main.js`, refreshed only on a spoken "show numbers", with
  activation-time validation (node still alive, rect still within chip tolerance, blocklist
  re-checked) refusing stale numbers instead of firing them.
- Also strains: kcalc-style 30 % rect coverage means some nodes cannot get chips at all — they
  stay name-only (§1.6), same as Windows directing un-numbered items to the grid.
- Cards: absorbs VS-8 (its endgame realized), promotes VS-8.2 to its implementation vehicle
  (rect coverage + generated-label spike is exactly VS-8.2's go/no-go), supersedes the 2026-11-02
  grid rejection only in chip form (VS-8 AC #1 requires the DESIGN.md reopening ruling anyway).
  VS-8.1 stays parked (browser content is covered — same reasoning as its 2026-11-28 note).

### 3(b) Copy the grid model (A/B/C... then number, lower sync cost)

Letter/number mesh (Windows 3×3 or macOS 7×4), geometry only; the click is a synthesized click
at a cell center (delivery today: xdotool click / KWin; no AT-SPI target).

- Fits: zero sync — geometry never goes stale (§2.3); trivially drawable by the KWin script;
  works on opaque toolkits (Electron, GTK3 menus) where chips cannot.
- Violates for the *primary* lane: click-by-coordinate is the mechanism VS-24 explicitly lists
  as a non-goal and VS-41 proves untrustworthy (menu items with no Action are hit-or-miss);
  the screenshot-magnifier that makes deep drilling legable is banned (decision-6); cost per
  cold click is 3-5 phrases (§2.3) against our ~1 s ASR latency each. 2026-11-02 rejected grids
  as slow; the 2026-11-23 VS-8 ruling kept grids "a disfavored implementation" while wanting
  hints — this option re-litigates a settled preference for a mechanism we cannot make
  reliable.
- Verdict: not a primary model; keep as the documented fallback for name-free regions, i.e.
  what Windows/macOS use it for.
- Cards: touches VS-8 only as its rejected half; no card absorbed.

### 3(c) Speech-first hierarchical answer (improve today's list, no overlay)

"What can I click" answers by voice (spd-say) and lands details in the terminal as today:
"I see 41 clickable in Dolphin: 9 buttons, 12 links, 20 menu items. On screen: 14 — say 'more'
for the rest, or name one." Grouping by role (ROLE_WORDS already exist, `atspi.py:243`),
on-screen-first ordering (VS-24.1's rect-in-viewport score), viewport scoping (Flat Review /
Vimium precedent), a count + paging model (Windows "What can I say" and macOS "Show commands"
both prove context-limited lists are the incumbent answer for *commands*, §2.1/2.2), and the
Windows ambiguity micro-flow: when a spoken name matches several, speak "which one — 1 Save to
Disk, 2 Save as..." and accept the digit (§2.2) instead of today's 3-line text dump
(`executors.py:334,410+`).

- Fits: every requirement paragraph in §1 with no new surface — voice output exists; terminal
  stays as a detail journal, not the sole surface (its answers become spoken summaries); no
  drawing, so both-stack rule is met for free (§1.4); one walk per utterance — exactly the
  Orca semantics our budget affords (§1.5); numbers never stale, because no geometry is on
  screen.
- Strains: hearing 14 names in order is real memory load (the review-cursor problem, §2.4) —
  mitigated by counts-first hierarchy (only the chosen branch is spoken) and by the fact the
  owner has *eyes* — the on-screen-first ordering puts candidates where the user can read them
  off the screen and speak one, which is the whole VS-24.1 insight turned into the answer
  format.
- Cards: realizes VS-24.1 as its ranking core (VS-24.1 stays valid, gets absorbed in spirit);
  the ambiguity-numbering is new scope (proposed card §4); improves `describe()`/grammar only.

### 3(d) Hybrid: (c) by default + explicit "show numbers" overlay = VS-8.2 promoted

Default answer is (c). On demand — spoken "show numbers" (optionally "show numbers here"
scope, Windows grammar precedent) — the KWin script draws numbered chips for the visible,
rect-bearing, non-blocklisted pool from the same walk, and "click 7" activates via doAction.
Overlay lifetime: snapshot, auto-hidden by activation change (event already exists) and by any
successful command (Windows dismissal semantics), explicit re-show refreshes.

- Fits: this is precisely the two-tier architecture both incumbents converged on — names/list
  first, opt-in numbers second, geometry fallback last (§2.1 "name isn't apparent", §2.2 "does
  not have a numbered label... use the grid"). Cost is paid only when used; the voice-first path
  satisfies headless/eyes-down use; the chip path satisfies the eyes-on case the owner actually
  lives in (§1.2). Sync handled by dismissal semantics that need zero continuous work (§1.5).
- Strains: everything in 3(a)'s overlay column still has to be built and spiked — but scoped
  and optional.
- Cards: (c)'s cards + VS-8.2 (promoted to the chip implementation, still gated on its own
  rect-coverage spike) + VS-8 closed as "superseded by VS-48 path". VS-26 (overview tiles)
  unaffected (KWin script can't draw there). VS-45 (document allowance) is a dependency for
  chip coverage in browsers: chrome-first ordering already documented at `atspi.py:99-107`.

### 3(e) Terminal-console improvements only (baseline, honest)

Better `describe()` output: paging ("1-15 of 481, say 'next'"), role grouping, on-screen-first
ordering — no voice answer, no overlay.

- Honest failure: this is the surface the owner just rejected (VS-48 story: "only appears in
  the terminal — hard to use"). It fixes the list's content, not its location, and fails §1.2
  outright. It also leaves the ambiguity storms and off-screen-name problems (§1.1) solvable
  only by reading.
- Value: it is exactly the *internal* work every other option needs (the ranked, grouped pool),
  so it appears here as the first phase of (c)/(d), never as a destination.
- Cards: subsumed by §4's first card; nothing else.

## 4. Recommendation

**Primary: (d) — speech-first hierarchy as the default answer, with an explicit, dismissed-on-
change "show numbers" chip overlay as the opt-in tier (VS-8.2 promoted into its role).**

Why: it is the only option that matches the incumbents where they agree (names/list first —
macOS, Windows, Vimium filter mode; snapshot-not-live overlays — Windows dismissal, Orca
build-on-demand; viewport/visible-only scoping — Vimium, Flat Review) and the only one that
respects every hard linux-voice-access constraint: no continuous analysis against the 1.5 s walk budget
(§1.5), both-stack safety (the voice tier is stack-free; the overlay tier is the one
per-stack-gated piece, §1.4), the owner's on-screen bar (an answer to a question, not status,
§1.2), and doAction reliability instead of coordinate clicks (the failure that disqualifies
3(b)). The overlay is earned by demand and dies on any activation change, so staleness becomes
a visible "the overlay went away; say show numbers", never a silent misclick — with
activation-time validation as the backstop.

Phasing (each step independently useful):

1. **Rank + group + page** the resolver/list output (VS-24.1's ranking, role-grouped counts,
   on-screen-first, viewport scoping). No new surface. This is today's terminal list made
   truthful — and the pool every later tier draws from.
2. **Voice-first answer + spoken-number disambiguation**: counts-first spoken summary with
   paging, and the Windows ambiguity micro-flow for multi-match names and for "what can I
   click" follow-ups ("name one", "more").
3. **Chip overlay spike** (VS-8.2's go/no-go, unchanged): rect coverage + generated labels in
   Kate/Dolphin/Firefox/Electron, then KWin-script drawing of the snapshot chip layer with
   dismissal-on-activation and activation-time validation. If the spike says rects are too
   thin outside browsers, ship tiers 1-2 and revisit.
4. (Deferred, not recommended to card yet) geometry fallback for opaque regions — 3(b) — only
   if tiers 1-3 leave whole apps unreachable.

### Proposed cards (owner approval required — do not create)

| Proposed card | Title (draft) | Priority | Milestone | Absorbs / affects |
|---|---|---|---|---|
| P1 | Rank on-screen candidates first + role-grouped, viewport-scoped list with counts and paging | high | m-5 (high-atspi-hints) | Absorbs VS-24.1; rewrites `describe()`/list executor |
| P2 | Speech-first "what can I click" answer + spoken-number disambiguation for multi-match names | high | m-5 | New; builds on P1; extends VS-24 lane |
| P3 | "Show numbers" chip overlay via KWin script: snapshot semantics, dismissal-on-activation, activation-time validation (starts as VS-8.2 spike, then build) | medium | m-5 | Promotes VS-8.2; closes VS-8 as superseded; depends on P1, VS-45 |
| P4 | Firefox chrome-branch walk (document allowance engagement) — restate VS-45 with overlay-readiness acceptance | high | m-5 | = VS-45 (already exists; card it only as scope edit) |
| P5 (park) | Geometry grid fallback for a11y-opaque regions | low | PARKED | VS-8's rejected-grid lane, only if P3 spike disappoints |

VS-8.1 stays parked (unchanged 2026-11-28 reasoning). If the owner approves this path, VS-48
closes against this document plus a `backlog decision create` record (DOD #3);
the 2026-11-02 grid-ruling disposition stays as recorded (VS-8 AC #1).

## 5. Sources

Incumbent systems — every URL opened 2026-11-28:

- Apple, Use item number and grid overlays with Voice Control on Mac —
  https://support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08/13.0/mac/13.0
- Apple, Use Voice Control commands to interact with your Mac —
  https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/14.0/mac/14.0
- Microsoft, Use voice to interact with items on the screen (Voice Access) —
  https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-voice-to-interact-with-items-on-the-screen
- Microsoft, Use the mouse with voice (Voice Access grid overlay) —
  https://support.microsoft.com/en-us/accessibility/windows/voice-access/use-the-mouse-with-voice
- Microsoft, Voice access command list —
  https://support.microsoft.com/en-us/accessibility/windows/voice-access/voice-access-command-list
- Talon, Default commands reference (mouse grid, labeled controls, control labels) —
  https://talonvoice.com/docs/reference/voice-control.html
- Talon docs, mouse_grid.talon / mouse_grid_showing.talon sources —
  https://talonvoice.com/docs/reference/source.voice.mouse_grid.talon.html ,
  https://talonvoice.com/docs/reference/source.voice.mouse_grid_showing.talon.html
- talonhub/community, core/mouse_grid/mouse_grid.py —
  https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid.py
  (mouse_grid_always.talon read from the same repo)
- GNOME, Orca Flat Review — https://help.gnome.org/orca/howto_flat_review.html
- GNOME, Orca Mouse Review — https://help.gnome.org/orca/howto_mouse_review.html
- GNOME, Orca front page (AT-SPI requirement) — https://orca.gnome.org/
- GNOME, Introducing GNOME 45 (mic/camera indicator precedent) — https://release.gnome.org/45/
- GNOME, Introducing GNOME 47 (no pointer-annotation feature found) — https://release.gnome.org/47/
- GNOME Help, Accessibility index — https://help.gnome.org/gnome-help/a11y.html
- philc/vimium, README (f/F, find mode) — https://github.com/philc/vimium
- philc/vimium, content_scripts/link_hints.js —
  https://github.com/philc/vimium/blob/main/content_scripts/link_hints.js
- philc/vimium command docs — https://vimium.github.io/commands/
- Orca, Mouse Review secondary mirror consulted during search only (not relied on):
  https://gnome.pages.gitlab.gnome.org/orca/help/gl/howto_mouse_review.html

linux-voice-access ground truth (read while writing):

- `src/linux_voice_access/atspi.py` (WALK_CAP/_CAP_DOCUMENT 97-110; aliases 225-241; blocklist ~711;
  ladder 855-935; visibility gate/_GateCount 1069-1100; interactive() 1552+; describe()
  2131-2143), `src/linux_voice_access/executors.py:329-410` (_LIST_LIMIT=15, _AMBIGUITY_SHOWN=3),
  `src/linux_voice_access/kwinscript.py` + `src/linux_voice_access/kwin_script/main.js` (VS-36 pattern),
  `docs/DESIGN.md` (grid rejection 2026-11-02; decision-9 both-stacks rule; decision-10
  coverage; safety invariants), `grammar/commands.toml:418-431`,
  `backlog/tasks/vs-48*`, `vs-8*`, `vs-8.1*`, `vs-8.2*`, `vs-24*`, `vs-24.1*`, `vs-25*`,
  `vs-26*`, `vs-41*`, `vs-45*`, `backlog/decisions/decision-6*`, `decision-9*`, `decision-10*`.
