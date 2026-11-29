"""lib/guest.py — SSH/SCP wrapper for the test guest + repo sync.

Copied (never imported) from scripts/e2e_replay.py per the VS-62 contract:
same VM_DIR/keys/ports/env, same tar-pipe repo sync, same ensure_runtime.
The harness keeps its own copy so the audio-replay script stays untouched and
this library can evolve (put/get, connect(stack)) without touching it.

Ground rule: this module ONLY talks to an already-booted guest over SSH. It
never calls scripts/vm.sh, boots, reverts, or powers anything — the main
session owns the VM (docs/VM-PLAYBOOK.md).
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]  # tests/e2e/lib/guest.py -> repo
VM_DIR = Path("/project/voicectl-vm")
KEY = VM_DIR / "keys" / "id_vm_ed25519"
KNOWN = VM_DIR / "known_hosts"
PORTS = {"wayland": 2202, "x11": 2201}
USER = "tester@127.0.0.1"
# Prefix for any guest command that touches the desktop: sshd gives us no
# session environment, so every KWin/qdbus/kdotool/wmctrl call must carry it.
ENV_PRE = ("XDG_RUNTIME_DIR=/run/user/1000 "
           "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
           "WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland "
           "HOME=/home/tester")
# The guest venv pins, same set as e2e_replay.setup(): the injector runs with
# this interpreter, so voicectl's imports (dbus-fast, numpy) must resolve.
PIP_PINS = ("'dbus-fast>=5.2' 'numpy==2.5.4' 'pystray==0.19.5' "
            "'onnxruntime==1.31.1' 'vosk==0.3.45' 'sherpa_onnx==2.0.1'")


def log(msg: str) -> None:
    print(f"[e2e {time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Guest:
    """One ssh/scp channel to the guest on a stack's forwarded port."""

    def __init__(self, port: int, key: Path = KEY,
                 known_hosts: Path = KNOWN, user: str = USER) -> None:
        self.port = port
        self.key = key
        self.known_hosts = known_hosts
        self.user = user
        # Prefix for every guest command that touches the desktop.
        self.env_pre = ENV_PRE

    def sh(self, cmd: str, timeout: int = 120) -> str:
        """Run cmd in the guest; raise RuntimeError with stderr on failure."""
        r = subprocess.run(["ssh", *self._ssh_opts(), self.user, cmd],
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"guest cmd failed ({r.returncode}): {cmd[:120]}"
                               f"\n{r.stderr.strip()[:400]}")
        return r.stdout

    def sh_try(self, cmd: str, timeout: int = 120) -> str:
        """sh() that never raises: failures come back as an 'ERR ...' string,
        which is what readiness-poll loops and optional probes want."""
        try:
            return self.sh(cmd, timeout)
        except RuntimeError as e:
            return f"ERR {e}"

    def put(self, local: Path, remote: str) -> None:
        subprocess.run(["scp", "-P", str(self.port), "-i", str(self.key), "-o",
                        "BatchMode=yes", "-o",
                        f"UserKnownHostsFile={self.known_hosts}", "-q", "-r",
                        str(local), f"{self.user}:{remote}"], check=True,
                       timeout=300)

    def get(self, remote: str, local: Path) -> None:
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["scp", "-P", str(self.port), "-i", str(self.key), "-o",
                        "BatchMode=yes", "-o",
                        f"UserKnownHostsFile={self.known_hosts}", "-q", "-r",
                        f"{self.user}:{remote}", str(local)], check=True,
                       timeout=300)

    def _ssh_opts(self) -> list[str]:
        return ["-p", str(self.port), "-i", str(self.key), "-o",
                "BatchMode=yes", "-o", "ConnectTimeout=5",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"UserKnownHostsFile={self.known_hosts}"]

    def _scp_opts(self) -> list[str]:
        return ["-P", str(self.port), "-i", str(self.key), "-o",
                "BatchMode=yes",
                f"UserKnownHostsFile={self.known_hosts}"]


def connect(stack: str = "wayland") -> Guest:
    """Guest handle for a stack's port; raises if the stack name is unknown.
    Does NOT boot anything — the guest must already be UP (scripts/vm.sh is
    the main session's tool, never this harness)."""
    if stack not in PORTS:
        raise ValueError(f"unknown stack {stack!r} — known: "
                         + ", ".join(sorted(PORTS)))
    return Guest(PORTS[stack])


def ensure_runtime(g: Guest) -> None:
    """Runtime-only state a reboot wipes: the 9p models mount and the uinput
    module+ACL (copied verbatim in shape from e2e_replay.ensure_runtime —
    module/udev rule persist, the loaded module + logind ACL do not)."""
    g.sh("sudo mkdir -p /mnt/offload; mountpoint -q /mnt/offload || "
         "sudo mount -t 9p -o trans=virtio,ro voicectl-offload /mnt/offload; "
         "ls /mnt/offload/models/silero_vad.onnx > /dev/null")
    for _ in range(4):
        # After a -loadvm snapshot restore the bare --sysname-match trigger
        # proved inert live 2026-11-29 (5 polls, never ACL-OK); forcing the
        # rule evaluation on the device path (udevadm test) applies the
        # uaccess ACL immediately — b10 triage. Keep the trigger first so a
        # plain reboot still takes the cheap path.
        r = g.sh_try("lsmod | grep -q '^uinput' || sudo modprobe uinput; "
                     "sudo udevadm trigger --action=change "
                     "--sysname-match=uinput; sleep 1; "
                     "getfacl -p /dev/uinput | grep -q user:tester "
                     "&& echo ACL-OK || { sudo udevadm test "
                     "/sys/devices/virtual/misc/uinput >/dev/null 2>&1; "
                     "sleep 2; getfacl -p /dev/uinput | grep -q user:tester "
                     "&& echo ACL-OK || echo ACL-PENDING; }")
        if "ACL-OK" in r:
            return
    raise RuntimeError(f"uinput ACL never appeared: {r}")


def sync_repo(g: Guest) -> None:
    """Idempotent guest prep: tar-pipe the repo into ~/voicectl, build the
    venv with the pins, make sure grim exists. Safe to run every scenario
    (same shape as e2e_replay.setup(), minus the audio shim/wavs)."""
    log("guest sync: repo tar-pipe, venv pins, grim")
    tar = subprocess.Popen(
        ["tar", "czf", "-", "--exclude", ".venv", "--exclude", ".venv*",
         "--exclude", ".git", "--exclude", "debug-captures",
         "--exclude", "__pycache__", "--exclude", ".pytest_cache", "."],
        cwd=REPO, stdout=subprocess.PIPE)
    ssh = subprocess.Popen(
        ["ssh", *g._ssh_opts(), g.user,
         "mkdir -p ~/voicectl && tar xzf - -C ~/voicectl"],
        stdin=tar.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if tar.stdout:
        tar.stdout.close()
    if tar.wait() != 0 or ssh.wait() != 0:
        raise RuntimeError("repo sync to guest failed")
    g.sh("python3 -m venv --system-site-packages ~/voicectl/.venv 2>/dev/null;"
         f" ~/voicectl/.venv/bin/pip -q install {PIP_PINS} > /dev/null")
    g.sh("command -v grim >/dev/null || sudo dnf -y install grim > /dev/null")
