---
id: VS-101
title: >-
  Research: eye tracking as a supported input method — webcam vs dedicated
  tracker
status: To Do
assignee: []
created_date: '2026-12-15T00:33:00Z'
labels:
  - research
  - input-methods
dependencies: []
ordinal: 324000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want to know whether gaze can join voice as an input method for voicectl, so that a "this" pointing channel (gaze plus grid or dwell selection, the way the neru grid engine works) can be planned on evidence instead of guesses.

voicectl selects on-screen targets by spoken name; it has no pointing channel. Eye tracking would supply one. Open questions this research must answer: (1) can webcam-based gaze tracking (consumer webcam, FOSS tracker, IR illuminator optional) reach usable accuracy on this host — Fedora 44 KDE, kwin_wayland primary / kwin_x11 secondary; (2) is dedicated hardware (Tobii or equivalent) required, and what does Linux support for it actually look like; (3) where would a gaze source plug into the daemon (the [ptt] source listener pattern, the delivery-backend stack gate) without breaking the Wayland-first rule.

Constraints the findings must be checked against, each explicitly: FOSS non-negotiable (open code AND model weights — vendor SDKs and proprietary weights are blockers to be named, not footnotes); privacy invariants (camera frames carry transcript status: never persisted, never networked, sensor off outside active sessions — say how each option satisfies that, or that it cannot); host GPU/thread budget (the local LLM server owns the GPU; tracker cost per frame must be stated); least privilege (camera device access is a new privilege: uaccess/udev/group implications, recorded owner OK required before any build).

Hardware truth unknowns to resolve with owner-run one-liners, never assumed: webcam make/model and exposure/auto-focus behavior, USB device inventory (any IR-capable device), idle GPU headroom.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A research record committed at docs/research/eye-tracking.md answers all three open questions (webcam FOSS feasibility with named projects/models and accuracy + CPU/GPU cost; dedicated-tracker Linux support incl. Tobii driver/SDK status; daemon integration surface behind the stack gate)
- [ ] #2 Every option carries an explicit FOSS verdict against the open-code-AND-open-weights rule; proprietary parts are named as blockers or gaps
- [ ] #3 Privacy section states, per option, how camera frames stay unpersisted, unlogged and unnetworked, and how the camera is held off outside active sessions - or states plainly that the option cannot satisfy it
- [ ] #4 Host facts (webcam make/model, USB inventory, GPU headroom) are cited from owner-run command output, or marked not-verified
- [ ] #5 A recommendation picks one path (webcam FOSS / dedicated tracker / park) with a falsifiable next-step spike, or documents why no path qualifies
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
