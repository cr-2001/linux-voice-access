# VM playbook — the VS-51 KDE test VM (agent-drivable, both Plasma stacks)

The goal (card VS-51): every host-side question — "is Dolphin on the a11y bus?", "why
did the gate prune X?", "repro VS-50 orphaning" — becomes a command the agent runs
alone, against a desktop it can break and restore at will. One golden guest, two
per-stack clones (`x11`, `wayland`), bare QEMU with full KVM acceleration driven over
QMP, SSH over SLIRP port-forwarding, screenshots in-guest.

Control plane: `scripts/vm.sh` (subcommands print their own usage). State lives in
`../voicectl-vm/` (sibling of the repo, on the host-mounted `/project` bind — images,
keys, serial logs, QMP sockets all survive container restarts).

## Host prerequisites (owner, one-time)

Full plan with per-change security analysis, blast radius, rollback, and the
verification order — written for the probe review gate:
`docs/VM-HOST-SETUP-PLAN.md`.

1. `/dev/kvm` access for the container's owning user:
   `sudo usermod -aG kvm c && systemctl --user daemon-reexec`   (or reboot)
2. SELinux boolean letting containers touch passed char devices:
   `sudo setsebool -P container_use_devices 1`
3. `agent-docker-container/run.sh`: add to the `podman run` line
   `--device /dev/kvm --group-add keep-groups`
   (`keep-groups` is what carries the `kvm` group into a rootless container; crun-only.)
4. Container packages: `dnf install -y qemu-system-x86 qemu-img genisoimage dbus-daemon`
   (reinstalled live 2026-11-29). They do NOT reliably persist: the exit-time
   `podman commit` in run.sh silently skipped when the KVM-flags edit broke the
   script — that is the proven cause of the 2026-11-29 regression (owner), and
   `Dockerfile.fedora` carries none of these names. Until the Dockerfile layer
   lands (chore card), re-verify with `rpm -q qemu-system-x86-core qemu-img
   genisoimage dbus-daemon` after every container rebuild.

No `--privileged`, no capabilities, no libvirt, no host service. Networking needs
nothing: QEMU's SLIRP user stack works unprivileged (`hostfwd` gives SSH at
`127.0.0.1:2201`/`:2202`); `--network=host` on the container additionally makes those
ports and the VNC displays (`:5901`/`:5902`) reachable from the host desktop too.

## First build (agent)

```
scripts/vm.sh pull     # base qcow2, sha256-pinned in vm.sh (F43 Cloud Base 1.6, 583 MB)
scripts/vm.sh seed     # (debug) render the NoCloud seed ISO standalone
scripts/vm.sh build    # boots the base with a NoCloud seed (vm/cloud-init/user-data.tmpl)
```

`build` runs the golden recipe through cloud-install: KDE Plasma group + `kwin-x11
plasma-workspace-x11` + the fixture set (Firefox/Dolphin/Konsole/Transmission,
Chromium/Kate/mpv/Clementine, at-spi2/pyatspi, wmctrl/xdotool/xclip/kdotool,
paplay), sddm autologin as `tester`,
lock/sleep disabled, and a `dnf versionlock` of `kwin* plasma* libplasma`. The lock is
load-bearing: upstream deleted the X11 session at Plasma 6.8 and Fedora's single-stream
policy would otherwise delete it from the guest with the next `dnf upgrade`.
`power_state` powers the guest off only when `/var/log/voicectl-build.ok` exists —
a failed build leaves the box up and `build` times out loudly; fix, `rm golden.qcow2`,
rebuild. The marker records the exact locked RPM versions (provenance).
The `build` wrapper supervises the qemu process: killing the wrapper kills the build
VM mid-install (proven 2026-11-29 — a backgrounded run reaped at its 300 s deadline
left a half-written golden and a serial log frozen at package 555/1165). Run it as a
job with no deadline; after any interrupted build, `rm golden.qcow2` before retrying.

## Daily use

| Need | Command |
|---|---|
| boot a stack | `scripts/vm.sh up x11` / `up wayland` |
| get in | `scripts/vm.sh ssh x11` (key: `../voicectl-vm/keys/id_vm_ed25519`) |
| what's alive | `scripts/vm.sh status` (pids, ports, snapshot list) |
| pristine state | `scripts/vm.sh snap x11 clean` once, then `scripts/vm.sh revert x11 clean` |
| switch stack on a disk | `scripts/vm.sh stack x11 wayland` (rewrites the sddm session file, reboots) |
| shut down | `scripts/vm.sh down x11` (ACPI; `kill` if wedged) |
| raw escape hatch | `scripts/vm.sh qmp x11 hmp 'info status'` |

Per-stack disks are qcow2 linked clones of the golden: the golden is never booted, so
one bad run can never poison the baseline; `rm ../voicectl-vm/guest-*.qcow2` is a
factory reset (next `up` re-clones).

Snapshots are **internal** (RAM + disk inside the clone, `savevm`-class):
`snap <stack> <name>` while running, `revert <stack> <name>` while running (live,
seconds) or when stopped (boots with `-loadvm`). That is the whole break/revert loop.
**Take a snapshot before the container stops**: `podman stop` kills the qemu process
with the guest still running — a guest-side power loss to the last saved state.

`snap` on a LIVE session is a trap (live 2026-11-29): QEMU refuses `savevm` outright
while the 9p share (`/mnt/offload`, tag `voicectl-offload`) is mounted, and after
`sudo umount /mnt/offload` the precopy iteration never converges on a running KDE —
the QMP socket stops answering entirely and the guest must be killed with `-9`. An
interrupted savevm is safe for the data (post-mortem `qemu-img check` showed only 2
leaked clusters, existing snapshots intact), but plan for it: snapshot early boots
(the `clean` tag was taken at VM_CLOCK 55 s — that converged fine), never a chatty
desktop. Reinstalling the e2e package deps from a fresh `clean` is minutes; a wedged
snap costs a killed guest.

## Constraints baked into vm.sh (do not "modernize" away)

- `aio=threads`, never `aio=io_uring`: Podman's default seccomp denies io_uring
  (ENOSYS), and Fedora 43+ SELinux denies it even seccomp-unconfined.
- No `-snapshot` / `snapshot=on` anywhere: a read-only image cannot hold the savevm
  the revert loop needs.
- SeaBIOS (default), no OVMF/pflash, no mounted ISOs on normal boots: writable
  non-snapshot-capable devices make `savevm` fail outright. The seed ISO rides only
  on the build boot, where no snapshot is ever taken.
- `-cpu host` + snapshots: fine while the guest only ever runs on this host.
- Co-tenancy: `-smp 4 -m 6144` default (`VM_SMP`/`VM_MEM` env overrides). The the host GPU
  XTX belongs to the LLM server; the guest renders on virtio-gpu software paths.

## Debug and evidence from inside the guest

- Desktop state: `wmctrl -lp`, `kdotool getactivewindow`, clipboard reads.
- A11y: `bench/probe_atspi.py --dump-nodes` (scp'd in) answers bus-membership and
  tree questions; VS-49's `bus_apps` trace lands in the debug capture.
- **The idle screensaver falsifies AT-SPI on kwin_wayland** (live 2026-11-30, cost
  several a7 runs): the locked/blanked session occludes every surface, Gecko then
  strips `showing` from document nodes (they read `['visible']` only — chrome
  keeps both), the daemon's visibility gate honestly prunes the page, and a
  scenario silently measures chrome only. Diagnose: `busctl --user call
  org.freedesktop.ScreenSaver /ScreenSaver org.freedesktop.ScreenSaver GetActive`
  must be `false`, and a document's states must include `showing`.
  `ensure_runtime` disables the locker daemon + the DPMS/dim/suspend timers in
  config, holds lifetime inhibits, and clears an engaged blank — but the
  CONFIGS ONLY APPLY TO SESSIONS BOOTED AFTER THEM: a running session keeps
  its live locker (killing `kscreenlocker_greet` just respawns it, and no
  unlock D-Bus API exists on ksmserver/ksmserver /KSMServer) — after first
  writing them, REBOOT the guest. Inhibit detail: powerdevil6 ignores
  `org.freedesktop.ScreenSaver.Inhibit` AND `org.freedesktop.PowerManagement.Inhibit`;
  the one that stops DPMS is `org.kde.Solid.PowerManagement.PolicyAgent`
  `/org/kde/Solid/PowerManagement/PolicyAgent` `AddInhibition(us s)` — the
  shipped inhibit holds all three. Also: `pkill -f` over ssh matches the
  launching shell's own cmdline — self-kill, exit 255; use a pidfile.
- Screenshots (vision): `spectacle -b -n -o /tmp/s.png` (the `-o` is REQUIRED —
  a bare path is accepted and silently ignored, proven 2026-11-29) then
  `vm.sh ssh ... cat` or scp back; `read` decodes the PNG. grim IS in the guest
  image but useless there: it always answers "compositor doesn't support the
  screen capture protocol" (live 2026-11-30, both stacks — NOT a sickness, do
  not revert over it), so the screenshot helper tries grim then falls back to
  spectacle and verifies a NON-EMPTY file (spectacle on X11 can return 0
  before the PNG lands — end.png was silently missing until the file check).
  VNC (`:5901`/`:5902`) for the owner's eyeballs.
- Serial console: `../voicectl-vm/serial-<stack>.log` catches pre-login breakage;
  `qemu-<stack>.out` is the qemu-side error stream.
- File findings: sidecars/dumps come back into `debug-captures/`-shaped artifacts and
  get attached to the card (`backlog task edit VS-N --append-notes`).

## Feature-test doctrine (owner ruling 2026-12-08, from the VS-7 b13 experience)

1. **Pilot real before scripting.** Before writing a scenario, boot the REAL daemon
   in the guest (not the injector) and drive the feature with real clicks/keys,
   reading `spectacle` screenshots back with `read` as the first truth. It kills
   stack/toolkit dead-ends in one screenshot: the focus-gate probe's kdotool
   `windowactivate` cells emitted nothing on wayland (activation never landed), and
   a scripted run lost windowed budget learning the same fact the pilot sees
   immediately.
2. **Every listener lane self-reports.** Any lane whose failure mode is silence —
   D-Bus signal subscriptions, event pumps — logs its state as it starts:
   registration accepted (with the reply), first event seen (with its source), and
   a no-signal timeout ("registered, 0 focused events in 30 s"), all to stderr and
   the debug event log. VS-7 proved the cost of the alternative: the harness
   connection silently never received Qt/GTK focused events, and the bug was
   invisible until a temporary signal-dump lane was bolted on mid-debug. This
   extends the VS-49 rule — if the owner can measure it and the logs cannot, that
   is a logging bug — to *absence*: silence must name itself.
3. **The scripted e2e run stays the acceptance bar.** The pilot proves the feature
   works when a human drives the real boot order; only the scripted run catches the
   production-wiring class of bug — VS-7's interface+member-filtered AddMatch rule
   silently dropped focused events for late-registered connections, and no amount
   of clicking would have hit it. Vision-read screenshots per cell remain mandatory
   (VS-62 contract); the pilot complements the suite, never replaces it.

## Feature-test harness (VS-62)

`tests/e2e/` drives feature scenarios against a booted guest over SSH:
`run_scenario.py` (host runner) -> `scenarios/<name>.py` (`run(ctx) -> int`)
built on `lib/guest.py` (ssh/tar-sync), `lib/fixture.py` (desktop state with
readiness gates), `lib/probes.py` (OS-state reads) and `lib/inject_main.py`
(an in-guest injector that delivers phrases at the daemon's `deliver()` seam,
skipping audio/engines/tray — `deliver` results surface in the debug
`events.jsonl`, never as a return value).

Run a scenario (guest must already be up — the runner never calls vm.sh):

```
scripts/vm.sh up wayland                                   # owner/main session
.venv/bin/python tests/e2e/run_scenario.py --scenario <name> [--stack wayland|x11]
```

Exit 0 prints `scenario <name>: PASS`, exit 1 names the failed `ctx.fail()`
step. Each run re-syncs the repo and the venv pins into `~/voicectl`
(idempotent) and runs `ensure_runtime` (9p models mount + uinput ACL).

**Artifacts per run:** `/project/voicectl-vm/e2e-runs/<scenario>-<UTCts>/` —
`probe.log`, the uploaded phrase files, per-injection debug dirs
(`inject-N/debug/session-*/events.jsonl` + `atspi-*.jsonl` node dumps) and
`end.png`. Nothing from `e2e-runs/` is ever committed; scenario code, fixture
pages (`tests/e2e/pages/`, titles pinned by the VS-62 contract) and bench
summaries are what commit.

**VM single-tenancy (hard rule):** one session owns the guest at a time.
Only the main session boots/reverts/powers it via `scripts/vm.sh`; workers
write harness/scenario code and never SSH. A running scenario must not
overlap another, and while the injector runs no daemon may be up: it owns
`org.voicectl.Identity` on the session bus, and a second owner means the
identity pushes — the whole per-app-keys premise — land nowhere.

## Open work on this card

- `tests/e2e`: desktop scenarios over SSH (inject at the STT boundary — the
  stub/fake engine profile is the planned mechanism — assert window/clipboard/a11y
  state), per-stack matrix, VS-50 orphaning repro, Wayland cutover drill as marquee.
- voicectl inside the guest: deps (dbus-fast, pystray, silero onnx) and the repo get
  scp'd in during the e2e phase, pinned like the bench env.
