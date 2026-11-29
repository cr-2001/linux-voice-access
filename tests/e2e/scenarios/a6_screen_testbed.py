#!/usr/bin/env python3
"""a6_screen_testbed.py — VS-62.6: deterministic-screen testbed self-test
(card A6). The kit the numbers-overlay work (VS-8.2/VS-57/VS-59) tests
against BEFORE the overlay exists:

  * deterministic fixture: the same three windows, the same slots and
    sizes (fixture.move_window — kdotool windowmove/windowsize, braced
    ids, live on kwin_wayland), rebuilt from a closed desktop;
  * pixel-agnostic position truth: in-guest s4_helpers/node_rects.py
    emits every frame/interactive node's ABSOLUTE AT-SPI rect (the same
    Component-extents call bench/probe_atspi.py bool-ifies as rect_ok);
  * vision evidence: grim screenshots pulled back (probes.screenshot);
  * the assertion primitive: probes.rect_diff — two row sets keyed by
    (app, name, role, path) + occurrence index, exact / within-tol /
    outside counts per matched row.

Self-test = the card's proof: lay the SAME three-window layout out twice
(build -> capture -> tear down -> rebuild -> capture) and assert the
desktop reproduced identically: every frame rect matched within 2 px,
the interactive rows overwhelmingly (>=85%) reproduced their rects, and
the two PNGs are distinct real captures (not a stale file).

NO PHRASES ARE DELIVERED: kit self-test, no commands involved.
Apps are the clean-image fixtures (konsole, dolphin, transmission-gtk);
no installs. Serial layout, no overlap — stacking order is irrelevant.
"""
from __future__ import annotations

import hashlib
import json
import shlex
import struct
import sys
import traceback
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s4_helpers import kit
else:
    from .s4_helpers import kit

DIR_PATH = "/home/tester/e2e-a6-dir"  # Dolphin's fixed folder: the title
# "e2e-a6-dir — Dolphin" is identical every launch (basename-based)
APPS = [
    {"label": "konsole", "proc_re": "konsole[6]?",
     "bus_re": r"(?i)konsole", "wm_re": r"(?i)tester@|konsole",
     "slot": (0.02, 0.07)},
    {"label": "dolphin", "proc_re": "dolphi[n]",
     "bus_re": r"(?i)dolphin", "wm_re": r"(?i)dolphin",
     "slot": (0.52, 0.07)},
    {"label": "transmission", "proc_re": "transmissio[n]-gtk",
     "bus_re": r"(?i)transmission", "wm_re": r"(?i)transmission",
     "slot": (0.26, 0.55)},
]
MIN_ROWS = 10             # a layout walk must see a real UI, not one
# frame; transmission-gtk's 560x360 window honestly carries ~15
# interactive rows (live 2026-11-29), konsole/dolphin clear this easily
INTERACTIVE_MIN_PCT = 85  # of matched interactive rows reproduced in tol


def _display_size(ctx) -> tuple[int, int]:
    """Screen pixels = the IHDR of a throwaway capture through the PROVEN
    helper path. Two ad-hoc guest probes died (live 2026-11-29): kdotool
    has no getdisplaygeometry on Wayland; a raw `grim` ssh probe fails
    with "compositor doesn't support the screen capture protocol"
    because it misses the session env probes.screenshot carries."""
    p = ctx.art / "size-probe.png"
    try:
        ctx.probes.screenshot(ctx.g, p)
        d = p.read_bytes()
        w, h = struct.unpack(">II", d[16:24])
        if 640 <= w <= 8192 and 480 <= h <= 8192:
            return int(w), int(h)
    except (ctx.probes.ProbeError, OSError, struct.error) as e:
        ctx.log(f"a6: display size unreadable ({e}) — assuming 1280x800")
    return 1280, 800


def _launch_placed(ctx, app: dict, x: int, y: int, w: int, h: int) -> None:
    """One app: its fixture launch, window gate, then the slot."""
    if app["label"] == "konsole":
        ctx.fixture.launch("konsole")
    elif app["label"] == "dolphin":
        ctx.g.sh(f"mkdir -p {shlex.quote(DIR_PATH)}")
        ctx.fixture.dolphin(DIR_PATH)
    else:
        ctx.fixture.transmission()
    ctx.fixture.wait_window(app["wm_re"], timeout=30)
    ctx.fixture.move_window(app["wm_re"], x, y, w, h)


def _build_capture(ctx, tag: str) -> tuple[dict[str, list[dict]], str]:
    """Lay the full layout out on a closed desktop and capture it twice
    over: PNG (vision) + rect rows per app (truth). Returns
    ({label: rows}, png sha256)."""
    ctx.fixture.close_all()
    w_px, h_px = _display_size(ctx)
    win_w = min(560, w_px // 2 - 40)
    win_h = min(360, h_px // 2 - 90)
    rows: dict[str, list[dict]] = {}
    for app in APPS:
        fx, fy = app["slot"]
        _launch_placed(ctx, app, int(w_px * fx), int(h_px * fy),
                       win_w, win_h)
    png = ctx.art / f"layout-{tag}.png"
    ctx.probes.screenshot(ctx.g, png)
    for app in APPS:
        r, out = kit.node_rects(ctx.g, app["bus_re"], app["label"], tag)
        kit.write_text(ctx.art, f"rects-{app['label']}-{tag}.jsonl",
                       "\n".join(json.dumps(r0, ensure_ascii=False)
                                 for r0 in r))
        if not r:
            ctx.fail(f"a6/rects-{app['label']}-{tag}: the walk saw zero "
                     f"nodes: {out[:200]}")
        rows[app["label"]] = r
    # tear the whole layout down; the next build must rebuild from zero
    for app in APPS:
        kit.kill_and_wait(ctx.g, app["proc_re"], app["wm_re"])
    return rows, hashlib.sha256(png.read_bytes()).hexdigest()


def run(ctx) -> int:
    result: dict = {
        "scenario": "a6_screen_testbed", "card": "VS-62.6",
        "subject": "A6 deterministic-screen testbed self-test "
                   "(kit for VS-8.2/VS-57/VS-59)",
        "fixture_order": ["close_all",
                          "build(3 apps -> slots) -> grim PNG + node_rects",
                          "kill all", "same build again", "rect_diff"],
        "phrases_delivered": [],
        "captured_definition": ("two independent builds of the same "
                                "three-window layout reproduce the same "
                                "AT-SPI rects (frames exact, interactive "
                                ">=85% within 2 px)"),
        "apps": {}, "diffs": {}, "findings": [], "checks": [],
    }
    checks: list[dict] = result["checks"]

    def check(name: str, ok: bool, detail: str) -> bool:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
        if not ok:
            ctx.fail(f"a6/{name}: {detail}")
        return bool(ok)

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        kit.write_result(ctx.art, result)
        return rc

    try:
        rows1, sha1 = _build_capture(ctx, "1")
        rows2, sha2 = _build_capture(ctx, "2")
        result["screenshots"] = {
            "layout-1.png": sha1, "layout-2.png": sha2}
        # Identical PNGs across the two identical builds are DETERMINISM,
        # not staleness (live 2026-11-29: byte-equal shots, 30 s apart).
        # The liveness proof is different: capture the EMPTY desktop
        # (both builds are torn down now) — a live capture must differ.
        result["png_bytes_identical_across_builds"] = sha1 == sha2
        png3 = ctx.art / "layout-3-empty.png"
        ctx.probes.screenshot(ctx.g, png3)
        sha3 = hashlib.sha256(png3.read_bytes()).hexdigest()
        result["screenshots"]["layout-3-empty.png"] = sha3
        check("captures-live", sha3 != sha2,
              "the empty-desktop capture hashed identically to the "
              "layout capture — the screenshot path returns a stale "
              "file, not the live screen")

        frame_total = frame_ok = 0
        live_total = live_ok = 0
        frames1 = [r for rs in rows1.values() for r in rs
                   if r.get("role") in ("frame", "dialog")]
        frames2 = [r for rs in rows2.values() for r in rs
                   if r.get("role") in ("frame", "dialog")]
        fd = ctx.probes.rect_diff(frames1, frames2, tol=2)
        frame_total = fd["matched"] + len(fd["outside"])
        frame_ok = fd["exact"] + fd["within_tol"]
        result["frame_diff"] = fd
        for app in APPS:
            lab = app["label"]
            d = ctx.probes.rect_diff(rows1[lab], rows2[lab], tol=2)
            result["diffs"][lab] = d
            matched = d["matched"]
            live_total += matched
            live_ok += d["exact"] + d["within_tol"]
            check(f"rows-{lab}", matched >= MIN_ROWS,
                  f"only {matched} matched interactive rows "
                  f"(>= {MIN_ROWS} required); only_a={d['only_a']} "
                  f"only_b={d['only_b']}")
            pct = 100.0 * (d["exact"] + d["within_tol"]) / matched \
                if matched else 0.0
            result["apps"][lab] = {"matched": matched, "exact": d["exact"],
                                   "within_tol": d["within_tol"],
                                   "outside": len(d["outside"]),
                                   "pct_reproduced": round(pct, 1)}
            if d["outside"]:
                result["findings"].append(
                    f"{lab}: {len(d['outside'])} row(s) moved between the "
                    f"two builds, worst: "
                    f"{json.dumps(d['outside'][0])[:220]}")
        check("frames-stable", frame_total > 0 and frame_ok == frame_total,
              f"{frame_ok}/{frame_total} frame rects reproduced within "
              f"2 px (need all {frame_total}); "
              f"only_a={fd['only_a']} only_b={fd['only_b']}")
        pct_total = 100.0 * live_ok / live_total if live_total else 0.0
        check("layout-reproduced",
              pct_total >= INTERACTIVE_MIN_PCT,
              f"{live_ok}/{live_total} interactive rects ({pct_total:.1f}%) "
              f"reproduced within 2 px across two independent builds "
              f"(need >= {INTERACTIVE_MIN_PCT}%)")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a6/gate: {e}")
    except Exception:
        ctx.fail("a6/apps: scenario crashed mid-run:\n"
                 + traceback.format_exc()[-1200:])
    return finish(1 if ctx.failed_steps else 0)
