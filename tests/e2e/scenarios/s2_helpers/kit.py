"""s2_helpers/kit.py — shared plumbing for the S2 scenarios (a3, b10, b11).

What lives here, and why it is not in lib/:
  * event lookup + debug sidecar reading (the pulled-back debug dir layout
    is the harness contract; these are pure-local readers),
  * an AT-SPI node dump WITH cap/app/budget knobs — lib/probes.py's
    atspi_dump is frozen at the bench probe's defaults (3000 nodes/app),
    and a3's 4-tab Firefox tree is far beyond that cap, so counting rows
    for "only the visible one fired" needs a raised cap (lib gap, worked
    around in the scenario side per the contract),
  * the seat0 lock/unlock dance formalized from scripts/e2e_replay.py
    (b11's finally-path must always leave the desktop unlocked),
  * a direct window-id activator — lib/fixture.py's focus_window takes a
    title regex, which cannot tell apart two Firefox windows carrying the
    SAME title (a3's post-navigation state), so a3 activates by id.

Stdlib only; every guest touch goes through the passed Guest handle.
"""
from __future__ import annotations

import json
import shlex
import time
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]  # s2_helpers -> scenarios -> e2e -> tests -> repo


# -- normalization + event rows ----------------------------------------------

def norm(text: object) -> str:
    """Same match space as grammar.normalize: NFKC, casefold, punctuation
    -> space, whitespace collapsed."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    spaced = [" " if unicodedata.category(c).startswith("P") else c
              for c in folded]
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
    """The LAST event row with this g and ev kind ("deliver"/"atspi")."""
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
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines()
             if ln.strip()]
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
    out = []
    for r in header.get("frames") or []:
        out.append({"name": r.get("name"), "walked": r.get("walked"),
                    "reason": r.get("reason"), "title": r.get("title"),
                    "document": r.get("document"),
                    "states": r.get("states")})
    return out


# -- AT-SPI dumps with a raised cap (lib/probes.py is frozen at 3000) --------

def firefox_dump(g, remote_path: str, local_path: Path,
                 app_re: str = "firefox", cap: int = 20000,
                 budget: float = 90.0) -> list[dict]:
    """tests/bench/probe_atspi.py --dump-nodes in the guest (system python3 —
    pyatspi lives there, same rule as lib/probes.py's atspi_dump), with
    --app/--cap/--budget set so a 4-tab Firefox tree is dumped WHOLE:
    counting per-tab link rows is only sound when nothing truncated.
    Runs the bench probe exactly as probes.atspi_dump does, plus the three
    knobs; returns the parsed rows and writes them (JSONL text as-is) to
    local_path. Raises RuntimeError naming the failing step."""
    g.put(REPO / "tests" / "bench" / "probe_atspi.py", "~/voicectl/tests/bench/")
    remote = shlex.quote(remote_path)
    out = g.sh_try(f"{g.env_pre} cd ~/voicectl && python3 "
                   f"tests/bench/probe_atspi.py --dump-nodes {remote} "
                   f"--app {shlex.quote(app_re)} --cap {int(cap)} "
                   f"--budget {float(budget)}",
                   timeout=int(budget) + 120)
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
        raise RuntimeError("probe_atspi dump wrote no rows "
                           "(accessibility tree absent or --app matched "
                           "nothing)")
    return rows


def count_rows(rows: list[dict], role: str, name: str,
               frame_part: str = "") -> int:
    """Dump rows with this exact role + name; frame_part (normalized
    substring, optional) filters the frame descriptor — one tab's tree is
    counted apart from another's by the window title in its frame field."""
    want_name, want_part = norm(name), norm(frame_part)
    n = 0
    for r in rows:
        if r.get("role") != role or norm(r.get("name", "")) != want_name:
            continue
        if want_part and want_part not in norm(r.get("frame", "")):
            continue
        n += 1
    return n


def count_page_tabs(rows: list[dict], name_prefix: str) -> int:
    """Firefox tab count as AT-SPI truth: `page tab` rows whose name starts
    with the page title (one per tab showing that page)."""
    want = norm(name_prefix)
    return sum(1 for r in rows if r.get("role") == "page tab"
               and norm(r.get("name", "")).startswith(want))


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
        result[wid] = {"desktop": w["desktop"], "pid": pid,
                       "title": w["title"]}
    return result


def activate_wid(g, wid: str, timeout_s: float = 10.0) -> bool:
    """Activate one window by id (kdotool, xdotool fallback) and GATE on
    KWin agreeing: poll `kdotool getactivewindow` until it names this id
    (Wayland prints the id as {uuid} — braces stripped before compare)."""
    # kdotool: no --sync on this build, braces are syntax; the xdotool
    # fallback keeps the --sync form for X11.
    s = str(wid)
    ka = s if s.startswith("{") else "{" + s + "}"
    g.sh_try(f"{g.env_pre} kdotool windowactivate {ka}")
    g.sh_try(f"{g.env_pre} xdotool windowactivate --sync {s}")
    want = str(wid).strip().strip("{}")
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        out = g.sh_try(f"{g.env_pre} kdotool getactivewindow")
        tok = out.strip().split("\n", 1)[0].strip().strip("{}")
        if tok and tok == want:
            return True
        time.sleep(0.5)
    return False


# -- the seat0 lock dance (pattern copied from scripts/e2e_replay.py) --------

_SEAT_SID = ("sid=$(loginctl list-sessions --no-legend | "
             "awk '$4==\"seat0\"{print $1}')")


def unlock_seat(g, qdbus_tool: str = "qdbus-qt6") -> None:
    """Unlock the graphical seat0 session, idempotent: sudo
    loginctl unlock-session + ksmserver SetLock false (both are the
    e2e_replay.unlock pattern; `auto` would name the SSH session, so the
    seat0 sid is resolved explicitly)."""
    g.sh_try(f"{_SEAT_SID}; sudo loginctl unlock-session $sid; true")
    g.sh_try(f"{g.env_pre} {qdbus_tool} org.kde.ksmserver /ScreenSaver "
             "org.kde.KScreensaverAdaptor.Screensaver.SetLock false; true")


def lock_seat(g) -> None:
    """Lock the seat0 session via logind (b11 part B: lock WITHOUT the
    voice lane, so the daemon's guard decision is observed clean)."""
    g.sh_try(f"{_SEAT_SID}; sudo loginctl lock-session $sid; true")


# -- result.json ------------------------------------------------------------

def write_result(art, payload: dict) -> Path:
    path = Path(art) / "result.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return path


def truncate(text, limit: int = 120) -> str:
    s = " ".join(str(text if text is not None else "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"
