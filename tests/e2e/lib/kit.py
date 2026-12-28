#!/usr/bin/env python3
"""tests/e2e/lib/kit.py — host-side scenario kit (inject-with-stderr,
evidence plumbing, guest helper runners, and the S2-era plumbing that used to
live in the per-series helper packages).

Everything here is a thin, explicit wrapper over the frozen lib APIs
(`ctx.g`, `ctx.fixture`, `ctx.probes`) plus three things the lib does not
offer and the scenarios need:

* `inject()` — the same delivery as `ctx.inject()` with the injector's
  **stderr captured to the artifact**. The lib runner returns stdout only
  (`Guest.sh` drops stderr), and three of these cards assert on the loud
  route lines linux-voice-access prints to stderr ("pasted 28 chars", "typed 17 chars
  into the open overview", "focus pick dismissed (cancelled)"). It mirrors
  `run_scenario.Ctx.inject` — same phrase file, same `--debug-dir`, same
  `inject-<n>` artifact naming (it advances `ctx._inject_seq` so numbering
  stays coherent) — and adds `<art>/inject-<n>/stderr.txt`.
* `Shots` — the `step-<n>-<what>.png` screenshot naming the cards pin.
* `run_guest_py()` — run one of the scripts shipped in tests/e2e/lib inside
  the guest with system python3, plus the small digest/window-snapshot
  utilities the scenarios share.

It also carries the shared plumbing the a3/b10/b11/b24 scenarios use: event
lookup + debug sidecar readers, an AT-SPI node dump with raised cap knobs
(`firefox_dump` — `lib/probes.py`'s `atspi_dump` is frozen at 3000 nodes and
cannot see a 4-tab Firefox tree whole), the seat0 lock/unlock dance
formalized from scripts/e2e_replay.py (a finally-path must always leave the
desktop unlocked), and a direct window-id activator —
`lib/fixture.py`'s `focus_window` takes a title regex, which cannot tell
apart two windows carrying the SAME title, so those scenarios activate by
id.

No third-party imports: stdlib only, per the harness contract.
"""

from __future__ import annotations

import asyncio
import json
import re
import select
import shlex
import struct
import time
import unicodedata
import zlib
from pathlib import Path

from lib import atspi_dump
from lib.guest import GUEST_REPO, REPO, set_config_keys  # REPO: repo root, bench probe
from lib.poll import PollTimeoutError, wait_for

GUEST_HOME = GUEST_REPO.rsplit("/", 1)[0]  # "/home/tester"; lib/guest.py pins USER=tester
GUEST_HELPERS = f"{GUEST_REPO}/tests/e2e/lib"
GUEST_PAGES = f"{GUEST_REPO}/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"

PAGES_DIR = Path(__file__).resolve().parents[1] / "pages"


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


def alloc_tag(ctx) -> str:
    """Claim the next inject tag so a caller can watch that run's guest
    paths (stdout, flag files) WHILE the run executes, then pass the tag to
    inject()."""
    ctx._inject_seq += 1  # keep runner numbering coherent
    return f"inject-{ctx._inject_seq}"


def remote_dir(ctx, tag: str) -> str:
    """The guest artifact dir of `tag` (see inject())."""
    return f"{GUEST_HOME}/e2e-inject/{ctx.art.name}/{tag}"


async def inject(
    ctx,
    phrases: list[str],
    timeout_extra_s: int = 0,
    pause: float | None = None,
    hooks: list[str] | None = None,
    tag: str | None = None,
    env: str = "",
) -> Inject:
    """Awaitable inject(): the guest ssh exchange runs on a worker thread."""
    return await asyncio.to_thread(
        inject_sync,
        ctx,
        phrases,
        timeout_extra_s=timeout_extra_s,
        pause=pause,
        hooks=hooks,
        tag=tag,
        env=env,
    )


def inject_sync(
    ctx,
    phrases: list[str],
    timeout_extra_s: int = 0,
    pause: float | None = None,
    hooks: list[str] | None = None,
    tag: str | None = None,
    env: str = "",
) -> Inject:
    """`Ctx.inject()` plus stderr capture. See the module docstring: the
    command line, the artifact layout and the event parsing mirror the runner;
    the additions are `2> stderr.txt` in the guest, `<art>/<tag>/stderr.txt`
    on the host, and a KitError that quotes stderr when inject_main exits
    non-zero instead of a bare RuntimeError with nothing in it.

    `tag` lets a caller that must act WHILE the run executes (b15/b16 grab a
    framebuffer shot mid-arm) pre-allocate the tag with alloc_tag() and learn
    the run's guest paths up front.

    The same four substeps are timed as "<tag>:<substep>" through ctx.phase,
    so a kit inject shows up in timings.json exactly like a runner one."""
    if tag is None:
        tag = alloc_tag(ctx)
    # run-id namespacing: tag names recycle across runs, and a bare
    # inject-<n> debug dir would re-pull older runs' sessions into this
    # run's parse. Guest sessions all stay.
    remote = remote_dir(ctx, tag)
    art_dir = ctx.art / tag
    phrases_file = ctx.art / f"{tag}-phrases.txt"
    phrases_file.write_text("\n".join(phrases) + "\n", encoding="utf-8")
    with ctx.phase(f"{tag}:upload"):
        ctx.g.sh(f"mkdir -p {remote}/debug")
        ctx.g.put(phrases_file, f"{remote}/phrases.txt")
    cmd = (
        f"{ctx.g.env_pre}{' ' + env if env else ''} {GUEST_REPO}/.venv/bin/python "
        f"{GUEST_REPO}/tests/e2e/lib/inject_main.py "
        f"--phrases {remote}/phrases.txt --debug-dir {remote}/debug "
        + (f"--pause {pause} " if pause is not None else "")
        + "".join(f"--hook {shlex.quote(spec)} " for spec in hooks or [])
        + f"> {remote}/stdout.txt 2> {remote}/stderr.txt"
    )
    timeout = 120 + len(phrases) * 10 + timeout_extra_s
    ctx.log(
        f"{tag}: delivering {len(phrases)} phrase(s), ~{2.5 * (len(phrases) + 1):.0f} s of pacing"
    )
    failed: str | None = None
    with ctx.phase(f"{tag}:run"):
        try:
            ctx.g.sh(cmd, timeout=timeout)
        except RuntimeError as e:
            # both streams went to files, so the exception cannot quote them;
            # pull the files first, then name the step with their tails.
            failed = str(e)
    with ctx.phase(f"{tag}:debug_pull"):
        ctx.g.get(f"{remote}/debug", art_dir / "debug")
        ctx.g.get(f"{remote}/stderr.txt", art_dir / "stderr.txt")
        ctx.g.get(f"{remote}/stdout.txt", art_dir / "stdout.txt")
    stderr = (art_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace")
    out = (art_dir / "stdout.txt").read_text(encoding="utf-8", errors="replace")
    for ln in out.splitlines():
        if ln.strip():
            ctx.log(f"{tag}| {ln.strip()}")
    for ln in stderr.splitlines():
        if ln.strip():
            ctx.log(f"{tag}! {ln.strip()}")
    if failed is not None:
        tail = " | ".join(stderr.strip().splitlines()[-4:])
        out_tail = " | ".join(out.strip().splitlines()[-4:])
        raise KitError(
            f"{tag}: inject_main exited non-zero ({failed[:160]}) — "
            f"stdout tail: {out_tail[:300]} — stderr tail: {tail[:400]}"
        )
    return Inject(tag, list(phrases), _parse_events(ctx, tag, art_dir), out, stderr, art_dir)


def _parse_events(ctx, tag: str, art_dir: Path) -> list[dict]:
    """The deliver/atspi_trace/confirm/locked rows of the run's
    events.jsonl files, each tagged with its session dir (shared by
    inject and Streamed)."""
    events: list[dict] = []
    with ctx.phase(f"{tag}:parse"):
        for ev_file in sorted((art_dir / "debug").glob("session-*/events.jsonl")):
            for ln in ev_file.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(ln)
                except json.JSONDecodeError:
                    ctx.log(f"{tag}: skipping unparseable events line")
                    continue
                if row.get("ev") in ("deliver", "atspi_trace", "confirm", "locked"):
                    row["_session"] = ev_file.parent.name
                    events.append(row)
    ctx.log(f"{tag}: {len(events)} deliver/atspi/confirm/locked event(s) parsed")
    return events


class Streamed:
    """A live injector run paced by the pipe (kit.stream_start): the
    scenario sends each phrase the moment it should be spoken, reads
    output lines with expect() when an event must land before the next
    one, and finish() closes the stream, pulls the artifacts and parses
    events — the same contract and artifact layout inject() returns, so
    every oracle (deliver rows, report lines, atspi traces) works.
    The pipe is the ordering: no flag files, no re-tailed artifact files
    mid-run. The stream merges the injector's stdout and stderr; between
    two expects the kit reads the pipe lazily, so a leg that floods tens
    of KB between events must expect() in between (the buffer is bounded).
    """

    def __init__(self, ctx, tag: str, hooks: list[str] | None, env: str = "") -> None:
        self.ctx = ctx
        self.tag = tag
        self.phrases: list[str] = []
        self.lines: list[str] = []
        self._cursor = 0
        self.art_dir = ctx.art / tag
        self.remote = remote_dir(ctx, tag)
        with ctx.phase(f"{tag}:upload"):
            ctx.g.sh(f"mkdir -p {self.remote}/debug")
        cmd = (
            f"{ctx.g.env_pre}{' ' + env if env else ''} {GUEST_REPO}/.venv/bin/python "
            f"{GUEST_REPO}/tests/e2e/lib/inject_main.py "
            f"--phrases - --debug-dir {self.remote}/debug "
            + "".join(f"--hook {shlex.quote(spec)} " for spec in hooks or [])
            + "2>&1"
        )
        ctx.log(f"{tag}: streaming phrases (pipe pacing, no padding)")
        self._proc = ctx.g.spawn(cmd)

    def _send(self, phrase: str) -> None:
        """Deliver one phrase now. A blank phrase is a padding attempt:
        this API has none — wait for the event with expect() instead."""
        if not phrase.strip():
            raise KitError(f"{self.tag}: send('') — a stream has no padding")
        self.phrases.append(phrase)
        self._proc.stdin.write(phrase + "\n")
        self._proc.stdin.flush()

    def _raw_line(self, line: str) -> None:
        """Protocol lines (@retry) travel on the same pipe but are not
        phrases: they join no list and shift no group number."""
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    async def send(self, phrase: str) -> None:
        await asyncio.to_thread(self._send, phrase)

    async def expect(self, pattern: str, timeout: float = 60.0) -> str:
        return await asyncio.to_thread(self._expect, pattern, timeout)

    async def expect_after(self, pattern: str, timeout: float = 60.0) -> str:
        """expect() with a read cursor: only lines the previous
        expect_after has not returned are candidates. expect() re-scans
        the whole buffer (a did-it-ever-appear tool); ordering choreography
        — await the NEXT hidden, not any hidden — needs this, or one warm
        card's line satisfies the next wait and the run proceeds with the
        card still on screen."""
        return await asyncio.to_thread(self._expect_after, pattern, timeout)

    def _expect_after(self, pattern: str, timeout: float = 60.0) -> str:
        line, pos = self._expect_either(re.compile(pattern), None, timeout, self._cursor)
        self._cursor = pos
        return line

    async def send_until_capture_valid(
        self, phrase: str, ready: str, attempts: int = 4, timeout: float = 60.0
    ) -> str:
        """Send `phrase` and await `ready`; if the stream answers the
        capture-pending refusal first ("the screen is still changing — say
        it again"), speak it again through the injector's @retry protocol:
        the refusal consumes the utterance (the click leg refuses to fire
        from a tree the producer knows has moved) and asks the speaker to
        repeat, and @retry keeps the phrase's group number, so the run
        looks like a refusal-free one to every index-based oracle
        (VS-133 AC4: capture-pending retry in the inject helper). Waits up
        to `attempts` times in total; returns the first line matching
        `ready`.

        There is no pause here by design: the injector's @retry handler
        awaits the refusal's own condition — the hub's capture_state
        BehaviorSubject leaving PENDING — and redelivers the instant the
        walk lands. Back-to-back repeats from this side used to re-hit the
        same in-flight walk every time (4 refusals in

        ~3 s); the wait lives where the stream is, never on a guessed
        clock."""
        ready_m = re.compile(ready)
        pending_m = re.compile(r"the screen is still changing")
        await self.send(phrase)
        scan_from = 0
        for _ in range(attempts):
            line, scan_from = await asyncio.to_thread(
                self._expect_either, ready_m, pending_m, timeout, scan_from
            )
            if not pending_m.search(line):
                return line
            await asyncio.to_thread(self._raw_line, "@retry")
        raise KitError(
            f"{self.tag}: {phrase!r} kept hitting the capture-pending refusal "
            f"in {attempts} waits — tail: {' | '.join(self.lines[-4:])[:300]}"
        )

    async def finish(self) -> Inject:
        return await asyncio.to_thread(self._finish)

    def _expect(self, pattern: str, timeout: float = 60.0) -> str:
        """The first stream line matching `pattern`, already-read lines
        included; KitError names the miss on timeout or run death."""
        line, _ = self._expect_either(re.compile(pattern), None, timeout, 0)
        return line

    def _expect_either(
        self, want: re.Pattern, early: re.Pattern | None, timeout: float, scan_from: int
    ) -> tuple[str, int]:
        """Like _expect but also returns (instead of failing) the first line
        matching `early`, so the caller can react to a refusal mid-wait.
        Scans from `scan_from` and reports the position after the returned
        line, so a retry loop never re-reads the refusal it acted on."""
        matcher = want
        for pos in range(scan_from, len(self.lines)):
            line = self.lines[pos]
            if matcher.search(line):
                return line, pos + 1
            if early is not None and early.search(line):
                return line, pos + 1
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise KitError(
                    f"{self.tag}: no stream line matching {matcher.pattern!r} within {timeout:g} s"
                )
            if select.select([self._proc.stdout], [], [], min(remaining, 1.0))[0]:
                line = self._proc.stdout.readline()
                if line:
                    self.lines.append(line)
                    if matcher.search(line):
                        return line, len(self.lines)
                    if early is not None and early.search(line):
                        return line, len(self.lines)
                    continue
            elif self._proc.poll() is not None:
                raise KitError(
                    f"{self.tag}: the run exited rc={self._proc.returncode} before a line "
                    f"matching {matcher.pattern!r} — tail: {' | '.join(self.lines[-4:])[:300]}"
                )

    def _finish(self) -> Inject:
        """Close the stream, pull the debug dir, write the merged stream
        to the run's stdout.txt, and parse — raises KitError on a
        non-zero injector exit (the tail names why)."""
        self._proc.stdin.close()
        exit_code = self._proc.wait(timeout=240)
        self.lines.extend(self._proc.stdout)
        for line in self.lines:
            if line.strip():
                self.ctx.log(f"{self.tag}| {line.strip()}")
        with self.ctx.phase(f"{self.tag}:debug_pull"):
            self.ctx.g.get(f"{self.remote}/debug", self.art_dir / "debug")
        self.art_dir.mkdir(parents=True, exist_ok=True)
        out = "".join(self.lines)
        (self.art_dir / "stdout.txt").write_text(out, encoding="utf-8")
        if exit_code != 0:
            tail = " | ".join(line.strip() for line in self.lines[-4:])
            raise KitError(f"{self.tag}: inject_main exited rc={exit_code} — stream tail: {tail[:400]}")
        return Inject(self.tag, list(self.phrases), _parse_events(self.ctx, self.tag, self.art_dir), out, "", self.art_dir)


async def stream_start(ctx, hooks: list[str] | None = None, env: str = "") -> Streamed:
    """Open a streaming injector run (see Streamed)."""
    return await asyncio.to_thread(Streamed, ctx, alloc_tag(ctx), hooks, env)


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


async def active_wait(ctx, title_regex: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Wait until the focused window's name matches; returns (matched, last
    observed name) so a failure can quote what the desktop actually said."""
    last = [""]

    def landed() -> bool | None:
        try:
            last[0] = ctx.probes.active_window(ctx.g)
        except ctx.probes.ProbeError as e:
            last[0] = f"<probe error: {e}>"
            return None
        return bool(re.search(title_regex, last[0], re.I)) or None

    try:
        await wait_for(f"active window /{title_regex}/", landed, timeout=timeout, interval=1.0)
    except PollTimeoutError:
        return False, last[0]
    return True, last[0]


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
    matcher = re.compile(pattern)
    return [ln.strip() for ln in out.splitlines() if matcher.match(ln.strip())]


def guest_cat(ctx, path: str) -> str:
    """cat a guest file (absolute path); '' when it is not there yet."""
    out = ctx.g.sh_try(f"cat {shlex.quote(path)}", timeout=60)
    return "" if out.startswith("ERR") else out


# ---------------------------------------------------------------------------
# event rows + debug sidecar readers (pure-local: the pulled-back debug dir
# layout is the harness contract)


def norm(text: object) -> str:
    """Same match space as grammar.normalize: NFKC, casefold, punctuation
    -> space, whitespace collapsed."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    spaced = [" " if unicodedata.category(c).startswith("P") else c for c in folded]
    return " ".join("".join(spaced).split())


def deliver_tags(phrases: list[str]) -> list[str | None]:
    """Per input phrase the debug `g` tag it carries: "i<N>", 1-based over
    DELIVERED lines (inject_main skips '#' and blank lines without
    counting them). None for a skipped line."""
    tags: list[str | None] = []
    n = 0
    for p in phrases:
        s = str(p).strip()
        if not s or s.startswith("#"):
            tags.append(None)
            continue
        n += 1
        tags.append(f"i{n}")
    return tags


def event_for(events: list[dict], g: str, ev: str) -> dict | None:
    """The LAST event row with this g and ev kind ("deliver"/"atspi_trace")."""
    hit = None
    for e in events:
        if e.get("ev") == ev and e.get("g") == g:
            hit = e
    return hit


def sidecar(art, inject_tag: str, event: dict):
    """Open the per-command AT-SPI dump an atspi event's `file` names
    (daemon._atspi_capture). Returns (header, node_rows, local_path);
    (None, None, None) when the event carries no file or the pulled copy
    is missing — the caller decides whether that is a finding."""
    fname = event.get("file")
    session = event.get("_session")
    if not fname or not session:
        return None, None, None
    path = Path(art) / inject_tag / "debug" / session / str(fname)
    if not path.is_file():
        return None, None, None
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return None, None, None
    try:
        header = json.loads(lines[0])
    except json.JSONDecodeError:
        return None, None, None
    rows = []
    for ln in lines[1:]:
        try:
            rows.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return header, rows, path


def frame_rows(header: dict) -> list[dict]:
    """The trace's per-window rows, kept to the fields a3 asserts on
    (name/walked/reason/title/document) so result.json stays readable."""
    return [
        {
            "name": r.get("name"),
            "walked": r.get("walked"),
            "reason": r.get("reason"),
            "title": r.get("title"),
            "document": r.get("document"),
            "states": r.get("states"),
        }
        for r in header.get("frames") or []
    ]


# -- AT-SPI dumps with a raised cap (lib/probes.py is frozen at 3000) --------


def firefox_dump(
    g,
    remote_path: str,
    local_path: Path,
    app_re: str = "firefox",
    cap: int = 20000,
    budget: float = 90.0,
) -> list[dict]:
    """tests/bench/probe_atspi.py --dump-nodes in the guest (system python3 —
    pyatspi lives there, same rule as lib/probes.py's atspi_dump), with
    --app/--cap/--budget set so a 4-tab Firefox tree is dumped WHOLE:
    counting per-tab link rows is only sound when nothing truncated.
    Runs the bench probe exactly as probes.atspi_dump does, plus the three
    knobs; returns the parsed rows and writes them (JSONL text as-is) to
    local_path. Raises RuntimeError naming the failing step."""
    g.put(REPO / "tests" / "bench" / "probe_atspi.py", "~/linux_voice_access/tests/bench/")
    remote = shlex.quote(remote_path)
    out = g.sh_try(
        f"{g.env_pre} cd ~/linux_voice_access && python3 "
        f"tests/bench/probe_atspi.py --dump-nodes {remote} "
        f"--app {shlex.quote(app_re)} --cap {int(cap)} "
        f"--budget {float(budget)}",
        timeout=int(budget) + 120,
    )
    if out.startswith("ERR"):
        raise RuntimeError(f"probe_atspi dump failed: {out[:300]}")
    text = g.sh(f"cat {remote}", timeout=60)
    local_path = Path(local_path)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")
    rows = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln:
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
    if not rows:
        raise RuntimeError(
            "probe_atspi dump wrote no rows (accessibility tree absent or --app matched nothing)"
        )
    return rows


def count_page_tabs(rows: list[dict], name_prefix: str) -> int:
    """Firefox tab count as AT-SPI truth: `page tab` rows whose name starts
    with the page title (one per tab showing that page)."""
    want = norm(name_prefix)
    return sum(
        1 for r in rows if r.get("role") == "page tab" and norm(r.get("name", "")).startswith(want)
    )


# -- window activation by id (title regex cannot separate same titles) -------


def window_ids(g) -> dict[str, dict]:
    """{window_id: row} from probes.windows (kdotool/KWin — both stacks;
    wmctrl is X11-only and cannot see Wayland clients, breaker fix
    2026-11-29). Ids are KWin UUID strings on Wayland, hex on X11 — callers
    treat them as opaque and only compare against getactivewindow output."""
    from lib import probes

    result: dict[str, dict] = {}
    for wid, w in probes.windows(g).items():
        try:
            pid = int(w["pid"])
        except (TypeError, ValueError):
            pid = -1
        result[wid] = {"desktop": w["desktop"], "pid": pid, "title": w["title"]}
    return result


async def activate_wid(g, wid: str, timeout_s: float = 10.0) -> bool:
    """Activate one window by id (kdotool, xdotool fallback) and GATE on
    KWin agreeing: wait until `kdotool getactivewindow` names this id
    (Wayland prints the id as {uuid} — braces stripped before compare)."""
    # kdotool: no --sync on this build, braces are syntax; the xdotool
    # fallback keeps the --sync form for X11.
    s = str(wid)
    ka = s if s.startswith("{") else "{" + s + "}"
    g.sh_try(f"{g.env_pre} kdotool windowactivate {ka}")
    g.sh_try(f"{g.env_pre} xdotool windowactivate --sync {s}")
    want = str(wid).strip().strip("{}")

    def landed() -> bool | None:
        out = g.sh_try(f"{g.env_pre} kdotool getactivewindow")
        tok = out.strip().split("\n", 1)[0].strip().strip("{}")
        return (tok and tok == want) or None

    try:
        await wait_for(f"window {wid} active", landed, timeout=timeout_s, interval=0.5)
    except PollTimeoutError:
        return False
    return True


# -- the seat0 lock dance (pattern copied from scripts/e2e_replay.py) --------

_SEAT_SID = "sid=$(loginctl list-sessions --no-legend | awk '$4==\"seat0\"{print $1}')"


def unlock_seat(g, qdbus_tool: str = "qdbus-qt6") -> None:
    """Unlock the graphical seat0 session, idempotent: sudo
    loginctl unlock-session + ksmserver SetLock false (both are the
    e2e_replay.unlock pattern; `auto` would name the SSH session, so the
    seat0 sid is resolved explicitly)."""
    g.sh_try(f"{_SEAT_SID}; sudo loginctl unlock-session $sid; true")
    g.sh_try(
        f"{g.env_pre} {qdbus_tool} org.kde.ksmserver /ScreenSaver "
        "org.kde.KScreensaverAdaptor.Screensaver.SetLock false; true"
    )


def truncate(text, limit: int = 120) -> str:
    s = " ".join(str(text if text is not None else "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# config posture: the spoken-confirmation lane ([exec] confirm)


def set_confirm(ctx, mode: str, timeout_s: int) -> None:
    """State the confirmation posture for one test: [exec] confirm =
    "<mode>" plus confirm_timeout_s, through the idempotent config writer.
    Stale confirm keys are dropped first; the shipped command map and every
    other [exec] key stay as synced, so no item inherits the previous
    item's arm."""
    set_config_keys(
        ctx.g,
        ctx.log,
        "exec",
        f"confirm = '{mode}'\nconfirm_timeout_s = {timeout_s}\n",
        ("confirm",),
    )


# ---------------------------------------------------------------------------
# kate readback: Ctrl+S then the saved document on disk


async def save_kate(ctx, path: str, want: str) -> None:
    """Ctrl+S into the focused Kate on the stack-native chord lane, then
    await the saved document on disk holding `want` — the write landing is
    an awaited predicate, never a fixed pause."""
    # lazy: focus_ops imports through the e2e.* package path, which the
    # legacy run_scenario entry point does not put on sys.path.
    from lib.focus_ops import send_chord

    send_chord(ctx, "ctrl+s")
    await wait_for(
        f"kate file holds {want!r}",
        lambda: (want in guest_cat(ctx, path)) or None,
        timeout=15.0,
        interval=0.5,
    )


# ---------------------------------------------------------------------------
# the confirmation panel's pixel band (stdlib PNG decode, pure-local files)

# Rows the confirmation panel paints in (guest rows): ConfirmPanel.qml
# centers its panel over the middle 45% of the screen, which on the
# guests' single 1280x800 EDID mode (vm.sh golden) is y 240-600 — above
# the taskbar, below the top strips, holding the whole panel.
PANEL_BAND: tuple[int, int] = (240, 600)
# The panel is a five-line block plus a countdown bar: no plausible paint
# is shorter than this, and a real one spans a fifth of the screen width.
PANEL_MIN_WIDTH_FRACTION = 0.20
PANEL_MIN_HEIGHT = 40


def _png_rows(path: Path):
    """(width, height, bytes-per-pixel, row bytes) for an 8-bit
    non-interlaced PNG, or None for any other layout — an honest "could not
    measure", never a guess. stdlib zlib, the two colour types the guest
    tools write (RGB, RGBA), PNG defiltering per ISO/IEC 15948."""
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    pos, idat, meta = 8, b"", None
    while pos + 8 <= len(data):
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + size]
        if kind == b"IHDR":
            width, height, depth, color, _comp, _filt, inter = struct.unpack(
                ">IIBBBBB", chunk[:13]
            )
            if depth != 8 or color not in (2, 6) or inter != 0:
                return None
            meta = (width, height, 3 if color == 2 else 4)
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
        pos += 12 + size
    if meta is None:
        return None
    width, height, bpp = meta
    raw = zlib.decompress(idat)
    stride = width * bpp
    rows, prev = [], bytearray(stride)
    for row in range(height):
        filt = raw[row * (stride + 1)]
        line = bytearray(raw[row * (stride + 1) + 1 : (row + 1) * (stride + 1)])
        if filt == 1:
            for off in range(bpp, stride):
                line[off] = (line[off] + line[off - bpp]) & 0xFF
        elif filt == 2:
            for off in range(stride):
                line[off] = (line[off] + prev[off]) & 0xFF
        elif filt == 3:
            for off in range(stride):
                left = line[off - bpp] if off >= bpp else 0
                line[off] = (line[off] + ((left + prev[off]) >> 1)) & 0xFF
        elif filt == 4:
            for off in range(stride):
                left = line[off - bpp] if off >= bpp else 0
                above = prev[off]
                above_left = prev[off - bpp] if off >= bpp else 0
                est = left + above - above_left
                dist_left = abs(est - left)
                dist_above = abs(est - above)
                dist_corner = abs(est - above_left)
                predict = (
                    left
                    if (dist_left <= dist_above and dist_left <= dist_corner)
                    else (above if dist_above <= dist_corner else above_left)
                )
                line[off] = (line[off] + predict) & 0xFF
        rows.append(line)
        prev = line
    return width, height, bpp, rows


def changed_band(before: Path, after: Path, band_top: int, band_bottom: int) -> tuple[str, bool]:
    """(measured shape, enough pixels changed) for the pixels that moved
    between two full-desktop grabs, counted only inside screen rows
    band_top..band_bottom — the caller names the band (PANEL_BAND for the
    confirmation panel). Motion outside the band cannot fake the verdict,
    and a compositor that swallowed the frame reads as an empty box.
    Undecodable PNGs fall back to a byte comparison."""
    before_img, after_img = _png_rows(before), _png_rows(after)
    if before_img is None or after_img is None:
        same = before.read_bytes() == after.read_bytes()
        return (f"undecodable-png: bytes-equal={same}", not same)
    if before_img[0] != after_img[0] or before_img[1] != after_img[1]:
        return ("screens-not-the-same-size", True)
    width, screen_h, bpp, rows_a = before_img
    rows_b = after_img[3]
    top, bottom = max(0, min(band_top, screen_h)), max(0, min(band_bottom, screen_h))
    min_x, max_x, min_y, max_y = width, -1, 1 << 30, -1
    for row in range(top, bottom):
        row_a, row_b = rows_a[row], rows_b[row]
        if row_a == row_b:
            continue
        cols = [
            off // bpp
            for off in range(0, len(row_a) - bpp + 1, bpp)
            if row_a[off : off + bpp] != row_b[off : off + bpp]
        ]
        if not cols:
            continue
        min_x, max_x = min(min_x, *cols), max(max_x, *cols)
        min_y, max_y = min(min_y, row), max(max_y, row)
    if max_x < 0:
        return f"band y={top}-{bottom}: no-pixels-changed", False
    box_w, box_h = max_x - min_x + 1, max_y - min_y + 1
    ok = box_w >= width * PANEL_MIN_WIDTH_FRACTION and box_h >= PANEL_MIN_HEIGHT
    return (
        f"band y={top}-{bottom} changed x={min_x}-{max_x} y={min_y}-{max_y} "
        f"({box_w}x{box_h}) of screen {width}x{screen_h}",
        ok,
    )


# ---------------------------------------------------------------------------
# overlay readiness + the mid-arm desktop grab


def pyside_ready(ctx) -> None:
    """The guest carries python3-pyside6 — the shipped overlay helper paints
    the confirmation panel with it — installing the package if absent
    (idempotent rpm guard; `rpm -q` exits 1 on a fresh revert, and only a
    NEVRA in the output means installed). KitError names the missing
    package when the helper could not run."""
    out = ctx.g.sh_try("rpm -q python3-pyside6")
    if "python3-pyside6-" not in out:
        out = ctx.g.sh_try(
            "sudo dnf -y install python3-pyside6 2>&1 | tail -2; rpm -q python3-pyside6"
        )
    ctx.log(f"guest PySide6: {out.strip().splitlines()[-1]}")
    if "python3-pyside6-" not in out:
        raise KitError("guest has no python3-pyside6 — the overlay helper cannot run")


ARM_WAIT = 25.0  # cap (s) on the daemon's ARMED proof line reaching a live stream


async def inject_and_grab(
    ctx,
    phrases,
    shots,
    name,
    armed_rx,
    *,
    baseline: Path | None = None,
    band: tuple[int, int] = PANEL_BAND,
    paint_wait: float = 10.0,
):
    """Two phrases over the live pipe with one real desktop grab between
    them: speak the arming phrase, await its proof line on the stream, grab
    from the hypervisor framebuffer, and only then speak the answer — the
    pipe holds the answer until the picture is on the host. An arm that
    never lands answers nothing. Returns (Inject|None, error|None,
    shot|None); every wait is a Streamed.expect bound.

    With `baseline`, the grab IS a wait: re-grab until the band's pixels
    differ from the pre-arm desktop. The ARMED line proves the arm exists,
    not that the panel composited — the overlay helper's first frame lands
    ~1 s after it, so a grab taken on the ARMED line can still show
    unchanged pixels and release the answer with the panel hidden. A band
    that never changes within `paint_wait` returns its last shot for the
    caller's assertion to name."""
    stream = await stream_start(ctx)
    inj, shot, error = None, None, None
    try:
        await stream.send(phrases[0])
        await stream.expect(armed_rx, ARM_WAIT)
        shot = shots.take(name)
        if baseline is not None:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + paint_wait
            while not changed_band(Path(baseline), Path(shot), *band)[1]:
                if loop.time() >= deadline:
                    break
                await asyncio.sleep(0.5)
                shot = shots.take(name)
    except KitError as e:
        error = str(e)
    if error is None:
        try:
            await stream.send(phrases[1])
        except KitError as e:
            error = str(e)
    try:
        inj = await stream.finish()
    except KitError as e:
        error = error or str(e)
    return inj, error, shot


# ---------------------------------------------------------------------------
# dedicated titled konsole windows (spawn / list / close)


def titled_windows(ctx, title: str) -> list[dict]:
    """Windows whose KWin title matches `title` (the kdotool list — both
    stacks; wmctrl is X11-only). Each row carries the window's own pid, so
    list-presence and process-presence stay independent checks of the same
    window."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return []
    return [win for win in wins.values() if re.search(title, win["title"], re.I)]


async def close_titled_windows(ctx, title: str) -> None:
    """Close fixture windows whose KWin title matches `title`, BY PID —
    never by process name: the desktop fixture's konsole and the ssh
    session must survive. Awaits the desktop going quiet for those
    windows: the window list must say gone. SIGKILL escalates after
    three TERM rounds, on the poll cadence, with no sleep in the
    ordering."""
    rounds = 0

    def quiet() -> bool:
        nonlocal rounds
        pids = sorted({str(win["pid"]) for win in titled_windows(ctx, title)})
        if not pids:
            return True
        rounds += 1
        flag = " -9" if rounds > 3 else ""
        ctx.g.sh_try(f"kill{flag} {' '.join(pids)}; true")
        return False

    await wait_for(f"windows matching {title!r} gone", quiet, timeout=15.0, interval=1.0)


async def spawn_titled_window(ctx, title: str) -> tuple[str, str]:
    """One dedicated window: `konsole --nofork` (one process = one window),
    titled through the Session DBus API so the KWin title match is
    unambiguous, focused and awaited. Leftovers of the SAME title (an
    earlier run) are closed first, with their disappearance awaited; the
    desktop fixture's windows are untouched. Returns (window_id, pid);
    KitError names the readiness gate that timed out."""
    await close_titled_windows(ctx, title)
    qbus = ctx.fixture.qdbus()
    # Launch with $! recorded: a non-interactive shell does not give the
    # background job its own process group, so setsid EXEC's konsole and
    # $! is konsole's MAIN pid — the pid its org.kde.konsole-<pid> Session
    # service is named from. The alternatives fail: the newest konsole PID
    # can be a CHILD of an existing --nofork instance, and diffing bus
    # name listings can answer EMPTY while both konsole processes are up.
    # The launch knows its own child; no bus-name
    # round trip is needed to learn a number the shell already has.
    pid = ctx.g.sh(
        f"{ctx.g.env_pre} setsid konsole --nofork < /dev/null > /dev/null 2>&1 & echo $!"
    ).strip().splitlines()[-1].strip()
    svc = f"org.kde.konsole-{pid}"
    errs: dict[str, str] = {}
    try:
        await wait_for(
            f"the konsole main process {pid} to be live",
            lambda: "konsole" in ctx.g.sh_try(f"cat /proc/{pid}/cmdline | tr '\\0' ' '")
            or None,
            timeout=10.0,
            interval=0.5,
        )

        def titled() -> str | None:
            # setTitle is idempotent, so this poll doubles as the readiness
            # gate (the Session object appears a moment after the process);
            # the last ERR string rides into the timeout message.
            out = ctx.g.sh_try(
                f"{ctx.g.env_pre} {qbus} {svc} /Sessions/1 org.kde.konsole.Session.setTitle 1 "
                + shlex.quote(title)
            )
            if out.startswith("ERR"):
                errs["last"] = out
                return None
            return title

        await wait_for(f"{svc} setTitle", titled, timeout=30.0, interval=2.0)
        wins = await wait_for(
            f"a window titled {title!r} in the KWin list",
            lambda: titled_windows(ctx, title) or None,
            timeout=30.0,
            interval=1.0,
        )
    except PollTimeoutError as e:
        # Reap the half-spawned instance before failing: an untitled
        # leftover window matches no title, and its AT-SPI client slows
        # every later walk in the run.
        ctx.g.sh_try(f"kill {pid}; true")
        raise KitError(
            f"{e} (launched pid {pid}, last setTitle: {errs.get('last', 'never called')!r})"
        ) from e
    ctx.fixture.focus_window(rf"(?i){re.escape(title)}")
    landed, last = await active_wait(ctx, rf"(?i){re.escape(title)}", 8.0)
    if not landed:
        raise KitError(f"the {title} window never became the active window (says {last!r})")
    wid = ctx.g.sh_try(f"{ctx.g.env_pre} kdotool getactivewindow").strip()
    if not wid or wid.startswith("ERR"):
        raise KitError(f"kdotool getactivewindow did not name the {title} window")
    return wid, str(wins[0]["pid"])


# ---------------------------------------------------------------------------
# the Firefox multi-tab readiness gate (page-tab rows, per window frame)


def _tabgate_rows(ctx):
    """A fresh AT-SPI node dump of the desktop, parsed; None when the dump
    itself fails (the tab poll retries)."""
    try:
        text = ctx.probes.atspi_dump(ctx.g, "/home/tester/e2e-tabgate.jsonl", None, app_re="firefox")
    except ctx.probes.ProbeError as e:
        ctx.log(f"tab gate: dump failed ({truncate(e)}), retrying")
        return None
    return atspi_dump.parse_dump(text)


async def wait_named_rows(ctx, name: str, min_count: int = 2, timeout: float = 90.0) -> int:
    """Block until the census walker sees `min_count` rows named `name` in
    Firefox — the settle-wait (VS-133 AC4) for Gecko's lazy content tree.

    Gecko builds the content process's accessibility tree on first deep
    read: minutes after a fresh session start the first walk answers
    chrome-only (Back/File/menus), and content names appear ~20-30 s
    later (measured 2026-12-27: no content rows at walk 1, the article's
    links at 26 s). The chip warm — one throwaway show/hide, ~3 s of
    phrase pacing — cannot cover that, so the first spoken name of a
    fresh session walks candidates that legitimately are not there yet
    and the number dialogue never prompts. This walk triggers activation
    too, and the daemon reads the same live bus, so returning here means
    the dialogue's precondition is true for both readers."""

    def ready() -> list[dict] | None:
        try:
            text = ctx.probes.atspi_dump(ctx.g, "/home/tester/e2e-warmtree.jsonl", None, app_re="firefox")
        except ctx.probes.ProbeError as e:
            ctx.log(f"warm gate: dump failed ({truncate(e)}), retrying")
            return None
        # Showing-only, like the daemon's clickable pool: while a fresh
        # Gecko settles, the name EXISTS in the tree long before its rows
        # flip showing, and a phrase spoken into that window honestly
        # answers "nothing clickable … matches that name".
        # The settle-wait is the pool's reader, so it counts the pool's
        # states.
        rows = [
            row
            for row in atspi_dump.rows_for(atspi_dump.parse_dump(text), name=name)
            if "showing" in (row.get("states") or [])
        ]
        return rows if len(rows) >= min_count else None

    rows = await wait_for(f"{min_count} rows named {name!r} in the tree", ready, timeout=timeout, interval=3.0)
    return len(rows)


async def open_firefox_tabs(
    ctx, url: str, profile: str, frame_title: str, want: int, timeout_s: float = 150.0
) -> int:
    """Bring the Firefox window identified by frame_title to at least
    `want` `page tab` rows on its own frame and return the observed count.
    Route 1 hands the URL to the running profile (`firefox --profile P
    --new-tab URL`, tried twice, refocusing first); route 2 types the tab
    through the injector's uinput lane ("new tab", the URL, "enter").
    Readiness is the AT-SPI tab count per frame — the dump is the poll, and
    a timeout returns the observed count for the caller to name."""
    gate_frame = re.escape(norm(frame_title))
    state = {"launches": 0, "observed": 0}

    def attempt() -> int | None:
        rows = _tabgate_rows(ctx)
        if rows is None:
            return None
        state["observed"] = observed = atspi_dump.count_page_tabs(rows, gate_frame)
        ctx.log(f"tab gate: {observed} page-tab row(s) on {frame_title!r}")
        if observed >= want:
            return observed
        try:
            ctx.fixture.focus_window(re.escape(frame_title))
        except ctx.probes.ProbeError as e:
            ctx.log(f"tab gate: focus failed: {truncate(e)}")
        if state["launches"] < 2:
            ctx.fixture.launch("firefox", "--profile", profile, "--new-tab", url)
            state["launches"] += 1
            return None
        if state["launches"] == 2:
            state["launches"] = 3
            ctx.log("tab gate: --new-tab did not reach the target — typing the tab instead")
        inject_sync(ctx, ["new tab", url, "enter"])
        return None

    try:
        return await wait_for(
            f"{want} page tabs on {frame_title!r}", attempt, timeout=timeout_s, interval=2.0
        )
    except PollTimeoutError:
        ctx.log(f"tab gate timed out after {timeout_s:.0f} s with {state['observed']} tab(s)")
        return state["observed"]


# ---------------------------------------------------------------------------
# numbered-chip census (the overlay's show-numbers pool)


def ff_title(ctx) -> str:
    """The Firefox window's title from the KWin list: its active tab's page
    title — the select/navigation oracle. "" when no Firefox window is
    listed."""
    try:
        wins = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError:
        return ""
    return next((win["title"] for win in wins.values() if "Firefox" in win["title"]), "")


def tagged_rows(inj) -> list[dict] | None:
    """The `tagged` chip rows (num/role/name, chip order) of one finished
    run: only the `show numbers` captures carry them — the daemon puts the
    tagged pool into that capture's sidecar header. The LAST capture wins:
    a fresh Gecko tree can answer the first walk short, so the settled
    second show is the census."""
    for sidecar_path in sorted(inj.art_dir.glob("debug/session-*/atspi-*.jsonl"), reverse=True):
        first = sidecar_path.read_text(encoding="utf-8").split("\n", 1)[0]
        try:
            head = json.loads(first)
        except json.JSONDecodeError:
            continue
        rows = head.get("tagged")
        if rows is not None:
            return rows
    return None


async def tagged(ctx, phrases: list[str], hooks: list[str] | None = None) -> list[dict]:
    """Speak a show-numbers census (the caller's warm show/hide plus the
    settled show) and return its chip rows — the numbers the overlay gave
    the app's elements — or KitError when no capture tagged the pool.
    `hooks` are the caller's focus choreography: a census with no hooks
    walks whatever owns the seat, which is a posture nobody stated."""
    inj = await inject(ctx, phrases, hooks=hooks)
    rows = tagged_rows(inj)
    if rows is None:
        raise KitError(f"{inj.tag}: no atspi capture carried tagged chip rows")
    return rows


def chip_of(rows, **want) -> int | None:
    """The chip number whose tagged row matches every wanted field (role +
    name) — the name -> number lookup of the census."""
    for row in rows or []:
        if all(row.get(key) == value for key, value in want.items()):
            return int(row["num"])
    return None
