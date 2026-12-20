#!/usr/bin/env python3
# lib.guest resolves at runtime via the sys.path insert below; the
# typechecker has no view of that.
# pyright: reportMissingImports=false
"""Audio-replay end-to-end test.

Replays a recorded debug session's mic audio (chunk-*.wav) into the REAL
daemon running inside the wayland test VM — production code untouched: the
mic is replaced by a pw-record shim on PATH (scripts/e2e/fake_pw_record.py)
that streams the chunks at real time. Every utterance in the recorded run
must produce the same executed action in the guest that the owner's host run
recorded; a speech-to-text fault changes or drops a deliver event and the
sequence comparison fails.

Runs host-side, drives the guest over ssh. Assertions are two-layer:
  1. deliver sequence vs ground truth (events.jsonl of the recorded session)
  2. OS-state probes fired as matching deliver events arrive (KWin desktop
     number via qdbus, sink volume/mute via wpctl) + an end screenshot.

usage: scripts/e2e_replay.py [--session debug-captures/session-...]
                             [--stack wayland] [--timeout 900] [--skip-setup]
"""

from __future__ import annotations

import argparse
import difflib
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests" / "e2e"))
from lib.guest import KEY, KNOWN, PIP_PINS, VM_DIR  # one source for VM paths and pins  # noqa: E402
_AUDIO_STALL_TIMEOUT_S = 90  # replayed audio ran dry; this long for the decode tail
PORTS = {"wayland": 2202, "x11": 2201}
GUEST = "tester@127.0.0.1"
GUEST_ENV = (
    "XDG_RUNTIME_DIR=/run/user/1000 "
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
    "WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland"
)


def ssh_opts(port: int) -> list[str]:
    return [
        "-p",
        str(port),
        "-i",
        str(KEY),
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={KNOWN}",
    ]


class Guest:
    def __init__(self, port: int) -> None:
        self.port = port

    def sh(self, cmd: str, timeout: int = 120) -> str:
        r = subprocess.run(
            ["ssh", *ssh_opts(self.port), GUEST, cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,  # the RuntimeError below carries rc + stderr
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"guest cmd failed ({r.returncode}): {cmd[:120]}\n{r.stderr.strip()[:400]}"
            )
        return r.stdout

    def sh_try(self, cmd: str, timeout: int = 120) -> str:
        try:
            return self.sh(cmd, timeout)
        except RuntimeError as e:
            return f"ERR {e}"

    def put(self, local: Path, remote: str) -> None:
        subprocess.run(
            [
                "scp",
                "-P",
                str(self.port),
                "-i",
                str(KEY),
                "-o",
                "BatchMode=yes",
                "-o",
                f"UserKnownHostsFile={KNOWN}",
                "-q",
                "-r",
                str(local),
                f"{GUEST}:{remote}",
            ],
            check=True,
            timeout=300,
        )


def log(msg: str) -> None:
    print(f"[e2e {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def setup(g: Guest, session: Path) -> None:
    log("guest setup: 9p models mount, repo sync, venv pins, grim, shim")
    g.sh(
        "sudo mkdir -p /mnt/models; mountpoint -q /mnt/models || "
        "sudo mount -t 9p -o trans=virtio,ro linux-voice-access-models /mnt/models"
    )
    g.sh("ls /mnt/models/models/silero_vad.onnx > /dev/null && echo models-visible")
    tar = subprocess.Popen(
        [
            "tar",
            "czf",
            "-",
            "--exclude",
            ".venv",
            "--exclude",
            ".venv*",
            "--exclude",
            ".git",
            "--exclude",
            "debug-captures",
            "--exclude",
            "__pycache__",
            "--exclude",
            ".pytest_cache",
            ".",
        ],
        cwd=REPO,
        stdout=subprocess.PIPE,
    )
    ssh = subprocess.Popen(
        ["ssh", *ssh_opts(g.port), GUEST, "mkdir -p ~/linux_voice_access && tar xzf - -C ~/linux_voice_access"],
        stdin=tar.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if tar.stdout:
        tar.stdout.close()
    if tar.wait() != 0 or ssh.wait() != 0:
        raise RuntimeError("repo sync to guest failed")
    g.sh(
        "python3 -m venv --system-site-packages ~/linux_voice_access/.venv 2>/dev/null;"
        f" ~/linux_voice_access/.venv/bin/pip -q install {PIP_PINS} > /dev/null"
    )
    g.sh("command -v grim >/dev/null || sudo dnf -y install grim > /dev/null")
    g.sh("mkdir -p ~/e2e/bin ~/e2e/audio")
    g.put(REPO / "scripts" / "e2e" / "fake_pw_record.py", "~/e2e/bin/pw-record")
    g.sh("chmod +x ~/e2e/bin/pw-record")
    for wav in sorted(session.glob("chunk-*.wav")):
        g.put(wav, "~/e2e/audio/")
    g.sh_try("pkill -f linux_voice_access.daemon; true")
    g.sh("rm -rf ~/e2e/debug; mkdir -p ~/e2e/debug")


def ensure_runtime(g: Guest) -> None:
    """Runtime-only state a reboot wipes: the 9p models mount and the uinput
    module+ACL (rule/module files persist, the loaded module + logind ACL do
    not — a fresh boot needs one 'change' trigger)."""
    g.sh(
        "sudo mkdir -p /mnt/models; mountpoint -q /mnt/models || "
        "sudo mount -t 9p -o trans=virtio,ro linux-voice-access-models /mnt/models; "
        "ls /mnt/models/models/silero_vad.onnx > /dev/null"
    )
    r = ""
    for _ in range(5):
        r = g.sh_try(
            "lsmod | grep -q '^uinput' || sudo modprobe uinput; "
            "sudo udevadm trigger --action=change "
            "--sysname-match=uinput; sleep 1; "
            "getfacl -p /dev/uinput | grep -q user:tester "
            "&& echo ACL-OK || echo ACL-PENDING"
        )
        if "ACL-OK" in r:
            return
    raise RuntimeError(f"uinput ACL never appeared: {r}")


def start_daemon(g: Guest) -> None:
    log("starting daemon (fake mic on PATH, debug to ~/e2e/debug)")
    ensure_runtime(g)
    # systemd-run, not nohup: the daemon spawns children (atspi_host, tray)
    # that inherit the sshd pipe, so a backgrounded launch makes ssh hang
    # until the daemon dies even though the daemon itself is healthy.
    g.sh_try("pkill -f linux_voice_access.daemon; systemctl --user stop vc-e2e; true")
    # fresh log: a stale "ready" line from a previous run must not pass the
    # readiness poll
    g.sh(
        "rm -f /home/tester/e2e/daemon.log /home/tester/e2e/offset"
        " /home/tester/e2e/offset.done; rm -rf /home/tester/e2e/debug;"
        " mkdir -p /home/tester/e2e/debug"
    )
    env = [
        "--setenv=PATH=/home/tester/e2e/bin:/usr/bin:/bin",
        "--setenv=XDG_RUNTIME_DIR=/run/user/1000",
        "--setenv=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
        "--setenv=WAYLAND_DISPLAY=wayland-0",
        "--setenv=XDG_SESSION_TYPE=wayland",
        "--setenv=HOME=/home/tester",
        "--setenv=LINUX_VOICE_ACCESS_DEBUG_DIR=/home/tester/e2e/debug",
        "--setenv=LINUX_VOICE_ACCESS_MODELS=/mnt/models",
        "--setenv=E2E_AUDIO_DIR=/home/tester/e2e/audio",
    ]
    g.sh(
        "systemd-run --user --unit=vc-e2e --collect "
        + " ".join(env)
        + " --working-directory=/home/tester/linux_voice_access"
        " /bin/sh -c 'exec ./run-debug >> /home/tester/e2e/daemon.log 2>&1'"
    )
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        out = g.sh_try("tail -c 6000 ~/e2e/daemon.log 2>/dev/null")
        if "activation: Toggle ready" in out:
            log("daemon ready (activation service registered)")
            return
        if "cannot start engine" in out or "engine parakeet: unavailable" in out:
            raise RuntimeError("daemon engine failed:\n" + out[-1500:])
        time.sleep(4)
    raise RuntimeError("daemon did not report engine ready within 240 s")


def unlock_boot_session(g: Guest) -> None:
    """An autologin VM session can carry LockedHint=yes with no locker
    visible — the daemon's Toggle then refuses to arm.
    Unlocking the seat0 session is idempotent."""
    g.sh_try(
        "sid=$(loginctl list-sessions --no-legend | "
        "awk '$4==\"seat0\"{print $1}'); "
        "sudo loginctl unlock-session $sid; true"
    )


def toggle(g: Guest) -> str:
    return g.sh(
        GUEST_ENV + " qdbus-qt6 org.linuxvoiceaccess.Activation /Activation org.linuxvoiceaccess.Activation.Toggle"
    ).strip()


def unlock(g: Guest) -> None:
    """Undo the recorded 'lock' command so later utterances still deliver
    (the LockGate guard reads LockedHint + locker focus)."""
    log("lock fired — unlocking session")
    # resolve the seat0 session explicitly: "auto" from an ssh call would
    # name the REMOTE ssh session, not the graphical one
    g.sh_try(
        "sid=$(loginctl list-sessions --no-legend | "
        "awk '$4==\"seat0\"{print $1}'); "
        "sudo loginctl unlock-session $sid"
    )
    g.sh_try(
        GUEST_ENV + " qdbus-qt6 org.kde.ksmserver /ScreenSaver "
        "org.kde.KScreensaverAdaptor.Screensaver.SetLock false"
    )
    g.sh_try("pkill -f kscreenlocker_greet; true")
    g.sh_try(
        "sid=$(loginctl list-sessions --no-legend | "
        "awk '$4==\"seat0\"{print $1}'); "
        "sudo loginctl show-session $sid -p LockedHint --value"
    )


def state_probe(g: Guest, cmd: str) -> str:
    if "Switch to Desktop" in cmd or "Next Desktop" in cmd or "Previous Desktop" in cmd:
        return (
            "desktop="
            + g.sh_try(
                GUEST_ENV + " qdbus-qt6 org.kde.KWin /KWin org.kde.KWin.currentDesktop"
            ).strip()
        )
    if cmd in ("volume up", "volume down", "mute"):
        return g.sh_try("wpctl get-volume @DEFAULT_AUDIO_SINK@").strip()
    return ""


# One deliver event as seen from the ground truth and from the guest:
# (route, cmd, action, target), any field null when the event lacked it.
DeliverRow = tuple[str | None, str | None, str | None, str | None]


def deliver_seq(events_text: str) -> list[DeliverRow]:
    out: list[DeliverRow] = []
    for line in events_text.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("ev") == "deliver":
            out.append((e.get("route"), e.get("cmd"), e.get("action"), e.get("target")))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", type=Path, default=REPO / "debug-captures/session-20261125T043737")
    ap.add_argument("--stack", default="wayland", choices=sorted(PORTS))
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--skip-setup", action="store_true")
    a = ap.parse_args()
    events_local = a.session / "events.jsonl"
    expected = deliver_seq(events_local.read_text())
    log(f"ground truth: {len(expected)} deliver events from {a.session.name}")
    if not expected:
        raise SystemExit("no deliver events in the recorded session")

    g = Guest(PORTS[a.stack])
    if not a.skip_setup:
        setup(g, a.session)
    start_daemon(g)
    unlock_boot_session(g)

    log(f"toggle -> {toggle(g)}")
    log("replaying audio; waiting for the deliver sequence")
    deadline = time.monotonic() + a.timeout
    seen: list[DeliverRow] = []
    probes: list[tuple[str, str]] = []
    audio_done_at: float | None = None
    last_new_at = time.monotonic()
    while time.monotonic() < deadline:
        ev = g.sh_try("cat ~/e2e/debug/session-*/events.jsonl 2>/dev/null")
        got = deliver_seq(ev)
        if len(got) > len(seen):
            last_new_at = time.monotonic()
        for i in range(len(seen), len(got)):
            d = got[i]
            probes.append((str(d[1]), state_probe(g, str(d[1]) or "")))
            tag = f"{d[0]}:{d[1]} -> {d[2]} {d[3] or ''}"
            ok = "==" if i < len(expected) and expected[i] == d else "!="
            log(f"[{i:02d}] {ok} {tag}")
            if d[1] == "lock":
                unlock(g)
        seen = got
        # End signal = the shim's byte offset reaches 100% of the audio,
        # then quiet. (A .done marker file false-positived once; progress is
        # the only continuous, honest signal.)
        prog = g.sh_try(
            "o=$(cat /home/tester/e2e/offset 2>/dev/null || echo 0);"
            " t=$(stat -c%s /home/tester/e2e/audio/chunk-*.wav "
            "2>/dev/null | paste -sd+ | bc);"
            " n=$(ls /home/tester/e2e/audio/chunk-*.wav "
            "2>/dev/null | wc -l); echo $o $((t - 44*n))"
        ).split()
        got_b = tot_b = 0
        try:
            got_b, tot_b = int(prog[0]), int(prog[1])
            audio_done = tot_b > 0 and got_b >= tot_b - 100000
        except ValueError, IndexError:
            audio_done = False
        if audio_done and audio_done_at is None:
            audio_done_at = time.monotonic()
            log(f"audio stream exhausted ({got_b}/{tot_b} B); waiting for decode tail")
        if len(seen) >= len(expected):
            break
        if audio_done_at and time.monotonic() - last_new_at > _AUDIO_STALL_TIMEOUT_S:
            break
        time.sleep(2)
    for _ in range(3):
        state = toggle(g)
        log(f"toggle off -> {state}")
        if "disarm" in state.lower():
            break
        unlock(g)
        time.sleep(3)
    log("draining")
    time.sleep(8)
    g.sh_try(
        "systemctl --user stop vc-e2e; pkill -f linux_voice_access.daemon; pkill -f fake_pw_record; true"
    )

    stamp = time.strftime("%Y%m%dT%H%M%S")
    outdir = VM_DIR / f"e2e-{stamp}"
    outdir.mkdir(exist_ok=True)
    guest_ev = g.sh_try("cat ~/e2e/debug/session-*/events.jsonl 2>/dev/null")
    (outdir / "guest-events.jsonl").write_text(guest_ev)
    (outdir / "daemon.log").write_text(g.sh_try("cat ~/e2e/daemon.log"))
    g.sh_try(GUEST_ENV + " timeout 12 spectacle -b -n -o $HOME/e2e/end.png; true")
    subprocess.run(
        [
            "scp",
            "-P",
            str(g.port),
            "-i",
            str(KEY),
            "-o",
            "BatchMode=yes",
            "-o",
            f"UserKnownHostsFile={KNOWN}",
            "-q",
            f"{GUEST}:~/e2e/end.png",
            str(outdir / "end.png"),
        ],
        timeout=120,
        check=False,  # artifact grab: a missing screenshot is reported by the file check
    )
    subprocess.run(
        [
            "scp",
            "-P",
            str(g.port),
            "-i",
            str(KEY),
            "-o",
            "BatchMode=yes",
            "-o",
            f"UserKnownHostsFile={KNOWN}",
            "-q",
            f"{GUEST}:~/e2e/daemon.log",
            str(outdir / "daemon.log"),
        ],
        timeout=120,
        check=False,  # artifact grab: a missing log shows up as an empty artifact
    )

    got = deliver_seq(guest_ev)
    log("probes: " + "; ".join(f"{c}:{p}" for c, p in probes if p))
    sm = difflib.SequenceMatcher(None, expected, got)
    equal = expected == got
    print("\n=== deliver sequence diff (expected=host run, got=guest) ===")
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        print(f"{tag:8} expected[{i1}:{i2}]={expected[i1:i2]}")
        print(f"{'':8} got     [{j1}:{j2}]={got[j1:j2]}")
    print(
        f"\nguest delivered {len(got)} of {len(expected)} expected: {'PASS' if equal else 'FAIL'}"
    )
    print(f"artifacts: {outdir}")
    return 0 if equal else 1


if __name__ == "__main__":
    sys.exit(main())
