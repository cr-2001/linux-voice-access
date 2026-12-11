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
# The x11 clone speaks X11 (startplasma-x11): a WAYLAND_DISPLAY that cannot
# be opened makes clients die ("no Qt platform plugin", Firefox "no DISPLAY")
# instead of falling back, so the stack decides which door they get.
# Proven live 2026-11-30: the a7 x11 run's Firefox never formed a window
# until this env, not the scenario, was wrong.
ENV_PRE_X11 = ("XDG_RUNTIME_DIR=/run/user/1000 "
               "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus "
               "DISPLAY=:0 XAUTHORITY=/home/tester/.Xauthority "
               "XDG_SESSION_TYPE=x11 "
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
                 known_hosts: Path = KNOWN, user: str = USER,
                 stack: str = "wayland") -> None:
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
    g = Guest(PORTS[stack], stack=stack)
    if stack == "x11":
        g.env_pre = ENV_PRE_X11
    return g


def _disable_wallet(g: Guest) -> None:
    """VS-70: a walletless seat must never reach the kwalletd "create
    wallet" prompt — while that modal holds keyboard focus every
    windowactivate is a silent no-op (b13 wayland 2026-12-08). The
    official off-switch is kwalletrc [Wallet] Enabled=false (what the
    settings page writes); the per-user Hidden=true overrides stop
    D-Bus activation of kwalletd5/6 outright, and the kill clears an
    already-spawned daemon after snapshot restores. Idempotent."""
    g.sh("""
mkdir -p ~/.config ~/.local/share/dbus-1/services
grep -q '^Enabled=false' ~/.config/kwalletrc 2>/dev/null || printf '[Wallet]\\nEnabled=false\\n' >> ~/.config/kwalletrc
for s in org.kde.kwalletd5 org.kde.kwalletd6; do
  printf '[D-Bus Service]\\nHidden=true\\n' > ~/.local/share/dbus-1/services/$s.service
done
pkill -x kwalletd6; pkill -x kwalletd5; true
""")


def ensure_runtime(g: Guest) -> None:
    """Runtime-only state a reboot wipes: the 9p models mount, the uinput
    module+ACL (copied verbatim in shape from e2e_replay.ensure_runtime —
    module/udev rule persist, the loaded module + logind ACL do not), and
    the VS-70 wallet kill-switch."""
    _disable_wallet(g)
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
    # The emulated NIC drops big downloads (numpy 16 MB "incomplete-download"
    # twice on fresh clones, 2026-11-29/30): retry the resume, and give the
    # whole step room — the default 120s ssh timeout cuts a healthy install.
    g.sh("python3 -m venv --system-site-packages ~/voicectl/.venv 2>/dev/null;"
         " ~/voicectl/.venv/bin/pip -q install"
         " --resume-retries 5 --timeout 60"
         f" {PIP_PINS} > /dev/null", timeout=900)
    g.sh("command -v grim >/dev/null || sudo dnf -y install grim > /dev/null")
    # The idle screensaver/locker falsifies AT-SPI: on kwin_wayland the
    # locked surface occludes every window and Gecko strips SHOWING from
    # documents — the visibility gate then (correctly) prunes the whole
    # page and a scenario measures chrome only (measured 2026-11-30: an
    # entire a7 run lost this way, GetActive=true). The IDLE/LOCK/SUSPEND
    # TRIGGERS THEMSELVES ARE OFF IN THE IMAGE (VS-77): the golden bakes
    # vm/provision/apply-policy.sh, whose locker/DPMS/suspend keys were all
    # measured on this guest (docs/VM-PLAYBOOK.md "Idle & power policy"), so
    # a fresh boot — and any snapshot taken after the bake — never arms a
    # greeter. The lifetime D-Bus inhibits below stay as belt-and-braces for
    # measurement runs on un-baked images: the screensaver honours its own
    # Inhibit, powerdevil's DPMS timer ignores it (blank engaged at ~5 min
    # WITH that inhibit held), and powerdevil6 only listens to its own
    # PolicyAgent AddInhibition — a run died with the first two held and
    # re-blanked within the first minute.
    INHIBIT_SRC = (
        "import time, gi\n"
        "from gi.repository import Gio, GLib\n"
        "bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\n"
        "calls = [\n"
        "    ('org.freedesktop.ScreenSaver', '/ScreenSaver',\n"
        "     'org.freedesktop.ScreenSaver', 'Inhibit', '(ss)',\n"
        "     ('voicectl-e2e', 'scenario')),\n"
        "    ('org.freedesktop.PowerManagement.Inhibit',\n"
        "     '/org/freedesktop/PowerManagement/Inhibit',\n"
        "     'org.freedesktop.PowerManagement.Inhibit', 'Inhibit', '(ss)',\n"
        "     ('voicectl-e2e', 'scenario')),\n"
        "    ('org.kde.Solid.PowerManagement.PolicyAgent',\n"
        "     '/org/kde/Solid/PowerManagement/PolicyAgent',\n"
        "     'org.kde.Solid.PowerManagement.PolicyAgent', 'AddInhibition',\n"
        "     '(uss)', (3, 'voicectl-e2e', 'scenario')),\n"
        "]\n"
        "for svc, path, iface, method, sig, args in calls:\n"
        "    try:\n"
        "        bus.call_sync(svc, path, iface, method,\n"
        "                      GLib.Variant(sig, args), None,\n"
        "                      Gio.DBusCallFlags.NONE, -1, None)\n"
        "    except GLib.Error as e:\n"
        "        print(svc, 'ERR', e, flush=True)\n"
        "time.sleep(100000)\n")
    g.sh("cat > /tmp/e2e-inhibit.py <<'PYEOF'\n" + INHIBIT_SRC
         + "PYEOF\n"
         # NOT pkill -f: the remote shell's own cmdline contains the
         # script path (the launch line below), so any -f pattern that
         # matches the daemon also matches — and kills — the session
         # (exit 255, proven live 2026-11-30). Pidfile instead.
         "[ -f /tmp/e2e-inhibit.pid ] && kill \"$(cat /tmp/e2e-inhibit.pid)\" 2>/dev/null; true\n"
         "setsid python3 /tmp/e2e-inhibit.py"
         " >/tmp/e2e-inhibit.log 2>&1 </dev/null &\n"
         "echo $! > /tmp/e2e-inhibit.pid\ntrue")
    # VS-77: re-assert the whole idle/quiet policy BY KEY — the same
    # vm/provision/apply-policy.sh the golden bakes at build time and
    # `vm.sh up` runs at first clone boot (single source of truth, idempotent).
    # On the baked golden this confirms the off-state (cheap insurance after a
    # snapshot restore that rolled config back); on a pre-VS-77 clone it
    # applies the policy outright. The repo copy is the one just tar-piped.
    g.sh("bash ~/voicectl/vm/provision/apply-policy.sh")
    # Inhibits prevent engagement but never release an engaged saver:
    # clear a blank from the previous run (the locker daemon is off in the
    # image, so there is normally no lock surface to unlock).
    g.sh_try(f"{g.env_pre} busctl --user call org.freedesktop.ScreenSaver "
             "/ScreenSaver org.freedesktop.ScreenSaver SetActive b false")
