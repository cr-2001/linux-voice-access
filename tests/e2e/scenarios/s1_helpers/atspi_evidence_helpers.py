"""s1_helpers/atspi_evidence_helpers.py — shared host-side kit for the
(a1_vs24_evidence) and (a2_resolver_corpus) scenarios.

Everything here is pure host Python (stdlib only): it parses the
`probe_atspi.py --dump-nodes` JSONL rows, mirrors the resolver's own
normalization (src/linux_voice_access/grammar.normalize, copied because the scenario
runs on the HOST venv and must not import the daemon stack), reads the
per-command AT-SPI sidecar the daemon writes into the debug session
(daemon._atspi_capture), turns page HTML into the page-guaranteed name set,
and renders/formats evidence rows for result.json.

No function here touches the guest; scenarios call ctx.probes/ctx.fixture.
"""

from __future__ import annotations

import json
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

#: the destructive-name blocklist of src/linux_voice_access/atspi.py (_DANGEROUS_WORDS,
# itself ported from tests/bench/probe_atspi.py DANGEROUS). Selection code in the
# scenarios MUST refuse to phrase a matching element as a click; the block
# mirrors atspi.py:76-77 word-for-word, so a name this kit lets through is a
# name the daemon would not refuse (and a REFUSED verdict in the events is
# then a genuine divergence, not a scenario bug).
DANGEROUS = re.compile(
    r"(?i)\b(delete|remove|empty trash|trash|quit|close|force|kill|format|"
    r"shutdown|restart|log ?out|erase|clear|discard|revert|cancel|empty)\b"
)

#: lowercase action spellings that activate something (atspi.ACTION_PREFERENCE
#: minus showmenu, plus Gecko's jump — a node offering none of these is not a
#: click candidate)
FIRE_ACTIONS = ("click", "press", "open", "select", "toggle", "jump", "check")


# -- normalization (mirrors src/linux_voice_access/grammar.py:normalize) ---------------


def norm(text: str) -> str:
    """Utterance or element name -> match key: NFKC, casefold, punctuation
    -> space, whitespace collapsed. Byte-for-byte the daemon's normalize, so
    a scenario that predicts a resolver match predicts the real one."""
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    spaced = [" " if unicodedata.category(c).startswith("P") else c for c in folded]
    return " ".join("".join(spaced).split())


def title_matches(a: str, b: str) -> bool:
    """Same-window test used by atspi._frame_title_matches_active_title: prefix equality of the
    SHORTER normalized string (AT-SPI truncates frame names to 48 chars)."""
    have, want = norm(a), norm(b)
    if not have or not want:
        return False
    short, long_ = (have, want) if len(have) <= len(want) else (want, have)
    return long_.startswith(short)


def frame_title(frame_field: str) -> str:
    """The window title inside a dump row's `frame` field
    ("window title|its states")."""
    return str(frame_field or "").split("|", 1)[0]


# -- dump parsing ------------------------------------------------------------


def parse_dump(text: str) -> list[dict]:
    """probe_atspi --dump-nodes JSONL -> list of row dicts
    ({app,frame,name,role,actions,states,path}); bad lines are skipped."""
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


def rows_for(
    rows: list[dict],
    app_re: str | None = None,
    frame_re: str | None = None,
    role: str | None = None,
    name: str | None = None,
) -> list[dict]:
    """Dump rows filtered by app regex (against row["app"]), frame-title
    regex (against the frame field's title part), exact role, exact name.
    name is compared EXACT first, then normalized — the dump keeps the
    toolkit's spelling, the resolver sees norm() of it."""
    out = []
    for r in rows:
        if app_re and not re.search(app_re, str(r.get("app", "")), re.I):
            continue
        if frame_re and not re.search(frame_re, frame_title(r.get("frame", "")), re.I):
            continue
        if role and r.get("role") != role:
            continue
        if name is not None and r.get("name") != name and norm(r.get("name", "")) != norm(name):
            continue
        out.append(r)
    return out


def row_states(row: dict) -> list[str]:
    return [str(s) for s in (row.get("states") or [])]


def row_actions(row: dict) -> list[str]:
    return [str(a) for a in (row.get("actions") or []) if str(a).strip()]


def has_fire_action(row: dict) -> bool:
    return any(a.lower() in FIRE_ACTIONS for a in row_actions(row))


def count_page_tabs(rows: list[dict], frame_title_re: str | None = None) -> int:
    """`page tab` rows in `rows` (optionally limited to one window by a
    regex over the frame field's title) — the KWin-agnostic Firefox tab
    count used as the multi-tab readiness gate."""
    tabs = [r for r in rows if r.get("role") == "page tab"]
    if frame_title_re:
        tabs = [r for r in tabs if re.search(frame_title_re, frame_title(r.get("frame", "")), re.I)]
    return len(tabs)


# -- page facts (host copies of tests/e2e/pages/*.html) ----------------------


class _LinkCollector(HTMLParser):
    """(text, href) for every non-empty <a>, in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._buf = []

    def handle_data(self, data):
        if self._href is not None:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._buf).split())
            if text:
                self.links.append({"text": text, "href": self._href})
            self._href = None


def page_links(html_path: Path) -> list[dict]:
    """[{text, href}] for the fixture page, document order."""
    parser = _LinkCollector()
    parser.feed(Path(html_path).read_text(encoding="utf-8"))
    return parser.links


def page_title(html_path: Path) -> str:
    """The <title> of a fixture page (same read lib/fixture.py does)."""
    m = re.search(
        r"<title[^>]*>(.*?)</title>", Path(html_path).read_text(encoding="utf-8"), re.S | re.I
    )
    if not m:
        raise ValueError(f"{html_path} carries no <title>")
    return " ".join(m.group(1).split())


# -- inject phrase -> g correlation ------------------------------------------


def deliver_tags(phrases: list[str]) -> list[str | None]:
    """Per input phrase, the debug `g` tag it will carry: "i<N>", 1-based
    over DELIVERED lines only (inject_main skips `#` and blank lines without
    counting them). None for a skipped line. Keep this as the single source
    of the expected table's g column — never hand-write the tags."""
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
    """The LAST event row with this g and ev kind ("deliver"/"atspi_trace").
    Last because a route may legitimately write more than one line and the
    final state is the one that answers the assertion."""
    hit = None
    for e in events:
        if e.get("ev") == ev and e.get("g") == g:
            hit = e
    return hit


def sidecar(art, inject_tag: str, event: dict):
    """Open the per-command AT-SPI node dump a debug run writes next to
    events.jsonl (daemon._atspi_capture; the atspi event's `file` field
    names it). Returns (header, node_rows, local_path); (None, None, None)
    when the event carries no file or the pulled copy is missing — the
    caller decides whether that is a finding.

    `header` is the sidecar's first line: {kind, identity, candidates,
    picked_frame, frames, docs, prune, gate, states_api, walked, nodes,
    truncated, ms, resolution, verdict, detail, ...} — the trace keys
    (frames / docs / truncated) the assertions read."""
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


def frames_of(header: dict) -> list[dict]:
    return header.get("frames") or []


def docs_of(header: dict) -> list[dict]:
    return header.get("docs") or []


# -- evidence rendering ------------------------------------------------------


def table_text(headers: list[str], rows: list[list]) -> str:
    """Fixed-width text table for result.json — the human-readable evidence
    table the acceptance artifact is made of."""
    cells = [[str(c) for c in headers]]
    cells += [[("" if c is None else str(c)) for c in row] for row in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    lines = []
    for ri, r in enumerate(cells):
        # one width per column, and every row carries exactly one cell per
        # header, so the two are the same length.
        joined = "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True))
        lines.append(joined.rstrip())
        if ri == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def write_result(art, payload: dict) -> Path:
    """Write <art>/result.json (summary every scenario owes) and return it."""
    path = Path(art) / "result.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def truncate(text, limit: int = 120) -> str:
    s = " ".join(str(text if text is not None else "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"
