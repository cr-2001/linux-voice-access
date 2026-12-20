---
id: VS-74
title: >-
  On-screen status/caption strip: capture state, last transcript, and named
  refusals visible on the desktop
status: Done
assignee: []
created_date: '2026-12-10T19:39:00Z'
updated_date: '2026-12-20T21:26:00Z'
labels: []
milestone: m-2
dependencies: []
priority: high
type: feature
ordinal: 298000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want a persistent on-screen strip showing that the mic is live and what the engine just heard, so that I can verify capture state and misheard utterances at a glance without opening the app to see what landed there. Windows Voice Access parity gap (owner request 2026-12-10): Voice Access shows a top bar with listening/sleep state and dictation caption previews; voicectl today signals state only via the tray icon, spd-say, and notifications — no transcript is ever displayed, so a mishear stays invisible until it pastes. Today the paste-gate refusal reasons surface only as stderr lines (VS-7). Mechanisms that exist: the decision-21 layer-shell PySide6 chip-overlay helper (display-only, both-flag behavior measured on Wayland), and decision-11 harvested voxtype's `status --follow` JSON line for external panels as adopted-for-consideration (never implemented). Live streaming previews stay deferred with B4 (parakeet-unified-en is a non-streaming export) — this card covers the post-utterance caption shape that works without streaming. OWNER STEERING NOTE (2026-12-10): before building, look at making this a real DE integration — e.g. a Plasma Shell (plasmasmart/plasmoid) tray or panel item talking to the daemon over D-Bus — rather than only a standalone layer-shell strip; the card must answer which is the primary implementation on both stacks. Privacy: on-screen transcripts are never persisted (display stays in memory), but they become screenshot- and shoulder-surfing-visible; that exposure change is the owner's to accept explicitly, not assumed.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 The strip shows live capture state matching the tray indicator, updating within one second of any toggle, on kwin_wayland and kwin_x11 (or per-stack implementations behind a stack gate named in the recorded decision)
- [ ] #2 After each finished utterance the strip shows its transcript caption for a configurable duration, held only in process memory; after expiry nothing remains on disk
- [ ] #3 With paste_gate=block, a refused paste surfaces its named refusal reason on the strip
- [ ] #4 A recorded decision compares DE-integrated placement (Plasma plasmoid/tray/panel item over the daemon D-Bus surface) against a standalone layer-shell strip — D-Bus access, both-stack viability, install footprint, maintenance — and the owner picks the primary; the chip overlays reuse-or-not is settled in the same record
- [ ] #5 A recorded owner ruling explicitly accepts transcript visibility in screenshots and shoulder-surfing before the caption lane is enabled by default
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
1. New statusbus.py: org.linuxvoiceaccess.Status on the session bus (dbus-fast, activation.py pattern, never-crash lane, self-reporting registration/first-signal/no-event timeout): GetState snapshot method + signals CaptureStateChanged(state), ModeChanged(mode), SegmentShown(canonical_text, kind command|dictation).
2. Daemon hooks: capture transitions where the tray state changes; router-mode holder; segment completion — command hit publishes the canonical map phrase, dictation paste attempt publishes the segment caption regardless of outcome (paste_gate is off in the shipped config; no refusal lane, decision-41).
3. Overlay command toast on the existing helper surface: top-center, primary screen, 3.0 s hold, canonical command phrase only, never dictation; new config flag [overlay] command_toasts, default false; VS-88 mode/mic/failure toasts unchanged.
4. config.py + linux-voice-access.toml: document the new key with its default.
5. Unit tests: dbus-run-session pattern from tests/test_activation.py for the signals at all three hook sites; flag gating suppresses the toast but never the bus; overlay helper renders the new toast payload.
6. Guest pilot (serial, after unit gate): real daemon in the VM, e2e_replay utterances, screenshots read back through vision, both stacks; then VS-74.1 (plasmoid spike, widget, install script, own pilot).
Decision-41 records the both-surfaces ruling; AC-5 privacy acceptance is in its Decision section.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Priority raised to High (owner ruling 2026-12-20): the README screenshot work is blocked because command-lane actions leave no on-screen trace — a screenshot cannot show state, transcript, or a refusal that was never drawn. The strip is what makes the visuals capturable. Autoplay-GIF hero was considered and rejected (GitHub size/length limits, and mute removes the narration the strip would otherwise provide).

Owner rulings 2026-12-20 (full record: decision-41): BOTH surfaces immediately on one shared D-Bus status API — the KDE panel widget (child VS-74.1, Windows-bar model: mic icon + mode + last-segment text, persistent, user-positioned in panel, fixed configurable width, ellipsized single line) and the layer-shell overlay (macOS model: transient command-only toasts, top-center primary screen, ~3 s, never dictation/pasted text, no mode indicator, config flag default OFF). No live partials. paste_gate stays off in the shipped config: NO special refusal handling; every paste attempt surfaces its segment on the widget regardless of outcome — this owner ruling restates AC #3. AC #5 settled: owner explicitly accepts on-screen transcript visibility (screenshots/shoulder-surfing); widget captions default on. Install script for the plasmoid approved and to be documented in the KDE install section. Toast visuals to be tried on the guest and chosen by the owner for the demo media.

Slice 1 implemented + verified (status bus + command toast): statusbus.py (org.linuxvoiceaccess.Status: GetStatus -> ssss snapshot, signals CaptureStateChanged/ModeChanged/SegmentShown, self-report + watchdog, text never logged), daemon emission at the set_state funnel (tray honest write first, bus after), on_mode, and the two deliver choke points (command publishes cmd.say kind command BEFORE executors.run; dictation publishes the segment kind dictation BEFORE the clipboard write — paste attempt is the outcome, decision-41); overlay command toast on the ModeToast surface, top-center primary screen, 3.0 s, gated by [overlay].command_toasts default false; overlay_qt placement param + ModeToast.qml top placement. Gates: ruff clean, ratchet no-growth (fixed 3 ClassVar declarations), 576 unit passed incl. new tests/test_statusbus.py (live dbus-run-session peer test) + extended test_toast/test_overlay_qt. KNOWN: tests/test_live.py::test_think_state..._never_sticks is flaky at 6-9/12 on this box — proven PRE-EXISTING via git-archive pristine run (9/12 at HEAD, worse than with this work): a live-worker vs press-thread state-log race predating VS-74; separate bug card proposed, not touched here. Next serial slice: guest pilot with vision for the command toast (flag on/off), then VS-74.1.

Guest pilot PASSED (real daemon, both stacks, framebuffer screenshots read through vision; evidence debug-captures/vs74-wayland-{off2-0.7s,on3-0.7s,1.6s,4.3s}.png, vs74-x11-on-{0.7s,4.3s}.png + daemon.log tails): flag OFF = no card ever; flag ON = top-center Breeze card, mic glyph + bold canonical phrase 'page down', primary screen, over windows, clear of the panel, gone at ~4 s; identical on kwin_wayland (layer-shell) and kwin_x11 (plain window). Self-report lines seen live on both stacks (registered + first signal sent + 30 s watchdog spoke when the fake mic ran dry). Dictation words never hit any log (4- and 59-char segments logged as 'pasted N chars' only). Fixed after pilot: the command-toasts startup line missed its trailing newline (was gluing onto the next log entry). Noted, NOT touched (out of card): corpus-excerpt clips (tests/audio/corpus/page-down-20261123) mis-decode live vs the answer-key clips (tests/audio/pagedown) that fire reliably — replay fidelity belongs to the bench/corpus owners.

Both slices piloted green with the real daemon on both stacks; parent verified every relied-on screenshot via vision. Overlay: see the slice-1 pilot note (wl-03/04 frames, watchdog lines, 0 transcript text in logs). Widget: VS-74.1 note (command/dictation captions, dimming, persistence, width, both stacks). AC judgments under the owner's 2026-12-20 rulings + decision-41: AC2/AC3 satisfied via the widget + status bus for paste attempts ('dictation: <text>' live within 1 s) — the refusal lane is retired entirely, no special handling exists or is planned; AC4 satisfied per decision-41 (overlay shows commands only; the widget shows every segment kind; no overlay at refusal is vacuous since refusals render nothing); AC5 re-checked in both pilots (no transcript text in any log line; 'pasted N chars' carries no content). Ready to close on the owner's demo pick + commit OK. Also flagged for disposition: replay-audio framing finding (trailing-only padding required; leading silence mis-decodes) — belongs to whoever scripts the e2e replay scenario.

Owner bug from live test 2026-12-20: commands that route through the confirmation dialog must NOT toast — the dialog already names the command; after a spoken yes the toast fired anyway (heard live: close tab). Ruling: keep D-Bus publication unchanged (widget still gets the caption); carry a confirmed-path marker through the delivery funnel so the toast adapter filters; confirmation words never toast either; arms stay publish-nothing. Fix in flight (daemon.py on_segment marker + adapter skip).

Confirmation-lane ruling implemented + verified by unit tests (uncommitted): yes-fired deliveries publish marked (bus unchanged, widget shows it), toast skipped; atspi blocklist tier no longer toasts at dialog-arm (publishes only on executed/confirmed-fired outcome, marked, using the dialog's own word); arm and yes/no words silent on every surface. Mutation-tested. Guest-level re-check happens in the owner's live test.

FINAL: owner live-tested the full wave on their host (2026-12-20) — 'everything seems to be working fine... I do really like the plasma widget' — and approved commit. Both decision-41 surfaces shipped: command toasts (instant show, 120 ms fade-out, silent through the confirmation lane) and the panel widget (megaphone state colors, chip cmd/dict/def, quoted dictation / bare commands, always-visible outline, paste attempts shown). Owner's stated preference = the panel widget; that settles the demo-visual pick feeding VS-94 #2 and VS-118. All ACs pass under the recorded rulings; full suite ALL GREEN 588 passed.

Owner rulings on the three pending questions: no bug card — the test_live flake was to be FIXED (owner: don't file a bug for a test problem); corpus-clip decode finding dropped (no action, keep using the verified clips); padding-rule documentation dropped (scripted tests drive commands virtually, no real-audio replay). Fix shipped: LiveSession.press() wrote the rec state AFTER starting the reader/worker threads — a VAD that claims onset on the first frame (the test fake; the real VAD is too slow, which is why the owner never saw it) could paint think before rec, breaking the red-before-blue invariant the tests assert. Moved set_state(rec) above thread start; the two think-state tests now pass 40/40 under a deliberate race loop and tests/test_live.py is green; full gate ALL GREEN. Tests unchanged — they were right.
<!-- SECTION:NOTES:END -->
