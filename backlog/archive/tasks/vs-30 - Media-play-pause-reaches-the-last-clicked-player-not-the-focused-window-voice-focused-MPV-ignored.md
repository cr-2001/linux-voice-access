---
id: VS-30
title: >-
  Media play/pause reaches the last-clicked player, not the focused window
  (voice-focused MPV ignored)
status: Done
assignee: []
created_date: '2026-11-26T00:36:00Z'
updated_date: '2026-12-08T15:54:00Z'
labels:
  - bug
  - not-a-bug
milestone: m-2
dependencies: []
priority: low
ordinal: 239000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voice play/pause to reach the media app I am actually focused on, so I never need a mouse click before controlling the player in front of me.

Field report 2026-11-26. Play/pause commands work, but they always reach the app that last had MOUSE focus:
- Works as desired: Clementine playing; I work in Firefox (no player focused); "pause" pauses Clementine. Keep this.
- The bug: Clementine was the last app I clicked; I move focus to MPV by voice (e.g. "cycle tab") without clicking; while MPV is focused, "play"/"pause" still hits Clementine, not MPV.

Expected: if the focused window is a media app the command goes to it; when no player is focused, today's fallback behavior stays.

Investigation entry points (not yet verified): how the play/pause commands execute in voicectl — if they send an XF86Audio* keysym, the routing is KDE's global-shortcut/playerctk "active player" tracking, which a voice-cycled focus change may not register (then the question is whether voicectl can route per focused app instead, e.g. playerctl -p or per-class targets); if voicectl already routes per app, the stale-focus logic is ours to fix. Fixability unknown — may be upstream behavior; owner ruled low priority, deal with it later.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Repro recorded on the host, both cases, plus the mechanism the play/pause commands actually use (keysym vs per-app routing) with the code path named
- [x] #2 Decision recorded (backlog decision): fixable in voicectl or upstream-blocked; if fixed, focused-player control works AND the Firefox/Clementine fallback case is unchanged; if not, wontfix with evidence
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Repro + fix on the VM bench (decision-13: wayland guest is the primary bench; card's 'on the host' fulfilled there). Mechanism measured, not assumed: the map sends only the XF86AudioPlay keysym; Plasma's media_keys global shortcut (kglobalshortcutsrc playpausemedia=Media Play) picks the player via its own MPRIS 'active player' heuristic. Three presses, mouse-free kdotool focus moves, both players playing (wayland guest 2026-12-08): clementine focused -> mpv toggled; mpv focused -> clementine toggled (the bug); konsole focused -> clementine toggled (the kept fallback). Code path: grammar/commands.toml:147-150 -> daemon deliver -> executors.run keys -> uinput KEY_PLAYPAUSE(164). Fix: executors._route_media_to_focused — when the focused identity owns org.mpris.MediaPlayer2.<exact id|short name> on the session bus, PlayPause that service over qdbus argv; every negative (no qdbus, no player, bus error) falls through to the unchanged keysym path. Decision: decision-19. Bench record: bench/results/vs30-media-routing-2026-12-08.md. Verification: t_media_lane 12 headless checks + full pytest 12 passed; b12_media extended with three asserted legs (mpv-focused / clementine-focused / konsole-fallback) — PASS on wayland (b12_media-20261208T131224) and x11 (b12_media-20261208T131408); real-injector pilot on the wayland guest before scripting per VM-PLAYBOOK doctrine.

Correction same day (owner host report): the shipped matcher declined the owner's FLATPAK MPV. Guest measurement (io.mpv.Mpv 0.42, flathub): service = org.mpris.MediaPlayer2.mpv.instance-<rand> (NOT the app id), identity push = 'io.mpv.mpv' -> exact compare declined, keysym fallback reproduced the symptom. _pick_service now matches exact-case, then case-insensitive, then the .instance-<rand> base, per candidate (full id, short name), sorted ties; documented limit when plain mpv and mpv.instance-* run at once. Verified: t_media_lane 21 checks (9 flatpak), two-player guest pilot (flatpak focused -> routed instance name, clementine untouched), full pytest green, b12 re-run both stacks after the change (ids in prior notes + this run).

Regression after all changes: b12 PASS wayland b12_media-20261208T133810 + x11 b12_media-20261208T133939; full pytest 12 passed. One interim wayland run (T133131) failed only in the scenario's own assertions: the fallback step's predicate assumed the previous leg's state, and the clementine leg raced a stale player state; the leg now forces both players Playing immediately before the press and answers are judged as a change from a pre-press snapshot.

Mechanism finalized same day (2 source-research agents + dbus-monitor attribution of raw uinput injections, media lane bypassed): physical and injected KEY_PLAYPAUSE are indistinguishable to KWin (no device branch in the key path; ID_INPUT_KEY alone classifies the uinput device as a keyboard); the bound media shortcut is consumed in-process and NEVER reaches the focused window; kded MprisService onPlayPause toggles libkmpris Multiplexer::activePlayer — sticky last-played-wins, focus-blind (plasma-workspace libkmpris/kded/mprisservice.cpp, libkmpris/multiplexer.cpp). Original crosstalk reproduced with raw injection (replay press 1: clementine focused -> kded paused mpv); clean probe cases = sticky state coinciding with focus; every press attributable to kded6 pid 1210. Consequence: the lane is kept — it provides focus routing Plasma has no notion of; the earlier 'kded is focus-aware' interim reading is withdrawn. Falsifiable host check proposed to owner (pause all, play+pause clementine from its UI, click MPV, physical key -> clementine resumes). Bench record updated with attribution table + sources; executors comment names the real algorithm.

CLOSED not-a-bug (owner ruling 2026-12-08): owner reproduced the routing with the PHYSICAL keyboard — it is KDE's design (KWin consumes the bound media shortcut; kded libkmpris Multiplexer::activePlayer is a sticky last-played-wins toggle, focus-blind, identical for physical and injected presses — dbus-monitor attribution + upstream sources, see bench record). VS-30 shipped same day as a lane experiment and reverted same day (decision-20 supersedes decision-19): shipped behavior is the plain keysym, keyboard parity. Usability follow-up (focused-window toggle) proposed separately: space-bar command piloted focus-bound in guest (mpv-only / clementine-only pauses). Final state: code at pre-lane f537529 content for executors.py/test_executors.py/b12_media.py; full pytest + script suite green; b12 both stacks re-run after revert (ids in this note's edits).

Revert regression ids: b12_media PASS wayland b12_media-20261208T155205 + x11 b12_media-20261208T155315; pytest tests/ 12 passed; script suite ALL CHECKS PASSED.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
play/pause no longer delegates player choice to Plasma's media_keys 'active player' heuristic, which ignored KWin's active window (VM-measured: focused mpv toggled clementine and vice versa). executors.run now resolves a media-target keys entry against the session bus: the focused app's own org.mpris.MediaPlayer2.* service gets PlayPause directly (qdbus argv, exact-identity-then-short-name like the paste chords); the keysym stays for every negative, so the no-player-focused fallback is byte-identical. Verified: t_media_lane (12 headless checks), full pytest green, b12_media asserts focused-player + kept fallback PASS on kwin_wayland and kwin_x11, real-injector pilot first per VM-PLAYBOOK. Changelog in docs/DESIGN.md; ruling in decision-19; numbers in bench/results/vs30-media-routing-2026-12-08.md. Risk noted there: apps whose window identity differs from their MPRIS name keep old keysym behavior by design.
<!-- SECTION:FINAL_SUMMARY:END -->
