#!/usr/bin/env python3
"""Host runner: one scenario against a live guest.

    python tests/e2e/run_scenario.py --scenario a1_vs24_evidence \
        [--stack wayland] [--no-revert]

The guest must already be UP: this runner NEVER calls scripts/vm.sh
(--no-revert is accepted for orchestrator compat and changes nothing).

Flow: connect -> ensure_runtime -> repo sync + venv pins (idempotent) ->
import scenarios.<name> -> run(ctx) -> pull artifacts -> PASS/FAIL line +
artifact dir. Exit 0 on PASS, 1 on FAIL (nonzero run() return or any
ctx.fail(). Artifacts: $VM_DIR/e2e-runs/<name>-<UTCts>/
(events.jsonl, node dumps, screenshots, probe.log, run.log — the console log,
timings.json — seconds per phase, including the inject substeps).

Scenario contract (see local://vm-harness-contract.md): the module defines
run(ctx) -> int (0 = PASS); ctx offers .g, .fixture, .probes, .art,
.log(msg), .inject(phrases) -> events, .fail(msg).
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent  # tests/e2e
sys.path.insert(0, str(HERE))  # so `import scenarios.<name>` works

from lib import probes  # noqa: E402
from lib.fixture import Fixture  # noqa: E402
from lib import guest as guest_mod  # noqa: E402

# the guest-side default settle, so the pacing estimate below cannot drift
from lib.inject_main import PHRASE_PAUSE_S  # noqa: E402


def log_line(msg: str) -> str:
    """Print one runner/scenario line and return it as stamped, so the same
    text can go to probe.log without re-timestamping."""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    return line


class ConsoleTee:
    """Tee sys.stdout into the artifact's run.log for the whole run.

    The whole run, not just Ctx.log: the phase lines and lib/guest.py's own
    [e2e ...] progress lines print without going through Ctx, and the artifact
    dir is supposed to hold the console log as it was seen."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.console = sys.stdout
        self.log_file = None

    def __enter__(self) -> ConsoleTee:
        self.log_file = self.path.open("a", encoding="utf-8")
        sys.stdout = self
        return self

    def __exit__(self, *exc_info: object) -> None:
        sys.stdout = self.console
        if self.log_file is not None:
            self.log_file.close()
            self.log_file = None

    def write(self, text: str) -> int:
        written = self.console.write(text)
        if self.log_file is not None:
            self.log_file.write(text)
            self.log_file.flush()  # a run that dies mid-scenario keeps its log
        return written

    def flush(self) -> None:
        self.console.flush()

    def __getattr__(self, name: str):  # isatty/fileno/encoding -> the console
        return getattr(self.console, name)


@contextmanager
def timed_phase(timings: dict[str, float], name: str) -> Iterator[None]:
    """Accumulate the block's seconds under `name` and log `phase <name>:
    X.XX s`. The recording sits in a finally, so a raising block is still
    timed. Phases are flat: nesting would double-count the inner block into
    its own key only, so callers keep them siblings."""
    started = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        timings[name] = timings.get(name, 0.0) + elapsed
        log_line(f"phase {name}: {elapsed:.2f} s")


class Ctx:
    """The scenario's whole world: guest handle, fixture, probes module,
    artifact dir, logging, and the inject() seam."""

    def __init__(self, g, art: Path, timings: dict[str, float]) -> None:
        self.g = g
        self.fixture = Fixture(g)
        self.probes = probes
        self.art = art
        self.logfile = (art / "probe.log").open("a", encoding="utf-8")
        self.timings = timings
        self.failed_steps: list[str] = []
        self._inject_seq = 0

    def log(self, msg: str) -> None:
        # the console is already teed into art/run.log, so this only adds the
        # per-scenario probe.log copy
        line = log_line(msg)
        self.logfile.write(line + "\n")
        self.logfile.flush()

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        """Time one flat named step into self.timings; see timed_phase()."""
        with timed_phase(self.timings, name):
            yield

    def fail(self, msg: str) -> None:
        """Record a named divergent step; run_scenario exits 1 on any."""
        self.failed_steps.append(msg)
        self.log(f"FAIL-STEP {msg}")

    def inject(self, phrases: list[str], pause: float | None = None) -> list[dict]:
        """Upload the phrase list, run inject_main in the guest, wait for it
        to finish, pull the debug session back, and return the parsed
        deliver/atspi_trace event rows (list of dicts, file order). The whole run
        blocks here — inject calls are synchronous by contract.

        pause overrides the injector's per-phrase settle (--pause); None
        keeps its default. Each substep is timed as "<tag>:<substep>", so a
        slow upload/run/pull/parse shows up in timings.json."""
        self._inject_seq += 1
        tag = f"inject-{self._inject_seq}"
        # run-id namespacing: tag names recycle across runs, and a bare
        # inject-<n> debug dir would re-pull older runs' sessions into this
        # run's parse. Guest sessions all stay.
        remote = f"~/e2e-inject/{self.art.name}/{tag}"
        phrases_file = self.art / f"{tag}-phrases.txt"
        phrases_file.write_text("\n".join(phrases) + "\n", encoding="utf-8")
        cmd = (
            f"{self.g.env_pre} ~/linux_voice_access/.venv/bin/python "
            f"~/linux_voice_access/tests/e2e/lib/inject_main.py "
            f"--phrases {remote}/phrases.txt --debug-dir {remote}/debug"
        )
        if pause is not None:
            cmd += f" --pause {pause}"
        settle = PHRASE_PAUSE_S if pause is None else pause
        timeout = 120 + len(phrases) * 10
        self.log(
            f"{tag}: delivering {len(phrases)} phrase(s), "
            f"~{settle * (len(phrases) + 1):.0f} s of pacing"
        )
        with self.phase(f"{tag}:upload"):
            self.g.sh(f"mkdir -p {remote}/debug")
            self.g.put(phrases_file, f"{remote}/phrases.txt")
        with self.phase(f"{tag}:run"):
            out = self.g.sh(cmd, timeout=timeout)
        for ln in out.splitlines():
            if ln.strip():
                self.log(f"{tag}| {ln.strip()}")
        # full debug dir back (events.jsonl + atspi node dumps), then the
        # event rows the scenario asserts on
        with self.phase(f"{tag}:debug_pull"):
            self.g.get(f"{remote}/debug", self.art / tag / "debug")
        events: list[dict] = []
        with self.phase(f"{tag}:parse"):
            for ev_file in sorted((self.art / tag / "debug").glob("session-*/events.jsonl")):
                for ln in ev_file.read_text(encoding="utf-8").splitlines():
                    try:
                        row = json.loads(ln)
                    except json.JSONDecodeError:
                        self.log(f"{tag}: skipping unparseable events line")
                        continue
                    if row.get("ev") in ("deliver", "atspi_trace", "confirm"):
                        row["_session"] = ev_file.parent.name
                        events.append(row)
        self.log(f"{tag}: {len(events)} deliver/atspi_trace/confirm event(s) parsed")
        return events


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Run one VS-62 feature-test scenario against the live "
        "guest (which must already be booted)"
    )
    ap.add_argument(
        "--scenario", required=True, help="module name under tests/e2e/scenarios (no .py)"
    )
    ap.add_argument(
        "--stack",
        default="wayland",
        choices=sorted(guest_mod.PORTS),
        help="guest stack = which SSH port (default wayland)",
    )
    ap.add_argument(
        "--no-revert",
        action="store_true",
        help="accepted for orchestrator compatibility; this "
        "runner never reverts or touches vm.sh anyway",
    )
    args = ap.parse_args()

    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    art = guest_mod.VM_DIR / "e2e-runs" / f"{args.scenario}-{stamp}"
    art.mkdir(parents=True, exist_ok=True)

    module = importlib.import_module(f"scenarios.{args.scenario}")
    timings: dict[str, float] = {}
    ctx: Ctx | None = None
    # the console tee covers the whole run, so run.log holds every console
    # line: phases, ctx.log, lib/guest.py progress and the final verdict
    with ConsoleTee(art / "run.log"):
        try:
            with timed_phase(timings, "guest_connect"):
                g = guest_mod.connect(args.stack)
            ctx = Ctx(g, art, timings)
            ctx.stack = args.stack  # scenarios that measure per-stack (a7)
            ctx.log(f"scenario={args.scenario} stack={args.stack} art={art}")
            with ctx.phase("ensure_runtime"):
                guest_mod.ensure_runtime(g)
            with ctx.phase("sync_repo"):
                guest_mod.sync_repo(g)

            rc = 1
            try:
                with ctx.phase("scenario_run"):
                    rc = module.run(ctx)
            except Exception:
                ctx.log("scenario raised:\n" + traceback.format_exc())
                rc = 1

            # last-resort screenshot: half the time the failure IS the desktop
            try:
                probes.screenshot(g, art / "end.png")
            except Exception as e:
                log_line(f"[runner] end screenshot failed: {e}")

            ok = rc == 0 and not ctx.failed_steps
            print(
                f"\nscenario {args.scenario}: "
                f"{'PASS' if ok else 'FAIL'}"
                + (
                    ""
                    if ok
                    else " — failed steps: "
                    + "; ".join(ctx.failed_steps or [f"run() returned {rc}"])
                )
            )
            print(f"artifacts: {art}")
        finally:
            # timings.json always lands: each phase records in its own
            # finally, so a raising run() still reports where the time went
            (art / "timings.json").write_text(
                json.dumps(timings, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            if ctx is not None:
                ctx.logfile.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
