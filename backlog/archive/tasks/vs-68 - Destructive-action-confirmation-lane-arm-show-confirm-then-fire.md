---
id: VS-68
title: 'Destructive-action confirmation lane: arm, show, confirm, then fire'
status: Done
assignee: []
created_date: '2026-12-01T00:47:00Z'
updated_date: '2026-12-11T05:47:00Z'
labels:
  - atspi
  - safety
milestone: m-5
dependencies:
  - VS-57
references:
  - decision-18
priority: high
ordinal: 292000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner ruling 2026-12-01 (three tiers); REVISED owner rulings 2026-12-11: (a) confirmation must be VOICE — same deterministic command channel as everything else; the card previously carried a "HARD RULES: the confirm gesture must not be a spoken word" clause attributed to the owner; git provenance (commit 9760621, probe agent) shows it was agent-inserted, never owner-ruled: REMOVED as fabricated. (b) Confirm vocabulary has TWO acceptable forms, both valid: the short pair YES (confirm) / NO (cancel), AND a longer verb-bearing shown phrase (e.g. confirm close) as the owner chose; short words accepted with their decode risk knowingly taken (isolated-word class: VAD misses 100-200ms words, the vosk routing gate decodes exactly those windows - HS-76.7). (c) CONFIG OPTION [exec].confirm = on|off, DEFAULT on (owner ruling 2026-12-11): off = tier-2 destructive commands fire directly with no confirmation (confirmation-free operation is a supported choice); tier-3 never-permit stays refused regardless of the flag. Today the AT-SPI blocklist hard-refuses destructive names (only gate). End state three-tier: safe names fire directly; destructive-detected names never fire without a CONFIRMATION shown on screen (a confirmation dialogue that pops up whenever a destructive command is detected - owner); the never-permit class (format/shutdown/empty-trash) stays hard-refused even with confirmation available. CONFIRMATION MODEL: the confirm surface shows target + action + countdown + both gestures (say YES or <shown phrase>; NO cancels); every confirmation word resolves as a whole utterance through the deterministic router and ONLY while armed (armed-window-only vocabulary: outside an arm none of it exists); timeout expiry cancels ([exec].confirm_timeout_s, default 10s); dead surface kills the arm (fail-closed). Parity basis checked 2026-12-11: Windows Voice Access documents NO special confirmation vocabulary (command list: zero confirm/yes/no entries) - destructive actions answer the visible dialog with ordinary commands (click Dont Save, number overlays); macOS Voice Control Log Out behaves identically; our yes/no layer adds the fast path market users expect without a new subsystem. Same subsystem as VS-3.21 (close tab/quit catalog, deferred destructive until stability) and VS-46 (blocklist word-precision refinement - lands WITH this lane, its false-positive cost drops to one extra confirm). Surface rides VS-57 (answer surface) and the number pattern of VS-58. Design once (decision entry: tiers, confirmation vocabulary, expiry, catalog, config flag, per-app scoping). Blocks: VS-3.21, VS-46.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Decision entry records tiers/confirmation-vocabulary (yes/no short pair AND verb-bearing shown phrase, both accepted)/expiry/[exec].confirm on|off semantics (default on, off fires tier-2 directly, tier-3 unaffected)/catalog; confirmation is voice via whole-utterance exact match through the deterministic router, resolvable ONLY while an arm is live, auto-expires to cancel (fail-closed on surface death)
- [x] #2 A detected destructive click arms a visible confirmation naming target + action + both confirmation gestures; without confirmation NOTHING fires (wire/trace shows arm, not fire); yes OR the shown phrase within expiry fires exactly the original stored action; no cancels; outside an armed window none of these words resolve to anything
- [x] #3 Never-permit class stays refused even from the confirmation state and even with confirm=off
- [x] #4 VM legs both stacks for an arm->expire, an arm->no->cancel, and an arm->yes->fire pair; unit tests pin tier logic, armed-window-only vocabulary (yes/no inert outside arms), nonce single-consumption, and the confirm=off direct-fire path
- [x] #5 paste_gate ask tier (split out of VS-7 by owner ruling 2026-12-08): when the paste gate caret verdict is UNKNOWN - not a definite not-editable - the same on-screen confirmation surfaces with the paste as the confirmed action; same confirmation rules (yes/no or shown phrase, armed-window-only, whole utterance, auto-expire); prerequisite: this card confirmation surface and VS-7 shipped gate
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
SCOPE ADDENDUM (owner ruling 2026-12-08, VS-46 split): when this lane lands, a bare 'click <name>' whose resolved element NAME matches the destructive blocklist becomes an arm/show/confirm candidate instead of a hard refusal — the VS-46 fix keeps the refusal until then. Page-tab NAME exemption already shipped (tab titles are never confirmation material; action-name refusals stay refusals).

IMPLEMENTATION (2026-12-11, decision-23 shipped):

Config: [exec] confirm = "on"|"off" (default on) + confirm_timeout_s (default 10.0, floor 1, effective number logged at startup). daemon.exec_confirm(config) returns (bool, float) and fails startup on a bad value or a non-numeric timeout; the same accessor feeds the daemon, inject_main and --confirm CLI override. executors.set_confirm_enabled/get_confirm_enabled carry the switch to the atspi lane.

Tiers: atspi._NEVER_PERMIT_WORDS (line ~88) = shutdown|restart|reboot|log ?out|log ?off|logoff|format|erase|empty trash|force; TIER_SAFE/TIER_ARM/TIER_NEVER; module fn atspi.name_tier(name, dangerous) (word-boundary regex, matched word returned) + AtspiHub.name_tier / node_state (node_state re-reads name+role through the stored handle, also over the atspi_host "node-state" op). Tier 3 raises DestructiveActionError("never-permit word ...") on every path including the confirmation fire and confirm=off. Tier 2 + confirm on raises atspi.ConfirmRequired(node, word); tier 2 + confirm off calls activate(..., bypass_name_guard=True), so the pre-VS-68 first-contact behavior is reachable without deleting the guard.

Hook points: the gate is consulted in daemon.make_deliver().deliver() BEFORE the router (daemon.py ~1878-1895: locked-delivery cancel, then handle(text) -> FIRE/CANCEL return, otherwise the utterance routes normally), so an armed "yes" is a confirmation even when the map owns the word, and outside an arm the words reach the router unchanged. The atspi tier check sits in executors.run_atspi (~964-975), after the tab-name exemption and before any D-Bus Press. The paste UNKNOWN leg arms in deliver() via arm_paste; definite refusals (focusgate.REASON_PASSWORD line 107, REASON_NOT_EDITABLE line 108, produced by verdict_from line 154 inside FocusGate.check/_check_inner lines 303/313) stay hard refusals — focusgate.is_unknown_verdict(reason) is the single test for "ask" vs "refuse".

Panel: confirm.panel() builds {title, action, target, gesture, cancel, seconds, seq}; the daemon draws it through the overlay helper (new confirm(panel)/confirm_off() client calls, "confirm" op in scripts/overlay_qt.py, ConfirmPanel.qml countdown bar + both gestures, overlay_panel.qml carries the surface to stacks without layer-shell). Counts-only logging: debuglog "confirm" event carries sid,g,outcome,kind,label,app,chars,error and refuses unknown fields; no log line or event carries the shown text or a transcript.

Unit tests: tests/test_confirm.py (118 checks) pins the tier table including the catalog-vs-regex boundary (close/delete/trash arm; empty trash/format/shutdown/restart/log out/force never; an [atspi].extra_destructive word arms and never enters the catalog), exec_confirm validation and the floor, armed-window-only vocabulary (yes/no inert with no arm and with no gate), one-consumption-per-nonce burst, expiry via injected timer+clock, no-cancel-on-unrelated-path, other-utterance clears-and-routes, revalidation refusal when the element is gone or renamed, panel payload, the real DebugLog leg, and deliver() integration for map confirm=true, click-arms, paste UNKNOWN, and confirm=off direct fire. tests/test_overlay_qt.py + tests/test_overlay_helper.py gained the confirm op, panel validation, both QML host files and the client wire shape. Full loop 29 files, all green.

Guest component: python3-pyside6-6.10.3-1.fc43.x86_64 (measured 2026-12-11, installed in-guest on the vs77-off baseline with an rpm -q guard; NOT in the golden, NOT in vm/provision/apply-policy.sh — baking is held for the owner). org.kde.layershell is already present from the plasma desktop. docs/VM-PLAYBOOK.md names it under Host prerequisites > Guest component.

Provenance note for VS-77 evidence: both VM clones autologged X11 while tagged "wayland" (the golden's sddm stack drop-in pointed at plasmax11), so VmNoSleep's "both stacks" claims for the post-restore leg were made against kwin_x11 on :2202. Main re-verified :2202 as kwin_wayland (2026-12-11) and re-saved the wayland clone's vs77-off tag (2.48 GiB, 03:17:37 UTC) against the real wayland session.

VM EVIDENCE, BOTH STACKS (2026-12-11, scenario b15_confirm_lane, runner never reverts): kwin_x11 (:2201) PASS at /project/voicectl-vm/e2e-runs/b15_confirm_lane-20261211T045845 — step-1-x11-panel-render.png (42557 B, the shipped helper's own render of its surface: title, action, target, both gestures, countdown bar), step-2-x11-panel-baseline.png vs step-3-x11-panel-armed.png (changed pixels inside the panel band while a 30 s arm was live), step-4-x11-after-fire.png, and legs A-F covering ARMED/CANCELLED/EXPIRED/FIRED plus confirm=off direct fire. The fail-closed proof (helper dead, so NOT ARMED and nothing executed) is b15_confirm_lane-20261211T035107. kwin_wayland (:2202) PASS at b15_confirm_lane-20261211T050033 — step-1-wayland-panel-render.png (44308 B) plus the same legs A-F. No full-screen screenshot is taken on Wayland: grim answers "compositor doesn't support the screen capture protocol" there and the harness fallback `spectacle -b` is the tool that crashes kwin_wayland (AGENTS.md #7), so that stack's picture is the surface's own render.

TWO SHIPPED-CODE FIXES CAME OUT OF THE GUEST RUNS (unit-pinned, suite 29 files green): (1) scripts/ConfirmPanel.qml used Item's FINAL property names for its arm fields, and the QML loader killed the whole overlay on xcb ("Cannot override FINAL property"); the fields are arm/remaining now. (2) The `grab` op renders the surface itself with QQuickWindow.grabWindow() — one PNG per mapped screen (`-2`, `-3` ... before the extension), on disk before the answer. Measured: QQuickItem.grabToImage never calls back on the software-GL wayland guest, on either surface host, and PySide6 hands back plain QWindow wrappers with no grabWindow unless PySide6.QtQuick is imported, so main() imports it for that effect. The grabPath property and its QML handler are gone. Harness side: the scenario's event filters include the "confirm" lane, inject_main wires the event= seam, and the on-screen pixel step is skipped on Wayland where no safe grab exists.

CAPTURE INVESTIGATION (2026-12-11, kwin_wayland :2202, kwin 6.7.6): the Wayland overlay lane is sound; the harness's capture path was not. KWin 6.7.6's registry advertises 57 globals and no screen-capture interface at all (no org_kde_kwin_screencopy, no ext-image-capture-source), so `grim` can only answer "compositor doesn't support the screen capture protocol"; KWin's own org.kde.KWin.ScreenShot2 CaptureWorkspace answers Error.NoAuthorized to a bare caller and `spectacle -b`, which uses that same path, crashes the compositor (AGENTS.md #7). probes.screenshot's Wayland branch (grim, then spectacle) was therefore dead on this golden.
CLIENT-SIDE WIRE PROOF that the surface composites: layer-shell-qt binds zwlr_layer_shell_v1 v5 (the only layer-shell global), then get_layer_surface(output=Virtual-1, layer=3) -> set_anchor(15) -> compositor configure(195, 1280, 800) -> ack -> attach/damage/commit -> wl_surface.enter(output), and the frame callback fires. QMP `screendump` of that framebuffer shows the shipped chips painted (CHIPTEST/CHIP2/CHIP3, 05:32 dump). The reading "the overlay never paints on the Wayland desktop" came from a pipe-fed helper that exits the instant stdin closes: `echo '{"op":"show",...}' | overlay_qt.py` is gone in milliseconds, long before any dump — hold stdin open with `(cat req.txt; sleep 12) |`.
HARNESS FIX: probes.screenshot now dumps the hypervisor framebuffer first (tests/e2e/lib/probes.py::_qmp_shot with the new Guest.qmp_sock), converts PPM->PNG in-process, and raises instead of running spectacle on the Wayland stack; the X11 grim->spectacle chain is untouched. docs/VM-PLAYBOOK.md capture bullets rewritten with these measurements. Both b15 legs re-ran with the on-desktop pair and PASS: wayland b15_confirm_lane-20261211T053702 (step-2-wayland-panel-baseline.png vs step-3-wayland-panel-armed.png, which shows the panel over mpv with 25 s left on the bar), x11 b15_confirm_lane-20261211T053817; the helper's own field-legible render stays as step-1 on both.
CARDS TO RE-VERIFY: every closed card whose Wayland evidence is a desktop screenshot predating 2026-12-11 — b13_paste_gate (VS-7, 2026-12-08, eleven shots tagged wayland), the a-series runs tagged wayland on 2026-11-29/30, and /project/voicectl-vm/vs8-fractional/chips-final.png (2026-12-09T02:53, the only overlay-visible image of the VS-8 era, grabbed through the now-banned spectacle path). None of those artifacts records the session type, and the golden's sddm drop-in pointed at plasma X11 for part of that period, so their "wayland" label is unproven. Re-running them is cheap now: the dump costs ~0.1 s and needs nothing in the guest.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-08T00:51:00Z

---

Owner ruling 2026-12-08: VS-7's 'ask' mode requires a UI popup, so its criteria merge into this card (decision-18). VS-7 itself ships paste_gate = off|block only.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Confirmation lane shipped. decision-23 records tiers/vocabulary/expiry/config/catalog. confirm.py gate: one arm, one-shot nonce, whole-utterance yes/no + shown "confirm <label>" phrase, armed-window-only (inert unarmed — unit-pinned), expiry to cancel, dead surface => NOT ARMED refusal (VM-proven on :2201: nothing destructive fires into a dead surface). [exec].confirm on|off (default on; off = tier-2 direct fire) + confirm_timeout_s (default 10, floor 1), startup + injector self-report. Tier-3 never-permit catalog refused even from armed state and even with confirm=off. Paste gate UNKNOWN caret verdict arms the same surface (app + n chars, never content). Surface: ConfirmPanel.qml countdown on the existing overlay helper (xcb overlay_panel host / wayland overlay_hints host); counts-only privacy through panel, events, logs. VM both stacks PASS: arm->expire, arm->no->cancel, arm->yes->fire (mpv MPRIS-paused), other-words cancel-and-route, confirm=off direct, with baseline/armed desktop screenshot pairs both stacks (e2e-runs/b15_confirm_lane-20261211T053702 wayland, -053817 x11; panel text + countdown read off the PNGs by main + agent). Suite 29/29. SIDE HARNESS FIX (outgrowth, justified): probes.screenshot had NO working wayland grab on the current golden (grim: kwin 6.7.6 exposes no capture protocol; spectacle banned) — now _qmp_shot (hypervisor framebuffer dump, in-process PPM→PNG) first, spectacle refused on wayland; playbook capture bullets rewritten with measurements; this also confirmed the overlay lane composes fine on kwin_wayland (earlier negatives were manual-spawn artifacts). Follow-ups offered to owner, NOT started: re-verify pre-fix wayland-tagged evidence (b13_paste_gate 2026-12-08, a-series 11-29/30, vs8-fractional artifact grabbed via banned spectacle path) with the new capture — cheap now. Unblocks VS-15 and VS-3.21.
<!-- SECTION:FINAL_SUMMARY:END -->
