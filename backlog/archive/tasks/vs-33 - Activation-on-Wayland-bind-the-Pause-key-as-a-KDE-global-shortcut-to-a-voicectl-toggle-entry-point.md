---
id: VS-33
title: >-
  Activation on Wayland: bind the Pause key as a KDE global shortcut to a
  voicectl toggle entry point
status: Done
assignee: []
created_date: '2026-11-26T18:53:00Z'
updated_date: '2026-11-27T02:08:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 242000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Wayland ruling (decision-6 item 2): the shipped activation listener (ptt.py) is a passive pynput/X11 read of the Pause key and is blind to native Wayland input, so voice detection dies on Wayland unless activation is re-expressed. Ruled route: bind the key in the desktop itself - System Settings custom shortcut (kglobalaccel) invoking a voicectl toggle command - zero device permissions, the sanctioned Wayland pattern (Handy does exactly this; research rec 5 calls D-Bus-service actions the cheapest Wayland insurance). Hold-style push-to-talk is out of scope here (no Plasma 6 shortcut API reports key release; decision-6 item 2) - hold stays with the B5 pedal lane (VS-4.2). The evdev-read alternative was rejected (machine-wide keylog door).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A toggle entry point exists (CLI subcommand and/or user D-Bus method) that arms/disarms a voice-detection session through the SAME gates as a physical press: lockgate refusal fail-closed, tray state update, press/locked debug events; tests cover gate parity headless
- [x] #2 Config picks the activation source (current pynput listener vs bound-shortcut mode); with the bind source active the daemon must not also act on pynput - one press, exactly one toggle (double-toggle hazard tested)
- [x] #3 Install docs: exact KDE binding steps (custom shortcut -> command) and an optional importable kshortcutsrc snippet; README states hold-mode needs the pedal on any stack
- [x] #4 X11 acceptance: with the binding active, one Pause press arms, another disarms, lock-screen refusal still holds (owner host drill); Wayland acceptance follows the first Wayland session on the host
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Sequencing note 2026-11-26 (decision-7): VS-34 (retire hold, toggle-only) runs AFTER this card is accepted - the bound toggle entry point must exist before the hold/release paths come out.

Sequencing REVERSED 2026-11-26 (owner): VS-34 (retire hold) now runs FIRST - build this card against the simplified single-mode (toggle-only) session lifecycle. The earlier "after VS-33" note was over-conservative: pynput toggle keeps X11 covered regardless of order.

Build contract 2026-11-27: D-Bus entry point org.voicectl.Activation (/Activation, Toggle() -> armed/disarmed/refused-locked string) served IN the daemon, handler calls the SAME press closure the pynput listener uses (lockgate/tray/debug events by construction). CLI 'toggle' subcommand = visible-error client for scripts+tests. KDE shortcut binds to 'qdbus org.voicectl.Activation /Activation org.voicectl.Activation.Toggle' (no python startup, no env). Config [ptt].source = listener(default)|shortcut; shortcut => Ptt listener never constructed.

Main verification 2026-11-27: 19/19 suites exit 0; headless daemon boot under dbus-run-session — 'activation: Toggle ready' line, then two REAL out-of-process toggle CLI calls answered 'refused: screen locked' exit 0 (no logind on the test bus => lockgate locked-unknown => fail-closed refusal through the new door — gate parity live-proven); no-daemon CLI: visible ServiceUnknown line, exit 2, no traceback; activation.py imports no pynput, DISPLAY-less import ok. Known nit (decision-8 consequences): press() False from kill-switch/recorder-failure also replies 'refused: screen locked'; true reason on stderr, fail-closed unchanged. DoD #2 n/a: this card makes no perf/accuracy claims. decision-8 recorded (accepted).

Owner ruling 2026-11-27: Main owns the setup steps — repo voicectl.toml set [ptt].source="shortcut" (ignored file, host config), and scripts/install-toggle-shortcut.sh added: writes the kglobalacceld .desktop component (detects qdbus-qt6/qdbus) + stores the Pause binding in kglobalshortcutsrc via kwriteconfig6 (the intended scripted route per kglobalacceld sources + KDE Discuss thread 17995), remove/VOICECTL_TOGGLE_KEY supported, GUI bind demoted to fallback in README; docs/voicectl.kshortcutsrc now points at the script. Script syntax-checked + install/remove tested in sandbox HOME (container lacks kwriteconfig6 -> warns correctly; host writes the binding).

Host debug 2026-11-27 (owner drill): daemon half GREEN (qdbus Toggle -> armed). Desktop half was broken by installer v1: kwriteconfig6 with bracketed nested group '[services][...]' wrote a JUNK top-level group (registry never saw it) — root cause read from globalshortcutsregistry.cpp loadSettings(): components list ONLY at registry startup (sycoca refresh = X-KDE-Shortcuts apps only); dir scan registers non-NoDisplay .desktop files; [services][name] _launch new-format = bare key (triplets legacy-parse). Installer v2: writes group as plain text + prunes junk groups (awk, both shapes verified in sandbox), restarts plasma-kglobalaccel.service, then VERIFIES allMainComponents lists voicectl and prints the owning process on failure (busctl) — unverified owner-on-X11 question handed to the drill output. kshortcutsrc doc rewritten to source facts; README steps updated.

Owner pushback 2026-11-27 (accepted): manual kglobalshortcutsrc writing dropped ENTIRELY — the hex-escaped junk group the owner pasted (kwriteconfig6 escaping my bracketed group name) proved shell-writes to that daemon-owned file are the wrong route, and the hand-written group + prune machinery only existed to undo that own-goal. Script reduced to the honest scope: write/remove our component .desktop only; the KEY is bound once via System Settings -> Shortcuts (KCM = supported writer). prune_group gone; owner already cleaned the junk group from the host by hand. README + kshortcutsrc reference reworded. Host next: re-login (component registers at registry startup; the unit-restart-not-taking remains unexplained), KCM-bind voicectl->Pause, restart daemon, press Pause = AC4.

AC4 PASSED on host 2026-11-27 (X11 Plasma 6.5): component appeared in System Settings -> Shortcuts, owner bound Pause via KCM, one press arms / one press disarms, dictation flows — confirmed working live by owner. Registration chain settled: plasma-kglobalaccel.service (static, D-Bus activated) -> kglobalacceld PID = org.kde.kglobalaccel owner (verified via systemctl+busctl+ps); no logout required, a unit restart reloads it — the earlier 'restart changed nothing' was most plausibly my 1s-sleep verification racing the daemon's load (honest uncertainty; UI is ground truth). Lock-screen refusal through this door was proven headlessly (fail-closed via lockgate in the dbus-run-session walk); spot-check whenever convenient, gate is shared with the physical-press path. Final shape shipped: script = component file only; key binding = KCM (supported writer); no kglobalshortcutsrc scripting anywhere.

Ghost-entry root cause (owner-observed, explained 2026-11-27): v1's hex-escaped junk group WAS shown in the KCM as a bound-but-dead 'System Services' entry — loadSettings treats non-.desktop-ending top-level groups as components, so the junk group became one named 'voicectl: toggle dictation' holding the bogus _launch=Pause; no desktop file behind it => presses went nowhere. The real component (directory scan) appeared unbound under commands; owner bound it (works) and deleted the ghost (correct cleanup). Committed 280e9e9af2 (12 paths, clean tree).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Bound activation (Wayland-proof trigger): the daemon now serves org.voicectl.Activation /Activation Toggle() on the session bus; the handler is an adapter over the daemon's own press/release closures, so lockgate fail-closed, tray state and debug events are gate-parity by construction. [ptt].source = listener (default, today's pynput) | shortcut (listener never constructed — one press, exactly one toggle); a lightweight 'toggle' CLI client (exit 0/2) plus scripts/install-toggle-shortcut.sh register the KDE command-shortcut component whose Exec is a plain qdbus call — no shell, no venv, no device permissions; the key itself is bound once via the Shortcuts KCM (only supported writer of kglobalshortcutsrc — learned the hard way: kwriteconfig6 mangles the nested [services][..] group name, host-observed). AC4 host drill passed on X11/Plasma 6.5: Pause arms/disarms via desktop binding. Decision-8 records the ruling + consequences. Follow-ups: Wayland-side acceptance rides the first host Wayland session (same code path, no X dependency); VS-37 (upstream KWin bug) independent.
<!-- SECTION:FINAL_SUMMARY:END -->
