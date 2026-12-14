---
id: VS-57
title: >-
  Answer surface: 'what can I click' results must display on screen, not in a
  terminal
status: Done
assignee: []
created_date: '2026-11-28T02:33:00Z'
updated_date: '2026-12-09T03:35:00Z'
labels:
  - needs-research
  - ux
milestone: m-5
dependencies: []
priority: high
ordinal: 267000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner story (2026-11-28)
"The answer format is a completely separate story. Because we need to define how the answer format will be displayed. It is not good UX that it is displaying in a terminal. It needs a pop-up or something or some kind of Plasma bar element."
Today results print to the daemon stderr (visible only because the owner runs the daemon in a terminal). That is the accepted surface no more.

## Scope - decide the surface FIRST, then build
Candidate surfaces to evaluate (research, then owner picks):
1. Plasma desktop widget/applet the daemon pushes to (native feel; but a custom applet is real Plasma QML work).
2. Transient on-screen panel drawn via the existing KWin script surface (src/voicectl/kwin_script/ - already the repo-established drawing path; dismissal semantics can match the future "show numbers" overlay so the two merge cleanly).
3. System notification with text (cheap; length-limited; no click-through to a number).
4. A small standalone always-there window (violates the no-frameworks lean; last resort).
Constraints: works under kwin_x11 now and does not worsen the kwin_wayland port (decision-9 both-stack rule); nothing on screen when idle (owner's mic-indicator bar: surfaces must earn their pixels); content is the ANSWER (names/counts), never a status duplicate.
Depends on: the speech-first answer card (what is spoken) - this card is where it is SHOWN; VS-24.1 ranking decides the order.

## Acceptance
- Owner can read a full answer after "what can I click" with no terminal in the loop, in both a browser and a file manager;
- surface dismisses on its own (timeout or next utterance) and never covers the thing being clicked;
- chosen surface recorded as a backlog decision before implementation.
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
OWNER QUESTION 2026-12-01: overlay/panel implies first GUI elements — what toolkit? Researched options: (1) KWin scripting scene overlay = repo-established path: src/voicectl/kwin_script/main.js already speaks DBus to the daemon (org.voicectl.Identity) under BOTH kwin_x11 and kwin_wayland; labels/text items drawn in the compositor's own scene (client windows can't float over others on Wayland anyway); dismiss-on-mouse/keyboard is trivial there because KWin sees all input (matches the Windows dismissal ruling); zero new dependencies; data flow = daemon pushes rects+numbers/names (it already has rects from AT-SPI) over the existing DBus seam. Risk to spike: hundreds of QML Text items (fine at overlay scale; walk caps already bound the count). (2) layer-shell client (GTK+gtk-layer-shell or Qt) = real top-layer windows, works on KWin, but adds a GUI toolkit + a second process + per-stack testing; fallback only if (1) spikes out. (3) Qt/PySide plain window: cannot overlay on Wayland without layer-shell, against no-frameworks lean - out. (4) tkinter: no Wayland overlay story (XWayland only) - out under decision-13 both-stack rule. RECOMMENDATION: (1), with VS-8.2 as the go/no-go spike (it already scopes AT-SPI rects -> overlay -> doAction). VS-68's confirmation dialog + VS-58's ambiguity labels then need no new stack at all.

MECHANISM CORRECTION 2026-12-01 (post owner-question research): the pure-JS scripting API's OWN drawing surface is thin (its documented primitive is a single outline rectangle - develop.kde.org KWin scripting API; the KDE-discuss thread 'Help with QML drawing in KWin scripting' 2025-01-31 shows the window-hack dies on Wayland). The FULL-Qt-Quick-in-the-scene tier is KWin's DECLARATIVE EFFECTS: a QML effect package (dir of qml+metadata, NO compilation) runs real Qt Quick items in the scene graph - designed exactly for 'effects that have fancy user interfaces' (Vlad Zahorodnii, 2024-03, 'How to write a QML effect for KWin'), loadable/unloadable at runtime over DBus (org.kde.kwin.Effects). Revised recommendation: daemon -> DBus -> tiny QML EFFECT for overlay labels + VS-57 panel + VS-68 confirm; the existing JS identity script stays as-is. VS-8.2 spike must answer: global scene attachment vs per-window scene views (KWin 6 scripting grew scene-view APIs post-6.0; effect tier has the scene either way), input-filter hookup for dismissal, and label perf at a few hundred chips.

DEEP RESEARCH VERDICT 2026-12-01 (both reports: local://kde-overlay-mechanisms.md + local://agnostic-overlay-options.md). DECISION MENU: [A RECOMMENDED] KDE-native declarative QML EFFECT (KWin/Effect package, root SceneEffect - per-screen delegates, any QtQuick item at screen coords, transparent delegate draws over the live scene; runtime control via org.kde.kwin /Effects loadEffect/unloadEffect/toggleEffect DBus (org.kde.kwin.Effects.xml, effecthandler.cpp:132-134); exists since KWin 6.0 -> Fedora 41-44 all ship it; no compiling; ZERO new dependencies; both stacks per source (QuickSceneEffect::supported()=true backend-agnostic, kwin_x11 [INFERENCE]). KDE's own production proof: overview, desktopchangeosd, showfps, magnifier HUDs draw scene-wide. Community overlay practice confirms the tier works (kde-snap-overlay click-through fullscreen zones, KZones family) though KDE devs' 2025-01 'no supported overlay mechanism' statements refer to the JS-script tier - the EFFECT tier is the supported door. Risks: no script/effect hot-reload (kwin-notes pitfall); 2 input [INFERENCE] cells = VS-8.2's hardware checks (Keys-focus to delegates; mouse pass-through where no handler). Data channel: effect reads chips from a new org.voicectl DBus interface via the org.kde.kwin DBusCall/callDBus (daemon already owns that bus). [B FALLBACK] standalone layer-shell helper process (gtk4-layer-shell GI Python, Fedora-packaged; one overlay-layer surface, keyboard_interactivity=none, input region=chip rects; kwin_x11 side = same helper, keep-above/DOCK window; neru/KOverlay/clack prove it) - costs: GTK4+gi dependency quarantined in helper, helper process to supervise, and it does NOT solve dismissal any better (global keys need evdev there too). [C DEAD ENDS, proven negative]: no overlay portal (full portal XML inventory), no AT-SPI drawing interface (19-interface enumeration), plain Wayland windows can't float, X11 override-redirect is X11-only. DISMISS POLICY (independent of A vs B, pick later): tier-1 voice-session-end + global hotkey + auto-expire = NO new privilege; tier-2 'dismiss on ANY physical key' needs evdev (input group, AGENTS.md #4 owner-OK gate) or a C++ InputEventSpy effect (compile; not for now). Confirmation panel (VS-68) = different input needs (real focus): PlasmaCore.Dialog script window (desktopchangeosd/snap-overlay pattern) - decide at VS-68 design.

PARKED FOR OWNER DELIBERATION 2026-12-01: A-vs-B decision deferred deliberately. Leaning B (layer-shell helper) after prior-art review: protocol frozen v5, KWin support first-class + live bug traffic, input-region click-through spec-guaranteed (A's riskiest cell), neru/KOverlay/clack prove it. A (SceneEffect) stays the zero-dependency alternative. neru deep-read (docs/contributing/platform-internals.md): its GTK-app compatibility = app cooperation made IRRELEVANT - discovery = best-effort AT-SPI walk PLUS screen OCR fallback (tesseract+contour over ScreenCast-portal capture on KDE); activation = pixel pointer injection (libei via RemoteDesktop portal on KDE, zwlr_virtual_pointer wlroots, XTest X11); overlay = layer-shell+Cairo per-backend-gated (OR-window X11, Xwayland+shell-ext GNOME). Consequence: overlay choice does NOT fix our GTK semantics blindness; only dropping semantics does (pixel-click/OCR tier - see VS-56 ruling for the UX side). neru-import question settled: MIT-licensed (legal trivial) but wrong shape - a full grid/vim pointer product taking the input-group evdev privilege as normal; repo scope rule 'reference/donor, don't fork into daemon' stands; BORROW: surface pattern, per-stack gating, portal ScreenCast + libei lessons, KWin-seam geometry (already ours). Also recorded: neru proves the evdev proxy (input group) is a viable path IF dismiss-on-any-key is ever mandated - privilege question then explicit for owner. Both reports: local://kde-overlay-mechanisms.md, local://agnostic-overlay-options.md.

Superseded by the VS-8 hint overlay, owner ruling 2026-12-09 ('show labels' - the implemented phrase is 'show names' - answers 'what can I click' on screen: named chips on the elements themselves, no terminal in the loop). Surface decision landed as decision-21 (layer-shell helper, display-only chips) under decision-12's numbered-snapshot model. Dismissal (focus change / hide numbers) and non-occlusion (input-transparent overlay layer, no exclusive zone) hold as built; verified on the real host and guest. General answer text (counts, groups, disambiguation) stays spoken - VS-58; VS-68's confirmation surface reuses this overlay.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed as superseded: the on-screen answer surface for enumerated results is the VS-8 hint overlay, merged to main 18b8a28 and verified by the owner. Remaining answer-format work is tracked by VS-58 (spoken counts/groups) and VS-68 (confirmation lane), both unaffected by this closure.
<!-- SECTION:FINAL_SUMMARY:END -->
