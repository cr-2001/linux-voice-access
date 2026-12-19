#!/usr/bin/env python3
"""The paste gate on a real desktop (both stacks).

[exec] paste_gate = "on" is written into the guest's linux-voice-access.toml (the
value word since ; the shipped default is "off"), so
every inject run wires the production FocusGate at the deliver() seam
(inject_main.py step 7); a run whose streams never log "paste gate: on"
is not a run of this card and fails on the spot.

Harness fact: the gate lives INSIDE the inject
process and registers with the a11y bus only while that process runs —
and the a11y bus emits focused events on focus CHANGES. A window
activated before the inject started is invisible to that gate. So every
cell arms an in-guest delayed script (delayed_focus below) that raises +
focuses the target ~2 s into the run: the focus event then arrives while
the gate is listening, exactly like a user moving focus mid-utterance.

Fixture order (readiness-gated; the order IS the state):
  1. fixture.close_all() + seat unlocked (a locked surface falsifies AT-SPI)
  2. kit.enable_a11y(ctx)                        — before firefox starts
  3. guest config: paste_gate="on" + paste_gate_allow=[] (strict cell
     first); the allow default (konsole is
     restored before the konsole-default cell
  4. clipboard+PRIMARY seeded with the sentinel (b8 pattern): a refusal must
     leave BOTH byte-identical because nothing fires; an allowed paste must
     restore both
  5. apps up: konsole(1 tab), kate(scratch), dolphin, transmission,
     firefox(long-article.html)
  6. cells, refusals FIRST, then the pastes, konsole-default last. Focus
     moves are the desktop tools (xdotool on X11, the daemon's own uinput
     VirtualKeyboard on Wayland) plus the production focus-on command lane
     for page elements — one inject run per cell.

The matrix (EXPECT from the recorded decisions + the measured
bench artifact; the evidence ladder: EditableText interface + EDITABLE
state decides, role names never do; terminal refuses pre-evidence but
konsole ships allow-listed):

  REFUSE cells                            PASTE cells
    konsole-strict   explicit [] + the      kate-editor    editor answers
                     terminal role                           every evidence
    dolphin-fileview no focus event read ;
    ff-button        push button                             paste lands in
    transmission-    activation emits                        the saved file
                     nothing                                 on disk
    window                                     konsole-default  allow list,
    focus-lost       Notes field focused,                    focused object
                     another window                          dolphin-search
                     (refuses — stale or                     Ctrl+F 'text'
                     focus-lost reason)                      ff-urlbar
                                                             'combo box' (the
                                                             measured
                                                             correction)
                                                             ff-notes
                                                             Gecko 'entry'
                                                             (focus-on lane)
                                                             gtk-editable
                                                             x11: search
                                                             'text box';
                                                             wayland: probe
                                                             saw buttons
  Cells expected on BOTH stacks unless marked; the per-stack gtk-editable
  split cites probe rows (tests/bench/results/focus-gate-2026-12-08-*.jsonl).

Every leg tolerates BOTH flows both stacks measured):
an activation-driven verdict can lose 's freshness race (the
KWin identity push lands after the gate's read), and UNKNOWN now ARMS
instead of refusing. PASTE legs therefore end their phrase file with YES:
with no arm it is an ordinary 3-char dictation (every app-side reader
assert tolerates the suffix), with an arm it answers it and the phrase
pastes once. REFUSE legs get no YES: an armed refusal must end CANCELLED
at injector exit, nothing fired, nothing pasted — which the leg asserts
either way. Each leg's row records which flow ran ("flow": direct /
refused / armed-yes / armed-cancelled).

Per cell, ALL of: the deliver event for the dictation (route=paste_refused
+ reason, or route=paste; absent when the dictation armed), the visible
stderr line for the dictation ("NOT pasted — paste gate: <reason>" vs
"pasted 24 chars"), the clipboard/PRIMARY invariant, the
app-side effect where a reader exists (Konsole screen text must NOT carry
the phrase in the strict cell and MUST carry it in the default cell; the
Notes field MUST lead with it, and must NOT in focus-lost; the kate leg saves
its document and reads the phrase back from disk), and a
full-desktop screenshot named for the cell — the images are the
human-readable record (vision verification: every cell's shot is read by
the integrator).

Electron row: the guest image holds no Electron app (VSCodium absent) —
reported as skipped; Chromium (Blink) measured adjacent in the bench
probe. LibreWolf: not installed on the guests — same skip note.

Exit 0 = every step held on this stack.
"""

from __future__ import annotations

import math
import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s2_helpers import kit as kit2
    from s3_helpers import kit as kit3
else:
    from .s2_helpers import kit as kit2
    from .s3_helpers import kit as kit3

from lib import inject_main  # PHRASE_PAUSE_S: the run's real settle floor

DICT = "alpha bravo gate charlie"
YES = "yes"  # linux_voice_access.confirm.YES — answers an armed paste; otherwise an
# ordinary 3-char dictation the reader asserts tolerate
NOTES_NAME = "Notes field"
KATE_FILE = "/home/tester/e2e-b13-kate.txt"
GUEST_CONFIG = "/home/tester/linux_voice_access/linux-voice-access.toml"
KONSOLE_ID = "org.kde.konsole"
LONG_URL = kit3.LONG_URL
# Timing contract: an unpadded two-phrase run exits at ~boot+8 s and
# dictates at ~+5 s, while the armed focus move lands at ~+9 s, so NO
# focus change happens inside the run at all. Every externally-driven
# cell therefore pads the phrase file between warm-up and dictation with
# PAD blank lines (inject_main's documented extra-pause feature): the
# focus move lands ~8.5-10 s in (FOCUS_DELAY_S is armed BEFORE the
# kit3.inject ssh setup), the dictation at ~15 s — after the move, inside
# the run. The focus-on-lane cells (focus-lost, ff-notes) pad too: the
# daemon's atspi focus is applied inside the run, but the toolkit needs a
# beat to hand over keyboard focus; the pad is what focus-lost already
# relies on.
FOCUS_DELAY_S = 8.0
# the other window must land after the phrase-1 focus-on (Notes field,
# ~2.5 s in) and before the padded dictation (~15 s in) of focus-lost
FOCUS_LOST_DELAY_S = 11.0
WARMUP = "what can I click"


def pad_lines(pause_s: float) -> list[str]:
    """Blank lines between warm-up and dictation (inject_main's documented
    extra-pause feature), sized to span PAD_SPAN_S whatever settle floor the
    run uses — the timing contract above counts WALL SECONDS after run
    start, and the floor moved from 2.5 s to 0.5 s (the old fixed 5-line
    pad dictated at ~6 s, BEFORE the armed focus move landed, so externally
    -driven cells pasted into the still-focused previous window)."""
    return [""] * max(1, math.ceil(PAD_SPAN_S / pause_s))


PAD_SPAN_S = 12.5  # the pacing the contract measured at the old 2.5 s floor

# Expected direction per cell. A str
# = same on both stacks; a dict = per-stack, citing the measured rows.
EXPECT: dict[str, str | dict[str, str]] = {
    "konsole-strict": "refuse",  # explicit allow=[] -> terminal refusal
    "dolphin-fileview": "refuse",  # no focus event on activation
    "ff-button": "refuse",  # push button: no editable evidence
    "transmission-window": "refuse",  # activation emits no event
    "focus-lost": "refuse",  # focus moved away
    "kate-editor": "paste",  # editor answers every read;
    # lands via direct paste or arm -> yes
    "dolphin-search": "paste",  # Ctrl+F 'text' + evidence
    "ff-urlbar": "paste",  # 'combo box' + evidence (correction)
    "ff-notes": "paste",  # Gecko 'entry' + evidence
    "gtk-editable": {
        "x11": "paste",  # Tab x3 -> 'text box' + evidence
        "wayland": "paste",
    },  # ruled expectation; probe rows
    # show buttons -> report the
    # measured truth if it diverges
    "konsole-default": "paste",  # allow-list default, focused object
}


def set_gate(ctx, allow: list[str] | bool | None = True) -> None:
    """Idempotent [exec] rewrite of the guest config.
    allow=True  -> write no paste_gate_allow line (shipped default: konsole)
    allow=None  -> explicit empty list (strict: konsole refuses again)
    allow=[..]  -> explicit list. The repo copy is re-tared by sync_repo
    every run, so no restore dance is owed."""
    if allow is True:
        allow_line = ""
        label = "default (konsole allowed)"
    else:
        vals = "[]" if not allow else ('["' + '", "'.join(allow) + '"]')
        allow_line = "paste_gate_allow = " + vals + "\n"
        label = f"paste_gate_allow = {vals}"
    head = '[exec]\npaste_gate = "on"\n' + allow_line
    tail = '\n[exec]\npaste_gate = "on"\n' + allow_line
    py = (
        "import pathlib\n"
        f"p = pathlib.Path({GUEST_CONFIG!r})\n"
        "t = p.read_text()\n"
        "t = '\\n'.join(ln for ln in t.splitlines()"
        " if not ln.strip().startswith(('paste_gate', 'paste_gate_allow')))\n"
        "if '[exec]' in t:\n"
        f"    t = t.replace('[exec]', {head!r}, 1)\n"
        "else:\n"
        f"    t += {tail!r}\n"
        "p.write_text(t)\n"
        "print('GATE-CONFIG ok')\n"
    )
    out = ctx.g.sh("python3 - <<'B13CFG'\n" + py + "B13CFG\n")
    ctx.log(f"guest config: {out.strip()} ({label})")


def delayed_focus(
    ctx,
    title_rx: str,
    keys: tuple[str, ...] = (),
    delay: float = FOCUS_DELAY_S,
    click_at: tuple[int, int] | None = None,
) -> None:
    """Arm the focus move INSIDE the inject run: a detached in-guest script
    raises + focuses the target window (and types the given chords, then
    clicks at click_at) after `delay` seconds — while the gate is listening,
    like a real focus move. x11: xdotool (XTEST door). Wayland: kdotool
    activation (the a-suite's lane, braced ids) + the daemon's own uinput
    VirtualKeyboard for chords; clicks use xdotool vs guest_mouse.py.
    keys/click_at are the FRESHNESS RE-ANCHOR: a window
    activation emits its focused event BEFORE the activation push lands,
    so an activation-only move reads STALE at the paste. In-app focus
    changes re-emit focus without a push; on x11 (xdotool chords) Kate
    answers F4+F4 (terminal tool view open/close returns editor focus) —
    on the wayland chord lane 'F4' does NOT resolve (no keysym in
    linux_voice_access.uinput.KEYCODES: chord_tokens lower-cases the token and only
    'F4' is shipped), so the old wayland F4 re-anchor was a silent no-op
    (— the b13 kate leg no longer asks for
    keys). Konsole answers no keyboard chord at all (measured) and needs
    the click. See the paste cells below for which re-anchor each app
    got."""
    stack = getattr(ctx, "stack", "wayland")
    env = ctx.g.env_pre
    # Activation lanes: xdotool's POSIX engine
    # cannot compile the (?i) regexes, and kdotool search is unavailable
    # on the x11 guest (no kwin scripting object) though its
    # getactivewindow works there — so: x11 = wmctrl title search (GNU
    # grep -iE takes the (?i)-stripped pattern; titles carry the app
    # names: "~ : … — Konsole", "Home — Dolphin", "… — Kate",
    # "Transmission") + xdotool windowactivate; Wayland = the a-suite's
    # kdotool search/activate (braced ids are SYNTAX). Keys: xdotool
    # (XTEST) on x11, the daemon's own uinput VirtualKeyboard on Wayland.
    if stack == "x11":
        pat = title_rx.replace("(?i)", "")
        act = (
            f"wid=$(wmctrl -l | grep -iE {shlex.quote(pat)} | head -1 "
            "| awk '{print $1}'); xdotool windowactivate $wid"
        )
        keys_part = "".join(f"; sleep 0.5; xdotool key {shlex.quote(k)}" for k in keys)
        if click_at is not None:
            keys_part += f"; sleep 0.5; xdotool mousemove {click_at[0]} {click_at[1]} click 1"
    else:
        # kdotool search cannot take the (?i) prefix: the pattern is shipped
        # to the KWin scripting bridge and "(?i)konsole" kills the script
        # object mid-call ("No such object path /Scripting/Script1") and
        # the activation silently no-ops on it. So: enumerate windows
        # (the probes.py `--name .*` lane), match titles with grep -iE
        # on the stripped pattern, activate the braced KWin uuid
        # directly.
        pat = title_rx.replace("(?i)", "")
        act = (
            'for w in $(kdotool search --name ".*" 2>/dev/null); do '
            'n=$(kdotool getwindowname "$w" 2>/dev/null); '
            f'if printf "%s" "$n" | grep -qiE {shlex.quote(pat)}; then '
            'kdotool windowactivate "$w"; break; fi; done'
        )
        kb = (
            "import sys; sys.path.insert(0, '/home/tester/linux_voice_access/src'); "
            "from linux_voice_access.uinput import VirtualKeyboard; VirtualKeyboard()"
        )
        keys_part = "".join(
            f"; sleep 0.5; /home/tester/linux_voice_access/.venv/bin/python -c "
            f"{shlex.quote(kb + '.send_paste_chord(' + repr(k) + ')')}"
            for k in keys
        )
        if click_at is not None:
            keys_part += (
                "; sleep 0.5; /home/tester/linux_voice_access/.venv/bin/python "
                "/home/tester/linux_voice_access/tests/e2e/lib/guest_mouse.py "
                f"click {click_at[0]} {click_at[1]}"
            )
    script = f"sleep {delay}; {env} bash -c {shlex.quote(act + keys_part)}"
    out = ctx.g.sh_try(f"setsid bash -c {shlex.quote(script)} >/dev/null 2>&1 & echo ARMED")
    if not out.strip().endswith("ARMED"):
        ctx.fail(f"b13/delayed-focus({title_rx!r}): could not arm: {out[:120]}")


class Cell:
    """One matrix cell: focus setup -> one inject -> every assertion -> shot."""

    def __init__(self, ctx, name, notes):
        self.ctx = ctx
        self.name = name
        self.notes = notes
        exp = EXPECT[name]
        stack = getattr(ctx, "stack", "wayland")
        self.want = exp[stack] if isinstance(exp, dict) else exp
        self.row: dict = {"cell": name, "expect": self.want}
        self.inj = None

    def run(self, phrases: list[str], sentinel: str, pause: float | None = None) -> bool:
        ctx = self.ctx
        inj = self.inj = kit3.inject(ctx, phrases, pause=pause)
        # the injector prints its startup table (incl. the gate line) to
        # stdout; the daemon's visible refusal/paste lines go to stderr
        streams = f"{inj.stdout}\n{inj.stderr}"
        self.row["gate_wired"] = "paste gate: on" in streams
        if not self.row["gate_wired"]:
            ctx.fail(
                f"b13/{self.name}: injector streams never logged "
                "'paste gate: on' — this run did not measure the gate"
            )
            return False
        # the injector's phrase counter skips blank pause lines
        n = sum(1 for p in phrases if p.strip())
        # On both stacks, an activation-driven leg's
        # verdict can race the freshness rule (the KWin identity
        # push landing after the gate's verdict read), which makes the
        # paste-time verdict UNKNOWN. UNKNOWN does not
        # refuse and does not paste — it ARMS. So every leg handles both:
        # paste legs end their phrase file with YES (it answers the arm;
        # with no arm it is an ordinary 3-char dictation — tolerated),
        # and a refuse leg must show the arm ending CANCELLED with
        # nothing fired. The dictation phrase's own g tag separates the
        # DICT verdict from the YES side effects.
        asked = bool(phrases) and phrases[-1].strip() == YES
        gate_verdict = inj.g_of(n - 1 if asked else n)
        ev = inj.deliver(gate_verdict)
        route = str(ev.get("route")) if ev else ""
        reason = str(ev.get("reason") or "") if ev else ""
        self.row["route"] = route
        self.row["reason"] = reason
        self.row["deliver_app"] = ev.get("app") if ev else None
        refuse_lines = inj.stderr_lines(r"NOT pasted — paste gate")
        paste_lines = inj.stderr_lines(r"pasted \d+ chars")
        self.row["stderr_refuse"] = refuse_lines
        self.row["stderr_paste"] = paste_lines
        dict_pastes = [ln for ln in paste_lines if f"{len(DICT)} chars" in ln]
        armed = [
            e
            for e in inj.events
            if e.get("ev") == "confirm"
            and e.get("outcome") == "ARMED"
            and e.get("kind") == "paste"
            and e.get("g") == gate_verdict
        ]
        self.row["armed"] = bool(armed)
        if self.want == "refuse":
            if armed:
                # UNKNOWN armed instead of refusing: the utterance must
                # still land NOWHERE — no deliver event, no paste line,
                # and the injector's exit cancels the arm unfired.
                self.row["flow"] = "armed-cancelled"
                ok = (
                    ev is None
                    and paste_lines == []
                    and refuse_lines == []
                    and "CANCELLED" in streams
                )
            else:
                self.row["flow"] = "refused"
                ok = (
                    route == "paste_refused"
                    and bool(reason)
                    and len(refuse_lines) == 1
                    and reason in refuse_lines[0]
                    and paste_lines == []
                )
        else:  # paste leg — same shape for every paste cell incl. kate
            fired = [
                e
                for e in inj.events
                if e.get("ev") == "confirm"
                and e.get("outcome") == "FIRED"
                and e.get("kind") == "paste"
            ]
            if fired:
                # The daemon fires the stored paste BEFORE the router,
                # so the answering YES carries no deliver event of its
                # own — the arm+FIRED pair plus exactly one 24-char
                # paste line is the whole evidence the phrase landed.
                # A FIRED whose phrase never shows up on screen is the
                # leg's own failure, which the app-side reader asserts
                # below catches (a paste without a verified effect never
                # passes).
                self.row["flow"] = "armed-yes"
                ok = (
                    bool(armed) and len(fired) == 1 and len(dict_pastes) == 1 and refuse_lines == []
                )
            else:
                self.row["flow"] = "direct"
                ok = route == "paste" and len(dict_pastes) == 1
        # the clipboard invariant on every cell: refusals never touch it,
        # allowed pastes restore both selections to the sentinel
        ok_clip, _ = kit3.poll(lambda: kit3.clipboard_read(ctx) == sentinel, 6.0, 1.5)
        ok_prim, _ = kit3.poll(lambda: kit3.primary_read(ctx) == sentinel, 6.0, 1.5)
        self.row["clipboard_restored"] = ok_clip and ok_prim
        if not (ok_clip and ok_prim):
            ok = False
        return ok

    def wait_active(self, title_rx: str) -> bool:
        """The delayed focus move actually landed (active window matches)."""
        ok, active = kit3.active_wait(self.ctx, title_rx, timeout=12.0)
        if not ok:
            self.row["active_window"] = active
            self.ctx.fail(
                f"b13/{self.name}: the delayed focus move never "
                f"made a window matching {title_rx!r} active "
                f"({active!r})"
            )
        return ok

    def observed(self) -> str:
        return f"route={self.row.get('route')} reason={self.row.get('reason')!r}"


def run(ctx) -> int:
    art = ctx.art
    stack = getattr(ctx, "stack", "wayland")
    notes: list[str] = []
    findings: list[str] = []
    steps: list[dict] = []
    shots = kit3.Shots(ctx)
    result = {
        "scenario": "b13_paste_gate",
        "card": "VS-7",
        "stack": stack,
        "gate": "on (guest [exec].paste_gate, VS-82 value word); allow: "
        "default konsole (owner ruling), explicit [] for the "
        "strict cell",
        "ladder": "evidence: EditableText interface + EDITABLE state "
        "(ruling 2026-12-08); roles password text / terminal "
        "refuse pre-evidence; ALLOW re-verified at paste time "
        "with one GetState (owner ruling A)",
        "fixture_order": [
            "close_all + unlock seat",
            "enable_a11y",
            "gate ON + allow=[] (strict first)",
            "seed sentinel",
            "konsole+kate+dolphin+transmission+firefox up",
            "focus moves armed to land INSIDE each inject run",
        ],
        "expect": dict(EXPECT),
        "cells": steps,
        "notes": notes,
        "findings": findings,
        "screenshots": [],
        "skipped": {
            "electron": "no Electron app on the guest (VSCodium absent); "
            "Chromium/Blink measured as the adjacent in the "
            "bench probe (focus-gate-2026-12-08)",
            "librewolf": "not installed on the guest image",
        },
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        result["screenshots"] = shots.paths
        path = kit2.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(c: Cell, ok: bool) -> None:
        steps.append(
            {
                "cell": c.name,
                "ok": bool(ok),
                "observed": c.observed(),
                **{
                    k: v
                    for k, v in c.row.items()
                    if k
                    in (
                        "reason",
                        "route",
                        "notes_field",
                        "konsole_screen_has_dictation",
                        "clipboard_restored",
                        "allow_wired",
                        "flow",
                        "armed",
                        "kate_file_text",
                    )
                },
            }
        )
        if not ok:
            ctx.fail(f"b13/{c.name}: expected {c.want!r}, got {c.observed()}")

    def shot(c: Cell) -> None:
        try:
            p = shots.take(f"{stack}-{c.name}")
            for row in steps:
                if row["cell"] == c.name:
                    row["screenshot"] = p
        except ctx.probes.ProbeError as e:
            ctx.fail(f"b13/shot-{c.name}: screenshot failed: {e}")

    # -- fixture ---------------------------------------------------------------
    try:
        ctx.fixture.close_all()
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b13/fixture: close_all never settled: {e}")
        return finish(1)
    kit2.unlock_seat(ctx.g, ctx.fixture.qdbus())
    try:
        if ctx.probes.locked(ctx.g) != "no":
            ctx.fail(
                "b13/fixture: the seat stays locked — a locked surface "
                "falsifies AT-SPI focus (VM playbook)"
            )
            return finish(1)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b13/fixture: locked() unreadable: {e}")
        return finish(1)
    kit3.enable_a11y(ctx)
    set_gate(ctx, allow=None)  # strict first: konsole must refuse
    ctx.fixture.konsole_tabs(1, "VS-7")
    ctx.fixture.kate_window(KATE_FILE)
    ctx.fixture.dolphin("/home/tester")
    ctx.fixture.transmission()
    ctx.fixture.firefox_page(LONG_URL)

    sentinel = f"E2E-B13-SENTINEL-{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}"
    try:
        kit3.seed_selections(ctx, sentinel)
    except kit3.KitError as e:
        ctx.fail(f"b13/seed: {e}")
        return finish(1)

    cells = {name: Cell(ctx, name, notes) for name in EXPECT}

    # ============ REFUSALS FIRST (a refusal must change nothing) ==============
    # 1) Konsole with the allow list EXPLICITLY EMPTY: the terminal role
    # refuses pre-evidence (the strict posture the empty list buys back).
    # Same click re-anchor as the default cell: the refusal must name the
    # TERMINAL role, not the activation race's stale-cache coin flip.
    c = cells["konsole-strict"]
    delayed_focus(ctx, r"(?i)konsole", click_at=(640, 400))
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT], sentinel)
    if c.wait_active(r"(?i)konsole"):
        screen = ctx.fixture.konsole_screen_text()
        c.row["konsole_screen_has_dictation"] = bool(screen) and (DICT in screen)
        if screen and DICT in screen:
            ok = False
    step(c, ok)
    shot(c)

    # 2) Dolphin file view: window activation emits no focus event — the
    # gate refuses from the empty-or-stale cache, naming the class.
    c = cells["dolphin-fileview"]
    delayed_focus(ctx, r"(?i)Dolphin")
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT], sentinel)
    c.wait_active(r"(?i)Dolphin")
    step(c, ok)
    shot(c)

    # 3) Firefox page button: refuse — non-editable page content gets the
    # focus. The scroll+walk combo raced the phrase pacing on the primary
    # lane (walk hit the pre-scroll viewport -> "nothing clickable"), so
    # the deterministic lane is used: scroll the page bottom in, Tab twice
    # onto the subscribe button, then dictate.
    c = cells["ff-button"]
    delayed_focus(ctx, r"(?i)Mozilla Firefox", keys=("ctrl+End", "Tab", "Tab"))
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT], sentinel)
    c.wait_active(r"(?i)Mozilla Firefox")
    step(c, ok)
    shot(c)

    # 4) Transmission window: activation alone emits no focused event.
    c = cells["transmission-window"]
    delayed_focus(ctx, r"(?i)transmission")
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT], sentinel)
    c.wait_active(r"(?i)transmission")
    step(c, ok)
    shot(c)

    # 5) Focus lost mid-utterance: the Notes field is
    # focused by the production lane, ANOTHER window is activated while the
    # run is still pacing, the dictation must not paste anywhere.
    c = cells["focus-lost"]
    delayed_focus(ctx, r"(?i)Mozilla Firefox", keys=("ctrl+End",))
    delayed_focus(ctx, r"(?i)Dolphin", delay=FOCUS_LOST_DELAY_S)
    ok = c.run([f"focus on {NOTES_NAME}", *pad_lines(inject_main.PHRASE_PAUSE_S), DICT], sentinel)
    c.wait_active(r"(?i)Dolphin")
    field = read_notes(ctx, notes)
    c.row["notes_field"] = {"text": field.get("text"), "role": field.get("role")}
    if field.get("text"):
        ok = False  # nothing may have landed while focus was gone
    step(c, ok)
    shot(c)

    # ============================ PASTE CELLS =================================
    # 6) Kate editor: activation-only focus move, dictation, then the YES
    # phrase. Kate's editor ANSWERS every evidence read on both stacks
    # (bench rows below the leg: role 'text', EDITABLE+FOCUSED,
    # EditableText, GetText/caret/ext all ok, before and after input), so
    # the only way this leg lands as UNKNOWN is the freshness rule racing
    # the activation push ("focus cache is older than the last window
    # activation push"). Which branch runs is that race, not a defect:
    # direct paste (the common answer) or arm -> YES -> paste once. The
    # wayland chord lane cannot send F4 — uinput has no 'f4' keysym — so
    # the leg runs without a re-anchor. Both branches then prove the SAME
    # thing: exactly one 24-char paste AND the phrase inside the editor —
    # the document is saved (Ctrl+S) and read back from disk.
    c = cells["kate-editor"]
    delayed_focus(ctx, r"(?i)\bkate\b")
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel)
    if c.wait_active(r"(?i)\bkate\b"):
        save_kate(ctx)
        got = ctx.g.sh(f"cat {shlex.quote(KATE_FILE)} 2>/dev/null || true")
        c.row["kate_file_text"] = got.strip()[:120]
        if DICT not in got:
            ok = False
    step(c, ok)
    shot(c)

    # 7) Dolphin Ctrl+F search field: 'text' + evidence; the field visibly
    # filters the list on screen.
    c = cells["dolphin-search"]
    delayed_focus(ctx, r"(?i)Dolphin", keys=("ctrl+f",))
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel)
    c.wait_active(r"(?i)Dolphin")
    step(c, ok)
    shot(c)
    send_escape(ctx)

    # 8) Firefox URL bar (Ctrl+L): 'combo box' carrying the evidence pair —
    # PASTES under the corrected ladder.
    c = cells["ff-urlbar"]
    delayed_focus(ctx, r"(?i)Mozilla Firefox", keys=("ctrl+l",))
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel)
    c.wait_active(r"(?i)Mozilla Firefox")
    step(c, ok)
    shot(c)
    send_escape(ctx)

    # 9) Firefox Notes field: focus through the production atspi lane, then
    # dictate — the field must end up leading with the exact phrase (a YES
    # answering an arm may follow it in the field).
    c = cells["ff-notes"]
    delayed_focus(ctx, r"(?i)Mozilla Firefox", keys=("ctrl+End",))
    ok = c.run([f"focus on {NOTES_NAME}", *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel)
    c.wait_active(r"(?i)Mozilla Firefox")
    field = read_notes(ctx, notes)
    c.row["notes_field"] = {"text": field.get("text"), "role": field.get("role")}
    if not str(field.get("text") or "").startswith(DICT):
        ok = False
    step(c, ok)
    shot(c)

    # 10) GTK editable: Tab x3 reaches the search 'text box' (evidence ->
    # paste) on x11; the wayland probe measured push buttons on those stops,
    # the ruled expectation is paste — the run reports the measured truth.
    c = cells["gtk-editable"]
    delayed_focus(ctx, r"(?i)transmission", keys=("Tab", "Tab", "Tab"))
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel)
    c.wait_active(r"(?i)transmission")
    step(c, ok)
    shot(c)

    # 11) Konsole with the SHIPPED default allow list: the terminal pastes
    # (the focused-object force-allow), then the shell line is cleared.
    # The click inside the terminal body is the re-anchor: konsole emits
    # no focus event for any keyboard chord, the
    # click re-emits terminal focus push-free so the force-allow reads a
    # FRESH terminal verdict instead of the activation race's coin flip.
    c = cells["konsole-default"]
    set_gate(ctx)  # allow default (konsole) restored
    delayed_focus(ctx, r"(?i)konsole", click_at=(640, 400))
    # 1.5 s settle here: the paste must land before konsole_screen_text reads
    # the terminal (the 0.5 s floor probe showed a read-before-paint race).
    ok = c.run([WARMUP, *pad_lines(inject_main.PHRASE_PAUSE_S), DICT, YES], sentinel, pause=1.5)
    c.row["allow_wired"] = "paste_gate_allow: " + KONSOLE_ID in f"{c.inj.stdout}\n{c.inj.stderr}"
    if not c.row["allow_wired"]:
        ok = False
    if c.wait_active(r"(?i)konsole"):
        screen = ctx.fixture.konsole_screen_text()
        if not (screen and DICT in screen):
            # the AT-SPI screen text can lag the paste render; give it a
            # bounded retry before calling the landing missing
            kit3.poll(lambda: DICT in (ctx.fixture.konsole_screen_text() or ""), 6.0, 1.5)
            screen = ctx.fixture.konsole_screen_text()
        c.row["konsole_screen_has_dictation"] = bool(screen) and (DICT in screen)
        if not (screen and DICT in screen):
            ok = False
    step(c, ok)
    shot(c)
    delayed_focus(ctx, r"(?i)konsole", keys=("ctrl+c",), delay=0.2)
    time.sleep(2.0)  # let the clear land before teardown

    # teardown: the config edit self-restores at the next sync_repo; leave
    # the desktop as found minus our apps.
    ctx.g.sh_try("pkill -x konsole; pkill -x kate; pkill -x dolphin; true")
    ctx.g.sh_try("pkill -f 'transmission[-]gtk'; pkill -x firefox; true")
    return finish(0 if not ctx.failed_steps else 1)


def send_escape(ctx) -> None:
    if getattr(ctx, "stack", "wayland") == "x11":
        ctx.g.sh_try(f"{ctx.g.env_pre} xdotool key Escape")


def save_kate(ctx) -> None:
    """Ctrl+S into the focused Kate: the kate leg reads the pasted
    characters back from the document on disk, and a saved buffer leaves
    no session-restore dialog for the next run. x11: xdotool (the XTEST
    door, same as send_escape); wayland: the daemon's own uinput
    VirtualKeyboard lane — 'ctrl+s' resolves there; 'F4' does NOT (no
    keysym in uinput.KEYCODES — why the old F4 re-anchor silently
    no-op'd on the wayland lane)."""
    if getattr(ctx, "stack", "wayland") == "x11":
        ctx.g.sh_try(f"{ctx.g.env_pre} xdotool key ctrl+s")
    else:
        kb = (
            "import sys; sys.path.insert(0, '/home/tester/linux_voice_access/src'); "
            "from linux_voice_access.uinput import VirtualKeyboard; "
            "VirtualKeyboard().send_paste_chord('ctrl+s')"
        )
        ctx.g.sh_try(f"/home/tester/linux_voice_access/.venv/bin/python -c {shlex.quote(kb)}")
    time.sleep(1.5)  # the save write lands before the cat


def read_notes(ctx, notes: list[str]) -> dict:
    """What the fixture page's Notes field contains (b8's reader, retried
    while empty — a paste can land a beat after the chord)."""
    field = {"text": None}
    for attempt in range(3):
        try:
            raw = kit3.run_guest_py(
                ctx,
                "field_text.py",
                ("--app", "firefox", "--name", NOTES_NAME, "--cap", "5000", "--budget", "45"),
                timeout=150,
            )
        except kit3.KitError as e:
            notes.append(f"field_text read attempt {attempt + 1}: {e}")
            continue
        rows = [r for r in kit3.jsonl(raw) if r.get("kind") != "summary"]
        entries = [r for r in rows if r.get("entry_role")] or rows
        if entries:
            field = entries[0]
        if field.get("text"):
            break
    return field


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b13_paste_gate")
