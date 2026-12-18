# VM host-setup plan — for probe review (VS-51, 2026-11-28)

Owner asked a second agent (probe) to sign off on this before acting.
It asks for THREE host-side changes, all reversible, no new services.
Agent-side kit is already staged and offline-verified; nothing here runs until
the changes are in. Consumer docs: `docs/VM-PLAYBOOK.md`; task record: card VS-51.

## Requested changes (exact)

1. Host user into the kvm group (once):
   `sudo usermod -aG kvm c` then `systemctl --user daemon-reexec` (or reboot).
2. SELinux boolean (once, persistent):
   `sudo setsebool -P container_use_devices 1`
3. `agent-docker-container/run.sh`, add to the `podman run` line (owner applies):
   `--device /dev/kvm --group-add keep-groups`

Explicitly NOT requested: `--privileged`, any `--cap-add`, libvirtd (host or
container), a host service/daemon, firewall/port changes, extra mounts, group
`input`, udev rules beyond the existing uinput one.

## Per-change analysis

### 1. `usermod -aG kvm`
- Why: `/dev/kvm` is `root:kvm 0660`; rootless Podman runs the container as this
  host uid, so group membership on the host is what gates the device.
  `daemon-reexec` is required because the systemd user manager caches credentials;
  without it the new group never reaches the Podman process.
- Grants: ability to run KVM VMs as this user. Not root; guests run inside the
  creator's own process permissions, cannot read other users' memory.
- Risks: resource exhaustion (CPU/RAM) and normal KVM kernel attack surface
  (modules already loaded; a virt escape is high-value research-grade, not routine).
- Scope: this user, all future sessions.

### 2. `setsebool -P container_use_devices 1`
- Why: SELinux denies container processes char devices even when explicitly
  passed (issue containers/podman#15930; fix confirmed by container-selinux
  maintainer; the tunable grants container_domain rw_chr_file on device_node).
- Grant: `container_t` may touch char devices that are explicitly passed —
  devices still require `--device` AND their file permissions; today that means
  exactly one device, `/dev/kvm`.
- The real cost: the boolean is SYSTEM-WIDE, not per-container — every future
  container gets the SELinux layer removed for passed devices (file-permission
  layer stays). Accepted because the alternative `--security-opt label=disable`
  removes ALL labeling for a container (strictly worse), and no per-container
  boolean-scoped path exists.
- Scope: all containers on this box; flag it if that is unacceptable, the
  fallback is abandoning the container route for VM-on-host + SSH.

### 3. `--device /dev/kvm --group-add keep-groups`
- `--device`: passes one node, no others.
- `keep-groups`: rootless Podman drops supplementary groups; this inherits the
  caller's groups (carrying `kvm`) into the container. Membership only — no host
  file/socket reaches inside the container. crun-only, exclusive with other
  --group-add values (run.sh uses none).
- Scope: this container; inert without steps 1-2.

## What changes on the box

| Layer | Delta | Reversible by |
|---|---|---|
| Host persistent | kvm group membership; one SELinux boolean | `gpasswd -d <user> kvm`; `setsebool -P container_use_devices 0` |
| Container | /dev/kvm visible; qemu RPMs (already installed live, persist via run.sh's existing `podman commit` on exit) | drop the flags |
| Only while a VM runs | qemu at the owner's uid inside the container, capped `-smp 4 -m 6144`; localhost-only listeners: SSH fwd `:2201/:2202` (guest sshd, key-auth only), VNC `:5901/:5902` (guest display, no VNC password — reachable from host desktop by design) | `vm.sh down` |
| Disk | qcow2 set under `/project/linux-voice-access-vm/` (~15 GB), host-visible, agent writes confined there | `rm -rf` the dir |

Blast radius if qemu were ever exploited: code at the owner's uid inside the
container's namespaces — no host root, no host FS beyond the /project bind;
guest is disposable. No QMP port: control is a unix socket in the VM dir.

## What it achieves (goal)

The agent gains an unattended desktop test loop inside this dev container:
boot a Fedora 43 KDE guest (kwin_x11 AND kwin_wayland profiles), snapshot ->
break -> revert in seconds, SSH in, AT-SPI dumps, screenshots. Kills owner
hand-steps for AT-SPI bug repros (VS-50/VS-39/VS-42), runs the e2e acceptance
harness, and exercises the Wayland cutover drill — VS-51 acceptance. Co-tenancy
respected: CPU-pinned modest guest, GPU untouched. Research reports (Podman/
QEMU feasibility + base-image choice, all claims cited) are in the session
transcripts `ContainerVmFeasibility` and `VmImageChoice`; key facts also
recorded as VS-51 implementation notes.

## Verification order if approved

1. `ls -l /dev/kvm` inside the container -> device present.
2. `scripts/vm.sh build` -> boots KVM-accelerated, cloud-init builds the golden.
3. `scripts/vm.sh up x11` + `ssh` + `snap/revert` round trip.
4. SELinux: no `avc: denied` for `container_t ... kvm_device` in audit.log
   during 2-3 (boolean silently ineffective -> stop and revisit).

## Decision options for the reviewing agent

- A. Approve as-is (recommended): minimal, reversible, documented routes.
- B. Reject the global SELinux boolean -> fallback: VMs run on the host
  (owner-launched), agent reaches guest SSH + needs a management channel
  (QMP/TCP or host SSH access) for snapshot revert — more moving parts, new
  considerations, card VS-51 AC#1 wording changes.
- C. Reject /dev/kvm in the container entirely -> VS-51 stays owner-in-the-loop
  for every boot; infra goals unmet.
