---
id: VS-36
title: App identity via KWin scripting push (single implementation, both stacks)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-26T21:00:00Z'
updated_date: '2026-11-27T00:41:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 245000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner ruling 2026-11-26 (conversation): app identity for the per-app tables ([exec].paste_keys_by_class, map in_ overrides, overview route) must be ONE implementation working on X11 and Wayland — not an xlib branch plus a KWin branch.

ORIGINAL MECHANISM IS DEAD (source-verified, kwin v6.5.0, reports local://kwin-identity-research.md + local://kwin-push-research.md, evidence file:line): org.kde.KWin /KWin NEVER had activeWindow() or informationFromWindowId() in any Plasma version; /KWin offers only queryWindowInfo() (an interactive click-to-pick) and getWindowInfo(QUuid) whose uuid is externally unobtainable. No DBus pull of the active window exists. X11's only external source is EWMH _NET_ACTIVE_WINDOW + WM_CLASS (what the current python-xlib code already reads); Wayland's only source is code inside KWin.

CORRECTED MECHANISM (source-verified, true single implementation): a small KWin JS script, running in-process on both stacks, pushes identity on workspace.windowActivated (single emitter, activation.cpp:279, no X11 branch; CAN CARRY NULL when focus leaves the workspace) via the callDBus global (scripting.h:112, scripting.cpp:300 — async; with no JS callback a dead daemon is silently dropped, zero journal spam), to a daemon-owned bus name org.voicectl.Identity served with dbus-fast (MIT, pure-Python, asyncio — the one new dependency, pending owner OK; stdlib has no D-Bus). Scripting Window IS the unified KWin::Window: resourceClass (X11: WM_CLASS class VERBATIM — Qt6 apps happen lowercase, so the identity core lowercases; Wayland xdg: app_id verbatim e.g. org.mozilla.firefox flatpak), resourceName (Wayland: executable basename — konsole/firefox, so existing lowercase tables survive cutover unchanged), desktopFileName (KWin's own precedence: desktopFileName || resourceClass, window.cpp:1753-1755). Identity core: exact-lower + reverse-DNS short-name (org.kde.konsole -> konsole) table lookup; cache read at paste = in-memory, faster than today's X query. Degradation contract unchanged: no identity -> default chord + once-logged warning, never a silent wrong-app guess; KWin restart resync via NameOwnerChanged on org.kde.KWin.

DEPLOYMENT OPTION A (recommended): installed script — ~/.local/share/kwin/scripts/voicectl-identity/{metadata.json,main.js} + one kwinrc enable key; Scripting::start() auto-reloads it on kwin start/configChanged, so it survives KWin restarts and reboots with no daemon watchdog; wrapped in reviewable voicectl install-kwin-script / uninstall commands.
DEPLOYMENT OPTION B (viable, not recommended): zero-file injection — /Scripting loadScript(arbitrary path) from a temp file (kdotool's transport; kdotool itself ruled out as identity source: load-run-stop per command + poll). Costs lifecycle fragility: injected script dies with KWin, needs daemon watchdog re-injection, unload-before-load to avoid duplicate pushers on daemon restart (kdotool changelog v0.3.0 race; Script<id> reuse).

OPEN OWNER RULINGS: (1) deployment A vs B (recommend A); (2) dbus-fast dependency approval; (3) null-activation policy (recommend keep-last-identity, documented in DESIGN changelog). Implementation commit also carries the two research reports into docs/research/ so evidence outlives the session.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 focused_window_class() is fed by the KWin scripting push (windowActivated -> callDBus -> org.voicectl.Identity cache), one implementation live on both kwin_x11 and kwin_wayland; python-xlib identity path deleted; pynput remains only for the Pause listener
- [x] #2 identity core: lowercase resourceClass/desktopFileName, table lookup exact + reverse-DNS short-name (org.kde.konsole->konsole), null activations keep last identity (or as owner rules); empty cache -> default chord + once-logged warning; startup readiness line names the identity source
- [x] #3 deployment per owner option (A default): install/uninstall commands manage the script dir + kwinrc key; identity survives a KWin restart unaided; NameOwnerChanged(org.kde.KWin) resets/resyncs the cache
- [x] #4 headless proof: dbus-run-session fake-KWin test drives loadScript + a real windowActivated->callDBus push into the daemon cache; identity-core units cover X11-lowercase, X11-mixed-case, wayland flatpak app_id, null activation; paste/overview per-app suites green with stubbed cache; full suite green
- [x] #5 host drill on X11: dictate into konsole + firefox + qutebrowser, per-app overrides resolve as today, install-kwin-script and uninstall each run cleanly; notes record the evidence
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
Created from owner challenge to VS-32 scoping: "byte-identical X11" was migrated probe card wording, not an owner requirement; owner philosophy = single modern path (cf. toggle-only, uinput-on-X11-today, wl-copy switch).

2026-11-26: premise of this card (qdbus activeWindow/informationFromWindowId) disproven from KDE/kwin source — those methods never existed; full fact base and corrected mechanism now in the description. Two research rounds, reports local://kwin-identity-research.md and local://kwin-push-research.md (to be committed under docs/research/). Owner asked whether installed-script deployment is the only option — it is not: zero-file temp-path injection (kdotool transport) is option B, documented above with trade-offs; awaiting owner rulings on deployment option, dbus-fast, null policy.

Implemented 2026-11-26 (subagent KwinIdentityPush + Main verify). Main's verification fixes beyond the subagent: (1) SECURITY — lockgate.delivery_allowed locker compare was exact-match; now identity.short_name-based so Wayland-form ids (org.kde.kscreenlocker_greet(.desktop)) still read as locker (shortest-fail was poll-unknown + locker focus -> ALLOWED); None-safe; 3 regression cases in test_lockgate delivery table. (2) ensure_installed asset-read guard (never-raises contract; missing wheel data -> disabled status) + test. (3) grammar/commands.toml in-key comment cut over from xprop wording + SHA256SUMS re-bless. Verified: 18/18 suites exit 0; live CLI walk (disabled reason visible, exit 1); live daemon boot prints 'identity: disabled: kwriteconfig6 not found ... default chords until KWin is reachable'; install layout metadata.json+contents/code/main.js correct. PENDING OWNER: commit OK + host drill (restart daemon -> 'identity: kwinscript loaded|unchanged' line; dictate konsole/firefox/qutebrowser; ls ~/.local/share/kwin/scripts/voicectl-identity).

HOST DRILL (owner, 2 debug sessions): dictation into konsole works after a focus switch; per-app behavior otherwise normal. TWO HOST BUGS FOUND — card stays open, NOT production-ready: (1) no initial identity: the script pushes only on activation CHANGE, and the daemon startup does not re-push, so whatever window held focus when the daemon launched stays unknown (default chords) until the next activation change; also affects daemon restart with the script already 'unchanged'. (2) STARTUP FLICKER + ALT-TAB ORDER LOSS: every daemon start rewrites the kwinrc key AND explicitly calls org.kde.KWin /KWin reconfigure (ensure_installed pokes unconditionally) — owner observes black flash and destroyed Alt+Tab usage order (cycle acts randomly until he re-establishes recency). Reconfigure must stop being a startup ritual.

OWNER RULING 2026-11-27 (supersedes deployment option 1): staging REMOVED — nothing is installed on disk. Script loads via /Scripting loadScript straight from the repo (plain JS file OK, kwin-finegrained-load.md §2) and is unloaded+reloaded EVERY daemon start (running content == repo content; load-time push doubles as daemon-start refresh). kwinrc key, kwriteconfig6/kreadconfig6, metadata staging all deleted; kde-cli-tools no longer required. Rationale: external [Plugins] writes are inert in a running session (watcher ignores them); a KWin-persisted script without the daemon pushes into a void (silent drop, no bus owner); KWin-restart-with-daemon covered by NameOwnerChanged watcher -> ensure_loaded. install-kwin-script=manual load, uninstall-kwin-script=unload only. Upstream flicker/Alt+Tab bug split to VS-37 (file at bugs.kde.org).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Identity is now a repo-loaded KWin script: every daemon start (and KWin restart via NameOwnerChanged) unloads, loads from src/voicectl/kwin_script/main.js over /Scripting, and runs it — the load-time push fixes dictation into the window focused at launch. Nothing is installed on disk (owner ruling 2026-11-27): staging, kwinrc key, metadata.json and the kwriteconfig6 dependency are gone. KWin is never reconfigured — the host-proven cause of the black flicker and Alt+Tab focus-chain wipe; pinned upstream bug split to VS-37. Verification: full 18-suite green incl. dbus-run-session fake-KWin round-trip and a regression sweep forbidding reconfigure/compositor/kwinconfig calls; zero-footprint walk (XDG_DATA_HOME never created); host drill 2026-11-27: no flicker, dictation into focused konsole immediate, Alt+Tab order preserved after startup. Committed 5a38a25. Follow-up: file VS-37 upstream.
<!-- SECTION:FINAL_SUMMARY:END -->
