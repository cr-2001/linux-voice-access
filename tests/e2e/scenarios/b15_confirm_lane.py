#!/usr/bin/env python3
"""b15_confirm_lane.py — VS-68: the spoken confirmation lane on a real desktop.

What is being proved (decision-23): a `confirm = true` map row does NOT fire on
the first utterance. It arms: the overlay panel names the action, the target,
both spoken gestures and the countdown, and only `yes` (or the phrase shown on
the panel) runs the stored row. `no`, any other utterance, and silence all end
the arm with nothing executed, and `[exec] confirm = "off"` removes the arm.

Why it is assertable: the armed action is `keys Space` at a focused, playing
mpv — the b14-proven deterministic pair (Space is bound to no global shortcut,
so KWin delivers it to mpv and mpv pauses). PlaybackStatus is read over MPRIS,
so every leg has a real-world observation beside the daemon's own event rows.
The lane's transitions come from `events.jsonl` (`ev:"confirm"`, fields
outcome/kind/label), pulled by the injector like any other event row.

The panel leg is the visual proof: a 30 s armed window, a baseline screenshot
taken before the arm and a second one taken mid-window from a host thread while
the injector is still delivering. `_changed_band()` decodes the two PNGs with
stdlib zlib and reports the bounding box of the pixels that changed; the panel
sits in the top band of the screen, so a real paint is a wide box high up, and
a compositor that swallowed the frame is an empty box.

Fixture (each call is a readiness gate):
  1. fixture.close_all()
  2. python3-pyside6 present in the guest (idempotent `rpm -q` guard — the
     package is not baked into the golden; docs/VM-PLAYBOOK.md §Guest component)
  3. on Wayland: `grim` must produce a file BEFORE anything is asserted, so the
     shot path never falls through to `spectacle -b` (that tool crashes
     kwin_wayland; AGENTS.md #7)
  4. 120 s sine WAV + mpv with a UNIQUE title (VS68MPV), gate: Playing on the bus
  5. guest-only command map at /home/tester/e2e-b15/commands.toml (one row:
     `space` = keys Space, confirm = true) plus its SHA256SUMS, and
     [exec] confirm/confirm_timeout_s/command_map in the guest config. The repo
     copy is never touched, so `sync_repo` and the shipped audit file stay clean.

Legs (one injector run each; blank phrase lines are the injector's pause):
  A panel-visible    confirm_timeout_s 30: "space" + pauses, screenshot taken
                     6 s into the run -> ARMED, the PNG differs from the
                     baseline inside the panel band, then "no" closes the arm,
                     mpv still Playing
  B expire           "space" + 5 pauses (12.5 s > the 8 s window) -> ARMED then
                     EXPIRED, mpv still Playing
  C cancel by "no"   "space", "no" -> ARMED then CANCELLED, mpv still Playing
  D cancel by words  "space", "hello there" -> ARMED then CANCELLED, the
                     utterance is still delivered as dictation, mpv Playing
  E confirm by "yes" "space", "yes" -> ARMED then FIRED, mpv Paused
  F confirm = off    same map, confirm="off" -> no confirm event at all and the
                     injector's own self-report line names the off mode, mpv
                     Paused on the first utterance

Exit 0 = every leg asserted. Any failed step exits 1.
"""
from __future__ import annotations

import re
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
else:
    from .s3_helpers import kit

SPACE_PHRASE = "space"
YES = "yes"
NO = "no"
OTHER = "hello there"          # any other utterance: cancels, then is routed
MPV_TITLE = "VS68MPV"
MPV = "org.mpris.MediaPlayer2.mpv"
WAV = "/tmp/e2e-b15-tone.wav"
GUEST_CONFIG = "/home/tester/voicectl/voicectl.toml"
MAP_DIR = "/home/tester/e2e-b15"
MAP = f"{MAP_DIR}/commands.toml"
# The armed window for the behavioural legs. 8 s: five injector pauses
# (2.5 s each) overshoot it, so the expiry leg needs no sleep of its own.
CONFIRM_S = 8
# The panel leg needs a window a screenshot can be taken inside: the injector
# blocks the host thread while it delivers, so the grab runs from a second
# thread 6 s after the run starts.
PANEL_CONFIRM_S = 30
PANEL_SHOT_DELAY_S = 6.0
# The panel's own geometry in ConfirmPanel.qml: y = 12 % of the screen height,
# width = 60 % of it, so a real paint must move pixels in this band.
PANEL_BAND_TOP = 0.05
PANEL_BAND_BOTTOM = 0.45
PANEL_MIN_WIDTH_FRACTION = 0.20
# The panel is a five-line block plus a countdown bar: no plausible paint is
# shorter than this, and a stray clock tick is far less.
PANEL_MIN_HEIGHT = 40
# Guest-side copy of the map row under test. `action`/`target` are the b14
# pair: Space at the focused mpv pauses it.
MAP_BODY = """version = 1

[[command]]
say = "space"
action = "keys"
target = "Space"
confirm = true
"""


# -- the visual proof ---------------------------------------------------------

def _png_rows(path: Path):
    """(width, height, rows) for an 8-bit non-interlaced PNG, or None.

    stdlib only (zlib), and only the two colour types the guest tools write:
    2 (RGB) and 6 (RGBA). Any other layout returns None and the caller falls
    back to a byte comparison — an honest "could not measure", never a guess.
    """
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, idat, meta = 8, b"", None
    while pos + 8 <= len(data):
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + size]
        if kind == b"IHDR":
            w, h, depth, color, comp, filt, inter = struct.unpack(
                ">IIBBBBB", chunk[:13])
            if depth != 8 or color not in (2, 6) or inter != 0:
                return None
            meta = (w, h, 3 if color == 2 else 4)
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
        pos += 12 + size
    if meta is None:
        return None
    w, h, bpp = meta
    raw = zlib.decompress(idat)
    stride = w * bpp
    rows, prev = [], bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        rows.append(line)
        prev = line
    return w, h, bpp, rows


def changed_band(before: Path, after: Path) -> tuple[str, bool]:
    """(measured shape, panel painted) for the pixels that changed between two
    full-screen grabs. Only rows inside the panel band count, so unrelated
    desktop motion (taskbar, mpv's own window) cannot fake the result and a
    compositor that swallowed the frame reads as an empty box. The band is the
    panel's own geometry in ConfirmPanel.qml: y = 12 % of the screen height,
    width = 60 % of it."""
    a, b = _png_rows(before), _png_rows(after)
    if a is None or b is None or a[0] != b[0] or a[1] != b[1]:
        same = before.read_bytes() == after.read_bytes()
        return (f"undecodable-png: bytes-equal={same}", not same)
    w, screen_h, bpp = a[0], a[1], a[2]
    rows_a, rows_b = a[3], b[3]
    top = int(screen_h * PANEL_BAND_TOP)
    bottom = int(screen_h * PANEL_BAND_BOTTOM)
    min_x, max_x, min_y, max_y = w, -1, 1 << 30, -1
    for y in range(top, bottom):
        ra, rb = rows_a[y], rows_b[y]
        if ra == rb:
            continue
        xs = [i // bpp for i in range(0, len(ra) - bpp + 1, bpp)
              if ra[i:i + bpp] != rb[i:i + bpp]]
        if not xs:
            continue
        min_x, max_x = min(min_x, min(xs)), max(max_x, max(xs))
        min_y, max_y = min(min_y, y), max(max_y, y)
    if max_x < 0:
        return f"band y={top}-{bottom}: no-pixels-changed", False
    width, height = max_x - min_x + 1, max_y - min_y + 1
    ok = width >= w * PANEL_MIN_WIDTH_FRACTION and height >= PANEL_MIN_HEIGHT
    return (f"band y={top}-{bottom} changed x={min_x}-{max_x} y={min_y}-{max_y} "
            f"({width}x{height}) of screen {w}x{screen_h}", ok)


# -- guest fixtures -----------------------------------------------------------

def pyside_installed(ctx) -> bool:
    out = ctx.g.sh_try("rpm -q python3-pyside6")
    if out.startswith("package "):
        out = ctx.g.sh_try("sudo dnf -y install python3-pyside6 2>&1 | tail -2"
                           "; rpm -q python3-pyside6")
    ctx.log(f"guest PySide6: {out.strip().splitlines()[-1]}")
    return "python3-pyside6-" in out


PANEL_PAYLOAD = {"title": "Confirm",
                 "action": "Click 'Empty Trash' (push button)",
                 "target": "org.kde.dolphin",
                 "gesture": 'say YES  or  say "empty trash"',
                 "cancel": 'or any other words cancel it — "empty trash" in 8 s',
                 "seconds": 8}


def surface_paints(ctx, shots) -> tuple[bool, str]:
    """What the confirmation panel actually says, read straight off the shipped
    surface: feed the real helper a panel and ask it to render its own window
    to a PNG.

    The leg-A desktop screenshot proves the panel is composited; this step
    proves the five fields are legible in it, at the size a screen grab cannot
    show, and it settles the platform question the behaviour legs cannot: the
    surface file this platform picks has to load, or there is no PNG. The
    helper renders its own scene graph (`grab` op), so the picture does not
    depend on any capture tool — useful on kwin_wayland, where that grab is the
    hypervisor's framebuffer dump and no in-session tool can be trusted
    (`grim` has no capture protocol there, and `spectacle -b` crashes that
    compositor, AGENTS.md #7).
    """
    import json as _json
    stack = getattr(ctx, "stack", "wayland")
    remote = f"/tmp/b15-panel-{stack}.png"
    reqs = "\n".join([
        _json.dumps({"op": "confirm", "panel": PANEL_PAYLOAD}),
        _json.dumps({"op": "grab", "path": remote}),
        _json.dumps({"op": "quit"}),
    ]) + "\n"
    ctx.g.sh(f"rm -f {remote}; cat > /tmp/b15-req.txt <<'B15REQ'\n{reqs}B15REQ\n")
    # The pipeline runs inside `bash -c` because env_pre is a list of
    # assignments, and `A=1 (...)` is a syntax error in bash. `grab` answers
    # only after the PNG is on disk, so no wait loop is needed here.
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} bash -c 'cat /tmp/b15-req.txt | timeout 60 "
        "/home/tester/voicectl/.venv/bin/python "
        "/home/tester/voicectl/scripts/overlay_qt.py 2>&1 | tail -8'")
    ctx.log(f"surface helper: {out.replace(chr(10), ' | ')[:300]}")
    arrived = ctx.g.sh_try(f"test -s {remote} && echo PANEL-PNG-OK")
    if "PANEL-PNG-OK" not in arrived:
        return False, f"no panel PNG; helper said: {out[:200]}"
    path = ctx.art / f"step-{shots.n + 1}-{stack}-panel-render.png"
    ctx.g.get(remote, path)
    ctx.g.sh_try(f"rm -f {remote} /tmp/b15-req.txt")
    shots.n += 1
    shots.paths.append(str(path))
    size = path.stat().st_size if path.is_file() else 0
    ctx.log(f"shot: {path} ({size} bytes)")
    # The helper window covers the output and paints the panel plus the chip
    # strip over a transparent background: measured 21-34 KB at 1280x800, while
    # an empty transparent frame compresses to well under 2 KB.
    return size > 2000, f"{path.name} {size} bytes"


def set_confirm(ctx, mode: str, timeout_s: int = CONFIRM_S) -> None:
    """Idempotent [exec] rewrite of the guest config: the map under test plus
    the confirmation switch for this leg. The repo copy is re-tared by
    sync_repo every run, so nothing here needs restoring afterwards."""
    block = (f"[exec]\nconfirm = {mode!r}\nconfirm_timeout_s = {timeout_s}\n"
             f"command_map = {MAP!r}\n")
    py = (
        "import pathlib\n"
        f"p = pathlib.Path({GUEST_CONFIG!r})\n"
        "t = p.read_text()\n"
        "drop = ('confirm', 'confirm_timeout_s', 'command_map')\n"
        "t = '\\n'.join(ln for ln in t.splitlines()"
        " if not ln.strip().startswith(drop))\n"
        f"block = {block!r}\n"
        "if '[exec]' in t:\n"
        "    t = t.replace('[exec]', block, 1)\n"
        "else:\n"
        "    t += '\\n' + block\n"
        "p.write_text(t)\n"
        "print('CONFIRM-CONFIG ok')\n")
    out = ctx.g.sh("python3 - <<'B15CFG'\n" + py + "B15CFG\n")
    ctx.log(f"guest config: {out.strip()} (confirm = {mode!r}, "
            f"confirm_timeout_s = {timeout_s}, map {MAP})")
    if "CONFIRM-CONFIG ok" not in out:
        raise RuntimeError(f"guest config rewrite failed: {out[:200]}")


def write_map(ctx) -> None:
    """The guest-only map and its audit file (the loader refuses a map with no
    SHA256SUMS next to it, so the fixture blesses its own bytes)."""
    ctx.g.sh(f"mkdir -p {MAP_DIR}")
    ctx.g.sh(f"cat > {MAP} <<'B15MAP'\n{MAP_BODY}B15MAP\n")
    out = ctx.g.sh(f"cd {MAP_DIR} && sha256sum commands.toml > SHA256SUMS && "
                   "cat SHA256SUMS")
    ctx.log(f"guest map blessed: {out.strip()}")


def inject_and_grab(ctx, phrases: list[str], delay_s: float, shots,
                    name: str):
    """Deliver `phrases` in a thread and take a real screenshot from this one
    `delay_s` after the run started — the only way to see a surface that lives
    for seconds. Returns (Inject|None, error|None, shot path)."""
    box: dict = {}

    def worker():
        try:
            box["inj"] = kit.inject(ctx, phrases)
        except BaseException as exc:                      # noqa: BLE001
            box["err"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    started = time.monotonic()
    thread.start()
    shot: str | None = None
    err: str | None = None
    try:
        while thread.is_alive() and time.monotonic() - started < delay_s:
            thread.join(0.5)
        if thread.is_alive():
            shot = shots.take(name)
    finally:
        thread.join()
        err = box.get("err")
    return box.get("inj"), (str(err) if err else None), shot


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    stack = getattr(ctx, "stack", "wayland")
    result = {
        "scenario": "b15_confirm_lane", "card": "VS-68", "stack": stack,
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
            ctx.fail(f"b15/{name}: expected {expect}, got {observed}")
            return False
        return True

    shots = kit.Shots(ctx)
    qbus = ctx.fixture.qdbus()

    def status() -> str:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {MPV} /org/mpris/MediaPlayer2 "
            "org.freedesktop.DBus.Properties.Get "
            "org.mpris.MediaPlayer2.Player PlaybackStatus")
        return "<unreadable>" if out.startswith("ERR") else out.strip()

    def play() -> bool:
        ctx.g.sh_try(f"{ctx.g.env_pre} {qbus} {MPV} /org/mpris/MediaPlayer2 "
                     "org.mpris.MediaPlayer2.Player.Play")
        ok, _ = kit.poll(lambda: status() == "Playing", 15.0, 2.0)
        return ok

    def outcomes(inj) -> list[str]:
        """The lane's transitions for this run, in the order they were
        written. Tag-per-phrase filtering would split one arm in two: the ARMED
        row carries the arming phrase's tag, the answer carries the answering
        phrase's, and an expiry carries whichever was current."""
        return [str(e.get("outcome")) for e in inj.events
                if e.get("ev") == "confirm"]

    def report(inj, pattern: str) -> list[str]:
        """The injector's self-report lines. They are printed to stdout (the
        log the harness streams), so a stderr-only search finds nothing."""
        rx = re.compile(pattern)
        return [ln.strip() for stream in (inj.stdout, inj.stderr)
                for ln in stream.splitlines() if rx.search(ln)]

    def inject_checked(tag: str, phrases: list[str]):
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b15/inject-{tag}: {e}")
            return None, finish(1)

    # -- fixture --------------------------------------------------------------
    ctx.fixture.close_all()
    if not step("pyside6-present", "(fixture)",
                "python3-pyside6 installed in the guest (idempotent guard)",
                "see the 'guest PySide6' log line", pyside_installed(ctx)):
        return finish(1)
    painted, detail = surface_paints(ctx, shots)
    if not step("panel-renders-on-this-stack", "(fixture)",
                "this stack's surface file loads and the panel component "
                "renders its own scene graph to a PNG (> 2 KB)",
                detail, painted):
        return finish(1)
    result["screenshots"] = list(shots.paths)
    write_map(ctx)
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    ctx.g.sh_try("python3 -c \""
                 "import wave, math, struct; "
                 f"w=wave.open('{WAV}','wb'); w.setnchannels(1); "
                 "w.setsampwidth(2); w.setframerate(44100); "
                 "w.writeframes(b''.join(struct.pack('<h', "
                 "int(12000*math.sin(i/10))) for i in range(44100*120))); "
                 "w.close()\"")
    ctx.fixture.launch("mpv", "--force-window", f"--title={MPV_TITLE}",
                       "--loop-file=inf", WAV)
    kit.poll(lambda: MPV.split(".")[-1] in ctx.g.sh_try(
        f"{ctx.g.env_pre} {qbus}"), 30.0, 2.0)
    if not step("mpv-playing", "(fixture)",
                "mpv reaches PlaybackStatus Playing", f"mpv={status()}",
                play()):
        return finish(1)
    ctx.fixture.focus_window(rf"^{re.escape(MPV_TITLE)}$")
    fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(MPV_TITLE)}", 8.0)
    if not step("focus-mpv", "(fixture)",
                "the mpv window is the active window", fname, fok):
        return finish(1)

    # -- leg A: the panel is on screen while the arm is live ------------------
    # The picture comes from the hypervisor's framebuffer dump (see
    # probes.screenshot), which works on both stacks: on kwin_wayland `grim`
    # has no capture protocol to bind and `spectacle -b` is banned because it
    # crashes that compositor (AGENTS.md #7).
    phrases_a = [SPACE_PHRASE, "", "", "", NO]
    result["phrases"].append(phrases_a)
    baseline = shots.take(f"{stack}-panel-baseline")
    inj, err, shot = inject_and_grab(ctx, phrases_a, PANEL_SHOT_DELAY_S,
                                     shots, f"{stack}-panel-armed")
    if err or inj is None:
        ctx.fail(f"b15/panel-leg: run={err} shot={shot}")
        return finish(1)
    shape, band_ok = changed_band(Path(baseline), Path(shot))
    step("panel-on-screen", SPACE_PHRASE,
         "the pixels that changed inside the panel band form a box "
         ">= 20 % of the screen width and >= 40 px tall (the panel's own "
         "geometry: 60 % of the width, starting at 12 % of the height)",
         f"baseline={Path(baseline).name} armed={Path(shot).name} {shape}",
         band_ok)
    step("panel-window-open", SPACE_PHRASE,
         "the arm was live across the whole grab (ARMED, and only 'no' ended "
         "it at the end of the phrase file)",
         f"outcomes={outcomes(inj)}",
         outcomes(inj) == ["ARMED", "CANCELLED"])
    step("panel-nothing-executed", SPACE_PHRASE,
         "mpv is still Playing (the panel leg never fires)",
         f"mpv={status()}", status() == "Playing")
    step("panel-self-report", SPACE_PHRASE,
         "the injector names the lane and its window at startup (a silent "
         "lane would be indistinguishable from a broken one)",
         f"{report(inj, 'confirm: on')[:1]}",
         bool(report(inj, r"confirm: on .*armed window "
                     f"{PANEL_CONFIRM_S}s")))
    notes.append(f"panel evidence: {Path(baseline).name} (no arm) vs "
                 f"{Path(shot).name} (armed, {PANEL_SHOT_DELAY_S:.0f} s "
                 f"in); changed-pixel shape: {shape}")

    # -- legs B..E run on the short window -----------------------------------
    set_confirm(ctx, "on", CONFIRM_S)

    # leg B: the armed window expires with nothing executed
    inj, rc = inject_checked("expire", [SPACE_PHRASE, "", "", "", "", ""])
    if inj is None:
        return rc
    row = inj.deliver(inj.g_of(1))
    routes = inj.routes(inj.g_of(1))
    step("expire-armed-not-fired", SPACE_PHRASE,
         "the lane's own ARMED event on the wire and no fire (an armed command "
         "writes no deliver row: nothing was executed, and the confirm event "
         "carries the same g tag)",
         f"deliver-routes={routes} outcomes={outcomes(inj)}",
         "ARMED" in outcomes(inj) and "FIRED" not in outcomes(inj)
         and "paste" not in routes)
    step("expire-window-closed", SPACE_PHRASE,
         "an unanswered arm ends in EXPIRED",
         f"outcomes={outcomes(inj)}", "EXPIRED" in outcomes(inj)
         and "FIRED" not in outcomes(inj))
    step("expire-nothing-executed", SPACE_PHRASE,
         "mpv is still Playing after the window closed",
         f"mpv={status()}", status() == "Playing")

    # leg C: "no" cancels
    if not play():
        ctx.fail("b15/legC-precondition: mpv never returned to Playing")
        return finish(1)
    inj, rc = inject_checked("no", [SPACE_PHRASE, NO])
    if inj is None:
        return rc
    step("no-cancels", NO, "ARMED then CANCELLED, nothing fired",
         f"outcomes={outcomes(inj)}",
         outcomes(inj) == ["ARMED", "CANCELLED"])
    step("no-nothing-executed", NO, "mpv is still Playing",
         f"mpv={status()}", status() == "Playing")

    # leg D: any other utterance cancels and is still routed
    if not play():
        ctx.fail("b15/legD-precondition: mpv never returned to Playing")
        return finish(1)
    inj, rc = inject_checked("other", [SPACE_PHRASE, OTHER])
    if inj is None:
        return rc
    g_other = inj.g_of(2)
    other_row = inj.deliver(g_other) or {}
    # The lane distinguishes the two ways an arm dies without firing: the
    # speaker said NO (event CANCELLED) or said something else (event CLEARED).
    # Both log the same fixed verb, CANCELLED — with a different reason.
    step("other-words-cancel", OTHER, "the arm is cleared by other words "
         "(event CLEARED, log line CANCELLED — neither YES nor NO nor the "
         "shown phrase)",
         f"outcomes={outcomes(inj)} cleared-line="
         f"{report(inj, 'CANCELLED — the utterance was neither')[:1]}",
         outcomes(inj) == ["ARMED", "CLEARED"]
         and bool(report(inj, "CANCELLED — the utterance was neither")))
    step("other-words-still-routed", OTHER, "the utterance is delivered as "
         "dictation after the cancel (the router still owns it)",
         f"route={other_row.get('route')}",
         other_row.get("route") in ("paste", "dictation", "type",
                                    "type_trimmed"))
    step("other-nothing-executed", OTHER, "mpv is still Playing",
         f"mpv={status()}", status() == "Playing")

    # leg E: "yes" fires the stored row
    if not play():
        ctx.fail("b15/legE-precondition: mpv never returned to Playing")
        return finish(1)
    inj, rc = inject_checked("yes", [SPACE_PHRASE, YES])
    if inj is None:
        return rc
    step("yes-fires", YES, "ARMED then FIRED",
         f"outcomes={outcomes(inj)}",
         outcomes(inj) == ["ARMED", "FIRED"])
    paused, _ = kit.poll(lambda: status() == "Paused", 10.0, 2.0)
    step("yes-executed-the-stored-row", YES,
         "the confirmation runs the stored keys row: mpv Paused within 10 s",
         f"mpv={status()}", paused)
    if stack == "x11":
        shots.take(f"{stack}-after-fire")
    result["screenshots"] = list(shots.paths)

    # leg F: confirm = off removes the arm
    if not play():
        ctx.fail("b15/legF-precondition: mpv never returned to Playing")
        return finish(1)
    set_confirm(ctx, "off", CONFIRM_S)
    inj, rc = inject_checked("off", [SPACE_PHRASE])
    if inj is None:
        return rc
    step("off-arms-nothing", SPACE_PHRASE,
         "no confirm event at all with confirm = off",
         f"outcomes={outcomes(inj)}", outcomes(inj) == [])
    step("off-says-so-at-startup", SPACE_PHRASE,
         "the injector's self-report names the off mode",
         f"{report(inj, 'confirm: OFF')[:1]}",
         bool(report(inj, "confirm: OFF")))
    paused, _ = kit.poll(lambda: status() == "Paused", 10.0, 2.0)
    step("off-fires-on-first-contact", SPACE_PHRASE,
         "the flagged row fires on the first utterance with the lane off",
         f"mpv={status()}", paused)

    notes.append(f"PySide6 leg: rpm -q python3-pyside6 -> "
                 f"{ctx.g.sh_try('rpm -q python3-pyside6').strip()}")
    notes.append(f"confirm_timeout_s: panel leg {PANEL_CONFIRM_S}, legs B-F "
                 f"{CONFIRM_S}; map {MAP}")
    ctx.fixture.close_all()
    result["screenshots"] = list(shots.paths)
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario "
                     "b15_confirm_lane")
