---
id: VS-77
title: >-
  VM bench: bake screen-blank, auto-lock, and suspend OFF into the guest image
  and build-up sequence
status: Done
assignee: []
created_date: '2026-12-11T00:18:00Z'
updated_date: '2026-12-11T02:33:00Z'
labels: []
milestone: m-7
dependencies: []
priority: medium
type: chore
ordinal: 301000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the test VM permanently hostile-proof for automated testing: baked into the golden image and the bring-up sequence — not applied at runtime — are (1) no screen blank/DPMS, no idle auto-lock, no suspend; and (2) the quiet-session policy: update-stack popups and timers off (Apper, packagekit, dnf-automatic, flatpak refresh — measure which exist), crash dialogs off (drkonqi), file indexing off (baloo, CPU-noise), KWin session-restore off (deterministic windows), Night Color off (stable pixels), notification sounds off, first-login/welcome popups off, sshd ClientAliveInterval set so harness SSH does not idle-drop. History: decision-15 added screensaver/DPMS-off + triple inhibit to the MEASUREMENT CONTRACT (runtime steps), which is why snapshot restores land at a locked screen and idle DPMS blacks captures (SnapVerbs 2026-12-10). Runtime inhibit stays as belt-and-braces; the image default must be off so no run depends on remembering. Owner rulings 2026-12-11: permanently disabled, baked into image + build-up sequence; and the quiet-session set above included.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Guest config verified (measured inside the guest, not assumed) and recorded as a file/group/key/value table in the card notes for: screen-power/DPMS idle off, screen-locker idle off, suspend off, plus every quiet-policy item actually present on this image (each present/absent verdict stated, absent items listed not skipped)
- [x] #2 Idle proof: with an aggressively short timeout applied temporarily, the guest neither blanks nor locks nor suspends; timeout config then left at the permanent off-state
- [x] #3 Quiet-session proof: no update-applet, notification daemon noise, indexer load, or crash-handler dialog observable in a quiet idle period (process/presence checks recorded), and a deliberate crash probe (kill -SEGV a benign app) produces NO drkonqi dialog
- [x] #4 Baked into the golden image such that a fresh boot AND a snapshot-save/restore cycle both start with all policy items verified off (probe output recorded in the artifact dir)
- [x] #5 The bring-up/provision sequence re-applies the whole policy idempotently, so a rebuilt guest inherits it
- [x] #6 docs/VM-PLAYBOOK.md updated: contract references the baked-off state, runtime triple inhibit marked belt-and-braces, and any now-false workaround guidance (e.g. restore-lands-locked) removed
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
MEASURED KEY TABLE (Fedora 43, Plasma 6.7.6, both stacks; before = image defaults): kscreenlockerrc [Daemon] Autolock true->false, Timeout 5->0, LockOnResume true->false, LockOnStart false explicit — THE real switch (Autostart=false measured NOT the switch: daemon is hosted by ksmserver (x11)/kwin_wayland; armed tripwire still locked at ~5:55 idle; ksldapp arms KIdleTime only when Autolock && Timeout>0; LockGrace=5 = greeter --graceTime 5000). powermanagementprofilesrc [AC] DPMS timeout / DPMSInfo displayPowerOffTimeout / DimDisplay timeout / SuspendSession idleTimeout -> 0 — DPMS timers measured DEAD config on this image (no reader in any shipped binary; armed at 60s nothing blanked); zeroed belt-and-braces. Suspend: sleep/suspend/hibernate/hybrid-sleep.target masked (kept masked, double lock). Battery groups do not exist (no battery) — AC-only complete. Quiet verdicts: apper/dnf-automatic/flatpak-refresh NOT INSTALLED (listed not skipped); packagekit masked --now; dnf-makecache.timer + flatpak-add-fedora-repos.service disabled; autostart masks Hidden=true: discover.notifier, problems.applet, plasma-fallback-session-restore, localsearch-3 + running copies killed; crash handlers doubly dead (RLIMIT_CORE=0 — SEGV probe logged terminated-without-coredump — abrt units + drkonqi-coredump user units + org-freedesktop-problems-applet D-Bus activation all masked); baloo off via the exact autostart-condition key [Basic Settings] Indexing-Enabled=false; session restore ksmserverrc loginMode=none (binary-measured literals); Night Color kwinrc [NightColor] Active=false; sounds kdeglobals [Sounds] PlayEventSounds=false (guest also has zero audio hw: PipeWire auto_null, no stream for a sound notification); popups KEPT ON by recorded verdict (voicectl notifications = feedback path); plasma-welcome: no autostart entry, seeded rc — nothing to disable; sshd drop-in 99-voicectl-keepalive.conf ClientAliveInterval 60 CountMax 1000. PROOF LOGS: e2e-runs/vs77-20261211T003354/ (50 files): tripwire round armed 60s -> x11 locked 5:55 (GetActive=true, LockedHint=yes, black screenshot), wayland likewise; FINAL off-state 8.5-min idle both stacks: no greeter, GetActive=false, LockedHint=no, non-black shots, no suspend journal, same boot id; kill -SEGV konsole both stacks: no drkonqi/abrt proc, no dialog. GOLDEN BAKE: boot-the-golden-once (container lacks nbd/fuse/libguestfs — offline mounts impossible; full rebuild unnecessary): backup golden.pre-vs77.qcow2 kept, zero-qemu verified, booted once with no seed on :2203, policy piped, verified, powered off. Fresh factory-reset clones: all off at first login before any scenario; snap vs77-off + revert on both stacks lands UNLOCKED, 10-min post-restore idle clean — locked-after-restore dead for anything off this golden. PRE-BAKE snapshot tags (clean, e2e-ready, apps-20261130) still freeze a live locker: playbook says retire, do not revert into (owner call). MAIN-PARALLEL VERIFICATION 2026-12-11: full suite 28/28 after landing; bash -n clean; independent live probe both guests: Autolock=false, Timeout=0, NightColor=false, loginMode=none, Sounds=false, Baloo=false, packagekit masked, problems-applet activation masked, keepalive drop-in present + sshd -T active; zero noise procs (ps -eo comm; my initial pgrep -f hit was probe self-match, documented trap confirmed).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
The golden image is born quiet: idle auto-lock (the real kscreenlocker Autolock lever), DPMS/dim/suspend timers, sleep targets, packagekit, dnf-makecache, indexer, update/crash/restore autostart, Night Color, notification sounds — all off IN the image; sshd keepalives in. Single source vm/provision/apply-policy.sh applied at golden build (seed ISO runcmd), first clone boot (vm.sh up), on demand (vm.sh provision), and every scenario (sync_repo replaces the old guessed kwriteconfig loop). Tripwire proof (armed short timeout DOES fire; off state 8.5-min idle both stacks does not), crash probe both stacks, fresh-boot + vs77-off snapshot-restore probes unlocked. Playbook has the measured table + pre-bake-snapshot trap; old runtime-only contract wording replaced (D-Bus inhibits stay belt-and-braces for un-baked images). AC2 satisfied two-sided (armed-tripwire fires / off-state idle clean) — stronger than the literal single-sided text, method recorded. Left to owner: prune golden.pre-vs77.qcow2 backup; retire pre-bake snapshot tags.
<!-- SECTION:FINAL_SUMMARY:END -->
