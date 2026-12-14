---
id: VS-6
title: 'Voice B5: AT-SPI menu-bar probe (Accerciser, Qt bridge, a11y registry)'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-27T05:50:00Z'
labels:
  - stt
  - h
  - research
  - from-HS-79
milestone: m-5
dependencies: []
priority: low
ordinal: 79000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Probe AT-SPI menu bars, so menu-driven apps become voice-operable app-agnostically.

Work item from the docs/voice-control-plan.md plan of record.

---
Migrated from probe HS-79 2026-11-25 (plan HS-176). Original created 2026-11-08T05:14:00Z, last updated 2026-11-08T07:44:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Accerciser sees the Dolphin menu tree, the Qt bridge is on, and doAction() fires a menu item without keystrokes; the Plasma (QML) shell is explicitly out of scope.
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
2026-11-02 AT-SPI AS THE APP-LEVEL SURFACE (user insight: menu bars): AT-SPI2 = the standard D-Bus a11y protocol, present on Fedora by default; typed per-widget interfaces Action (doAction(i) executes WITHOUT keystrokes), Text, Value, Component, Selection, Table, DocumentWeb; Python client = pyatspi (packaged, fits the py3.14 daemon); inspector = Accerciser (dnf).
Menu-bar voice lane (v1.5): Qt-Widgets apps (Dolphin, Konsole, KWrite) expose the menu bar (mnemonics = the Alt strings). Design: "file menu" → walk children (names from the live tree) → "new tab" → doAction. App-agnostic, keymap-free, overlay-free = the Android AccessibilityService model on Linux primitives.
Design refinement: the TOML map = the curated INTENT layer; AT-SPI = the runtime app-action surface — the missing DE "catalog" generated from the apps themselves.
VERIFY on box (B1, cheap): does Accerciser see the Dolphin menu tree? Qt bridge state (QT_ACCESSIBILITY / QT_LINUX_ACCESSIBILITY_ALWAYS_ON), busctl --user status org.a11y.atspi.Registry; Chromium/Electron need --force-renderer-accessibility; Firefox auto-enables Gecko a11y when a client appears; Flatpak needs the a11y socket permission; Plasma shell (QML) tree = weakest, do not plan against it.
Deferred, not adopted: numbers-direction (qutebrowser :hint = free win; Firefox/KDE-app hints = a real project, reuse neru later, never a rewrite).

Migration provenance (wave 2, plan docs): source docs/voice-control-plan.md, phase .

Phase detail (restored from pre-rewrite description): B5 / v1.5 app-level surface

Research pass 2026-11-27 (three source-read agents) corrects this card's VERIFY assumptions: (a) no toolkit wakes on 'client appears' — at-spi2 >= 2.61 flips org.a11y.Status IsEnabled when a client REGISTERS EVENTS, and Qt6 (dbusconnection.cpp checkEnabledState) reacts at runtime; (b) QT_ACCESSIBILITY is a Qt6 no-op (qtbase v6.9.0 grep) — Chromium-only env gate; (c) Chromium tree-build detect is an orca /proc scan + GetRelationSet/GetAttributes on-demand hook; flag = guaranteed lane; (d) Firefox gates on IsEnabled too (+force_disabled pref); ScreenReaderEnabled removed in at-spi2 2.62. Host work reduced to the §1-§5 runbook in bench/ATSPI-PROBE.md (probe: bench/probe_atspi.py).

2026-11-27 host probe complete (bench/results/atspi.md + atspi-2026-11-27.json). AC#1 evidence: Dolphin menu tree walked (named 97-99%, menu bar File..Help), doAction(0) [ShowMenu] opened Help with zero keystrokes, 'Delete' refused by blocklist. Deviation: Accerciser not installed on host — bench/probe_atspi.py is the same libatspi client path, cross-validated by Orca 49.7 reading all probed UIs. Root cause of earlier ghost trees: probe childAtIndex vs getChildAtIndex (fixed 87ed3c8), NOT an app problem. Ruling: decision-10.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
AT-SPI readability + doAction proven on the real host across Qt (konsole/kate/dolphin/kcalc/plasmashell), GTK (transmission), Gecko (Firefox Flatpak incl. web content, 593 Text nodes) and Electron (VSCodium after frame getAttributes() wake-poke 2->215 nodes). Enable contract ruled in decision-10: daemon writes IsEnabled=true at start + keeps an event-listening AT client; Chromium wake-poke before walk; no QT_ACCESSIBILITY wrapper (Qt 6.10.3 ignores the flag on this box). Coverage numbers fix m-5 design: VS-24 names-first GO, VS-8.2 generated labels + region scoping, VS-25 Selection-interface list rows. Probe tool committed with runbook v3.1.
<!-- SECTION:FINAL_SUMMARY:END -->
