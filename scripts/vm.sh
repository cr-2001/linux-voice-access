#!/usr/bin/env bash
# Control plane for the local KDE test VM.
# One golden qcow2 (golden), per-stack linked clones (guest-x11 / guest-wayland),
# bare qemu-system driven over a QMP socket, SSH in over SLIRP hostfwd.
#
# Requires (container side, once):
#   dnf install -y qemu-system-x86_64 qemu-img genisoimage openssh-clients
# Requires (host side, once, owner):
#   see docs/VM-PLAYBOOK.md "Host prerequisites" — /dev/kvm into the container.
#
# State lives in $VM_DIR (default: <repo>/../linux-voice-access-vm, host-persistent).
# Never pass -snapshot or snapshot=on to anything here: savevm needs a writable
# image (docs/VM-PLAYBOOK.md "Constraints").

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# VM state dir: $VOICCTL_VM_DIR wins; else the first existing sibling of the two
# names the rename left in play; else the hyphen name (fails loudly at pull).
_vm_default() { local d; for d in "$REPO/../voicectl-vm" "$REPO/../linux-voice-access-vm"; do [ -d "$d" ] && { echo "$d"; return; }; done; echo "$REPO/../linux-voice-access-vm"; }
VM_DIR="$(realpath -m "${VOICCTL_VM_DIR:-$(_vm_default)}")"
KEYS="$VM_DIR/keys"
ID="$KEYS/id_vm_ed25519"

BASE_URL="${VM_BASE_URL:-https://dl.fedoraproject.org/pub/fedora/linux/releases/43/Cloud/x86_64/images/Fedora-Cloud-Base-Generic-43-1.6.x86_64.qcow2}"
# from Fedora-Cloud-43-1.6-x86_64-CHECKSUM (checked in); VM_BASE_SHA256 overrides
BASE_SHA="${VM_BASE_SHA256:-846574c8a97cd2d8dc1f231062d73107cc85cbbbda56335e264a46e3a6c8ab2f}"
BASE="$VM_DIR/Fedora-Cloud-Base-Generic-43-1.6.x86_64.qcow2"
GOLDEN="$VM_DIR/golden.qcow2"

# Co-tenancy caps: the host GPU belongs to the LLM server; keep the guest CPU-pinned modest.
SMP="${VM_SMP:-4}"
MEM="${VM_MEM:-6144}"
# Display head count. Default 1 keeps every existing boot
# byte-identical (`-vga virtio`); VM_HEADS=2 boots the two-output
# screen-move guest through an explicit virtio-vga device. A 2-head device
# cannot loadvm a snapshot saved from a 1-head boot (virtio-gpu state
# mismatch), so heads>1 boots fresh and refuses a requested snapshot.
HEADS="${VM_HEADS:-1}"
# VM_AUDIO=1 boots with a PipeWire-backed virtual sound card (ich9-hda +
# hda-duplex), so the guest hears the desktop mic and its playback lands on
# the desktop speakers. For the demo shoot; meant to be run from the
# HOST (the container has no audio server to reach). Default off: without
# the flag the boot line stays byte-identical for the e2e lane.
AUDIO="${VM_AUDIO:-}"
# Read-only 9p share of the models root (guest: virtio-9p mount_tag
# linux-voice-access-models). Empty or missing dir = no share (clones boot anyway).
# Same resolution as the daemon: ask the stt CLI resolver (config models_dir,
# env override, repo checkout) — no separate probe to drift from; no venv or
# broken config falls back to the repo checkout's models/ dir.
_share_default() {
  local py="$REPO/.venv/bin/python"
  [ -x "$py" ] && PYTHONPATH="$REPO/src" "$py" -m linux_voice_access.stt --print-models-dir 2>/dev/null
}
VM_SHARE="${VM_SHARE:-$(_share_default || echo "$REPO/models")}"

die() { echo "vm: $*" >&2; exit 1; }

# ssh WITHOUT exec (cmd_ssh exec's, which would end the script at the first
# call site when used inside another command — found in cmd_stack)
_ssh() {
  local stack="$1"; shift
  ssh -p "$(stack_port "$stack")" -i "$ID" -o StrictHostKeyChecking=accept-new \
      -o UserKnownHostsFile="$VM_DIR/known_hosts" -o BatchMode=yes \
      tester@127.0.0.1 "$@"
}

stack_port()  { [ "$1" = x11 ] && echo 2201 || echo 2202; }
stack_vnc()   { [ "$1" = x11 ] && echo 1    || echo 2; }
disk_of()     { echo "$VM_DIR/guest-$1.qcow2"; }
sock_of()     { echo "$VM_DIR/qmp-$1.sock"; }
pid_of()      { echo "$VM_DIR/qemu-$1.pid"; }
serial_of()   { echo "$VM_DIR/serial-$1.log"; }

valid_stack() { [ "$1" = x11 ] || [ "$1" = wayland ] || die "stack must be x11|wayland, got '$1'"; }

require_tools() {
  local missing=()
  command -v qemu-system-x86_64 >/dev/null || missing+=(qemu-system-x86_64)
  command -v qemu-img >/dev/null || missing+=(qemu-img)
  command -v ssh >/dev/null || missing+=(ssh)
  command -v python3 >/dev/null || missing+=(python3)
  if [ "${1:-}" = build ]; then
    command -v mkisofs >/dev/null || command -v genisoimage >/dev/null ||
      command -v xorriso >/dev/null || missing+=(genisoimage)
  fi
  [ ${#missing[@]} -eq 0 ] ||
    die "missing tools — install in the container: dnf install -y ${missing[*]}"
}

qmp() {  # qmp <stack> <subcommand> [args...]
  python3 "$REPO/vm/qmp.py" "$(sock_of "$1")" "${@:2}"
}

running_pid() {  # running_pid <stack> -> pid on stdout when alive
  local pidf pid
  pidf="$(pid_of "$1")"
  [ -f "$pidf" ] || return 1
  pid="$(cat "$pidf")"
  kill -0 "$pid" 2>/dev/null || return 1
  echo "$pid"
}

cmd_pull() {
  require_tools
  mkdir -p "$VM_DIR"
  if [ -f "$BASE" ]; then
    echo "base image present: $BASE"
  else
    [ -n "$BASE_SHA" ] ||
      die "set VM_BASE_SHA256 (release CHECKSUM fetch may be dead once F43 archives; see playbook)"
    echo "pulling $(basename "$BASE_URL") ..."
    curl -fL --retry 3 -o "$BASE.part" "$BASE_URL"
    echo "$BASE_SHA  $BASE.part" | sha256sum -c - || { rm -f "$BASE.part"; die "sha256 mismatch"; }
    mv "$BASE.part" "$BASE"
  fi
  sha256sum "$BASE" | tee "$VM_DIR/base.sha256"
}

make_key() {
  mkdir -p "$KEYS"
  [ -f "$ID" ] || ssh-keygen -t ed25519 -N '' -C 'linux-voice-access-vm' -f "$ID" -q
  echo "$ID"
}

cmd_seed() {
  require_tools build
  make_key >/dev/null
  mkdir -p "$VM_DIR/seed"
  sed "s|__SSH_PUBKEY__|$(cat "$(make_key).pub")|" "$REPO/vm/cloud-init/user-data.tmpl" > "$VM_DIR/seed/user-data"
  cp "$REPO/vm/cloud-init/meta-data" "$VM_DIR/seed/meta-data"
  # The NoCloud volume also carries the in-guest policy script; cloud-init
  # mirrors the seed into /var/lib/cloud/seed/, and the build runcmd installs it
  # into /usr/local/lib/linux_voice_access/ and runs it, so golden AND every clone ship it.
  cp "$REPO/vm/provision/apply-policy.sh" "$VM_DIR/seed/"
  local seed="$VM_DIR/seed.iso" mkiso
  mkiso="$(command -v mkisofs || command -v genisoimage || command -v xorriso)"
  # xorriso needs -as mkisofs; mkisofs/genisoimage take the args directly.
  case "$mkiso" in
    *xorriso) "$mkiso" -as mkisofs -volid cidata -joliet -rock -o "$seed" \
                "$VM_DIR/seed/user-data" "$VM_DIR/seed/meta-data" \
                "$VM_DIR/seed/apply-policy.sh" >/dev/null ;;
    *)        "$mkiso" -volid cidata -joliet -rock -o "$seed" \
                "$VM_DIR/seed/user-data" "$VM_DIR/seed/meta-data" \
                "$VM_DIR/seed/apply-policy.sh" >/dev/null ;;
  esac
  echo "seed ready: $seed"
}

cmd_build() {
  require_tools build
  [ -f "$BASE" ] || die "run: $0 pull"
  rm -f "$GOLDEN"      # build always rebuilds the golden from scratch
  cmd_seed
  local seed="$VM_DIR/seed.iso"

  # Virtual size > base: the Cloud Base is a 5G disk whose root is a 2.9G
  # btrfs subvolume, and the Plasma set needs far more; runcmd grows the
  # partition + btrfs fs on first boot (cloud-init's own grow misses the
  # subvolume mount) and the guard there fails fast if the grow fails.
  qemu-img create -f qcow2 -F qcow2 -b "$BASE" "$GOLDEN" "${VM_DISK_SIZE:-22G}" >/dev/null
  echo "building golden guest (cloud-init installs the Plasma set; ~30-60 min) ..."
  echo "progress: tail -f $(serial_of build 2>/dev/null || echo "$VM_DIR/serial-build.log")"
  # Build boot: serial to a log, no display, seed attached (no snapshots taken
  # during a build boot, so the writable-CD/savevm conflict cannot fire here).
  # cloud-init powers the guest off itself ONLY when /var/log/linux-voice-access-build.ok
  # exists; a failed build leaves the box up and the timeout below kills it.
  timeout "${VM_BUILD_TIMEOUT:-5400}" qemu-system-x86_64 \
    -enable-kvm -cpu host -smp "$SMP" -m "$MEM" \
    -drive file="$GOLDEN",if=none,id=d0,format=qcow2,aio=threads \
    -device virtio-blk-pci,drive=d0,bootindex=1 \
    -drive file="$seed",if=none,id=s0,format=raw,readonly=on \
    -device virtio-blk-pci,drive=s0 \
    -netdev user,id=n0 -device virtio-net-pci,netdev=n0 \
    -vga std -display none \
    -serial "file:$VM_DIR/serial-build.log" \
    -audiodev none,id=a0 -rtc base=utc ||
    die "build boot failed/timed out — inspect $VM_DIR/serial-build.log, then rm -f $GOLDEN"
  # qemu exits 0 even when SIGTERMed, so exit code alone cannot tell a
  # finished build from a killed one — the recipe's serial marker can.
  grep -q VSBUILD-OK "$VM_DIR/serial-build.log" ||
    die "build never reached the success marker — inspect $VM_DIR/serial-build.log, then rm -f $GOLDEN"
  echo "golden ready: $GOLDEN"
}

cmd_up() {
  local stack="${1:-x11}"; valid_stack "$stack"
  require_tools
  [ -f "$GOLDEN" ] || die "no golden image — run: $0 build"
  if running_pid "$stack" >/dev/null; then
    die "$stack already up (pid $(running_pid "$stack"))"
  fi
  local disk; disk="$(disk_of "$stack")"
  local fresh=0
  if [ ! -f "$disk" ]; then
    qemu-img create -f qcow2 -F qcow2 -b "$GOLDEN" "$disk" >/dev/null
    fresh=1
  fi
  local loadvm=()
  if [ -n "${VM_SNAPSHOT:-}" ]; then
    loadvm=(-loadvm "$VM_SNAPSHOT")
  fi
  local vga=(-vga virtio -display none)
  if [ "$HEADS" != 1 ]; then
    case "$HEADS" in 2|3|4) ;; *) die "VM_HEADS must be 1..4 (got $HEADS)";; esac
    [ ${#loadvm[@]} -eq 0 ] || die "VM_HEADS=$HEADS cannot boot from snapshot " \
      "$VM_SNAPSHOT (saved with 1 head): cold-boot it (unset VM_SNAPSHOT)"
    # Two connected outputs on qemu 10.2:
    # virtio-gpu secondary heads CANNOT come up connected — each device
    # enables only head 0 of ITS OWN bitmask (dpy_set_ui_info, which
    # -display none/VNC never send), so max_outputs=2 leaves
    # card0-Virtual-2 disconnected and a bochs secondary-vga card dies in
    # KWin for lack of a render node. The working pair is a second virtio
    # GPU: `-device virtio-gpu-pci` brings its own connected head 0 and
    # its own renderD, so KWin sees two real screens — one device per
    # head. Per-head screendump addresses the device ids: main, sec2…
    vga=(-vga none -device virtio-vga,id=main)
    for _h in $(seq 2 "$HEADS"); do
      vga+=(-device "virtio-gpu-pci,id=sec$_h")
    done
  fi
  local hostfwd
  hostfwd="127.0.0.1:$(stack_port "$stack")-:22"
  local audio=(-audiodev none,id=a0)
  if [ -n "$AUDIO" ]; then
    [ ${#loadvm[@]} -eq 0 ] || die "VM_AUDIO boots with an audio device: cannot loadvm " \
      "snapshot $VM_SNAPSHOT (saved without one) — cold-boot it (unset VM_SNAPSHOT)"
    audio=(-audiodev pipewire,id=a0 -device ich9-intel-hda -device hda-duplex,audiodev=a0)
  fi
  local fsdev=()
  if [ -n "$VM_SHARE" ] && [ -d "$VM_SHARE" ]; then
    fsdev=(-fsdev "local,id=fs0,path=$VM_SHARE,security_model=none,readonly=on"
           -device virtio-9p-pci,fsdev=fs0,mount_tag=linux-voice-access-models)
  fi
  nohup qemu-system-x86_64 \
    -enable-kvm -cpu host -smp "$SMP" -m "$MEM" \
    -drive file="$disk",if=none,id=d0,format=qcow2,aio=threads \
    -device virtio-blk-pci,drive=d0,bootindex=1 \
    -netdev "user,id=n0,hostfwd=tcp:${hostfwd}" -device virtio-net-pci,netdev=n0 \
    "${vga[@]}" -vnc "127.0.0.1:$(stack_vnc "$stack")" \
    -qmp "unix:$(sock_of "$stack"),server=on,wait=off" \
    -serial "file:$(serial_of "$stack")" \
    "${audio[@]}" -rtc base=utc \
    -pidfile "$(pid_of "$stack")" "${loadvm[@]}" "${fsdev[@]}" \
    >"$VM_DIR/qemu-$stack.out" 2>&1 &
  disown
  echo -n "booting $stack guest (ssh 127.0.0.1:$(stack_port "$stack"), vnc :$(stack_vnc "$stack")) ..."
  local port; port="$(stack_port "$stack")"
  for _ in $(seq 1 60); do
    sleep 2
    ssh -p "$port" -i "$ID" -o StrictHostKeyChecking=accept-new \
        -o UserKnownHostsFile="$VM_DIR/known_hosts" \
        -o ConnectTimeout=3 -o BatchMode=yes tester@127.0.0.1 true 2>/dev/null &&
      { echo " up"
        # VM_AUDIO promises a sound card: prove it from inside the guest, so
        # a launch that silently lost the env var fails loudly.
        if [ -n "$AUDIO" ]; then
          sound=nope
          for _ in $(seq 1 15); do
            if _ssh "$stack" 'test -d /sys/class/sound && echo SOUND-OK' \
                2>/dev/null | grep -q SOUND-OK; then sound=yes; break; fi
            sleep 2
          done
          [ "$sound" = yes ] || die "VM_AUDIO=1 but the guest has no sound card — \
re-run the up command with the prefix:  VM_AUDIO=1 $0 up $stack"
          echo "sound card visible in guest"
        fi
        # First boot of a freshly created clone: (re-)apply the idle/quiet
        # policy before
        # anyone touches the desktop. A baked golden already ships it — the
        # script is idempotent, so the extra pass is a no-op there; a clone made
        # from an unbaked golden gets the full policy this way.
        if [ "$fresh" = 1 ]; then
          echo "provisioning $stack (the idle/quiet policy) ..."
          provision "$stack"
        fi
        return; }
  done
  echo; die "$stack did not come up — check $(serial_of "$stack") and $VM_DIR/qemu-$stack.out"
}

cmd_ssh() {
  local stack="${1:-x11}"; valid_stack "$stack"
  exec ssh -p "$(stack_port "$stack")" -i "$ID" -o StrictHostKeyChecking=accept-new \
    -o UserKnownHostsFile="$VM_DIR/known_hosts" "tester@127.0.0.1" "${@:2}"
}

# Pipe the policy script into a running guest. Idempotent — safe on every
# boot; `vm.sh up` calls it once per freshly created clone, `vm.sh provision`
# applies it on demand (e.g. after reverting to a snapshot older than the policy).
provision() {
  local stack="$1"
  _ssh "$stack" 'bash -s' < "$REPO/vm/provision/apply-policy.sh" ||
    die "provision failed on $stack"
}

cmd_provision() {
  local stack="${1:-x11}"; valid_stack "$stack"
  running_pid "$stack" >/dev/null || die "$stack is not up"
  provision "$stack"
}

cmd_down() {
  # Shutdown order: ssh systemctl poweroff first, ACPI button only as
  # fallback. F43 logind RECEIVES the QMP power button ("Power key pressed
  # short." in the journal) but does not act on it in this headless image
  # — down burned the full 90 s budget with the guest
  # still query-status "running". systemctl poweroff over the proven ssh
  # channel lands in seconds.
  local stack="${1:-x11}"; valid_stack "$stack"
  running_pid "$stack" >/dev/null || { echo "$stack not running"; return; }
  ssh -p "$(stack_port "$stack")" -i "$ID" \
      -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$VM_DIR/known_hosts" \
      -o ConnectTimeout=5 "tester@127.0.0.1" 'sudo systemctl poweroff' || \
    qmp "$stack" powerdown
  for _ in $(seq 1 45); do
    running_pid "$stack" >/dev/null || { echo "$stack down"; return; }
    sleep 2
  done
  die "graceful shutdown timed out — use: $0 kill $stack"
}

cmd_kill() {
  local stack="${1:-x11}"; valid_stack "$stack"
  local pid
  pid="$(running_pid "$stack")" || { echo "$stack not running"; return; }
  kill "$pid"; rm -f "$(pid_of "$stack")"; echo "killed $stack (pid $pid)"
}

cmd_status() {
  local stack pid
  printf 'VM_DIR  %s\n' "$VM_DIR"
  for stack in x11 wayland; do
    if pid="$(running_pid "$stack")"; then
      printf '%-8s up     pid %s  ssh :%s  vnc :%s  snaps: %s\n' \
        "$stack" "$pid" "$(stack_port "$stack")" "$(stack_vnc "$stack")" \
        "$(qmp "$stack" hmp 'info snapshots' 2>/dev/null | tr '\n' ' ')"
    else
      printf '%-8s down\n' "$stack"
    fi
  done
  if [ -f "$GOLDEN" ]; then
    printf 'golden  %s\n' "$(du -h "$GOLDEN" | cut -f1)"
  fi
}

cmd_snap() {
  local stack="${1:-x11}" name="${2:-}"; valid_stack "$stack"
  [ -n "$name" ] || die "usage: $0 snap <stack> <name>"
  running_pid "$stack" >/dev/null || die "$stack not running (a stopped guest: boot with VM_SNAPSHOT=<name> $0 up $stack to resume instead)"
  qmp "$stack" save "$name"
}

cmd_snaps() {
  local stack="${1:-x11}"; valid_stack "$stack"
  if running_pid "$stack" >/dev/null; then
    qmp "$stack" hmp 'info snapshots'
  else
    qemu-img snapshot -l "$(disk_of "$stack")"
  fi
}

cmd_revert() {
  local stack="${1:-x11}" name="${2:-}"; valid_stack "$stack"
  [ -n "$name" ] || die "usage: $0 revert <stack> <name>"
  if running_pid "$stack" >/dev/null; then
    qmp "$stack" load "$name"   # live revert: RAM + disk reload in seconds
  else
    VM_SNAPSHOT="$name" cmd_up "$stack"
  fi
}

cmd_snapdel() {
  local stack="${1:-x11}" name="${2:-}"; valid_stack "$stack"
  [ -n "$name" ] || die "usage: $0 snapdel <stack> <name>"
  ! running_pid "$stack" >/dev/null || die "stop $stack before deleting snapshots (qemu-img refuses on a live image)"
  qemu-img snapshot -d "$name" "$(disk_of "$stack")"
}

cmd_stack() {
  local stack="${1:-}" target="${2:-}"; valid_stack "$stack"; valid_stack "$target"
  running_pid "$stack" >/dev/null || die "$stack not running"
  # Fedora 43 session names (verified in-guest): X11 = plasmax11.desktop,
  # Wayland = plasma.desktop — the old "plasma.desktop means X11" guess
  # autologs into kwin_wayland. X11 ALSO needs sddm's display server flipped
  # off its wayland default (rootless user-X has no Xwrap path on F43;
  # without this, X11 autologin never spawns X).
  local session=plasmax11.desktop server=x11
  if [ "$target" = wayland ]; then
    session=plasma.desktop
    server=wayland
  fi
  # The golden ships /etc/sddm.conf.d/zz-voicectl-stack.conf (default
  # plasmax11). Rewrite THAT file — sddm merges drop-ins in name order, and
  # an earlier-named file loses; then bounce sddm to re-autologin on the SAME
  # disk.
  _ssh "$stack" sudo rm -f /etc/sddm.conf.d/zz-linux-voice-access-stack.conf
  _ssh "$stack" sudo tee /etc/sddm.conf.d/zz-voicectl-stack.conf >/dev/null <<EOF
[Autologin]
Session=$session
EOF
  _ssh "$stack" sudo tee /etc/sddm.conf.d/00-displayserver.conf >/dev/null <<EOF
[General]
DisplayServer=$server
EOF
  echo "stack -> $target ($session); rebooting into it ..."
  _ssh "$stack" sudo systemctl reboot
}

cmd_qmp() { local stack="${1:-x11}"; shift; qmp "$stack" "$@"; }

usage() {
  cat <<EOF
usage: $0 <command> [args]
  pull                     fetch + verify the Fedora 43 Cloud Base qcow2
  seed                     render the NoCloud seed ISO (debug; build runs it too)
  build                    build golden.qcow2 (cloud-init; one-time, ~30-60 min)
  up [x11|wayland]         boot a per-stack clone (VM_SNAPSHOT=<name> resumes state)
  ssh  [x11|wayland] [..]  ssh into the guest (extra args run as a command)
  status                   what is running, with ports and snapshots
  snap   <stack> <name>    snapshot-save live state (RAM + disk)
  snaps  <stack>           list snapshots
  revert <stack> <name>    snapshot-load live (or -loadvm boot when stopped)
  snapdel <stack> <name>   delete a snapshot (stopped guest only)
  stack  <stack> <target>  switch the guest session plasma.desktop <-> plasma-wayland.desktop
  provision [x11|wayland]  re-apply the idle/quiet policy in the guest (idempotent)
  down   [x11|wayland]     ACPI powerdown   kill [x11|wayland]  SIGTERM
  qmp    [stack] <sub>     raw escape hatch: status|powerdown|reset|hmp|save|load
NOTE: take a snap before the container stops — a container stop hard-kills the guest.
EOF
}

case "${1:-}" in
  pull) shift; cmd_pull "$@";;
  seed) shift; cmd_seed "$@";;
  build) shift; cmd_build "$@";;
  up) shift; cmd_up "$@";;
  ssh) shift; cmd_ssh "$@";;
  status) shift; cmd_status "$@";;
  snap) shift; cmd_snap "$@";;
  snaps) shift; cmd_snaps "$@";;
  revert) shift; cmd_revert "$@";;
  snapdel) shift; cmd_snapdel "$@";;
  stack) shift; cmd_stack "$@";;
  provision) shift; cmd_provision "$@";;
  down) shift; cmd_down "$@";;
  kill) shift; cmd_kill "$@";;
  qmp) shift; cmd_qmp "$@";;
  *) usage; exit 2;;
esac
