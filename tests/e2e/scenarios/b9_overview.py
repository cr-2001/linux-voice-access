#!/usr/bin/env python3
"""Dictating a window name into the open
KWin Overview filters it, "enter" activates the match, and the Konsole launch
stays suppressed while the overview is up.

Fixture order (each call is a readiness gate):
  1. fixture.close_all()
  2. fixture.firefox_page(long-article.html)   — the window the search will
     match by name ("E2E Article Alpha" IS the page <title>)
  3. fixture.konsole_tabs(1, "")
  4. fixture.focus_window(konsole)             — decisive: the overview
     pre-selects the window that was active, so if Enter afterwards activates
     FIREFOX instead, the typed string must have driven the selection

Why the route must be the TYPE route: while the overview is open the search
field lives in kwin's own overlay, where Ctrl+V never lands, so
`daemon.make_deliver` types dictation with the uinput keyboard instead of
pasting it (src/voicectl/text.py, "Overview typing route"). The event proves
which half of that decision ran: route="type" (with the probe outcome in
`overview`) versus route="paste".

Injected phrases, one inject per observation point (ctx.inject blocks, and the
screenshots / effects probes have to land BETWEEN phrases):

  1. show overview          -> command kwin/Overview; activeEffects gains
                               "overview"; shot of the open grid
  2. E2E Article Alpha      -> route=type (typed, NOT pasted); still open;
                               shot of the filtered grid (bytes must differ
                               from shot 1 — the only thing that changed on
                               screen is the overview's own filter state)
  3. enter                  -> Return; the active window is now the Firefox
                               one, which is the functional proof that the
                               typed string filtered the grid (with no filter
                               the pre-selected window was Konsole)
  4. show overview (only if step 3 closed the overview — it does on this
     build; the phrase is the documented way back in)
  5. E2E Article Alpha .    -> the punctuation-strip path: search_text()
     drops the trailing "." before typing, which shows up as route
     "type_trimmed" followed by "type"
     <blank = extra 2.5 s>
     open console            -> suppression ruling: route "command_declined"
                                (action launch, target konsole, overview
                                probe OPEN) followed by "type" — and the
                                Konsole window count is UNCHANGED
  6. show overview          -> the overview closes (activeEffects loses
                               "overview")

Window filtering is asserted by observable means, never by assumption: the
screenshot pair differs byte-for-byte, exactly one window title in the
baseline list contains the filter string, and Enter activates THAT window.
A pixel diff would need a PNG decoder the stdlib does not have; the activation
chain above is the stronger claim anyway, so it is what fails the step.

Exit 0 = every step above held.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
else:
    from .s3_helpers import kit

#: map phrases, verbatim from grammar/commands.toml (exact whole-utterance
#: match — a wrong phrase here is dictation, not a command)
SHOW_OVERVIEW = "show overview"
ENTER = "enter"
OPEN_CONSOLE = "open console"
#: the fixture page's <title> doubles as the dictated window name
FILTER = "E2E Article Alpha"
#: same dictation with the period a real transcript ends a dictated stop with
FILTER_TRAILING = "E2E Article Alpha."
KONSOLE_RE = r"(?i)konsole"


def run(ctx) -> int:  # noqa: C901 — a linear evidence script, by design
    art = ctx.art
    steps: list[dict] = []
    findings: list[str] = []
    notes: list[str] = []
    shots = kit.Shots(ctx)
    result = {
        "scenario": "b9_overview",
        "card": "VS-62.8",
        "fixture_order": [
            "close_all",
            "firefox_page(long-article)",
            "konsole_tabs(1)",
            "focus_window(konsole)",
        ],
        "phrases": [],
        "steps": steps,
        "effects": {},
        "routes": {},
        "windows": {},
        "screenshots": [],
        "filter_proof": {},
        "suppression": {},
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
            ctx.fail(f"b9/{name}: expected {expect}, got {observed}")
            return False
        return True

    def effects(tag: str) -> str:
        """Read /Effects activeEffects, record it, never raise: an
        unreadable effect list is reported as such in the step line."""
        try:
            got = ctx.probes.effects(ctx.g)
        except ctx.probes.ProbeError as e:
            got = f"<probe error: {e}>"
        result["effects"][tag] = got
        ctx.log(f"effects[{tag}]: {got}")
        return got

    def overview_open(tag: str, want: bool, timeout: float = 10.0) -> tuple[bool, str]:
        """Poll activeEffects until it says what we want. An unreadable
        effect list never satisfies either direction: 'no error string' is
        not evidence that an effect stopped."""
        rx = re.compile(r"\boverview\b", re.I)
        last = [""]

        def says_want() -> bool:
            last[0] = effects(tag)
            if "<probe error" in last[0]:
                return False
            return (rx.search(last[0]) is not None) == want

        kit.poll(says_want, timeout, 1.5)
        return says_want(), last[0]

    # -- fixture -------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.firefox_page(kit.LONG_URL)
        ctx.fixture.konsole_tabs(1, "VS-62.8")
        ctx.fixture.focus_window(KONSOLE_RE)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b9/fixture: fixture state never formed: {e}")
        return finish(1)

    page_title = kit.page_title(kit.PAGES_DIR / "long-article.html")
    ok, active = kit.active_wait(ctx, KONSOLE_RE, timeout=10.0)
    if not step(
        "focus-konsole",
        "(fixture)",
        "Konsole is the active window before the overview opens "
        "(the overview pre-selects it, so a later Firefox activation "
        "can only come from the typed filter)",
        f"active_window={active!r}",
        ok,
    ):
        return finish(1)

    base_windows = kit.windows_snapshot(ctx)
    result["windows"]["baseline"] = base_windows
    matches = [w for w in base_windows if FILTER.lower() in w.lower()]
    result["filter_proof"]["baseline_titles_matching_filter"] = matches
    step(
        "one-window-matches-filter",
        FILTER,
        f"exactly one baseline window title contains {FILTER!r}",
        f"{len(matches)} of {len(base_windows)} windows",
        len(matches) == 1,
    )
    konsole_before, konsole_titles = kit.window_count_matching(ctx, KONSOLE_RE)
    pids_before = kit.proc_pids(ctx, "konsole")

    # -- 1. open the overview -------------------------------------------------
    result["phrases"].append([SHOW_OVERVIEW])
    try:
        inj1 = kit.inject(ctx, [SHOW_OVERVIEW])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b9/inject-open-overview: {e}")
        return finish(1)
    d = inj1.deliver(inj1.g_of(1))
    observed = (
        (
            f"route={d.get('route')} action={d.get('action')} "
            f"target={d.get('target')!r} app={d.get('app')!r} "
            f"error={d.get('error')!r}"
        )
        if d
        else "no deliver event"
    )
    ok = (
        bool(d)
        and d.get("route") == "command"
        and d.get("action") == "kde"
        and d.get("target") == "kwin/Overview"
    )
    step(
        "open-overview-event",
        SHOW_OVERVIEW,
        "deliver route=command action=kde target='kwin/Overview'",
        observed,
        ok,
    )
    ok, got = overview_open("after-open", True)
    step(
        "open-overview-effect",
        SHOW_OVERVIEW,
        "activeEffects contains overview",
        f"activeEffects={got!r}",
        ok,
    )
    try:
        shot_open = shots.take("overview-open")
    except ctx.probes.ProbeError as e:
        shot_open = ""
        ctx.fail(f"b9/shot-overview-open: {e}")

    # -- 2. dictate the window name ------------------------------------------
    result["phrases"].append([FILTER])
    try:
        inj2 = kit.inject(ctx, [FILTER])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b9/inject-dictate-name: {e}")
        return finish(1)
    g = inj2.g_of(1)
    routes = inj2.routes(g)
    rows = inj2.delivers(g)
    observed = (
        "; ".join(
            f"route={r.get('route')} app={r.get('app')!r} "
            f"overview={r.get('overview')!r} "
            f"error={r.get('error')!r}"
            for r in rows
        )
        or "none"
    )
    ok = routes == ["type"]
    step(
        "dictate-route-is-type",
        FILTER,
        "exactly one deliver route=type (the overview search field takes "
        "keystrokes, never the paste chord) — no route=paste",
        f"routes={routes} ({observed})",
        ok,
    )
    typed_row = rows[0] if rows else {}
    ok = "overview OPEN" in str(typed_row.get("overview", ""))
    step(
        "dictate-overview-probe",
        FILTER,
        "the type event's overview field records the probe seeing the overview open",
        f"overview={typed_row.get('overview')!r}",
        ok,
    )
    ok = bool(inj2.stderr_lines(r"typed \d+ chars into the open overview"))
    step(
        "dictate-stderr",
        FILTER,
        f"stderr 'typed {len(FILTER)} chars into the open overview'",
        " | ".join(inj2.stderr_lines(r"typed \d+ chars")) or "no typed line",
        ok,
    )
    ok, got = overview_open("after-dictate", True)
    step(
        "still-open-after-dictate",
        FILTER,
        "activeEffects still contains overview",
        f"activeEffects={got!r}",
        ok,
    )
    try:
        shot_filtered = shots.take("overview-filtered")
    except ctx.probes.ProbeError as e:
        shot_filtered = ""
        ctx.fail(f"b9/shot-overview-filtered: {e}")
    d_open = kit.digest(Path(shot_open)) if shot_open else {"error": "no shot"}
    d_filt = kit.digest(Path(shot_filtered)) if shot_filtered else {"error": "no shot"}
    result["filter_proof"]["shot_open"] = d_open
    result["filter_proof"]["shot_filtered"] = d_filt
    changed = bool(d_open.get("sha256")) and d_open.get("sha256") != d_filt.get("sha256")
    step(
        "filter-changed-the-screen",
        FILTER,
        "the overview screenshot differs from the unfiltered one (bytes: "
        "the only state that changed between the two shots is the "
        "overview's own filter)",
        f"open={d_open.get('sha256') or d_open.get('error')} "
        f"filtered={d_filt.get('sha256') or d_filt.get('error')}",
        changed,
    )

    # -- 3. enter activates the filtered match --------------------------------
    result["phrases"].append([ENTER])
    try:
        inj3 = kit.inject(ctx, [ENTER])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b9/inject-enter: {e}")
        return finish(1)
    d = inj3.deliver(inj3.g_of(1))
    observed = (
        (f"route={d.get('route')} action={d.get('action')} target={d.get('target')!r}")
        if d
        else "no deliver event"
    )
    ok = (
        bool(d)
        and d.get("route") == "command"
        and d.get("action") == "keys"
        and d.get("target") == "Return"
    )
    step("enter-event", ENTER, "deliver route=command action=keys target='Return'", observed, ok)
    ok, active = kit.active_wait(ctx, re.escape(page_title), timeout=12.0)
    step(
        "enter-activated-firefox",
        ENTER,
        f"active_window is the Firefox window ({page_title!r}) — the only "
        "window whose title carries the typed filter string",
        f"active_window={active!r}",
        ok,
    )
    result["filter_proof"]["active_window_after_enter"] = active
    ok, got = overview_open("after-enter", False, timeout=8.0)
    if not ok:
        notes.append(
            f"the overview did NOT close on Enter "
            f"(activeEffects={got!r}); the scenario continues with "
            f"it open — the re-open step handles either outcome"
        )

    # -- 4. back into the overview for the suppression rows -------------------
    if "overview" not in result["effects"].get("after-enter", "").lower():
        result["phrases"].append([SHOW_OVERVIEW])
        try:
            kit.inject(ctx, [SHOW_OVERVIEW])
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b9/inject-reopen-overview: {e}")
            return finish(1)
        ok, got = overview_open("after-reopen", True)
        if not step(
            "reopen-overview",
            SHOW_OVERVIEW,
            "activeEffects contains overview again",
            f"activeEffects={got!r}",
            ok,
        ):
            return finish(1)
        try:
            shots.take("overview-reopened")
        except ctx.probes.ProbeError as e:
            ctx.fail(f"b9/shot-overview-reopened: {e}")
    else:
        notes.append("overview was still open after Enter; no re-open needed")

    # -- 5. punctuation strip + the console-launch suppression ----------------
    phrases5 = [FILTER_TRAILING, "", OPEN_CONSOLE]
    result["phrases"].append(phrases5)
    try:
        inj5 = kit.inject(ctx, phrases5)
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b9/inject-suppression: {e}")
        return finish(1)
    g1, g2 = inj5.g_of(1), inj5.g_of(2)
    routes1 = inj5.routes(g1)
    ok = "type_trimmed" in routes1 and "type" in routes1
    step(
        "punctuation-strip",
        FILTER_TRAILING,
        "deliver route=type_trimmed then route=type (search_text() drops the "
        "trailing period before typing, or the search would match nothing)",
        f"routes={routes1}",
        ok,
    )
    rows2 = inj5.delivers(g2)
    routes2 = inj5.routes(g2)
    declined = [r for r in rows2 if r.get("route") == "command_declined"]
    observed = (
        "; ".join(
            f"route={r.get('route')} cmd={r.get('cmd')!r} "
            f"action={r.get('action')!r} "
            f"target={r.get('target')!r} "
            f"overview={r.get('overview')!r}"
            for r in rows2
        )
        or "none"
    )
    ok = (
        len(declined) == 1
        and declined[0].get("action") == "launch"
        and declined[0].get("target") == "konsole"
        and OPEN_CONSOLE in str(declined[0].get("cmd", ""))
    )
    step(
        "console-declined",
        OPEN_CONSOLE,
        "deliver route=command_declined with action=launch target=konsole "
        "(the ruling: a new Konsole must never open on top of the overview)",
        observed,
        ok,
    )
    ok = "type" in routes2 and "paste" not in routes2
    step(
        "console-typed",
        OPEN_CONSOLE,
        "the declined utterance then takes the dictation route as route=type "
        "(typed into the search field), never route=paste",
        f"routes={routes2}",
        ok,
    )
    ok = bool(inj5.stderr_lines(r"declined"))
    step(
        "console-declined-stderr",
        OPEN_CONSOLE,
        "stderr 'overview open — command ... declined'",
        " | ".join(inj5.stderr_lines(r"declined")) or "no decline line",
        ok,
    )
    after_windows = kit.windows_snapshot(ctx)
    result["windows"]["after_suppression"] = after_windows
    konsole_after, konsole_titles_after = kit.window_count_matching(ctx, KONSOLE_RE)
    pids_after = kit.proc_pids(ctx, "konsole")
    result["suppression"] = {
        "konsole_windows_before": konsole_before,
        "konsole_windows_after": konsole_after,
        "konsole_titles_before": konsole_titles,
        "konsole_titles_after": konsole_titles_after,
        "konsole_pids_before": sorted(pids_before),
        "konsole_pids_after": sorted(pids_after),
        "new_konsole_process": sorted(pids_after - pids_before),
    }
    ok = konsole_after == konsole_before
    step(
        "console-count-unchanged",
        OPEN_CONSOLE,
        f"Konsole window count unchanged ({konsole_before})",
        f"{konsole_after} (windows={konsole_titles_after})",
        ok,
    )
    if pids_after != pids_before:
        notes.append(
            f"a konsole PROCESS appeared without a window: "
            f"pids {sorted(pids_before)} -> {sorted(pids_after)}"
        )
    try:
        shots.take("after-suppression")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b9/shot-after-suppression: {e}")

    # -- 6. close it again ----------------------------------------------------
    result["phrases"].append([SHOW_OVERVIEW])
    try:
        kit.inject(ctx, [SHOW_OVERVIEW])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b9/inject-close-overview: {e}")
        return finish(1)
    ok, got = overview_open("after-close", False)
    step(
        "overview-closed",
        SHOW_OVERVIEW,
        "activeEffects no longer contains overview",
        f"activeEffects={got!r}",
        ok,
    )
    try:
        shots.take("overview-closed")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b9/shot-overview-closed: {e}")

    findings.append(
        "activeEffects tracks RUNNING effect instances: live "
        "2026-11-29 it reads exactly 'overview' with the view "
        "open and EMPTY after closing it (an enabled-set would "
        "list the whole effect stack and never be empty) — so "
        "the three *-effect steps ARE the decisive open/close "
        "signal. Read it via org.freedesktop.DBus.Properties."
        "Get: the direct iface.member qdbus form intermittently "
        "answers \"Cannot find 'org.kde.kwin.Effects'\" during "
        "scenario load although /Effects introspection lists "
        "the very interface, and an identical idle-time call "
        "with the same env succeeds (unexplained; the Get "
        "route is stable)"
    )
    findings.append(
        "window filtering is proven by the activation chain "
        "(one baseline title matches the filter, Enter activates "
        "that window, the screenshot pair differs), not by a "
        "KWin client-list diff: KWin exposes no overview filter "
        "state on DBus and the stdlib has no PNG decoder, so a "
        "pixel diff is out of reach in harness code"
    )
    notes.append(
        "one inject call per observation point: ctx.inject blocks "
        "and the screenshots/effects probes have to run between "
        "phrases"
    )
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b9_overview")
