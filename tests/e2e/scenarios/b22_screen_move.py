#!/usr/bin/env python3
"""b22_screen_move.py — VS-76: voice 'window to next/previous screen' moves
the ACTIVE window across KWin screens.

The scenario runs on whatever the guest is booted as and picks its leg from
the PCI device count the VM was given (scripts/vm.sh VM_HEADS):

* heads >= 2 (VM_HEADS=2 cold boot: virtio-vga `main` + virtio-gpu-pci
  `sec2`, each with one connected head and its own renderD — guest-proven
  2026-12-13): a preflight puts the outputs side-by-side with
  kscreen-doctor and reads the geometry back from KWin's
  supportInformation (identical EDIDs make KWin's automatic placement
  stack both screens at 0,0 — every move would be a silent no-op there),
  then: place the fixture at a known position, say the phrase, and
  require the window to land inside the second screen's rectangle; a
  per-console QMP screendump of both devices is captured as pixel evidence;
  then the reverse phrase must bring it back.
* heads == 1 (every normal boot, snapshot included): the same phrases fire
  through the same daemon route but KWin has one screen, so the window must
  not move and the run must stay clean — the idempotency leg (AC#4).

Both stacks: geometry is read with kdotool over KWin's D-Bus (b16's lesson:
works identically on kwin_wayland and kwin_x11; wmctrl is X11-only). The
map under test is the synced shipped grammar/commands.toml — only [exec]
confirm is rewritten (to `off`, so the row fires on first contact), never
the map (b16's audit rule).

Run: python tests/e2e/run_scenario.py --scenario b22_screen_move
     (guest booted normally for the single-head leg; after
      `VM_HEADS=2 scripts/vm.sh up wayland` — cold boot, no snapshot —
      for the two-screen leg. x11 takes the same two boots.)
"""
from __future__ import annotations

import re
import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
    from b16_close_window import set_confirm
else:
    from .s3_helpers import kit
    from .b16_close_window import set_confirm

NEXT_PHRASE = "window to next screen"
PREV_PHRASE = "window to previous screen"
# Marker half of the fixture title (konsole renders "VS76MOVE — Konsole").
TITLE = "VS76MOVE"
# Where the fixture is parked before each phrase, and the guest output mode
# width (both heads run the 1280x800 EDID mode — vm.sh golden; recorded in
# result notes so the threshold's basis is auditable).
PLACE_X, PLACE_Y = 300, 200
SCREEN_W = 1280


# -- fixture (b16's shape: one konsole --nofork = one window, titled via the
# Session DBus API so the KWin list match is unambiguous) ---------------------

def fixture_windows(ctx) -> list[dict]:
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [w for w in wins.values() if re.search(TITLE, w["title"], re.I)]


def kill_fixture_windows(ctx) -> bool:
    """Kill the fixture konsoles BY NAME (never -f: self-kill proven live,
    docs/VM-PLAYBOOK.md), gate on the window list being empty again."""
    ctx.g.sh_try("pkill konsole; sleep 1.5; pkill -9 konsole; true")
    ok, _ = kit.poll(lambda: not fixture_windows(ctx)
                     and not kit.proc_pids(ctx, "konsole"), 15.0, 1.0)
    return ok


def spawn_window(ctx, qbus: str) -> str | str:
    """Fresh dedicated focused window; returns its KWin window id, or raises
    KitError naming the gate that timed out (b16's spawn_window, window id
    instead of pid as the return — geometry is keyed on the id)."""
    before = kit.proc_pids(ctx, "konsole")
    ctx.fixture.launch("konsole", "--nofork")
    ok, _ = kit.poll(lambda: kit.proc_pids(ctx, "konsole") - before, 30.0, 2.0)
    if not ok:
        raise kit.KitError("konsole --nofork never started")
    pid = sorted(kit.proc_pids(ctx, "konsole") - before)[-1]
    svc = f"org.kde.konsole-{pid}"

    def titled() -> bool:
        out = ctx.g.sh_try(f"{ctx.g.env_pre} {qbus} {svc} /Sessions/1 "
                           "org.kde.konsole.Session.setTitle 1 " + TITLE)
        return not out.startswith("ERR")

    ok, _ = kit.poll(titled, 30.0, 2.0)
    if not ok:
        raise kit.KitError(f"{svc} /Sessions/1 never answered setTitle")
    ok, _ = kit.poll(lambda: fixture_windows(ctx), 30.0, 1.0)
    if not ok:
        raise kit.KitError(f"no window titled {TITLE} in the KWin list")
    ctx.fixture.focus_window(rf"(?i){re.escape(TITLE)}")
    fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(TITLE)}", 8.0)
    if not fok:
        raise kit.KitError(f"the {TITLE} window never became the active "
                           f"window (kdotool says {fname!r})")
    wid = ctx.g.sh_try(f"{ctx.g.env_pre} kdotool getactivewindow").strip()
    if not wid or wid.startswith("ERR"):
        raise kit.KitError("kdotool getactivewindow did not name the fixture")
    return wid


# -- geometry oracle ----------------------------------------------------------

def geom(ctx, wid: str) -> tuple[int, int] | None:
    """(x, y) of the window's top-left, kdotool over KWin's D-Bus — the same
    verb on both stacks (b16). None when the read or the parse fails."""
    out = ctx.g.sh_try(f"{ctx.g.env_pre} kdotool getwindowgeometry "
                       f"{shlex.quote(wid)}")
    m = re.search(r"Position:\s*(-?\d+),(-?\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def park(ctx, wid: str) -> tuple[int, int] | None:
    """Move the fixture to the known spot and read it back (the position the
    move legs start from; kdotool windowmove works on both stacks)."""
    ctx.g.sh_try(f"{ctx.g.env_pre} kdotool windowmove "
                 f"{shlex.quote(wid)} {PLACE_X} {PLACE_Y}")
    time.sleep(1.5)
    return geom(ctx, wid)


def report(inj, pattern: str) -> list[str]:
    """Daemon lane lines from the injector's streams (b16's rule: self-report
    and gate log land on different streams — search both)."""
    rx = re.compile(pattern)
    return [ln.strip() for stream in (inj.stdout, inj.stderr)
            for ln in stream.splitlines() if rx.search(ln)]


def extend_layout(ctx) -> tuple[bool, str]:
    """Put the two outputs side-by-side and prove the compositor applied it.
    With identical EDIDs the automatic placement stacks both screens at 0,0
    — numScreens is still 2 and every screen move is a silent no-op
    (measured 2026-12-14 on the 2-head wayland guest: both screens
    0,0,1280x800, invokeShortcut answered, nothing moved).

    Wayland: kscreen-doctor, which needs the session environment — without
    WAYLAND_DISPLAY it aborts on the xcb platform plugin (SIGABRT — the true
    cause of the earlier "rc=134, unusable" note; with env_pre it works).
    Layout truth is read from KWin's own supportInformation, not the tool.
    X11 (measured on the first x11 2-head boot, 2026-12-14): modesetting
    loads both cards but leaves provider 1 unassociated, so X shows one
    monitor — `xrandr --setprovideroutputsource 1 0` links it, `--auto`
    brings the output up, `--right-of` places it. Geometry truth is the
    xrandr connected list. Returns (ok, observed)."""
    def clean(s: str) -> str:
        return re.sub(r"\x1b\[[0-9;]*m", "", s)  # kscreen-doctor colorizes

    stack = getattr(ctx, "stack", "wayland")
    if stack == "x11":
        ctx.g.sh_try(f"{ctx.g.env_pre} xrandr --setprovideroutputsource "
                     "1 0; true")
        ctx.g.sh_try(f"{ctx.g.env_pre} xrandr --auto; true")
        time.sleep(2)
        names = sorted(re.findall(r"^(\S+) connected",
                                  ctx.g.sh_try(f"{ctx.g.env_pre} xrandr"),
                                  re.M))
        if len(names) >= 2:
            ctx.g.sh_try(f"{ctx.g.env_pre} xrandr --output {names[1]} "
                         f"--right-of {names[0]}; true")
            time.sleep(2)
        out = ctx.g.sh_try(f"{ctx.g.env_pre} xrandr")
        xs = sorted(int(m) for m in re.findall(
            r" connected (?:primary )?\d+x\d+\+(\d+)\+\d+", out))
        return xs[:2] == [0, SCREEN_W], f"outputs={names} x-offsets={xs}"

    names_out = clean(ctx.g.sh_try(f"{ctx.g.env_pre} kscreen-doctor -o"))
    names = sorted(re.findall(r"Output: \d+ (\S+)", names_out))
    if len(names) < 2:
        return False, f"kscreen-doctor -o named {names!r} of " \
            f"{names_out[:120]!r}"
    a, b = names[0], names[1]
    ctx.g.sh_try(f"{ctx.g.env_pre} kscreen-doctor "
                 f"output.{a}.position.0,0 output.{b}.position.{SCREEN_W},0")
    time.sleep(2)
    info = clean(ctx.g.sh_try(f"{ctx.g.env_pre} qdbus-qt6 org.kde.KWin /KWin "
                              "org.kde.KWin.supportInformation"))
    xs = sorted(int(m[0]) for m in re.findall(
        r"Geometry:\s*(\d+),(\d+),\d+x\d+", info))
    return xs[:2] == [0, SCREEN_W], f"outputs={a},{b} screen x-origins={xs}"


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    stack = getattr(ctx, "stack", "wayland")
    result: dict = {
        "scenario": "b22_screen_move", "card": "VS-76", "stack": stack,
        "phrases": [], "steps": steps, "notes": notes, "screenshots": [],
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str,
             ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b22/{name}: expected {expect}, got {observed}")
            return False
        return True

    def inject_checked(tag: str, phrases: list[str]):
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b22/inject-{tag}: {e}")
            return None, finish(1)

    # -- preflight: how many display devices did the VM get? ------------------
    # sysfs, not a compositor query: the mode selector must be the BOOT-side
    # truth (scripts/vm.sh VM_HEADS boots one virtio-gpu device per head), so
    # a KWin that failed to enable a present output shows up as a real move
    # failure, not a skipped leg. 0x1af4:0x1050 is virtio-gpu; the cloud
    # image ships no lspci (measured 2026-12-14 — first b22 run).
    head_out = ctx.g.sh_try(
        'c=0; for d in /sys/bus/pci/drivers/virtio-pci/0000:*; do '
        '[ "$(cat $d/device)" = "0x1050" ] && c=$((c+1)); done; echo $c')
    try:
        heads = int(head_out.strip().splitlines()[-1])
    except ValueError:
        heads = -1
    result["heads"] = heads
    if not step("head-count-read", "(preflight)",
                "the guest PCI bus answers a virtio-gpu device count",
                f"heads={heads}", heads >= 1):
        return finish(1)
    # The map rows fire kwin global ACTIONS through invokeShortcut; the
    # shortcut may be unbound while the action exists, so this is a presence
    # check on kwin's action table (kglobalshortcutsrc keys), not on bindings.
    nxt_key = ctx.g.sh_try("kreadconfig6 --file kglobalshortcutsrc "
                           "--group kwin --key 'Window to Next Screen'")
    if not step("kwin-screen-actions-registered", "(preflight)",
                "kglobalshortcutsrc [kwin] carries the two screen-move "
                "actions (the map rows' invokeShortcut targets)",
                f"'Window to Next Screen' = {nxt_key.strip()!r}",
                bool(nxt_key.strip()) and not nxt_key.startswith("ERR")):
        return finish(1)
    notes.append(f"virtio-gpu device count from sysfs (VM_HEADS boot "
                 f"mode): {heads}")
    notes.append(f"guest screen mode: {SCREEN_W}px wide outputs "
                 "(golden EDID; second-screen rect starts at x={})".format(
                     SCREEN_W))

    # direct-fire: the shipped rows must act on first contact (b16 leg E).
    set_confirm(ctx, "off", 8)

    # On a two-head boot the layout must be side-by-side BEFORE any phrase:
    # with identical EDIDs KWin's automatic placement stacks both screens at
    # 0,0 and every screen move is a silent no-op (extend_layout).
    if heads >= 2:
        ext_ok, ext_obs = extend_layout(ctx)
        if not step("layout-extended", "(preflight)",
                    f"KWin lays the two outputs side-by-side (screen "
                    f"x-origins 0 and {SCREEN_W}) before any phrase",
                    ext_obs, ext_ok):
            return finish(1)

    # -- fixture ----------------------------------------------------------------
    ctx.fixture.close_all()
    # The Xwayland Video Bridge placeholder takes activation when it wakes,
    # and an invokeShortcut then lands on it instead of the fixture (b20's
    # breaker, 2026-12-13 — here it silently ate every screen move). This
    # scenario never touches an X11 clipboard, so one early kill keeps the
    # bridge down for the whole run. Bracketed pattern: a bare one would
    # match this ssh shell's own command line (self-kill, docs/VM-PLAYBOOK.md).
    ctx.g.sh_try("pkill -f '[x]waylandvideobridge'; true")
    time.sleep(1)
    qbus = ctx.fixture.qdbus()
    kill_fixture_windows(ctx)
    try:
        wid = spawn_window(ctx, qbus)
    except kit.KitError as e:
        ctx.fail(f"b22/fixture: {e}")
        return finish(1)
    placed = park(ctx, wid)
    if not step("fixture-parked", "(fixture)",
                f"the focused fixture window sits at ({PLACE_X},{PLACE_Y}) "
                "before any phrase (kdotool read-back)",
                f"wid={wid} parked={placed}",
                placed == (PLACE_X, PLACE_Y)):
        return finish(1)

    # Direct fire logs `command '...' -> kde ...`; the FIRED prefix only
    # appears on the confirm lane (b16) — this pattern matches both forms.
    fired_rx = (r"(FIRED )?command 'window to (next|previous) screen' -> "
                r"kde kwin/Window to (Next|Previous) Screen")

    if heads >= 2:
        # -- two-screen leg: the phrases must actually move the window -------
        inj, rc = inject_checked("next", [NEXT_PHRASE])
        if inj is None:
            return rc
        step("next-screen-fired", NEXT_PHRASE,
             "the daemon's FIRED line names the kwin screen-move action",
             f"{report(inj, fired_rx)[:1]}", bool(report(inj, fired_rx)))
        ok, last = kit.poll(lambda: (geom(ctx, wid) or (0, 0))[0] >= SCREEN_W,
                            8.0, 1.0)
        moved = geom(ctx, wid)
        step("moved-to-second-screen", NEXT_PHRASE,
             f"the window's x reaches the second screen (x >= {SCREEN_W}) "
             "within 8 s of the phrase", f"geometry after = {moved}", ok)
        # pixel evidence per console (QMP screendump per device: main, sec2)
        for h in (0, 1):
            p = Path(ctx.art) / f"{stack}-head{h}-after-next.png"
            try:
                ctx.probes.screenshot(ctx.g, p, head=h)
                d = kit.digest(p)
                got = f"{p.name} {d['bytes']}B sha={d['sha256']}"
                ok_s = d["bytes"] > 2000
            except ctx.probes.ProbeError as e:
                got, ok_s = f"ProbeError: {e}", False
            result["screenshots"].append(str(p))
            step(f"head{h}-dump", NEXT_PHRASE,
                 f"per-console framebuffer dump of device "
                 f"{'main' if h == 0 else 'sec2'} is a real grab (> 2 KB)",
                 got, ok_s)
        inj, rc = inject_checked("prev", [PREV_PHRASE])
        if inj is None:
            return rc
        step("prev-screen-fired", PREV_PHRASE,
             "the daemon's FIRED line names the reverse action",
             f"{report(inj, fired_rx)[:1]}", bool(report(inj, fired_rx)))
        ok, _ = kit.poll(lambda: (geom(ctx, wid) or (0, 0))[0] < SCREEN_W,
                         8.0, 1.0)
        back = geom(ctx, wid)
        step("back-to-first-screen", PREV_PHRASE,
             f"the reverse phrase returns the window to the first screen "
             f"(x < {SCREEN_W}) within 8 s", f"geometry after = {back}", ok)
        notes.append(f"move trail: parked {placed} -> next {moved} -> "
                     f"prev {back}")
    else:
        # -- single-output leg: the route fires, the window must not move ----
        for tag, phrase in (("next", NEXT_PHRASE), ("prev", PREV_PHRASE)):
            inj, rc = inject_checked(tag, [phrase])
            if inj is None:
                return rc
            fired = report(inj, fired_rx)
            step(f"{tag}-screen-fired", phrase,
                 "the daemon's FIRED line names the kwin screen-move action "
                 "(the route works with one output too)",
                 f"{fired[:1]}", bool(fired))
            time.sleep(2.0)
            g_now = geom(ctx, wid)
            step(f"{tag}-single-output-idempotent", phrase,
                 f"the window stays at ({PLACE_X},{PLACE_Y}) — no other "
                 "screen exists to move to (AC#4)",
                 f"geometry after = {g_now}", g_now == (PLACE_X, PLACE_Y))
            errs = report(inj, r"Traceback|ERROR ")
            step(f"{tag}-no-executor-error", phrase,
                 "no daemon error line while the phrase routed through the "
                 "no-op move", f"{errs[:2]}", not errs)
        notes.append("single-output boot: two-screen move leg skipped by "
                     "design (this run IS the AC#4 idempotency leg)")

    if not kill_fixture_windows(ctx):
        ctx.log("note: fixture window teardown did not clear the window list")
    drm_fails = ctx.g.sh_try("journalctl --user -b --no-pager "
                             "_COMM=kwin_wayland 2>/dev/null | "
                             "grep -c 'Failed to open drm node' || true")
    notes.append(f"kwin 'Failed to open drm node' count this boot: "
                 f"{drm_fails.strip()} (context for the head count)")
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario "
                     "b22_screen_move")
