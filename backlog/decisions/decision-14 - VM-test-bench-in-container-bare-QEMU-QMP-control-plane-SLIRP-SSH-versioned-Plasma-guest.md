---
id: decision-14
title: >-
  VM test bench: in-container bare QEMU + QMP control plane, SLIRP SSH,
  versioned Plasma guest
date: '2026-11-29T16:52:00Z'
status: accepted
---
## Context

Every host-side question (a11y bus membership, why the visibility gate pruned X,
repro bugs) cost the owner terminal trips on a box that also runs a 93 GB-class GPU
LLM server (VS-51). Dev containers cannot reach the host network, so the reachability
question had one structural answer per the research scouts: run the VM where the
agent already lives — inside the dev container — with the owner granting two host
prerequisites once (kvm group for the container user, SELinux
container_use_devices), reviewed in docs/VM-HOST-SETUP-PLAN.md. libvirt is not
available there and needs root; privileged containers were rejected.

## Decision

Bare qemu-system inside the dev container is the control plane: qcow2 golden guest
(Fedora 43 Cloud Base, KDE Plasma group, kwin-x11 + kwin_wayland, fixtures, tester
autologin, dnf versionlock kwin*/plasma* — upstream deletes the X11 session at
6.8), booted SeaBIOS with aio=threads (Podman seccomp denies io_uring; SELinux too),
no OVMF/pflash and no read-only snapshot flags (savevm needs a writable image and
pflash breaks savevm), user-mode SLIRP networking with hostfwd SSH (:2201 x11,
:2202 wayland) so nothing needs CAP_NET_ADMIN, and QMP unix sockets driven by
scripts/vm.sh (up/down/stack/snap/revert) for the live break/revert loop — internal
snapshots (RAM+disk) inside linked per-stack clones; the golden is never booted.
No libvirt, no --privileged, no host services, no GPU passthrough (co-tenancy:
-smp 4 -m 6144 defaults).

## Consequences

The agent boots, breaks, snapshots, reverts and SSH-drives a real Plasma desktop
(kwin_wayland = primary bench per decision-13) with zero owner hand-steps; guest
state is reproducible from golden in seconds. Constraints are load-bearing and
pinned in scripts/vm.sh: take a snapshot before any container stop (podman stop
kills qemu = guest power loss), -cpu host ties snapshots to this host, container
packages (qemu-system-x86, qemu-img, genisoimage, dbus-daemon) must survive
container rebuilds — a Dockerfile layer is the durable fix (owner call). Versionlock
defers the Plasma 6.8 X11 deletion in the guest only; the probe pin stands
separately. The functional test suite built on this bench is VS-62.

