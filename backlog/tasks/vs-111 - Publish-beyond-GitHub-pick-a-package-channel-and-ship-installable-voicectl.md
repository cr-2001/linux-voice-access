---
id: VS-111
title: 'Publish beyond GitHub: pick a package channel and ship installable voicectl'
status: In Progress
assignee:
  - '@owner'
created_date: '2026-12-17T10:28:00Z'
updated_date: '2026-12-26T20:13:00Z'
labels:
  - showcase
milestone: m-11
dependencies:
  - VS-28
priority: high
ordinal: 334000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a Fedora KDE adopter, I want to install voicectl from a standard package channel with copy-paste install steps, so that I can run voice control without cloning the repo or building a dev environment.

Technical context: voicectl is a session-integrated daemon (session D-Bus, the AT-SPI helper, kdotool/kglobalaccel, wpctl mute, tray, autostart). Candidates to compare: COPR (Fedora-native dnf), pipx console script, openSUSE OBS. The card opens with that channel decision, then implements the chosen channel. Note the FOSS constraint: model weights follow the existing first-run download flow, never bundled.

Packaging analysis (2026-12-26):
- Flathub OUT on capabilities. Three walls: (1) Flathub review will not grant the /dev/uinput access (needs device=all; global keystroke injection is a refused permission); wpctl global mute is also blocked by the filtered pulse permission. (2) Structural: the plasmoid and the KWin scripts are host-side components Flathub has no mechanism to distribute at all. (3) systemd --user lifecycle has no flatpak expression. The portal/libei input path (spike VS-129) is the only future sandbox route; not today.
- Direction chosen: plain RPM first, Copr second. The spec file is the work; Copr adds only repo metadata on the same RPM. Ship the unsigned RPM attached to the GitHub release now (dnf install ./file.rpm pulls deps fine; costs: once-per-install unsigned nag, manual file per release, no dnf-upgrade channel). pipx only covers the daemon half; OBS is for multi-distro needs; skip .deb until an Ubuntu request lands.
- RPM carries, mostly as files that already exist: udev rule TAG+=uaccess + modules-load line (from scripts/install-uinput-rule.sh - the sudo script step disappears), systemd user unit with %systemd_user_post, plasmoid under /usr/share/plasma/plasmoids/ (auto-discovered), KWin scripts under /usr/share/kwin/scripts/ (discovered; enabling is the wrinkle below), daemon + assets.
- Two wrinkles the spec must handle: (1) autostart - installing a user unit is trivial, enabling it for whoever logs in needs a global drop-in (etc/xdg/systemd/user wants-symlink) or an XDG autostart launcher - pick one. (2) KWin-script enablement is per-user KWin config no root scriptlet can write cleanly - the daemon first-run flow must do it (it already configures KWin settings).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A backlog decision records the chosen channel and the reason Flathub is in or out (capability analysis, not preference)
- [ ] #2 On a fresh Fedora VM, without cloning the repo, the channel's standard commands (e.g. dnf copr enable + dnf install, or pipx install) install the daemon; it starts and the tray icon appears
- [ ] #3 The package carries the repo license, adds no proprietary/cloud STT dependency, and does not bundle model weights
- [ ] #4 The README links to the channel's install steps from the public repo
- [ ] #5 After any decision that changes DESIGN.md architecture sections, the doc is updated in the same wave
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
