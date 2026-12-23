---
id: VS-124
title: >-
  One-shot installer: user-space script plus a short auditable root script for
  Fedora, Arch, Debian/Ubuntu
status: Done
assignee:
  - '@owner'
created_date: '2026-12-22T18:01:00Z'
updated_date: '2026-12-23T02:40:00Z'
labels: []
milestone: m-11
dependencies: []
priority: medium
ordinal: 351000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a new user, I want one user-space install command and one short root command, so that going from a fresh clone to a running daemon needs no hand-assembled script sequence from the README. Today install means five scripts run in a hand-typed order (setup_env, fetch_models, install-uinput-rule, run, install-plasmoid) after a distro dependency line the user must find and interpret.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 On a machine where install-root.sh has run (with the distro's documented interpreter when python3/pip are absent), ./install.sh ends with venv + pinned requirements + kdotool built via cargo on apt/Arch + sha256-pinned models + plasmoid + shortcut door done and prints the next command; ./run starts the daemon.
- [x] #2 Run before the root script on a machine missing packages, install.sh pre-flights, changes nothing, exits non-zero and prints the exact sudo ./install-root.sh && ./install.sh sequence to continue.
- [x] #3 Root scope lives in one install-root.sh: distro packages (dnf/apt/pacman chosen from os-release) plus the udev uaccess rule; it prints every change it is about to make before making it and does no python/venv/model work.
- [x] #4 Both scripts are idempotent: a second run reports what is already satisfied and changes nothing; after a partial failure a rerun completes the remainder.
- [x] #5 os-release map covers fedora, debian, ubuntu and arch families; on apt distros with python older than 3.14 the pre-flight failure prints the README interpreter path (deadsnakes PPA or uv, then LINUX_VOICE_ACCESS_PY=python3.14).
- [x] #6 README Install becomes one root block plus one user block per distro; the existing scripts keep working standalone (setup_env.sh, fetch_models.sh, install-plasmoid.sh, install-uinput-rule.sh unchanged as callable units).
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
1. Read the five existing scripts and the README/manual install pages. 2. Write ./install-root.sh (os-release map dnf/apt/pacman, packages incl. cargo-on-apt/arch and rust, udev uinput rule; prints planned changes; no python/venv/model work) and ./install.sh (full pre-flight, then setup_env.sh, fetch_models.sh, cargo install kdotool where needed, install-plasmoid.sh, install-toggle-shortcut.sh; phase-numbered plain output; never sudo). 3. Rewrite README Install to one root block + one user block per distro; sync docs/manual pages that repeat the steps. 4. Trial on the wayland test guest reverted to the pristine vs77-off snapshot: fresh repo tarball in ~/install-test, sudo install-root.sh then install.sh, daemon starts (log + screenshot proof), rerun proves idempotency, dnf-remove-kdotool proves the pre-flight failure path, restore. 5. scripts/run_tests.sh green; report diff + evidence.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implemented on branch work/one-shot-install (uncommitted): ./install-root.sh (os-release family map fedora/debian/arch, per-package idempotence, plan printed first, udev rule via the existing script) + ./install.sh (root-refusing, pre-flight phase 1/6 then venv/models/kdotool/plasmoid/shortcut, exact fix printed on any miss). Pilot evidence in debug-captures/vs124-trial/ on the pristine vs77-off wayland guest: full install exit 0 (~15 min incl. 700 MB model fetch at ~700 kB/s), daemon started with engines ready + tray + status bus + overlay toast visible in screendump, idempotent rerun ~1 s, kdotool-removal failure path exits 1 printing the exact restore sequence. Mid-pilot fixes recorded in transcripts: fresh images lack gcc/kernel-headers/python3-devel (evdev sdist build) — package map now includes them and pre-flight probes headers; setup_env.sh's all-models gate blocked the old README order (fetch_models ran after) — install.sh tolerates models-only SETUP INCOMPLETE, existing scripts unchanged. Tested line: Fedora family end to end; debian/arch paths written + code-reviewed, first real run pending.

s2 owner ruling (simplicity): install-root.sh 39 lines (one package-manager call per family, tool output is the report; probe loops deleted), install.sh 59 lines (preflight + straight-line composition of the existing scripts; fetch needs the venv resolver (numpy), so setup_env.sh runs twice around fetch_models.sh — first pass prints SETUP INCOMPLETE honestly, second pass is the strict gate). setup_env.sh model gate now resolver-driven (same --print-required-models call fetch_models.sh stages by; key->path map carries a keep-in-sync comment; SETUP OK semantics unchanged, harness superset still passes). s2 pilot on the live-reverted pristine guest: root 82 s, install 14m43s (633+68+2.3 MB fetched, sum ok), daemon armed/disarmed over D-Bus, idempotent rerun 7 s via dnf 'Nothing to do.' + pip already-satisfied + fetch skip (exists), kdotool-removal exits 1 with the exact fix and restores. run_tests.sh ALL GREEN after every edit. Transcripts debug-captures/vs124-trial/*-s2.log.

Owner naming ruling: scripts renamed install-root.sh/install.sh -> setup-root.sh/setup.sh (git mv); headers state the program IS this folder and the scripts prepare machine + desktop only; docs synced; closing message now 'setup done.' Rename smoke on the still-installed guest: both scripts rerun clean, exit 0, 9 s. Desktop-launcher/autostart idea rejected by owner for v0.1.0 (stale Exec paths).

Final naming (owner): install-deps.sh (sudo: distro packages + uinput rule; named per the wide install-deps/install-system convention, privilege carried by sudo not the filename) + setup.sh (user part). setup.sh header now lists precisely what lands outside the checkout (widget, shortcut entry, models default <repo>/models - gitignored). Rename smoke on the guest: both scripts exit 0, 'system part done.' / 'setup done.', 8.5 s (debug-captures/vs124-trial/setup-rename-smoke2.log). Full gate green after rename.

Install section rewritten (owner: too much verbiage, repeated itself, ignored the release route): now acquisition (release archive OR clone) -> three commands -> one paragraph per script -> usage close; per-distro blocks and duplicated prose deleted (~95 to ~50 lines). Rewrite exposed a real gap: xclip (X11 paste helper, cited by troubleshooting.md) was in no package list - added to all three families in install-deps.sh; proven installed on the Fedora guest (rpm -q xclip). Anchor fixes in manual (heading is now ## Install).

AC5 nuance: fedora family exercised end-to-end; debian/ubuntu/arch lines + the python<3.14 hint are code-verified only, never run on an apt/Arch host - accepted risk (release notes say so). Owner ruling 2026-12-23: VM pilot evidence accepted, host reinstall waived - card closes on the guest proof. AC6 as-built differs from wording by owner request: README is one acquisition+command block (release-or-clone) rather than per-distro blocks; standalone scripts remain callable and were.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
One-shot install shipped in v0.0.1: sudo ./install-deps.sh (os-release family map -> dnf/apt/pacman + uinput uaccess rule via scripts/install-uinput-rule.sh) then ./setup.sh (pre-flight with fixing commands, venv, sha256-pinned models, kdotool via cargo where unpackaged, plasmoid, Pause shortcut door), then ./run. Proven on a pristine Fedora 44 kwin_wayland guest: pre-flight failure path, full success, idempotent reruns (8.5 s second pass), daemon arms with correct toast; kdotool-removal build path also proven. xclip gap found and fixed during README rewrite. Suite ALL GREEN. Known risk, stated in the release: apt/Arch package lines untested on real hosts.
<!-- SECTION:FINAL_SUMMARY:END -->
