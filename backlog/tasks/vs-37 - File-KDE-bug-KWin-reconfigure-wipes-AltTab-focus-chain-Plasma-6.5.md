---
id: VS-37
title: 'File KDE bug: KWin reconfigure wipes Alt+Tab focus chain (Plasma 6.5)'
status: To Do
assignee: []
created_date: '2026-11-27T00:11:00Z'
updated_date: '2026-12-29T00:43:00Z'
labels:
  - upstream
  - identity
milestone: m-11
dependencies: []
priority: low
type: bug
ordinal: 246000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Draft the report from the pinned source chain and file it at bugs.kde.org
(product: kwin). Full evidence: docs/research/kwin-finegrained-load.md §7 +
docs/research/kwin-reconfigure-scope.md; host proof 2026-11-26 (Fedora 43,
Plasma 6.5.x, X11): manual `qdbus org.kde.KWin /KWin reconfigure` causes a
black-screen flash AND destroys Alt+Tab recency — with identical window
uuid ({dd2d0d01-…} via /KWin queryWindowInfo) and identical pid/lstart
before/after, proving NO compositor restart.

Report body essentials:
- Repro: build a known Alt+Tab order; `qdbus org.kde.KWin /KWin reconfigure`;
  the chain is rewritten into window management order (cycle hits random
  windows until recency is re-established).
- Chain (kwin v6.5.0): Workspace::slotReconfigure (workspace.cpp:865) →
  evaluateWindowRules per window (:880-881) → Window::applyWindowRules
  re-applies unchanged values incl. setOnActivities (window.cpp:4429) →
  setOnActivities calls updateActivities(false) despite the guard at :3207
  covering only doSetOnActivities (:3214) → updateActivities →
  focusChain()->update(this, MakeFirst) unguarded (:3251) →
  makeFirstInChain rewrites global + per-desktop chains
  (focuschain.cpp:63-106).
- Suggested fix: skip updateActivities when the activity list is unchanged,
  or make applyWindowRules skip no-op re-applies.
- Secondary: one-second black flash on the same signal, decoration-reload
  path suspected (workspace.cpp:164 DecorationBridge) — not proven,
  mention as observation.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 report filed at bugs.kde.org (product kwin) and the report URL recorded on this card
<!-- AC:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
FIX SHAPE (2026-12-29 analysis): ~2-6 line diff in src/window.cpp. Recommended: extend setOnActivities' own unchanged-list guard (:3207 idiom) to cover the updateActivities(false) call at :3214 (hoisted 'changed' bool + if). Fallback A: inside updateActivities, touch focusChain MakeFirst (:3251) only when the recomputed effective list differs. Fallback B: compare before setOnActivities in applyWindowRules (:4429) — weakest, caller-specific. Sibling proof the early-return is the house style: setDesktops no-op re-apply early-returns unchanged (:4427/:713-717). Include ~30-line kwin autotest: build chain, reconfigure, assert order unchanged. Do NOT bundle the activateNextWindow perturbation (:4444-4447) or the unproven flash. STRONGEST ANTI-'WONTFIX' ARGUMENT: slotReconfigure is KWin's own consumer path for KDEPlatformTheme refreshFonts (workspace.cpp:247-252) and the [Xwayland] kwinrc watcher (options.cpp:91-92) - intended-reset semantics would mean a system font change officially scrambles Alt+Tab order; no maintainer designs that. CAVEAT before filing: all file:line refs pinned to v6.5.0; re-verify the code shape against current kwin master (may already be fixed in 6.6) and re-run the qdbus repro on the current Plasma build first. Optional strengthening probe: confirm System Settings -> Window Rules -> Apply lands on the same path (mainstream trigger). Fix surface only affects report quality: production is already zero-reconfigure (docs/research/kwin-finegrained-load.md section 8 protocol).
<!-- SECTION:NOTES:END -->
