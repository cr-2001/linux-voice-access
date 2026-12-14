---
id: VS-88
title: >-
  Mode-state toast: on-screen card for mode switches, arm/disarm, startup and
  mic failure
status: Done
assignee: []
created_date: '2026-12-13T20:33:00Z'
updated_date: '2026-12-13T21:54:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: task
ordinal: 312000
---

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Saying 'command mode' / 'default mode' / 'dictation mode' from any mode draws that mode's card (heading + behavior line, mic glyph unslashed) over the current content within ~2 s of the switch
- [x] #2 Arming the mic draws 'Listening / Press again to stop'; disarming draws the one-line 'Microphone off' with a slash across the mic glyph; both self-hide after ~1.2 s
- [x] #3 A daemon start draws 'voicectl ready / <Mode> mode' once, glyph slashed iff the mic is disarmed
- [x] #4 A recorder that dies before its first frame draws 'Microphone unavailable / check the input device' beside the existing log lane; a second failure within 30 s shows no new card
- [x] #5 The card takes no focus and no click, and the same seven payloads render under kwin_wayland and kwin_x11 (b21_mode_toast PASS both stacks)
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
Owner 2026-12-13: mode-switch toast approved as UX fix for 'no visual mode indicator'. Design mock-up rendered on the wayland guest in the VS-81 Breeze dialog language (430px card, mic glyph, light+dark palettes) - approved, no color coding.
Scope agreed: seven events on one surface - three mode switches, arm/disarm echo, startup ready, mic failure (30s throttle). OUT: per-utterance feedback, command-mode first-refusal hint (needs throttle policy, later decision).
Plan: new op toast on the overlay helper pipe; ModeToast.qml embedded in both stack windows; daemon-side gate owns all timers (ConfirmGate idiom); static payloads only.

Stock-Plasma OSD alternative evaluated and REJECTED by owner 2026-12-13: org.kde.osdService showText works on the stack (guest-proven, no notification pop-ups) but one text line, global-only hold, fixed pill shape, plasmashell dependency - fails the confirm-panel design language. Follow-up candidate, NOT this card: use showText as fallback channel for the mic-failure toast when the overlay helper is dead.

Real-daemon pilot, wayland + x11, 2026-12-13: every one of the seven cards confirmed by a QMP framebuffer screenshot, not just a log line (bench/results/vs88-pilot-2026-12-13.md). Scripted b21_mode_toast PASS both stacks (e2e-runs/b21_mode_toast-20261213T213347 wayland, -213408 x11): the x11 pixel leg measured the card's exact footprint, 428x98 screen-centered.

Two bugs only a screenshot could catch, both fixed and pinned by needles in tests/test_overlay_qt.py. A manually restarted NumberAnimation left the card permanently at opacity 0 while visible, geometry and every binding said it was shown - no QML error, helper answered ok, nothing on screen; the fade is now one implicit Behavior and imperative opacity writes are banned. A Canvas repaint armed on the payload swap raced binding propagation and once drew the unslashed mic under "Microphone off"; the repaint now arms on "muted", the state it reads.

Test-audio finding: a true-zero silent wav IS the dead-input shape (peak 0/32767), so the session-end audit fires the failure card on every leg and its 30 s throttle swallows the failure leg's own card; b21 runs its normal legs on a peak-1 wobble wav. Also: the shim exits 0 on SIGTERM like the real pw-record, so killing a live recorder is a clean mid-session EOF with no failure lane - the deterministic lane is a recorder that dies before its first frame.

FINAL SUMMARY (branch vs-88-mode-toast, awaiting owner merge word; the branch also carries the six VS-4.4 commits — one merge brings both):
- Surface: scripts/ModeToast.qml (Breeze card in the confirm panel's language, mic glyph + slash, implicit Behavior fade, no color coding) embedded in overlay_hints.qml + overlay_panel.qml; new `toast` op + context property on the overlay helper pipe (overlay_qt.py, overlay_helper.py show_toast/hide_toast).
- Gate: src/voicectl/toast.py — seven fixed payloads, daemon-owned holds (2.0/1.2/3.0 s), replacement-nonce timers, 30 s failure throttle, dead-helper fire-and-forget; hooks the press/release transitions, the on_mode wrapper, startup, and ONLY the existing failure lanes.
- Log witness: `overlay toast shown: <heading>` (static strings only).
- Docs: DESIGN §Mode-state toast + changelog; pilot bench/results/vs88-pilot-2026-12-13.md; scenario b21_mode_toast PASS wayland 213347 / x11 213408.
Commits: 98fd84c core, f1e02d0 daemon, 94a6458 units, 0c23dc3 fade+glyph fixes, 68e0fae log heading, 3a8a629 b21, 64a8da9 docs/record (+ this board commit).

Owner-host fix (2026-12-13, pre-merge): every card showed the SLASHED mic on the real machine - the Canvas glyph's repaint REQUEST is lost by the real-GPU compositor (software-GL guests never lost it, so the pilot passed with the bug). Final design: the toast has no Canvas; glyph = bound Rectangles, slash = Rectangle with visible bound to muted; onPaint/requestPaint banned by the contract test. Four-frame real-daemon retest (slashed/plain/slashed/plain) + b21 PASS both stacks (214620/214641). Pilot record + DESIGN changelog updated.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Mode-state toast: Breeze card in the confirmation panel's language names the seven mode/mic state changes on screen (three mode switches 2.0 s, Listening + Microphone off 1.2 s with slashed mic glyph, ready 2.0 s, Microphone unavailable 3.0 s with 30 s throttle through existing failure lanes). Daemon owns every hold (src/voicectl/toast.py); QML only fades in; bound-Rectangle glyph so no repaint can go stale; no color coding, focus or clicks. b21_mode_toast PASS kwin_wayland + kwin_x11 (e2e-runs 214620/214641); every card screenshot-verified; glyph cycle confirmed on the owner's host after the bound-glyph fix. Merged to main as squash commit abc5b03.
<!-- SECTION:FINAL_SUMMARY:END -->
