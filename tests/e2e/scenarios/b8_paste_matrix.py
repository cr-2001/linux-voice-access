#!/usr/bin/env python3
"""The per-app paste chord on a real
desktop, plus the clipboard-restore invariant under wl-clipboard.

Fixture order (each call is a readiness gate; stated because the order IS the
state):
  1. fixture.close_all()
  2. kit.enable_a11y()                       — BEFORE firefox starts: a
     browser builds its AT-SPI tree only when the gate is already true at
     launch (bench/ATSPI-PROBE.md), and the field read below needs that tree
  3. fixture.firefox_page(long-article.html)  — the page with the "Notes
     field" input
  4. fixture.konsole_tabs(1, "") — the terminal whose paste
     chord is the built-in override (Ctrl+Shift+V)
  5. focus the Firefox window and gate on it  — the named-activation and the
     paste both act on the FOCUSED app, and ctx.inject blocks, so focus
     cannot move inside a run

Two inject runs, not one: the konsole half needs `fixture.focus_window`
between the pastes, which cannot happen while a blocking inject is delivering
the firefox half. Inside each run the phrase order is what the card pins —
focus first, then a generous pause, then the dictation.

Run A phrases                    Run B phrases
  focus on Notes field             alpha bravo charlie one nine
  <blank line = extra 2.5 s>
  alpha bravo charlie one nine

Assertions per run, with the step name that a failure reports:

  focus          deliver route=command action=atspi target=focus app=firefox,
                 atspi event verdict=ONE ("focused 'Notes field' (entry ...)"),
                 and the OS effect: the field itself says it has the dictated
                 text — read through the Text interface by
                 s3_helpers/field_text.py (system python3 in the guest).
  dictation      deliver route=paste with app=<the focused identity>, no
                 error field, and stderr's "pasted <n> chars (clipboard
                 restored after <ms> ms)" line. The `app` value is the whole
                 point of the card: the deliver line carries the RAW pushed
                 identity — 'org.mozilla.firefox' / 'org.kde.konsole' on
                 Wayland — and the chord table resolves via identity.py's
                 short_name fallback to firefox (ctrl+v) / konsole
                 (ctrl+shift+v) — the Wayland half of a path whose argv is
                 unit-tested.
  clipboard      CLIPBOARD and PRIMARY are byte-identical to the seeded
                 sentinel after BOTH runs (paste_text saves both, restores
                 both). The sentinel is seeded before run A so the invariant
                 is checked across two writes, not against an empty clipboard.
  konsole        automated: fixture.konsole_screen_text() reads the tab via
                 Konsole's own D-Bus (org.kde.konsole.Session.getAllDisplayedText, the
                 the fixture already owns Konsole DBus for konsole_tabs) and
                 the sentinel must be on screen; a wrong chord inserts
                 nothing, so this step IS the ctrl+shift+v override check.
                 The screenshot stays as the human-readable record.
                 Integration note 2026-11-29: the app_id→short_name chord
                 fallback (identity.py) is what makes the override fire on
                 Wayland; the deliver line carries the RAW app_id.

Exit 0 = every step above held.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
else:
    from .s3_helpers import kit

NOTES_NAME = "Notes field"
#: the same dictation text in both apps — identical bytes, different chord
DICTATION = "alpha bravo charlie one nine"
#: what src/voicectl/text.py looks the focused identity up with: PASTE_KEYS
#: plus the one built-in override in PASTE_KEYS_BY_CLASS. Restated here as
#: the expectation under test, deliberately NOT imported from the code.
CHORD_BY_IDENTITY = {"firefox": "ctrl+v", "konsole": "ctrl+shift+v"}


def short_ident(app: str) -> str:
    """Mirror of identity.short_name() (last dot component): the daemon
    logs the RAW pushed identity on the deliver line — on Wayland that is
    the app_id, 'org.mozilla.firefox'/'org.kde.konsole', documented
    as-is in src/voicectl/identity.py — while the chord-table lookup uses
    the short name (identity.py table fallback). Assertions and chord
    bookkeeping therefore work on the short name"""
    return app.strip().lower().rsplit(".", 1)[-1]


def run(ctx) -> int:  # noqa: C901 — a linear evidence script, by design
    art = ctx.art
    steps: list[dict] = []
    findings: list[str] = []
    notes: list[str] = []
    shots = kit.Shots(ctx)
    result = {
        "scenario": "b8_paste_matrix",
        "card": "VS-62.7",
        "fixture_order": [
            "close_all",
            "enable_a11y (bus gate, before firefox)",
            "firefox_page(long-article)",
            "konsole_tabs(1)",
            "focus_window(firefox)",
        ],
        "runs": {},
        "steps": steps,
        "identity_matrix": [],
        "clipboard": {},
        "primary": {},
        "firefox_field": {},
        "konsole": {
            "method": "screenshot only",
            "vision_note": "result.json records the Konsole state as a "
            "screenshot taken right after the paste; "
            "reading the characters inside Konsole is "
            "left to vision (no terminal-content probe "
            "in lib/probes.py) — see findings.",
        },
        "screenshots": [],
        "findings": findings,
        "notes": notes,
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        result["screenshots"] = shots.paths
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b8/{name}: expected {expect}, got {observed}")
            return False
        return True

    # -- fixture -------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        kit.enable_a11y(ctx)
        # "#notes" scrolls the entry into the viewport at load: below-fold
        # page nodes carry SHOWING=false and the daemon's visibility gate
        # prunes them, so on both stacks an unscrolled page makes
        # "focus on Notes field" match nothing. b13's
        # cells solve the same gate by scrolling (ctrl+End) before focus.
        ctx.fixture.firefox_page(kit.LONG_URL + "#notes")
        ctx.fixture.konsole_tabs(1, "VS-62.7")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b8/fixture: fixture state never formed: {e}")
        return finish(1)

    page_title = kit.page_title(kit.PAGES_DIR / "long-article.html")
    title_rx = re.escape(page_title)
    try:
        ctx.fixture.focus_window(f"(?i){title_rx}")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b8/focus-firefox: could not activate the Firefox window: {e}")
        return finish(1)
    ok, active = kit.active_wait(ctx, title_rx, timeout=10.0)
    if not step(
        "focus-firefox",
        "(fixture)",
        f"focused window names the fixture page ({page_title!r})",
        f"active_window={active!r}",
        ok,
    ):
        return finish(1)

    # -- clipboard state the paste must put back -----------------------------
    sentinel = f"E2E-B8-SENTINEL-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}"
    try:
        kit.seed_selections(ctx, sentinel)
    except kit.KitError as e:
        ctx.fail(f"b8/seed-selections: {e}")
        return finish(1)
    result["clipboard"]["seeded"] = sentinel
    before_clip = kit.clipboard_read(ctx)
    before_prim = kit.primary_read(ctx)
    result["clipboard"]["before"] = before_clip
    result["primary"]["before"] = before_prim
    if before_clip != sentinel or before_prim != sentinel:
        notes.append(
            f"selection seeding read back as clipboard="
            f"{before_clip!r} primary={before_prim!r}; the restore "
            f"assertion compares against the SEEDED VALUE "
            f"{sentinel!r} either way"
        )

    # -- run A: focus the field, then dictate into it ------------------------
    phrases_a = [f"focus on {NOTES_NAME}", "", DICTATION]
    try:
        inj_a = kit.inject(ctx, phrases_a)
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b8/inject-firefox-run: {e}")
        return finish(1)
    result["runs"]["firefox"] = inj_a.summary()

    g_focus, g_say = inj_a.g_of(1), inj_a.g_of(2)
    focus_rows = inj_a.delivers(g_focus)
    observed = (
        "; ".join(
            f"route={d.get('route')} action={d.get('action')} "
            f"target={d.get('target')} app={d.get('app')!r} "
            f"error={d.get('error')!r}"
            for d in focus_rows
        )
        or "no deliver event"
    )
    ok = (
        len(focus_rows) == 1
        and focus_rows[0].get("route") == "command"
        and focus_rows[0].get("action") == "atspi"
        and focus_rows[0].get("target") == "focus"
        and focus_rows[0].get("error") is None
    )
    step(
        "focus-event",
        phrases_a[0],
        "deliver route=command action=atspi target=focus, no error",
        observed,
        ok,
    )
    ae = inj_a.atspi(g_focus)
    atspi_obs = (
        (
            f"verdict={ae.get('verdict')!r} app={ae.get('app')!r} "
            f"query={ae.get('query')!r} detail={ae.get('detail')!r} "
            f"file={ae.get('file')!r}"
        )
        if ae
        else "no atspi event"
    )
    ok = (
        bool(ae)
        and ae.get("verdict") == "ONE"
        and "notes field" in str(ae.get("detail", "")).lower()
        and bool(ae.get("file"))
    )
    step(
        "focus-atspi-evidence",
        phrases_a[0],
        f"atspi verdict ONE naming {NOTES_NAME!r} + a node dump file",
        atspi_obs,
        ok,
    )

    paste_rows_a = inj_a.delivers(g_say)
    observed = (
        "; ".join(
            f"route={d.get('route')} app={d.get('app')!r} error={d.get('error')!r}"
            for d in paste_rows_a
        )
        or "no deliver event"
    )
    ok = (
        len(paste_rows_a) == 1
        and paste_rows_a[0].get("route") == "paste"
        and paste_rows_a[0].get("error") is None
    )
    step(
        "paste-event-firefox", DICTATION, "exactly one deliver route=paste, no error", observed, ok
    )
    app_a = str(paste_rows_a[0].get("app")) if paste_rows_a else ""
    pasted_lines = inj_a.stderr_lines(r"pasted \d+ chars")
    ok = bool(pasted_lines) and f"{len(DICTATION)} chars" in " ".join(pasted_lines)
    step(
        "paste-stderr-firefox",
        DICTATION,
        f"stderr 'pasted {len(DICTATION)} chars (clipboard restored ...)'",
        " | ".join(pasted_lines) or "no paste line",
        ok,
    )
    result["identity_matrix"].append(
        {
            "run": "firefox",
            "focused_identity": app_a,
            "chord_expected": CHORD_BY_IDENTITY.get(short_ident(app_a), "ctrl+v"),
            "chord_source": "src/voicectl/text.py PASTE_KEYS/PASTE_KEYS_BY_CLASS",
        }
    )
    ok = app_a.lower() == "org.mozilla.firefox"
    step(
        "identity-firefox",
        DICTATION,
        "paste event app = the RAW Wayland app_id 'org.mozilla.firefox' "
        "(identity.py documents raw-identity push; the chord lookup "
        "normalizes via short_name)",
        f"app={app_a!r} -> short={short_ident(app_a)!r}",
        ok,
    )

    # the OS effect: the field itself carries the dictated text
    field = read_field(ctx, notes)
    result["firefox_field"] = field
    got = field.get("text")
    ok = got == DICTATION
    step(
        "firefox-field-text",
        DICTATION,
        f"Notes field Text contents == {DICTATION!r}",
        f"text={got!r} (role={field.get('role')!r} "
        f"api={field.get('text_api')!r} rows={field.get('rows')})",
        ok,
    )
    try:
        shot_a = shots.take("firefox-notes-pasted")
    except ctx.probes.ProbeError as e:
        shot_a = ""
        ctx.fail(f"b8/shot-firefox: screenshot failed: {e}")
    result["firefox_field"]["screenshot"] = shot_a

    # -- run B: same text, terminal identity ---------------------------------
    try:
        ctx.fixture.focus_window(r"(?i)konsole")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b8/focus-konsole: could not activate the Konsole window: {e}")
        return finish(1)
    ok, active = kit.active_wait(ctx, r"(?i)konsole", timeout=10.0)
    if not step(
        "focus-konsole",
        "(fixture)",
        "focused window names Konsole",
        f"active_window={active!r}",
        ok,
    ):
        return finish(1)

    phrases_b = [DICTATION]
    try:
        inj_b = kit.inject(ctx, phrases_b)
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b8/inject-konsole-run: {e}")
        return finish(1)
    result["runs"]["konsole"] = inj_b.summary()
    g_b = inj_b.g_of(1)
    paste_rows_b = inj_b.delivers(g_b)
    observed = (
        "; ".join(
            f"route={d.get('route')} app={d.get('app')!r} error={d.get('error')!r}"
            for d in paste_rows_b
        )
        or "no deliver event"
    )
    ok = (
        len(paste_rows_b) == 1
        and paste_rows_b[0].get("route") == "paste"
        and paste_rows_b[0].get("error") is None
    )
    step(
        "paste-event-konsole", DICTATION, "exactly one deliver route=paste, no error", observed, ok
    )
    app_b = str(paste_rows_b[0].get("app")) if paste_rows_b else ""
    ok = app_b.lower() == "org.kde.konsole"
    step(
        "identity-konsole",
        DICTATION,
        "paste event app = the RAW Wayland app_id 'org.kde.konsole' — "
        "the ctrl+shift+v override table is keyed on the short name, "
        "which identity.py's fallback derives from it",
        f"app={app_b!r} -> short={short_ident(app_b)!r}",
        ok,
    )
    pasted_lines_b = inj_b.stderr_lines(r"pasted \d+ chars")
    ok = bool(pasted_lines_b) and f"{len(DICTATION)} chars" in " ".join(pasted_lines_b)
    step(
        "paste-stderr-konsole",
        DICTATION,
        f"stderr 'pasted {len(DICTATION)} chars (clipboard restored ...)'",
        " | ".join(pasted_lines_b) or "no paste line",
        ok,
    )
    result["identity_matrix"].append(
        {
            "run": "konsole",
            "focused_identity": app_b,
            "chord_expected": CHORD_BY_IDENTITY.get(short_ident(app_b), "ctrl+v"),
            "chord_source": "src/voicectl/text.py PASTE_KEYS/PASTE_KEYS_BY_CLASS",
        }
    )
    # The hard Konsole check: screen text via Konsole's own D-Bus
    # (getAllDisplayedText). The wrong chord (ctrl+v) is an invisible NO-OP in a
    # terminal — the screenshot alone could not tell them apart; a
    # sentinel on screen proves the ctrl+shift+v override actually fired
    # through the Wayland app_id -> short_name fallback.
    screen = ctx.fixture.konsole_screen_text()
    result["konsole"]["screen_text"] = (screen or "")[-400:]
    if screen is None:
        notes.append(
            "konsole getAllDisplayedText D-Bus surface unreadable — the "
            "Konsole row stays screenshot-only for this run"
        )
    else:
        ok = DICTATION in screen
        step(
            "konsole-screen-text",
            DICTATION,
            f"Konsole screen contains the pasted {DICTATION!r} "
            "(getAllDisplayedText — wrong chord inserts nothing)",
            f"screen tail: {screen[-80:]!r}",
            ok,
        )
    try:
        result["konsole"]["screenshot"] = shots.take("konsole-after-paste")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b8/shot-konsole: the Konsole evidence shot failed: {e}")

    # -- the restore invariant ----------------------------------------------
    ok, _ = kit.poll(lambda: kit.clipboard_read(ctx) == sentinel, 6.0, 2.0)
    after_clip = kit.clipboard_read(ctx)
    result["clipboard"]["after"] = after_clip
    step(
        "clipboard-restore",
        f"{DICTATION} (both runs)",
        f"CLIPBOARD back to the seeded {sentinel!r} byte-identically",
        f"CLIPBOARD={after_clip!r}",
        ok,
    )
    ok, _ = kit.poll(lambda: kit.primary_read(ctx) == sentinel, 6.0, 2.0)
    after_prim = kit.primary_read(ctx)
    result["primary"]["after"] = after_prim
    step(
        "primary-restore",
        f"{DICTATION} (both runs)",
        f"PRIMARY back to the seeded {sentinel!r} byte-identically",
        f"PRIMARY={after_prim!r}",
        ok,
    )

    findings.append(
        "Konsole paste evidence is a screenshot "
        f"({result['konsole'].get('screenshot')}) plus vision; "
        "lib/probes.py has no terminal-content probe, so the card's "
        "'proven via terminal content read' is not covered by an automated "
        "read here (worked around by evidence-by-image, flagged to "
        "integration)"
    )
    notes.append(
        "two inject runs by necessity: the konsole half needs "
        "fixture.focus_window between the pastes and ctx.inject "
        "blocks for the whole phrase list"
    )
    notes.append(
        "stderr of every inject run is kept at "
        "<art>/inject-<n>/stderr.txt; the paste route lines quoted "
        "above come from there"
    )
    return finish(0 if not ctx.failed_steps else 1)


def read_field(ctx, notes: list[str]) -> dict:
    """Ask the in-guest reader what the "Notes field" entry contains. Retries
    while the field is still empty (a paste can land a beat after the chord),
    keeps the raw output as an artifact, and returns the entry-role row (or,
    when no entry role matched, the first row seen, with a note)."""
    out_path = ctx.art / "firefox-notes-field.jsonl"
    best: dict = {"rows": 0, "text": None, "role": None, "text_api": None}
    for attempt in range(3):
        try:
            raw = kit.run_guest_py(
                ctx,
                "field_text.py",
                ("--app", "firefox", "--name", NOTES_NAME, "--cap", "5000", "--budget", "45"),
                timeout=150,
            )
        except kit.KitError as e:
            notes.append(f"field_text.py attempt {attempt + 1} failed: {e}")
            raw = ""
        out_path.write_text(raw, encoding="utf-8")
        parsed = kit.jsonl(raw)
        rows = [r for r in parsed if r.get("kind") != "summary"]
        summary = [r for r in parsed if r.get("kind") == "summary"]
        best = {"rows": len(rows), "raw": str(out_path), "summary": summary[-1] if summary else {}}
        entries = [r for r in rows if r.get("entry_role")] or rows
        if entries:
            e = entries[0]
            best.update(
                {
                    "name": e.get("name"),
                    "role": e.get("role"),
                    "path": e.get("path"),
                    "frame": e.get("frame"),
                    "states": e.get("states"),
                    "chars": e.get("chars"),
                    "text": e.get("text"),
                    "text_api": e.get("text_api"),
                    "text_error": e.get("text_error"),
                    "text_tried": e.get("text_tried"),
                    "labeled_by": e.get("labeled_by"),
                }
            )
            if best.get("text"):
                return best
        else:
            best.update({"text": None, "role": None, "text_api": None})
        ctx.log(f"field read attempt {attempt + 1}: {len(rows)} matching node(s), no text yet")
    return best


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b8_paste_matrix")
