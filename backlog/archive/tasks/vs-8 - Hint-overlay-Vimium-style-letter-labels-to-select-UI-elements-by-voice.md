---
id: VS-8
title: >-
  Hint overlay: voice element selection via 'show numbers' / 'show names' label
  modes
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-09T03:35:00Z'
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
- [x] #1 Owner ruling line exists in the repo DESIGN.md changelog recording the reopen (2026-11-02 rejection superseded)
- [x] #2 Both lanes scoped in subtasks with go/no-go evidence before any overlay code is written
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
Spike GO (VS-8.2), decisions 21+22 recorded. Desktop lane only; VS-8.1 stays Blocked. Contract written by integrator first (src/voicectl/hints.py pure core + src/voicectl/overlay_helper.py client protocol), then two parallel work packages with disjoint files, then integration. 1) hints core (pure, unit-tested): number-word generator 1-999 shared by labels+lookup; spoken_number normalizer (digits branch, a/an->one, drop and, refuse-never-guess); build_tags from interactive+with_rect rows (drop zero-position menu ghosts, dedupe identical/nested rects keeping the actionable ancestor, clamp rects to window visible box, drop off-viewport, walk-order numbering, cap from [hints] config, greedy chip de-overlap offsets); both modes: numbers + names (names mode = same pipeline, label text = accessible name, activation rides the existing named-click resolve). 2) overlay_qt process (agent-1, files scripts/overlay_qt.py + qml + tests/test_overlay_qt.py): persistent JSON-lines server (show/hide/quit) over the VS-8.2 QML pattern (full-output transparent, WindowTransparentForInput, keyboardInteractivity None), one surface per output, model replaces without restart. 3) daemon wiring (agent-2, files daemon.py/executors.py/grammar map+SHA256SUMS/tests): commands show numbers, show names, hide numbers -> atspi executor targets; click arg resolution = spoken_number lookup in active hint session FIRST, else today's name resolve; session holds walked node ids in the atspi host (stale refusal is the guard); auto-dismiss on focus/activation change (existing kwinscript events) and after successful activation; Wayland stack gate (X11 answers not-available-on-X11-yet); tag text never logged (privacy invariant), counts only. 4) integration + tests green (owner commits). 5) guest pilot with real daemon (show numbers -> chips -> click variants -> dismiss) BEFORE scripting e2e; bench: number-word decode accuracy curve + check_map_vocab run for new phrases -> bench artifact; DESIGN.md + board final.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research: overlay design inputs - item-names overlay (getAccessibleName rendering), persistent+fade-after-idle mode (absent from VA AND Talon - genuinely ours to copy), 7x4 grid with unframed-leaf bare-number rule, near-miss 'Suggested Commands' panel (completes HS-155).

OWNER ELEVATION 2026-12-01: 'what can I click' must SHOW its answer (pop-up or labels) — raised to High with VS-57/58/68. Reference behavior researched (both vendors, official docs): NEITHER ships a text list as the answer. Windows Voice Access: 'show numbers' numbers every interactable item on screen ('here'/'everywhere'/'on taskbar' scopes); ambiguity also rides numbered labels on the candidates; grid overlay is the fallback for unnamed regions. macOS Voice Control: 'Show numbers' AND 'Show names' label each onscreen item in place (say the number/name to act; 'Hide ...' off); 'Show grid' drills down by number; only COMMAND HELP ('Show commands') is a text window. CONSEQUENCE FOR DESIGN: the overlay IS the answer surface for discoverability; the VS-57 panel carries counts/status/confirmation instead of name lists. Scheme recommendation (pending owner nod): NUMBERS not letters — Windows+macOS parity, matches the VS-58 ambiguity grammar ('click 12'), avoids a second vocabulary; letters (Vimium habit) would fork the command surface. The macOS 'show names' mode maps straight onto our known UX gap (users cannot see accessible names — VS-24 notes 2026-11-28): a names-mode is the natural second display.

OWNER RULING 2026-12-01 (scheme): LETTERS DEPRECATED — digit words transcribe consistently, letter words (Vimium-style 'a/alpha') do not (STT vocabulary collisions). Adopt the macOS Voice Control model: BOTH 'show numbers' AND 'show names' overlay modes, toggled by voice, dismissed by voice/hit. Title's 'letter labels' is superseded by this ruling.

Owner rulings 2026-12-08 recorded as decision-22 (chips not grid; legibility is not the tag-count cap, ASR accuracy is; spoken-number folding of a/and/digits; coordinate clicks NOT planned). Label-specific engineering folded into plan step 1 (dedupe, clamp, de-overlap) and step 3 (dismissal, per-output, privacy). Pop-up re-show policy after an activation is an open UX question for the pilot.

Implementation 2026-12-08 (uncommitted, for owner test): hints.py + overlay_helper.py committed at bd939b9;
overlay_qt.py/overlay_hints.qml + daemon lane (show numbers/show names/hide numbers + click-by-number, focus-change dismiss, X11 gate) in working tree.
Unit suites green (9 files incl. test_hint_session). REAL-DAEMON PILOT PASS on wayland guest: show numbers tagged 6/17 firefox
elements, chips drawn by production overlay (screenshots), 'click two'/'click three' fired the exact page tab via switch — BETA page
came up and chips cleared; show names labels legible (chips grow); hide numbers clears; 'click blue' without session keeps today's name
refusal. Guest grim broken (no screencopy) — spectacle fallback used, mirrors probes.screenshot.
BENCH: bench/results/vs8-number-decode-2026-12-08.md — the production command gate is vosk restricted decode (daemon.py:1957);
spoken one..ten decode 10/10, eleven..forty 0/30 with DANGEROUS truncations (eighteen->eight, thirty one->one). Cap >10 needs an owner
ruling (three options in the artifact). check_map_vocab: 74/74 phrases in vocabulary incl. the 4 new ones.

2026-12-09 chips-misplacement fix (commit 5a17069): kwin_wayland Gecko reports element rects against a STALE frame origin (probe: constant 45,44; move-immune), so a mid-screen Firefox's chips formed an L at the screen top-left. Fix: main.js pushes clientGeometry (SetGeometry) on activation and on move/resize; the walk hands the picked frame's AT-SPI box to the executor; show_numbers/show_names shift rects by client origin minus frame box origin (kwin_x11: delta 0, no-op). The picked frame's box also clamps tags ('visible-box' log + trace rects counts) so elements of other windows stop stealing numbers, and the hidden-menubar ghost skip follows the box top, not screen y 0. Guest proof (VM, kwin_wayland Firefox): chips over the window at three placements, SetGeometry re-push followed a windowmove; screenshots debug-captures/coord-probe2-*.png. kdotool windowstate MAXIMIZED is a no-op under kwin_wayland - the maximize case must be re-run on the host (Meta+Up). kscreenlocker auto-lock disabled on the VM for capture stability.

Closed on owner verification 2026-12-09 (host 4K@125% kwin_wayland: 'I tested it and it actually works'). Final geometry fixes: commits 6a71c0c (float QRectF parse; round shifted rects before the integer-only overlay wire; re-push client geometry on EVERY activation — w.id undefined on Fedora KWin silently froze the daemon on the launch-terminal origin) + 18b8a28 (walk cap 40 -> 999 = spoken-number table ceiling, owner ruling same day). Merged to main (fast-forward, branch feature/vs8-hint-overlay). VM proof chain at scale 1.25 incl. first-ever reproduction of the stale-push bug before the fix. Follow-ups recorded, not blocking: chip pile-up on dense columns (placement strategy), SIGINT traceback at helper-child stop, no scripted both-stack hint e2e yet.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T02:45:00Z

---

decision-12 (2026-11-28): this story's LETTER-label framing is superseded - the desktop lane (VS-8.2) retargeted to NUMBER tags (voice acoustics; Windows/macOS parity). The overlay endgame itself lives on through VS-8.2 + VS-59; status left open for the owner.

---

created: 2026-12-08T23:41:00Z

---

Overlay no-paint fix, 2026-12-08 late. Three stacked bugs, each proven on the pilot guest with pixel captures. (1) 'chips' context property registered AFTER qml_engine.load(): a 'model: chips' binding that raises ReferenceError at instantiation is never re-armed, so show() answered ok over an unpainted surface (owner host stderr: overlay_hints.qml:42 ReferenceError: chips is not defined). main() now registers setContextProperty('chips', []) BEFORE load. (2) The intermediate declared-root-property + setProperty design is dead on the paint path: guest probe shows the property updates and read-back is correct while zero delegates paint - reverted to the context route. (3) The helper loop blocked on stdin readline() outside app.exec(), starving the QSG render thread: first show painted nothing until a second show. Now QSocketNotifier on stdin + app.exec(). Added repaintTick tint rect forcing whole-surface damage (software-GL stacks ghost moved/removed chips otherwise). Pristine-session guest run: first show paints all six chips pixel-exact, hide clears, re-show clean, no ghosts. test_overlay_qt.py + test_hint_session.py ALL CHECKS PASSED; new regression tests t_chips_defined_before_qml_load, t_stdin_rides_the_qt_event_loop, t_qt_engine_paints_through_the_context. Awaiting owner ./run-debug retest under kwin_wayland.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
show numbers / show names draw digit-tagged chips on the focused window's clickables via the Python layer-shell helper (decision-21); click <number> fires the tagged element; focus change or hide numbers dismisses. Root-caused and fixed the final Wayland geometry defects (fractional KWin pushes, integer-wire boundary, activation-push dropout). Merged to main 18b8a28. VS-8.1 (browser hints lane) remains a separate open lane under this card.
<!-- SECTION:FINAL_SUMMARY:END -->
