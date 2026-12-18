#!/usr/bin/env python3
"""The three voice-switched router modes.

The reserved switch phrases ('command mode', 'default mode',
'dictation mode') change what the ROUTER does with everything after them,
at the deliver seam both stacks share. Kate is the witness app: its
document, saved with Ctrl+S and read back from disk (b13's kate recipe),
shows exactly which utterances became text.

Phrase sequence and the shipped behavior each row proves:
  1. `page down`      default mode (startup): map hit fires the keys
                      row (route=command) — and inserts no text.
  2. `command mode`   reserved switch: route=router_mode target=command.
  3. `the quick brown fox`
                      command-mode miss: route=dictate_refused — nothing
                      typed, nothing pasted; the phrase must NOT appear
                      in the document.
  4. `dictation mode` reserved switch recognized with the router hot:
                      route=router_mode target=dictation.
  5. `page down`      dictation mode: the SAME map phrase is words now —
                      route=router_off then route=paste; the document
                      gains the literal words and this is the only time
                      the phrase ever lands as text (count == 1).
  6. `default mode`   route=router_mode target=default.
  7. `hello from the pilot`
                      default mode miss: route=paste; the words land.

The three switch phrases never pass through as text: no line of the
document contains the word "mode" at the end.

Exit 0 = every step held on this stack.
"""

from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s3_helpers import kit
else:
    from .s3_helpers import kit

KATE_FILE = "/home/tester/e2e-b20-kate.txt"
PAGE = "page down"
FOX = "the quick brown fox"
HELLO = "hello from the pilot"
PHRASES = [PAGE, "command mode", FOX, "dictation mode", PAGE, "default mode", HELLO]


def save_kate(ctx) -> None:
    """Ctrl+S into the focused Kate (b13's recipe): x11 xdotool (XTEST),
    wayland the daemon's own uinput VirtualKeyboard lane."""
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


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    result = {
        "scenario": "b20_three_modes",
        "card": "VS-4.4",
        "phrases": [PHRASES],
        "steps": steps,
        "notes": notes,
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str, ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b20/{name}: expected {expect}, got {observed}")
            return False
        return True

    # -- setup: kate on a SEED file, focused --------------------------------
    ctx.fixture.close_all()
    # The Xwayland Video Bridge must not run for this witness: restoring a
    # clipboard whose last owner was X11-side wakes the bridge, and its
    # placeholder window takes activation, so later dictations land on the
    # bridge instead of the fixture.
    # Same class of bedrock as b13's abrt mask; kate then never lost a chord.
    ctx.g.sh_try(
        "systemctl --user mask --now "
        "'app-org.kde.xwaylandvideobridge@*' 2>/dev/null; "
        "pkill -f xwaylandvideobridge; true"
    )
    time.sleep(1)
    # Clipboard pre-clear: the first paste's restore then restores a
    # wayland-owned value — the X11 fetch path never runs mid-scenario.
    # setsid + redirects: wl-copy keeps ownership after its parent exits,
    # so a bare pipe would hold the ssh channel open until the 120 s ssh
    # timeout (measured: first fixed run died exactly there).
    ctx.g.sh_try(
        f"setsid bash -c \"printf 'b20-preclear' | "
        f'{ctx.g.env_pre} wl-copy" </dev/null >/dev/null 2>&1 '
        "& sleep 1"
    )
    ctx.g.sh(f"printf 'SEED\\n' > {KATE_FILE}")
    ctx.fixture.kate_window(KATE_FILE)
    ctx.fixture.focus_window(r"(?i)\bkate\b")
    fok, fname = kit.active_wait(ctx, r"(?i)\bkate\b", 12.0)
    if not step(
        "focus-kate-window", "(fixture)", "the kate window is the active window", fname, fok
    ):
        return finish(1)

    # -- the seven-phrase sequence ------------------------------------------
    try:
        inj = kit.inject(ctx, PHRASES)
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b20/inject-sequence: {e}")
        return finish(1)

    def routes(i: int) -> list[str]:
        return inj.routes(inj.g_of(i))

    r1 = routes(1)
    step(
        "default-hit-fires",
        PAGE,
        "route=command (keys row fires)",
        f"routes={r1}",
        r1 == ["command"],
    )
    d2 = inj.deliver(inj.g_of(2)) or {}
    step(
        "switch-command-mode",
        "command mode",
        "route=router_mode target=command",
        f"routes={routes(2)} target={d2.get('target')}",
        routes(2) == ["router_mode"] and d2.get("target") == "command",
    )
    d3 = inj.deliver(inj.g_of(3)) or {}
    step(
        "command-mode-refuses-miss",
        FOX,
        "route=dictate_refused reason='command mode'",
        f"routes={routes(3)} reason={d3.get('reason')}",
        routes(3) == ["dictate_refused"] and d3.get("reason") == "command mode",
    )
    step(
        "refusal-line",
        FOX,
        "stderr: utterance NOT dictated — command mode",
        f"lines={inj.stderr_lines('NOT dictated')}",
        bool(inj.stderr_lines(r"NOT dictated — command mode")),
    )
    d4 = inj.deliver(inj.g_of(4)) or {}
    step(
        "switch-from-command-mode",
        "dictation mode",
        "route=router_mode target=dictation (switch works while command mode holds)",
        f"routes={routes(4)} target={d4.get('target')}",
        routes(4) == ["router_mode"] and d4.get("target") == "dictation",
    )
    r5 = routes(5)
    step(
        "dictation-mode-types-map-phrase",
        PAGE,
        "route=router_off then route=paste (the map phrase becomes words)",
        f"routes={r5}",
        r5 == ["router_off", "paste"],
    )
    d6 = inj.deliver(inj.g_of(6)) or {}
    step(
        "switch-back-to-default",
        "default mode",
        "route=router_mode target=default",
        f"routes={routes(6)} target={d6.get('target')}",
        routes(6) == ["router_mode"] and d6.get("target") == "default",
    )
    r7 = routes(7)
    step("default-miss-pastes", HELLO, "route=paste", f"routes={r7}", r7 == ["paste"])

    # -- the document is the witness ------------------------------------------
    alive = "kate" in str(ctx.probes.windows(ctx.g)).lower()
    step(
        "witness-kate-still-open",
        "(fixture)",
        "the kate window is still open when the sequence ends",
        f"alive={alive}",
        alive,
    )
    ctx.fixture.focus_window(r"(?i)\bkate\b")
    kit.active_wait(ctx, r"(?i)\bkate\b", 8.0)
    save_kate(ctx)
    text = ctx.g.sh_try(f"cat {KATE_FILE}")
    result["kate_file_text"] = text.strip()[:200]
    step(
        "doc-has-literal-page-down-exactly-once",
        PAGE,
        "'page down' appears exactly once (only the dictation-mode copy "
        "reaches the document; the default-mode hit fired and never typed)",
        f"count={text.lower().count('page down')}",
        text.lower().count("page down") == 1,
    )
    step(
        "doc-has-default-paste",
        HELLO,
        "'hello from the pilot' is in the document",
        f"text={text.strip()[:120]!r}",
        "hello from the pilot" in text.lower(),
    )
    step(
        "doc-lacks-refused-miss",
        FOX,
        "'quick brown' is NOT in the document (command mode refused it)",
        f"text={text.strip()[:120]!r}",
        "quick brown" not in text.lower(),
    )
    step(
        "doc-lacks-switch-words",
        "(sequence)",
        'no "mode" anywhere: the three switch phrases never pass through as text',
        f"text={text.strip()[:120]!r}",
        "mode" not in text.lower(),
    )
    step(
        "doc-seed-intact",
        "(fixture)",
        "the SEED line survived the run",
        f"text={text.strip()[:120]!r}",
        text.startswith("SEED"),
    )
    ctx.probes.screenshot(ctx.g, ctx.art / "b20-end.png")
    notes.append(
        "Router mode lives in deliver(); this scenario drives it "
        "through the inject seam (inject_main now wires the same "
        "RouterMode holder the daemon builds). The real-daemon "
        "audio pilot ran first (2026-12-13): espeak phrases "
        "through the fake-mic shim switched all three modes with "
        "the same document evidence — tests/bench/results/ records it."
    )

    # -- cleanup gate ----------------------------------------------------------
    ctx.fixture.close_all()
    gone, _ = kit.poll(lambda: "kate" not in str(ctx.probes.windows(ctx.g)).lower(), 20.0, 2.0)
    step("cleanup-kate-gone", "(fixture)", "the kate window disappears", f"gone={gone}", gone)
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b20_three_modes")
