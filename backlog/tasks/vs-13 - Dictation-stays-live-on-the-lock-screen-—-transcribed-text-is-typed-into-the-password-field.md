---
id: VS-13
title: >-
  Dictation stays live on the lock screen — transcribed text is typed into the
  password field
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
labels:
  - from-HS-HS-161
milestone: m-0
dependencies: []
priority: high
ordinal: 221000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voicectl to stop accepting and delivering dictation while the session is locked, so that spoken words never end up in the kscreenlocker password box. Field report 2026-11-25: with the screen locked, held PTT still records and transcribes and the synthetic keystrokes land in the lock screen password field. Two harms: junk input into the password prompt (failed-auth noise, possible lock-out triggers) and private speech captured while the machine is supposed to be sealed. Fix candidates (verify first): systemd-logind LockedHint (loginctl show-session -p LockedHint) as the gate source, checked at capture start and mid-hold; KDE screenlocker DBus as fallback. Cover the paste path too: clipboard delivery plants dictation text in the clipboard across the lock. Acceptance: locked means PTT inert (no capture, no delivery, one log line per blocked attempt); unlock restores normal; existing tests + replay unchanged.

---
Migrated from probe HS-161 2026-11-25 (plan HS-176). Original created 2026-11-25T00:43:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
