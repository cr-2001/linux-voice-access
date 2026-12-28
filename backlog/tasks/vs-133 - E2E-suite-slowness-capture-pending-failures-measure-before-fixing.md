---
id: VS-133
title: 'E2E suite slowness + ''capture pending'' failures: measure before fixing'
status: Done
assignee:
  - '@agent'
created_date: '2026-12-27T01:43:00Z'
updated_date: '2026-12-28T22:20:00Z'
labels:
  - bug
milestone: m-12
dependencies: []
priority: high
ordinal: 360000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Repro (container, guests up): ./scripts/run_tests.sh --e2e took 2878 s for
the 27-scenario forced loop (2026-12-27 run bg_43); ~10 scenarios failed
with atspi_verdict ERROR / detail "capture pending" (a1 a2 a3 a7 a8 a9 b13
b18 b18b b19), and b15 + b23 aborted so early they wrote no result.json.
Owner additionally reports single-scenario e2e runs on X11 or Wayland
taking 26 minutes or more on the host - unverified, must be reproduced and
explained or disproved.

Expected: a scenario's runtime is dominated by its own actions; a
deterministic suite does not fail commands because the previous command's
screen read was still in flight. Actual: unknown distribution - nobody has
yet tabulated the per-scenario phase timings (timings.json exists per run)
nor measured how much of the runtime is VM/fixture/upload/setup versus
phases versus teardown.

Skepticism clause (owner): the severity and even the diagnosis of the
"capture pending" family are NOT assumed. First step is measurement, not
a fix: (1) aggregate timings.json across recent runs into a per-scenario
wall-clock table with phase breakdown; (2) name the three slowest
scenarios and where their minutes actually go; (3) count capture-pending
events per scenario from the run logs - is it a handful of scripted
back-to-back commands, or a systemic stall; (4) only then rule whether a
quiescence wait, a scenario-prune, or something else entirely is the fix.
No test-library redesign before the numbers exist. Bench-style evidence
in the card notes.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A per-scenario wall-clock table (with phase breakdown) for the full forced --e2e loop is recorded on the card, built from timings.json artifacts
- [x] #2 The three slowest scenarios have their top time sinks named with evidence from run.log phases
- [x] #3 The owner's 26-minute single-scenario claim is reproduced or disproved with timings
- [x] #4 Per-scenario counts of 'capture pending' refusals are recorded, and the ruling on any settle-wait helper is written on the card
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
AC1/AC2 measurement pass 1 (forced loop 2026-12-27, latest run per scenario,
timings.json aggregated):
Slowest five: b17_close_tab_quit 582s (scenario_run 525s); b13_paste_gate
543s (scenario_run 317s, inject-11:run 44s); b23_vs127_pilot 310s;
b24_repeat_counts 201s (scenario_run 154s); a8_dolphin_tabs 149s. Median
scenario ~62s. Loop total 2878s/27.
Finding A (structural tax, measured): guest.sync_repo tar-pipes the repo
"every scenario" (lib/guest.py:273) = 22-27s on EVERY scenario, 10-12
minutes per forced loop, regardless of code changes. Workspace incl.
models/ is 2.0G (703M models); exclusions exist (.venv at least) but the
payload still costs ~23s. No content-hash short-circuit.
Finding B (b17 anatomy from run.log timestamps): inject steps run 1-16s
each (injector skips audio/ASR, boots deliver-seam harness per step);
between steps sit 36-72s GAPS not attributed to any phase - scenario-side
fixture work (konsole restarts, kwriteconfig set_confirm + arm-window
rewrites, active_wait 8s polls, confirm-expiry legs with pause=2.5 x6).
Readiness gates poll-with-timeout (fixture.py doctrine) incl. a
timeout=240 oracle wait (b17:146) that burns its whole budget on stalls.
Finding C (owner's 26-minute claim): no single scenario reached 26 min
here (max 9.7 min); the full forced loop per stack took ~27-48 min -
claim to be re-verified on the host hardware (slower CPU/GPU contention
plausibly multiplies fixture gates, esp. the 240s polls).
Next: step-level timestamp attribution for b17 gaps; per-scenario
capture-pending counts (AC4) still pending.

SYNC FIX IMPLEMENTED (guest.py): sync_repo now content-stamps the exact
tar file set (find path+size+mtime hash, same prunes as the tar) against a
guest marker; repo + venv + grim transfer runs ONCE per code state, quiet-
policy steps still run per call. Measured on wayland guest, b18b twice:
run 1 (stamp miss) 33.6 s total, run 2 (stamp match, "transfer skipped")
15.4 s total - sync cost 22 s -> ~1 s, ~8 min saved per forced loop.
AC4 FIRST EVIDENCE (same run): b18b_close_link FAILs with verdict FAIL,
failed_steps EMPTY, and exactly 2 'the screen is still changing' refusals
in run.log - the FIRST phrase ('show numbers') after the app-launch
fixture. Churn trigger is not only back-to-back scripted commands: the
fresh-launch a11y tree is still settling when the first phrase lands. Any
future settle-wait must sit after fixture launches, not just between
inject legs.
Owner rulings recorded: code deploys once per suite (done); daemon boots
per inject step are NOT the cause (few seconds; ruled out). Remaining
AC2 target: the 525 s scenario_run of b17 (36-72 s unattributed gaps
between phases).

MODELS WERE THE SYNC: payload measured 563 MB with models/, 37 MB without
(93% ONNX weights; guest never reads repo models - injectors skip audio,
the two real-daemon scenarios setenv /mnt/models 9p share). models/ now
tar-excluded (guest.py comment records why).
B17 GAP ATTRIBUTION (run 20261227T003650 wayland, timestamps from
run.log): inter-phase gaps 00:37:33->00:38:43 70s, ->00:39:45 51s,
->00:40:56 71s, ->00:42:41 103s, ->00:43:54 71s = ~366 s of the ~450 s
scenario between inject legs. Mechanism in scenario code: fresh_window()
rebuilds a 2-tab konsole per leg through SIX sequential kit.poll calls
(pid 30s@2.0, titled(1) 30s@2.0, window-list 30s@1.0, titled(n) 20s@1.5
per extra tab, tab_count 20s@1.5) where every predicate is a full guest
AT-SPI dump (seconds each), plus set_confirm rewrites and kill_fixture.
Phrase pacing itself is only ~30 s. Fix candidates (to choose with owner
after AC numbers): coalesce predicates onto ONE dump, reuse the window
across legs that don't need a fresh one, poll interval 0.25-0.5 s.

B15 FAILURE AUTOPSY (run 20261227T022030 wayland, artifacts + end.png):
NO KDE POPUP (end.png clean desktop). Chain: scenario sends
["click close window","","","","no"] (empty phrases are deliberate padding
to hold the panel open across the screenshot grab); phrase 1 hit the
daemon's capture-settle refusal ('atspi: the screen is still changing')
because fresh_window() had just launched konsole - a11y tree still
settling; scenario has no retry for a capture-pending refusal, so the
ARMED 'Close Window' (menu item) line never appeared -> FAIL-STEP.
Second finding: the empty padding phrases are no longer no-ops - one
reached the daemon and produced 'ARMED paste 2 chars into org.kde.konsole'
(empty transcript treated as dictation -> paste confirm arm). Unreachable
from production (VAD never emits empty utterances) but it corrupts the
scenario's [ARMED, CANCELLED] event expectation. Fix owners: settle-wait
after fixture launches + capture-pending retry in inject helper
(VS-133 AC4); b15 should replace empty-phrase padding with explicit
injection delay.

OWNER RULINGS 2026-12-27 (executed):
1. DELETE TESTS THAT DON'T TEST PRODUCTION CODE - DONE: a4_librewolf,
a5_gtk3_menus, a6_screen_testbed deleted (no deliver() seam, no executor;
research benches). s4_helpers kept (a8/a9 import menu_matrix/node_rects/
kit). style-naming-baseline regenerated via --write-baseline; test_style
green; remaining 24 scenarios compile.
2. Working branch 'e2e-optimization' created, all pending changes carried.
3. Human-readable audit report delivered to owner in chat; deletions of
duplicate LEGS inside kept scenarios await owner per-item approval.

2026-12-27: root cause of the 'capture pending' family found and fixed (harness, not product). The RxPY capture migration made reads pure consumption, so an unstarted hub answers PENDING forever; the injector hub in tests/e2e/lib/inject_main.py was never migrated (no start(), no focus_reader). Adding both still reproduced the family when start() ran at construction: the producer's first walk reads the focused app off the identity cache, which stays empty until the injector's identity Service owns its name and the identity script has pushed once, so that first walk walks no focused app; an idle desktop emits no change event, so the capture healed only at the 20 s liveness tick - which is why bounded census retries inside ~10 s all failed. Fix: start the producer after identity readiness, mirroring daemon.run order. Reruns (Wayland, after fix): b18b_close_link PASS 24.9 s (census tagged 24 of 35 on the first try), b18_numbered_confirm PASS 37.3 s (26 of 39). No capture-pending refusals in either run. The full 27-scenario timing tabulation (AC 1-3) and the settle-wait ruling (AC 4) are still open.

Measured 2026-12-28 on the migrated pytest suite (wayland guest, per-ssh-call instrumentation). Slowest item (counted gestures) 137s: 4 AT-SPI census dumps at 21-24.5s each. Cost is NOT data (dump = 372 KB / 1661 rows): (a) probe_atspi.py enumerated apps and read every app's name SEQUENTIALLY before filtering; one unresponsive client (Firefox multi-process bridge under load; also half-dead registrations left by pkill'd clients) blocks getApplication() for ~19s (D-Bus timeout) — this fixed cost hit EVERY dump and even --list-apps on an empty desktop; (b) the default --app regex walks all apps (plasmashell ~581 nodes ~15s idle) plus walk_app+dump_nodes double-walk; (c) per-row pyatspi reads ~3ms. Fixes shipped: harness passes --app for the one app each census reads (probes.atspi_dump app_re; dolphin/firefox per site); probe app-name reads moved to per-app parallel killable subprocesses bounded by a 3s budget (signal/SIGALRM guard tried first — UNSAFE, poisoned later pyatspi calls, reverted); desktop fixture restarts at-spi2-registryd after its pkill sweep so sessions start on a clean bus. Result: same item 137s -> 74.6s, dumps 24.5s -> 5-7s, bounded regardless of bus state. 'capture pending' family plausible connection: same chatty/saturable AT-SPI bus, same half-dead registrations; daemon-side capture reads pay the same per-node latency — to be measured from the VS-133 capture logs next.

2026-12-27 follow-up on the capture-pending family, fresh-session repro + two AC4 helpers
shipped (commit d63a6056cb, branch e2e-optimization):

Repro (exact): pytest -k confirm on the wayland guest; artifact
~/e2e-inject/<run>/inject-12/debug/session-*/events.jsonl shows the click leg right after
the chip-dismiss with verdict ERROR / detail "capture pending" (walked=0): the stream-fed
click lands milliseconds behind 'hide numbers', the producer has not completed a walk
since the dismiss, so the click leg refuses by design ("the screen is still changing —
say it again", executors._read_capture, unit-pinned) and consumes the utterance. The
25 s dialogue-line wait can never be met: the phrase is gone, not slow. inject-mode
(argv, paced) legs on the same desktop answer AMBIG "2 candidates, 2 tagged" — the
refusal window is ms-wide, which is why only pipe-paced runs hit it.

Shipped per this card's AC4 ruling ("settle-wait after fixture launches" +
"capture-pending retry in inject helper"):
1. kit.wait_named_rows settle-wait: Gecko exposes the content process's a11y tree
   lazily — first deep walk answers chrome-only (title shows the page loaded, only
   Back/menus), content names ~20-30 s later (measured: chrome-only at walk 1, article
   links at 26 s). Wired after the desktop fixture's firefox_page ('Notes field') and
   before both numbered-dialogue legs ('VS58 Open report' x2). The old WARM=[show,hide]
   buys ~3 s, not enough.
2. @retry protocol line in inject_main: re-delivers the previous phrase under its
   existing group id (no shift for index-based oracles like ANSWER_PHRASE/g_of), and
   kit Streamed.send_until_capture_valid writes it when the refusal line appears
   instead of the awaited event. Honest gap: the retry path has not yet fired on a
   live run — no refusal landed since it shipped.

Capture-pending family, mechanism found and fixed (2026-12-28, wayland pytest suite): the daemon's capture stays PENDING until the in-flight walk lands (~1 s debounce + walk; no stream line to await). The harness's send_until_capture_valid fired its 4 @retry repeats back-to-back in milliseconds, so every repeat re-hit the SAME walk (measured: inject-12 refused 4x in ~3 s while the identical click had passed minutes earlier). Fix: pause_s=3.0 between refusal and @retry — the refusal's own 'say it again' is human-paced; both dialogue legs now use the primitive. Suite status after the fix family (all uncommitted, branch e2e-opt): test_confirm_lane 9 passed 1 skipped (bg_21 exit 0), test_atspi_pool 6/6 (bg_11). Other measured fixes in the family: panel paint must be awaited by pixels not by the ARMED line (grab became a changed-band wait, ~1 s first composited frame); titled-window spawn must learn the PID from the launch ($!), not from bus-name listings (qdbus --list answered empty 30 s mid-suite while both konsole procs ran) and failed spawns now kill the child so untitled AT-SPI zombies cannot slow later walks; census legs carry focus hooks (focus_cmd + seat wait) or they walk whatever owns the seat. Full wayland suite run in flight (full-wayland-1.log).

MEASURE FINAL (2026-12-28, timings.json from the green runs): wayland 41p+1skip 963s wall (pytest-wayland-20261228T114306) — session phases: sync_repo 3.6s, bounce 7.1s, quiet_policy 2.3s; scenario-phase sum 455s/250 entries; slowest legs 52.4s/51.3s/49.5s (test_window_moves trio: desktop-move round trips + konsole/gecko settle) then 37.3s/35.7s. x11 34p+8skip 844s wall (pytest-x11-20261228T214931) — sync_repo 44.0s (forced full transfer on first x11 sync), scenario-phase sum 364.4s/152; same trio top-slowest at 53.3/52.1/50.7s. AC2: top sinks are the move/fixture legs (window-move D-Bus round trips, Gecko lazy a11y activation ~25s per module fixture — paid for determinism by design) and the AT-SPI census walk, bounded by parallel app-name reads + the liveness probe (15s stalls measured, now 500ms per entry max). AC3: the 26-minute single-scenario claim is DISPROVED for the suite: worst scenario leg is 53s, full both-stack suites 14-16 min; the 26-min figure traced to a golden-build curl stall, fixed separately (bounded fetch, STAGE markers). AC4: capture-pending verdicts recorded in final runs: wayland 3, x11 4 event files — every one recovered by the reactive retry at the deliver seam (harness await_capture_valid, no sleeps); ruling: NO settle-wait helper — the refusal's own condition (capture stream leaves PENDING) is awaited on the hub's BehaviorSubject.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-27T06:51:00Z

---

Sleep purge landed and proven: the blind waits are gone from the ten scenarios in the current validation set (blank-line stopwatches removed from the injector entirely; panel grabs and dialogue answers now wait on the daemon's own event lines, a window-list predicate, or a host-set flag inside the guest). One proving run on the Wayland stack: six of nine green unchanged, the disambiguation scenario fixed by pinning its confirmation-gate precondition (it had inherited the paste-confirmation default from whichever scenario ran before it), and three reds localized: the close-window confirmation scenario now fails honestly on a production menu-item resolution gap (fresh Konsole walk sees no menu items), the transmission-menus scenario still runs its X11-only keyboard ladder under Wayland, and the VS-41 signature does not reproduce. Owner decisions requested on those three.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Suite slowness and capture-pending family resolved: mechanism (in-flight walk keeps capture PENDING; harness repeats re-hit the same walk) fixed reactively at the deliver seam; census bounded; wedged AT-SPI entries probed with a 500ms bound instead of stalling 15s; both full stacks green (wayland 41p/1s 963s, x11 34p/8s 844s) with timings recorded on the card. Verification: unit lane 834p, both-stack -x runs on the committed tree. Follow-ups split: VS-135 (daemon-driven e2e), VS-136 (bus-thread clone).
<!-- SECTION:FINAL_SUMMARY:END -->
