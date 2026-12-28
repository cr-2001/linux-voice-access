#!/usr/bin/env python3
"""lib/inject_main.py — in-guest text injector: deliver phrases at the
deliver() seam, skipping audio/engines/tray/VAD/gate (the lock gate is
off unless LVA_E2E_LOCKGATE=1 wires it; the activation door and the
mode-toast card chain are off unless LVA_E2E_TOAST=1 wires them).

RUNS INSIDE THE GUEST, launched by run_scenario.py's ctx.inject() as:
    ~/linux_voice_access/.venv/bin/python ~/linux_voice_access/tests/e2e/lib/inject_main.py \
        --phrases F [--debug-dir D] [--pause S] [--dry-run]
The repo sync (lib/guest.py) guarantees ~/linux_voice_access/src and the venv exist;
this file locates the repo from __file__, never from cwd.

It mirrors daemon.run() (daemon.py) MINUS audio/engines/tray/VAD/
gate/lockgate, in the same construction order, because the order is the
behavior:
  1. src/ on sys.path; load_profile (honors $LINUX_VOICE_ACCESS_CONFIG)
  2. grammar.load_map (sha256 fail-closed audit stays ON)
  3. text.clipboard_tool(session_type, wl-copy version probe)
  4. daemon.delivery_backend(config) -> VirtualKeyboard() when "uinput"
  5. identity.clear() + identity.Service BEFORE kwinscript.ensure_loaded()
     — the script's load-time push with no bus owner is silently dropped —
     and both BEFORE atspi_hub.start(): the state producer's first walk
     reads the focused app off the identity cache (daemon.run starts the
     producer at the end of startup for the same reason)
  6. debuglog.DebugLog(enabled=True, root=--debug-dir) + one open session:
     deliver events have no contract slot in orphan-events.jsonl, so without
     a session every route line would be dropped as a "stale call".
  7. daemon.make_deliver(..., lock_gate=None) — unguarded by design;
     LVA_E2E_LOCKGATE=1 swaps in the production LockGate (logind poll
     included) so b11 measures the real guard's refusal at this seam.
     The paste gate
     is NOT skipped: [exec].paste_gate=on grows the same FocusGate the
     daemon wires, so the e2e gate scenario measures production verdicts
     at this seam (config-gated; the default is off).
Then one phrase per line (# comments skipped): deliver(p), print
"PHRASE <i> delivered", sleep --pause seconds.
With --phrases - the phrases stream from stdin instead: each line is
delivered as it arrives and the run has no pacing of its own — the
caller's pipe holds the next phrase until the event that earns it has
landed. Blank lines are a hard error in both modes (PHRASES ERROR):
waits between phrases are hooks or the pipe, never padding. A "@retry"
line re-delivers the previous phrase under its existing group: the
capture-pending recovery (the refusal literally asks the speaker to say
it again) without shifting any later phrase's group number.
Choreography inside a live run goes through --hook (see run_hooks): the
scenario says WHAT must have happened before the next phrase (a focus
verdict, an active-window push) and the injector waits on the event-filled
caches the production code itself maintains — no blank-line stopwatches,
no detached sleep timers.
deliver() is synchronous — it returns after the route's verdict is written to
the session's events.jsonl, confirm waits included — but the touched app may
still be painting, so the post-phrase sleep is the settle that probes need;
--pause is its tuning knob (timing-sensitive cells pass a larger value; the
default keeps an untuned run on the schedule the suite was validated at).
deliver() returns None — every result is observed via events.jsonl + probes.

--dry-run: steps 1-4 + 7 only (identity/kwinscript and the debug dir need a
live Plasma), prints "WIRING OK", exits 0 WITHOUT touching the desktop. It
must pass inside the dev container: a missing /dev/uinput or wl-copy
degrades to keyboard=None / a printed clipboard note, never a crash, and no
pyatspi/gi import happens (those are child-process-only in linux-voice-access).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from reactivex.subject import BehaviorSubject

sys.path.insert(0, str(Path(__file__).resolve().parent))  # script-run + lib-import both work

from poll import PollTimeoutError, wait_for

REPO = Path(__file__).resolve().parents[3]  # tests/e2e/lib/inject_main.py
PHRASE_PAUSE_S = 0.5  # tuned floor (was 2.5); time-dependent cells pass larger pauses


def log(msg: str) -> None:
    print(f"[inject {time.strftime('%H:%M:%S')}] {msg}", flush=True)


HOOK_TIMEOUT_S = 12.0
CAPTURE_WAIT_S = 45.0  # cap (s) on the capture stream leaving PENDING at @retry
CAPTURE_PUMP_BARRIER_S = 5.0  # cap (s) on the event pump catching up after a delivery
CAPTURE_RETRY_ATTEMPTS = 3  # batch-mode repeats of one capture-pending refusal
#: the batch retry budget stays under the host's own per-run ssh allowance
#: (kit.inject_sync: 120 s + 10 s per phrase) — 3 × this wait plus the pump
#: barriers must end inside it, so a dead capture lane is reported by the
#: injector, never by a killed ssh channel
CAPTURE_RETRY_WAIT_S = 20.0
#: the refusal's own wording: it ends "say it again", so whoever speaks the
#: phrase next is obeying the daemon, not inventing a second attempt
CAPTURE_REFUSAL_TEXT = "the screen is still changing"
HOOK_KINDS = ("run", "wait_focus", "wait_active")


def run_hooks(actions: list[tuple[str, str]], identity) -> None:
    """Execute one anchor's hook list, in order. Every wait is the suite's
    one async poll primitive (poll.wait_for) around a synchronous
    condition door: wait_focus asks focus_state.py which role holds
    keyboard focus in the active app (AT-SPI state answers even while the
    signal broadcast lanes stall — measured 2026-12-27: two injects saw
    zero focus events while neighbors saw streams in 1 s), wait_active
    reads the identity push cache first and falls back to the AT-SPI
    active-frame probe. On timeout, name it on stdout and die — a hook
    that did not land invalidates the run's premise, so continuing would
    test a different desktop than the scenario asked for."""
    for kind, arg in actions:
        if kind == "run":
            hook_rc = subprocess.run(["bash", "-c", arg], timeout=90, check=False).returncode
            if hook_rc != 0:
                print(f"HOOK-RUN-FAILED rc={hook_rc} cmd={arg[:120]!r}", flush=True)
                sys.exit(1)
            continue
        pattern = re.compile(arg)
        try:
            seen = asyncio.run(_await_hook(kind, pattern, identity))
        except PollTimeoutError as exc:
            print(f"HOOK-WAIT-TIMEOUT {kind} {arg!r}: {exc}", flush=True)
            sys.exit(1)
        log(f"hook {kind}: {seen!r} matched {arg!r}")


async def _await_hook(kind: str, pattern, identity):
    """The wait_focus / wait_active conditions composed on wait_for; the
    failure message carries the last observed value."""
    last: list[str | None] = [None]
    if kind == "wait_focus":

        def check() -> str | None:
            last[0] = _state_focus_probe(pattern)
            return last[0]

        what = f"focus role matching {pattern.pattern!r}"
    else:

        def check() -> str | None:
            cached = identity.active_app_id()
            if cached is not None and pattern.search(cached):
                last[0] = cached
                return cached
            last[0] = _active_window_probe(pattern)
            return last[0]

        what = f"active app matching {pattern.pattern!r}"
    try:
        return await wait_for(what, check, timeout=HOOK_TIMEOUT_S, interval=0.25)
    except PollTimeoutError:
        raise PollTimeoutError(f"{what}; last seen {last[0]!r}") from None


def _state_focus_probe(pattern) -> str | None:
    """Role holding keyboard focus inside the app that owns an ACTIVE
    frame (focus_state.py; synchronous AT-SPI answer), or None. Scoped by
    the ACTIVE frame, not the identity push lane — that lane stalls like
    every other event lane."""
    return _probe_stdout(
        [
            sys.executable,
            str(Path(__file__).resolve().parent / "focus_state.py"),
            "--active-frame",
            "--role-regex",
            pattern.pattern,
        ]
    )


def _active_window_probe(pattern) -> str | None:
    """Name (lower-cased) of the app owning the ACTIVE AT-SPI frame, or
    None; case-insensitive so cells can say 'dolphin' where AT-SPI says
    'Dolphin'."""
    name = _probe_stdout(
        [
            sys.executable,
            str(Path(__file__).resolve().parent / "focus_state.py"),
            "--print-app",
        ]
    )
    name = (name or "").lower()
    return name if name and pattern.search(name) else None


def _probe_stdout(cmd: list[str]) -> str | None:
    """Probe stdout, trimmed; None on any failure — a dead lane is just a
    check that has not answered, the poll keeps asking."""
    try:
        probe = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    except subprocess.TimeoutExpired:
        return None
    return probe.stdout.strip() or None


def main() -> int:
    ap = argparse.ArgumentParser(description="VS-62 in-guest injector — see module docstring")
    ap.add_argument(
        "--phrases",
        metavar="F",
        help="phrase file: one spoken phrase per line, '#' comments; "
        "'-' streams phrases from stdin as they arrive (the caller's "
        "pipe is the pacing and the ordering); blank lines are a "
        "hard error (required unless --dry-run)",
    )
    ap.add_argument(
        "--debug-dir", metavar="D", help="DebugLog root (one session dir is created under it)"
    )
    ap.add_argument(
        "--pause",
        type=float,
        metavar="SECONDS",
        default=PHRASE_PAUSE_S,
        help=f"settle sleep after each phrase (default {PHRASE_PAUSE_S:g} s)",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="wire check only: steps 1-4+7, print WIRING OK, never touch the desktop",
    )
    ap.add_argument(
        "--hook",
        action="append",
        default=[],
        metavar="AFTER:<n>:<KIND>:<ARG>",
        help="choreography after phrase <n> (0 = before the first "
        "phrase): run:<shell cmd> executes the command; "
        "wait_focus:<regex> blocks until the paste gate's current focus verdict "
        "names a matching role; wait_active:<regex> blocks until the identity "
        "push names a matching active app. A wait that expires prints "
        "HOOK-WAIT-TIMEOUT and exits 1 — never a silent continue. Repeatable; "
        "repeat --hook to order several actions on the same anchor.",
    )
    args = ap.parse_args()
    if not args.dry_run and not args.phrases:
        ap.error("--phrases is required unless --dry-run")
    hooks: dict[int, list[tuple[str, str]]] = {}
    for spec in args.hook:
        parts = spec.split(":", 3)
        if (
            len(parts) != 4
            or parts[0] != "after"
            or not parts[1].isdigit()
            or parts[2] not in HOOK_KINDS
        ):
            ap.error(f"bad --hook {spec!r}; want AFTER:<n>:{{{','.join(HOOK_KINDS)}}}:<arg>")
        hooks.setdefault(int(parts[1]), []).append((parts[2], parts[3]))

    # 1. repo src + config (LINUX_VOICE_ACCESS_CONFIG honored inside load_profile)
    sys.path.insert(0, str(REPO / "src"))
    # The AT-SPI helper child runs `sys.executable -m linux_voice_access.atspi_host`:
    # it does NOT inherit the parent's sys.path, and the guest venv has
    # no editable linux-voice-access install — without src on PYTHONPATH the helper
    # dies "No module named linux_voice_access.atspi_host".
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [str(REPO / "src")] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])
    )
    from linux_voice_access import (
        activation,
        atspi,
        config,
        confirm,
        daemon,
        events,
        executors,
        focusgate,
        grammar,
        grid,
        identity,
        kwinscript,
        lockgate,
        text,
        toast,
        uinput,
    )
    from linux_voice_access.debuglog import DebugLog
    from linux_voice_access.lane import named_lane
    from linux_voice_access.stt import load_profile

    # the one search order from config.py ($LINUX_VOICE_ACCESS_CONFIG honored), not a
    # mirrored copy; resolved here once and passed down like daemon.run()
    # passes args.config to every accessor
    config_path = config.config_path()
    profile = load_profile(config_path)
    log(f"config {config_path} engine={profile.engine}")

    # 2. command map, audit ON (a tampered map must kill the injector)
    map_path = daemon.exec_command_map_path(config_path)
    cmap = grammar.load_map(map_path)
    log(
        f"command map {map_path} sha256={cmap.sha256[:12] or 'empty'} commands={len(cmap.commands)}"
    )

    # 3. clipboard backend: same one startup decision the daemon makes
    session_type = os.environ.get("XDG_SESSION_TYPE")
    wl_version = None
    if (session_type or "").strip().lower() == "wayland":
        try:
            wl_version = subprocess.run(
                ["wl-copy", "--version"], capture_output=True, text=True, timeout=2.0
            ).stdout
        except Exception:
            wl_version = None  # no wl-copy to ask: old by definition
    clipboard, clip_note = text.clipboard_tool(session_type, wl_version)
    log(f"clipboard: {clipboard}" + (f" — {clip_note}" if clip_note else ""))

    # 3b. stack gate, daemon parity (daemon.py): map rows whose KDE
    # action is kwin_wayland-only must raise the named refusal on X11
    # instead of firing a shortcut KWin does not know (invokeShortcut on
    # an unknown name is a silent exit-0 no-op) — the injector must
    # measure what the real daemon would do on this stack.
    executors.set_wayland_only_allowed((session_type or "").strip().lower() == "wayland")
    # 3c. hint-lane stack gate, daemon parity (daemon.py): the hint
    # overlay is Wayland-only, so on X11 the injector must
    # measure the same loud refusal the production daemon raises for
    # show_numbers/show_names — and hide_numbers the same silent no-op.
    executors.set_overlay_allowed((session_type or "").strip().lower() == "wayland")

    # 4. key delivery backend (degrades, never crashes, for --dry-run)
    backend = daemon.delivery_backend(config_path)
    keyboard = None
    if backend == "uinput":
        # KWin re-activates its virtual keyboard (plasma-keyboard) on
        # keyboard-device churn — this very open is churn — and the
        # plasma-keyboard accessibility client then takes the whole AT-SPI
        # tree: no other app answers a tree walk (the desktop lists
        # kwin/plasmashell with an empty tree and plasma-keyboard owns the
        # ACTIVE frame). Clearing kwin's VirtualKeyboard.active property
        # cuts that at the root: with the input method inactive the client
        # stays passive through churn and the desktop keeps answering; the
        # change is live-only, so the next injector run asks again. A
        # client that is ALREADY active keeps its takeover (the a11y tree
        # stays silent) until it restarts, so kill it once after clearing
        # the flag — kwin respawns it passive.
        if not args.dry_run:
            subprocess.run(
                ["busctl", "--user", "call", "org.kde.KWin", "/VirtualKeyboard",
                 "org.freedesktop.DBus.Properties", "Set", "s", "sv",
                 "active", "b", "false"],
                capture_output=True, text=True, check=False,
            )
            subprocess.run(["pkill", "-9", "-x", "plasma-keyboard"],
                           capture_output=True, text=True, check=False)
        try:
            keyboard = uinput.VirtualKeyboard()
            log(f"keys backend uinput: virtual keyboard '{keyboard.name}'")
        except RuntimeError as e:
            log(f"WARNING: uinput unavailable ({e}) — keyboard=None")
            if not args.dry_run:
                return 1  # a live run with no keys lane is a fake result

    # 4b. the voice-mouse grid (VS-131), daemon parity (daemon.py): the
    # pointer backend is the per-stack decision, so a phrase file can
    # drive a real grid session (an open grid stays up — no timer). The
    # same instance serves the VS-127 buttoned-click lane in executors
    # (right/middle click on a named element), daemon parity again.
    _pointer_backend = grid.make_pointer_backend(
        (session_type or "").strip().lower() == "wayland", keyboard
    )
    grid.set_pointer_backend(_pointer_backend)
    executors.set_pointer_backend(_pointer_backend)

    # 6b. AT-SPI hub, mirroring daemon.py startup: set_hub must run before
    # any deliver can hit an atspi action — without it 'focus' raises
    # "no hub wired".
    atspi_hub = atspi.AtspiHub(
        config_path=config_path,
        title_refresher=kwinscript.refresh_title,
        focus_reader=lambda: (text.focused_window_class(), identity.active_window_title()),
    )
    executors.set_hub(atspi_hub)
    try:
        atspi_hub.ensure_enabled()
    except Exception as e:  # the hub guards this itself; daemon parity
        log(
            f"WARNING: atspi enablement raised ({e.__class__.__name__}: "
            f"{e}) — atspi commands will report it per call"
        )

    # 7. (before 5/6 so --dry-run shares this exact code) the deliver seam
    restore_ms = daemon.exec_restore_ms(config_path)
    paste_keys, paste_keys_by_class = daemon.exec_paste_keys(config_path)
    # Paste gate: same config table the daemon reads. With on the
    # injector grows the SAME FocusGate the daemon wires, so the e2e
    # scenario measures the production refuse/paste decision at the same
    # deliver() seam (the a11y bus is up: ensure_enabled ran above).
    paste_gate_value = daemon.exec_paste_gate(config_path)
    paste_gate = None
    if paste_gate_value == "on":
        allow_apps = daemon.exec_paste_gate_allow(config_path)
        paste_gate = focusgate.FocusGate(allow_apps=allow_apps, log=log)
        gate_err = paste_gate.start()
        log(
            "paste gate: on"
            + (
                f" — WARNING listener down ({gate_err}), pastes will refuse"
                if gate_err
                else " (focused-editable verdict required)"
            )
            + (
                f" (paste_gate_allow: {', '.join(sorted(allow_apps))})"
                if allow_apps
                else " (paste_gate_allow: [])"
            )
        )
    # Confirmation lane: the SAME ConfirmGate the daemon wires, from the
    # same [exec] table, drawing through the same overlay helper accessor. The
    # arm lives in this process, so the arming phrase and its answer run in
    # one file; waits between phrases go through --hook, never blank lines.
    confirm_on, confirm_timeout_s = daemon.exec_confirm(config_path)
    executors.set_confirm_enabled(confirm_on)
    confirm_gate = None
    dbg_ref = {}
    if confirm_on:
        # Same display pipe the daemon draws through: the hint lane's ops
        # and the panel share one stdin writer, and the arm fail-closes on
        # the op's DrawResult like the daemon's gate.
        def _confirm_show(p: dict) -> bool:
            return executors.overlay_draw(events.OverlayOp.SHOW_CONFIRM, p).accepted

        def _confirm_hide() -> bool:
            return executors.overlay_draw(events.OverlayOp.HIDE_CONFIRM).accepted

        # The debug seam is late-bound: the session opens later (step 6), and
        # the lane's ARMED/FIRED/… rows belong in that session, exactly as
        # the daemon writes them — publish on the bus (the sink is
        # subscribed at session open), not a direct write to the file.
        def _confirm_event(outcome: str, arm, error) -> None:
            dbg_now = dbg_ref.get("dbg")
            if dbg_now is None:
                return
            events.publish(
                events.Confirm(
                    outcome=outcome,
                    kind=arm.kind,
                    label=arm.label,
                    app=arm.app or None,
                    chars=arm.chars,
                    error=error,
                ),
                dbg_now.context,
            )

        confirm_gate = confirm.ConfirmGate(
            show=_confirm_show,
            hide=_confirm_hide,
            timeout_s=confirm_timeout_s,
            alive=lambda: executors.get_overlay().alive(),
            log=log,
            event=_confirm_event,
            timer_lane=named_lane("linux-voice-access-confirm-timer"),
        )
        log(
            f"confirm: on — armed window {confirm_timeout_s:g}s "
            "(overlay helper, yes / shown phrase / no)"
        )
    else:
        log("confirm: OFF — tier-2 destructive actions fire on first contact")
    # Router mode lives in events.router_mode_changed — the same state
    # stream the daemon runs on, so the reserved switch phrases work here
    # exactly like in daemon.run(). The mode is observed in the deliver
    # events and stderr, not returned; startup value "default", like the
    # daemon.

    dbg = DebugLog(enabled=False)  # replaced below for a live run
    if args.dry_run:
        daemon.make_deliver(
            cmap,
            restore_ms,
            paste_keys,
            paste_keys_by_class,
            dbg,
            lock_gate=None,
            backend=backend,
            keyboard=keyboard,
            clipboard=clipboard,
            paste_gate=paste_gate,
            confirm_gate=confirm_gate,
        )
        print("WIRING OK", flush=True)
        return 0

    # 5. identity service BEFORE the script load: a push with no bus owner
    # is dropped, so the receiver must own the name first.
    identity.clear()

    def on_kwin_restart(_event: events.KWinRestarted) -> None:
        """Daemon parity (daemon.py): a restarted KWin invalidates the
        paste gate's focus cache — the fresh KWin pushed nothing yet."""
        if paste_gate is not None:
            paste_gate.clear()

    events.kwin_restarted.subscribe(on_next=on_kwin_restart)
    svc = identity.Service()
    err = svc.start()
    if err:
        log(f"WARNING: identity service: {err}")
    status = kwinscript.ensure_loaded()
    log(f"kwinscript: {status}")
    try:
        asyncio.run(
            wait_for("first identity push", lambda: identity.active_app_id(), timeout=10.0, interval=0.2)
        )
    except PollTimeoutError:
        log(
            "WARNING: no identity push within 10 s — per-app paste keys "
            "will fall back to the default chord"
        )

    if not args.dry_run:
        # Daemon parity (daemon.run): the state producer must be started —
        # capture reads are pure consumption (a read never walks), so an
        # unstarted hub answers "capture pending" forever. It starts HERE,
        # after step 5, because the producer's first walk reads the focused
        # app off the identity cache: started before the service owns its
        # name and the identity script has pushed once, that walk walks
        # "<no focused app>" and an idle desktop gives the capture no
        # change edge to heal it with until the 20 s liveness tick. The
        # dry run stays child-process-free.
        atspi_hub.start()

    # 6. debug capture into one session (deliver lines need a session open)
    root = Path(args.debug_dir) if args.debug_dir else REPO / "debug-captures"
    root.mkdir(parents=True, exist_ok=True)
    dbg = DebugLog(enabled=True, root=root)
    dbg_ref["dbg"] = dbg
    sid = dbg.open_session(
        "inject",
        live=True,
        cfg={
            "engine": profile.engine,
            "mode": "inject",
            "backend": backend,
            "clipboard": clipboard,
            "map_sha256": cmap.sha256,
        },
    )
    # 7b. screen-lock guard: OFF by default (the module docstring's
    # unguarded seam); with LVA_E2E_LOCKGATE=1 the injector guards deliver
    # with the production LockGate — same class, same logind poll the
    # daemon wires — so a locked desktop's refusal is measured at this seam.
    # The probe is pinned to the seat0 session id on purpose: the gate's
    # own probe asks `loginctl show-session auto`, and under the ssh-run
    # injector `auto` names the SSH session, whose LockedHint never moves.
    lock_gate: lockgate.LockGate | None = None
    if os.environ.get("LVA_E2E_LOCKGATE") == "1":

        def seat0_locked_hint() -> bool | None:
            """One logind read of the GRAPHICAL session: True/False, None
            when a poll told us nothing (mirrors poll_locked_hint's
            never-raises contract)."""
            try:
                listing = subprocess.run(
                    ["loginctl", "list-sessions", "--no-legend"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                sid = next(
                    (
                        row.split()[0]
                        for row in listing.stdout.splitlines()
                        if len(row.split()) >= 4 and row.split()[3] == "seat0"
                    ),
                    None,
                )
                if sid is None:
                    return None
                hint = subprocess.run(
                    ["loginctl", "show-session", sid, "-p", "LockedHint", "--value"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                answer = hint.stdout.strip()
            except Exception:
                return None
            return {"yes": True, "no": False}.get(answer)

        lock_gate = lockgate.LockGate(probe=seat0_locked_hint)
        lock_gate.poll_once()  # the first LockedHint read, synchronous
        lock_gate.start()
        log(f"lockgate: ON — first poll cached {lock_gate.is_locked()!r}")
    # 7c. microphone-mode toast: OFF by default; with LVA_E2E_TOAST=1 the
    # injector owns org.linuxvoiceaccess.Activation and assembles the
    # production card chain — activation.Service door, make_toggle,
    # ModeToast on a toast lane, overlay helper cards — so the toast
    # module measures the same door, lane, card and helper the daemon
    # ships. What stands in for a capture session is the armed state
    # itself: press/release publish the activation_changed edges the card
    # follows, and the predicate is the daemon's own line — the card
    # reports the stream, exactly as it does in the daemon. The audio
    # pipeline (the injector's standing skip) costs this seam nothing.
    if os.environ.get("LVA_E2E_TOAST") == "1":
        mode_toast = toast.ModeToast(
            show=lambda card: executors.overlay_draw(events.OverlayOp.SHOW_TOAST, card).accepted,
            hide=lambda: executors.overlay_draw(events.OverlayOp.HIDE_TOAST).accepted,
            log=log,
            scheduler=named_lane("linux-voice-access-toast"),
        )
        mode_toast.open_consumer()

        def press() -> bool:
            events.publish(events.ActivationChanged(value="on"))
            return True

        def release() -> None:
            events.publish(events.ActivationChanged(value="off"))

        toggle = activation.make_toggle(
            press,
            release,
            lambda: events.activation_changed.value.value == "on",
        )
        act_svc = activation.Service(on_toggle=toggle)
        err = act_svc.start()
        if err:
            log(f"WARNING: activation service: {err}")
        else:
            log("toast: ON — Activation.Toggle drives the production card chain")
    deliver = daemon.make_deliver(
        cmap,
        restore_ms,
        paste_keys,
        paste_keys_by_class,
        dbg,
        lock_gate=lock_gate,
        backend=backend,
        keyboard=keyboard,
        clipboard=clipboard,
        paste_gate=paste_gate,
        confirm_gate=confirm_gate,
    )

    # 7b. the newest deliver verdict as a stream: (group, error) as the event
    # pump lane wrote it, so a reader here does a pure `.value` read — the same
    # shape as the @retry handler's read of the hub's capture stream. Batch
    # mode needs the verdict to know whether the daemon refused what it just
    # spoke, and needs the group with it: a verdict from an earlier phrase is
    # not a verdict about this one.
    newest_verdict = BehaviorSubject(("", ""))

    def record_verdict(evt) -> None:
        newest_verdict.on_next((str(evt.g or ""), evt.error or ""))

    events.deliver.subscribe(on_next=record_verdict)

    def await_capture_valid(cap_s: float = CAPTURE_WAIT_S) -> None:
        """Await the refusal's own condition: the capture is PENDING from the
        observed change until the in-flight walk lands, and this process OWNS
        that stream — capture_state is the hub's BehaviorSubject, a pure read
        with the hub lane as its only writer. Redeliver the instant it says
        VALID; a guessed pause here only re-hits the same in-flight walk.
        `cap_s` bounds the one
        permitted wait (poll.wait_for): the host-driven @retry can spend the
        full cap, a batch retry keeps a whole budget inside the ssh allowance."""
        try:
            asyncio.run(
                wait_for(
                    "the capture stream to leave PENDING",
                    lambda: not isinstance(
                        atspi_hub.capture_state.value, atspi.AtspiPending
                    )
                    or None,
                    timeout=cap_s,
                    interval=0.25,
                )
            )
        except PollTimeoutError:
            log(f"CAPTURE-WAIT-TIMEOUT after {cap_s:g} s — redelivering anyway")

    def say_it_again(phrase_no: int, phrase: str, group: str) -> None:
        """Batch mode (file phrases, no pipe, no speaker): obey the refusal
        that ends "say it again" here, so a scenario that speaks one phrase
        measures the click instead of the cold first walk. The daemon refused
        because a change landed under the walk, the capture stream is the
        truth about that, and the group label stays the phrase's own — so
        every index-based oracle (g_of, the deliver/trace rows, which keep the
        last row of a group) reads a refusal-free run. Streamed runs keep
        driving this from the host through the @retry protocol line instead.

        Only this phrase's own verdict is read, and no verdict is a refusal:
        a route that publishes no Deliver row, or a pump that never caught up,
        leaves the run judged on the rows it wrote rather than retried blind.
        Exhaustion is stated, not implied: a capture lane that never leaves
        PENDING must be readable in the artifact, with the attempt count and
        the lane's last state, not inferred from the absence of a fired row."""
        for attempt in range(1, CAPTURE_RETRY_ATTEMPTS + 1):
            if not events.drain(CAPTURE_PUMP_BARRIER_S):
                log(f"PHRASE {phrase_no}: the event pump did not answer within "
                    f"{CAPTURE_PUMP_BARRIER_S:g} s — no retry, judging the run as written")
                return
            verdict_group, verdict_error = newest_verdict.value
            if verdict_group != group or CAPTURE_REFUSAL_TEXT not in verdict_error:
                return
            await_capture_valid(CAPTURE_RETRY_WAIT_S)
            deliver(phrase)
            log(f"PHRASE {phrase_no} redelivered after the capture-pending refusal "
                f"({attempt}/{CAPTURE_RETRY_ATTEMPTS})")
        events.drain(CAPTURE_PUMP_BARRIER_S)
        final_error = newest_verdict.value[1]
        log(f"PHRASE {phrase_no}: the capture-pending refusal survived "
            f"{CAPTURE_RETRY_ATTEMPTS} redeliveries — verdict for {group} is {final_error!r}, "
            f"capture_state={type(atspi_hub.capture_state.value).__name__}")

    # 8. the phrase loop: deliver (synchronous — the verdict is on disk when
    # it returns). File mode paces with --pause between phrases; stream mode
    # ('-') has no pacing of its own — the caller's pipe decides when the
    # next phrase exists, which is what mid-run choreography needs.
    streaming = args.phrases == "-"
    if 0 in hooks:
        run_hooks(hooks[0], identity)
    n = 0
    last_phrase: str | None = None
    if streaming:
        line_iter = sys.stdin
    else:
        line_iter = Path(args.phrases).read_text(encoding="utf-8").splitlines()
    for line in line_iter:
        if not line.strip():
            print(
                f"PHRASES ERROR: blank line after phrase {n} — phrase input has no padding; "
                "use a hook (file mode) or send the next phrase when the event landed",
                flush=True,
            )
            sys.exit(2)
        if line.lstrip().startswith("#"):
            continue
        if line.strip() == "@retry":
            # Protocol line (kit Streamed.send_until_capture_valid): the
            # previous delivery hit the capture-pending refusal and the
            # speaker is saying it again — "say it again" is that refusal's
            # own instruction. The group label stays the phrase's own, so
            # every index-based oracle (g_of, ANSWER_PHRASE) numbers the
            # run exactly as a refusal-free one.
            if last_phrase is None:
                print("PHRASES ERROR: @retry before any phrase", flush=True)
                sys.exit(2)
            dbg.context = {"sid": sid, "g": f"i{n}"}
            await_capture_valid()
            deliver(last_phrase)
            print(f"PHRASE {n} redelivered", flush=True)
            continue
        n += 1
        label = f"i{n}"
        dbg.context = {"sid": sid, "g": label}
        deliver(line)
        last_phrase = line
        print(f"PHRASE {n} delivered", flush=True)
        if not streaming:
            say_it_again(n, line, label)
            time.sleep(args.pause)
        if n in hooks:
            run_hooks(hooks[n], identity)

    # 9. close everything so the scp back sees complete files
    dbg.context = {}
    dbg.close_session()
    if confirm_gate is not None:
        # An arm outliving the injector would leave a panel painted with
        # nobody to answer it (and no process left to fire it).
        confirm_gate.cancel("injector exiting")
    executors.get_overlay().quit()
    if paste_gate is not None:
        paste_gate.stop()
    atspi_hub.stop()  # daemon parity (events.stopping -> atspi_hub.stop)
    svc.stop()
    print("INJECT-DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
