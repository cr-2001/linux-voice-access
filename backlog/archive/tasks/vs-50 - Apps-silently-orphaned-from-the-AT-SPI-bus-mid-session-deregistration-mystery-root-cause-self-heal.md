---
id: VS-50
title: >-
  Apps silently orphaned from the AT-SPI bus mid-session (deregistration
  mystery) - root cause + self-heal
status: To Do
assignee: []
created_date: '2026-11-27T22:53:00Z'
updated_date: '2026-11-29T22:49:00Z'
labels:
  - bug
  - needs-research
milestone: m-5
dependencies:
  - VS-49
type: bug
ordinal: 260000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Symptom (owner-confirmed 2026-11-28)
Qt/GTK apps that were on the accessibility bus DROP OFF mid-session while still running: click/focus/what-can-I-click return NOTHING for them ('no app on the accessibility bus matches dolphin'), yet FRESH instances of the same apps work perfectly (owner relaunched Transmission, Dolphin, Konsole - interface click commands all worked). Firefox/codium keep working across the whole session. Our code is exonerated: probe enumeration code byte-identical to the working day-time runs; matcher verified by simulation against the real names (bench/GATE-REGRESSION-1.md); same fresh probe process sees nothing.

## Evidence timeline (all in bench/GATE-REGRESSION-1.md + debug-captures + bench/results/apps-list.txt)
- 12:03 local: 'transmission-gtk' visible on the bus (working session).
- 17:10 local: konsole vanishes from the bus INSIDE a session where Firefox still works - before any of the evening builds.
- ~22:13: Dolphin + Transmission open: bus = Firefox, codium, kate(x2, children=0 ghosts), portals, our daemon.py. No dolphin/transmission under ANY spelling.
- Relaunching each app fixes it; the orphaned ones never come back by themselves.
- The same probe run warns: AT-SPI: Unable to open bus connection: /run/user/1000/at-spi2-K5L5Y3/socket - a RANDOMIZED path the installed at-spi2-registryd 2.58.9 can never create (it uses the fixed $XDG_RUNTIME_DIR/at-spi/bus_<display>; bus-launcher.c:549-575) => some live process still holds an address from an older launcher generation.
- Ghost failure mode also observed: kate present as app node with children=0 (registered shell, no tree) - third mode alongside full-absent and working.

## Hypotheses to settle (report ~90% 'two bus generations'; which component leaves the stale address is open)
H1 at-spi-bus-launcher/registryd restarts mid-session (upgrade? crash-respawn?) -> running Qt/GTK apps keep the dead address forever (they resolve once at startup); GTK3/Qt6 have no re-registration logic.
H2 X root window property AT_SPI_BUS stale -> fresh clients warn then fall back to session-bus org.a11y.Bus.GetAddress and land on the live bus (matches probe behavior), apps started when the property was live sit on the dead generation.
H3 something deregisters specific toolkit apps without a bus change (would also explain kate ghosts) - needs the verification block to rule in/out.

## Verification block (owner-pending; paste with apps open)
xprop -root AT_SPI_BUS ; busctl --user call org.a11y.Bus /org/a11y/bus org.a11y.Bus.GetAddress ; busctl --user list | grep -c org.a11y.atspi.Application ; systemctl --user status 'at-spi2*' --no-pager ; journalctl --user -u 'at-spi*' --since yesterday | tail -40 ; tr '\0' '\n' < /proc/$(pgrep -x dolphin|head -1)/environ | grep -i spi || echo no-AT-SPI-env
Decision matrix in bench/GATE-REGRESSION-1.md (addresses match + more Application names on bus than probe lists => registry-side lie; app environ clean of AT_SPI while firefox has traces => startup-generation story; two addresses => H2).

## Fix directions (explore AFTER root cause; owner wants a real fix, not just docs)
1. Detect + tell: VS-49 (bus inventory + resolved-bus-address logging) makes orphaning visible in captures and speech ('...relaunch it' hint) - ships first regardless.
2. Self-heal options: can the daemon nudge an orphaned app to re-register (e.g. toggle org.a11y.Status IsEnabled / ScreenReaderEnabled on the session bus - GTK atk-bridge watches these)? Does sending a synthetic focus event via xdotool make Qt rebuild the tree (kate-ghost case)? Investigate upstream at-spi behavior + Fedora packaging of at-spi2-core units; consider upstream bug report with our evidence.
3. Prevention: document/verify launch ordering (apps after a11y bus up), check whether our IsEnabled write or a session resume interacts with launcher restarts.
## Acceptance
Root cause named with evidence (which component, which event); a fix or reliable self-heal path implemented or an upstream issue filed with our repro; VS-39 (LibreWolf invisible) cross-referenced or differentiated; capture from a live orphaning event via VS-49 logging.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Owner ruling 2026-11-29: cancel. The shipped half is VS-49 (bus_apps trace + relaunch remedy in the failure speech); the owner saw orphaning exactly once during heavy a11y testing and never again - too rare to fund deeper research. Operational fact stays recorded in VS-49's notes and the DESIGN changelog.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-27T23:21:00Z

---

First self-captured evidence (no owner commands needed): session-20261127T231850 sidecars g0/g1 show orphaned Dolphin AND Konsole absent from the bus inventory while Firefox/Chromium/kate(1) sit on it — per-app selectivity inside one live session, new constraint for the H1/H2/H3 matrix (a bus-wide death would also drop Firefox; fresh kate re-registered with children=1 next to a stale kate ghost with children=0).

---
<!-- COMMENTS:END -->
