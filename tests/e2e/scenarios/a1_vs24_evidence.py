#!/usr/bin/env python3
"""Live-acceptance evidence: AT-SPI click/focus on a real desktop.

Canonical state (fixture order, stated explicitly — each call is a gate):
  1. fixture.close_all()                     — clean slate
  2. fixture.firefox_page(long-article.html) — the named-widget page
  3. fixture.konsole_tabs(2, "") — a Qt app on the bus
  4. fixture.transmission()                  — a GTK app with toolbar toggles

Method: dump the AT-SPI surface BEFORE (probe_atspi --dump-nodes), pick the
click/focus phrases PROGRAMMATICALLY from that dump (only the four page link
names and "Subscribe Newsletter" are hardcoded because the page guarantees
them; the Notes entry and the Transmission toggle are selected by role +
unique name from the dump itself), deliver them in as few inject calls as
the focus-per-app rule allows (one per app: the daemon walks the FOCUSED
app's tree, and ctx.inject blocks, so focus cannot change mid-inject), dump
AFTER, and assert per phrase:

    deliver event route=command (action atspi, expected target)
  + atspi event verdict per the expected table
    (click -> FIRED | focus on -> ONE | what can I click -> ONE + listing)
  + an OS-level effect: title change after the navigating link click
    (windows() shows the fixture page's own title for article2.html),
    a focused state or no-crash evidence for focus/click rows, a listing
    count for the list rows, and a state diff row when the toggle moved.

A REFUSED verdict on a selected (blocklist-safe) name, a deliver line with
an error, a walk whose app/picked_frame names the wrong window, or a
fire while the expected window was not the walked one is a FINDING: it is
written into result.json AND fails the named step — never a silent pass.

result.json carries the per-phrase evidence table (machine rows + the same
table as fixed-width text) plus the before/after dump paths: that is the
bench artifact material for (tests/bench/results/atspi-vm-<date>.md is
assembled by the main session from this file's output).

Exit 0 = every phrase did what the expected table said.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s1_helpers import atspi_evidence_helpers as kit
else:
    from .s1_helpers import atspi_evidence_helpers as kit

PAGES = Path(__file__).resolve().parents[1] / "pages"
GUEST_PAGES = "/home/tester/linux_voice_access/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"
GUEST_TMP = "/home/tester/e2e-a1"  # absolute: probes.atspi_dump shlex-quotes
# the remote path, so "~/" would not expand

#: the names the fixture page guarantees (tests/e2e/pages/long-article.html);
#: every OTHER name this scenario speaks is read from the before-dump
BUTTON_NAME = "Subscribe Newsletter"


def run(ctx) -> int:
    art = ctx.art
    findings: list[str] = []
    notes: list[str] = []
    evidence: list[dict] = []
    result = {
        "scenario": "a1_vs24_evidence",
        "fixture_order": [
            "close_all",
            "firefox_page(long-article)",
            "konsole_tabs(2)",
            "transmission()",
        ],
        "groups": [],
        "evidence": evidence,
        "findings": findings,
        "notes": notes,
        "dumps": {},
        "screenshots": [],
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    # -- fixture -------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.firefox_page(LONG_URL)
        ctx.fixture.konsole_tabs(2, "VS-24")
        ctx.fixture.transmission()
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a1/fixture: fixture state never formed: {e}")
        return finish(1)

    alpha_title = kit.page_title(PAGES / "long-article.html")
    beta_title = kit.page_title(PAGES / "article2.html")
    try:
        base_windows = ctx.probes.windows(ctx.g)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a1/baseline-windows: wmctrl unreadable: {e}")
        return finish(1)

    def win_with(pattern: str) -> tuple[str, str] | None:
        for wid, w in base_windows.items():
            if re.search(pattern, w["title"], re.I):
                return wid, w["title"]
        return None

    fx_base = win_with(re.escape(alpha_title))
    tx_base = win_with(r"(?i)transmission")
    ks_base = win_with(r"(?i)konsole")
    if not fx_base or not tx_base or not ks_base:
        ctx.fail(
            f"a1/baseline-windows: expected firefox({alpha_title!r}), "
            f"transmission and konsole windows, got "
            f"{sorted(w['title'] for w in base_windows.values())}"
        )
        return finish(1)
    fx_wid = fx_base[0]

    # -- BEFORE dump -----------------------------------------------------------
    try:
        before_text = ctx.probes.atspi_dump(
            ctx.g, f"{GUEST_TMP}-before.jsonl", art / "dump-before.jsonl"
        )
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a1/dump-before: before-state node dump failed: {e}")
        return finish(1)
    before_rows = kit.parse_dump(before_text)
    result["dumps"]["before"] = str(art / "dump-before.jsonl")
    ctx.log(f"dump-before: {len(before_rows)} interactive node(s)")

    # -- expected table, built from the dump -----------------------------------
    fx_frame = re.escape(kit.norm(alpha_title))
    fx_rows = kit.rows_for(before_rows, app_re=r"firefox", frame_re=fx_frame)
    if not fx_rows:
        ctx.fail(
            "a1/select: the before-dump shows no interactive nodes on "
            f"the {alpha_title!r} window — the accessibility tree for "
            "Firefox never formed (relaunch note: bench/ATSPI-PROBE.md §1)"
        )
        return finish(1)

    groups: list[dict] = []  # per inject call: tag, app, phrases, rows

    # Firefox group: page links (data-driven from the page HTML), the one
    # entry on the page, the guaranteed button, the list verb, and — last —
    # exactly ONE navigating link so the title-change effect is observable.
    fx_phrases: list[str] = []
    fx_expect: list[dict] = []
    skipped: list[str] = []

    def pick(
        name: str,
        role: str,
        verb: str,
        phrase: str,
        effect: dict,
        target: str = "click",
        cmd_raw: str = "click",
    ) -> bool:
        """Select one element by exact role+name on the Alpha frame: unique
        (or duplicated only in name+role, which resolve() de-duplicates) and
        not blocklisted. False = not selectable; caller already logged why."""
        rows = kit.rows_for(fx_rows, role=role, name=name)
        if not rows:
            skipped.append(f"{verb} {name!r}: role {role!r} not in dump")
            return False
        if kit.DANGEROUS.search(name):
            findings.append(
                f"selection refused {name!r}: destructive blocklist name (never phrased as a click)"
            )
            return False
        if verb == "click" and not all(kit.has_fire_action(r) for r in rows):
            skipped.append(f"click {name!r}: rows expose no fireable action")
            return False
        roles = {r.get("role") for r in rows}
        if len(roles) > 1:
            skipped.append(
                f"{verb} {name!r}: {len(roles)} roles share the "
                f"name ({sorted(roles)}) — ambiguous by design"
            )
            return False
        fx_phrases.append(phrase)
        fx_expect.append(
            {
                "phrase": phrase,
                "expect_verdict": {"click": "FIRED", "focus": "ONE", "list": "ONE"}[verb],
                "target": target,
                "cmd_raw": cmd_raw,
                "effect": effect,
                "dump_rows": len(rows),
                "dump_path": kit.truncate(rows[0].get("path", "")),
            }
        )
        return True

    links = kit.page_links(PAGES / "long-article.html")
    nav_candidates: list[tuple[str, str]] = []
    for link in links:
        name, href = link["text"], link["href"]
        if href.startswith("#"):
            pick(
                name,
                "link",
                "click",
                f"click {name}",
                {
                    "kind": "fired_noop",
                    "why": "in-page anchor: no title change expected; FIRED "
                    "verdict + surviving tree is the effect",
                },
            )
        else:
            rows = kit.rows_for(fx_rows, role="link", name=name)
            if rows:
                nav_candidates.append((name, href))
            else:
                skipped.append(f"click {name!r}: role link not in dump")
    entry_rows = kit.rows_for(fx_rows, role="entry")
    if len(entry_rows) == 1:
        entry_name = str(entry_rows[0].get("name", "")).strip()
        if entry_name and not kit.DANGEROUS.search(entry_name):
            pick(
                entry_name,
                "entry",
                "focus",
                f"focus on {entry_name}",
                {"kind": "focus_state"},
                "focus",
                "focus on",
            )
        else:
            findings.append(f"selection refused entry {entry_name!r}: destructive blocklist name")
    elif not entry_rows:
        skipped.append("focus on <entry>: no entry node in the dump")
    else:
        names = sorted({r.get("name", "") for r in entry_rows})
        skipped.append(
            f"focus on <entry>: {len(entry_rows)} entry nodes ({names}) — not unique, not spoken"
        )
    pick(
        BUTTON_NAME,
        "push button",
        "click",
        f"click {BUTTON_NAME}",
        {
            "kind": "fired_noop",
            "why": "button has no handler: no state change expected; FIRED "
            "verdict + surviving tree is the effect",
        },
    )
    fx_phrases.append("what can I click")
    fx_expect.append(
        {
            "phrase": "what can I click",
            "expect_verdict": "ONE",
            "target": "list",
            "cmd_raw": "what can I click",
            "effect": {"kind": "listing"},
            "dump_path": "n/a",
        }
    )
    if nav_candidates:
        nav_name = nav_candidates[-1][0]  # document order; last one clicked
        pick(
            nav_name,
            "link",
            "click",
            f"click {nav_name}",
            {"kind": "title_change", "to": beta_title, "wid": fx_wid},
        )
        for other, _href in nav_candidates[:-1]:
            skipped.append(
                f"click {other!r}: not delivered — it would also "
                "navigate and unseat the page the earlier "
                "phrases are asserted against"
            )
    else:
        findings.append(
            "no navigating page link was present in the dump — "
            "the title-change link effect cannot be evidenced"
        )
    groups.append(
        {
            "app": "firefox",
            "phrases": fx_phrases,
            "expect": fx_expect,
            "expected_app_hint": "firefox",
            "titles": (alpha_title, beta_title),
        }
    )
    notes.extend(skipped)
    ctx.log(f"firefox group: {len(fx_phrases)} phrase(s); skipped: {skipped or 'none'}")

    # Transmission group (GTK): one dump-selected toolbar toggle + the list verb.
    tx_rows = kit.rows_for(before_rows, app_re=r"transmission")
    tx_phrases: list[str] = []
    tx_expect: list[dict] = []
    tx_click_name: str | None = None
    by_name: dict[str, list[dict]] = {}
    for r in tx_rows:
        if r.get("role") == "toggle button" and str(r.get("name", "")).strip():
            by_name.setdefault(r["name"], []).append(r)
    safe = {
        n: rs
        for n, rs in by_name.items()
        if not kit.DANGEROUS.search(n) and all(kit.has_fire_action(x) for x in rs)
    }
    if safe:
        # deterministic pick among unique-named toggles: first by name
        tx_click_name = (
            sorted(n for n, rs in safe.items() if len(rs) == 1)[0]
            if any(len(rs) == 1 for rs in safe.values())
            else None
        )
        if tx_click_name is None:
            findings.append(
                "transmission toggle buttons exist but no name "
                f"is unique: {sorted(safe)} — nothing clicked"
            )
    else:
        findings.append(
            "the before-dump shows no fireable 'toggle button' "
            "for transmission — GTK press evidence limited to "
            "the listing row"
        )
    if tx_click_name:
        tx_phrases.append(f"click {tx_click_name}")
        tx_expect.append(
            {
                "phrase": f"click {tx_click_name}",
                "expect_verdict": "FIRED",
                "target": "click",
                "cmd_raw": "click",
                "effect": {
                    "kind": "toggle_state",
                    "name": tx_click_name,
                    "why": "the dump records only "
                    "active/focused/showing/visible, "
                    "so a pressed flip may be "
                    "invisible; changed-row diff or "
                    "no-crash is the effect",
                },
                "dump_path": kit.truncate(safe[tx_click_name][0].get("path", "")),
            }
        )
    tx_phrases.append("what can I click")
    tx_expect.append(
        {
            "phrase": "what can I click",
            "expect_verdict": "ONE",
            "target": "list",
            "cmd_raw": "what can I click",
            "effect": {"kind": "listing"},
            "dump_path": "n/a",
        }
    )
    groups.append(
        {
            "app": "transmission",
            "phrases": tx_phrases,
            "expect": tx_expect,
            "expected_app_hint": "transmission",
            "titles": (tx_base[1],),
        }
    )

    # Konsole group (Qt): the list verb — a Qt tree answered by name.
    groups.append(
        {
            "app": "konsole",
            "phrases": ["what can I click"],
            "expect": [
                {
                    "phrase": "what can I click",
                    "expect_verdict": "ONE",
                    "target": "list",
                    "cmd_raw": "what can I click",
                    "effect": {"kind": "listing"},
                    "dump_path": "n/a",
                }
            ],
            "expected_app_hint": "konsole",
            "titles": (ks_base[1],),
        }
    )

    # -- deliver (one inject per app; focus first, inject blocks) -------------
    focus_patterns = {
        "firefox": re.escape(alpha_title),
        "transmission": r"(?i)transmission",
        "konsole": r"(?i)konsole",
    }
    inject_seq = 0
    deliverable = [g for g in groups if g["phrases"]]
    for grp in deliverable:
        try:
            ctx.fixture.focus_window(focus_patterns[grp["app"]])
        except ctx.probes.ProbeError as e:
            ctx.fail(
                f"a1/focus-{grp['app']}: could not focus the "
                f"{grp['app']} window before injecting: {e}"
            )
            continue
        inject_seq += 1
        tag = f"inject-{inject_seq}"
        grp["tag"] = tag
        grp["events"] = ctx.inject(grp["phrases"])
        try:
            shot = art / f"after-{grp['app']}.png"
            ctx.probes.screenshot(ctx.g, shot)
            result["screenshots"].append(str(shot))
        except ctx.probes.ProbeError as e:
            findings.append(f"screenshot after {tag} failed: {kit.truncate(e)}")

    # -- AFTER state -----------------------------------------------------------
    # Poll for the navigating click's page load (the click landed inside the
    # last inject; the render may still be in flight); 1 s polls, cap 15 s.
    def live_windows() -> dict:
        try:
            return ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a1/after-windows: wmctrl unreadable: {e}")
            return {}

    deadline = time.monotonic() + 15.0
    while True:
        after_windows = live_windows()
        t = (after_windows.get(fx_wid) or {}).get("title", "")
        if beta_title in t or time.monotonic() >= deadline:
            break
        time.sleep(1.0)
    after_windows = live_windows()
    after_text = ""
    after_rows: list[dict] = []
    try:
        after_text = ctx.probes.atspi_dump(
            ctx.g, f"{GUEST_TMP}-after.jsonl", art / "dump-after.jsonl"
        )
        after_rows = kit.parse_dump(after_text)
        result["dumps"]["after"] = str(art / "dump-after.jsonl")
    except ctx.probes.ProbeError as e:
        findings.append(
            f"after-state dump failed ({kit.truncate(e)}); "
            "state-change effects fall back to window evidence"
        )
    diff = None
    if after_text:
        try:
            diff = ctx.probes.diff_nodes(before_text, after_text)
        except Exception as e:  # pure-python helper; defensive, never fatal
            findings.append(f"diff_nodes failed: {kit.truncate(e)}")

    # -- assertions per phrase ---------------------------------------------------
    seen_apps: dict[str, set] = {}
    for grp in deliverable:
        if "events" not in grp:
            continue
        tags = kit.deliver_tags(grp["phrases"])
        # deliver_tags returns one tag per phrase and every group appends its
        # expect row together with its phrase, so the two are the same length.
        for row, gtag in zip(grp["expect"], tags, strict=True):
            ev = _judge(ctx, grp, row, gtag, findings, after_windows, after_rows, diff, seen_apps)
            evidence.append(ev)

    # identity groups must name distinct apps (a shared app string across two
    # groups means the walk could not have left one window — wrong window)
    finals = {g["app"]: seen_apps.get(g["app"], set()) for g in deliverable}
    named = {k: next(iter(v)) for k, v in finals.items() if len(v) == 1}
    if len(set(named.values())) > 1:
        notes.append(f"focused-app identities: {named}")
    dupes = {}
    for app, val in named.items():
        dupes.setdefault(val.lower(), []).append(app)
    for val, apps in dupes.items():
        if len(apps) > 1:
            msg = (
                f"wrong-window risk FINDING: the atspi events for "
                f"{' and '.join(apps)} report the same focused app "
                f"{val!r} — one of those fires cannot have walked its own "
                "window"
            )
            findings.append(msg)
            ctx.fail(f"a1/identity-collision: {msg}")

    # -- evidence table + result -------------------------------------------------
    headers = [
        "g",
        "app",
        "phrase",
        "route",
        "verdict",
        "expect",
        "walked",
        "nodes",
        "ms",
        "trunc",
        "effect",
        "status",
    ]
    rows = [
        [
            e["g"],
            e["app"],
            kit.truncate(e["phrase"], 40),
            e["route"],
            e["atspi_verdict"],
            e["expect_verdict"],
            e.get("walked"),
            e.get("nodes"),
            e.get("ms"),
            e.get("truncated"),
            kit.truncate(e["effect_result"], 60),
            e["status"],
        ]
        for e in evidence
    ]
    result["evidence_table"] = kit.table_text(headers, rows)
    ctx.log("evidence table:\n" + result["evidence_table"])
    rc = 0 if not ctx.failed_steps else 1
    return finish(rc)


def _judge(
    ctx,
    grp: dict,
    row: dict,
    gtag: str | None,
    findings: list[str],
    after_windows: dict,
    after_rows: list,
    diff,
    seen_apps: dict,
) -> dict:
    """One phrase: assert deliver routing, atspi verdict, app identity,
    picked window and the OS effect; return the evidence row."""
    ev = {
        "g": gtag,
        "app": grp["app"],
        "phrase": row["phrase"],
        "expect_verdict": row["expect_verdict"],
        "target": row["target"],
        "status": "PASS",
        "effect_result": "",
        "route": None,
        "atspi_verdict": None,
    }
    problems: list[str] = []
    events = grp["events"]

    def fail(msg: str) -> None:
        nonlocal problems
        ev["status"] = "FAIL"
        problems.append(msg)

    de = kit.event_for(events, gtag, "deliver") if gtag else None
    ae = kit.event_for(events, gtag, "atspi") if gtag else None
    if de is None:
        fail(f"no deliver event for {gtag}")
    else:
        ev["route"] = de.get("route")
        if de.get("route") != "command":
            fail(f"expected route=command, got route={de.get('route')!r}")
        if de.get("action") != "atspi":
            fail(f"expected action=atspi, got {de.get('action')!r}")
        if de.get("target") != row["target"]:
            fail(f"expected target={row['target']!r}, got {de.get('target')!r}")
        if de.get("cmd") != row["cmd_raw"]:
            fail(f"expected cmd={row['cmd_raw']!r}, got {de.get('cmd')!r}")
        if de.get("error"):
            fail(f"command errored: {kit.truncate(de.get('error'))}")
    if ae is None:
        fail(f"no atspi event for {gtag} (debug capture lost the decision)")
    else:
        ev["atspi_verdict"] = ae.get("verdict")
        ev["detail"] = kit.truncate(ae.get("detail"), 100)
        ev["walked"] = ae.get("walked")
        ev["nodes"] = ae.get("nodes")
        ev["ms"] = ae.get("ms")
        ev["truncated"] = ae.get("truncated")
        ev["file"] = ae.get("file")
        if ae.get("verdict") != row["expect_verdict"]:
            if ae.get("verdict") == "REFUSED":
                msg = (
                    f"REFUSED on selected name {row['phrase']!r}: the "
                    "blocklist refused a name the scenario vetted — "
                    "divergence, not a pass"
                )
                findings.append(msg)
            fail(
                f"expected verdict {row['expect_verdict']}, got "
                f"{ae.get('verdict')!r} (detail: {kit.truncate(ae.get('detail'))})"
            )
        if ae.get("truncated"):
            findings.append(
                f"{grp['app']}/{row['phrase']!r}: walk was "
                "truncated (node cap or budget cut it) — the "
                "click still answered, but the tree was partial"
            )
        app_val = str(ae.get("app") or "")
        if not app_val:
            fail("atspi event carries no focused app identity")
        else:
            seen_apps.setdefault(grp["app"], set()).add(app_val)
        # OS effect
        kind = row["effect"]["kind"]
        if kind == "title_change":
            title = (after_windows.get(row["effect"]["wid"]) or {}).get("title", "")
            if row["effect"]["to"] in title:
                ev["effect_result"] = f"window title now {title!r}"
            else:
                fail(
                    f"title_change: expected the firefox window to show "
                    f"{row['effect']['to']!r} after the navigating click, "
                    f"got {title!r}"
                )
        elif kind == "listing":
            m = re.search(r"listed (\d+)", str(ae.get("detail") or ""))
            if m and int(m.group(1)) > 0:
                ev["effect_result"] = f"candidate list logged: {kit.truncate(ae.get('detail'))}"
            else:
                fail(
                    f"listing: expected 'listed N' with N>0, got {kit.truncate(ae.get('detail'))!r}"
                )
        elif kind == "focus_state":
            name = row["phrase"].removeprefix("focus on ").strip()
            hits = [
                r
                for r in after_rows
                if r.get("app", "").lower() == grp["app"]
                and kit.norm(r.get("name", "")) == kit.norm(name)
            ]
            focused = [r for r in hits if "focused" in kit.row_states(r)]
            if focused:
                ev["effect_result"] = f"{name!r} rows carry focused in states"
            elif hits:
                findings.append(
                    f"focus on {name!r}: verdict was {ae.get('verdict')!r} "
                    "but the after-dump shows no focused state on the entry "
                    "(no-crash evidence kept; toolkit may not expose FOCUSED "
                    "here)"
                )
                ev["effect_result"] = "no focused state in dump (finding)"
            else:
                findings.append(f"focus on {name!r}: entry absent from the after-dump entirely")
                ev["effect_result"] = "entry missing from after-dump"
        elif kind == "toggle_state":
            moved = []
            if diff:
                moved = [
                    c
                    for c in diff.get("changed", [])
                    if kit.norm((c.get("row") or {}).get("name", ""))
                    == kit.norm(row["effect"]["name"])
                ]
            if moved:
                ev["effect_result"] = f"state diff: {kit.truncate(moved[0])}"
            else:
                ev["effect_result"] = (
                    "no state diff (recorded states are active/focused/showing/visible only)"
                )
        else:  # fired_noop
            win = any(grp["app"] in str(w.get("title", "")).lower() for w in after_windows.values())
            alive = any(str(r.get("app", "")).lower() == grp["app"] for r in after_rows)
            if not win and after_windows:
                ev["effect_result"] = "window missing after — crash?"
                fail(
                    f"after {row['phrase']!r} the {grp['app']} window is "
                    "gone from wmctrl (crash or close side effect)"
                )
            elif after_rows and not alive:
                ev["effect_result"] = "tree missing after — crash?"
                fail(
                    f"after {row['phrase']!r} the {grp['app']} app exposes "
                    "no nodes on the accessibility bus (crash?)"
                )
            elif alive and win:
                ev["effect_result"] = "fired, app + window intact after"
            else:  # after-dump never landed: window-only evidence
                ev["effect_result"] = "fired; after-dump unavailable"
                findings.append(
                    f"{grp['app']}/{row['phrase']!r}: no-crash "
                    "evidence limited to the window list (the "
                    "after-dump failed)"
                )
        # picked-window check on fired clicks (rule read from the sidecar)
        if ae.get("verdict") == "FIRED" and ae.get("file"):
            header, _rows, _p = kit.sidecar(ctx.art, grp["tag"], ae)
            if header is None:
                findings.append(
                    f"{row['phrase']!r}: sidecar "
                    f"{ae.get('file')!r} not found in the pulled "
                    "debug dir"
                )
            else:
                picked = str(header.get("picked_frame") or "")
                if picked:
                    titles = grp.get("titles") or ()
                    if not any(kit.title_matches(picked, t) for t in titles):
                        msg = (
                            f"wrong-window FINDING: {row['phrase']!r} "
                            f"fired with picked_frame {picked!r}, which "
                            f"names none of {list(titles)}"
                        )
                        findings.append(msg)
                        fail(msg)
                    else:
                        ev["effect_result"] += f" | picked_frame {kit.truncate(picked, 48)}"
    if problems:
        for p in problems:
            ctx.fail(f"a1/{grp['app']}/{row['phrase']}: {p}")
    return ev
