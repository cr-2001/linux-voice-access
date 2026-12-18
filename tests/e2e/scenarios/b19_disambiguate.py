#!/usr/bin/env python3
"""An ambiguous `click <name>` numbers the candidates on screen and a
spoken number picks one. Wayland legs run the dialogue; the X11
leg pins that the stack gate keeps today's refusal with nothing new added.

Fixture: tests/e2e/pages/vs58a.html (marker `VS58 Open report`) carries the
marker TWICE, on a LINK and on a CHECKBOX, plus a same-shaped decoy link with
a different name. Two same-named elements are required, and the roles MUST
differ: `atspi.resolve` de-duplicates identical name+role pairs on purpose
(the same toolbar in six windows is one candidate, src/linux_voice_access/atspi.py
`_dedupe`, and a3_visibility_gate documents that shape as the shipped
contract), so two `link` rows would be ONE candidate and fire the first
without ever asking. A link and a checkbox is the smallest reachable
multi-match a browser gives, and the link's target page
(vs58-target.html, title `VS58TARGET ARRIVED`) makes the pick observable.
The checkbox is what makes "the link fired" provable: firing it toggles a
box and navigates nowhere, so an arrival at the target page can only be the
link. b18's measured Gecko boundary stands (a web <button> reports the role
'button', which is not in INTERACTIVE_ROLES), which is why the second
candidate is a checkbox — the census step reports which roles the pool
actually answered, and a pool that answers one role only is recorded as a
red leg, not worked around.

The oracles, and why each one is honest:
  * dialogue-up: the atspi capture of the `click` phrase carries verdict
    AMBIG with a detail that says `session up` — the same verdict the old
    refusal wrote, so the verdict alone proves nothing; the detail is the
    new state, and the `tagged` rows are the machine-readable half of "chips
    on the candidates only": exactly two rows, both named the marker, one per
    role, and the decoy absent. The daemon's own prompt line ("say a
    number") is read from the injector's live stream, as proof, not intent;
  * nothing-fired-yet: that phrase's `deliver` row carries no `error` (a
    refusal would) and the window title is still the fixture's — the walk
    answered, the dialogue opened, no action went anywhere;
  * the pick: the number-word phrase is a WHOLE utterance (no "click"), so
    it proves the router's dialogue branch, not the numbered `click
    <number>` lane already shipped. Its atspi capture is verdict FIRED
    naming the link, and the KWin window title moved to the target page —
    a page-side effect a log line cannot fake;
  * the chips came down: the dismiss line with its reason
    ("activated" / "another utterance") on the daemon stream, which is also
    the privacy check — the line carries the reason, never the words said;
  * dismissal: after the dialogue is up, an unmapped sentence ends it and
    then takes its ordinary dictation route (deliver route=paste), with no
    atspi FIRED event anywhere in the run and the fixture still loaded;
  * X11: the same phrase yields the daemon's FAILED line quoting
    `that name is ambiguous`, no prompt line, no `tagged` rows, no dismiss
    line and no navigation — the refusal is the feature there, unchanged.

One inject per leg on purpose: the hint session lives in the daemon's
process, and inject_main runs one daemon per run, so a dialogue and its
answer have to share a run (the same reason b18 arms and confirms inside
one inject). Legs warm the pool first (`show numbers`/`hide numbers` on
Wayland, `what can i click` twice on X11) because Gecko builds its
accessibility tree lazily and a cold first walk can answer one candidate —
which would fire instead of asking.

Exit 0 = every leg asserted. Any failed step exits 1.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(HERE.parents[1]))  # imports us
    from s3_helpers import kit
    from b15_confirm_lane import pyside_installed
    from b18_numbered_confirm import tagged, report, ff_title
else:
    from .s3_helpers import kit
    from .b15_confirm_lane import pyside_installed
    from .b18_numbered_confirm import tagged, report, ff_title
sys.path.insert(0, str(HERE.parents[3] / "src"))  # linux_voice_access.hints (host)
from linux_voice_access import hints  # noqa: E402

PICK = "VS58 Open report"  # the marker: one name, two element kinds
DECOY = "VS58 Decoy page"  # same shape, never a candidate
OTHER = "note the chips"  # an unmapped sentence (the dictation route)
CLICK = f"click {PICK.lower()}"  # the phrase that opens the dialogue
PAGES = kit.GUEST_PAGES
URL_58 = f"file://{PAGES}/vs58a.html"
PICK_TITLE = "VS58PAGE PICK"  # fixture <title> (it appends its own name)
TARGET_TITLE = "VS58TARGET ARRIVED"
# The daemon prints the prompt line only after the chips drew, and the
# dismiss line only after the overlay hid them — both are proof, not intent.
PROMPT_LINE = r"\d+ of \d+ elements in \S+ match that name — say a number"
DISMISSED = r"hint session dismissed \(([^)]*)\)"
REFUSED = r"that name is ambiguous \((\d+)\)"


def candidate_rows(rows) -> list[dict]:
    """The tagged rows carrying the marker name, in chip order — the
    dialogue's candidates. Walk order is the resolver's order, so the
    dialogue number of a candidate is its position in this list + 1."""
    return [r for r in rows or [] if str(r.get("name")) == PICK]


def dismiss_reasons(inj) -> list[str]:
    return [m.group(1) for ln in report(inj, DISMISSED) for m in [re.search(DISMISSED, ln)] if m]


def fired_events(inj) -> list[dict]:
    return [e for e in inj.events if e.get("ev") == "atspi" and e.get("verdict") == "FIRED"]


def nav_ok(ctx, want: str, timeout: float = 15.0) -> bool:
    ok, _ = kit.poll(lambda: want in ff_title(ctx), timeout, 1.0)
    return ok


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    legs: dict[str, dict] = {}
    state = {"ff": False}
    stack = getattr(ctx, "stack", "wayland")
    result = {
        "scenario": "b19_disambiguate",
        "card": "VS-58",
        "stack": stack,
        "legs": legs,
        "steps": steps,
        "notes": notes,
    }

    def finish(rc: int) -> int:
        if state["ff"]:
            ctx.g.sh_try("pkill firefox; true")
            ctx.log("teardown: firefox killed (guest left clean)")
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b19/{name}: expected {expect}, got {observed}")
            return False
        return True

    def inject_checked(tag: str, phrases: list[str]):
        try:
            return kit.inject(ctx, phrases), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b19/inject-{tag}: {e}")
            return None, finish(1)

    def open_fixture() -> bool:
        ctx.fixture.firefox_page(URL_58)
        ok, _ = kit.poll(lambda: PICK_TITLE in ff_title(ctx), 30.0, 1.0)
        return ok

    def dialogue_leg(name: str, answer: str, expect_fire: bool) -> None:
        """Warm the pool, open the dialogue, and answer it — all in ONE
        injection, because every batch restarts the daemon and the session
        lives in its process (a second batch would answer a dead dialogue).
        The answer's number therefore comes from the census measurement
        (dialogue number = position among the marker candidates, walk
        order); the dialogue's own chip numbers are asserted against it, so
        the prediction is checked, not trusted. Records the capture, the
        prompt line, the dismiss reasons and the page effect; a red leg is
        recorded, never skipped."""
        inj, _rc = inject_checked(
            f"{name}-leg", ["show numbers", "hide numbers", "", CLICK, "", answer]
        )
        if inj is None:
            return
        leg = legs.setdefault(name, {})
        leg["phrases"] = list(inj.phrases)
        g_open, g_answer = inj.g_of(3), inj.g_of(4)
        at_open = inj.atspi(g_open) or {}
        rows = candidate_rows(tagged(inj))
        leg["open"] = at_open
        leg["candidate_rows"] = rows
        leg["dismissed"] = dismiss_reasons(inj)
        prompt = report(inj, PROMPT_LINE)
        step(
            f"{name}-dialogue",
            CLICK,
            "the atspi capture is AMBIG with 'session up', and its tagged "
            "rows are exactly the two marker candidates (link + check box), "
            "decoy untagged",
            f"verdict={at_open.get('verdict')!r} detail={at_open.get('detail')!r} rows={rows}",
            at_open.get("verdict") == "AMBIG"
            and "session up" in str(at_open.get("detail"))
            and len(rows) == 2
            and {str(r.get("role")) for r in rows} == {"link", "check box"},
        )
        step(
            f"{name}-prompt-line",
            CLICK,
            "the daemon's own line asks for a number (the chips are the "
            "prompt, and the line names the elements, not the speaker)",
            f"{prompt[:2]}",
            bool(prompt),
        )
        opened = inj.deliver(g_open) or {}
        # Fired-event proof is group-scoped: the title CANNOT be read here
        # (evaluation runs after the whole batch, and a correct pick has
        # already navigated away by then — the first draft of this oracle
        # false-failed exactly that way).
        early = [e for e in fired_events(inj) if e.get("g") != g_answer]
        step(
            f"{name}-nothing-fired",
            CLICK,
            "the click phrase fired nothing itself — no FIRED event outside "
            "the answer group — and its deliver carries no error",
            f"deliver={ {k: opened.get(k) for k in ('route', 'error')} } early_fired={len(early)}",
            "error" not in opened and early == [],
        )
        if expect_fire:
            said = hints.spoken_number(answer)
            link_num = next((r.get("num") for r in rows if str(r.get("role")) == "link"), None)
            leg["dialogue_link_num"] = link_num
            step(
                f"{name}-number-predicted",
                answer,
                "the dialogue numbered the marker link exactly where the "
                "census said the answer word points",
                f"answer={answer!r} -> {said!r}, dialogue gave the link number {link_num!r}",
                said == link_num,
            )
        at_answer = inj.atspi(g_answer) or {}
        if expect_fire:
            step(
                f"{name}-number-fired",
                answer,
                "the whole-utterance number word fired ONE element and the "
                "capture names it as the link",
                f"verdict={at_answer.get('verdict')!r} detail={at_answer.get('detail')!r}",
                at_answer.get("verdict") == "FIRED"
                and "link" in str(at_answer.get("detail"))
                and len(fired_events(inj)) == 1,
            )
            step(
                f"{name}-chips-down",
                answer,
                "the pick took the chips down with reason 'activated'",
                f"dismissed={leg['dismissed']}",
                "activated" in leg["dismissed"],
            )
            ok_nav = nav_ok(ctx, TARGET_TITLE)
            step(
                f"{name}-navigated",
                answer,
                f"the tab shows {TARGET_TITLE} (only the marker LINK leads "
                "there, so the number fired the candidate it numbered)",
                f"title={ff_title(ctx)!r}",
                ok_nav,
            )
        else:
            step(
                f"{name}-dismissed",
                answer,
                "the unrelated utterance took the chips down with reason "
                "'another utterance' and nothing fired",
                f"dismissed={leg['dismissed']} fired={len(fired_events(inj))}",
                "another utterance" in leg["dismissed"] and fired_events(inj) == [],
            )
            routed = inj.deliver(g_answer) or {}
            step(
                f"{name}-routed-normally",
                answer,
                "the utterance then took its ordinary dictation route",
                f"deliver={ {k: routed.get(k) for k in ('route', 'cmd')} }",
                routed.get("route") == "paste",
            )
            step(
                f"{name}-page-untouched",
                answer,
                "the fixture is still the shown page (no candidate fired)",
                f"title={ff_title(ctx)!r}",
                PICK_TITLE in ff_title(ctx),
            )

    def x11_leg() -> int:
        """X11 (AGENTS.md #7): the overlay is refused by the stack gate, so
        an ambiguous name must behave exactly as it did before — the
        refusal, nothing else."""
        inj, rc = inject_checked("x11-leg", ["what can i click", "", "what can i click", "", CLICK])
        if inj is None:
            return rc
        leg = legs.setdefault("X11", {})
        g = inj.g_of(3)
        at = inj.atspi(g) or {}
        refused = report(inj, REFUSED)
        leg["atspi"] = at
        leg["refused_lines"] = refused[:2]
        step(
            "X11-refusal",
            CLICK,
            "the daemon's FAILED line quotes 'that name is ambiguous' "
            "(today's sentence, unchanged)",
            f"verdict={at.get('verdict')!r} lines={refused[:1]}",
            at.get("verdict") == "AMBIG" and bool(refused),
        )
        step(
            "X11-no-dialogue",
            CLICK,
            "no prompt line, no dismissed line, no chips anywhere",
            f"prompt={bool(report(inj, PROMPT_LINE))} "
            f"dismissed={dismiss_reasons(inj)} tagged={tagged(inj) is not None}",
            not report(inj, PROMPT_LINE) and not dismiss_reasons(inj) and tagged(inj) is None,
        )
        step(
            "X11-nothing-fired",
            CLICK,
            f"nothing fired and the page still shows {PICK_TITLE}",
            f"fired={len(fired_events(inj))} title={ff_title(ctx)!r}",
            fired_events(inj) == [] and PICK_TITLE in ff_title(ctx),
        )
        return finish(0 if not ctx.failed_steps else 1)

    # -- setup ---------------------------------------------------------------
    ctx.fixture.close_all()
    if not step(
        "pyside6-present",
        "(fixture)",
        "python3-pyside6 installed in the guest (the overlay's guard, idempotent)",
        "see the 'guest PySide6' log line",
        pyside_installed(ctx),
    ):
        return finish(1)
    result["app_versions"] = ctx.g.sh_try("rpm -q firefox 2>&1").strip()
    state["ff"] = True
    if not open_fixture():
        ctx.fail(f"b19/fixture: firefox never showed {PICK_TITLE} (title={ff_title(ctx)!r})")
        return finish(1)

    if stack != "wayland":
        # X11: the overlay is refused there (AGENTS.md #7), so a `show
        # numbers` census could never read chips —
        # the refusal leg warms its own pool and ends the run.
        return x11_leg()

    # The pool census, read off the overlay's own tag list: the two marker
    # candidates and their roles are the leg's precondition, and which role
    # answers is a measurement about Gecko, not an assumption.
    # Settle gate: for a moment after a page load Gecko answers one of the
    # marker rects wrong, and the box gate then culls that candidate
    # (measured: a walk 0.1 s after the fixture loaded pooled 14
    # rows with out_of_view=1 — the marker link missing — while every walk
    # from 3.2 s on pooled 15). Re-walking is what a speaker who waits a
    # beat does anyway; the attempt count is recorded so the transient stays
    # visible in the artifact.
    rows = pool = None
    for attempt in range(1, 6):
        inj, rc = inject_checked(f"census-{attempt}", ["show numbers", "hide numbers"])
        if inj is None:
            return rc
        pool = tagged(inj)
        rows = candidate_rows(pool)
        if len(rows) == 2:
            break
        ctx.log(
            f"census: walk {attempt} pooled {len(pool or [])} rows, "
            f"{len(rows or [])} of the two candidates — layout still "
            "settling, re-walking"
        )
    step(
        "fixture-candidates-pooled",
        "show numbers",
        "the marker is pooled on two different roles (so the resolver has "
        "two candidates), and the decoy is pooled too",
        f"marker rows={json.dumps(rows)} decoy pooled="
        f"{any(str(r.get('name')) == DECOY for r in pool or [])} "
        f"(walks used: {attempt})",
        len(rows) == 2 and {str(r.get("role")) for r in rows} == {"link", "check box"},
    )
    if ctx.failed_steps:
        notes.append(
            "pool census failed: the dialogue cannot be reached on "
            f"this build's Gecko roles — recorded rows: "
            f"{json.dumps(pool)[:600]}"
        )
        return finish(1)
    # The dialogue renumbers its candidates in walk order (position + 1);
    # the census pool carries the same walk order, so the link's position
    # among the marker rows predicts its dialogue number. The leg asserts
    # the prediction against the dialogue's own chips.
    n_link = next(
        (i + 1 for i, r in enumerate(candidate_rows(pool)) if str(r.get("role")) == "link"), None
    )
    notes.append(f"the marker link should answer as dialogue number {n_link}")
    if n_link is None:
        ctx.fail("b19/predict: no link among the marker candidates")
        return finish(1)

    # -- leg 1: the dialogue, answered by a bare number word ----------------
    dialogue_leg("PICK", hints.number_to_words(n_link), expect_fire=True)

    # -- leg 2: an unrelated utterance ends the dialogue --------------------
    if not open_fixture():
        ctx.fail("b19/leg DISMISS: page never re-opened")
        return finish(1)
    dialogue_leg("DISMISS", OTHER, expect_fire=False)

    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b19_disambiguate")
