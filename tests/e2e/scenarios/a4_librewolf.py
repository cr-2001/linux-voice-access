#!/usr/bin/env python3
"""a4_librewolf.py — VS-62.4: LibreWolf AT-SPI bus membership (card A4).

This scenario is the REPRO HARNESS for VS-39 (Chromium-family app not on
the a11y bus): it installs LibreWolf (flatpak, --user), launches it twice —
plain and with every accessibility env var forced on INSIDE the sandbox —
and records, per attempt, whether the app's node is PRESENT or ABSENT in
the a11y bus inventory while its window is provably alive. PASS = the
pipeline completed (deps + launch + dump + inventory); the membership
outcome is a FINDING in result.json for VS-39. Setting E2E_REQUIRE_BUS=1
(or passing --require-bus, which run_scenario does not forward — use the
env var) flips membership in the forced attempt to a hard assert: that is
the post-config-fix regression gate from the card.

Fixture order (explicit; each call is a gate):
  1. fixture.close_all()        — clean slate, no other app windows
  2. (no other fixture apps — LibreWolf is launched by this scenario)

NO PHRASES ARE DELIVERED (no ctx.inject calls): this is a pure
install+observe scenario, so there are no expected-command phrases to
check against grammar/commands.toml.

Method per attempt (baseline, then forced-a11y):
  * launch: flatpak run org.librewolf.LibreWolf — forced attempt adds
    --env=K=V for every var in A11Y_ENV, so the override lands INSIDE the
    sandbox (host-side export would not cross the flatpak boundary);
    readiness = wmctrl window wait on (?i)libre ?wolf, 120 s (first run
    after install builds a profile; the title may be bare or page+app).
  * evidence: /proc/<pid>/environ grep proves the override inside the
    sandbox; probe_atspi --list-apps gives the bus inventory
    (bus_apps-style "'name'  children=N" lines -> presence + window
    count=children); a targeted probe_atspi --app '(?i)libre ?wolf' run
    gives the frame count + tree walk stats; probes.atspi_dump gives the
    interactive-node dump of the whole desktop for the record.
  * teardown: pkill (bracket pattern) gated on process AND window gone.

Env vars forced on in the second attempt (the documented override — GTK
and Qt toolkit bridges, plus the legacy flags):
    GTK_MODULES=gail:atk-bridge  NO_AT_BRIDGE=0   ACCESSIBILITY_ENABLED=1
    GNOME_ACCESSIBILITY=1        QT_ACCESSIBILITY=1
    QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1

Installs are idempotent (check-then-install; already-there = fast no-op)
and every install command + outcome lands in <art>/deps.log. Integration:
take a guest snapshot right after this scenario's first PASS (suggested
name e2e-a4-deps) so reverts keep the flatpak layer.

result.json: deps outcomes, both attempt records, the VS-39 membership
finding, cleanup evidence. Exit 0 = pipeline completed (membership is a
FINDING unless E2E_REQUIRE_BUS).
"""
from __future__ import annotations

import os
import re
import sys
import traceback
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s4_helpers import kit
else:
    from .s4_helpers import kit

APP_ID = "io.gitlab.librewolf-community"  # the ONLY id on Flathub —
# org.librewolf.LibreWolf returns Not Found from the Flathub API and
# "Nothing matches" from flatpak (live 2026-11-29); the binary/window is
# still librewolf either way
FLATHUB_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"
GUEST_TMP = "/home/tester/e2e-a4"  # absolute: the probe shell needs it
WM_RE = r"(?i)libre ?wolf"         # window title may vary — name-match any
PROC_PATTERN = "libre[wW]olf"      # bracket trick: never match our own pgrep
LIBRE_RE = re.compile(r"(?i)libre ?wolf")

#: the accessibility env override attempted in the second launch (the
#: "config fix" candidates for the VS-39 Chromium-family gate)
A11Y_ENV = {
    "GTK_MODULES": "gail:atk-bridge",
    "NO_AT_BRIDGE": "0",
    "ACCESSIBILITY_ENABLED": "1",
    "GNOME_ACCESSIBILITY": "1",
    "QT_ACCESSIBILITY": "1",
    "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1",
}

#: hard-assert membership in the forced attempt (card's post-fix gate)
REQUIRE_BUS = (
    "--require-bus" in sys.argv
    or os.environ.get("E2E_REQUIRE_BUS", "").strip().lower()
    in ("1", "true", "yes"))


def _attempt(ctx, label: str, env_pairs: dict | None) -> dict:
    """One launch + the full evidence set. Records named failures via
    ctx.fail itself; returns the (possibly partial) attempt record."""
    art = ctx.art
    att: dict = {"label": label, "flatpak_env": dict(env_pairs or {}),
                 "launched": False, "window": None, "window_count": None,
                 "proc_env": None, "bus_presence": None, "bus_row": None,
                 "bus_apps_all": None, "probe_windows": None,
                 "probe_sections": None, "probe_header": None,
                 "dump_rows_librewolf": None, "dump_total_rows": None}
    argv = ["run"]
    for k, v in (env_pairs or {}).items():
        argv.append(f"--env={k}={v}")
    argv.append(APP_ID)
    try:
        ctx.fixture.launch("flatpak", *argv)
        att["launched"] = True
    except RuntimeError as e:
        ctx.fail(f"a4/launch-{label}: flatpak run spawn failed: {e}")
        return att
    try:
        att["window"] = ctx.fixture.wait_window(WM_RE, timeout=120)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a4/window-{label}: flatpak run {APP_ID} showed no "
                 f"LibreWolf window within 120 s: {e}")
        return att

    # proof the --env pairs crossed into the sandbox (None = unreadable)
    att["proc_env"] = kit.filtered_environ(
        ctx.g, PROC_PATTERN, r"GTK_MODULES|NO_AT_BRIDGE|QT_ACCESSI|ACCESSIB")

    # bus inventory — the bus_apps-style rows the card names
    inv = kit.list_apps(ctx.g)
    kit.write_text(art, f"busapps-{label}.txt", inv)
    if inv.startswith("ERR"):
        ctx.fail(f"a4/bus-inventory-{label}: probe_atspi --list-apps "
                 f"failed: {inv[:250]}")
    else:
        rows = kit.parse_bus_apps(inv)
        att["bus_apps_all"] = sorted(r["name"] for r in rows)
        lw = [r for r in rows if LIBRE_RE.search(r["name"])]
        att["bus_presence"] = bool(lw)
        if lw:
            att["bus_row"] = lw[0]
            att["window_count"] = lw[0]["children"]

    # targeted probe run: frame count + walk stats for THIS app only
    dump_remote = f"{GUEST_TMP}-{label}.jsonl"
    out = kit.run_probe(ctx.g, [
        "--app", r"(?i)libre ?wolf", "--cap", "5000", "--budget", "30",
        "--dump-nodes", dump_remote], timeout=200)
    kit.write_text(art, f"probe-{label}.txt", out)
    att["probe_header"] = kit.probe_header(out)
    secs = kit.probe_app_sections(out)
    att["probe_sections"] = secs
    if out.startswith("ERR"):
        ctx.fail(f"a4/probe-{label}: targeted probe_atspi run failed: "
                 f"{out[:250]}")
    elif not secs:
        ctx.log(f"probe-{label}: no LibreWolf app block — "
                f"'no bus apps matched' output recorded")
    else:
        att["probe_windows"] = {name: sec["windows"]
                                for name, sec in secs.items()}

    # full-desktop interactive-node dump for the record (default app set +
    # whatever matches; the targeted dump above holds LibreWolf's own rows)
    try:
        text = ctx.probes.atspi_dump(ctx.g, f"{GUEST_TMP}-all-{label}.jsonl",
                                     art / f"dump-{label}.jsonl")
        rows = kit.parse_jsonl(text)
        att["dump_total_rows"] = len(rows)
        att["dump_rows_librewolf"] = sum(
            1 for r in rows if LIBRE_RE.search(str(r.get("app", ""))))
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a4/dump-{label}: probes.atspi_dump failed: {e}")
    return att


def _cleanup(ctx, result: dict, tag: str) -> None:
    """Kill the LibreWolf instance; gate on process AND window gone."""
    ev = kit.kill_and_wait(ctx.g, PROC_PATTERN, WM_RE)
    result["cleanups"].append({"tag": tag, **ev})
    if not (ev["process_gone"] and ev["window_gone"]):
        ctx.fail(f"a4/cleanup-{tag}: LibreWolf instance not gone: {ev}")


def _membership(ctx, result: dict, base: dict | None,
                forced: dict | None) -> str:
    """Turn the two attempt records into the VS-39 finding (and, when
    E2E_REQUIRE_BUS is set, the hard assert on the forced attempt)."""
    pres_b = bool(base and base.get("bus_presence"))
    pres_f = bool(forced and forced.get("bus_presence"))
    if pres_b and pres_f:
        outcome = "present-both"
        finding = ("LibreWolf node PRESENT on the a11y bus in both the "
                   "baseline and the forced-a11y launch (window alive). "
                   "VS-39 does not reproduce on this snapshot.")
    elif pres_f and not pres_b:
        outcome = "absent-baseline-present-forced"
        finding = ("env override CHANGED bus membership: ABSENT at "
                   "baseline, PRESENT with the forced accessibility env "
                   f"vars ({', '.join(A11Y_ENV)}). This is the VS-39 "
                   "config fix — record which vars matter next run.")
    elif pres_b and not pres_f:
        outcome = "present-baseline-absent-forced"
        finding = ("node PRESENT at baseline but ABSENT with the forced "
                   "env — the override broke registration; inspect "
                   "proc_env of both attempts.")
    else:
        outcome = "absent-both"
        finding = ("REPRO (VS-39): window provably alive in both "
                   "launches, LibreWolf node ABSENT from the a11y bus "
                   "even with the accessibility env vars forced inside "
                   "the sandbox. This scenario is the harness.")
    result["bus_membership"] = {"outcome": outcome,
                                "baseline_present": pres_b,
                                "forced_present": pres_f,
                                "require_bus": REQUIRE_BUS}
    ctx.log(f"bus membership: {outcome}")
    if REQUIRE_BUS and not pres_f:
        ctx.fail(f"a4/require-bus: E2E_REQUIRE_BUS set but the forced-"
                 f"a11y launch still has no LibreWolf node on the bus "
                 f"(its window was alive: "
                 f"{bool(forced and forced.get('window'))})")
    return finding


def run(ctx) -> int:
    art = ctx.art
    result: dict = {
        "scenario": "a4_librewolf", "card": "VS-62.4",
        "subject": "VS-39 LibreWolf a11y-bus membership (repro harness)",
        "fixture_order": ["close_all"],
        "phrases_delivered": [],
        "deps": {}, "attempts": [], "cleanups": [],
        "require_bus": REQUIRE_BUS, "env_override": A11Y_ENV,
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    # -- fixture -------------------------------------------------------------
    try:
        ctx.fixture.close_all()
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a4/close-all: initial desktop not clean: {e}")
        return finish(1)

    # -- deps (idempotent, every step logged to <art>/deps.log) --------------
    dlog = kit.DepsLog(art)
    result["deps_log"] = str(dlog.path)
    deps = [
        ("a4/deps-flatpak",
         "command -v flatpak",
         "sudo dnf -y install flatpak", 900),
        ("a4/deps-atspi-client",
         'python3 -c "import pyatspi" 2>/dev/null || '
         'python3 -c "import gi"',
         "sudo dnf -y install python3-pyatspi python3-gobject", 900),
        ("a4/deps-flathub",
         "flatpak remotes --user | grep -qw flathub",
         f"flatpak remote-add --if-not-exists --user flathub {FLATHUB_URL}",
         300),
        ("a4/deps-librewolf",
         f"flatpak list --app --user --columns=application "
         f"| grep -qx {APP_ID}",
         f"flatpak install -y --noninteractive --user flathub {APP_ID}",
         1800),
    ]
    for label, check, install, timeout in deps:
        outcome = kit.ensure_dep(ctx, dlog, label, check, install, timeout)
        result["deps"][label] = outcome
        ctx.log(f"{label}: {outcome}")
        if outcome.startswith("FAILED"):
            ctx.fail(f"{label}: {outcome}")
            return finish(1)

    # -- attempts (baseline, then forced-a11y) --------------------------------
    base = forced = None
    try:
        base = _attempt(ctx, "baseline", None)
        result["attempts"].append(base)
        _cleanup(ctx, result, "baseline")
        forced = _attempt(ctx, "forced-a11y", A11Y_ENV)
        result["attempts"].append(forced)
    except Exception:
        ctx.fail(f"a4/attempts: scenario crashed mid-run:\n"
                 f"{traceback.format_exc()}")
    finally:
        _cleanup(ctx, result, "final")

    result["vs39_finding"] = _membership(ctx, result, base, forced)
    return finish(1 if ctx.failed_steps else 0)
