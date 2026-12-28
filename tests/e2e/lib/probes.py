"""OS-state observation for the e2e harness.

Every probe reads the LIVE guest over SSH (lib/guest.py) and returns
str/dict; a guest command that fails or a value that never forms raises
ProbeError. Pure helpers (diff_nodes) do no IO.

Design rules the scenario agents may rely on:
- commands run with g.env_pre so KWin/qdbus/wl-* see the session;
- qdbus member names are discovered by introspection at call time where a
  KWin version could differ (virtual-desktops), same rule as lib/fixture.py;
- nothing here changes guest state — if a function sets something it is
  named "set_" and documented as such (probes.set_desktop is the one).
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .guest import REPO


class ProbeError(RuntimeError):
    """A probe could not observe the state (command failed / gate timed out)."""


def _run(g, cmd: str, timeout: int = 60) -> str:
    """One env-prefixed guest command; guest failure -> ProbeError."""
    try:
        return g.sh(f"{g.env_pre} {cmd}", timeout=timeout).strip()
    except RuntimeError as e:
        raise ProbeError(f"probe failed: {cmd[:120]} — {e}") from e


def _find_kde_tool(g) -> str:
    for tool in ("qdbus-qt6", "qdbus6", "qdbus"):
        if "ERR" not in g.sh_try(f"command -v {tool}"):
            return tool
    raise ProbeError("no qdbus binary on the guest (dnf install qdbus-qt6)")


# -- virtual desktops ----------------------------------------------------------


def desktop(g) -> str:
    """Current virtual desktop, 1-based. `org.kde.KWin /KWin
    currentDesktop` — the same call the kdotool view flips track. The
    desktop COUNT lives on /VirtualDesktopManager (fixture._desktop_count);
    no /VirtualDesktops object exists on KWin 6.5."""
    tool = _find_kde_tool(g)
    return _run(g, f"{tool} org.kde.KWin /KWin org.kde.KWin.currentDesktop")


def set_desktop(g, n: int) -> str:
    """Switch to desktop n (NOT a pure observation — documented exception).
    kdotool `set_desktop` (same verb works on the X11 stack; xdotool
    fallback for parity with the key executors). Switching via D-Bus is
    not available: /VirtualDesktopManager exposes `current` as a
    readwrite id PROPERTY, not a numbered setter method. Gate:
    desktop(g) == n within 8 s."""
    for tool in ("kdotool", "xdotool"):
        out = g.sh_try(f"{g.env_pre} {tool} set_desktop {n}")
        if out.startswith("ERR"):
            continue
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                if str(desktop(g)).strip() == str(n):
                    return str(n)
            except ProbeError:
                pass
            time.sleep(0.5)
        raise ProbeError(f"set_desktop({n}) via {tool}: current never became {n} within 8 s")
    raise ProbeError("no tool could set the current desktop (kdotool/xdotool both refused)")


# -- windows ------------------------------------------------------------------


def active_window(g) -> str:
    """Name of the focused window (kdotool getactivewindow getwindowname)."""
    return _run(g, "kdotool getactivewindow getwindowname")


def windows(g) -> dict:
    """{window_id: {desktop, pid, title}} for every managed window.

    Backend is kdotool (KWin over D-Bus): search/getwindowname/
    getwindowpid/get_desktop_for_window all answer there (ids are KWin
    UUID strings), and the same verbs work on kwin_x11. wmctrl is
    X11-only and cannot see native Wayland clients ('Cannot open
    display'). KWin's desktop numbers are 1-based; wmctrl's are 0-based —
    consumers calibrate against probes.desktop() either way. Falls back
    to `wmctrl -lp` only if kdotool yields nothing (X11 oddities)."""
    # Wrapped in sh -c: _run prefixes `VAR=val ...` assignments, and a bare
    # assignment sequence cannot prefix a `for` loop in bash (syntax error).
    loop = (
        'sh -c \'for w in $(kdotool search --name ".*" 2>/dev/null); '
        'do printf "%s\\t%s\\t%s\\t%s\\n" "$w" '
        '"$(kdotool get_desktop_for_window "$w" 2>/dev/null)" '
        '"$(kdotool getwindowpid "$w" 2>/dev/null)" '
        '"$(kdotool getwindowname "$w" 2>/dev/null)"; done\''
    )
    result: dict[str, dict] = {}

    def parse(out: str) -> None:
        for ln in out.splitlines():
            parts = ln.split("\t", 3)
            if len(parts) < 4:
                continue
            wid, desktop_s, pid, title = parts
            if wid.strip():
                result[wid.strip()] = {
                    "desktop": desktop_s.strip(),
                    "pid": pid.strip(),
                    "title": title,
                }

    if not g.sh_try("command -v kdotool").startswith("ERR"):
        # An EMPTY kdotool list means KWin's D-Bus name is not up yet —
        # seconds after a snapshot revert this is normal. Poll to
        # non-empty instead of falling back on a guest that HAS kdotool.
        deadline = time.monotonic() + 20.0
        while True:
            parse(g.sh_try(f"{g.env_pre} {loop}"))
            if result:
                return result
            if time.monotonic() >= deadline:
                break
            time.sleep(1.0)
        raise ProbeError(
            "kdotool is installed but the KWin window list stayed empty for 20 s — is kwin running?"
        )
    out = _run(g, "wmctrl -lp")  # X11 stack without kdotool
    for ln in out.splitlines():
        parts = ln.split(None, 4)
        if len(parts) < 5:
            continue
        wid, desktop_s, pid, _host, title = parts
        result[wid] = {"desktop": desktop_s, "pid": pid, "title": title}
    return result


def effects(g) -> str:
    """KWin's active effect list (/Effects activeEffects, qdbus lists one
    entry per line; joined with spaces so `'overview' in effects(g)` works
    for the overview probe)."""
    # NOTE the lowercase `kwin` in the interface name
    # (org.kde.KWin.Effects does not exist).
    tool = _find_kde_tool(g)
    # Read via the standard Properties interface: during a scenario the
    # direct `iface.member` form answers "Cannot find
    # 'org.kde.kwin.Effects' in object /Effects" although the very same
    # dump lists that interface, while Properties.Get keeps answering —
    # that path is the contract's observation route (iface+member as
    # separate arguments; the space form `qdbus svc path iface member`
    # is dead syntax).
    cmd = (
        f"{g.env_pre} {tool} org.kde.KWin /Effects "
        "org.freedesktop.DBus.Properties.Get "
        "org.kde.kwin.Effects activeEffects"
    )
    last = g.sh_try(cmd)
    if last.startswith("ERR"):
        dump = g.sh_try(f"{g.env_pre} {tool} org.kde.KWin /Effects")
        raise ProbeError(f"activeEffects unreadable: {last[:200]}; /Effects dump: {dump[:400]}")
    # QStringList arrives as quoted tokens (or bare lines) — normalize.
    return " ".join(t.strip().strip('"') for t in last.split())


def clipboard(g) -> str:
    """Clipboard text: wl-paste -n (Wayland), xclip fallback (X11 stack)."""
    try:
        return _run(g, "wl-paste -n")
    except ProbeError:
        return _run(g, "xclip -o -selection clipboard")


def volume_sink(g) -> str:
    """Default sink volume line from wpctl ('Volume: 0.42' ...)."""
    return _run(g, "wpctl get-volume @DEFAULT_AUDIO_SINK@")


def locked(g) -> str:
    """'yes'/'no' — loginctl LockedHint of the seat0 session.

    A fresh boot briefly has TWO seat0 sessions (the sddm greeter next to
    the autologin one); show-session over both answers twice and the probe
    chokes, so pin the query to the first seat0 session id."""
    cmd = (
        "sid=$(loginctl list-sessions --no-legend | "
        "awk '$4==\"seat0\"{print $1}' | head -1); "
        "loginctl show-session $sid -p LockedHint --value"
    )
    out = _run(g, cmd)
    if out not in ("yes", "no"):
        raise ProbeError(f"unexpected LockedHint value: {out[:80]!r}")
    return out


def mpris_status(g) -> str:
    """PlaybackStatus of the mpv MPRIS player ('Playing'/'Paused'/'Stopped').
    qdbus needs its qt6 name on the guest (bare `qdbus` is absent), and
    Properties.Get answers `variant string "Playing"` — the quoted value
    is what scenarios compare against."""
    out = _run(
        g,
        f"{_find_kde_tool(g)} org.mpris.MediaPlayer2.mpv "
        "/org/mpris/MediaPlayer2 "
        "org.freedesktop.DBus.Properties.Get "
        "org.mpris.MediaPlayer2.Player PlaybackStatus",
    )
    m = re.search(r'"([^"]+)"', out)
    return m.group(1) if m else out.strip()


# -- a11y / screenshots ---------------------------------------------------------


def atspi_dump(
    g, remote_path: str, local_path: Path | None = None, app_re: str | None = None
) -> str:
    """Run tests/bench/probe_atspi.py --dump-nodes <remote_path> in the guest and
    return the JSONL text ({app,frame,name,role,actions,states,path} lines).
    Runs with SYSTEM python3, NOT the venv: pyatspi is a system-python
    package (probe_atspi.py header). The bench file is scp'd in first so
    the guest copy always matches the host one. With local_path the JSONL
    is also written there (run_scenario pulls node dumps into the artifact
    dir). app_re scopes the walk to AT-SPI apps whose name matches the
    regex: the walker costs ~25 ms per node it touches (one D-Bus round
    trip per property, no batching), so a census that only reads one app
    must not walk the other five — the unscoped default spends most of a
    24 s dump on plasmashell rows nobody parses."""
    g.put(REPO / "tests" / "bench" / "probe_atspi.py", "~/linux_voice_access/tests/bench/")
    app_arg = f" --app {shlex.quote(app_re)}" if app_re else ""
    out = g.sh_try(
        f"{g.env_pre} cd ~/linux_voice_access && python3 tests/bench/probe_atspi.py "
        f"--dump-nodes {shlex.quote(remote_path)}{app_arg}",
        timeout=180,
    )
    if out.startswith("ERR"):
        raise ProbeError(f"atspi_dump failed: {out[:300]}")
    try:
        text = g.sh(f"cat {shlex.quote(remote_path)}", timeout=60)
    except RuntimeError as e:
        raise ProbeError(f"atspi_dump: dump file missing: {e}") from e
    if local_path is not None:
        local_path = Path(local_path)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_text(text, encoding="utf-8")
    return text


def _qmp_shot(g, path: Path, head: int | None = None) -> str | None:
    """The hypervisor's framebuffer dump: `screendump` over the stack's QMP
    socket, converted from PPM to PNG here. Returns the host path, or None if
    this guest has no socket (a bare-metal guest) or qemu could not write it.

    `head` selects a CONSOLE of a multi-device boot (VM_HEADS>1 in
    scripts/vm.sh): screen k is scanned out by device `main` (k=0) or
    `sec<k+1>` (k>0), each a single-head virtio-gpu, so the QMP head index is
    always 0 next to that device. `head=None` takes the bare primary dump
    (HMP form) on every boot mode, including the legacy single `-vga virtio`
    device that carries no id.

    This is the capture path for kwin_wayland. That compositor advertises no
    screen-capture global at all — kwin 6.7.6's registry offers
    `zwlr_layer_shell_v1` but no `org_kde_kwin_screencopy`, so `grim` can
    only answer "compositor doesn't support the screen capture protocol" —
    and `spectacle -b` crashes kwin_wayland (AGENTS.md #7). The dump is
    taken outside the guest, so it needs no session tools and cannot
    destabilise the compositor, and it shows what the framebuffer really
    holds: the layer-shell overlay surfaces included.
    """
    sock = getattr(g, "qmp_sock", None)
    if not sock or not Path(sock).exists():
        return None
    tmp = Path(tempfile.mkdtemp(prefix="linux-voice-access-shot-")) / "dump.ppm"
    if head is None:
        argv = [sys.executable, str(REPO / "vm" / "qmp.py"), str(sock), "hmp", f"screendump {tmp}"]
    else:
        device = "main" if head == 0 else f"sec{head + 1}"
        argv = [sys.executable, str(REPO / "vm" / "qmp.py"), str(sock), "shot", str(tmp), device]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1000:
        shutil.rmtree(tmp.parent, ignore_errors=True)
        return None
    try:
        from PIL import Image

        path.parent.mkdir(parents=True, exist_ok=True)
        Image.open(tmp).convert("RGB").save(path)
    except Exception:
        shutil.rmtree(tmp.parent, ignore_errors=True)
        return None
    shutil.rmtree(tmp.parent, ignore_errors=True)
    return str(path)


def screenshot(g, path: Path, head: int | None = None) -> str:
    """Full-screen PNG back to host `path`.

    `head` (a CONSOLE index, see `_qmp_shot`) restricts the grab to that
    console's framebuffer — a per-screen witness on a VM_HEADS>1 boot. With
    a head given there is no fallback: grim and spectacle see only what the
    compositor composites on its primary screen, so a missing QMP dump is an
    error, not a silent primary capture.

    Order: the hypervisor dump (works on both stacks, needs nothing in the
    guest), then `grim` for a compositor that does advertise a capture
    protocol, then — X11 stack only — `spectacle -b`, the documented X11
    guest tool. It is never attempted on Wayland: on kwin_wayland it
    crashes the compositor (AGENTS.md #7), which would take every later leg
    in the run with it.
    """
    shot = _qmp_shot(g, Path(path), head=head)
    if shot:
        return shot
    if head is not None:
        raise ProbeError(
            f"screenshot(head={head}): the QMP dump failed — "
            "per-console grabs have no in-guest fallback"
        )
    remote = f"/tmp/e2e-shot-{int(time.time())}.png"
    spec = f"{g.env_pre} spectacle -b -n -o {shlex.quote(remote)}"
    r = g.sh_try(f"{g.env_pre} grim {shlex.quote(remote)}; test -s {shlex.quote(remote)}")
    if r.startswith("ERR"):
        if getattr(g, "stack", "wayland") != "x11":
            raise ProbeError(
                f"screenshot: no QMP dump and no capture protocol ({r[:120]}); "
                "spectacle is banned on the Wayland stack"
            )
        # On the X11 stack grim exits 1 (no WAYLAND_DISPLAY) even though it
        # is installed, so presence of a NON-EMPTY file — not the exit code
        # — is the success test: spectacle activates over D-Bus and can
        # return 0 a moment before the PNG lands.
        g.sh_try(spec)
        r2 = g.sh_try(
            f"test -s {shlex.quote(remote)} || "
            f"{{ sleep 3; test -s {shlex.quote(remote)} || "
            f"{{ {spec}; sleep 3; }} }};"
            f" test -s {shlex.quote(remote)}"
        )
        if r2.startswith("ERR"):
            raise ProbeError(f"screenshot: grim and spectacle both failed: {r[:120]} / {r2[:120]}")
    try:
        g.get(remote, Path(path))
    except subprocess.CalledProcessError as e:
        raise ProbeError(f"screenshot: scp back failed: {e}") from e
    g.sh_try(f"rm -f {shlex.quote(remote)}")
    return str(path)


# -- pure diff over node dumps ---------------------------------------------------


def _load_dump(a) -> list[dict]:
    """Dump rows from a JSONL string, a list of dicts, or a file path."""
    if isinstance(a, list):
        return a
    text = (
        Path(a).read_text(encoding="utf-8")
        if isinstance(a, (str, Path)) and Path(str(a)).is_file()
        else str(a)
    )
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


def diff_nodes(a, b) -> dict:
    """Compare two interactive-node dumps (probe_atspi --dump-nodes rows):
    rows keyed by (app, name, role, path); 'changed' lists key rows whose
    states differ, with the two states lists.
    Returns {"added": [...], "removed": [...], "changed": [{row, before,
    after}]}. Rows missing name/role still diff by whatever they carry."""

    def key(row: dict) -> tuple:
        return tuple(str(row.get(f, "")) for f in ("app", "name", "role", "path"))

    rows_a = {key(r): r for r in _load_dump(a)}
    rows_b = {key(r): r for r in _load_dump(b)}
    added = [rows_b[k] for k in rows_b if k not in rows_a]
    removed = [rows_a[k] for k in rows_a if k not in rows_b]
    changed = [
        {
            "row": rows_b[k],
            "before": rows_a[k].get("states", []),
            "after": rows_b[k].get("states", []),
        }
        for k in rows_a
        if k in rows_b
        and sorted(rows_a[k].get("states", [])) != sorted(rows_b[k].get("states", []))
    ]
    return {"added": added, "removed": removed, "changed": changed}


def rect_diff(a, b, tol: int = 2) -> dict:
    """Compare two node_rects row sets (same launch twice): rows keyed by
    (app, name, role, path) with an occurrence counter appended, because
    unnamed same-path siblings (list item x N) would otherwise collide.
    Returns {"only_a": n, "only_b": n, "matched": n, "exact": n,
    "within_tol": n, "outside": [ {key, rect_a, rect_b, dx, dy, dw, dh} ]}.
    Two None rects match; a None vs a rect counts as outside with
    rect None passed through."""

    def index(rows):
        seen: dict[tuple, int] = {}
        out: dict[tuple, dict] = {}
        for r in _load_dump(rows):
            k = tuple(str(r.get(f, "")) for f in ("app", "name", "role", "path"))
            seen[k] = seen.get(k, 0) + 1
            out[(k[0], k[1], k[2], k[3], seen[k])] = r
        return out

    ia, ib = index(a), index(b)
    keys = set(ia) & set(ib)
    only_a, only_b = len(set(ia) - keys), len(set(ib) - keys)
    exact = within = 0
    outside = []
    for k in keys:
        ra, rb = ia[k].get("rect"), ib[k].get("rect")
        if ra == rb:
            exact += 1
            continue
        if ra is None or rb is None or len(ra) != 4 or len(rb) != 4:
            outside.append(
                {
                    "key": list(k),
                    "rect_a": ra,
                    "rect_b": rb,
                    "dx": None,
                    "dy": None,
                    "dw": None,
                    "dh": None,
                }
            )
            continue
        # The guard above leaves only 4-field rects here, so the two
        # sequences are the same length by construction.
        d = [abs(x - y) for x, y in zip(ra, rb, strict=True)]
        if all(x <= tol for x in d):
            within += 1
        else:
            outside.append(
                {
                    "key": list(k),
                    "rect_a": ra,
                    "rect_b": rb,
                    "dx": d[0],
                    "dy": d[1],
                    "dw": d[2],
                    "dh": d[3],
                }
            )
    return {
        "only_a": only_a,
        "only_b": only_b,
        "matched": len(keys),
        "exact": exact,
        "within_tol": within,
        "outside": outside,
    }
