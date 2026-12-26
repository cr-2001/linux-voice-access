# Domain event bus refactor — plan (branch `refactor/event-bus`)

As the owner, I want every pipeline decision to be a typed in-process event that any
subscriber can observe, so that tests and secondary surfaces subscribe to real domain data
instead of parsing the debug log or monkey-patching production functions.

## Why

The worker thread (daemon.py `LiveSession`) consumes the segment queue and then runs one
imperative call chain: transcribe → decide → `deliver` closure → `run_command`/`run_paste`
→ executors / paste / toast / D-Bus status. The per-utterance outcome has no first-class
existence; the only typed record is the `dbg.event()` side effect into `events.jsonl`.
Consequences at the time this refactor was ordered (2026-12-24; phases 2–3 since closed):

- The bench graded takes by parsing `events.jsonl` and by monkey-patching
  `executors.run`, `daemon.paste_text` and friends (`tests/bench/run.py:Seams`)
  — test code reaching through production globals because there was no designed seam.
- Observability (DebugLog) was a parallel sink, so its schema quietly became the de facto
  test API; contract drift broke tests only via the file format, not via a domain type.
- e2e scenarios (daemon across ssh) legitimately read `events.jsonl` — that stays; the file
  contract must therefore survive the refactor unchanged.

## Design

```mermaid
flowchart LR
  subgraph now [today]
    R1[reader thread] -->|queue| W1["worker: decode, decide, deliver"]
    W1 -->|direct call| E[executors/paste]
    W1 -->|dbg.event side effect| F[(events.jsonl)]
    T1[tests] -.->|parse file / monkeypatch| F
  end
  subgraph proposed [domain bus]
    R2[reader thread] -->|queue| W2["worker: decode, decide, deliver"]
    W2 -->|typed event| B2[reactivex Subjects, one per kind<br/>pump thread feeds them]
    W2 -->|direct call| E2[executors/paste]
    B2 -.->|future: only if delivery<br/>itself becomes event-driven| H[delivery handlers]
    B2 -->|merged subscription| D["DebugLog -> events.jsonl (byte-compatible)"]
    B2 -->|typed subscription| T2[tests subscribe to kinds they need]
  end
```

Library decision (owner ruling 2026-12-24, second pass): **adopt reactivex (RxPY) 6.x** —
MIT, current (6.1.2, 2026-12-11), supports this venv's Python 3.14. The earlier
no-library recommendation over-read the repo's stdlib-first rule: it is a preference where
the stdlib owns the concept, not a third-party ban (dbus-fast, vosk, sherpa-onnx, PySide6
are production deps), and an observable stream is precisely the concept RxPY exists to own.
Design under RxPY:

- `src/linux_voice_access/events.py`: frozen dataclasses mirroring the `debuglog.EVENTS`
  contract (`SessionOpen, VadOnset, VadOffset, SegmentEmit, RecorderEof, DeadInput,
  Transcribe, Deliver, AtspiTrace, Confirm, Locked, GateDecision, WorkerDied, RescueBurst,
  RescueSuppress, SegmentSkip, RescueDecode`, exact field sets per `debuglog.py:EVENTS`),
  plus in-memory-only fields on `Deliver` (`arg`, `paste_text` — never written to file).
- Variant types where the contract has multiple variants of one fact (owner ruling
  2026-12-24): families that share the full payload AND are consumed as a family become ONE
  dataclass with an enum variant field. Families with differing payloads
  (`VadOnset`/`VadOffset`, the three `Rescue*`) stay separate kinds — merging them would
  push filtering back into subscribers. Existing variant axes in the contract
  (`Locked.action`, `Confirm.outcome`, `Confirm.kind`, `Deliver.route`) become `StrEnum`
  members instead of free strings.
- **One typed `Subject` per event kind**; the public surface is `Observable[<Kind>]` per
  kind, so a subscriber consumes exactly the kinds it declares — no filtering in subscriber
  code. Multi-kind needs are explicit (`rx.merge(...)`, `zip`); DebugLog is the only
  subscriber that merges every kind.
- The pump is the reactivex `EventLoopScheduler` (one thread, FIFO, started lazily)
  feeding all Subjects: raw Subjects are not
  thread-safe across publishers, and RxPY marshaling via schedulers is the supported fix;
  the pump also gives merged consumers one global event order.
- Subscriber callbacks are wrapped: one failing subscriber never kills a stream.
- `DebugLog` subscribes (merged) and maps dataclasses back to today's JSON line schema,
  field sets unchanged, `ts` stamped at file write as now. `events.jsonl` and
  `orphan-events.jsonl` keep byte-compatible field semantics for e2e.

## Inventory of call sites to move (phase 2)

- `src/linux_voice_access/daemon.py`: 38 `dbg.event(...)` call sites (reader thread:
  `vad_onset/offset`, `segment_emit`, `recorder_eof`, `dead_input`; worker thread:
  `transcribe`, `deliver` x9, `atspi`, `rescue_*`, `worker_died`; sessionless:
  `press` → orphan file). `make_deliver`'s `run_command`/`run_paste` gain
  `arg`/`text` on the published `Deliver` (in-memory only).
- `src/linux_voice_access/debuglog.py`: `event()` internalized as the file subscriber;
  `EVENTS` contract tests (`test_vs113_misfires`, `test_lockgate`) keep validating it.
- Not moved: `statusbus` stays a D-Bus surface (it already IS an outbound observable
  stream, for the tray widget); toast/activation keep direct calls where they are the
  action itself, not an observation.

## Test-side inventory (phase 3)

- `tests/bench/run.py|hotword.py|perf_probe.py`: replace `parse_events(events.jsonl)` +
  `Seams` monkey-patching with one recording subscriber per take.
- Unit tests that build a `DebugLog` and read back the file for pipeline facts
  (`test_rescue`, `test_vs113_misfires` span reader, etc.): subscribe instead; tests that
  TEST the debug file itself keep the file path.
- `tests/e2e/**`: unchanged by design — out-of-process daemon, the file is the contract.

## Phases and gates

Cleanliness rule for every phase (owner ruling 2026-12-24): edits stay minimal and the
result is subtractive — the end state is the observable architecture with no trace of the
old one. No comments describing what the code used to do, no migration notes, no
compatibility shims, no re-exports of the old `dbg.event(...)` path, no naming that refers
to the previous design. Anything only the old architecture needed is deleted in the same
commit that stops needing it.

1. **Plan (this document).** Accepted by owner 2026-12-24; recorded as backlog card
   VS-128 + decision-48.
2. **Production switch, tests untouched.** Sub-agent implements `events.py`, moves all 38
   call sites, reworks DebugLog into a subscriber. Gate: full unit suite + bench suite
   (compare vs baseline board = ACCEPT) green with zero test-file edits; only then may e2e
   run. Any test that needs editing = a production bug, fix production, not the test.
3. **Test migration.** Sub-agent switches bench/unit readers to subscribers, deletes the
   `Seams` module, keeps e2e on files. Gate: unit + bench + both-stack e2e green; the
   recording contract (`docs` above, run.py docstring) updated.

## Risks

- Ordering: single dispatcher may expose interleavings that differ from today's racy file
  order; any test depending on cross-thread interleaving is itself racy and belongs in
  phase-3 fixes, listed in its report.
- Privacy invariant stays: the file subscriber keeps writing exactly today's fields — no
  new transcript content reaches disk; in-memory subscribers legitimately see `arg`/paste
  text because the bus is process-local. Any change to file content is a bug by definition
  in phase 2.
- Perf: dispatcher adds a hop per event; bench wall/latency numbers must stay within the
  compare script's tolerance (that is exactly what its gate measures).
