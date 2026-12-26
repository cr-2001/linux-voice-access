#!/usr/bin/env python3
"""lib/inject_main.py — in-guest text injector: deliver phrases at the
deliver() seam, skipping audio/engines/tray/VAD/gate/lockgate.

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
     — the script's load-time push with no bus owner is silently dropped
  6. debuglog.DebugLog(enabled=True, root=--debug-dir) + one open session:
     deliver events have no contract slot in orphan-events.jsonl, so without
     a session every route line would be dropped as a "stale call".
  7. daemon.make_deliver(..., lock_gate=None) — no-arg guard scenarios;
     B11 tests the guard with the real daemon instead. The paste gate
     is NOT skipped: [exec].paste_gate=on grows the same FocusGate the
     daemon wires, so the e2e gate scenario measures production verdicts
     at this seam (config-gated; the default is off).
Then one phrase per line (# comments skipped, empty line = one extra settle
pause): deliver(p), print "PHRASE <i> delivered", sleep --pause seconds.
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
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]  # tests/e2e/lib/inject_main.py
PHRASE_PAUSE_S = 0.5  # tuned floor (was 2.5); time-dependent cells pass larger pauses


def log(msg: str) -> None:
    print(f"[inject {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="VS-62 in-guest injector — see module docstring")
    ap.add_argument(
        "--phrases",
        metavar="F",
        help="phrase file: one phrase per line, '#' comments, "
        "empty line = extra pause (required unless --dry-run)",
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
    args = ap.parse_args()
    if not args.dry_run and not args.phrases:
        ap.error("--phrases is required unless --dry-run")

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
        text,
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
    atspi_hub = atspi.AtspiHub(config_path=config_path, title_refresher=kwinscript.refresh_title)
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
    # arm lives in this process, so a phrase file can spend its armed window on
    # the next line (an empty line is the pause).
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
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and identity.active_app_id() is None:
        time.sleep(0.2)  # first push arrives at script load; poll, no blind sleep
    if identity.active_app_id() is None:
        log(
            "WARNING: no identity push within 10 s — per-app paste keys "
            "will fall back to the default chord"
        )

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
    deliver = daemon.make_deliver(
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

    # 8. the phrase loop: deliver (synchronous — the verdict is on disk when
    # it returns), then the --pause settle before the next phrase
    lines = Path(args.phrases).read_text(encoding="utf-8").splitlines()
    n = 0
    for line in lines:
        if not line.strip():
            time.sleep(args.pause)  # empty line = extra settle pause
            continue
        if line.lstrip().startswith("#"):
            continue
        n += 1
        label = f"i{n}"
        dbg.context = {"sid": sid, "g": label}
        deliver(line)
        print(f"PHRASE {n} delivered", flush=True)
        time.sleep(args.pause)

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
    svc.stop()
    print("INJECT-DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
