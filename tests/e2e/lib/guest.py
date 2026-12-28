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
# The ONE guest repo dir every runner, injector, helper and config edit uses.
GUEST_REPO = "/home/tester/linux_voice_access"
GUEST_PY = f"{GUEST_REPO}/.venv/bin/python"
GUEST_CONFIG = f"{GUEST_REPO}/linux-voice-access.toml"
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
_GUEST_PACKAGES = (
    "dbus-fast",
    "numpy",
    "pystray",
    "onnxruntime",
    "reactivex",
    "vosk",
    "sherpa_onnx",
    # lets the e2e harness be debugged in-guest; pinned in
    # requirements-test.txt
    "debugpy",
)


def _pip_pins() -> str:
    pins: dict[str, str] = {}
    for req in ("requirements.txt", "requirements-test.txt"):
        for line in (REPO / req).read_text().splitlines():
            if "==" in line:
                name, version = line.split("==", 1)
                name = name.strip()
                pins[name.lower().replace("_", "-")] = f"{name}=={version.strip()}"
    missing = [pkg for pkg in _GUEST_PACKAGES if pkg.lower().replace("_", "-") not in pins]
    if missing:
        raise RuntimeError(f"requirements carry no pin for guest packages {missing}")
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

    def spawn(self, cmd: str):
        """Run cmd in the guest with its stdin/stdout piped to the caller
        (pass `2>&1` in cmd to merge the guest's stderr into the stream).
        For live phrase streams: the pipe carries phrases down and output
        up, both as they happen — no files involved in the ordering."""
        return subprocess.Popen(
            ["ssh", *self._ssh_opts(), self.user, cmd],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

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


def set_config_keys(
    guest: Guest,
    log,
    section: str,
    block: str,
    strip_prefixes: tuple[str, ...],
) -> None:
    """Idempotent one-section rewrite of the guest repo config
    (linux-voice-access.toml): lines starting with any strip prefix are
    removed wherever they appear, then the [section] header is replaced by
    `block` — or the section is appended when absent. sync_repo re-tars
    the repo copy every run, so no restore dance is owed."""
    header = f"[{section}]"
    strip = ", ".join(repr(prefix) for prefix in strip_prefixes)
    tail_text = "\n" + header + "\n" + block
    program = (
        "import pathlib\n"
        f"p = pathlib.Path({GUEST_CONFIG!r})\n"
        "t = p.read_text()\n"
        "t = '\\n'.join(ln for ln in t.splitlines()"
        f" if not ln.strip().startswith(({strip},)))\n"
        f"if {header!r} in t:\n"
        f"    t = t.replace({header!r}, {header + chr(10) + block!r}, 1)\n"
        "else:\n"
        f"    t += {tail_text!r}\n"
        "p.write_text(t)\n"
        "print('CONFIG-KEYS ok')\n"
    )
    out = guest.sh("python3 - <<'CFGK'\n" + program + "CFGK\n")
    log(f"guest config [{section}]: {out.strip()}")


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


def _repo_stamp() -> str:
    """Content-address of the exact file set sync_repo ships: path, size,
    mtime of every tar-visible file, sorted and hashed. No file contents
    are read (fast on the 2 GB tree), and the prunes mirror the tar's
    --exclude list so stamp-equal really means transfer-equal."""
    find = (
        "find . \\( -name '.venv*' -o -name .git -o -name debug-captures "
        "-o -name __pycache__ -o -name .pytest_cache \\) -prune -o "
        "-type f -printf '%p %s %T@\\n' | sort | sha256sum | cut -d' ' -f1"
    )
    probe = subprocess.run(
        ["bash", "-c", find], cwd=REPO, capture_output=True, text=True, timeout=120
    )
    if probe.returncode != 0:
        raise RuntimeError(f"repo stamp failed: {probe.stderr[:200]}")
    return probe.stdout.strip()


def sync_repo(guest: Guest) -> None:
    """Idempotent guest prep: tar-pipe the repo into ~/linux_voice_access (the ONE
    guest repo dir — every runner, injector and page path uses it), build the
    venv with the pins. Cheap: the code under test never changes mid-suite - one
    deploy per suite run (measured before: 22-27 s per
    scenario, ~11 min per forced loop) - a content stamp decides the transfer,
    so the repo ships exactly once per code state. The quiet policy is a
    separate step (apply_quiet_policy) because it needs a live desktop
    session."""
    stamp = _repo_stamp()
    marker = "~/linux_voice_access/.repo_sync_stamp"
    if guest.sh_try(f"cat {marker} 2>/dev/null").strip() == stamp:
        log("guest sync: repo stamp matches - transfer skipped")
    else:
        log(f"guest sync: repo changed ({stamp[:8]}) - tar-pipe, venv pins, grim")
        _sync_repo_transfer(guest)
        guest.sh(f"echo {stamp} > {marker}")


def _sync_repo_transfer(guest: Guest) -> None:
    """The 22 s half of sync_repo: repo tar-pipe + venv pins."""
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
            # 703 MB of ONNX weights = 93% of the payload (measured: 563 MB
            # vs 37 MB without). The guest never reads them from here: the
            # injectors skip audio/ASR entirely, and the few tools that
            # launch a real daemon read the weights from the 9p share —
            # see the guest linux-voice-access.local.toml written below.
            "--exclude",
            "models",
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
    # The machine-specific override file the config loader merges over
    # linux-voice-access.toml (the <base>.local.toml overlay in config.py)
    # is gitignored: the host's copy names host paths and means nothing
    # on the guest. Install the VM's own overlay from the repo instead —
    # one environmental config file, like the host's local.toml.
    overlay = REPO / "vm" / "guest.local.toml"
    with open(overlay, "rb") as overlay_file:
        ssh_overlay = subprocess.Popen(
            ["ssh", *guest._ssh_opts(), guest.user,
             "cat > ~/linux_voice_access/linux-voice-access.local.toml"],
            stdin=overlay_file,
            stderr=subprocess.DEVNULL,
        )
        if ssh_overlay.wait() != 0:
            raise RuntimeError(f"guest config overlay sync failed: {overlay}")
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


# The golden recipe (vm/cloud-init/user-data.tmpl) is where these get BAKED;
# this list is the tripwire. One missing package would otherwise surface as
# a wall of confusing test failures — without PySide6 the overlay helper
# dies at import and every surface fails shut; wl-clipboard 2.2.1 spawns a
# focus-stealing clipboard window on every wl-copy. The session aborts
# before test one, naming every gap.
PREREQ_RPMS = (
    "at-spi2-core", "at-spi2-atk", "python3-pyatspi",
    "dolphin", "firefox", "konsole", "transmission", "chromium", "kate",
    "mpv", "mpv-mpris", "clementine", "wmctrl", "xdotool", "xclip",
    "kdotool", "pipewire-utils", "python3", "python3-pip", "git",
    "wl-clipboard", "python3-pyside6", "grim", "qt6-qttools",
)
PREREQ_BINS = (
    "qdbus-qt6", "wpctl", "wl-copy", "grim", "kdotool", "xclip", "wmctrl",
    "mpv", "firefox", "dolphin", "konsole", "kate", "chromium,chromium-browser",
    "transmission-gtk", "clementine",
)
WL_COPY_MIN = "2.3.0"  # 2.2.1 spawns a phantom focus-stealing window per copy
VENV_IMPORTS = "pyatspi, PySide6.QtCore, PySide6.QtQml, PySide6.QtQuick, debugpy"


def ensure_prereqs(guest: Guest) -> None:
    """Hard gate run once per session before any test: every rpm, binary,
    wl-copy minimum and venv import the suite needs, in one ssh round trip.
    Raises with the full gap list — a run on an under-provisioned guest is
    never allowed to start."""
    script = (
        'for p in @PKGS; do rpm -q --quiet "$p" || echo MISS pkg $p; done; '
        'for b in @BINS; do f=; '
        'IFS=","; set -f; set -- $b; set +f; unset IFS; '
        'for c in "$@"; do command -v "$c" >/dev/null && f=1; done; '
        '[ -n "$f" ] || echo MISS bin $b; done; '
        "v=$(wl-copy --version 2>/dev/null | awk 'NR==1{print $2}'); "
        "[ \"$v\" = \"$(printf '%s\\n%s\\n' @MIN \"$v\" | sort -V | head -1)\" ] "
        '|| echo "MISS wl-copy >= @MIN (have $v)"; '
        "[ -e /etc/environment.d/90-crash-reporter-gui-off.conf ] "
        '|| echo "MISS /etc/environment.d/90-crash-reporter-gui-off.conf"; '
        "[ \"$(systemctl is-enabled abrtd.service 2>/dev/null)\" = masked ] "
        '|| echo "MISS abrtd.service not masked"; '
        "@PY -c 'import @IMP' 2>/dev/null || echo MISS venv import @IMP"
    )
    for token, value in (
        ("@PKGS", " ".join(PREREQ_RPMS)),
        ("@BINS", " ".join(PREREQ_BINS)),
        ("@MIN", WL_COPY_MIN),
        ("@PY", GUEST_PY),
        ("@IMP", VENV_IMPORTS),
    ):
        script = script.replace(token, value)
    out = guest.sh(script, timeout=120)
    missing = [line.strip() for line in out.splitlines() if line.strip().startswith("MISS")]
    if missing:
        pkgs = " ".join(PREREQ_RPMS)
        raise RuntimeError(
            "guest is missing suite prerequisites:\n  " + "\n  ".join(missing)
            + "\nfix the guest (and the golden recipe if a fresh clone lacks it): "
            "sudo dnf -y install " + pkgs
        )


def apply_quiet_policy(guest: Guest) -> None:
    """Quiet policy: idle/lock inhibit, apply-policy re-assert, blank
    release, crash-reporter kill-switch. Cheap (~seconds) and re-run every
    session. It talks to the desktop bus (kwc, ScreenSaver, powerdevil), so
    it runs AFTER the session bounce: a session broken by a crash must be
    re-logged-in first, or the wedge stops the run from ever
    self-healing."""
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
    # idempotent). On the baked golden this confirms the off-state, which
    # a snapshot restore could have rolled back; on an unbaked image it
    # applies the policy outright. The repo copy is the
    # one just tar-piped.
    guest.sh("bash ~/linux_voice_access/vm/provision/apply-policy.sh")
    # Inhibits prevent engagement but never release an engaged saver:
    # clear a blank from the previous run (the locker daemon is off in the
    # image, so there is normally no lock surface to unlock).
    guest.sh_try(
        f"{guest.env_pre} busctl --user call org.freedesktop.ScreenSaver "
        "/ScreenSaver org.freedesktop.ScreenSaver SetActive b false"
    )
    # No crash-reporter dialogs in this VM. pam_env feeds the Firefox
    # switches to every desktop session; abrt's reporter daemons stay
    # masked. Re-asserted every call so an rpm update self-heals.
    guest.sh(
        "sudo mkdir -p /etc/environment.d && sudo sh -c "
        "'cat > /etc/environment.d/90-crash-reporter-gui-off.conf' <<'EOF'\n"
        "MOZ_CRASHREPORTER_DISABLE=1\n"
        "MOZ_CRASHREPORTER_NO_REPORT=1\n"
        "EOF"
    )
    guest.sh(
        "sudo systemctl mask abrtd.service abrt-ccpp.service abrt-oops.service "
        "abrt-xorg.service abrt-vmcore.service >/dev/null"
    )
