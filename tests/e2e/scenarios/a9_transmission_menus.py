#!/usr/bin/env python3
"""Bug-repro: "cannot click menu items in
transmission" — closed-menu click, open, re-walk, re-click.

The bug, as the a5 matrix measured it (F43 wayland guest,
transmission-gtk 4.1.4): all 5 menu-bar items (File/Edit/Torrent/View/Help,
role "menu item", states showing+visible) expose the Action INTERFACE with
ZERO verbs, so `click file` cannot even open the menu — and (guest run
17:29) no focus path either, so nothing the voice lane says opens it;
the items UNDER a closed menu are in the tree without showing/visible,
so the gate prunes them from the daemon pool, so `click <item>`
matches nothing. The lazy-realization signature to prove here: after
the menu IS opened, the same items carry actions and fire.

Passes (one app, serial, menus as the only variable):
  1. CLOSED state, read-only: `show numbers` (the production pool:
     sidecar rows + prune counters), a raw bench walk dump PINNED to the
     transmission app node via the probe's --app flag (an unscoped run
     walks probe_atspi's default regex and read plasmashell instead —
     and the s4_helpers/menu_matrix.py walk (per
     menu-bar item: name, role, states, has_action, action_count,
     action_names — reused from a5, it already emits exactly this).
  2. CLOSED menu, named clicks: derive a menu-bar label (File/Edit/...
     by name) AT RUNTIME from the pass-1 production pool (sidecar
     names, dump as fallback) and one item under it from the dump
     (no hardcoded item names; fallback phrase "open torrent" recorded
     when the dump names none), then deliver `click <label>` and
     `click <item>` — both are expected to NOT fire.
  3. OPEN-menu control: guest 17:29 measured the gap the
     memo states — NO voice route opens a GTK3 menu (the bar item exposes
     neither a fire action nor a focus path), so if pass 2's clicks left
     the menu closed the harness opens it with a SYNTHETIC KEYBOARD
     (not atspi, not voice): a dump-gated ladder alt+f / F10+Down
     (+Right to the sampled menu), the xdotool recipe first and the
     daemon's uinput channel as retry. Re-walk (realized items = open),
     deliver `click <item>` AGAIN and record the verdict difference;
     `escape` closes afterwards.

Fixture order (explicit; each call is a gate):
  1. fixture.close_all()          — clean slate
  2. fixture.transmission()       — launch + window gate (the a6 route)
  3. fixture.focus_window(...)    — the identity/active-title anchor
  4. ScreenSaver GetActive==false — the falsified-tree gate (VM-PLAYBOOK)
  teardown: kill_and_wait transmission (evidence kept in result.json)

PHRASES ARE DELIVERED (ctx.inject, production deliver() seam; results are
read ONLY from events.jsonl + the per-command atspi-*.jsonl sidecars, the
injector returns nothing): "show numbers", "click <label>",
"click <item>", "escape" — every one is a row in grammar/commands.toml's
atspi/keys lanes. The pass-3 menu open is deliberately NOT a phrase: the
voice lane has no mechanism for it (that is the memo's gap), so it is
synthetic keyboard input on the harness side.

PASS = the bug REPRODUCED: closed-menu named item resolves NONE, the menu
is observed OPEN in pass 3, and the same item fires (FIRED) then —
plus the captures on disk (raw dumps, matrix, sidecars, PNGs; kept on
failure too). This is a BUG-REPRO leg: PASS means is still live.
WHEN THE FIX LANDS, FLIP THE PASS GATE TO A REGRESSION LEG — the same
passes must then end with BOTH named clicks FIRED (and repro=false is the
expected, green outcome; keep the artifact shape so the flip is a
one-line condition change, not a rewrite).
"""

from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s1_helpers import atspi_evidence_helpers as kit
    from s4_helpers import kit as kit4
else:
    from .s1_helpers import atspi_evidence_helpers as kit
    from .s4_helpers import kit as kit4

APP_LABEL = "transmission"
BUS_RE = r"(?i)transmission"  # AT-SPI app-node name (a5's regex)
WM_RE = r"(?i)transmission"  # wmctrl title (a6's table)
PROC_RE = "transmissio[n]-gtk"  # bracket trick: never self-match
GUEST_TMP = "/home/tester/e2e-a9"  # absolute: no ~ in the quoted
# --dump-nodes / cat argv
MENU_MATRIX = f"{kit4.GUEST_REPO}/tests/e2e/scenarios/s4_helpers/menu_matrix.py"

#: the contract's fallback phrase when the pass-1 raw dump names no item
#: under the chosen menu bar label; the fallback itself is a recorded
#: fact in result.json (it changes what the closed-menu NONE proves).
FALLBACK_ITEM = "open torrent"

#: label pick order for the sampled menu; the first present one wins
#: (a5 saw File/Edit/Torrent/View/Help on transmission-gtk 4.1.4).
LABEL_PRIORITY = ("file", "edit", "view", "torrent", "help")

#: roles that name a menu element; family = the bar item, the popup
#: container and the items under it.
MENU_ITEM_ROLES = ("menu item", "check menu item", "radio menu item")

#: a node is ON SCREEN when its states carry either (src/linux_voice_access/atspi.py
#: SHOWN_STATES — the same pair the visibility gate judges).
SHOWN_STATES = frozenset({"showing", "visible"})

SETTLE_S = 2.0  # max blind sleep (menu open -> re-walk), contract timing


# -- dump-side helpers ---------------------------------------------------------


def _path_segs(row: dict) -> list[str]:
    return str(row.get("path") or "").split("/")


def _is_menu_row(row: dict) -> bool:
    return row.get("role") in MENU_ITEM_ROLES or row.get("role") == "menu"


def _is_bar_item(row: dict) -> bool:
    """A menu-item row whose parent segment is "menu bar" — a bar label,
    not a submenu row (the single bar/sub rule the whole scenario uses).
    The popup container path also carries "menu bar" in its last three
    segments, hence the role check."""
    segs = _path_segs(row)
    return row.get("role") in MENU_ITEM_ROLES and len(segs) >= 2 and segs[-2] == "menu bar"


def _menu_rows(rows: list[dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """Split a raw dump into menu-bar items and per-label item groups.

    The dump walks children in index order, so every submenu row follows
    its menu-bar item inside the menu bar's contiguous DFS span: an item
    row whose second-to-last path segment is "menu bar" opens a group;
    the menu-family rows after it (the popup container "menu" and its
    items, at any depth) belong to that label. Any NON-menu row closes
    the open group — the menu bar's subtree is contiguous, so a
    toolbar/pane row means the bar is behind us and a context menu that
    appears later in the tree must never be attributed to a label.
    Returns (bar_rows, {normalized label name: item rows})."""
    bar: list[dict] = []
    groups: dict[str, list[dict]] = {}
    cur: str | None = None
    for r in rows:
        if _is_bar_item(r):
            cur = kit.norm(str(r.get("name") or ""))
            bar.append(r)
            groups.setdefault(cur, [])
        elif cur is not None and _is_menu_row(r):
            # the popup container itself and everything under it
            groups[cur].append(r)
        else:
            cur = None
    return bar, groups


def _shown(row: dict) -> bool:
    return bool(SHOWN_STATES & set(kit.row_states(row)))


def _menu_state(rows: list[dict]) -> dict:
    """One dump's menu telemetry: every menu-family row counted, how many
    carry actions, and (popup/items only) how many are shown — the
    open/closed truth for the same tree at two moments."""
    fam = [r for r in rows if _is_menu_row(r)]
    under = [r for r in fam if not _is_bar_item(r)]
    return {
        "menu_rows": len(fam),
        "actioned": sum(1 for r in fam if kit.row_actions(r)),
        "under_menu_rows": len(under),
        "under_menu_shown": sum(1 for r in under if _shown(r)),
        "under_menu_actioned": sum(1 for r in under if kit.row_actions(r)),
    }


def _find_row(rows: list[dict], name: str) -> dict | None:
    nk = kit.norm(name)
    for r in rows:
        if kit.norm(str(r.get("name") or "")) == nk and _is_menu_row(r):
            return r
    return None


def _sample_names(
    ctx, bar_rows: list[dict], groups: dict[str, list[dict]], collide: set[str]
) -> tuple[str, str, str, bool]:
    """Runtime name derivation — (label phrase-part, item phrase-part,
    how the item name was obtained, fallback_used).

    `bar_rows` is the caller's preferred menu-bar source: the production
    sidecar's pool rows when it has them (clicks resolve against the
    pool, so the pool's names are the truthful ones), else the raw dump's
    bar rows. The label is the highest LABEL_PRIORITY entry that source
    actually has. The item is the first child of that group (the raw
    dump's subtree view — the pool prunes closed menus) whose name is
    non-empty, survives the destructive-name blocklist (the scenario
    must never phrase a click it would refuse, kit.DANGEROUS mirrors
    atspi.py) and whose normalized name is NOT in `collide` — the set of
    normalized names the resolver could also reach outside the menu
    (production pool + raw dump non-menu rows): a collision (a toolbar
    button of the same name) would turn the closed-menu NONE into a
    toolbar FIRED and poison the repro.
    """
    labels = {kit.norm(str(r.get("name") or "")): r for r in bar_rows}
    label = next(
        (cand for cand in LABEL_PRIORITY if cand in labels and not kit.DANGEROUS.search(cand)),
        None,
    )
    if label is None:
        safe = [cand for cand in labels if cand and not kit.DANGEROUS.search(cand)]
        label = sorted(safe)[0] if safe else ""
    if not label:
        return "", "", "no named menu-bar item in any source", True

    taken = [kit.norm(str(r.get("name") or "")) for r in groups.get(label, [])]
    for r in groups.get(label, []):
        nm = str(r.get("name") or "").strip()
        nk = kit.norm(nm)
        if not nk or kit.DANGEROUS.search(nm):
            continue
        if nk in collide or taken.count(nk) > 1:
            ctx.log(
                f"a9: item candidate {nm!r} collides with a name the "
                "resolver reaches outside the menu, or repeats — "
                "skipped (would poison the NONE)"
            )
            continue
        return label, nm, f"raw-dump row under {label!r}", False
    return (
        label,
        FALLBACK_ITEM,
        f"fallback phrase (the dump named no unique safe item under {label!r})",
        True,
    )


def _matrix_rows(ctx) -> list[dict]:
    """The a5 helper for one app: menu-bar items with has_action /
    action_count / action_names — the three-state record. Same
    invocation shape as a5_gtk3_menus._matrix_rows."""
    remote = f"{GUEST_TMP}-matrix.jsonl"
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} python3 {MENU_MATRIX} "
        f"--app {shlex.quote(BUS_RE)} --label {APP_LABEL}-a9 "
        f"--out {shlex.quote(remote)} --settle 30",
        timeout=150,
    )
    kit4.write_text(ctx.art, "menu-matrix-a9.probe.txt", out)
    if out.startswith("ERR"):
        ctx.fail(f"a9/matrix: helper run failed: {out[:250]}")
        return []
    text = ctx.g.sh_try(f"cat {shlex.quote(remote)}", timeout=30)
    if text.startswith("ERR"):
        ctx.fail(f"a9/matrix: helper wrote no matrix file: {out[:150]}")
        return []
    kit4.write_text(ctx.art, "menu-matrix-a9.jsonl", text)
    return kit4.parse_jsonl(text)


def _click_row(verdict: str | None, detail: object) -> dict:
    return {"verdict": verdict, "detail": kit.truncate(detail)}


# -- scenario ------------------------------------------------------------------


def run(ctx) -> int:
    art = ctx.art
    stack = getattr(ctx, "stack", "wayland")
    findings: list[str] = []
    notes: list[str] = []
    checks: list[dict] = []
    result = {
        "scenario": "a9_transmission_menus",
        "card": "VS-41",
        "stack": stack,
        "subject": (
            "VS-41 BUG-REPRO: menu items in transmission-gtk are "
            "unreachable by voice while menus are closed (the "
            "lazy-realization contrast: open menu fires)"
        ),
        "repro": False,
        "fixture_order": [
            "close_all",
            "transmission() + focus_window",
            "saver gate",
            "pass1: list + raw dump + menu_matrix",
            "pass2: click label + click item (menus CLOSED)",
            "pass3: keyboard ladder (xdotool/uinput) opens",
            "pass3: re-walk + re-click + escape",
            "kill_and_wait",
        ],
        "phrases_delivered": [],
        "captured_definition": (
            "raw dumps (closed / after-closed-clicks / "
            "opened) + per-command sidecars + matrix "
            "rows all on disk, and the repro verdict "
            "computed from the events"
        ),
        "leg": (
            "BUG-REPRO: PASS = the bug reproduced. After the VS-41 fix "
            "this gate flips to a regression leg (both clicks FIRED "
            "become the green outcome) — see the docstring."
        ),
        "passes": {},
        "sampled": {},
        "aggregates": {},
        "repro_components": {},
        "findings": findings,
        "notes": notes,
        "checks": checks,
        "dumps": {},
        "matrix": {},
    }

    def check(name: str, ok: bool, detail: str, hard: bool = True) -> bool:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
        if not ok and hard:
            ctx.fail(f"a9/{name}: {detail}")
        if not ok and not hard:
            findings.append(f"{name}: {kit.truncate(detail, 200)}")
        return bool(ok)

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    inject_seq = 0

    def deliver(phrases: list[str]) -> tuple[list[dict], str]:
        nonlocal inject_seq
        inject_seq += 1
        tag = f"inject-{inject_seq}"
        result["phrases_delivered"].extend(phrases)
        return ctx.inject(phrases), tag

    # -- fixture ------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.transmission()
        ctx.fixture.focus_window(WM_RE)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a9/fixture: transmission state never formed: {e}")
        return finish(1)

    # A blanked/locked session falsifies AT-SPI (VM-PLAYBOOK): the same
    # gate a7 runs — the walk below would honestly measure a stripped tree.
    saver = ctx.g.sh_try(
        f"{ctx.g.env_pre} busctl --user call "
        "org.freedesktop.ScreenSaver /ScreenSaver "
        "org.freedesktop.ScreenSaver GetActive 2>&1"
    )
    check(
        "saver-off",
        "false" in saver,
        f"screensaver engaged ({kit.truncate(saver, 60)}) — the capture "
        "would measure a falsified tree",
    )

    if stack != "wayland":
        # The hint lane ships refused on X11 (stack gate); the menu passes
        # below need the tag walk, so this stack records the refusal only.
        events1, tag1 = deliver(["show numbers"])
        de1 = kit.event_for(events1, "i1", "deliver")
        check(
            "x11-refusal",
            de1 is not None and "not available on X11" in str(de1.get("error") or ""),
            f"expected the shipped X11 hint-lane refusal, got {de1!r}",
        )
        result["x11_skip"] = "hint lane refused on X11 — menu passes not run"
        return finish(1 if ctx.failed_steps else 0)

    # -- pass 1: the CLOSED state, three read-only views ---------------------
    # (a) the production pool: `show numbers` -> sidecar rows + gates
    events1, tag1 = deliver(["show numbers"])
    de1 = kit.event_for(events1, "i1", "deliver")
    ae1 = kit.event_for(events1, "i1", "atspi_trace")
    p1 = {}
    result["passes"]["pass1"] = p1
    check(
        "numbers-route",
        de1 is not None
        and de1.get("route") == "command"
        and de1.get("action") == "atspi"
        and de1.get("target") == "show_numbers"
        and not de1.get("error"),
        f"expected deliver route=command action=atspi target=list, got {de1!r}",
    )
    check(
        "numbers-verdict",
        ae1 is not None and ae1.get("verdict") == "ONE",
        f"expected verdict ONE for the tag walk, got {ae1 and ae1.get('verdict')!r}",
    )
    header1, pool_rows, _ = kit.sidecar(art, tag1, ae1 or {})
    check(
        "pool-sidecar",
        header1 is not None,
        "the walk's atspi event carries no pullable node dump — the "
        "production pool view of the closed menu would be missing",
    )
    pool_bar: list[dict] = []
    if pool_rows is not None:
        pool_bar = [r for r in pool_rows if _is_bar_item(r)]
        p1["pool_rows"] = len(pool_rows)
        p1["pool_menubar_rows"] = len(pool_bar)
        p1["pool_menubar_actioned"] = sum(1 for r in pool_bar if kit.row_actions(r))
        p1["pool_menubar_names"] = [r.get("name") for r in pool_bar]
        # The repro needs File & friends VISIBLE in the pool (they are listed
        # — the bug is the empty action list, not absence). If a future
        # gate pruned them, this repro must stop and say so.
        check(
            "pool-sees-menubar",
            len(pool_bar) > 0,
            f"no menu-bar item among the {len(pool_rows)} pool rows — "
            "the pool no longer even lists the menu, so 'unfireable "
            "action list' is not what this run can prove",
        )
    if ae1 is not None:
        p1["list_detail"] = kit.truncate(ae1.get("detail"))

    # (b) the raw bench walk, PINNED to the transmission app node: an
    # unscoped run walks probe_atspi's DEFAULT app regex
    # (dolphin|konsole|...|plasmashell) — one such run dumped
    # 42 plasmashell rows and zero transmission rows that way. --app is
    # the probe's own scoping flag; a dump without a transmission row is
    # named and produces no rows — another app's tree is never a fallback.
    def dump(name: str, remote: str) -> list[dict]:
        local = art / f"dump-a9-{name}.jsonl"
        out = kit4.run_probe(ctx.g, ["--app", BUS_RE, "--dump-nodes", remote])
        kit4.write_text(ctx.art, f"dump-a9-{name}.probe.txt", out)
        if out.startswith("ERR"):
            ctx.fail(f"a9/dump-{name}: probe run failed: {out[:300]}")
            return []
        text = ctx.g.sh_try(f"cat {shlex.quote(remote)}", timeout=60)
        if text.startswith("ERR"):
            ctx.fail(f"a9/dump-{name}: the probe wrote no dump file: {out[:200]}")
            return []
        local.write_text(text, encoding="utf-8")
        result["dumps"][name] = str(local)
        mine = [r for r in kit.parse_dump(text) if "transmission" in str(r.get("app", "")).lower()]
        if not mine:
            seen = [a.get("name") for a in kit4.parse_bus_apps(kit4.list_apps(ctx.g))]
            ctx.fail(
                f"a9/dump-app-{name}: the transmission-scoped walk "
                f"found no transmission row (bus apps seen: "
                f"{seen}) — refusing to measure another app's tree"
            )
        return mine

    closed_rows = dump("closed", f"{GUEST_TMP}-closed.jsonl")
    bar_rows, groups = _menu_rows(closed_rows)
    p1["dump"] = _menu_state(closed_rows)
    result["aggregates"]["closed_items_total"] = p1["dump"]["menu_rows"]
    result["aggregates"]["closed_items_actioned"] = p1["dump"]["actioned"]
    check(
        "dump-menubar",
        len(bar_rows) > 0,
        "the raw dump saw no menu-bar item — transmission never entered "
        "the tree with a menu bar, the sampled clicks would be guesses",
    )

    # (c) the a5 matrix: name/role/states/has_action/action_count/
    # action_names per menu-bar item — exactly the record this contract
    # asks for, so menu_matrix.py is reused instead of re-walked
    matrix = _matrix_rows(ctx)
    result["matrix"]["items"] = matrix
    result["matrix"]["helper"] = "s4_helpers/menu_matrix.py (a5's walk)"
    check(
        "matrix-rows",
        len(matrix) > 0,
        "the menu_matrix walk produced no rows — no per-item has_action/action_names record",
    )

    # -- runtime name derivation --------------------------------------------
    # Label: the production sidecar pool FIRST (that is what the resolver
    # actually matches — it carries File/Edit/
    # Torrent/View/Help with actions:[] and the "frame:Transmission/
    # menu bar/menu item" path shape _is_bar_item reads), the raw dump as
    # fallback. Item: only the dump can name it (the pool prunes closed
    # menus) — else the recorded fallback phrase. Hard fail only when
    # NEITHER source names a menu bar at all: that is a harness break,
    # not an app state.
    collide = {kit.norm(str(r.get("name") or "")) for r in closed_rows if not _is_menu_row(r)}
    collide |= {
        kit.norm(str(r.get("name") or "")) for r in (pool_rows or []) if not _is_menu_row(r)
    }
    label, item, item_source, fallback_used = _sample_names(
        ctx, pool_bar or bar_rows, groups, collide
    )
    result["sampled"]["label_name_source"] = (
        "production sidecar pool" if pool_bar else "raw-dump menu bar" if bar_rows else "none"
    )
    result["sampled"]["label_phrase_part"] = label
    result["sampled"]["item_phrase_part"] = item
    result["sampled"]["item_name_source"] = item_source
    result["sampled"]["fallback_phrase_used"] = fallback_used
    if fallback_used:
        notes.append(
            f"item name fell back to {FALLBACK_ITEM!r}: the closed "
            "dump named no unique safe item under the sampled menu"
        )
    if not label:
        ctx.fail(
            "a9/derive: neither the production pool nor the raw dump "
            "named a single menu-bar item — the harness broke, there "
            "is nothing to click"
        )
        return finish(1)

    def sampled_row(tag_pass: str, verdicts: dict[str, tuple], rows: list[dict]) -> None:
        """One {name, role, states, has_action, action_names, verdict} row
        per pass for the sampled label and item (name-matched in that
        pass's dump; verdict None where the pass delivered no click for
        that row). `verdicts` maps the row's "what" to (verdict, detail)."""
        s = result["sampled"].setdefault(tag_pass, [])
        for what, nm in (("menu-bar item", label), ("submenu item", item)):
            r = _find_row(rows, nm)
            vd = verdicts.get(what)
            s.append(
                {
                    "what": what,
                    "name": nm,
                    "role": r.get("role") if r else None,
                    "states": kit.row_states(r) if r else [],
                    "has_action": bool(kit.row_actions(r)) if r else None,
                    "action_names": kit.row_actions(r) if r else [],
                    "in_dump": r is not None,
                    "verdict": vd[0] if vd else None,
                    "detail": kit.truncate(vd[1]) if vd else None,
                }
            )

    # pass-1 rows are name-matched across BOTH closed-state views: the
    # production pool first is not needed (a menu row is identical in
    # both), but a broken dump must not blank rows the sidecar saw.
    sampled_row("pass1_closed", {}, closed_rows + (pool_rows or []))

    # -- pass 2: named clicks with the menus CLOSED ----------------------------
    ctx.fixture.focus_window(WM_RE)  # identity anchor re-checked per inject
    phrases2 = [f"click {label}", f"click {item}"]
    events2, _tag2 = deliver(phrases2)
    p2 = {"phrases": phrases2}
    result["passes"]["pass2"] = p2
    label_ev = kit.event_for(events2, "i1", "atspi_trace")
    item_ev = kit.event_for(events2, "i2", "atspi_trace")
    check(
        "pass2-events",
        label_ev is not None and item_ev is not None,
        "the closed-menu clicks produced no atspi event rows — the lane never reached the tree",
    )
    p2["click_label"] = _click_row(
        label_ev and label_ev.get("verdict"), label_ev and (label_ev.get("detail"))
    )
    p2["click_item"] = _click_row(
        item_ev and item_ev.get("verdict"), item_ev and (item_ev.get("detail"))
    )
    # 'click file' cannot even open the menu — either
    # it resolves to the action-less bar item (ERROR "exposes no action
    # to fire") or it matches nothing (NONE). Anything else means the
    # closed menu is not what this run measured.
    p2["label_unfireable"] = p2["click_label"]["verdict"] in ("NONE", "ERROR")
    check(
        "label-unfireable",
        p2["label_unfireable"],
        f"'click {label}' returned "
        f"{p2['click_label']['verdict']} ({p2['click_label']['detail']}) "
        "— the menu-bar item was fireable, VS-41's premise is off",
    )

    # did that click open the menu anyway? (the expected answer is no)
    after_rows = dump("after-closed", f"{GUEST_TMP}-after-closed.jsonl")
    p2["dump_after"] = _menu_state(after_rows)
    opened_by_click = p2["dump_after"]["under_menu_shown"] > 0
    p2["opened_by_click"] = opened_by_click
    if not opened_by_click:
        notes.append(
            "neither closed-menu click opened the menu (the VS-41 "
            "signature: the bar item has no action to fire)"
        )
    sampled_row(
        "pass2_closed_click",
        {
            "menu-bar item": (p2["click_label"]["verdict"], p2["click_label"]["detail"]),
            "submenu item": (p2["click_item"]["verdict"], p2["click_item"]["detail"]),
        },
        after_rows,
    )

    # -- pass 3: the OPEN-menu control -----------------------------------------
    # No voice route opens a GTK3 menu here — the bar item exposes neither
    # a fire action ("exposes no action to fire") nor a focus path
    # ("exposes no way to focus it"), so `click <label>` and
    # `focus on <label>`+`enter` both move nothing. The control therefore
    # opens the menu with a
    # synthetic KEYBOARD (not atspi, not voice), dump-gated ladder, first
    # attempt that realizes items wins:
    # xdotool alt+<mnemonic> (owner recipe)
    #   xdotool F10 Down (+Right*idx to the sampled menu)
    #   uinput  the same two chords — the uinput.py header is blunt that
    #       XTEST-based injectors are dead under Wayland, while the 17:29
    #       run proved the daemon's uinput keyboard reaches this window,
    #       so each recipe repeats on the kernel-input channel.
    # opened_by names the channel+keys that actually worked, so the memo
    # is honest that no voice route opened it.
    def key_press(channel: str, specs: list[str]) -> str:
        """One synthetic-key attempt on the named channel; "" on success,
        else the error text (a dead xdotool under Wayland must be visible
        in result.json, not swallowed)."""
        if channel == "xdotool":
            bad = [
                f"{s}: {kit.truncate(r, 90)}"
                for s in specs
                for r in [
                    ctx.g.sh_try(
                        f"{ctx.g.env_pre} xdotool key --clearwindow {shlex.quote(s)}", timeout=30
                    )
                ]
                if r.startswith("ERR")
            ]
            return "; ".join(bad)
        # uinput: the daemon's own VirtualKeyboard, in the guest's synced
        # venv (ensure_runtime already ACLs /dev/uinput to tester).
        script = (
            "import sys; sys.path.insert(0, "
            f"'{kit4.GUEST_REPO}/src')\n"
            "from linux_voice_access.uinput import VirtualKeyboard\n"
            f"with VirtualKeyboard() as k:\n"
            f"    for c in {specs!r}:\n"
            "        k.send_chord(c)\n"
        )
        r = ctx.g.sh_try(
            f"{ctx.g.env_pre} {kit4.GUEST_REPO}/.venv/bin/python -c {shlex.quote(script)}",
            timeout=30,
        )
        return "" if not r.startswith("ERR") else kit.truncate(r, 180)

    bar_names = [kit.norm(str(r.get("name") or "")) for r in (pool_bar or bar_rows)]
    bar_idx = bar_names.index(kit.norm(label)) if kit.norm(label) in bar_names else 0
    ladder = [
        ("xdotool", [f"alt+{label[:1]}"]),
        ("xdotool", ["F10", "Down"] + ["Right"] * bar_idx),
        ("uinput", [f"alt+{label[:1]}"]),
        ("uinput", ["F10", "Down"] + ["Right"] * bar_idx),
    ]
    p3 = {"keyboard_attempts": []}
    result["passes"]["pass3"] = p3
    if opened_by_click:
        p3["opened_by"] = "click"
        opened_rows = dump("opened", f"{GUEST_TMP}-opened.jsonl")
    else:
        opened_rows = []
        for i, (channel, specs) in enumerate(ladder, 1):
            err = key_press(channel, specs)
            time.sleep(SETTLE_S)
            rows = dump(f"open-{i}", f"{GUEST_TMP}-open-{i}.jsonl")
            opened = _menu_state(rows)["under_menu_shown"] > 0
            p3["keyboard_attempts"].append(
                {
                    "channel": channel,
                    "keys": " ".join(specs),
                    "error": err or None,
                    "menu_realized": opened,
                    "dump": f"dump-a9-open-{i}.jsonl",
                }
            )
            if opened:
                opened_rows = rows
                p3["opened_by"] = f"fixture-keyboard ({channel} {' '.join(specs)})"
                result["dumps"]["opened"] = result["dumps"].get(f"open-{i}")
                break
        else:
            p3["opened_by"] = None
    p3["dump"] = _menu_state(opened_rows)
    menu_open = p3["dump"]["under_menu_shown"] > 0
    p3["menu_open_observed"] = menu_open
    result["aggregates"]["open_items_total"] = p3["dump"]["under_menu_rows"]
    result["aggregates"]["open_items_actioned"] = p3["dump"]["under_menu_actioned"]
    if menu_open:
        try:
            ctx.probes.screenshot(ctx.g, art / "menu-open.png")
        except ctx.probes.ProbeError as e:
            findings.append(f"menu-open screenshot failed: {kit.truncate(e)}")
    if not menu_open:
        ctx.fail(
            "a9/open-menu: the menu never opened — neither the voice "
            "click nor any keyboard-ladder attempt realized items "
            "under the sampled bar (channels/errors: "
            f"{p3['keyboard_attempts'][:1]}) — the open-menu contrast "
            "could not be measured; every dump is on disk"
        )
    # NO focus_window here on purpose: activating the window again would
    # dismiss the menu this leg exists to measure. transmission has held
    # focus since the fixture gate; the injector only reads identity.
    phrases3 = [f"click {item}"]
    ev3, tag3 = deliver(phrases3)
    item3_ev = kit.event_for(ev3, "i1", "atspi_trace")
    check(
        "pass3-events", item3_ev is not None, "the open-menu re-click produced no atspi event row"
    )
    p3["phrases"] = phrases3
    p3["click_item"] = _click_row(
        item3_ev and item3_ev.get("verdict"), item3_ev and (item3_ev.get("detail"))
    )
    _hdr3, pool3, _ = kit.sidecar(art, tag3, item3_ev or {})
    if pool3:
        row3 = _find_row(pool3, item)
        p3["pool_item_actions"] = kit.row_actions(row3) if row3 else []
    p3["verdict_difference"] = {
        "closed": p2["click_item"]["verdict"],
        "open": p3["click_item"]["verdict"],
    }
    sampled_row(
        "pass3_open_click",
        {
            "submenu item": (p3["click_item"]["verdict"], p3["click_item"]["detail"]),
        },
        opened_rows,
    )

    # Close whatever the contrast left up — the menu if the click somehow
    # did not consume it, the result dialog if it did — through the map's
    # escape row (keys lane). Teardown kills the app anyway; this keeps
    # the runner's end.png honest.
    ev_x, _tag_x = deliver(["escape"])
    xev = kit.event_for(ev_x, "i1", "deliver")
    p3["escape"] = {"error": xev and xev.get("error"), "route": xev and xev.get("route")}

    # -- the repro verdict ------------------------------------------------------
    # The lazy-realization signature has exactly two clauses: the closed
    # menu answers NONE for the named item, and the same item, under an
    # OPEN menu, carries actions and FIRES.
    closed_none = p2["click_item"]["verdict"] == "NONE"
    open_fired = p3["click_item"]["verdict"] == "FIRED"
    open_has_actions = bool(p3.get("pool_item_actions")) or p3["dump"]["under_menu_actioned"] > 0
    comps = {
        "closed_named_item_none": closed_none,
        "closed_label_unfireable": p2["label_unfireable"],
        "menu_open_observed": menu_open,
        "open_item_has_actions": open_has_actions,
        "open_item_fired": open_fired,
    }
    result["repro_components"] = comps
    repro = closed_none and menu_open and open_has_actions and open_fired
    result["repro"] = repro
    if not repro:
        why = "; ".join(f"{k}={v}" for k, v in comps.items() if not v)
        ctx.fail(
            f"a9/repro: VS-41 signature NOT reproduced ({why}) — "
            "captures are on disk regardless; read result.json "
            "passes.pass2/pass3 before touching production code"
        )
    else:
        ctx.log(
            "a9: VS-41 REPRODUCED — closed `click "
            f"{item!r}` said NONE; with the menu open it FIRED"
            + (
                ""
                if p3["opened_by"] == "click"
                else f" — opened by {p3['opened_by']} (no voice route could)"
            )
        )

    # -- teardown (captures stay; the app must not outlive the scenario) ------
    ev = kit4.kill_and_wait(ctx.g, PROC_RE, WM_RE)
    result["cleanup"] = ev
    if not (ev["process_gone"] and ev["window_gone"]):
        ctx.fail(f"a9/cleanup: transmission still alive at end of run: {ev}")
    ctx.g.sh_try(f"rm -f {GUEST_TMP}-*.jsonl")
    return finish(1 if ctx.failed_steps else 0)
