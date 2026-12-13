---
id: VS-42
title: >-
  Upstream bug report: libatspi 2.58.9 double-free SIGABRT in event pump during
  heavy tree walks
status: To Do
assignee: []
created_date: '2026-11-27T18:01:00Z'
updated_date: '2026-12-13T08:37:00Z'
labels:
  - bug
  - upstream
  - needs-host
milestone: m-11
dependencies: []
priority: low
ordinal: 252000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Context
Two daemon crashes in one host debug session (2026-11-27, Fedora 43, at-spi2-core 2.58.9, Firefox 145.0b7, Plasma X11). Core dump (thread 409100): abort <- tcache_double_free_verify <- g_free <- _atspi_dbus_handle_event <- process_deferred_messages <- _atspi_dbus_call <- atspi_accessible_get_role_name <- gi <- our worker thread. Native double-free inside libatspi's own deferred-event handling, triggered during a read-only accessibility walk while Firefox was navigating (tab opened, context menu used). Reproduced at normal usage scale: two crashes in ~10 minutes of browser testing.

## Usage audit (why this is not caller misuse)
Single-threaded calls (one worker thread; no concurrent access). Only documented read accessors (role/name/child/index/states) + do_action. No event listeners, no cache/lifecycle management, no raw D-Bus via the C API. Load profile: bursty full-tree synchronous walks (up to 6000 nodes, ~30k bus calls in <3 s) with no GLib main loop - supported dogtail-style automation; upstream NEWS 2.59-2.62 shows repeated double-free/use-after-free fixes in this same event-dispatch area, and 2.61.0 added atspi_set_g_main_loop_reentrancy for exactly this call pattern. No existing upstream report matches this trace (searched). Related crash reports from similar loads: Ubuntu LP #2158636 (libatspi SIGSEGV during heavy dogtail automation), Debian #1153690 (AT-SPI Properties.GetAll crashes Qt6 apps).

## Deliverables
1. Minimal standalone reproducer (python + gi Atspi, no voicectl code): walk Firefox's tree hard while it navigates; confirm the abort reproduces outside our codebase.
2. Check gitlab.gnome.org/GNOME/at-spi2-core issues for duplicates on '_atspi_dbus_handle_event' double-free; link or file the report with: stack trace, Fedora build info, Firefox 145 + Wikipedia scenario, reproducer, notes on 2.59-2.62 fix churn in the area.
3. Record upstream response in this card.

## Notes
voicectl itself is hardened independently: AT-SPI moves to a helper subprocess (crash = one log line + auto-restart, never a dead daemon), so this card is ecosystem goodwill + knowing when a fixed at-spi2 reaches Fedora, not our own mitigation.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
