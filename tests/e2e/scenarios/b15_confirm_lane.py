#!/usr/bin/env python3
"""The spoken confirmation lane on a real desktop.

What is being proved: a destructive action does NOT run on the
first utterance. It arms: the panel names the action, the target, both spoken
gestures and the countdown, and only `yes` — or the phrase the panel shows,
`confirm <word>` — runs the stored action. `no`, any other utterance, and
silence end the arm with nothing executed; a surface that dies mid-window
never fires either (fail closed), and neither does a stored element that
died mid-window (a confirmation never fires a substitute). `[exec]
confirm = "off"` removes the arm and the action fires on first contact.

Why the target is real: the armed action is a named click on the fixture
window's OWN close control. Each leg gets a dedicated window — one
`konsole --nofork` per leg (the process IS the window), renamed through
org.kde.konsole.Session.setTitle so the title carries the marker VS68CONF —
and with that window focused the utterance `click close window` routes the
shipped atspi verb row; the lane resolves the name to Konsole's own
`Close Window` menu item, the blocklist claims it (tier ARM, label `Close`),
and only the confirmation fires THAT element. The element names were
measured on both guests with `tests/bench/probe_atspi.py
--dump-nodes` before pinning them here (CLOSE_NAME/CLOSE_ROLE/CLOSE_WORD).
ARM LEGS ARE UNREACHABLE SINCE 2026-12-12: konsole 26.04.3's `popup menu`
containers report [0,0,0,0] extents even while their items are SHOWN on
screen (measured on kwin_wayland with the File menu opened through its own
ShowMenu action — QMenu items report no state flags at all), so the
surface gate prunes every menu subtree, shown or not, on both stacks. The
arm target needs a product decision before the legs can be re-pinned —
this scenario's arm legs fail closed until then.
`tests/e2e/scenarios/b16_close_window.py` owns the kwin/Window Close route;
this scenario never needs the `confirm = true` map-row trigger — every leg
arms through the named click.

Why the oracles are honest: every presence claim about the destructive
outcome is the same fact read two independent ways — the KWin window list
(probes.windows = kdotool, both stacks) and the process table (ps -p <pid>)
— checked before and after every leg. Gone means both say gone. The lane's
transitions come from events.jsonl (`ev:"confirm"`, fields
outcome/kind/label/app/error); the atspi lane's own decision rows
(`ev:"atspi_trace"`, verdict ARMED/FIRED) prove the arm was the blocklist's tier
decision and not a deliver route — an armed click writes NO deliver row.

The panel legs are the visual proof: a 30 s armed window, a baseline
screenshot before the arm and a second one mid-window from a host thread
while the injector is still delivering (`probes.screenshot` = the
hypervisor's framebuffer dump, working on both stacks; `spectacle -b` is
banned on kwin_wayland, AGENTS.md #7). `_png_rows()` decodes the two PNGs
with stdlib zlib and reports the bounding box of the pixels that changed
inside the panel band; a compositor that swallowed the frame is an empty
box. `surface_paints()` adds the leg no screen grab can be: the shipped
surface renders this arm's words to a PNG through its own scene graph.

The dead-surface and dead-element legs are host-side actions inside a 30 s
armed window: the host waits until the arm's overlay helper exists — the
helper starting IS the proof the arm went live — then kills the helper
(leg G) or the fixture window's own process (leg H). The answer that comes
back is EXPIRED with the named reason, and the window (G) proves nothing
fired; in H the window is gone only because the host killed it, and the
lane still refuses to fire a substitute.

Fixture (each call is a readiness gate):
  1. fixture.close_all() once at the start; per leg, kill leftover fixture
     konsoles BY NAME and leftover overlay helpers by the bracket pattern
     'overlay_[q]t.py' (never a bare -f word — the ssh shell's own command
     line carries it and self-kills, docs/VM-PLAYBOOK.md), gate on the
     window list being empty again
  2. python3-pyside6 present in the guest (idempotent `rpm -q` guard — the
     package is not baked into the golden; docs/VM-PLAYBOOK.md §Guest
     component); an arm whose surface cannot come up fails closed
  3. the shipped surface renders the panel on this platform (PNG > 2 KB)
  4. close-control-in-tree: a fixture window's own AT-SPI subtree holds
     exactly one `Close Window` (menu item) and it offers Press — the pin
     that fails loudly if a konsole update renames the control; the dump
     lands in the artifact dir
  5. the map under test is the SYNCED SHIPPED ONE (the `click` verb row);
     the only config writes are [exec] confirm/confirm_timeout_s.

Legs (one injector run each, fresh fixture window per leg; blank phrase
lines are the injector's 2.5 s pauses):
  A panel-visible    30 s window: baseline shot, "click close window" +
                     pauses, a mid-window shot, then "no" -> the band
                     changed, events [ARMED(kind click, label Close),
                     CANCELLED], atspi verdict ARMED, the window still
                     present (list AND pid), the injector named the lane
  B confirm 'yes'    "yes" -> [ARMED, FIRED]; the window is GONE (list AND
                     pid); after-fire shot; the FIRED line and the
                     executor's "(confirmed)" click line
  C shown phrase     "confirm close" (the panel shows confirm Close — the
                     word as the element spells it) -> [ARMED, FIRED]; the
                     window is GONE (list AND pid)
  D cancel 'no'      "no" -> [ARMED, CANCELLED]; present
  E cancel by words  "hello there" -> [ARMED, CLEARED] + the neither-nor
                     log line; the utterance is still routed as dictation;
                     present
  F silence          five pauses (> 8 s) -> [ARMED, EXPIRED — "no answer
                     in time"]; no deliver row for the arming phrase;
                     present
  G dead surface     30 s; the host kills the overlay helper mid-window,
                     "yes" -> [ARMED, EXPIRED — "the confirmation surface
                     died"]; an arm nobody was shown never fires: present
  H dead element     30 s; the host kills the fixture process mid-window,
                     "yes" -> [ARMED, EXPIRED — the shown element "is gone
                     or unreadable"]; never a substitute, no FIRED event
  I confirm = off    no confirm event at all, the injector names the off
                     mode, the atspi verdict on the FIRST utterance is
                     FIRED (a direct click, not "(confirmed)"), and the
                     window is GONE (list AND pid)

Exit 0 = every leg asserted. Any failed step exits 1.
"""

from __future__ import annotations

import json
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

PHRASE = "click close window"  # the shipped atspi verb row + this argument
YES = "yes"
NO = "no"
OTHER = "hello there"  # any other utterance: cancels, then is routed
CONFIRM_PHRASE = "confirm close"  # what a transcript makes of the shown
# phrase `confirm Close`
# The close control, measured on both guests via
# tests/bench/probe_atspi.py --dump-nodes against a dedicated konsole fixture:
# exactly one konsole node named 'Close Window', role menu item, action
# Press, and the word the blocklist tier-arms on is 'Close' — the text as
# the element spells it, which is also the label the panel shows.
CLOSE_NAME = "Close Window"
CLOSE_ROLE = "menu item"
CLOSE_WORD = "Close"
# The marker half of the window title: konsole titles the window
# "VS68CONF — Konsole" after setTitle, so the regex matches only this run's
# dedicated window.
TITLE = "VS68CONF"
GUEST_CONFIG = "/home/tester/linux_voice_access/linux-voice-access.toml"
# Behavioural legs: 8 s — five injector pauses (2.5 s each) overshoot it,
# so the expiry leg needs no sleep of its own.
CONFIRM_S = 8
# The panel legs need the arm to stay live across the host-side action (the
# mid-run screenshot, the helper kill, the window kill).
PANEL_CONFIRM_S = 30
PANEL_SHOT_DELAY_S = 6.0
# The panel's own geometry in ConfirmPanel.qml: 430 px wide and centered on
# the screen, so a real paint must move pixels in this band. At the
# guests' 800 px height the panel spans ~y 325-475; the band clears the
# bottom taskbar and the top strips and holds the whole panel.
PANEL_BAND_TOP = 0.30
PANEL_BAND_BOTTOM = 0.75
PANEL_MIN_WIDTH_FRACTION = 0.20
# The panel is a five-line block plus a countdown bar: no plausible paint is
# shorter than this, and a stray clock tick is far less.
PANEL_MIN_HEIGHT = 40
# The overlay helper child (scripts/overlay_qt.py): matched with the bracket
# trick so the ssh shell running the pattern never matches itself.
OVERLAY_RX = "overlay_[q]t.py"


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
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + size]
        if kind == b"IHDR":
            w, h, depth, color, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk[:13])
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
        line = bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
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
    desktop motion (taskbar, the fixture window's own cursor) cannot fake the
    result and a compositor that swallowed the frame reads as an empty box.
    The band is the panel's own geometry in ConfirmPanel.qml: 430 px wide,
    screen-centered"""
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
        xs = [
            i // bpp for i in range(0, len(ra) - bpp + 1, bpp) if ra[i : i + bpp] != rb[i : i + bpp]
        ]
        if not xs:
            continue
        min_x, max_x = min(min_x, *xs), max(max_x, *xs)
        min_y, max_y = min(min_y, y), max(max_y, y)
    if max_x < 0:
        return f"band y={top}-{bottom}: no-pixels-changed", False
    width, height = max_x - min_x + 1, max_y - min_y + 1
    ok = width >= w * PANEL_MIN_WIDTH_FRACTION and height >= PANEL_MIN_HEIGHT
    return (
        f"band y={top}-{bottom} changed x={min_x}-{max_x} y={min_y}-{max_y} "
        f"({width}x{height}) of screen {w}x{screen_h}",
        ok,
    )


PANEL_PAYLOAD = {
    "title": "Confirm",
    "action": f"Click '{CLOSE_NAME}' ({CLOSE_ROLE})",
    "target": "org.kde.konsole",
    "gesture": f'say YES  or  "confirm {CLOSE_WORD}"',
    "cancel": "say NO to cancel",
    "seconds": 8,
}


# -- guest fixtures -----------------------------------------------------------


def pyside_installed(ctx) -> bool:
    # A fresh revert has no package, and `rpm -q` exits 1 there — sh_try
    # answers "ERR guest cmd failed (1)", which is NOT a miss to treat as a
    # failure: only a NEVRA in the output means installed.
    out = ctx.g.sh_try("rpm -q python3-pyside6")
    if "python3-pyside6-" not in out:
        out = ctx.g.sh_try(
            "sudo dnf -y install python3-pyside6 2>&1 | tail -2; rpm -q python3-pyside6"
        )
    ctx.log(f"guest PySide6: {out.strip().splitlines()[-1]}")
    return "python3-pyside6-" in out


def surface_paints(ctx, shots) -> tuple[bool, str]:
    """What the confirmation panel actually says, read straight off the shipped
    surface: feed the real helper the panel THIS scenario arms (the close
    control's name, the app, both gestures) and ask it to render its own
    window to a PNG.

    The leg-A desktop screenshot proves the panel is composited; this step
    proves the arm's words are legible in it, at the size a screen grab cannot
    show, and it settles the platform question the behaviour legs cannot: the
    surface file this platform picks has to load, or there is no PNG. The
    helper renders its own scene graph (`grab` op), so the picture does not
    depend on any capture tool — useful on kwin_wayland, where that grab is
    the hypervisor's framebuffer dump and no in-session tool can be trusted
    (`grim` has no capture protocol there, and `spectacle -b` crashes that
    compositor, AGENTS.md #7).
    """
    stack = getattr(ctx, "stack", "wayland")
    remote = f"/tmp/b15-panel-{stack}.png"
    reqs = (
        "\n".join(
            [
                json.dumps({"op": "confirm", "panel": PANEL_PAYLOAD}),
                json.dumps({"op": "grab", "path": remote}),
                json.dumps({"op": "quit"}),
            ]
        )
        + "\n"
    )
    ctx.g.sh(f"rm -f {remote}; cat > /tmp/b15-req.txt <<'B15REQ'\n{reqs}B15REQ\n")
    # The pipeline runs inside `bash -c` because env_pre is a list of
    # assignments, and `A=1 (...)` is a syntax error in bash. `grab` answers
    # only after the PNG is on disk, so no wait loop is needed here.
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} bash -c 'cat /tmp/b15-req.txt | timeout 60 "
        "/home/tester/linux_voice_access/.venv/bin/python "
        "/home/tester/linux_voice_access/scripts/overlay_qt.py 2>&1 | tail -8'"
    )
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


def set_confirm(ctx, mode: str, timeout_s: int) -> None:
    """Idempotent [exec] rewrite for the leg. The map is NOT rewritten: the
    default [exec].command_map is the synced shipped grammar/commands.toml,
    so the `click` verb row under test stays the audited production bytes.
    Stale keys an earlier scenario may have left are dropped first."""
    py = (
        "import pathlib\n"
        f"p = pathlib.Path({GUEST_CONFIG!r})\n"
        "t = p.read_text()\n"
        "t = '\\n'.join(ln for ln in t.splitlines()\n"
        "               if not ln.strip().startswith(('confirm', "
        "'command_map')))\n"
        f'block = f"[exec]\\nconfirm = {mode!r}\\n"\n'
        f'block += f"confirm_timeout_s = {timeout_s}\\n"\n'
        "if '[exec]' in t:\n"
        "    t = t.replace('[exec]', block, 1)\n"
        "else:\n"
        "    t += '\\n' + block\n"
        "p.write_text(t)\n"
        "print('CONFIRM-CONFIG ok')\n"
    )
    out = ctx.g.sh("python3 - <<'B15CFG'\n" + py + "B15CFG\n")
    ctx.log(
        f"guest config: {out.strip()} (confirm = {mode!r}, "
        f"confirm_timeout_s = {timeout_s}, map = shipped default)"
    )
    if "CONFIRM-CONFIG ok" not in out:
        raise RuntimeError(f"guest config rewrite failed: {out[:200]}")


# -- the presence oracles -------------------------------------------------------


def fixture_windows(ctx) -> list[dict]:
    """The fixture windows from the KWin window list (kdotool via
    probes.windows — both stacks; wmctrl is X11-only). Each dict carries the
    window's own pid (kdotool getwindowpid), so list-presence and
    process-presence stay independent checks of the same window."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [w for w in wins.values() if re.search(TITLE, w["title"], re.I)]


def proc_alive(ctx, pid: str) -> bool:
    """One honest ps read of the dedicated konsole process."""
    out = ctx.g.sh_try(f"ps -p {int(pid)} -o pid= --no-headers")
    return not out.startswith("ERR") and str(pid) in out


def overlay_pids(ctx) -> set[str]:
    """The live overlay helper children (the panel's process). The bracket
    pattern keeps this from matching the ssh shell that carries the pattern
    itself — the same self-kill lesson as pkill konsole, docs/VM-PLAYBOOK.md."""
    out = ctx.g.sh_try(f"pgrep -f '{OVERLAY_RX}' || true")
    if out.startswith("ERR"):
        return set()
    return {ln for ln in out.split() if ln.isdigit()}


def kill_fixture_windows(ctx) -> bool:
    """Per-leg teardown: kill the fixture konsoles BY NAME (never -f — the
    ssh shell's own command line carries the word, self-kill proven live,
    docs/VM-PLAYBOOK.md) and any leftover overlay helper, then gate on the
    window list and both process tables being empty again."""
    ctx.g.sh_try(f"pkill konsole; pkill -f '{OVERLAY_RX}'; sleep 1.5; pkill -9 konsole; true")
    ok, _ = kit.poll(
        lambda: (
            not fixture_windows(ctx) and not kit.proc_pids(ctx, "konsole") and not overlay_pids(ctx)
        ),
        15.0,
        1.0,
    )
    return ok


def spawn_window(ctx, qbus: str) -> tuple[str, str]:
    """A fresh dedicated window: konsole --nofork (one process = one window),
    renamed through the Session DBus API so the title is unambiguous. Returns
    (konsole_pid, window_pid) — the leg asserts they agree. Raises KitError
    naming the gate that timed out."""
    before = kit.proc_pids(ctx, "konsole")
    ctx.fixture.launch("konsole", "--nofork")
    ok, _ = kit.poll(lambda: kit.proc_pids(ctx, "konsole") - before, 30.0, 2.0)
    if not ok:
        raise kit.KitError("konsole --nofork never started")
    pid = sorted(kit.proc_pids(ctx, "konsole") - before)[-1]
    svc = f"org.kde.konsole-{pid}"

    def titled() -> bool:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qbus} {svc} /Sessions/1 org.kde.konsole.Session.setTitle 1 " + TITLE
        )
        return not out.startswith("ERR")

    # The bus object appears a moment after the process does; setTitle is
    # idempotent, so this poll doubles as the readiness gate.
    ok, _ = kit.poll(titled, 30.0, 2.0)
    if not ok:
        raise kit.KitError(f"{svc} /Sessions/1 never answered setTitle")
    ok, _ = kit.poll(lambda: fixture_windows(ctx), 30.0, 1.0)
    if not ok:
        raise kit.KitError(f"no window titled {TITLE} in the KWin list")
    wins = fixture_windows(ctx)
    ctx.fixture.focus_window(rf"(?i){re.escape(TITLE)}")
    fok, fname = kit.active_wait(ctx, rf"(?i){re.escape(TITLE)}", 8.0)
    if not fok:
        raise kit.KitError(
            f"the {TITLE} window never became the active window (kdotool says {fname!r})"
        )
    return pid, str(wins[0]["pid"])


def close_control_rows(ctx, local_path: Path) -> list[dict]:
    """The fixture window's OWN close control as the accessibility tree says
    it: the konsole nodes named exactly CLOSE_NAME, from a
    tests/bench/probe_atspi.py --dump-nodes run whose JSONL lands in the artifact
    dir. Raises probes.ProbeError when the dump itself fails."""
    text = ctx.probes.atspi_dump(ctx.g, "/tmp/b15-close-control.jsonl", local_path)
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if (
            re.search(r"konsole", str(row.get("app", "")), re.I)
            and row.get("name") == CLOSE_NAME
            and TITLE in str(row.get("frame", ""))
        ):
            rows.append(row)
    return rows


# -- the two injector wrappers --------------------------------------------------


def inject_and_grab(ctx, phrases: list[str], delay_s: float, shots, name: str, pause: float | None = None):
    """Deliver `phrases` in a thread and take a real screenshot from this one
    `delay_s` after the run started — the only way to see a surface that lives
    for seconds. Returns (Inject|None, error|None, shot path). `pause` raises
    the per-phrase settle: the panel-leg cells need the run still armed AT
    delay_s, which the fast global default would finish before the shot."""
    box = {}

    def worker():
        try:
            box["inj"] = kit.inject(ctx, phrases, pause=pause)
        except BaseException as exc:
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


def inject_with_host_action(ctx, phrases: list[str], act):
    """Deliver `phrases` in the injector thread and run the host-side `act()`
    the moment the arm's overlay helper is alive: the helper starting is what
    a successful arm does (show() starts it), so its existence is the proof
    the arm is live — the action lands inside the armed window without
    guessing at a wall-clock offset. Returns (Inject|None, error|None,
    acted)."""
    box = {}

    def worker():
        try:
            box["inj"] = kit.inject(ctx, phrases)
        except BaseException as exc:
            box["err"] = exc

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    acted = False
    try:
        up, _ = kit.poll(lambda: bool(overlay_pids(ctx)), 30.0, 0.5)
        if up and thread.is_alive():
            acted = bool(act())
    finally:
        thread.join()
    return box.get("inj"), (str(box["err"]) if box.get("err") else None), acted


def outcomes(inj) -> list[str]:
    """The lane's transitions for this run, in order (the ARMED row carries
    the arming phrase's tag, the answer another tag, so filter on the event,
    never per-phrase)."""
    return [str(e.get("outcome")) for e in inj.events if e.get("ev") == "confirm"]


def confirm_events(inj) -> list[dict]:
    """The lane's event rows, in order (outcome/kind/label/app/error)."""
    return [e for e in inj.events if e.get("ev") == "confirm"]


def report(inj, pattern: str) -> list[str]:
    """The injector's self-report and gate log lines — printed to stdout, so
    search both streams (the executor's click lines land on stderr)."""
    rx = re.compile(pattern)
    return [
        ln.strip()
        for stream in (inj.stdout, inj.stderr)
        for ln in stream.splitlines()
        if rx.search(ln)
    ]


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    stack = getattr(ctx, "stack", "wayland")
    result = {
        "scenario": "b15_confirm_lane",
        "card": "VS-68",
        "stack": stack,
        "phrases": [],
        "steps": steps,
        "notes": notes,
        "screenshots": [],
        "close_control": {"name": CLOSE_NAME, "role": CLOSE_ROLE, "word": CLOSE_WORD},
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b15/{name}: expected {expect}, got {observed}")
            return False
        return True

    def present(pid: str) -> str:
        """The two-oracle presence string for the fixture window."""
        wins = fixture_windows(ctx)
        return (
            f"kwin-list={len(wins)}x{wins[0]['title'] if wins else '-'} "
            f"proc={'alive' if proc_alive(ctx, pid) else 'gone'}(pid "
            f"{pid})"
        )

    shots = kit.Shots(ctx)
    qbus = ctx.fixture.qdbus()

    def inject_checked(tag: str, phrases: list[str]):
        result["phrases"].append(phrases)
        try:
            return kit.inject(ctx, phrases), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b15/inject-{tag}: {e}")
            return None, finish(1)

    def fresh_window(tag: str):
        """Kill leftovers, spawn the dedicated window, assert the two pids
        agree (the window's own process IS the dedicated one)."""
        if not kill_fixture_windows(ctx):
            ctx.fail(f"b15/{tag}: leftover fixture windows never left the KWin list")
            return None
        try:
            pid, wpid = spawn_window(ctx, qbus)
        except kit.KitError as e:
            ctx.fail(f"b15/{tag}: {e}")
            return None
        if not step(
            f"{tag}-fixture-window",
            "(fixture)",
            "a dedicated uniquely-titled window is present (KWin list "
            "+ pid) and active, and its window pid IS the konsole pid",
            f"{present(pid)} wid-pid={wpid}",
            pid == wpid and proc_alive(ctx, pid),
        ):
            return None
        return pid

    # -- fixture ---------------------------------------------------------------
    ctx.fixture.close_all()
    if not step(
        "pyside6-present",
        "(fixture)",
        "python3-pyside6 installed in the guest (idempotent guard — "
        "an arm whose surface cannot come up fails closed)",
        "see the 'guest PySide6' log line",
        pyside_installed(ctx),
    ):
        return finish(1)
    painted, detail = surface_paints(ctx, shots)
    if not step(
        "panel-renders-on-this-stack",
        "(fixture)",
        "this stack's surface file loads and the panel component "
        "renders this arm's words to a PNG (> 2 KB)",
        detail,
        painted,
    ):
        return finish(1)
    result["screenshots"] = list(shots.paths)

    # The pin this scenario hangs on: the fixture window's OWN close control,
    # measured on both guests before the names were fixed here.
    if not kill_fixture_windows(ctx):
        ctx.fail("b15/fixture: leftover fixture windows never left the KWin list")
        return finish(1)
    try:
        spawn_window(ctx, qbus)
    except kit.KitError as e:
        ctx.fail(f"b15/fixture: {e}")
        return finish(1)
    dump = ctx.art / f"atspi-{stack}-close-control.jsonl"
    try:
        rows = close_control_rows(ctx, dump)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b15/close-control-dump: {e}")
        return finish(1)
    identities = sorted({(str(r.get("name")), str(r.get("role"))) for r in rows})
    presses = [r for r in rows if "Press" in (r.get("actions") or [])]
    if not step(
        "close-control-in-tree",
        "(fixture)",
        f"the fixture window's own AT-SPI subtree holds exactly one "
        f"{CLOSE_NAME!r} ({CLOSE_ROLE}) — pinned by the 2026-12-11 "
        "probe_atspi --dump-nodes measurement on BOTH stacks — and "
        "it offers the Press action",
        f"rows={len(rows)} identities={identities} presses={len(presses)} dump={dump.name}",
        len(identities) == 1 and bool(presses),
    ):
        return finish(1)
    notes.append(
        f"close control (measured 2026-12-11, probe_atspi "
        f"--dump-nodes, both stacks): {CLOSE_NAME!r} ({CLOSE_ROLE}), "
        f"action Press, blocklist word {CLOSE_WORD!r}; dump: "
        f"{dump.name}"
    )

    # -- leg A: the panel is on screen while the arm is live -------------------
    # The picture comes from the hypervisor's framebuffer dump (see
    # probes.screenshot), which works on both stacks: on kwin_wayland `grim`
    # has no capture protocol to bind and `spectacle -b` is banned because it
    # crashes that compositor (AGENTS.md #7).
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    pid = fresh_window("a")
    if pid is None:
        return finish(1)
    phrases_a = [PHRASE, "", "", "", NO]
    result["phrases"].append(phrases_a)
    baseline = shots.take(f"{stack}-panel-baseline")
    inj, err, shot = inject_and_grab(
        ctx, phrases_a, PANEL_SHOT_DELAY_S, shots, f"{stack}-panel-armed"
    )
    if err or inj is None:
        ctx.fail(f"b15/panel-leg: run={err} shot={shot}")
        return finish(1)
    armed = report(inj, r"ARMED 'Close Window' \(menu item\)")
    step(
        "arm-log-names-the-close-control",
        PHRASE,
        "the daemon's own ARMED line names the resolved close control: "
        "ARMED 'Close Window' (menu item)",
        f"{armed[:1]}",
        bool(armed),
    )
    shape, band_ok = changed_band(Path(baseline), Path(shot))
    step(
        "panel-on-screen",
        PHRASE,
        "the pixels that changed inside the panel band form a box "
        ">= 20 % of the screen width and >= 40 px tall (the panel's own "
        "geometry: 430 px, screen-centered)",
        f"baseline={Path(baseline).name} armed={Path(shot).name} {shape}",
        band_ok,
    )
    step(
        "panel-armed-then-cancelled",
        PHRASE,
        "the arm was live across the whole grab (events [ARMED, CANCELLED]: "
        "the 'no' closed it only at the end of the phrase file)",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "CANCELLED"],
    )
    evs = confirm_events(inj)
    fields = [{k: e.get(k) for k in ("outcome", "kind", "label", "app")} for e in evs[:1]]
    step(
        "panel-arm-fields",
        PHRASE,
        "the ARMED row is a click-tier arm on the blocklist word 'Close', "
        "aimed at konsole (kind=click, label=Close, app ~ konsole)",
        f"{fields}",
        bool(fields)
        and evs[0].get("kind") == "click"
        and evs[0].get("label") == CLOSE_WORD
        and "konsole" in str(evs[0].get("app") or "").lower(),
    )
    arow = inj.atspi(inj.g_of(1))
    seen = {k: arow.get(k) for k in ("verdict", "detail")} if arow else None
    step(
        "panel-atspi-verdict-armed",
        PHRASE,
        "the atspi lane's own decision row for the arming phrase: verdict "
        "ARMED, naming the blocklist word on the resolved element",
        f"{seen}",
        bool(arow) and arow.get("verdict") == "ARMED",
    )
    step(
        "panel-nothing-closed",
        PHRASE,
        "the window is still present while armed and after the cancel (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )
    step(
        "panel-self-report",
        PHRASE,
        "the injector names the lane and its window at startup (a silent "
        "lane would be indistinguishable from a broken one)",
        f"{report(inj, 'confirm: on')[:1]}",
        bool(
            report(
                inj,
                r"confirm: on .*armed window "
                f"{PANEL_CONFIRM_S}s",
            )
        ),
    )
    notes.append(
        f"panel evidence: {Path(baseline).name} (no arm) vs "
        f"{Path(shot).name} (armed, {PANEL_SHOT_DELAY_S:.0f} s in); "
        f"changed-pixel shape: {shape}"
    )
    result["screenshots"] = list(shots.paths)

    # -- legs B..H run on the short window --------------------------------------
    set_confirm(ctx, "on", CONFIRM_S)

    # leg B: "yes" fires the stored click — the window really closes
    pid = fresh_window("b")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("yes", [PHRASE, YES])
    if inj is None:
        return rc
    step(
        "yes-armed-fired",
        YES,
        "ARMED then FIRED",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "FIRED"],
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "yes-window-gone",
        YES,
        "the window is GONE from the KWin list AND the dedicated process is "
        "dead within 10 s of the confirmation",
        present(pid),
        gone,
    )
    after = Path(shots.take(f"{stack}-after-fire"))
    step(
        "after-screenshot",
        YES,
        "the after-close screenshot is a real "
        "full-screen grab (> 2 KB, the desktop itself fills it)",
        f"{after.name} {after.stat().st_size if after.is_file() else 0} bytes",
        after.is_file() and after.stat().st_size > 2000,
    )
    fired = report(inj, r"FIRED 'Close Window' \(menu item\)")
    clicked = report(
        inj,
        r"clicked 'Close Window' \(menu item\) via Press "
        r"\[.*\] \(confirmed\)",
    )
    step(
        "fire-log-names-the-close-control",
        YES,
        "the gate's FIRED line and the executor's confirmed click line "
        "repeat the same element identity",
        f"FIRED={fired[:1]} clicked={clicked[:1]}",
        bool(fired) and bool(clicked),
    )
    result["screenshots"] = list(shots.paths)

    # leg C: the shown phrase fires it too — the panel says confirm <word>
    pid = fresh_window("c")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("phrase", [PHRASE, CONFIRM_PHRASE])
    if inj is None:
        return rc
    step(
        "phrase-armed-fired",
        CONFIRM_PHRASE,
        "the phrase the panel shows (confirm Close — the word as the "
        "element spells it), spoken the way a transcript renders it, fires "
        "the stored element: [ARMED, FIRED]",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "FIRED"],
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "phrase-window-gone",
        CONFIRM_PHRASE,
        "the window is GONE from the KWin list AND the dedicated process is dead within 10 s",
        present(pid),
        gone,
    )

    # leg D: "no" cancels — nothing closes
    pid = fresh_window("d")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("no", [PHRASE, NO])
    if inj is None:
        return rc
    step(
        "no-cancels",
        NO,
        "ARMED then CANCELLED, nothing fired",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == ["ARMED", "CANCELLED"],
    )
    step(
        "no-window-still-present",
        NO,
        "the window survives the cancel (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg E: any other utterance cancels and is still routed
    pid = fresh_window("e")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("other", [PHRASE, OTHER])
    if inj is None:
        return rc
    # The lane distinguishes the two ways an arm dies without firing: the
    # speaker said NO (event CANCELLED) or said something else (event
    # CLEARED). Both log the same fixed verb, CANCELLED — with a different
    # reason.
    step(
        "other-words-cancel",
        OTHER,
        "the arm is cleared by other words "
        "(event CLEARED, log line CANCELLED — neither YES nor NO nor the "
        "shown phrase)",
        f"outcomes={outcomes(inj)} cleared-line="
        f"{report(inj, 'CANCELLED — the utterance was neither')[:1]}",
        outcomes(inj) == ["ARMED", "CLEARED"]
        and bool(report(inj, "CANCELLED — the utterance was neither")),
    )
    other_row = inj.deliver(inj.g_of(2)) or {}
    step(
        "other-words-still-routed",
        OTHER,
        "the utterance is delivered as dictation after the cancel (the router still owns it)",
        f"route={other_row.get('route')}",
        other_row.get("route") in ("paste", "dictation", "type", "type_trimmed"),
    )
    step(
        "other-window-still-present",
        OTHER,
        "nothing closed: the window survives the cleared arm (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg F: silence expires the arm — nothing closes, nothing was executed
    pid = fresh_window("f")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("expire", [PHRASE, "", "", "", "", ""])
    if inj is None:
        return rc
    step(
        "expire-armed-then-expired",
        PHRASE,
        "an unanswered arm ends in EXPIRED with the reason 'no answer in "
        "time' (five 2.5 s pauses overshoot the 8 s window)",
        f"outcomes={outcomes(inj)} errors="
        f"{[e.get('error') for e in confirm_events(inj) if e.get('outcome') == 'EXPIRED']}",
        outcomes(inj) == ["ARMED", "EXPIRED"]
        and any(
            str(e.get("error")) == "no answer in time"
            for e in confirm_events(inj)
            if e.get("outcome") == "EXPIRED"
        ),
    )
    step(
        "expire-nothing-executed",
        PHRASE,
        "the arming phrase wrote no deliver row at all (an armed click is "
        "stored, never routed) and its atspi verdict is ARMED, not FIRED",
        f"deliver-routes={inj.routes(inj.g_of(1))} "
        f"atspi={inj.atspi(inj.g_of(1)).get('verdict') if inj.atspi(inj.g_of(1)) else None}",
        inj.deliver(inj.g_of(1)) is None
        and bool(inj.atspi(inj.g_of(1)))
        and inj.atspi(inj.g_of(1)).get("verdict") == "ARMED",
    )
    step(
        "expire-window-still-present",
        PHRASE,
        "the window survived the whole armed window (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg G: the surface dies mid-window — answering it must fail closed
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    pid = fresh_window("g")
    if pid is None:
        return finish(1)

    def kill_surface() -> bool:
        """Host side: the helper exists (the arm is live) — take the panel
        away, then make sure it really is gone."""
        ctx.g.sh_try(f"pkill -f '{OVERLAY_RX}'; true")
        ok, _ = kit.poll(lambda: not overlay_pids(ctx), 10.0, 0.5)
        return ok

    inj, err, acted = inject_with_host_action(ctx, [PHRASE, "", "", "", YES], kill_surface)
    if err or inj is None:
        ctx.fail(f"b15/dead-surface-leg: run={err}")
        return finish(1)
    step(
        "dead-surface-killed-mid-window",
        YES,
        "the overlay helper was seen alive (a live arm always starts it) "
        "and the host killed it before the answer landed",
        f"host_action_ran={acted}",
        acted,
    )
    expired = [str(e.get("error")) for e in confirm_events(inj) if e.get("outcome") == "EXPIRED"]
    step(
        "dead-surface-fails-closed",
        YES,
        "answering an arm nobody can see ends in EXPIRED — the "
        "confirmation surface died — never in FIRED",
        f"outcomes={outcomes(inj)} errors={expired}",
        outcomes(inj) == ["ARMED", "EXPIRED"]
        and any("surface died" in w for w in expired)
        and not report(inj, "FIRED"),
    )
    step(
        "dead-surface-window-still-present",
        YES,
        "an arm that could not be seen never closed the window (KWin list AND process)",
        present(pid),
        bool(fixture_windows(ctx)) and proc_alive(ctx, pid),
    )

    # leg H: the stored element dies mid-window — a confirmation never fires
    # a substitute
    pid = fresh_window("h")
    if pid is None:
        return finish(1)

    def kill_window() -> bool:
        """Host side: kill the fixture konsole itself (the host's kill, not
        the lane's — this leg's window is allowed to be gone and says why)."""
        ctx.g.sh_try(f"kill {int(pid)} 2>/dev/null; true")
        ok, _ = kit.poll(lambda: not proc_alive(ctx, pid) and not fixture_windows(ctx), 10.0, 0.5)
        return ok

    inj, err, acted = inject_with_host_action(ctx, [PHRASE, "", "", "", YES], kill_window)
    if err or inj is None:
        ctx.fail(f"b15/dead-element-leg: run={err}")
        return finish(1)
    step(
        "dead-element-killed-mid-window",
        YES,
        "the arm was live (overlay helper seen) and the host killed the "
        "fixture window's OWN process before the answer landed",
        f"host_action_ran={acted} after-kill={present(pid)}",
        acted,
    )
    expired = [str(e.get("error")) for e in confirm_events(inj) if e.get("outcome") == "EXPIRED"]
    revalidate_lines = report(inj, "never fires a substitute")
    step(
        "dead-element-never-fires-substitute",
        YES,
        "YES after the stored element died ends in EXPIRED naming it "
        "gone or unreadable — the gate logs that a confirmation never "
        "fires a substitute, and no FIRED event is written",
        f"outcomes={outcomes(inj)} errors={expired} lines={revalidate_lines[:1]}",
        outcomes(inj) == ["ARMED", "EXPIRED"]
        and any("gone or unreadable" in w for w in expired)
        and bool(revalidate_lines),
    )

    # leg I: confirm = off removes the arm — the first utterance clicks
    set_confirm(ctx, "off", CONFIRM_S)
    pid = fresh_window("i")
    if pid is None:
        return finish(1)
    inj, rc = inject_checked("off", [PHRASE])
    if inj is None:
        return rc
    step(
        "off-arms-nothing",
        PHRASE,
        "no confirm event at all with confirm = off",
        f"outcomes={outcomes(inj)}",
        outcomes(inj) == [],
    )
    step(
        "off-says-so-at-startup",
        PHRASE,
        "the injector's self-report names the off mode",
        f"{report(inj, 'confirm: OFF')[:1]}",
        bool(report(inj, "confirm: OFF")),
    )
    arow = inj.atspi(inj.g_of(1))
    seen = {k: arow.get(k) for k in ("verdict", "detail")} if arow else None
    step(
        "off-clicked-directly",
        PHRASE,
        "the atspi lane's own verdict on the FIRST utterance is FIRED — a "
        "direct click, not a confirmed re-fire",
        f"{seen}",
        bool(arow) and arow.get("verdict") == "FIRED",
    )
    gone, _ = kit.poll(lambda: not fixture_windows(ctx) and not proc_alive(ctx, pid), 10.0, 1.0)
    step(
        "off-closes-on-first-contact",
        PHRASE,
        "the window is GONE from the KWin list AND the dedicated process "
        "is dead: absent AND pid gone on the first utterance",
        present(pid),
        gone,
    )

    notes.append(
        "every leg arms through the named click (tier ARM by "
        "blocklist name) — no leg needed the confirm=true map-row "
        "fallback, because the measured close control is present "
        "on both stacks; the mpv/Space fixture is retired"
    )
    notes.append(
        f"fixture seam: konsole --nofork + org.kde.konsole.Session."
        f"setTitle(1, {TITLE!r}) -> title '{TITLE} — Konsole'; "
        f"presence = probes.windows (kdotool) AND ps -p <pid>; "
        f"helper seam = pgrep/pkill -f '{OVERLAY_RX}' (bracket "
        "pattern, VM-PLAYBOOK self-kill lesson)"
    )
    notes.append(f"PySide6: {ctx.g.sh_try('rpm -q python3-pyside6').strip()}")
    notes.append(
        f"confirm_timeout_s: legs A/G/H {PANEL_CONFIRM_S}, legs "
        f"B-F+I {CONFIRM_S}; map = shipped grammar/commands.toml "
        "(the `click` verb row)"
    )
    if not kill_fixture_windows(ctx):
        ctx.log("note: fixture window teardown did not clear the window list")
    result["screenshots"] = list(shots.paths)
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b15_confirm_lane")
