---
id: decision-48
title: >-
  Pipeline observability via an in-process domain event bus; DebugLog demoted to
  subscriber
date: '2026-12-24T06:19:00Z'
status: accepted
---
## Context

The live pipeline runs one reader thread feeding a segment queue to one worker thread. The
worker then executes an imperative call chain — transcribe, decide, deliver, then paste or
execute — so a per-utterance outcome never exists as a value. The only typed record is the
`dbg.event()` side effect that appends to `events.jsonl`, which means the debug log has
become the de facto API the tests consume: `tests/bench/run.py` parses that file, and the
same tests patch production globals (`executors.run`, `daemon.paste_text`) to observe calls
that the log omits. Owner review 2026-12-24 identified the root cause as architectural: an
observable stream should be the delivery mechanism, with actions and diagnostics as its
subscribers, not a by-product of them.

Audited inventory: 38 `dbg.event()` call sites in `daemon.py`, no other emitters; the debug
event schema in `debuglog.EVENTS` is a validated contract; e2e scenarios run the daemon in a
second process, so for them the on-disk file is the only reachable interface.

## Decision

Adopt **reactivex (RxPY) 6.x** (MIT, actively maintained — 6.1.2 on 2026-12-11, supports
Python 3.11–3.x) as the bus: one typed `Subject` per event kind, exposed as
`Observable[Deliver]`, `Observable[SegmentEmit]` and so on. A subscriber declares the kinds
it consumes and receives exactly those — no filtering or type-checking of unrelated events
in subscriber code. Where a consumer needs several kinds, the composition is explicit in
the subscription (`rx.merge`, `zip`); `DebugLog` is the only production subscriber that
merges all kinds, and it is the only thing that still sees the whole stream. The delivery
path publishes before executing so routing is observable independently of its side effects.

Ruling corrections recorded with the decision: the stdlib-first rule steers choices where the
stdlib has the concept, it is not a third-party ban (dbus-fast, vosk, sherpa-onnx, PySide6
are production deps); an observable stream is a domain concept RxPY exists to own.
`events.py` provides a pump thread feeding the Subjects (raw Subjects are not thread-safe
across publishers; RxPY marshaling via schedulers is the supported answer), giving every
merged consumer one global order. Error isolation: subscriber callbacks are wrapped so one
failing subscriber cannot kill a stream.

`DebugLog` is demoted to a bus subscriber and must reproduce `events.jsonl` and
`orphan-events.jsonl` field-for-field. `statusbus` remains a D-Bus surface, since it is
already an outbound stream for the tray widget. Toast and activation stay direct calls where
the call is the action, not an observation.

Three phases with hard gates: plan (this record plus `docs/EVENT-BUS-REFACTOR.md`), then
production migration with zero test-file edits, then test migration. Card VS-128.

## Consequences

Tests read typed domain data instead of parsing log lines or patching production functions,
so an accidental schema change surfaces as a type error rather than a silently passing
assertion. One dispatcher replaces two threads racing appends, giving every subscriber one
total order per session. Cross-process consumers keep the existing file contract, so e2e and
the debug panel need no changes until they choose to benefit.

Costs: one dispatcher thread plus a hop per event, measured by the bench compare gate; a
test that depended on the old cross-thread interleaving must be made order-independent in
phase 3; transcript content reaches in-memory subscribers but no additional bytes reach
disk, keeping the privacy invariant intact.

