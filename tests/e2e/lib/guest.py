"""SSH/SCP wrapper for the test guest + repo sync.

Kept as its own copy (never shared) with scripts/e2e_replay.py: same
VM_DIR/keys/ports/env, same tar-pipe repo sync, same ensure_runtime.

Ground rule: this module ONLY talks to an already-booted guest over SSH. It
never calls scripts/vm.sh, boots, reverts, or powers anything — the main
session owns the VM (docs/VM-PLAYBOOK.md).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]  # tests/e2e/lib/guest.py -> repo


def _vm_dir() -> Path:
    """The VM state dir: $VOICCTL_VM_DIR wins; else the first existing sibling
    named voicectl-vm or linux-voice-access-vm (the repo rename left both names
    in play); else the hyphen name, so a missing dir fails loudly at first use."""
    env = os.environ.get("VOICCTL_VM_DIR")
    candidates = [Path(env)] if env else [REPO.parent / "voicectl-vm", REPO.parent / "linux-voice-access-vm"]
    for cand in candidates:
        if cand.is_dir():
            return cand
    return REPO.parent / "linux-voice-access-vm"


VM_DIR = _vm_dir()
KEY = VM_DIR / "keys" / "id_vm_ed25519"
KNOWN = VM_DIR / "known_hosts"
PORTS = {"wayland": 2202, "x11": 2201}
USER = "tester@127.0.0.1"
# Prefix for any guest command that touches the desktop: sshd gives us no
# session environment, so every KWin/qdbus/kdotool/wmctrl call must carry it.
ENV_PRE = (
    "XDG_RUNTIME_DIR=/run/user/1000 "
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
    "WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland "
    "HOME=/home/tester"
)
# The x11 clone speaks X11 (startplasma-x11): a WAYLAND_DISPLAY that cannot
# be opened makes clients die ("no Qt platform plugin", Firefox "no DISPLAY")
# instead of falling back, so the stack decides which door they get.
ENV_PRE_X11 = (
    "XDG_RUNTIME_DIR=/run/user/1000 "
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
    "DISPLAY=:0 XAUTHORITY=/home/tester/.Xauthority "
    "XDG_SESSION_TYPE=x11 "
    "HOME=/home/tester"
)
# The guest venv pins, derived from requirements.txt — the host venv and the
# injector interpreter install the same pinned bytes, so bench bumps can never
# drift the guest silently. e2e_replay.setup() reads the same names.
_GUEST_PACKAGES = ("dbus-fast", "numpy", "pystray", "onnxruntime", "reactivex", "vosk", "sherpa_onnx")


def _pip_pins() -> str:
    pins: dict[str, str] = {}
    for line in (REPO / "requirements.txt").read_text().splitlines():
        if "==" in line:
            name, version = line.split("==", 1)
            name = name.strip()
            pins[name.lower().replace("_", "-")] = f"{name}=={version.strip()}"
    missing = [pkg for pkg in _GUEST_PACKAGES if pkg.lower().replace("_", "-") not in pins]
    if missing:
        raise RuntimeError(f"requirements.txt carries no pin for guest packages {missing}")
    return " ".join(f"'{pins[pkg.lower().replace('_', '-')]}'" for pkg in _GUEST_PACKAGES)


PIP_PINS = _pip_pins()


def log(msg: str) -> None:
    print(f"[e2e {time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Guest:
    """One ssh/scp channel to the guest on a stack's forwarded port."""

    def __init__(
        self,
        port: int,
        key: Path = KEY,
        known_hosts: Path = KNOWN,
        user: str = USER,
        stack: str = "wayland",
    ) -> None:
        self.port = port
        self.key = key
        self.known_hosts = known_hosts
        self.user = user
        self.stack = stack
        # The hypervisor's own framebuffer dump (QMP `screendump`): the only
        # capture path that works on kwin_wayland here, since that compositor
        # advertises no screen-capture protocol and `spectacle -b` is banned
        # there (docs/VM-PLAYBOOK.md). Written by qemu, so it is a HOST path.
        self.qmp_sock = VM_DIR / f"qmp-{stack}.sock"
        # Prefix for every guest command that touches the desktop.
        self.env_pre = ENV_PRE

    def sh(self, cmd: str, timeout: int = 120) -> str:
        """Run cmd in the guest; raise RuntimeError with stderr on failure."""
        r = subprocess.run(
            ["ssh", *self._ssh_opts(), self.user, cmd],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"guest cmd failed ({r.returncode}): {cmd[:120]}\n{r.stderr.strip()[:400]}"
            )
        return r.stdout

    def sh_try(self, cmd: str, timeout: int = 120) -> str:
        """sh() that never raises: failures come back as an 'ERR ...' string,
        which is what readiness-poll loops and optional probes want."""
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
                str(self.key),
                "-o",
                "BatchMode=yes",
                "-o",
                f"UserKnownHostsFile={self.known_hosts}",
                "-q",
                "-r",
                str(local),
                f"{self.user}:{remote}",
            ],
            check=True,
            timeout=300,
        )

    def get(self, remote: str, local: Path) -> None:
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "scp",
                "-P",
                str(self.port),
                "-i",
                str(self.key),
                "-o",
                "BatchMode=yes",
                "-o",
                f"UserKnownHostsFile={self.known_hosts}",
                "-q",
                "-r",
                f"{self.user}:{remote}",
                str(local),
            ],
            check=True,
            timeout=300,
        )

    def _ssh_opts(self) -> list[str]:
        return [
            "-p",
            str(self.port),
            "-i",
            str(self.key),
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={self.known_hosts}",
        ]

    def _scp_opts(self) -> list[str]:
        return [
            "-P",
            str(self.port),
            "-i",
            str(self.key),
            "-o",
            "BatchMode=yes",
            f"UserKnownHostsFile={self.known_hosts}",
        ]


def connect(stack: str = "wayland") -> Guest:
    """Guest handle for a stack's port; raises if the stack name is unknown.
    Does NOT boot anything — the guest must already be UP."""
    if stack not in PORTS:
        raise ValueError(f"unknown stack {stack!r} — known: " + ", ".join(sorted(PORTS)))
    guest = Guest(PORTS[stack], stack=stack)
    if stack == "x11":
        guest.env_pre = ENV_PRE_X11
    return guest


def _disable_wallet(guest: Guest) -> None:
    """A walletless seat must never reach the kwalletd "create wallet"
    prompt — while that modal holds keyboard focus every windowactivate is
    a silent no-op. The official off-switch is kwalletrc [Wallet]
    Enabled=false (what the settings page writes); the per-user
    Hidden=true overrides stop D-Bus activation of kwalletd5/6 outright,
    and the kill clears an already-spawned daemon after snapshot
    restores. Idempotent."""
    guest.sh("""
mkdir -p ~/.config ~/.local/share/dbus-1/services
grep -q '^Enabled=false' ~/.config/kwalletrc 2>/dev/null || printf '[Wallet]\\nEnabled=false\\n' >> ~/.config/kwalletrc
for s in org.kde.kwalletd5 org.kde.kwalletd6; do
  printf '[D-Bus Service]\\nHidden=true\\n' > ~/.local/share/dbus-1/services/$s.service
done
pkill -x kwalletd6; pkill -x kwalletd5; true
""")


def _sync_clock(guest: Guest) -> None:
    """A snapshot load freezes the guest clock at save time; SLIRP gives no NTP.
    Five stale days fail TLS handshakes ('certificate is not yet valid') and
    silently poison any pip/download step, so step the clock to the host's when
    it drifts more than 5 minutes (test VM: the host is the time authority)."""
    guest_epoch = int(guest.sh("date +%s").strip())
    host_epoch = int(time.time())
    if abs(host_epoch - guest_epoch) > 300:
        guest.sh(f"sudo date -u -s '@{host_epoch}' > /dev/null")
        log(f"guest clock stepped {host_epoch - guest_epoch:+d} s to the host's")


def ensure_runtime(guest: Guest) -> None:
    """Runtime-only state a reboot wipes: the guest clock (snapshot loads
    freeze it), the 9p models mount, the uinput
    module+ACL (the module/udev rule persist; the loaded module and logind
    ACL do not), and the wallet kill-switch."""
    _sync_clock(guest)
    _disable_wallet(guest)
    guest.sh(
        "sudo mkdir -p /mnt/models; mountpoint -q /mnt/models || "
        "sudo mount -t 9p -o trans=virtio,ro linux-voice-access-models /mnt/models; "
        "ls /mnt/models/models/silero_vad.onnx > /dev/null"
    )
    for _ in range(4):
        # After a -loadvm snapshot restore the bare --sysname-match trigger
        # proved inert: forcing the rule evaluation on the device path (udevadm
        # test) applies the uaccess ACL immediately. Keep the trigger first so a
        # plain reboot still takes the cheap path.
        r = guest.sh_try(
            "lsmod | grep -q '^uinput' || sudo modprobe uinput; "
            "sudo udevadm trigger --action=change "
            "--sysname-match=uinput; sleep 1; "
            "getfacl -p /dev/uinput | grep -q user:tester "
            "&& echo ACL-OK || { sudo udevadm test "
            "/sys/devices/virtual/misc/uinput >/dev/null 2>&1; "
            "sleep 2; getfacl -p /dev/uinput | grep -q user:tester "
            "&& echo ACL-OK || echo ACL-PENDING; }"
        )
        if "ACL-OK" in r:
            return
    raise RuntimeError(f"uinput ACL never appeared: {r}")


def sync_repo(guest: Guest) -> None:
    """Idempotent guest prep: tar-pipe the repo into ~/linux_voice_access (the ONE
    guest repo dir — every runner, injector and page path uses it), build the
    venv with the pins, make sure grim exists. Safe to run every
    scenario."""
    log("guest sync: repo tar-pipe, venv pins, grim")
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
        ["ssh", *guest._ssh_opts(), guest.user, "mkdir -p ~/linux_voice_access && tar xzf - -C ~/linux_voice_access"],
        stdin=tar.stdout,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if tar.stdout:
        tar.stdout.close()
    if tar.wait() != 0 or ssh.wait() != 0:
        raise RuntimeError("repo sync to guest failed")
    # The emulated NIC drops big downloads (numpy 16 MB "incomplete-download"
    # twice on fresh clones): retry the resume, and give the whole step room —
    # the default 120s ssh timeout cuts a healthy install.
    guest.sh(
        "python3 -m venv --system-site-packages ~/linux_voice_access/.venv 2>/dev/null;"
        " ~/linux_voice_access/.venv/bin/pip -q install"
        " --resume-retries 5 --timeout 60"
        f" {PIP_PINS} > /dev/null",
        timeout=900,
    )
    guest.sh("command -v grim >/dev/null || sudo dnf -y install grim > /dev/null")
    # The idle screensaver/locker falsifies AT-SPI: on kwin_wayland the
    # locked surface occludes every window and Gecko strips SHOWING from
    # documents — the visibility gate then (correctly) prunes the whole
    # page and a scenario measures chrome only. The IDLE/LOCK/SUSPEND
    # TRIGGERS THEMSELVES ARE OFF IN THE IMAGE: the golden bakes
    # vm/provision/apply-policy.sh, whose locker/DPMS/suspend keys were
    # all measured on this guest (docs/VM-PLAYBOOK.md "Idle & power
    # policy"), so a fresh boot — and any snapshot taken after the bake —
    # never arms a greeter. The lifetime D-Bus inhibits below stay as
    # belt-and-braces for runs on un-baked images: the screensaver honours
    # its own Inhibit, powerdevil's DPMS timer ignores it (blank engaged
    # at ~5 min WITH that inhibit held), and powerdevil6 only listens to
    # its own PolicyAgent AddInhibition.
    inhibit_src = (
        "import time, gi\n"
        "from gi.repository import Gio, GLib\n"
        "bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\n"
        "calls = [\n"
        "    ('org.freedesktop.ScreenSaver', '/ScreenSaver',\n"
        "     'org.freedesktop.ScreenSaver', 'Inhibit', '(ss)',\n"
        "     ('linux-voice-access-e2e', 'scenario')),\n"
        "    ('org.freedesktop.PowerManagement.Inhibit',\n"
        "     '/org/freedesktop/PowerManagement/Inhibit',\n"
        "     'org.freedesktop.PowerManagement.Inhibit', 'Inhibit', '(ss)',\n"
        "     ('linux-voice-access-e2e', 'scenario')),\n"
        "    ('org.kde.Solid.PowerManagement.PolicyAgent',\n"
        "     '/org/kde/Solid/PowerManagement/PolicyAgent',\n"
        "     'org.kde.Solid.PowerManagement.PolicyAgent', 'AddInhibition',\n"
        "     '(uss)', (3, 'linux-voice-access-e2e', 'scenario')),\n"
        "]\n"
        "for svc, path, iface, method, sig, args in calls:\n"
        "    try:\n"
        "        bus.call_sync(svc, path, iface, method,\n"
        "                      GLib.Variant(sig, args), None,\n"
        "                      Gio.DBusCallFlags.NONE, -1, None)\n"
        "    except GLib.Error as e:\n"
        "        print(svc, 'ERR', e, flush=True)\n"
        "time.sleep(100000)\n"
    )
    guest.sh(
        "cat > /tmp/e2e-inhibit.py <<'PYEOF'\n" + inhibit_src + "PYEOF\n"
        # NOT pkill -f: the remote shell's own cmdline contains the
        # script path (the launch line below), so any -f pattern that
        # matches the daemon also matches — and kills — the session.
        # Pidfile instead.
        '[ -f /tmp/e2e-inhibit.pid ] && kill "$(cat /tmp/e2e-inhibit.pid)" 2>/dev/null; true\n'
        "setsid python3 /tmp/e2e-inhibit.py"
        " >/tmp/e2e-inhibit.log 2>&1 </dev/null &\n"
        "echo $! > /tmp/e2e-inhibit.pid\ntrue"
    )
    # Re-assert the whole idle/quiet policy BY KEY — the same
    # vm/provision/apply-policy.sh the golden bakes at build time and
    # `vm.sh up` runs at first clone boot (single source of truth,
    # idempotent). On the baked golden this confirms the off-state
    # (insurance after a snapshot restore rolled config back); on an
    # unbaked image it applies the policy outright. The repo copy is the
    # one just tar-piped.
    guest.sh("bash ~/linux_voice_access/vm/provision/apply-policy.sh")
    # Inhibits prevent engagement but never release an engaged saver:
    # clear a blank from the previous run (the locker daemon is off in the
    # image, so there is normally no lock surface to unlock).
    guest.sh_try(
        f"{guest.env_pre} busctl --user call org.freedesktop.ScreenSaver "
        "/ScreenSaver org.freedesktop.ScreenSaver SetActive b false"
    )
