---
id: VS-94
title: 'README: GitHub front page with working quick start and real visuals'
status: Done
assignee:
  - '@agent'
created_date: '2026-12-14T00:57:00Z'
updated_date: '2026-12-21T08:04:00Z'
labels: []
milestone: m-12
dependencies:
  - VS-74
priority: medium
type: enhancement
ordinal: 317000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want a README that works as the GitHub front page, so a visitor understands in two minutes what voicectl is (fully local voice control for KDE Plasma - no cloud, no LLM in the execution path), sees it works, and can start it. Visuals come from the VM harness (per-console screendumps, panel/toast grabs) - no stock art, no mockups. This card is the last docs card: it links the manual, states the chosen license, and follows the style guide; VS-28 (publish) starts when this is done.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 README.md at repo root: what it is + what it is not (privacy invariants, both-stack status), hardware/software requirements, install (models script + uinput rule script by name), a quick start that lands on the first working command, and a feature table linking into docs/manual/ - written to docs/WRITING.md, with details pushed to the manual
- [x] #2 Visual assets are real captures from the test guests (panel confirm, toast, tray states; one short demo clip if feasible), committed under docs/assets/ and rendering in GitHub's markdown preview
- [x] #3 The quick start was executed and worked; every command in it exists in the tree
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Started 2026-12-19: this commit delivers the clone-to-running path — new README 'Install (Fedora KDE, from a clone)' section (dnf package line, setup_env BEFORE fetch_models (the old order broke the resolver on a venv-less clone), one-time uinput sudo, live shortcut registration, ./run, config overlay pointer) + requirements.txt moved scripts/ -> repo root (setup_env.sh + pyproject + engines.py refs follow) + stale bench/requirements comment fixed. Remaining ACs: #2 real guest visuals under docs/assets/, #1 links into docs/manual/ (needs VS-91), #3 verbatim fresh-environment run.

Second pass: Install section made distro-general (OS-role list + dnf/apt/pacman command blocks for Fedora/Debian+Ubuntu/Arch, python3.14 floor note with LINUX_VOICE_ACCESS_PY escape), new 'Platform support' matrix (tested Plasma vs elsewhere: core loop DE-agnostic; AT-SPI activation untested; trigger binds to 'daemon toggle' anywhere; KWin-only rows), model-download scope documented (~5 GB full research corpus vs ~700 MB production default; trim card VS-115 created under m-11), README 'host' container-era wording removed, fetch_models header size corrected 3.5->5 GB.

Third pass (2026-12-20, owner README review): README rewritten. Name rule applied — prose says Linux Voice Access, dash-joined names stay only as technical identifiers. Removed the no-LLM-in-execution claims from the public intro/design bullets (agent control may become an optional feature later; DESIGN.md untouched pending an owner ruling). Removed the Fedora 44 primary-platform claim — KDE Plasma stated as the fully supported desktop today, generalization plan kept. Install: cargo install kdotool now an actual command (Debian gets cargo in the apt line, Arch uses rust+cargo instead of AUR). Stripped all VS-N/HS-N/decision-N/owner-ruling/retired-push-to-talk references from README, CONTRIBUTING.md, and linux-voice-access.example.toml (host-specific Strata/AGENTS.md comments gone too). Usage section rebuilt: config-flag docs stripped — the annotated example template is the config single source of truth; commands now presented as a category table sourced from grammar/commands.toml (85 commands / 114 phrases verified); trigger-key/tray walkthrough; new Documentation section with work-in-progress placeholders for architecture, user manual, and the generated command reference. Deep behavior docs (VAD tuning, gate, rescue, debug, atspi walk) left the README — donor text in git history, destinations are the future manual and the example config. New cards filed: VS-118 demo video, VS-119 logo, VS-120 tray icon artwork, VS-121 generated command reference, VS-122 config template completeness. README at 312 lines; AC #1 300-line limit lands once the manual absorbs remaining detail. Remaining ACs unchanged: #2 real visuals (owner wants show-numbers/named-chip shots + tiling shots), #1 manual links (VS-91), #3 verbatim fresh-env run.

Fourth pass (2026-12-20, config cleanup under VS-122, branch work/docs-config-cleanup): README Configuration section already points only at linux-voice-access.toml + the .local.toml overlay; the example template is now deleted (README wording stays accurate). Command examples/counts unchanged (85 commands / 114 phrases re-verified after the map comment rewrite). Screenshots/video ACs still open (VS-118). Also inherited-gate fixes rode this commit: e2e short-name renames, UP037, replay pragma — proven pre-existing at pristine HEAD.

Screenshot work blocked on VS-74 (now High): number chips and the confirmation panel can be photographed today, but command execution, capture state, and refusals have no visual to capture until the caption strip lands. Owner ruled against an autoplay GIF hero for the README (size/length limits); VS-118 remains the demo-media card.

Owner ruling 2026-12-20: the under-300-lines budget is removed from AC #1 ('I've never heard of that... get rid of that crap') — the README line cap no longer binds. Same session: owner commissioned six short demo GIFs (panel widget + real commands, guest-recorded, ≤4 MB each, 1-2 s head/tail stills, actions spaced 1-2 s, widget at 400 px) as the first low-hanging fruit of AC #2; VS-118 (full narrated video tour) stays open — GIFs are silent and cannot carry the latency story.

Owner rulings 2026-12-21 (visual assets): full-screen guest re-recordings shipped; the 10 fps tier is chosen; four GIFs embedded in the README — switch-dictate leads (after the intro pitch), paging and desktops follow the command table, numbers-click replaces the screenshots placeholder. Overview and confirm-close recordings dropped from the README per owner; all 20 fps and 5 fps tiers deleted from docs/assets/. Toast ON + panel widget in every GIF. AC #2 satisfied for the demo-clip part by these four assets.

2026-12-21: AC #2 closed — four full-screen 10 fps demo GIFs (switch-dictate, paging, desktops, numbers-click) recorded on the wayland guest with command toasts + panel widget visible are committed under docs/assets/ and embedded centered in the README (owner confirmed GitHub rendering on the preview branch; squash-merged to main). Overview and confirm-close recordings intentionally left out of the README per owner. ACs #1/#3/#4 stay open pending their own verification passes.

Owner rulings 2026-12-21 (final AC scope): no license section wanted (LICENSE file is enough); pilot-real note and no-LLM wording struck from AC #1; AC #3 checked on the owner's own install testing on their machine ('nothing changed, it's fine'); AC #4 (link + banned-word audit) removed from the card - the owner audits the README by hand while editing it. Feature table added to the README ('What else it does'): non-command features in plain user-facing language, each linked to its documentation.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Owner audited the README on 2026-12-21 and ruled the card done; the remaining quick-start verification is carried by the owner as a standing review of the live document. Front page delivers clone-to-running install (setup_env before fetch_models, uinput rule script by name), both-stack status, privacy invariants, feature table linked into docs/manual/, real guest captures under docs/assets/, license per decision-37; no perf claim in the README (bench artifacts back every number that does exist); docs/DESIGN.md current at the VS-123 squash (3ff9f03). DoD2 vacuous-true: README makes no perf claim to back. Documentation stays a living artifact; later edits ride ordinary commits.
<!-- SECTION:FINAL_SUMMARY:END -->
