#!/usr/bin/env python3
"""The screen-lock drill: lock guard + auto-resume.

Two parts, no audio:

  Part A — the injector lane (daemon DEAD, lock_gate=None by design):
    baseline LockedHint no -> deliver "lock" (map: say="lock",
    action=kde, target="ksmserver/Lock Session") -> LockedHint yes
    within 15 s -> harness unlock (the seat0 dance formalized from
    scripts/e2e_replay.py: sudo loginctl unlock-session <seat0 sid> +
    ksmserver SetLock false). The unlock runs in a finally: every lock
    step leaves the desktop unlocked.

  Part B — the production daemon, NO injector (the guard lives in the
    daemon, so the injector — which deliberately runs unguarded — must
    be gone): start the daemon like scripts/e2e_replay.start_daemon,
    unit vc-e2e-b11, the fake pw-record shim on PATH feeding a
    generated 120 s SILENCE wav (16 kHz mono s16le, written in-guest
    with the wave module; the shim demands chunk-*.wav of exactly that
    shape), LINUX_VOICE_ACCESS_DEBUG_DIR set, ready = "activation: Toggle ready"
    in the unit's log. Then:
      qdbus Toggle while loginctl lock-session -> "refused: screen
      locked" (activation.REFUSED), with the press(allowed=false) and
      locked(action=refuse) debug lines; unlock -> the gate's on_unlock
      re-runs the refused press (auto-resume), so the rearmed session
      is real: Toggle -> "disarmed" (ends it, proving the rearm),
      Toggle -> "armed", Toggle -> "disarmed". The press(allowed=true)
      and locked(action=rearm) lines are asserted from the debug dir.
    If the rearm line never lands that is a finding (fail-step),
    and the Toggle pair falls back to armed/disarmed directly.

Fixture order: part A opens with fixture.close_all() (clean desktop,
daemon stopped); part B starts its own unit and ALWAYS tears down in a
finally — stop unit, pkill daemon, unlock seat — regardless of where an
assertion failed.

Debug event names are read from the code path (src/linux_voice_access/
daemon.py): "press" (poll, wm_class, allowed, reason — sessionless, so
orphan-events.jsonl) and "locked" (action refuse|abort|blocked|rearm,
reason in lockgate.REASONS, route press|live|rescue|command|unlock).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s2_helpers import kit
else:
    from .s2_helpers import kit

B11_HOME = "/home/tester/e2e-b11"  # separate from e2e_replay's ~/e2e
UNIT = "vc-e2e-b11"
LOG = f"{B11_HOME}/daemon.log"
DEBUG = f"{B11_HOME}/debug"
REFUSED = "refused: screen locked"  # activation.REFUSED (wire contract)
ARMED = "armed"  # activation.ARMED
DISARMED = "disarmed"  # activation.DISARMED
REASONS = ("locked-poll", "locked-window", "locked-unknown", "locked-disagree")  # lockgate.REASONS
READY_LINE = "activation: Toggle ready"
# 120 s of silence: 16000 Hz * 1 ch * 2 bytes * 120 s of zero samples
SILENT_WAV_SECONDS = 120

STEP_TABLE = [
    {
        "step": "A/baseline",
        "phrase": "-",
        "expected_event": "-",
        "expected_effect": "locked(g) == no (boot-locked session unlocked first, idempotent)",
    },
    {
        "step": "A/lock",
        "phrase": "lock",
        "expected_event": "deliver route=command cmd=lock action=kde "
        "target=ksmserver/Lock Session, no error",
        "expected_effect": "LockedHint yes within 15 s, then unlock restores "
        "no (finally-path, always)",
    },
    {
        "step": "B/toggle-locked",
        "phrase": "qdbus Toggle",
        "expected_event": "daemon debug: press allowed=false + locked "
        "action=refuse route=press reason in "
        "lockgate.REASONS",
        "expected_effect": "Toggle replies 'refused: screen locked'",
    },
    {
        "step": "B/unlock+rearm",
        "phrase": "loginctl unlock + Toggle",
        "expected_event": "daemon debug: locked action=rearm route=unlock + press allowed=true",
        "expected_effect": "auto-resume opened the refused session; Toggle "
        "ends it ('disarmed'); then armed / disarmed",
    },
]


def _locked(ctx) -> str | None:
    try:
        return ctx.probes.locked(ctx.g)
    except ctx.probes.ProbeError as e:
        ctx.log(f"locked() read failed: {e}")
        return None


def _wait_locked(ctx, want: str, timeout_s: float) -> bool:
    """Poll LockedHint (<=2 s interval) until it reads `want`."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _locked(ctx) == want:
            return True
        time.sleep(1.0)
    return _locked(ctx) == want


def _daemon_events(ctx) -> list[dict]:
    """press/locked lines from the daemon's debug root (orphan-events.jsonl
    + every session-*/events.jsonl), parsed in-guest via grep so a pull is
    not needed mid-sequence."""
    out = ctx.g.sh_try(
        f'grep -h -E \'"ev": ?"(press|locked)"\' {DEBUG}/orphan-events'
        f".jsonl {DEBUG}/session-*/events.jsonl 2>/dev/null; true"
    )
    rows = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return rows


def _events_with(rows: list[dict], ev: str, **fields) -> list[dict]:
    hit = []
    for r in rows:
        if r.get("ev") != ev:
            continue
        if all(r.get(k) == v for k, v in fields.items()):
            hit.append(r)
    return hit


def run(ctx) -> int:
    art = ctx.art
    findings: list[str] = []
    toggles: list[dict] = []
    result = {
        "scenario": "b11_lockguard",
        "fixture_order": [
            "close_all + daemon stopped (part A)",
            f"systemd-run unit {UNIT} with the silent-wav fake mic (part B)",
        ],
        "step_table": STEP_TABLE,
        "toggles": toggles,
        "findings": findings,
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def qdbus_tool() -> str:
        try:
            return ctx.fixture.qdbus()
        except Exception:
            return "qdbus-qt6"

    def toggle(label: str, expect: str) -> None:
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {qdbus_tool()} org.linuxvoiceaccess.Activation "
            "/Activation org.linuxvoiceaccess.Activation.Toggle",
            timeout=60,
        )
        reply = out.strip().splitlines()[-1].strip() if out.strip() else ""
        toggles.append({"label": label, "reply": reply, "expected": expect})
        if reply != expect:
            ctx.fail(f"b11/toggle[{label}]: expected {expect!r}, got {reply!r}")

    # teardown owns the machine for the WHOLE run: daemon off, seat free
    try:
        # ======================================================================
        # Part A — the injector lane (daemon must be dead for it)
        # ======================================================================
        ctx.g.sh_try(f"systemctl --user stop {UNIT} 2>/dev/null; true")
        ctx.g.sh_try("pkill -f linux_voice_access.daemon; true")
        try:
            ctx.fixture.close_all()
        except ctx.probes.ProbeError as e:
            ctx.fail(f"b11/fixture: close_all gate never cleared: {e}")
            return finish(1)
        kit.unlock_seat(ctx.g, qdbus_tool())  # boot-locked autologin session
        if not _wait_locked(ctx, "no", 15):
            ctx.fail(
                "b11/lock-baseline: the seat0 session never read "
                "unlocked — the drill needs an unlocked baseline"
            )
            return finish(1)
        result["a_baseline_locked"] = "no"

        phrases = ["lock"]
        tags = kit.deliver_tags(phrases)
        events = ctx.inject(phrases)
        ev = kit.event_for(events, tags[0], "deliver")
        if (
            not ev
            or ev.get("route") != "command"
            or ev.get("cmd") != "lock"
            or ev.get("action") != "kde"
            or ev.get("target") != "ksmserver/Lock Session"
            or ev.get("error")
        ):
            ctx.fail(
                "b11/a-deliver: expected deliver route=command cmd=lock "
                "action=kde target='ksmserver/Lock Session' without "
                f"error, got {ev!r}"
            )
        fired = False
        try:
            fired = _wait_locked(ctx, "yes", 15)
            if not fired:
                ctx.fail(
                    "b11/a-lock-fires: 'lock' delivered but LockedHint "
                    "never flipped to yes within 15 s"
                )
        finally:
            # every lock step restores the unlocked state — no exceptions
            kit.unlock_seat(ctx.g, qdbus_tool())
        result["a_lock_fired"] = fired
        if not _wait_locked(ctx, "no", 15):
            ctx.fail(
                "b11/a-unlock: the seat0 unlock dance left the screen "
                "locked — part B would measure the wrong thing"
            )
            return finish(1)

        # ======================================================================
        # Part B — production daemon behind its own guard; NO injector
        # ======================================================================
        ctx.g.sh(
            f"mkdir -p {B11_HOME}/bin {B11_HOME}/audio && "
            f"rm -rf {DEBUG} && mkdir -p {DEBUG} && rm -f {LOG} "
            f"{B11_HOME}/offset {B11_HOME}/offset.done"
        )
        # 120 s of real silence in the wav shape the shim insists on
        ctx.g.sh(
            "python3 - <<'B11WAV'\n"
            "import wave\n"
            f"n = 16000 * {SILENT_WAV_SECONDS}\n"
            f"w = wave.open('{B11_HOME}/audio/chunk-000.wav', 'wb')\n"
            "w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)\n"
            "w.writeframes(b'\\x00\\x00' * n)\n"
            "w.close()\n"
            "print('WAV-OK', n)\n"
            "B11WAV\n"
        )
        ctx.g.put(kit.REPO / "scripts" / "e2e" / "fake_pw_record.py", "~/e2e-b11/bin/pw-record")
        ctx.g.sh(f"chmod +x {B11_HOME}/bin/pw-record")
        ctx.g.sh_try(f"systemctl --user stop {UNIT} 2>/dev/null; true")
        env = [
            "--setenv=PATH=" + B11_HOME + "/bin:/usr/bin:/bin",
            "--setenv=XDG_RUNTIME_DIR=/run/user/1000",
            "--setenv=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
            "--setenv=WAYLAND_DISPLAY=wayland-0",
            "--setenv=XDG_SESSION_TYPE=wayland",
            "--setenv=HOME=/home/tester",
            f"--setenv=LINUX_VOICE_ACCESS_DEBUG_DIR={DEBUG}",
            "--setenv=LINUX_VOICE_ACCESS_OFFLOAD=/mnt/offload",
            f"--setenv=E2E_AUDIO_DIR={B11_HOME}/audio",
        ]
        ctx.g.sh(
            "systemd-run --user --unit="
            + UNIT
            + " --collect "
            + " ".join(env)
            + " --working-directory=/home/tester/linux-voice-access"
            f" /bin/sh -c 'exec ./run-debug >> {LOG} 2>&1'"
        )
        deadline = time.monotonic() + 240
        ready = False
        while time.monotonic() < deadline:
            out = ctx.g.sh_try(f"tail -c 6000 {LOG} 2>/dev/null; true")
            if READY_LINE in out:
                ready = True
                break
            if "cannot start engine" in out or "engine parakeet: unavailable" in out:
                ctx.fail(f"b11/daemon-start: engine failed to load:\n{out[-400:]}")
                return finish(1)
            time.sleep(2.0)
        if not ready:
            ctx.fail(f"b11/daemon-start: {READY_LINE!r} never appeared in {LOG} within 240 s")
            return finish(1)
        result["daemon_ready"] = True

        try:
            # Toggle WHILE locked: the guard must refuse, loudly and logged
            kit.lock_seat(ctx.g)
            if not _wait_locked(ctx, "yes", 15):
                ctx.fail("b11/b-lock: loginctl lock-session never flipped LockedHint to yes")
            else:
                time.sleep(2.0)  # let the guard's 1 s poll cache see it
                toggle("while-locked", REFUSED)
            refuse_events = []
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                rows = _daemon_events(ctx)
                press_no = _events_with(rows, "press", allowed=False)
                refuse = [
                    r for r in rows if r.get("ev") == "locked" and r.get("action") == "refuse"
                ]
                if press_no and refuse:
                    refuse_events = {"press": press_no[-1], "locked": refuse[-1]}
                    break
                time.sleep(2.0)
            if not refuse_events:
                ctx.fail(
                    "b11/b-refuse-events: no press(allowed=false) + "
                    "locked(action=refuse) pair landed in the debug "
                    "root within 15 s of the refused Toggle"
                )
            else:
                result["b_refuse_events"] = refuse_events
                reason = refuse_events["locked"].get("reason")
                if reason not in REASONS:
                    ctx.fail(
                        f"b11/b-refuse-events: refusal reason "
                        f"{reason!r} is not one of lockgate.REASONS "
                        f"{REASONS}"
                    )

            # Unlock: the gate's on_unlock re-runs the refused press
            kit.unlock_seat(ctx.g)
            if not _wait_locked(ctx, "no", 15):
                ctx.fail("b11/b-unlock: unlock dance left LockedHint yes")
            rearm_seen = False
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                rows = _daemon_events(ctx)
                if [
                    r
                    for r in rows
                    if r.get("ev") == "locked"
                    and r.get("action") == "rearm"
                    and r.get("route") == "unlock"
                ]:
                    rearm_seen = True
                    break
                time.sleep(2.0)
            result["b_rearm_seen"] = rearm_seen
            if rearm_seen:
                # The refused session re-opens itself;
                # this Toggle stops IT, then the clean arm/disarm pair runs
                toggle("after-rearm", DISARMED)
            else:
                ctx.fail(
                    "b11/b-auto-resume: no locked(action=rearm, "
                    "route=unlock) line after the unlock — the daemon "
                    "did not re-open the refused press (VS-13 auto-"
                    "resume)"
                )
            toggle("arm", ARMED)
            toggle("disarm", DISARMED)

            # final evidence: everything the guard wrote, parsed locally
            try:
                ctx.g.get(B11_HOME + "/debug", art / "daemon-debug")
                result["daemon_debug_pulled"] = "daemon-debug"
            except Exception as e:
                ctx.fail(f"b11/b-debug-pull: {e}")
            rows = _daemon_events(ctx)
            press_yes = _events_with(rows, "press", allowed=True)
            if not press_yes:
                ctx.fail(
                    "b11/b-press-events: no press(allowed=true) line "
                    "ever landed — the armed Toggles left no press "
                    "telemetry"
                )
            locked_rows = [r for r in rows if r.get("ev") == "locked"]
            if not [r for r in locked_rows if r.get("action") == "refuse"]:
                ctx.fail(
                    "b11/b-locked-events: no locked(action=refuse) line in the pulled debug root"
                )
            if rearm_seen and not [r for r in locked_rows if r.get("action") == "rearm"]:
                ctx.fail(
                    "b11/b-locked-events: rearm was seen live but is "
                    "missing from the pulled debug — event plumbing "
                    "disagrees with itself"
                )
            result["b_event_counts"] = {
                "press": len([r for r in rows if r.get("ev") == "press"]),
                "press_allowed_true": len(press_yes),
                "locked": len(locked_rows),
                "locked_actions": sorted({str(r.get("action")) for r in locked_rows}),
            }
        finally:
            findings.append(
                "part B teardown runs in a finally: unit stop, daemon pkill, seat unlock"
            )
    finally:
        ctx.g.sh_try(f"systemctl --user stop {UNIT} 2>/dev/null; true")
        ctx.g.sh_try("pkill -f linux_voice_access.daemon; true")
        kit.unlock_seat(ctx.g, qdbus_tool())
        if _wait_locked(ctx, "no", 10):
            ctx.log("teardown: daemon stopped, seat unlocked")
        else:
            ctx.log(
                "teardown WARNING: seat still reads locked — "
                "integration must unlock before the next scenario"
            )
            result["teardown_warning"] = "seat still locked at exit"

    return finish(0 if not ctx.failed_steps else 1)
