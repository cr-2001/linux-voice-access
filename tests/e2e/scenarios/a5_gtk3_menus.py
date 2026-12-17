#!/usr/bin/env python3
"""GTK3 menu-bar Action matrix.

Research-bench for (GTK3 menu items expose no Action interface over
AT-SPI on Fedora): launches the menued GTK3 apps the guest has —
transmission-gtk (guaranteed), file-roller and eog (dnf-installed if
missing) — and, per app, records every DIRECT menu-bar item as one JSONL
row: name, role, states, has_action (Action interface present at all),
action_count, action_names. The matrix artifact is
<art>/gtk3-menu-matrix.jsonl; result.json aggregates per-app
named-vs-actioned counts for the solution-space memo. No production
code changes; nothing is ever clicked, no menu is opened — the walk is
read-only (in-guest helper s4_helpers/menu_matrix.py, pyatspi via the
probe's backends, run with SYSTEM python3).

Fixture order (explicit; each call is a gate):
  1. fixture.close_all()      — clean slate
  2. per app, serially: launch -> wait_window -> matrix walk -> pkill
     (serial because "which app is on the bus" must have exactly one
     candidate per regex)

NO PHRASES ARE DELIVERED (no ctx.inject calls): research scenario, so
there are no expected-command phrases to check against
grammar/commands.toml.

Installs are idempotent (rpm -q check first; already-there = fast no-op)
with a long dnf timeout, every command logged to <art>/deps.log.
Install failure for one app is a FINDING (app skipped), not a hard fail:
the PASS gate below needs >=2 apps anyway.

PASS = matrix captured (>=1 menu-bar item row) for >=2 apps. Apps matched
on the bus but exposing no menu bar (GNOME headerbar migration) are
recorded with items=0 as data; the a11y bus names the helper saw on
a NO-MATCH go into the app record so the regex can be widened next run.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import traceback
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s4_helpers import kit
else:
    from .s4_helpers import kit

GUEST_TMP = "/home/tester/e2e-a5"  # absolute: no ~ in scp/sh quoting
MENU_MATRIX = f"{kit.GUEST_REPO}/tests/e2e/scenarios/s4_helpers/menu_matrix.py"

#: the app table. bus_re is what the IN-GUEST helper matches AT-SPI app
#: node names with (candidates OR'd — which one hit is recorded per row);
#: proc_re uses the bracket trick (transmissio[n]) so the ssh shell
#: running pkill/pgrep never matches itself.
APPS = [
    {
        "label": "transmission",
        "package": "transmission-gtk",
        "bins": ["transmission-gtk", "transmission"],
        "wm_re": r"(?i)transmission",
        "proc_re": "transmissio[n]",
        "bus_re": r"(?i)transmission",
    },
    {
        "label": "file-roller",
        "package": "file-roller",
        "bins": ["file-roller"],
        "wm_re": r"(?i)archive manager|file.?roller",
        "proc_re": "file-rolle[r]",
        "bus_re": r"(?i)file.?roller|file roller|archive manager",
    },
    # file-roller is GTK4/Adwaita on F43: a11y node present, walked=44,
    # ZERO "menu bar" roles — hamburger popovers replaced the menu bar.
    # It stays listed as negative evidence but can't
    # feed the >=2 gate. Nautilus/GNOME Files 4x is GTK4 for the same
    # reason — the classic GtkMenuBar lives in the non-GNOME stacks now.
    # mousepad (XFCE GTK3 editor) proved the second menu bar: 6 items,
    # 6/6 actioned (vs transmission's 0/5). Candidates that did NOT
    # work on F43 and are not to be re-added: thunar (no such package
    # in the Fedora repos) and gthumb
    # (rpm installs fine yet shows NO window within 60 s under
    # kwin_wayland + software GL — a11y probe never reached).
    {
        "label": "mousepad",
        "package": "mousepad",
        "bins": ["mousepad"],
        "wm_re": r"(?i)mousepad",
        "proc_re": "mousepa[d]",
        "bus_re": r"(?i)mousepad",
    },
    {
        "label": "eog",
        "package": "eog",
        "bins": ["eog"],
        "wm_re": r"(?i)image viewer|eog",
        "proc_re": "eo[g]",
        "bus_re": r"(?i)eog|image viewer|eye of gnome",
        # eog with NO file opens nothing useful under GNOME 4x — the F43 run
        # timed out the readiness gate. A named file fixes
        # both: a real window, and the title carries "eog" either way.
        "args": ["/home/tester/eog-sample.pbm"],
    },
]

#: tiny portable bitmap written by shell printf — no ffmpeg/PIL needed
PBM_WRITE = "printf 'P1\\n4 4\\n0101010101010101\\n' > /home/tester/eog-sample.pbm"


def _resolve_bin(ctx, app: dict) -> str | None:
    """First of app['bins'] that exists on the guest PATH."""
    for b in app["bins"]:
        out = ctx.g.sh_try(f"command -v {shlex.quote(b)}", timeout=30)
        if not out.startswith("ERR"):
            return out.strip().splitlines()[-1].strip() or b
    return None


def _matrix_rows(ctx, app: dict) -> tuple[list[dict], str]:
    """Run the in-guest menu walk for one app; return (rows, helper
    stdout). Rows land in <art>/menu-matrix-<label>.jsonl too."""
    remote = f"{GUEST_TMP}-{app['label']}.jsonl"
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} python3 {MENU_MATRIX} "
        f"--app {shlex.quote(app['bus_re'])} --label {app['label']} "
        f"--out {shlex.quote(remote)} --settle 30",
        timeout=150,
    )
    kit.write_text(ctx.art, f"menu-matrix-{app['label']}.probe.txt", out)
    if out.startswith("ERR"):
        ctx.fail(f"a5/matrix-{app['label']}: helper run failed: {out[:250]}")
        return [], out
    text = ctx.g.sh_try(f"cat {shlex.quote(remote)}", timeout=30)
    if text.startswith("ERR"):
        ctx.fail(f"a5/matrix-{app['label']}: helper wrote no matrix file: {out[:150]}")
        return [], out
    kit.write_text(ctx.art, f"menu-matrix-{app['label']}.jsonl", text)
    return kit.parse_jsonl(text), out


def _aggregate(rows: list[dict]) -> dict:
    """Per-app named-vs-actioned counts — the memo numbers."""
    roles = Counter(r.get("role", "") for r in rows)
    vocab = Counter(a for r in rows for a in r.get("action_names", []))
    return {
        "items": len(rows),
        "named": sum(1 for r in rows if (r.get("name") or "").strip()),
        "actioned": sum(1 for r in rows if r.get("has_action") and r.get("action_count", 0)),
        "action_iface_no_names": sum(
            1 for r in rows if r.get("has_action") and not r.get("action_count", 0)
        ),
        "no_action_iface": sum(1 for r in rows if not r.get("has_action")),
        "roles": dict(roles),
        "action_names": dict(vocab),
        "bus_names": sorted({r.get("bus_name", "") for r in rows}),
        "windows": sorted({r.get("window", "") for r in rows}),
    }


def run(ctx) -> int:
    art = ctx.art
    result: dict = {
        "scenario": "a5_gtk3_menus",
        "card": "VS-62.5",
        "subject": "VS-41 GTK3 menu-bar Action matrix (research bench)",
        "fixture_order": ["close_all", "per app: launch -> wait_window -> matrix -> kill"],
        "phrases_delivered": [],
        "captured_definition": (
            "helper matched the app on the a11y bus and produced >=1 menu-bar item row"
        ),
        "deps": {},
        "apps": {},
        "cleanup": {},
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
        ctx.fail(f"a5/close-all: initial desktop not clean: {e}")
        return finish(1)

    # -- deps: system a11y client + the two optional apps (idempotent) -------
    dlog = kit.DepsLog(art)
    result["deps_log"] = str(dlog.path)
    deps = [
        (
            "a5/deps-atspi-client",
            'python3 -c "import pyatspi" 2>/dev/null || python3 -c "import gi"',
            "sudo dnf -y install python3-pyatspi python3-gobject",
            900,
        )
    ]
    deps += [
        (
            f"a5/deps-{app['package']}",
            f"rpm -q {app['package']}",
            f"sudo dnf -y install {app['package']}",
            900,
        )
        for app in APPS
    ]
    failed_dep_apps: set[str] = set()
    for label, check, install, timeout in deps:
        outcome = kit.ensure_dep(ctx, dlog, label, check, install, timeout)
        result["deps"][label] = outcome
        ctx.log(f"{label}: {outcome}")
        if label == "a5/deps-atspi-client" and outcome.startswith("FAILED"):
            ctx.fail(f"{label}: {outcome}")
            return finish(1)
        for app in APPS:
            if label == f"a5/deps-{app['package']}" and outcome.startswith("FAILED"):
                failed_dep_apps.add(app["label"])

    # -- per-app matrix, serially ---------------------------------------------
    all_rows: list[dict] = []
    launched: list[dict] = []
    try:
        for app in APPS:
            rec: dict = {
                "skipped": None,
                "binary": None,
                "deps": result["deps"].get(f"a5/deps-{app['package']}"),
                "window": None,
                "helper_stdout": None,
                "cleanup": None,
            }
            result["apps"][app["label"]] = rec
            if app["label"] in failed_dep_apps:
                rec["skipped"] = "dependency install failed — app not attempted (FINDING, see deps)"
                ctx.log(f"a5/{app['label']}: skipped — dnf install failed")
                continue
            binp = _resolve_bin(ctx, app)
            if binp is None:
                rec["skipped"] = "no binary on PATH after install check"
                ctx.log(f"a5/{app['label']}: skipped — binary not found")
                continue
            rec["binary"] = binp
            argv = list(app.get("args", []))
            if argv:
                ctx.g.sh(PBM_WRITE)
            try:
                ctx.fixture.launch(binp, *argv)
                launched.append(app)
                rec["window"] = ctx.fixture.wait_window(app["wm_re"], timeout=60)
            except RuntimeError as e:
                ctx.fail(f"a5/launch-{app['label']}: spawn failed: {e}")
                rec["skipped"] = f"spawn failed: {e}"
                continue
            except ctx.probes.ProbeError as e:
                ctx.fail(
                    f"a5/window-{app['label']}: no window matching "
                    f"{app['wm_re']!r} within 60 s: {e}"
                )
                rec["skipped"] = f"window never formed: {e}"
                kit.kill_and_wait(ctx.g, app["proc_re"], app["wm_re"])
                continue

            rows, out = _matrix_rows(ctx, app)
            rec["helper_stdout"] = out
            if rows:
                all_rows.extend(rows)
                rec.update(_aggregate(rows))
                rec["matrix_artifact"] = str(art / f"menu-matrix-{app['label']}.jsonl")
            elif "NO-MATCH" in out:
                rec["skipped"] = "a11y bus had no app matching bus_re"
                m = re.search(r"seen=(\[.*\])", out)
                if m:
                    rec["bus_apps_seen"] = m.group(1)
            elif "BACKEND-UNUSABLE" in out:
                ctx.fail(f"a5/matrix-{app['label']}: no a11y backend in guest: {out[:200]}")
                rec["skipped"] = "a11y backend unusable"
            else:
                # matched on the bus, walked clean, zero items: headerbar
                # app with no menu bar — expected data, not a failure
                rec.update(_aggregate([]))

            ev = kit.kill_and_wait(ctx.g, app["proc_re"], app["wm_re"])
            rec["cleanup"] = ev
            if not (ev["process_gone"] and ev["window_gone"]):
                # recorded, not fatal: the final sweep below retries
                ctx.log(f"a5/{app['label']}: cleanup incomplete: {ev}")
    except Exception:
        ctx.fail("a5/apps: scenario crashed mid-run:\n" + traceback.format_exc())
    finally:
        # final sweep: whatever is still up from this run goes down
        for app in launched:
            ev = kit.kill_and_wait(ctx.g, app["proc_re"], app["wm_re"])
            result["cleanup"][app["label"]] = ev
            if not (ev["process_gone"] and ev["window_gone"]):
                ctx.fail(f"a5/cleanup-{app['label']}: app still alive at end of run: {ev}")
        ctx.g.sh_try(f"rm -f {GUEST_TMP}-*.jsonl")

    # -- matrix artifact + coverage gate --------------------------------------
    matrix_path = kit.write_text(
        art,
        "gtk3-menu-matrix.jsonl",
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in all_rows),
    )
    captured = [lbl for lbl, rec in result["apps"].items() if rec.get("items")]
    result["matrix_artifact"] = matrix_path
    result["matrix_lines"] = len(all_rows)
    result["apps_captured"] = captured
    result["vs41_summary"] = {
        lbl: {
            k: rec.get(k)
            for k in (
                "items",
                "named",
                "actioned",
                "action_iface_no_names",
                "no_action_iface",
                "roles",
                "action_names",
            )
        }
        for lbl, rec in result["apps"].items()
        if rec.get("items") is not None
    }
    ctx.log(f"matrix: {len(all_rows)} row(s) from {len(captured)} app(s): {captured}")
    if len(captured) < 2:
        status = "; ".join(
            f"{lbl}: " + (rec.get("skipped") or f"{rec.get('items')} items")
            for lbl, rec in result["apps"].items()
        )
        ctx.fail(
            f"a5/matrix-coverage: matrix captured for "
            f"{len(captured)} app(s) ({captured}), need >=2 — "
            f"per-app status: {status}"
        )
    return finish(1 if ctx.failed_steps else 0)
