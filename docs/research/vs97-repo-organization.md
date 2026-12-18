# VS-97 companion audit: repo organization (code reuse, bloat, structure)

Scope: all of `src/linux_voice_access/` (~16.9k lines, 33 modules), `tests/`, `scripts/`, and the
config surface (`linux-voice-access.toml` + `linux-voice-access.example.toml` + built-in defaults). This is a
static-read audit: no tests were run and no file outside this report was touched. Every
claim carries a `file:line`. Detection-stack behavior (is the VAD+rescue+preroll+gate stack
reducible) is owned by the sibling report `docs/research/vs97-architecture-review.md`;
where a structural fact touches that stack, this report records only the organizational
consequence. No LSP server is available for this repo, so call-graph claims come from
`grep`/`ast` scans over `src`, `tests`, `scripts`, and `vm`.

Verdict in one line: the codebase is unusually well documented and near-dead-code-free, but
two files (`daemon.py`, `atspi.py`) concentrate most of the risk, configuration reading and
defaults are copy-pasted in five places with one real default-value drift already visible,
and the top-level `README.md` contradicts shipped reality.

## 1. Module map

Cohesion verdicts: "cohesive" = everything in the file belongs together; "two jobs" = the
file has independent responsibilities that do not call each other.

| Module | Responsibility | Cohesion | Imported by |
|---|---|---|---|
| daemon.py | live pipeline orchestration, `LiveSession`, config accessors, maintenance CLIs | two jobs (flag F5) | nothing (entry point) |
| atspi.py | named activation: bus enablement, pyatspi/gi backends, config, name resolution, tree walk, hub/IPC | layered but huge; banners at 374/944/1145/1647 | daemon, executors, atspi_host |
| atspi_host.py | crash-isolating child process for libatspi | cohesive | nothing (run as `-m`, imports atspi.py:74) |
| executors.py | `keys`/`kde`/`launch`/`geometry` subprocess executors (1-736) + AT-SPI hint/confirm lane with process globals (737-1461) | two jobs (flag F1) | daemon, kwinscript (private `_KDE_TOOLS`, executors.py:123), tests |
| text.py | paste executor: chords, clipboard (xclip/wl-copy), overview typing, window-identity shim | cohesive domain, one odd resident (C4) | daemon, executors, lockgate (doc-only, lockgate.py:12) |
| capture.py | `pw-record` child per session, wav framing | cohesive | daemon, ptt |
| vad.py | Silero batch trim + live segmenter | cohesive | daemon, ptt |
| denoise.py | streaming noise gate + AGC stage | cohesive | daemon |
| rescue.py | energy burst catcher on raw frames | cohesive | daemon, missed_speech_audit |
| commandgate.py | restricted-vocabulary vosk decode gate | cohesive | daemon, decide |
| decide.py | pure words decision (map hit vs dictation) | cohesive, pure | daemon, tests/bench/perf_probe.py |
| activation.py | `org.linuxvoiceaccess.Activation.Toggle` D-Bus service + reads `[ptt].source` itself (95-107) | cohesive; config copy feeds R1 | daemon |
| confirm.py | destructive-action confirmation state machine | cohesive, pure | daemon |
| focusgate.py | AT-SPI focus listener + editable verdict | cohesive | daemon |
| lockgate.py | screen-lock guard (loginctl poll + identity cross-check) | cohesive | daemon |
| grammar.py | command map load, sha256 audit, normalize | cohesive | daemon, atspi, commandgate, confirm, decide |
| hints.py | hint chip math, spoken-number folding | cohesive, pure | daemon (via decide/executors) |
| identity.py | pushed focused-window identity service | cohesive | text, focusgate, lockgate, kwinscript, executors, atspi (lazy, atspi.py:3213), daemon |
| kwinscript.py | load/unload the KWin JS script over DBus | cohesive | daemon |
| overlay_helper.py | JSON-lines client for the Qt overlay child | cohesive | executors, daemon |
| toast.py | mode-toast timing | cohesive | daemon |
| tray.py | tray icon backend ladder + kill switch | cohesive | daemon |
| uinput.py | `/dev/uinput` virtual keyboard | cohesive | daemon |
| debuglog.py | opt-in debug capture writer | cohesive | daemon |
| missed_speech_audit.py | offline CLI replaying captures through the production rescuer | cohesive; dev tool inside runtime package (F4) | nothing |
| ptt.py | arm/disarm key gate + all `[ptt].*` config readers | cohesive | daemon |
| stt/engines.py | engine registry, profile, thread pinning, pcm helpers | cohesive ("the STT boundary") | capture, commandgate, debuglog, ptt, rescue, vad, daemon |
| stt/{vosk,whisper,parakeet}_engine.py, stt/cli.py, stt/__main__.py | one adapter per engine + owner CLI | cohesive | registry only |

Two-job flags (each detailed where it counts):
- **F1 (MED) — executors.py has two lanes.** Lines 1-736 are argv subprocess executors;
  lines 737-1461 are the AT-SPI activation lane plus the numbered-hint session with
  process-global state (`_hub`, `_session` at 742/750, `set_hub`/`get_hub` 77-95). The
  module docstring advertises both, but nothing in 1-736 calls anything in 737-1461.
  Fix: split the atspi/hint lane into its own module (e.g. `atspilane.py`).
- **F2 (LOW) — atspi_host imports its parent** (atspi_host.py:74) to reuse `AtspiHub` as
  the walk engine; the daemon never imports atspi_host. Intentional and cycle-free, but it
  is the hinge of finding D3.
- **F3 (LOW) — text.py hosts `focused_window_class`** (text.py:126-146), a rename-shim over
  `identity.get()` kept "for its call sites"; see C4.
- **F4 (LOW) — missed_speech_audit.py is a development CLI inside the runtime package.** It
  is the only src module with a `#!/usr/bin/env python` shebang (missed_speech_audit.py:1)
  and no runtime importers. Fine to keep (the tool deliberately reuses production rescue
  code per decision recorded in VS-11); just note the package is not daemon-only.
- **F5 (LOW) — daemon.py doubles as the maintenance CLI façade**: `kwinscript_cli` (3112),
  `identity_probe_cli` (3129), `toggle_cli` (3173) dispatch into kwinscript/identity/
  activation, plus `main()` argparse (3189-3292). A thin façade is acceptable; the weight
  problem is inside `run()`, see D1.

No module imports daemon.py; there is exactly one lazy cycle-avoidance import (atspi.py:3213,
`from . import identity`, justified in the docstring: keep atspi import-pure). The internal
dependency graph is otherwise a clean DAG pointing at grammar/stt/identity as leaves.

## 2. daemon.py and atspi.py decomposition check

### daemon.py (3292 lines)

Internal layout (no section banners anywhere in the file):
- 163-1447 `LiveSession` (1285 lines): session lifecycle, reader+worker threads, denoise,
  gate routing, rescue ledgers, lock recovery, debug session bookkeeping.
- 1447-1455 `emit_transcript`; 1459-1695 ten config accessors (`exec_restore_ms` ...
  `commands_rescue_config`), each the same 8-line read-table-validate shape.
- 1696-1802 `_atspi_capture` — debug-capture writer for the named-activation lane.
- 1802-2215 `RouterMode` + `make_deliver` (a single 400-line closure factory: routing,
  paste-gate consult, confirm arming, overview typing, hint numbers).
- 2215-2408 tray/mute/diagnostics/gate-construction helpers.
- 2409-3112 `run()` — see D1.
- 3112-3292 maintenance CLIs + `main()`.

This is not a god module by accident — it is well-commented and consistently laid out — but
three blocks each exceed what a reader can hold at once, and only `run()` resists extraction.

**D1 (HIGH) — `run()` is a 703-line bootstrap with 16 nested closures and a string-keyed
late-binding dict.** `run()` spans daemon.py:2409-3112. It builds the engine, tray, hub,
lock gate, focus gate, overlay, toast, confirm gate, router, and trigger inline, wires them
through locally-defined closures (`on_kwin_restart` 2496, `_confirm_show` 2554, `set_state`
2806, `on_kill` 2823, `press` 2914, `release` 2944, ... 16 in total), and threads late
bindings through `parts = {}` string keys read by those closures
(`parts.get("tray")` 2706/2812, `parts["live"]` 2911, `parts["ptt"]` 3060,
`parts["killed"]` 2827). The `getattr(args, "...", default)` fallbacks at 2423-2881
(28 call sites) exist because `main()` fills `args` with config values and hand-built
namespaces (the e2e injector) omit some — this is how the drift in R1 got in.
Extraction assessment: the config accessor block (1459-1695) and the maintenance CLIs
(3112-3189) extract today and sever nothing (callers: `main()` and run's own locals only).
`_atspi_capture` belongs in debuglog.py (its only callers are the debug lane, 1696-1802).
`make_deliver` could become a small `Deliverer` class without severing state — its closure
variables are exactly the collaborators. `run()` itself: lifting it into a `Daemon` class
would move 700 lines without reducing them; the real fix is replacing `parts` with an
explicit small wiring object so the kill/tray/toggle race paths read one typed holder, not
`dict.get` on string keys. A maintainer adding a component today must edit `run()` in up to
four places (construct, wire closure, late-bind into `parts`, add a `getattr` fallback).

**D2 (MED) — `LiveSession` carries 26 constructor parameters and a 250-line reader loop.**
The signature is daemon.py:310-336; the constructor stores 26 injected collaborators plus 14
mutated state fields (337-443). The reader thread `_read()` (964-1213) handles, per frame:
lock poll, recorder read, debug tee, dead-input detection, rescue tap, denoise, VAD feed,
pending-offer hold, raw-buffer windowing — seven concerns under one lock discipline. What
extraction would sever: the `_raw_lock`-guarded raw buffer plus `_gate_slice` (836-857) plus
the three rescue ledgers (`_rescue_emitted`/`_rescue_delivered`/`_rescue_fired`, 419-443,
guards at 924-963 and 1346-1446) are one coherence unit that is worth keeping in the class;
the two overlap-guard pairs (`_overlaps_delivered` 924, `_contained_delivered` 936) are pure
enough to extract into a small ledger class if the class ever grows again. Verdict: keep the
class, extract nothing structurally today, but stop adding constructor parameters — a
settings dataclass (the `engine_snapshot` at 336 already half exists) is the cheapest brake.

### atspi.py (3234 lines)

Internal layout with banners: enablement (245-312), data model + errors (313-374), backends
banner at 374 (PyAtspiBackend 423-725, GiBackend 726-923, factory 924-943), config banner at
944 (948-1090), resolution banner at 1145 (1148-1646: `resolve`, `_ladder`, `_dedupe`,
`_role_filter`, page/tab/rect verdict helpers), hub banner at 1647 (`_HelperChannel`
1684-1784, `AtspiHub` 1786-3189, action/app helpers 3190-3234).

The file is sectioned, not sectioned enough, and the bottom banner is the problem.

**D3 (HIGH) — `AtspiHub` (atspi.py:1786-3189, ~1400 lines) is two roles in one class.**
Daemon-side it is an IPC client: `_request` 1883-1917, `_remote_*` 1947-2059, restart
tracing 2010-2015, backed by `_HelperChannel` (1684-1784, JSON-lines, request ids, restart
discipline). Child-side it is the tree-walk engine: `interactive` 2161-2514 (354 lines),
`_collect` 2534-3007 (474 lines in one method), window picking `_window_names`/
`_picked_frame` 2087-2160, settle re-walks `_poke` 3008-3016. The child process imports the
hub class itself (atspi_host.py:74-107, `hub()` builds `AtspiHub(be, ...)`) — that is why
one class serves both processes. Extraction assessment: splitting the walk engine
(`interactive`, `_collect`, `_collect`'s window/page/tab helpers, `_title_gate_ok`, `_poke`)
into e.g. `atspi_walk.py` takes ~1000 lines, severs only `AtspiConfig`/`_log`/`_states`
imports (all module-level, no cycle: atspi imports only grammar at top and identity lazily
at 3213). The name-resolution layer (1148-1646) is pure functions over `UINode` + accessors
and is the natural second move. What would move with them is the honest counterweight:
`_document_info`/`_on_screen`/`_window_box`/`_page_row`/`_page_tabs`/`_parent_strip`/
`_tab_axis` (1380-1588) are all walk-internal, so the extraction is a move-with-followers,
not a thin peel. Given the banners already draw the boundaries, this is a "split the file at
its own banners" refactor, not a redesign — worth doing before the next feature lands in
`_collect`, which at 474 lines is now the largest single method in the repo.

`executors.py` (1461) is large but the split line is already drawn at 736/737 (F1); leaving
it merged keeps the `run()` dispatch in one place, so this is MED, not HIGH.

## 3. Duplication / reuse

**R1 (HIGH) — the config-file search order and the per-table defaults are copy-pasted five
times, and the copies have already drifted.**
The identical "explicit path, else `$LINUX_VOICE_ACCESS_CONFIG`, else repo `linux-voice-access.toml`" resolution
exists in: `stt/engines.py:91-100` (`load_profile`, the original, the only one that raises
`FileNotFoundError` on an explicit missing file), `ptt.py:178-188` (`_ptt_table`),
`activation.py:95-107` (its own `_ptt_table`, justified at 95-101 as a pynput-free-import
rule), `daemon.py:1459-1465` (`_config_path`) plus ten same-shape accessor bodies
(1467-1695), `atspi.py:960-976`. `_REPO_ROOT = Path(__file__).resolve().parents[2]` is
repeated six times (activation.py:82, atspi.py:58, daemon.py:123, debuglog.py:69, ptt.py:64,
stt/engines.py:42). The proof that the pattern costs more than it saves:
`min_speech_duration` ships a default of **0.10** in ptt.py:61, while the `run()`-level
fallbacks hard-code **0.25** at daemon.py:2688, 2777, 2872, and `LiveSession.__init__`'s
own parameter default is **0.25** (daemon.py:320). A config-less caller (the e2e injector,
tests/e2e/lib/inject_main.py, which mirrors `run()`) therefore segments speech on a different
floor than a daemon that read the table. Fix: one `linux_voice_access/config.py` owning path search +
`load_table(name)` + the default constants, imported by all five sites; the pynput-free
argument dissolves once the readers live in a config module instead of ptt.py.

**R2 (MED) — the qdbus tool ladder is triple-owned.** `("qdbus-qt6", "qdbus6", "qdbus")` is
defined twice, as `executors._KDE_TOOLS` (executors.py:123) and `text._OVERVIEW_TOOLS`
(text.py:473); kwinscript.py:72 imports the private `executors._KDE_TOOLS` across module
boundaries. The probe-then-run skeleton ("first ladder entry on PATH, run with a short
timeout, degrade to one logged line") repeats at text.py:506-528, executors.py:631-650,
kwinscript.py:103-105/139-141/199. Fix: a tiny shared `kdetools.py` (ladder + `which` +
`run_qdbus`); today a Fedora rename of the binary means editing three modules.

**R3 (LOW) — `wav_seconds` duplicated verbatim:** ptt.py:172-174 and stt/cli.py:34-36 are
the same three lines. One home in `stt/engines.py` next to `SAMPLE_RATE` suffices.

**R4 (MED) — two e2e stacks with an admitted copy:** tests/e2e/lib/guest.py:3 says "Copied
(never imported) from `scripts/e2e_replay.py` per the VS-62 contract", and re-lists the
copy at 147 and 176 (runtime-dir setup, venv pins). So `scripts/e2e_replay.py` and
`tests/e2e/lib/guest.py` drift independently: same guest env string (guest.py:28/38 vs
e2e_replay.py:38/144), same `--setenv` lines, two entry surfaces. Fix: retire e2e_replay.py
or shrink it to call `tests/e2e/lib` (it imports nothing from it today).

**R5 (MED) — `inject_main.py` mirrors `daemon.run()` with a stale pointer.**
tests/e2e/lib/inject_main.py:11 claims it mirrors "daemon.py:1885-2075"; `run()` now starts
at 2409, and the mirror re-implements the clipboard probe (119-121), overlay gating (119)
and router wiring (202). Any `run()` wiring change silently makes the e2e injector test the
wrong daemon shape. Fix: derive the injector from a shared `wire(args)` helper extracted in
the D1 work.

**R6 (LOW) — two child-process supervisors with the same job:** `_HelperChannel`
(atspi.py:1684-1784, reader thread + queue + request ids) and `OverlayHelper`
(overlay_helper.py:67-140, `select` poll + timeout). The overlay docstring even says "same
shape as AtspiHub" (overlay_helper.py:60). The timeout disciplines genuinely differ, so a
forced abstraction now would earn nothing; extract `childproc.py` when a third JSON-lines
child appears (the pattern's third occurrence is the trigger, not the fact).

**R7 (LOW) — the default-logger idiom `log or (lambda msg: print(msg, file=sys.stderr))`
recurs six times** (daemon.py:352, confirm.py:134, lockgate.py:132, toast.py:104,
focusgate.py:232, overlay_helper.py:69, each with its own prefix). Cosmetic; a one-line
`default_logger(prefix)` helper is optional.

Legitimate lookalikes, examined and cleared: `PyAtspiBackend` vs `GiBackend` (atspi.py:423
vs 726) implement the same duck-type because the two Fedora wrappers differ in casing and
error style — that is the documented contract (atspi.py:1-20), not duplication. The wave
readers differ on purpose: `vad._read_wav` (vad.py:160-170) validates rate/channels/bits,
`missed_speech_audit._read_wav_samples` (missed_speech_audit.py:126-146) hand-slices RIFF
to tolerate crash-truncated files, `engines._check_wav` (engines.py:176-185) only checks
rate, and `stt/cli.py:35`/`parakeet_engine.py:40-41` read for their own engines. The rescue
"pending hold" logic in daemon `_read` (996-1041) has no twin (missed_speech_audit replays
through `EnergyRescuer` itself, missed_speech_audit.py:60).

## 4. Dead code / unreachable

An automated scan of all 181 non-underscore exported names across src (grep for word
references in src/tests/scripts/vm/grammar, pycache excluded) found the codebase strikingly
clean: **no TODO/FIXME/HACK markers anywhere in src**, no unused imports in the six largest
modules (ast check), no tests for deleted behavior (the decision-7 "hold" retirement left
only the validation-error path, ptt.py:45 and 196-205, which is the shipped guardrail, and
decision-9 left no orphan Wayland code — uinput.py and the wl-clipboard lane in text.py are
live primary paths per DESIGN.md target platform). The residue is small:

**X1 (LOW) — dead accessor functions in executors.py.** `get_overlay_allowed` (executors.py:
769) and `get_confirm_enabled` (executors.py:790) have zero callers; the module reads the
globals `_overlay_allowed`/`_confirm_on` directly (930, 938, 1015). `get_wayland_only_allowed`
(273) has exactly one caller, in tests (tests/test_executors.py:1214). Fix: delete the two
dead getters, read the global in the test, or make the getters the only read path.

**X2 (LOW) — `focusgate.GateDownError` (focusgate.py:135) is never raised or caught** — the
lone dead symbol of the scan. Fix: delete it or raise it where the listener thread dies.

**X3 (MED) — runtime-visible strings still name the pre-VS-98 paths.** The startup warning
"run bench/fetch_models.sh" prints from daemon.py:2760 and 2791 and ptt.py:343, but the top
level `bench/` directory no longer exists (the script lives at scripts/fetch_models.sh; VS-98
executed the move, see the 2026-12-14 entry in backlog/tasks/vs-98 ...:47). The example
profile instructs `.venv/bin/python -m linux_voice_access.debuganalyze ...` (linux-voice-access.example.toml:248)
— that module was renamed to `linux_voice_access.missed_speech_audit` on 2026-12-14 (VS-11). Plus
~15 stale docstring references to `bench/ATSPI-PROBE.md`, `bench/probe_atspi.py`,
`bench/find_missed_utterances.py` (atspi.py:7,10,32,61,72,338,701,1100,2521,2532,2757;
daemon.py:1707,2638; debuglog.py:123; executors.py:992; rescue.py:3,13,18) whose content now
lives under tests/bench/ (tests/bench/ATSPI-PROBE.md exists). The two startup log strings are
user-visible and instruct a command that cannot run. Fix: one sweep re-prefixing `bench/` →
`tests/bench/`, `scripts/`, or `linux_voice_access.missed_speech_audit` as appropriate.

**X4 (LOW) — spike residue and an empty dir in scripts/.** `scripts/overlay_spike.py`,
`scripts/overlay_spike.qml`, `scripts/hint_spike.py` survive the closed VS-8/VS-82 spikes
(only referenced by the historical report tests/bench/results/vs82-overlay-spike-2026-12-08.md:124-125);
`scripts/eval/` is empty. Fix: delete the three spikes (the shipped path is
overlay_qt.py/overlay_panel.qml) and drop the empty dir.

**X5 (LOW) — `[exec].paste_gate` still accepts the retired word "block"** as a synonym of
"on" (daemon.py:1518, 1529-1530, pre-VS-82 word kept per decision-18). One-line translation
that survives config-compat, but it is a synonym the example file documents at length for no
behavior. Fix: keep one release with a startup warning, then drop the synonym [unverified
whether any owner profile still says "block"].

## 5. Overcomplication vs bloat

**C1 (MED) — a whole legacy mode branch rides on one rarely-used flag.** `[ptt].live =
false` / `--no-live` keeps the pre-HS-76.5 batch path alive: run() branches at
daemon.py:2769, 2860, 2910, 3068; the batch consumer is `Vad()` + `ptt.py:452` transcribe-once
(2786). Live is the documented default everywhere, and the non-live branch adds a second
answer to "what happens on release" in the file reviewers least expect. This is the one knob
whose second value plausibly has no real user. Fix: ask the owner whether non-live is ever
run; if not, retire the branch (decision-7 style: keep an error line, delete the path).

**C2 (MED) — executors' wiring lives in six module globals with eight setter/getter
functions.** `_hub`/`get_hub`/`set_hub` (executors.py:70-95), `_wayland_only_allowed`
(261-280), `_overlay_allowed` (758-771), `_confirm_on` (781-793), `_overlay` (750, 823-839),
`_session` (750). These exist as test seams (the comment at 262-266 and the dead getters in
X1 show the seams leaking into the shipped API). The opposite failure (copy-paste where a
tiny abstraction is warranted) is R2; here it is abstraction-by-globals where a `Wiring`
dataclass injected by daemon would shrink the module's mutable surface to zero.

**C3 (LOW) — 73 `except Exception` sites in atspi.py are mostly earned, not paranoia.**
The class docstrings state the invariant (atspi.py:424-426: "the tree can die mid-walk"),
reads are tallied rather than silenced (`_tally_states` 1113-1121, degraded verdicts in
focusgate/text probes log once), and only 13 bare `pass` bodies exist repo-wide (checked:
the load-bearing ones are pipe-EOF and terminate-after-timeout paths, e.g. atspi.py:1735,
text.py restore). No action beyond: new broad catches must land with a tally or a one-shot
log, not a `pass`.

**C4 (LOW) — `focused_window_class` is a rename-shim kept alive by its name.** text.py:126-146
is a 2-line wrapper over `identity.get()` whose own docstring admits "Not a query anymore ...
the name kept for its call sites". Eight daemon call sites (daemon.py:486, 1409, 2015, 2115,
2132, 2175, 2197) and lockgate's docstring (lockgate.py:12) still speak the retired X11
concept while lockgate itself already imports `identity` directly (lockgate.py:40). Fix:
rename to `identity.current()` and let text.py drop the concept; this is a clean-cutover
debt, not a functional bug.

**C5 (LOW) — single-value knobs were considered and are acceptable.** `[ptt].mode` accepts
only `"toggle"` and fails startup on anything else (ptt.py:196-205, validated even when unset
at daemon.py:3256); that is a deliberate safety guardrail (decision-7), documented at length
in linux-voice-access.example.toml's `[ptt]` block, not dead config. The validation pattern
("a wrong type raises at startup, a boolean is not a number", e.g. commands_rescue_config
daemon.py:1682-1688) is consistent and test-covered. No change recommended.

Every knob in the active `linux-voice-access.toml` has a reader (engine/threads → engines.py:101-106;
mode/source/vad_threshold/dynamic_end_silence → ptt.py:196/237 (activation.py:113), 242,
316; paste_gate → daemon.py:1510; backend → daemon.py:1595; denoise.enabled/agc_target_dbfs
→ daemon.py:1639). No orphan knobs.

## 6. Tests, scripts, docs organization

What is good, briefly: the run_tests.sh surface is documented and one command (scripts/run_tests.sh:1-12);
every test file is a self-describing script whose docstring states what it owns and names
the sibling suites (test_debugwire.py:1-5, test_engine_ready.py:1-4); the bench layout was
rationalized by VS-98 with its own map (tests/bench/README.md:52); the corpus is sha256-
manifested while untracked wavs stay out of git (.gitignore:23-27); docs/DESIGN.md carries
the "changes require a changelog line" rule (docs/DESIGN.md:5-6) and decisions 1-32 all have
records (backlog/decisions/); docs/research/ is dated and self-indexed.

Problems, ordered:

**T1 (HIGH) — README.md contradicts shipped reality in at least five places.**
The title still says "(X11)" (README.md:1) and "zero privilege on X11" (README.md:5) while
DESIGN.md declares Wayland primary since decision-13 (docs/DESIGN.md:9-16). The engine list
presents "Moonshine v2 streaming" and "sherpa-onnx KWS" as part of the design (README.md:23-25)
— engines.py:17 states moonshine was benchmarked and rejected with no profile, and KWS is
deliberately absent (linux-voice-access.example.toml `[stt]` comment). The status line "B2 daemon
shipped ... Command lane + hot-mic = B3" (README.md:7-8) predates the shipped command lane
(grammar.py + executors.py + named activation). Usage steps point at `bench/results/*.md`
(README.md:52) and `python bench_grammar_ab.py` (README.md:48), paths that no longer exist.
The entry document of a project is the one page a new maintainer reads first; it currently
misleads about platform, engines, and shipped scope. Fix: one rewrite pass against
DESIGN.md, then add a "last reviewed against decision-N" line.

**T2 (MED) — every test file re-implements the harness.** 30 of 34 unit files define their
own `check(name, cond)` PASS/FAIL helper (two formatting variants; compare
test_rescue.py:68-71 with test_hints.py:26-29), `FakeRec` is copied 5 times
(test_live.py:118-128 vs test_rescue.py:255-265, same frame-popping contract acknowledged in
the copy's own docstring "tests/test_gate.py shape"), `FakeVad` 4 times, `wait_until` 5
times (test_debugwire, test_gate, test_live, test_lockgate, test_rescue). A `tests/_support.py`
works with the plain-script runner unchanged (`python tests/test_x.py` puts tests/ on
sys.path), keeping the no-framework rule intact while one fix to `check`/`FakeRec` reaches
all files. This is the clearest case in the repo of copy-paste where a tiny shared module is
warranted (the de-duplication is mechanical; the two `check` print formats would need one
choice).

**T3 (LOW) — three small layout strays.** `scripts/e2e/` holds only `fake_pw_record.py`
while the real e2e harness is `tests/e2e/` and its replay driver is `scripts/e2e_replay.py`
(three places, one concern — fold per R4); `docs/research-2026-11-02.md` sits in docs/ root
while decision-4 moved research into docs/research/ (docs/voice-control-plan.md:4 note);
`tests/fakepkg/` (the pyatspi stand-in, loaded by sys.path shadowing in
test_atspi_host.py) names nothing about what it fakes. Fix: move, rename, done.

**T4 (LOW) — a 630 MB retired venv backup hides in the workspace.**
`.venv.bak-20261122-235719/` (2026-11-22) is invisible to git: the directory carries its own
`.gitignore` containing `*` (venv artifact, .venv.bak-20261122-235719/.gitignore:2), and the
repo `.gitignore` only covers `.venv/` and `.venv-*/` (.gitignore:3-4), so the backup matches
nothing and git status stays silent. Fix: delete it (the live `.venv/` was rebuilt since) or
at least add `.venv.bak*/` to the repo .gitignore so its size is at least deliberate.

**T5 (MED) — `scripts/` doubles as the runtime UI asset directory.** `overlay_helper.py:54-55`
spawns the production overlay by absolute repo path
(`<repo>/scripts/overlay_qt.py`), and the QML cards it loads (`ConfirmPanel.qml`,
`ModeToast.qml`, `overlay_panel.qml`, `overlay_hints.qml`) live beside one-off spikes
(`overlay_spike.qml`) and infra installers in the same flat directory; toast.py:3 documents
`scripts/ModeToast.qml` as the shipped surface. A contributor pruning "scripts" (natural
instinct) breaks the overlay, and the shipped cards sit two directory entries from the dead
spikes of X4. Fix: move `overlay_qt.py` + the four production QML files into
`src/linux_voice_access/overlay/` (or `assets/`), leaving scripts/ to true one-offs.

**T6 (LOW) — one oversized test file mirrors D1's problem.** `tests/test_atspi.py` is 3371
lines — larger than any src module — while its subject (atspi.py) already has four banner
sections. When atspi.py splits per D3, split this file along the same banners
(backend/config/resolution/hub) rather than growing it.

## Counts

- HIGH: 4 — D1 (daemon.run() monolithic bootstrap with `parts` late-binding),
  D3 (AtspiHub = IPC client + walk engine in one 1400-line class, 474-line method),
  R1 (five-fold config copy with a real default-value drift),
  T1 (README contradicts shipped platform/engines/scope).
- MED: 10 — F1 (executors.py two lanes), D2 (LiveSession 26-param constructor / 250-line
  reader loop: brake growth, do not extract), R2 (qdbus ladder ×3), R4 (e2e_replay vs
  guest.py admitted copy), R5 (inject_main mirrors run() with stale line refs),
  X3 (startup strings instruct nonexistent commands), C1 (legacy non-live mode branch),
  C2 (executors global wiring seams), T2 (test harness copy-pasted ×30),
  T5 (runtime QML assets under scripts/).
- LOW: 17 — F2, F3 (same defect as C4, listed once each: map flag + fix), F4, F5, R3, R6,
  R7, X1, X2, X4, X5, C3, C4, C5 (examined and accepted as-is), T3, T4, T6.
- Total findings with a fix attached: 26 (F3 counted under C4).
