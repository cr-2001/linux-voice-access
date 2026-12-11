#!/usr/bin/env python3
"""run_scenario.py — VS-62 host runner: one scenario against a live guest.

    python tests/e2e/run_scenario.py --scenario a1_vs24_evidence \
        [--stack wayland] [--no-revert]

The guest must already be UP: this runner NEVER calls scripts/vm.sh (only
the main session boots/reverts; --no-revert is accepted for orchestrator
compat and changes nothing — reverting was never this runner's job).

Flow: connect -> ensure_runtime -> repo sync + venv pins (idempotent) ->
import scenarios.<name> -> run(ctx) -> pull artifacts -> PASS/FAIL line +
artifact dir. Exit 0 on PASS, 1 on FAIL (nonzero run() return or any
ctx.fail() step). Artifacts: /project/voicectl-vm/e2e-runs/<name>-<UTCts>/
(events.jsonl, node dumps, screenshots, probe.log).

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
from pathlib import Path

HERE = Path(__file__).resolve().parent  # tests/e2e
sys.path.insert(0, str(HERE))           # so `import scenarios.<name>` works

from lib import probes                   # noqa: E402
from lib.fixture import Fixture          # noqa: E402
from lib import guest as guest_mod       # noqa: E402


class Ctx:
    """The scenario's whole world: guest handle, fixture, probes module,
    artifact dir, logging, and the inject() seam."""

    def __init__(self, g, art: Path) -> None:
        self.g = g
        self.fixture = Fixture(g)
        self.probes = probes
        self.art = art
        self.logfile = (art / "probe.log").open("a", encoding="utf-8")
        self.failed_steps: list[str] = []
        self._inject_seq = 0

    def log(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        self.logfile.write(line + "\n")
        self.logfile.flush()

    def fail(self, msg: str) -> None:
        """Record a named divergent step; run_scenario exits 1 on any."""
        self.failed_steps.append(msg)
        self.log(f"FAIL-STEP {msg}")

    def inject(self, phrases: list[str]) -> list[dict]:
        """Upload the phrase list, run inject_main in the guest, wait for it
        to finish, pull the debug session back, and return the parsed
        deliver/atspi event rows (list of dicts, file order). The whole run
        blocks here — inject calls are synchronous by contract."""
        self._inject_seq += 1
        tag = f"inject-{self._inject_seq}"
        # run-id namespacing: tag names recycle across runs, and a bare
        # inject-<n> debug dir would re-pull older runs' sessions into this
        # run's parse (b8 failure 2026-12-08). Guest sessions all stay.
        remote = f"~/e2e-inject/{self.art.name}/{tag}"
        phrases_file = self.art / f"{tag}-phrases.txt"
        phrases_file.write_text("\n".join(phrases) + "\n", encoding="utf-8")
        self.g.sh(f"mkdir -p {remote}/debug")
        self.g.put(phrases_file, f"{remote}/phrases.txt")
        cmd = (f"{self.g.env_pre} ~/voicectl/.venv/bin/python "
               f"~/voicectl/tests/e2e/lib/inject_main.py "
               f"--phrases {remote}/phrases.txt --debug-dir {remote}/debug")
        timeout = 120 + len(phrases) * 10
        self.log(f"{tag}: delivering {len(phrases)} phrase(s), "
                 f"~{2.5 * (len(phrases) + 1):.0f} s of pacing")
        out = self.g.sh(cmd, timeout=timeout)
        for ln in out.splitlines():
            if ln.strip():
                self.log(f"{tag}| {ln.strip()}")
        # full debug dir back (events.jsonl + atspi node dumps), then the
        # event rows the scenario asserts on
        self.g.get(f"{remote}/debug", self.art / tag / "debug")
        events: list[dict] = []
        for ev_file in sorted((self.art / tag / "debug").glob(
                "session-*/events.jsonl")):
            for ln in ev_file.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(ln)
                except json.JSONDecodeError:
                    self.log(f"{tag}: skipping unparseable events line")
                    continue
                if row.get("ev") in ("deliver", "atspi", "confirm"):
                    row["_session"] = ev_file.parent.name
                    events.append(row)
        self.log(f"{tag}: {len(events)} deliver/atspi/confirm event(s) parsed")
        return events


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Run one VS-62 feature-test scenario against the live "
                    "guest (which must already be booted)")
    ap.add_argument("--scenario", required=True,
                    help="module name under tests/e2e/scenarios (no .py)")
    ap.add_argument("--stack", default="wayland",
                    choices=sorted(guest_mod.PORTS),
                    help="guest stack = which SSH port (default wayland)")
    ap.add_argument("--no-revert", action="store_true",
                    help="accepted for orchestrator compatibility; this "
                         "runner never reverts or touches vm.sh anyway")
    args = ap.parse_args()

    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    art = guest_mod.VM_DIR / "e2e-runs" / f"{args.scenario}-{stamp}"
    art.mkdir(parents=True, exist_ok=True)

    module = importlib.import_module(f"scenarios.{args.scenario}")
    g = guest_mod.connect(args.stack)
    ctx = Ctx(g, art)
    ctx.stack = args.stack  # scenarios that measure per-stack (a7)
    ctx.log(f"scenario={args.scenario} stack={args.stack} art={art}")
    guest_mod.ensure_runtime(g)
    guest_mod.sync_repo(g)

    rc = 1
    try:
        rc = module.run(ctx)
    except Exception:
        ctx.log("scenario raised:\n" + traceback.format_exc())
        rc = 1

    # last-resort screenshot: half the time the failure IS the desktop
    try:
        probes.screenshot(g, art / "end.png")
    except Exception as e:
        print(f"[runner] end screenshot failed: {e}", flush=True)
    ctx.logfile.close()

    ok = rc == 0 and not ctx.failed_steps
    print(f"\nscenario {args.scenario}: "
          f"{'PASS' if ok else 'FAIL'}"
          + ("" if ok else " — failed steps: "
             + "; ".join(ctx.failed_steps or [f"run() returned {rc}"])))
    print(f"artifacts: {art}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
