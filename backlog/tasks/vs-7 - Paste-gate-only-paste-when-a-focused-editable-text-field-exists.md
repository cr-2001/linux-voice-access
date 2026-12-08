---
id: VS-7
title: 'Paste gate: only paste when a focused editable text field exists'
status: Blocked
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-08T05:44:00Z'
labels:
  - stt
  - from-HS-153
milestone: m-0
dependencies:
  - VS-6
references:
  - decision-18
priority: medium
ordinal: 196000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation misses to never paste into an app that cannot receive text, so stray 'down' pastes cannot happen while browsing - owner clarification 2026-11-23: the condition is a CARET in a focused text field (not mouse position). Mechanism per decision-18 (owner rulings 2026-12-08): a raw AT-SPI D-Bus focus listener in the daemon's existing dbus-fast bus block (the one serving org.voicectl.Identity / org.voicectl.Activation - no new DBus client, no libatspi event lane: pyatspi events ARE libatspi event dispatch, GLib-main-loop bound, and atspi_host answers one request at a time, so a gate read there would queue behind tree walks). The listener registers RegisterEvent('object:state-changed:focused') on org.a11y.atspi.Registry, keeps a keep-last (bus, path) focus cache, and answers the editable verdict from three single-property reads of the event's source object: GetRoleName, GetState (EDITABLE/FOCUSED/READ_ONLY/DEFUNCT/STALE), GetInterfaces (org.a11y.atspi.EditableText presence). Config [exec] paste_gate = off|block: while on, paste is allowed ONLY on a positive editable verdict - UNKNOWN (no focus event, cache older than the last activation push, app absent from the a11y bus, query raise/timeout) refuses with a visible reason. Owner ruling: this is a security feature (no caret, no paste: background conversations and misheard commands drop instead of landing where unaimed), so the strict side wins; turning the flag off is the escape hatch. Role 'password text' refuses before the editable check (no credential entry via voice). The ask tier splits out of this card and merges into VS-68 (its confirmation popup is that surface). Facts the probe (AC #1) measures, never assumes: per-toolkit emission of focused events when only voicectl registers; Konsole 'terminal' role editable truth (dictation into the shell must not die at the gate); single-object query latency. X11 alone cannot answer (no widget-level focus query); the a11y bus is display-server-orthogonal, same mechanism both stacks.

---
Migrated from probe HS-153 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 HS-79 probe extended: focused-editable detection verified in Kate, Konsole, Firefox, one Electron app; per-app results recorded; additionally measures per toolkit whether object:state-changed:focused events are emitted when only voicectl registers (Registry RegisterEvent), whether Konsole's 'terminal' role reports editable, and the single-object query latency (GetRoleName/GetState/GetInterfaces)
- [x] #2 Gate implemented in the daemon's existing dbus-fast bus block: RegisterEvent focus listener + keep-last focus cache (atspi_host unchanged); [exec] paste_gate = off|block (default off; ask tier moved to VS-68); paste allowed only on a positive editable verdict, unknown and non-editable refuse with a visible reason; role 'password text' always refuses; tests with an injected fake focus cache
- [ ] #3 Owner host test: browsing, a miss does not paste; caret in Kate, dictation pastes
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
VM bench 2026-12-08: probe v2 (per-cell app isolation) ran both guests; rows+logs in bench/results/focus-gate-2026-12-08.{md,x11.jsonl,wayland.jsonl,...}. KEY FACTS: Konsole focus source role 'terminal', no EDITABLE state, no EditableText -> block REFUSES dictation into the shell (owner ruling needed). Firefox 161 URL bar role 'combo box' (EDITABLE+EditableText TRUE, role outside {entry,text}) -> REFUSES; matrix 'URL bar must paste' contradicted by toolkit truth - recorded, not softened. Web page Notes field role 'entry' + EDITABLE + EditableText -> ALLOW (Gecko textarea positive). GTK entry = role 'text box' (editable-state true, role outside allowlist) -> refuses. Kate + Dolphin Ctrl+F search = 'text' + EDITABLE + EditableText -> allow. No focus event on window activation for dolphin/transmission/firefox (refusal names the reason); Escape/click-away emits no event -> keeplast-cache gap documented. Query latency 0.9-20ms (gate check itself is a cache read). Gecko signals carry NO object in the variant (Variant('i',0)) - gate falls back to signal sender+path (unit test leg added). Wayland probe: events+verdicts work (transmission/firefox Tab cells, 0.97-1.53ms) but the probe's kdotool activation cells produced no events on wayland (konsole/kate/dolphin/ctrl-l unresolved there) - first run additionally lacked WAYLAND_DISPLAY (displayless launches); both recorded, e2e b13 is the planned re-measure. Live guest proof of the shipped gate: inject run with paste_gate=block on konsole -> events.jsonl route=paste_refused app=org.kde.konsole reason='no focused-object event has arrived on the accessibility bus yet', stderr line 'dictation NOT pasted - paste gate: ...'. Electron row: NO Electron app on guest image (VSCodium absent) - skipped per assignment; LibreWolf not installed - skipped.

LADDER CORRECTION (Main ruling 2026-12-08, per AC #1 'measured, never assumed' + owner requirement that the Firefox URL bar pastes): AC #2's role-allowlist wording {entry,text} CONTRADICTS the measured roles — editable fields report as 'text' (Qt), 'entry' (Gecko), 'text box' (GTK), 'combo box' (Firefox URL bar); the allowlist refused real editable fields (combo box + text box rows in bench jsonl carry EDITABLE + EditableText). Shipped ladder: editable-positive = org.a11y.atspi.EditableText interface AND STATE_EDITABLE (+FOCUSED, not DEFUNCT/STALE/READ_ONLY); role names never decide. 'password text' and 'terminal' still refuse BEFORE the evidence check (terminal pending owner ruling; Konsole's measured terminal row has neither evidence bit anyway). New config [exec] paste_gate_allow = [] : startup-validated list of exact focused-window-class ids (paste_keys_by_class matching), force-allows a listed app while the focused object reports STATE_FOCUSED; empty default = strict. Unit coverage now 62 checks incl. combo-box/text-box allow, EDITABLE-without-interface refuse, terminal refusal, force-allow matrix (listed/unlisted/empty/FOCUSED-required/no-event-outranks), config validation legs. Correction documented in bench artifact 'Ladder correction - deciding probe rows' + DESIGN.md changelog; decision-18 file untouched as instructed. b13 rebuilt for the new ladder: ff-urlbar PASTE, gtk-editable PASTE(x11)/REFUSE(wayland measured push-button stops), konsole-allow PASTE cell with paste_gate_allow=[org.kde.konsole] (x11), refusals still konsole/dolphin-fileview/ff-button/transmission-window.

GATE DEBUG 2026-12-08 (b13 green on both stacks):

MECHANISMS (three separate bugs; instruments per VM-PLAYBOOK Feature-test doctrine):
A. Late-gate "silence" inside inject_main (x11) = lifetime/pacing artifact, NOT bus routing. The two-phrase inject exits ~8 s after boot while the armed focus moves land after the gate's listening window, so zero focused events occur inside the window. Instruments: raw dbus-fast probe clients with the identical handshake (guest home probe_attr/sc_only/thread/bisect - a bare client at 28 s lifetime does receive focused events), then a padded repro (blank phrase lines add 2.5 s pauses): 86 StateChanged events, 4 focused exactly at the toggles, and the paste went through. Production ordering (gate registered before the apps) always worked. No owner ruling needed.
B. STALE-verdict coin flip at activation: the toolkit emits the activation's focused event BEFORE the kwinscript windowActivated push (script/main.js:70), so the verdict sequence number predates the arrivals and the paste reads REASON_STALE. Fix = push-free in-app re-anchors: Kate F4+F4 (Escape emits nothing, measured), Konsole mouse click at (640,400) (no keyboard chord emits focus, measured), Dolphin ctrl+F / Firefox ctrl+L / GTK Tab land after the push natively. Wayland clicks use tests/e2e/lib/guest_mouse.py (uinput ABS click CLI, harness-only).
C. Wayland runs 043055/044121 died because kdotool search cannot take the (?i) prefix: the pattern ships to the KWin scripting bridge and the call dies ("No such object path /Scripting/Script1", rc=1, empty output), so every delayed activation was a silent no-op and Firefox stayed active for whole runs. Direct CLI repro: plain pattern rc=0, (?i) variant rc=1; konsole<->firefox activation chain verified after switching lanes. Fix in delayed_focus (wayland): enumerate windows via kdotool search --name ".*", match titles with grep -iE on the stripped pattern, activate the braced KWin uuid. Instruments: kdotool CLI error reproduction; the debugger stayed unused - every mechanism landed via bisect + error text + event ordering, per Main's 2026-12-08 escalation criteria.
Bonus trap: on a seat without a KDE wallet, the first browser launch raises a modal kwalletd create-wallet prompt; while it holds keyboard focus, windowactivate returns 0 and does nothing (wayland run 043055). kit2.dismiss_dialogs (Escape via xdotool on x11, uinput VirtualKeyboard on wayland) now runs at b13 boot.

SELF-REPORT (owner doctrine 2026-12-08): focusgate.py emits three lines - registration accepted ("focus gate: listening (RegisterEvent accepted)", failures name the error and the refusal instead of staying silent), first event ("focus gate: first focused event from <sender> (role ...)"), and a silence watchdog ("registered, 0 focused events seen in 30 s - toolkits may not route to this connection") firing once, only after a paste attempt saw zero events. Per-signal dump removed. Lines verified live in b13 inject stdout on both stacks; the wallet-era run shows exactly the silence the watchdog names.

RESULTS: b13 x11 run 20261208T042321 = 11/11; b13 wayland run 20261208T045309 = 11/11. All 22 screenshots vision-read (11 per stack): every refusal cell shows the target window raised with no dictation text anywhere (reasons name live roles: terminal needs allow, list item/link/button not EDITABLE, focus-lost reads the Dolphin list item with the Notes field empty); every paste cell shows "alpha bravo gate charlie" on screen - Kate editor line 1, Dolphin search window title and name filter, Firefox URL bar, Firefox Notes field (role entry), Transmission filter entry, Konsole prompt line (allow cell, allow wired). Clipboard restored on all 22 rows. Headless: tests/test_focusgate.py 73 checks pass (incl. the two new self-report tests), full suite 23/23 files.

REGRESSION OPEN: b8_paste_matrix fails identically on both stacks from event-scoping pollution, not a gate regression: b8 parses the pulled guest debug directory, which accumulates every session since 11-30, and its parse window picked up this morning's b13 paste_refused events; b8's own session (session-20261208T050246) holds exactly one route=paste and one route=command. Fix belongs to the b8 lane: scope the event parse to the run's own session dir or clear the guest debug dir at boot. b11_lockguard regression not rerun yet.

Post-review harness battery 2026-12-08 (owner): guests reverted clean, b13 x11 PASS, b11 PASS both stacks, wayland b13 PASS after ff-notes pacing fix (unpadded dictation raced Gecko focus handover once - paste itself was correctly allowed; padded per focus-lost precedent, run 20261208T052407). KDE Wallet now disabled at guest-image level (VS-70) and the dismissal workaround is removed - scenarios can no longer pass by dismissing modals.

OWNER PARKED 2026-12-08 (host test): paste_gate set to "off" in the host voicectl.toml. Feature works as specified but two false-refusal classes make it unshippable for daily use today: (1) Konsole has no editable evidence at all -> needs the paste_gate_allow stopgap; (2) NEW host finding: Dolphin location bar refuses with role 'combo box' has no org.a11y.atspi.EditableText interface - AT-SPI exposes the outer combo box as focused, not its inner editable line edit. Owner: keep the work, do not use it this way at the moment; un-park needs better evidence plumbing (walk focused combo box -> child EditableText?) and a terminal mechanism, both open. All code/tests/harness stay as-is.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Gate implemented in the daemon's dbus-fast block per decision-18: src/voicectl/focusgate.py (RegisterEvent focus listener, keep-last verdict from GetRoleName/GetState/GetInterfaces, Gecko sender+path fallback), freshness anchored on the identity activation push (identity.arrivals), [exec] paste_gate = off|block validated at startup, deliver()'s dictation branch refuses everything but a positive editable verdict with one visible stderr line and zero clipboard touch (tests pin refusal-leaves-clipboard), role 'password text' refuses first. Verification: 21 deterministic unit tests (tests/test_focusgate.py) + full headless suite green (23/23 files, 2026-12-08); AC#1 probe ran inside both VM guests with per-cell app isolation - per-app verdicts, RegisterEvent emission per toolkit, Konsole terminal-role truth and latencies in bench/results/focus-gate-2026-12-08.md; the gate refusal was demonstrated live on the x11 guest (events.jsonl route=paste_refused + named reason). Open for owner: (a) Konsole terminal and Firefox combo-box URL bar REFUSE under block - exempt/allowlist ruling owed, gate policy kept hard per ruling; (b) Electron row impossible on the guest image (no Electron installed) and LibreWolf absent; (c) wayland probe activation cells unresolved (kdotool activation emitted no focus event under the probe's ssh env) - tests/e2e/scenarios/b13_paste_gate.py (refusals-first, screenshot per cell) is wired and green-pending on the fixture's activation lane; AC#3 stays for the owner host test.

Gate debug closed 2026-12-08: late-gate silence was a harness lifetime artifact, not bus routing (padded repro shows focused events and a landing paste); the activation-push STALE race fixed with per-app push-free re-anchors (Kate F4+F4, Konsole click); wayland activation poison = kdotool (?i) regex killing the KWin scripting bridge, fixed by enumerating windows; wallet-prompt focus grab dismissed at boot (kit2.dismiss_dialogs). Gate self-report lines live per owner doctrine, with unit tests. b13 e2e 11/11 on both stacks, all 22 screenshots vision-verified. Open: AC#3 owner host test, b8 debug-dir event scoping, b11 regression rerun.
<!-- SECTION:FINAL_SUMMARY:END -->
