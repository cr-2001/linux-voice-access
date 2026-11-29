"""s4_helpers.kit — host-side seams the a4/a5 scenarios need that
lib/probes.py does not expose. Nothing here edits or replaces the frozen
lib; it is scenario-local glue only.

What lives here and why the lib does not cover it:
  * run_probe() / list_apps(): run bench/probe_atspi.py in the guest with a
    CUSTOM --app regex, or take the raw a11y bus inventory (--list-apps,
    the bus_apps-style "'name'  children=N" lines the VS-62.4 card names).
    probes.atspi_dump hardcodes the default --app regex and only the
    --dump-nodes flag, so a non-default app (LibreWolf) never appears in
    what it returns.
  * wait_pgrep() / wait_no_window() / kill_and_wait(): process+window
    teardown gates using the bracket-pattern trick (libre[wW]olf). The
    sshd-executed shell running pgrep/pkill has the search word in its own
    command line; without the bracket class pkill -f kills its own session.
  * DepsLog: every install/ensure command and its outcome appended to
    <art>/deps.log as it happens (acceptance: installs are auditable).
"""
from __future__ import annotations

import ast
import json
import re
import shlex
import time
from pathlib import Path

GUEST_REPO = "/home/tester/voicectl"
PROBE = "bench/probe_atspi.py"


# -- artifacts ----------------------------------------------------------------

def write_result(art, payload: dict) -> Path:
    """Write <art>/result.json (the summary every scenario owes)."""
    path = Path(art) / "result.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return path


def parse_jsonl(text: str) -> list[dict]:
    """JSONL -> list of dict rows; blank/bad lines skipped silently."""
    rows: list[dict] = []
    for ln in str(text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_text(art, name: str, text: str) -> str:
    """Persist raw probe output next to the other artifacts; return path."""
    path = Path(art) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(text), encoding="utf-8")
    return str(path)


class DepsLog:
    """Append-only <art>/deps.log: one line per install/ensure step with
    command and outcome. Written eagerly so a mid-run crash keeps the log."""

    def __init__(self, art) -> None:
        self.path = Path(art) / "deps.log"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")

    def log(self, label: str, cmd: str, outcome: str) -> str:
        line = (f"[{time.strftime('%H:%M:%S')}] {label}: {cmd}\n"
                f"    -> {' '.join(str(outcome).split())[:300]}\n")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
        return line.strip()


def ensure_dep(ctx, dlog: DepsLog, label: str, check: str, install: str,
               timeout: int) -> str:
    """Idempotent guest dep step (a4/a5): `check` exit 0 means already
    satisfied (fast no-op path); otherwise run `install` (long timeout,
    allowed to fail — the outcome string tells the caller), re-check, and
    return "present" | "installed" | "FAILED: ...". Every command and its
    outcome goes to deps.log (acceptance: installs are auditable)."""
    g = ctx.g
    if not g.sh_try(check, timeout=120).startswith("ERR"):
        dlog.log(label, check, "already satisfied — no-op")
        return "present"
    ctx.log(f"{label}: not present — running install (timeout {timeout} s)")
    out = g.sh_try(install, timeout=timeout)
    dlog.log(label, install,
             out if out.startswith("ERR") else "install ran: "
             + (out.strip() or "(no output)"))
    recheck = g.sh_try(check, timeout=120)
    if recheck.startswith("ERR"):
        dlog.log(label, check, recheck)
        return f"FAILED: install did not satisfy the check: {recheck[:200]}"
    return "installed"


# -- in-guest probe_atspi runs --------------------------------------------------

def list_apps(g, timeout: int = 120) -> str:
    """Raw probe_atspi --list-apps output: one
    "'<app node name>'  children=N" line per app on the a11y bus.
    Returns the guest's "ERR ..." string on failure (caller names the
    step); never raises."""
    return g.sh_try(f"{g.env_pre} cd {GUEST_REPO} && "
                    f"python3 {PROBE} --list-apps", timeout=timeout)


def parse_bus_apps(text: str) -> list[dict]:
    """--list-apps lines -> [{name, children}]. The probe prints
    repr(name), so parse the name token with literal_eval; malformed
    lines are dropped (a bus row we cannot read is logged by the caller
    from the raw text anyway)."""
    rows: list[dict] = []
    for ln in str(text or "").splitlines():
        m = re.match(r"^(.*?)\s+children=(\d+)$", ln.strip())
        if not m:
            continue
        try:
            name = ast.literal_eval(m.group(1))
        except (ValueError, SyntaxError):
            name = m.group(1).strip().strip("'\"")
        rows.append({"name": str(name), "children": int(m.group(2))})
    return rows


def run_probe(g, args: list[str], timeout: int = 240) -> str:
    """bench/probe_atspi.py in the guest with custom flags (system python3,
    desktop env, like probes.atspi_dump). sh_try semantics: failure comes
    back as an 'ERR ...' string, so a probe that exits nonzero (e.g. "no
    bus apps matched") still yields its stdout for parsing."""
    joined = " ".join(shlex.quote(a) for a in args)
    return g.sh_try(f"{g.env_pre} cd {GUEST_REPO} && "
                    f"python3 {PROBE} {joined}", timeout=timeout)


def probe_header(stdout: str) -> dict:
    """The probe's diagnostic banner: backend/python/apps-on-bus line, the
    env flag line, the flag-gated-processes line."""
    out: dict = {}
    for ln in str(stdout or "").splitlines():
        if ln.startswith("# probe_atspi"):
            out["banner"] = ln.strip()
        elif ln.startswith("env:"):
            out["env_flags"] = ln[4:].strip()
        elif ln.startswith("flag-gated processes:"):
            out["flag_gated"] = ln.split(":", 1)[1].strip()
    return out


def probe_app_sections(stdout: str) -> dict[str, dict]:
    """Parse probe_atspi's per-app blocks (=== NAME === ... ) into
    {name: {windows, window_roles, menu_bar, warn[]}}. 'windows' is the
    frame count the probe counted directly from the app node's children."""
    apps: dict[str, dict] = {}
    cur: dict | None = None
    for ln in str(stdout or "").splitlines():
        m = re.match(r"^=== (.+) ===$", ln)
        if m:
            cur = {"windows": None, "window_roles": "", "menu_bar": "",
                   "warn": []}
            apps[m.group(1)] = cur
            continue
        if cur is None:
            continue
        m = re.match(r"^\s*windows: (\d+) \((.*?)\)\s+menu bar: (.*)$", ln)
        if m:
            cur["windows"] = int(m.group(1))
            cur["window_roles"] = m.group(2)
            cur["menu_bar"] = m.group(3).strip()
        elif ln.strip().startswith("WARNING:"):
            cur["warn"].append(ln.strip())
    return apps


# -- process / window teardown ---------------------------------------------------

def wait_pgrep(g, pattern: str, want_gone: bool = True, timeout: int = 20,
               interval: float = 2.0) -> bool:
    """Poll `pgrep -f <pattern>` until the match set flips the wanted way.
    pattern MUST use the bracket trick (transmissio[n], libre[wW]olf) so the
    ssh shell running pgrep does not match itself."""
    deadline = time.monotonic() + timeout
    while True:
        alive = not g.sh_try(f"pgrep -f {shlex.quote(pattern)}",
                             timeout=30).startswith("ERR")
        if alive != want_gone:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def wait_no_window(g, title_regex: str, timeout: int = 15,
                   interval: float = 2.0) -> bool:
    """True once no window title matches title_regex (probes.windows —
    kdotool/KWin, both stacks; wmctrl is X11-only, breaker fix 2026-11-29)."""
    from lib import probes
    deadline = time.monotonic() + timeout
    while True:
        if not any(re.search(title_regex, w["title"])
                   for w in probes.windows(g).values()):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def kill_and_wait(g, proc_pattern: str, title_regex: str,
                  timeout: int = 25) -> dict:
    """pkill -f (SIGTERM, then SIGKILL if needed) + both gates: process
    gone and matching window gone. Returns the evidence dict; the caller
    decides whether a False is a failure or a finding."""
    g.sh_try(f"pkill -f {shlex.quote(proc_pattern)}", timeout=30)
    gone = wait_pgrep(g, proc_pattern, True, timeout)
    if not gone:
        g.sh_try(f"pkill -9 -f {shlex.quote(proc_pattern)}", timeout=30)
        gone = wait_pgrep(g, proc_pattern, True, 10)
    win_gone = wait_no_window(g, title_regex, timeout=15)
    from lib import probes
    leftover = [w["title"] for w in probes.windows(g).values()
                if re.search(title_regex, w["title"])]
    return {"process_gone": gone, "window_gone": win_gone,
            "leftover_windows": leftover}


def filtered_environ(g, proc_pattern: str, key_re: str) -> list[str] | None:
    """The first matching process's /proc/<pid>/environ lines whose KEY
    matches key_re — the evidence that an env override really landed INSIDE
    a flatpak sandbox (vs. only on the host command line). None when the
    process or its environ is unreadable."""
    out = g.sh_try(
        f"tr '\\0' '\\n' < /proc/$(pgrep -f {shlex.quote(proc_pattern)} | "
        "head -1)/environ", timeout=30)
    if out.startswith("ERR"):
        return None
    return sorted(ln for ln in out.splitlines() if re.search(key_re, ln))


def node_rects(g, app_re: str, label: str, tag: str,
               timeout: int = 150) -> tuple[list[dict], str]:
    """Run the in-guest AT-SPI rect emitter (s4_helpers/node_rects.py) for
    one app; returns (rows, helper stdout). The A6 kit primitive: every
    frame/interactive node of the app with its absolute on-screen
    rectangle, for pixel-agnostic layout assertions."""
    remote = f"/home/tester/e2e-rects-{label}-{tag}.jsonl"
    script = f"{GUEST_REPO}/tests/e2e/scenarios/s4_helpers/node_rects.py"
    out = g.sh_try(
        f"{g.env_pre} python3 {script} --app {shlex.quote(app_re)} "
        f"--label {shlex.quote(label)} --out {shlex.quote(remote)} "
        "--settle 30", timeout=timeout)
    if out.startswith("ERR"):
        return [], out
    text = g.sh_try(f"cat {shlex.quote(remote)}", timeout=30)
    if text.startswith("ERR"):
        return [], out + "\n" + text
    return parse_jsonl(text), out
