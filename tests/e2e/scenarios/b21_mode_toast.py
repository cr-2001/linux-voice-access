#!/usr/bin/env python3
"""The mode-state toast names itself on screen.

The production daemon (no test seams) behind the fake-mic shim, on BOTH
stacks. The product is the screen itself, so the legs split by what each
oracle can honestly see:

  1. ready-card     the startup card is the helper's first draw: the log
                    line names its heading (`overlay toast shown: linux-voice-access
                    ready`) and the helper's surface line names the file
                    THIS stack painted (overlay_hints.qml |
                    overlay_panel.qml).
  2. arm-pixel      a full-frame grab before the Toggle and one mid-hold
                    after it, measured by b15's changed_band: a real paint
                    inside the card's screen band, on the compositor.
  3. expiry         the daemon's hold takes the card down on its own:
                    `overlay toast hidden` follows within hold + slack.
  4. disarm-card    the second Toggle's card is log-witnessed by heading
                    (`Microphone off`) — the band measurement already
                    proved pixels move on this stack.
  5. failure-card   with the mic audio emptied, the recorder dies before
                    its first frame; the daemon's existing startup-failure
                    lane names itself (`live capture: 0 audio frames`) and
                    the card follows (`Microphone unavailable`).
  6. surface-paint  the shipped helper renders the card to its own PNG
                    (`grab` op, b15's leg): words legible, size proves a
                    painted scene, no capture tool in the loop.
  7. quiet          the WHOLE daemon log carries no `qml error` and no
                    QML TypeError — the fade bug (a card shown at
                    opacity 0) compiled clean, so absence is the only
                    screen these legs cannot see; the pilot screenshots
                    (tests/bench/results/vs88-pilot-2026-12-13.md) are its
                    witness and stay the visual record.

Toggle replies (armed/disarmed) are asserted as the daemon really answers
(`refused: screen locked` triggers one unlock dance and a retry — the
boot-locked seat0 class b11 documented).

Fixture order: close_all + daemon stopped; the unit is torn down in a
finally on every path (stop, pkill daemon and shim).

Exit 0 = every step held on this stack.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s3_helpers import kit
    from b15_confirm_lane import changed_band
else:
    from .s3_helpers import kit
    from .b15_confirm_lane import changed_band

B21_HOME = "/home/tester/e2e-b21"
UNIT = "vc-e2e-b21"
LOG = f"{B21_HOME}/daemon.log"
READY_LINE = "activation: Toggle ready"
SILENT_WAV_SECONDS = 30  # longer than every leg, shorter than the session cap
CARD_HEADING = "Command mode"
CARD_DETAIL = "Voice commands only - dictation is off"
TOAST_CARD = {"heading": CARD_HEADING, "detail": CARD_DETAIL, "muted": False}

STEP_TABLE = [
    {
        "step": "ready-card",
        "phrase": "-",
        "expected_event": "log: overlay toast shown: linux-voice-access ready + the stack's surface line",
        "expected_effect": "the startup card reached the compositor",
    },
    {
        "step": "arm-pixel",
        "phrase": "qdbus Toggle",
        "expected_event": "Toggle=armed + overlay toast shown: Listening",
        "expected_effect": "fb grabs before/after show a card-sized change "
        "inside the centered band (b15 changed_band)",
    },
    {
        "step": "expiry",
        "phrase": "-",
        "expected_event": "overlay toast hidden within hold + slack",
        "expected_effect": "the daemon owns the hold; the card comes down",
    },
    {
        "step": "disarm-card",
        "phrase": "qdbus Toggle",
        "expected_event": "Toggle=disarmed + overlay toast shown: Microphone off",
        "expected_effect": "the armed->closed transition names itself",
    },
    {
        "step": "failure-card",
        "phrase": "qdbus Toggle + shim kill",
        "expected_event": "a stream/zero-frames failure line + overlay toast "
        "shown: Microphone unavailable",
        "expected_effect": "the failure lane names itself on screen",
    },
    {
        "step": "surface-paint",
        "phrase": "-",
        "expected_event": "helper answers ok to toast+grab+quit",
        "expected_effect": "the shipped helper's own PNG is a painted card",
    },
    {
        "step": "quiet",
        "phrase": "-",
        "expected_event": "no qml error / TypeError in the whole log",
        "expected_effect": "the surface loaded and stayed loaded (the VS-88 "
        "opacity-0 bug compiled clean — absence is the "
        "oracle this scenario has)",
    },
]


def _toggle(ctx):
    out = ctx.g.sh_try(
        f"{ctx.g.env_pre} {ctx.fixture.qdbus()} org.linuxvoiceaccess.Activation "
        "/Activation org.linuxvoiceaccess.Activation.Toggle",
        timeout=60,
    )
    return out.strip().splitlines()[-1].strip() if out.strip() else ""


def _log_has(ctx, needle: str, timeout_s: float, since: int = 0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        out = ctx.g.sh_try(f"tail -c +{since + 1} {LOG} 2>/dev/null; true")
        if needle in out:
            return True
        time.sleep(0.4)
    return False


def run(ctx) -> int:
    art = ctx.art
    shots = kit.Shots(ctx)
    notes: list[str] = []
    result = {
        "scenario": "b21_mode_toast",
        "fixture_order": [
            "close_all + daemon stopped",
            f"systemd-run unit {UNIT} with the silent-wav fake mic shim",
        ],
        "step_table": STEP_TABLE,
        "notes": notes,
        "screenshots": [],
    }

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, ok: bool, detail: str) -> None:
        (ctx.log if ok else ctx.fail)(f"[{name}] {detail}")
        notes.append(f"{name}: {'ok' if ok else 'FAIL'} — {detail}")

    stack = getattr(ctx, "stack", "wayland")

    try:
        # ------------------------------------------------------------------
        # fixture: clean desktop, no daemon, shim + silent wav ready
        # ------------------------------------------------------------------
        ctx.g.sh_try(f"systemctl --user stop {UNIT} 2>/dev/null; true")
        ctx.g.sh_try("pkill -f 'linux_voice_access[.]daemon' 2>/dev/null; true")
        ctx.g.sh_try("pkill -f '[f]ake_pw_record' 2>/dev/null; true")
        try:
            ctx.fixture.close_all()
        except ctx.probes.ProbeError as e:
            ctx.fail(f"b21/fixture: close_all gate never cleared: {e}")
            return finish(1)
        ctx.g.sh(
            f"mkdir -p {B21_HOME}/bin {B21_HOME}/audio && "
            f"rm -f {LOG} {B21_HOME}/offset {B21_HOME}/offset.done "
            f"{B21_HOME}/shim.err"
        )
        # The shim script rides the pushed repo (scripts/e2e/); only the
        # wrapper is planted. A plain cp dies after the wav header; the
        # #!/bin/sh exec wrapper with a stderr redirect streams the whole
        # run.
        ctx.g.sh(
            f"printf '#!/bin/sh\\nexec /usr/bin/python3 "
            f"/home/tester/linux_voice_access/scripts/e2e/fake_pw_record.py "
            f'\\"$@\\" 2>>{B21_HOME}/shim.err\\n\' '
            f"> {B21_HOME}/bin/pw-record && chmod +x "
            f"{B21_HOME}/bin/pw-record"
        )
        # VS-35 default-on hotword makes a disarm SLEEP with the recorder
        # still running: that would replace the disarm card with the
        # Asleep card and keep the failure-card recorder from re-spawning.
        # This scenario owns the mic-state cards, so it pins the lane off.
        ctx.g.sh(
            "sed -E 's/^hotword_enabled[[:space:]]*=.*/hotword_enabled = false/' "
            "/home/tester/linux_voice_access/linux-voice-access.toml "
            f"> {B21_HOME}/config.toml && grep '^hotword_enabled' "
            f"{B21_HOME}/config.toml"
        )
        ctx.g.sh(
            "python3 - <<'B21WAV'\n"
            "import wave\n"
            f"n = 16000 * {SILENT_WAV_SECONDS}\n"
            f"w = wave.open('{B21_HOME}/audio/chunk-000.wav', 'wb')\n"
            "w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)\n"
            "# peak 1, not 0: a true-zero stream IS the dead-input "
            "shape (VS-53 audit: 'peak 0/32767'), and the failure "
            "card + its 30 s throttle would then collide with every "
            "other leg. A wobble of 1 reads as live silence.\n"
            "w.writeframes(b'\\x01\\x00\\xff\\x00' * (n // 2))\n"
            "print('WAV-OK', n)\n"
            "B21WAV\n"
        )
        env = [
            f"--setenv=PATH={B21_HOME}/bin:/usr/bin:/bin",
            "--setenv=XDG_RUNTIME_DIR=/run/user/1000",
            "--setenv=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
            "--setenv=HOME=/home/tester",
            "--setenv=LINUX_VOICE_ACCESS_MODELS=/mnt/models",
            f"--setenv=LINUX_VOICE_ACCESS_CONFIG={B21_HOME}/config.toml",
            f"--setenv=E2E_AUDIO_DIR={B21_HOME}/audio",
        ]
        if stack == "wayland":
            env += ["--setenv=WAYLAND_DISPLAY=wayland-0", "--setenv=XDG_SESSION_TYPE=wayland"]
        else:
            env += ["--setenv=DISPLAY=:0", "--setenv=XDG_SESSION_TYPE=x11"]
        ctx.g.sh(
            "systemd-run --user --unit="
            + UNIT
            + " --collect "
            + " ".join(env)
            + " --working-directory=/home/tester/linux_voice_access"
            f" /bin/sh -c 'exec ./run-debug >> {LOG} 2>&1'"
        )
        deadline = time.monotonic() + 240
        ready = False
        while time.monotonic() < deadline:
            out = ctx.g.sh_try(f"tail -c 6000 {LOG} 2>/dev/null; true")
            if READY_LINE in out:
                ready = True
                break
            if "cannot start engine" in out:
                ctx.fail(f"b21/daemon-start: engine failed to load:\n{out[-400:]}")
                return finish(1)
            time.sleep(2.0)
        if not ready:
            ctx.fail(f"b21/daemon-start: {READY_LINE!r} never appeared")
            return finish(1)

        # ------------------------------------------------------------------
        # 1. ready-card + the surface THIS stack chose
        # ------------------------------------------------------------------
        head = ctx.g.sh_try(f"cat {LOG} 2>/dev/null; true")
        step(
            "ready-card",
            "overlay toast shown: linux-voice-access ready" in head,
            f"startup card in the log; helper lines: "
            f"{[ln for ln in head.splitlines() if 'overlay' in ln][:3]}",
        )
        want_surface = (
            "overlay_hints.qml on platform wayland"
            if stack == "wayland"
            else "overlay_panel.qml on platform xcb"
        )
        step("surface-line", want_surface in head, f"the log must name {want_surface!r}")

        # ------------------------------------------------------------------
        # 2. arm-pixel: full-frame grabs around the Listening card
        # ------------------------------------------------------------------
        before = shots.take(f"{stack}-before-arm")
        reply = _toggle(ctx)
        if reply.startswith("refused"):
            # The boot-locked seat0 class is b11's drill; this scenario
            # assumes (and this step names) an unlocked guest.
            notes.append(f"toggle refused ({reply}) — guest seat locked?")
            reply = _toggle(ctx)
        step("toggle-arm", reply == "armed", f"Toggle -> {reply!r}")
        _log_has(ctx, "overlay toast shown: Listening", 4.0)
        # The 1.2 s hold can expire inside one ssh+screenshot round trip
        # under load (b21 flake 2026-12-19), and one grab can land on the
        # fade-out tail. Burst three grabs across the hold and keep the
        # frame with the biggest changed box: still fails if the card
        # never paints.
        best = (0, "", False)
        for attempt in range(3):
            time.sleep(0.2)  # after the 250 ms fade-in, then across the hold
            after = shots.take(f"{stack}-listening-card-{attempt}")
            shape, painted = changed_band(Path(before), Path(after))
            dims_match = re.search(r"\((\d+)x(\d+)\)", shape)
            area = int(dims_match[1]) * int(dims_match[2]) if dims_match else (1 << 60 if painted else 0)
            if painted and area > best[0]:
                best = (area, shape, painted)
            if painted and area >= 430 * 60:
                break
        step("arm-pixel", best[2], best[1] or shape)

        # ------------------------------------------------------------------
        # 3. expiry: the daemon owns the hold
        # ------------------------------------------------------------------
        step(
            "expiry",
            _log_has(ctx, "overlay toast hidden", 4.0),
            "the hold timer took the card down by itself",
        )

        # ------------------------------------------------------------------
        # 4. disarm-card (log-witnessed by heading)
        # ------------------------------------------------------------------
        reply = _toggle(ctx)
        step("toggle-disarm", reply == "disarmed", f"Toggle -> {reply!r}")
        step(
            "disarm-card",
            _log_has(ctx, "overlay toast shown: Microphone off", 4.0),
            "the disarmed card is named in the log",
        )

        # ------------------------------------------------------------------
        # 5. failure-card: kill the mic under a live session
        # ------------------------------------------------------------------
        # The lane: a recorder that dies before the first frame — the
        # shape a dead device takes at startup (the shim exits 0 on SIGTERM
        # like the real pw-record, so a kill is not a lane; a CLEAN
        # mid-session EOF is not a lane either: it is
        # silence, owned by the dead-input audit at session end). With an
        # empty chunk the shim raises SystemExit before its first byte,
        # the reader names it (`0 audio frames`) and the card follows —
        # no kill needed.
        mark = int(ctx.g.sh_try(f"stat -c %s {LOG} 2>/dev/null || echo 0").strip() or 0)
        ctx.g.sh(
            f"rm -f {B21_HOME}/offset {B21_HOME}/offset.done && "
            "python3 - <<'B21EMPTY'\n"
            "import wave\n"
            f"w = wave.open('{B21_HOME}/audio/chunk-000.wav', 'wb')\n"
            "w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)\n"
            "w.writeframes(b'')\n"
            "B21EMPTY\n"
        )
        reply = _toggle(ctx)
        step("toggle-arm2", reply == "armed", f"Toggle -> {reply!r}")
        got_lane = _log_has(ctx, "0 audio frames", 8.0, since=mark)
        got_card = _log_has(ctx, "overlay toast shown: Microphone unavailable", 4.0, since=mark)
        step(
            "failure-card",
            got_lane and got_card,
            f"zero-frames lane={got_lane} failure card={got_card}",
        )
        reply = _toggle(ctx)  # leave the daemon disarmed either way
        notes.append(f"toggle after failure -> {reply!r}")

        # ------------------------------------------------------------------
        # 6. surface-paint: the shipped helper renders the card itself
        # ------------------------------------------------------------------
        remote = f"/tmp/b21-toast-{stack}.png"
        reqs = (
            "\n".join(
                [
                    json.dumps({"op": "toast", "card": TOAST_CARD}),
                    json.dumps({"op": "grab", "path": remote}),
                    json.dumps({"op": "quit"}),
                ]
            )
            + "\n"
        )
        ctx.g.sh(f"rm -f {remote}; cat > /tmp/b21-req.txt <<'B21REQ'\n{reqs}B21REQ\n")
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} bash -c 'cat /tmp/b21-req.txt | timeout 60 "
            "/home/tester/linux_voice_access/.venv/bin/python "
            "/home/tester/linux_voice_access/scripts/overlay_qt.py 2>&1 | tail -8'"
        )
        ctx.log(f"surface helper: {out.replace(chr(10), ' | ')[:300]}")
        arrived = ctx.g.sh_try(f"test -s {remote} && echo TOAST-PNG-OK")
        if "TOAST-PNG-OK" in arrived:
            path = shots.take(f"{stack}-toast-render")
            ctx.g.get(remote, Path(path))
            size = Path(path).stat().st_size
            # the empty transparent frame compresses well under 2 KB (b15)
            step("surface-paint", size > 2000, f"{Path(path).name} {size} B")
        else:
            step("surface-paint", False, f"no PNG; helper said: {out[:200]}")
        ctx.g.sh_try(f"rm -f {remote} /tmp/b21-req.txt")

        # ------------------------------------------------------------------
        # 7. quiet: the surface never named a load error
        # ------------------------------------------------------------------
        whole = ctx.g.sh_try(f"grep -cE 'qml error|TypeError' {LOG} 2>/dev/null || true")
        step(
            "quiet",
            whole.strip() in ("0", ""),
            f"qml-error lines in the whole log: {whole.strip()!r}",
        )
        return finish(0 if not ctx.failed_steps else 1)
    finally:
        ctx.g.sh_try(f"systemctl --user stop {UNIT} 2>/dev/null; true")
        ctx.g.sh_try("pkill -f 'linux_voice_access[.]daemon' 2>/dev/null; true")
        ctx.g.sh_try("pkill -f '[f]ake_pw_record' 2>/dev/null; true")
        result["screenshots"] = list(shots.paths)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario b21_mode_toast")
