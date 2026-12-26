#!/usr/bin/env python3
"""s3_helpers/kit.py — host-side kit for the S3 scenarios (/.8/.11).

Everything here is a thin, explicit wrapper over the frozen lib APIs
(`ctx.g`, `ctx.fixture`, `ctx.probes`) plus three things the lib does not
offer and this scenario set needs:

* `inject()` — the same delivery as `ctx.inject()` with the injector's
  **stderr captured to the artifact**. The lib runner returns stdout only
  (`Guest.sh` drops stderr), and three of these cards assert on the loud
  route lines linux-voice-access prints to stderr ("pasted 28 chars", "typed 17 chars
  into the open overview", "focus pick dismissed (cancelled)"). It mirrors
  `run_scenario.Ctx.inject` — same phrase file, same `--debug-dir`, same
  `inject-<n>` artifact naming (it advances `ctx._inject_seq` so numbering
  stays coherent) — and adds `<art>/inject-<n>/stderr.txt`.
* `Shots` — the `step-<n>-<what>.png` screenshot naming the cards pin.
* `run_guest_py()` — run one of this package's shipped scripts inside the
  guest with system python3, plus the small poll/digest/window-snapshot
  utilities the three scenarios share.

No third-party imports: stdlib only, per the harness contract.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import time
from pathlib import Path

GUEST_HOME = "/home/tester"  # lib/guest.py pins USER=tester
GUEST_REPO = f"{GUEST_HOME}/linux_voice_access"
GUEST_HELPERS = f"{GUEST_REPO}/tests/e2e/scenarios/s3_helpers"
GUEST_PAGES = f"{GUEST_REPO}/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"

PAGES_DIR = Path(__file__).resolve().parents[2] / "pages"


class KitError(RuntimeError):
    """A kit call (in-guest helper, artifact read) failed; the message is
    always fit to be quoted verbatim inside a `ctx.fail()` step name."""


def page_title(html_path: Path) -> str:
    """The <title> of a repo page, read from the HOST copy (the guest copy is
    synced byte-identical, and lib/fixture.py gates on the same value)."""
    m = re.search(
        r"<title[^>]*>(.*?)</title>", Path(html_path).read_text(encoding="utf-8"), re.S | re.I
    )
    if not m:
        raise KitError(f"no <title> in {html_path}")
    return m.group(1).strip()


# ---------------------------------------------------------------------------
# injection with stderr


class Inject:
    """One finished injector run: its phrase list, the parsed deliver/atspi
    event rows, and both streams of the injector process."""

    def __init__(
        self,
        tag: str,
        phrases: list[str],
        events: list[dict],
        stdout: str,
        stderr: str,
        art_dir: Path,
    ) -> None:
        self.tag = tag
        self.phrases = phrases
        self.events = events
        self.stdout = stdout
        self.stderr = stderr
        self.art_dir = art_dir

    # -- event lookup -------------------------------------------------------

    def rows(self, g: str) -> list[dict]:
        """Every event row carrying this `g` tag, in file order."""
        return [e for e in self.events if e.get("g") == g]

    def delivers(self, g: str) -> list[dict]:
        """The `deliver` rows for one phrase (a route can emit two: the
        overview decline followed by the type, or type_trimmed + type)."""
        return [e for e in self.rows(g) if e.get("ev") == "deliver"]

    def deliver(self, g: str) -> dict | None:
        rows = self.delivers(g)
        return rows[-1] if rows else None

    def atspi(self, g: str) -> dict | None:
        rows = [e for e in self.rows(g) if e.get("ev") == "atspi_trace"]
        return rows[-1] if rows else None

    def routes(self, g: str) -> list[str]:
        return [str(d.get("route")) for d in self.delivers(g)]

    def g_of(self, index: int) -> str:
        """The `g` tag the injector gave the 1-based phrase number (the
        injector's own counter skips `#` lines and blank pause lines)."""
        return f"i{index}"

    def stderr_lines(self, pattern: str) -> list[str]:
        rx = re.compile(pattern)
        return [ln.strip() for ln in self.stderr.splitlines() if rx.search(ln)]

    def summary(self) -> dict:
        """The machine-readable shape that goes into result.json."""
        return {
            "tag": self.tag,
            "phrases": list(self.phrases),
            "events": self.events,
            "stderr_tail": self.stderr.strip().splitlines()[-12:],
            "stdout_tail": self.stdout.strip().splitlines()[-8:],
        }


def inject(ctx, phrases: list[str], timeout_extra_s: int = 0, pause: float | None = None) -> Inject:
    """`Ctx.inject()` plus stderr capture. See the module docstring: the
    command line, the artifact layout and the event parsing mirror the runner;
    the additions are `2> stderr.txt` in the guest, `<art>/<tag>/stderr.txt`
    on the host, and a KitError that quotes stderr when inject_main exits
    non-zero instead of a bare RuntimeError with nothing in it.

    The same four substeps are timed as "<tag>:<substep>" through ctx.phase,
    so a kit inject shows up in timings.json exactly like a runner one."""
    ctx._inject_seq += 1  # keep runner numbering coherent
    tag = f"inject-{ctx._inject_seq}"
    # run-id namespacing: tag names recycle across runs, and a bare
    # inject-<n> debug dir would re-pull older runs' sessions into this
    # run's parse. Guest sessions all stay.
    remote = f"{GUEST_HOME}/e2e-inject/{ctx.art.name}/{tag}"
    art_dir = ctx.art / tag
    phrases_file = ctx.art / f"{tag}-phrases.txt"
    phrases_file.write_text("\n".join(phrases) + "\n", encoding="utf-8")
    with ctx.phase(f"{tag}:upload"):
        ctx.g.sh(f"mkdir -p {remote}/debug")
        ctx.g.put(phrases_file, f"{remote}/phrases.txt")
    cmd = (
        f"{ctx.g.env_pre} {GUEST_REPO}/.venv/bin/python "
        f"{GUEST_REPO}/tests/e2e/lib/inject_main.py "
        f"--phrases {remote}/phrases.txt --debug-dir {remote}/debug "
        + (f"--pause {pause} " if pause is not None else "")
        + f"2> {remote}/stderr.txt"
    )
    timeout = 120 + len(phrases) * 10 + timeout_extra_s
    ctx.log(
        f"{tag}: delivering {len(phrases)} phrase(s), ~{2.5 * (len(phrases) + 1):.0f} s of pacing"
    )
    failed: str | None = None
    with ctx.phase(f"{tag}:run"):
        try:
            out = ctx.g.sh(cmd, timeout=timeout)
        except RuntimeError as e:
            # stderr went to a file, so the exception cannot quote it; pull the
            # file first, then name the step with its tail.
            failed = str(e)
            out = ""
    with ctx.phase(f"{tag}:debug_pull"):
        ctx.g.get(f"{remote}/debug", art_dir / "debug")
        ctx.g.get(f"{remote}/stderr.txt", art_dir / "stderr.txt")
    stderr = (art_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    (art_dir / "stdout.txt").write_text(out, encoding="utf-8")
    for ln in out.splitlines():
        if ln.strip():
            ctx.log(f"{tag}| {ln.strip()}")
    for ln in stderr.splitlines():
        if ln.strip():
            ctx.log(f"{tag}! {ln.strip()}")
    if failed is not None:
        tail = " | ".join(stderr.strip().splitlines()[-4:])
        raise KitError(
            f"{tag}: inject_main exited non-zero ({failed[:160]}) — stderr tail: {tail[:400]}"
        )
    events: list[dict] = []
    with ctx.phase(f"{tag}:parse"):
        for ev_file in sorted((art_dir / "debug").glob("session-*/events.jsonl")):
            for ln in ev_file.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(ln)
                except json.JSONDecodeError:
                    ctx.log(f"{tag}: skipping unparseable events line")
                    continue
                if row.get("ev") in ("deliver", "atspi_trace", "confirm"):
                    row["_session"] = ev_file.parent.name
                    events.append(row)
    ctx.log(f"{tag}: {len(events)} deliver/atspi/confirm event(s) parsed")
    return Inject(tag, list(phrases), events, out, stderr, art_dir)


# ---------------------------------------------------------------------------
# evidence plumbing


class Shots:
    """`step-<n>-<what>.png` in the artifact dir, one counter per run.

    A failed screenshot RAISES: for these cards the screenshot is the
    evidence for an assertion (konsole text after the paste, the filtered
    overview grid), so a missing PNG must not read as a pass."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.n = 0
        self.paths: list[str] = []

    def take(self, what: str) -> str:
        self.n += 1
        path = self.ctx.art / f"step-{self.n}-{what}.png"
        got = self.ctx.probes.screenshot(self.ctx.g, path)
        self.paths.append(got)
        self.ctx.log(f"shot: {got}")
        return got


def write_result(art: Path, result: dict) -> Path:
    path = Path(art) / "result.json"
    path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return path


def record(rows: list[dict], step: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
    """Append one row to the scenario's step table and echo it. Rows are the
    phrase -> expected event -> expected OS effect table the contract asks
    scenarios to keep next to the phrase list."""
    rows.append(
        {"step": step, "phrase": phrase, "expected": expect, "observed": observed, "pass": bool(ok)}
    )
    return bool(ok)


def poll(pred, timeout: float, interval: float = 1.0) -> tuple[bool, float]:
    """Non-raising readiness poll (the lib's `_wait` raises; these scenarios
    want the observed value on the way out to put it in the failure line).
    Interval <= 2 s per the contract's timing rule."""
    start = time.monotonic()
    while True:
        if pred():
            return True, time.monotonic() - start
        if time.monotonic() - start >= timeout:
            return False, time.monotonic() - start
        time.sleep(min(2.0, interval))


def active_wait(ctx, title_regex: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Wait until the focused window's name matches; returns (matched, last
    observed name) so a failure can quote what the desktop actually said."""
    last = [""]

    def pred() -> bool:
        try:
            last[0] = ctx.probes.active_window(ctx.g)
        except ctx.probes.ProbeError as e:
            last[0] = f"<probe error: {e}>"
            return False
        return re.search(title_regex, last[0], re.I) is not None

    ok, _ = poll(pred, timeout, 1.0)
    return ok, last[0]


def windows_snapshot(ctx) -> list[str]:
    """The window list as compact strings for result.json."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [
        f"{wid} d={w['desktop']} pid={w['pid']} {w['title']}"
        for wid, w in sorted(wins.items(), key=lambda kv: kv[1]["title"])
    ]


def window_count_matching(
    ctx, title_regex: str, pids: set[str] | None = None
) -> tuple[int, list[str]]:
    """Windows whose title matches (and, when `pids` is given, whose pid is
    in it — the pid set is the robust half for apps whose title does not
    carry their name). Returns (count, matching titles)."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return 0, []
    hits = []
    for w in wins.values():
        if not re.search(title_regex, w["title"], re.I):
            continue
        if pids is not None and str(w["pid"]) not in pids:
            continue
        hits.append(w["title"])
    return len(hits), hits


def proc_pids(ctx, name_regex: str) -> set[str]:
    """PIDs of live processes matching a name (`pgrep -x` first, `pgrep -f`
    as the fallback), as strings for joining against wmctrl's pid column."""
    for flag in ("-x", "-f"):
        out = ctx.g.sh_try(f"pgrep {flag} {shlex.quote(name_regex)}")
        if out.startswith("ERR"):
            continue
        pids = {ln.strip() for ln in out.splitlines() if ln.strip().isdigit()}
        if pids:
            return pids
    return set()


def clipboard_read(ctx) -> str | None:
    """Clipboard text, or None when the clipboard holds nothing readable
    (`wl-paste -n` exits non-zero on an empty clipboard, which lib/probes
    reports as ProbeError — here that is a state, not a failure)."""
    try:
        return ctx.probes.clipboard(ctx.g)
    except ctx.probes.ProbeError:
        return None


def primary_read(ctx) -> str | None:
    """PRIMARY selection text (probes has no primary probe; paste_text
    restores PRIMARY as well as CLIPBOARD, so B8 checks both)."""
    if getattr(ctx, "stack", "wayland") == "x11":
        out = ctx.g.sh_try(f"{ctx.g.env_pre} timeout 5 xclip -o -selection primary")
    else:
        out = ctx.g.sh_try(f"{ctx.g.env_pre} wl-paste -n -p")
    if out.startswith("ERR"):
        return None
    return out


def seed_selections(ctx, text: str) -> None:
    """Put `text` in CLIPBOARD and PRIMARY so the restore invariant has
    something to restore: paste_text never CREATES a PRIMARY that did not
    exist, so seeding only the clipboard would leave half the invariant
    untested. KitError if either write fails."""
    # Two guest-shell facts: (1) `VAR=.. printf | wl-copy`
    # puts the env on printf ONLY — wl-copy then runs without
    # WAYLAND_DISPLAY and hangs until the ssh timeout; the whole pipeline
    # must live inside sh -c behind the env prefix. (2) wl-copy forks a
    # owner-daemon that INHERITS the ssh channel — without redirecting it,
    # ssh never sees EOF and the call "hangs" even though the copy
    # succeeded; stdio to /dev/null. On the X11 stack the
    # wl-tools have no display there — xclip owns selections instead, the
    # same choice src/linux_voice_access/text.py makes at daemon start; xclip forks
    # the same way, so the /dev/null rule carries over.
    if getattr(ctx, "stack", "wayland") == "x11":
        for sel, label in (("clipboard", "clipboard"), ("primary", "primary")):
            inner = f"printf %s {shlex.quote(text)} | xclip -selection {sel} -i >/dev/null 2>&1"
            out = ctx.g.sh_try(f"{ctx.g.env_pre} sh -c {shlex.quote(inner)}")
            if out.startswith("ERR"):
                raise KitError(f"could not seed the {label} selection: {out[:160]}")
        return
    for flag, label in (("", "clipboard"), ("-p", "primary")):
        inner = f"printf %s {shlex.quote(text)} | wl-copy {flag} >/dev/null 2>&1"
        out = ctx.g.sh_try(f"{ctx.g.env_pre} sh -c {shlex.quote(inner)}")
        if out.startswith("ERR"):
            raise KitError(f"could not seed the {label} selection: {out[:160]}")


def digest(path: Path) -> dict:
    """sha256 + size of an artifact file — the cheap visual-identity check
    used where two screenshots of the same desktop must differ (the overview
    filter) or must match. There is no stdlib PNG decoder, so the harness
    compares bytes, not pixels; the assertions that need more than 'the
    screen changed' are made on OS state instead."""
    p = Path(path)
    if not p.is_file():
        return {"path": str(p), "error": "missing"}
    data = p.read_bytes()
    return {"path": p.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16]}


# ---------------------------------------------------------------------------
# in-guest helpers (system python3 — pyatspi/qdbus live there)


def run_guest_py(
    ctx, script: str, args: tuple = (), timeout: int = 180, ignore_status: bool = False
) -> str:
    """Run one shipped script of this package in the guest with SYSTEM
    python3 (the venv is --system-site-packages, but pyatspi is a system
    package: lib/probes.py's atspi_dump runs it the same way). The repo sync
    already put the file there — nothing is scp'd."""
    argv = " ".join(shlex.quote(str(a)) for a in args)
    cmd = f"{ctx.g.env_pre} python3 {GUEST_HELPERS}/{script} {argv}"
    out = ctx.g.sh_try(cmd, timeout=timeout)
    if out.startswith("ERR") and not ignore_status:
        raise KitError(f"guest helper {script} failed: {out[:400]}")
    return "" if out.startswith("ERR") else out


def jsonl(text: str) -> list[dict]:
    rows = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return rows


def enable_a11y(ctx) -> str:
    """Set org.a11y.Status IsEnabled=true before the browser starts.
    bench/ATSPI-PROBE.md: on this at-spi2 the gate is false on a fresh KDE
    session and "browsers need the gate true at LAUNCH" — the daemon sets it
    too, but only when the first named-activation command runs, which is
    after firefox has already built (or not built) its tree. This is the same
    single busctl call linux-voice-access's own `enable_accessibility()` makes."""
    out = ctx.g.sh_try(
        "busctl --user set-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled b true"
    )
    note = "already-enabled/ok" if not out.startswith("ERR") else out[:120]
    ctx.log(f"a11y gate: {note}")
    return note


def bus_names_matching(ctx, pattern: str) -> list[str]:
    """Session-bus names matching a regex, from qdbus' own listing (the same
    tool the fixture caches). Used to gate on an MPRIS name appearing or a
    player's name disappearing."""
    try:
        tool = ctx.fixture.qdbus()
    except ctx.probes.ProbeError:
        return []
    out = ctx.g.sh_try(f"{ctx.g.env_pre} {tool}")
    if out.startswith("ERR"):
        return []
    rx = re.compile(pattern)
    return [ln.strip() for ln in out.splitlines() if rx.match(ln.strip())]


def start_guest_watcher(ctx, script: str, args: tuple, timeout: int = 240) -> str:
    """Detached long-running guest script (the MPRIS timeline recorder).
    Same detached-spawn shape as Fixture.launch — setsid plus all three fds
    off the sshd pipes, or ssh hangs until the watcher dies."""
    argv = " ".join(shlex.quote(str(a)) for a in args)
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} setsid python3 "
        f"{GUEST_HELPERS}/{script} {argv} "
        f"< /dev/null > /dev/null 2>&1 & echo WATCHING",
        timeout=30,
    )
    if "WATCHING" not in out:
        raise KitError(f"could not start {script}: {out[:200]}")
    return f"{script} {' '.join(str(a) for a in args)}"


def stop_guest_watcher(ctx, match: str) -> None:
    """Kill a watcher by a pattern unique to its output path."""
    ctx.g.sh_try(f"pkill -f {shlex.quote(match)}")


def guest_cat(ctx, path: str) -> str:
    """cat a guest file (absolute path); '' when it is not there yet."""
    out = ctx.g.sh_try(f"cat {shlex.quote(path)}", timeout=60)
    return "" if out.startswith("ERR") else out
