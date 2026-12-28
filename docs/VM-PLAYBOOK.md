# VM playbook — the VS-51 KDE test VM (agent-drivable, both Plasma stacks)

The goal (card VS-51): every host-side question becomes a command the agent runs
alone. Examples: "is Dolphin on the a11y bus?", "why did the gate prune X?",
"repro VS-50 orphaning". The agent works against a desktop it can break and
restore at will. One golden guest, two
per-stack clones (`x11`, `wayland`), bare QEMU with full KVM acceleration driven over
QMP, SSH over SLIRP port-forwarding, screenshots from the hypervisor's
framebuffer (see "Debug and evidence from inside the guest").

Control plane: `scripts/vm.sh` (subcommands print their own usage). State lives in
`../linux-voice-access-vm/` (sibling of the repo, on the host-mounted `/project` bind — images,
keys, serial logs, QMP sockets all survive container restarts).

## Host prerequisites (owner, one-time)

1. `/dev/kvm` access for the container's owning user:
   `sudo usermod -aG kvm c && systemctl --user daemon-reexec`   (or reboot)
2. SELinux boolean letting containers touch passed char devices:
   `sudo setsebool -P container_use_devices 1`
3. `agent-docker-container/run.sh`: add to the `podman run` line
   `--device /dev/kvm --group-add keep-groups`
   (`keep-groups` is what carries the `kvm` group into a rootless container; crun-only.)
4. Container packages: `dnf install -y qemu-system-x86 qemu-img genisoimage dbus-daemon`
   (reinstalled live 2026-11-29). They do NOT reliably persist: the exit-time
   `podman commit` in run.sh skipped silently when the KVM-flags edit broke the
   script. That skip is the proven cause of the 2026-11-29 regression (owner),
   and `Dockerfile.fedora` carries none of these names. Until the Dockerfile
   layer lands (chore card), re-verify with `rpm -q qemu-system-x86-core qemu-img
   genisoimage dbus-daemon` after every container rebuild.

No `--privileged`, no capabilities, no libvirt, no host service. Networking needs
nothing: QEMU's SLIRP user stack works unprivileged (`hostfwd` gives SSH at
`127.0.0.1:2201`/`:2202`); `--network=host` on the container additionally makes those
ports and the VNC displays (`:5901`/`:5902`) reachable from the host desktop too.

### Guest component: PySide6 (VS-68, not yet baked into the golden)

The overlay helper and its confirmation panel (decision-23) are PySide6/QML, so
any e2e test that shows the number grid or the confirmation panel needs
`python3-pyside6` in the guest. It is NOT in the golden image and NOT in
`vm/provision/apply-policy.sh` — the owner holds the decision to bake it in
until finalization. Scenarios install it in-guest with an idempotent guard so repeat
reverts stay fast:

```sh
rpm -q python3-pyside6 >/dev/null || sudo dnf install -y python3-pyside6
```

`rpm -q python3-pyside6` reports the exact NEVRA; record it in the run's notes.
Measured 2026-12-11 on the vs77-off baseline (Fedora Server in-guest):
`python3-pyside6-6.10.3-1.fc43.x86_64`. The layer-shell QML module
(`org.kde.layershell`) ships with the plasma desktop already on both clones, so
nothing else is needed for the Wayland surface.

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
`power_state` powers the guest off only when `/var/log/linux-voice-access-build.ok` exists —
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
| get in | `scripts/vm.sh ssh x11` (key: `../linux-voice-access-vm/keys/id_vm_ed25519`) |
| what's alive | `scripts/vm.sh status` (pids, ports, snapshot list) |
| pristine state | `scripts/vm.sh snap x11 clean` once, then `scripts/vm.sh revert x11 clean` |
| switch stack on a disk | `scripts/vm.sh stack x11 wayland` (rewrites the sddm session file, reboots) |
| shut down | `scripts/vm.sh down x11` (ACPI; `kill` if wedged) |
| raw escape hatch | `scripts/vm.sh qmp x11 hmp 'info status'` |

Per-stack disks are qcow2 linked clones of the golden. The playbook never boots
the golden, so one bad run cannot poison the baseline;
`rm ../linux-voice-access-vm/guest-*.qcow2` is a factory reset (next `up` re-clones).

Snapshots are **internal** (RAM + disk inside the clone, `savevm`-class):
`snap <stack> <name>` while running, `revert <stack> <name>` while running (live,
seconds) or when stopped (boots with `-loadvm`). Those two commands are the whole
break/revert loop.
**Take a snapshot before the container stops**: `podman stop` kills the qemu
process with the guest still running, so the guest takes a power loss back to
the last saved state.

`snap` on a LIVE session is a trap (live 2026-11-29): QEMU refuses `savevm`
outright while the 9p share (`/mnt/models`, tag `linux-voice-access-models`) is mounted,
and after `sudo umount /mnt/models` the precopy iteration never converges on a
running KDE. The QMP socket stops answering entirely, and you must kill the guest
with `-9`. An interrupted savevm is safe for the data (post-mortem
`qemu-img check` showed only 2 leaked clusters, existing snapshots intact), but
plan for it: snapshot early boots (the `clean` tag comes from an early boot at
VM_CLOCK 55 s, and that converged fine), never a chatty desktop. Reinstalling
the e2e package deps from a fresh `clean` takes minutes; a wedged snap costs a
killed guest.

## Constraints baked into vm.sh (do not "modernize" away)

- `aio=threads`, never `aio=io_uring`: Podman's default seccomp denies io_uring
  (ENOSYS), and Fedora 43+ SELinux denies it even seccomp-unconfined.
- No `-snapshot` / `snapshot=on` anywhere: a read-only image cannot hold the savevm
  the revert loop needs.
- SeaBIOS (default), no OVMF/pflash, no mounted ISOs on normal boots: writable
  non-snapshot-capable devices make `savevm` fail outright. The seed ISO rides only
  on the build boot, where no snapshot is ever taken.
- `-cpu host` + snapshots: fine while the guest only ever runs on this host.
- Co-tenancy: `-smp 4 -m 6144` default (`VM_SMP`/`VM_MEM` env overrides). The host GPU
  belongs to the LLM server; the guest renders on virtio-gpu software paths.
- wl-clipboard must be >= 2.3.0 in-guest: Fedora 43's repo ships 2.2.1, which spawns a
  phantom clipboard-owning window on every copy under KWin 6.6 — a keyboard focus thief
  that made the paste-gate cells flake (measured 2026-12-27). The golden recipe builds
  2.3.0 from source into `/usr/local/bin` (it shadows the repo binary on PATH) and fails
  the build when the version gate misses. No runtime step ever builds or reinstalls it —
  suite code only probes `wl-copy --version`. The live clones carry the binary at
  `/usr/local/bin` already; the next golden build bakes it for new clones.

## Idle & quiet policy (VS-77) — baked into the image, not applied at runtime

The golden ships the test-VM policy; no run, scenario, or probe has to remember
steps. Single source of truth: `vm/provision/apply-policy.sh` (idempotent, runs
as `tester`). It executes: at golden build (cloud-init runcmd installs it into
`/usr/local/lib/linux_voice_access/` and runs it — the script rides on the seed ISO via
`cmd_seed`), at the first boot of every freshly created clone (`vm.sh up`
detects the new disk and calls `provision`), on demand (`scripts/vm.sh
provision <stack>` — use it after restoring a snapshot older than the bake),
and inside every e2e session (`sync_repo` re-runs the synced copy). The values below
are MEASURED on this image (Fedora 43, Plasma 6.7.6, both stacks, 2026-12-11);
evidence in `/project/linux-voice-access-vm/e2e-runs/vs77-20261211T003354/`.

### The three idle/power triggers

| Trigger | File | Group | Key: before (default) → off | Notes (measured) |
|---|---|---|---|---|
| Idle auto-LOCK (both stacks) | `~/.config/kscreenlockerrc` | `[Daemon]` | `Autolock` true → **false**; `Timeout` 5 → 0; `LockOnResume` true → false | THE trigger. ksldapp.cpp arms the KIdleTime timer only when `autolock() && timeout() > 0`; default 5 min locked a fresh armed session at ~5:55 idle. `Autostart=false` is NOT the switch (daemon is hosted by ksmserver on X11 / kwin_wayland on Wayland; it locked anyway with Autostart=false) — kept for legacy hygiene. |
| Screen-power / DPMS idle | `~/.config/powermanagementprofilesrc` | `[AC][DPMS]`, `[AC][DPMSInfo]`, `[AC][DimDisplay]` | `timeout`/`displayPowerOffTimeout` → 0 | **No reader exists on this image**: armed at 60 s, nothing blanked on either stack; no `sleepdisplay` kwin plugin file ships, and no shipped binary/library contains `displayPowerOffTimeout`. Zeroed as a precaution. |
| Idle SUSPEND | same file + systemd | `[AC][SuspendSession]` + targets | `idleTimeout` → 0; `sleep/suspend/hibernate/hybrid-sleep.target` masked | Armed at 60 s: no attempt in the journal; targets masked (double lock). |

Battery/LowBattery profile groups do not exist (no battery hardware) — AC-only
is the complete set.

### Quiet-session policy (per-finding verdicts)

| Item | State on image | Policy applied |
|---|---|---|
| apper | NOT installed (`rpm -q apper`) | n/a |
| dnf-automatic | NOT installed | n/a |
| flatpak update/refresh timers | NOT present (only `flatpak-add-fedora-repos.service`, enabled) | disable the service |
| PackageKit | installed, `packagekit.service` static (D-Bus-activated) | mask `packagekit.service` + `packagekit-offline-update.service` |
| dnf-makecache.timer | enabled (repo-metadata refresh) | disable |
| Discover update applet | autostarts (`org.kde.discover.notifier.desktop`) | user autostart `Hidden=true` + kill |
| Crash dialogs (drkonqi) | `plasma-drkonqi` present, rides `systemd-coredump`; guest also ships abrt (`abrtd` enabled, applet autostarts) | mask abrtd chain + drkonqi-coredump user units; core dumps are off anyway (RLIMIT_CORE=0 — a deliberate `kill -SEGV` konsole produced no dialog, both stacks: "terminated abnormally without generating a coredump", zero handler processes, desktop-only window list) |
| abrt applet D-Bus name | activatable (`org.freedesktop.problems.applet`) | autostart `Hidden=true` + mask the user unit |
| baloo indexer | running (`baloo_file`) | `~/.config/baloofilerc [Basic Settings] Indexing-Enabled=false` — measured: `baloo_file.desktop`'s `X-KDE-autostart-condition` reads exactly this key, so next login does not start it |
| localsearch (GNOME indexer) | autostart entry present, process absent | `Hidden=true` |
| KWin/ksmserver session restore | default restores (`ksmserverrc` absent; ksmserver restores when `loginMode` is `restorePreviousLogout`/`restoreSavedSession` — binary-measured) | `[General] loginMode=none` + `org.kde.plasma-fallback-session-restore` autostart `Hidden=true` |
| Night Color | off by default; `nightlightsettings.kcfg`: `[NightColor] Active` default false, NO automation keys in Plasma 6.7 | explicit `Active=false` (pixel stability) |
| Notification SOUNDS | no sound hardware at all (`-audiodev none`; 0 PCI audio devices, `/dev/snd` empty, PipeWire sink `auto_null`); sound-carrying notification probe: zero audio streams | config too: `kdeglobals [Sounds] PlayEventSounds=false` |
| Notification POPUPS | plasmashell daemon (`org.freedesktop.Notifications`), popups work | **kept ON** (recorded verdict: linux-voice-access's own KDE notifications are the daemon feedback path; third-party popup sources are the disabled applets above) |
| KDE donation popup (kded `donationmessage`, Plasma >= 6.2) | fired during the VS-131 pilot (December window, install age > 14 d) | `~/.local/state/plasmashellstaterc [ShowDonationMessage] yearLastSuppressedOrDonated=$(date +%Y)` — measured from donationmessage.cpp: the module skips when the value equals the current year (the "No Thanks" lever); written live every provision run, plus a guarded CloseAllNotifications for the current session |
| Fedora first-login / welcome | `plasma-welcome` package installed, NO autostart entry on disk anywhere, `~/.config/plasma-welcomerc` already seeded, no firstlogin kioslave hints | nothing to disable (recorded) |
| harness SSH idle-drops | `ClientAlive` unset | `/etc/ssh/sshd_config.d/99-linux-voice-access-keepalive.conf`: `ClientAliveInterval 60`, `ClientAliveCountMax 1000` |

### Idle proof & the snapshot trap

Armed with a 60 s tripwire, the pre-fix image locked both stacks at ~5 min idle
(`GetActive=true`, `LockedHint=yes`, greeter `--graceTime 5000` = `LockGrace`).
With the baked off-state, 8.5-minute idle on both stacks: no greeter process,
`GetActive=false`, `LockedHint=no`, non-black screenshots, no suspend entries,
same boot_id (probe outputs: `e2e-runs/vs77-20261211T003354/t2b-*`).

Golden-bake method: **booted the golden once** (no seed, hostfwd `:2203`,
serial to `serial-golden-bake.log`) and piped the policy in. No offline mount
works here, because the container has no qemu-nbd module, no fuse, and no
libguestfs, so this was the only route. Changing config files also did not need
a full `vm.sh build` rebuild (30–60 min). `golden.pre-vs77.qcow2` is the
pre-bake backup.
**Snapshots taken BEFORE 2026-12-11 (`clean`, `e2e-ready`, `apps-20261130`)
predate the bake**: they still freeze the armed pre-policy config plus a live
locker in RAM, so `revert` into them lands at a locked screen (the SnapVerbs
2026-12-10 failure mode) — take fresh snapshots from a clone of the baked
golden and retire the old tags instead of reverting into them.

## Debug and evidence from inside the guest

- **Harness-only guest access:** every guest command an agent runs goes
  THROUGH the harness —
  `tests.e2e.lib.guest.connect(stack)` (+`env_pre`, `sh`/`sh_try`/`spawn`),
  `lib/kit.py` (inject/stream/artifacts), `lib/probes.py` (windows, a11y,
  screenshots) — or the suite itself (`pytest -m e2e …`), which is the correct
  repro for any e2e failure. Hand-rolled `ssh` here-docs and pipes bypass the
  traps the harness exists to solve: sshd pipe
  retention (`setsid` + detached fds), missing `env_pre` (`Cannot open
  display`, dead D-Bus clients), no artifact pull (a failed leg with no
  evidence), `pkill -f` self-kill. If the library lacks the probe you need,
  ADD the library function and use it — never a one-off channel around it.
  Read-only spot checks (`pgrep`, `journalctl`, `coredumpctl`) are fine raw.
- Desktop state: `wmctrl -lp`, `kdotool getactivewindow`, clipboard reads.
- A11y: `tests/bench/probe_atspi.py --dump-nodes` (scp'd in) answers bus-membership and
  tree questions; VS-49's `bus_apps` trace lands in the debug capture.
- **The idle screensaver falsifies AT-SPI on kwin_wayland** (live 2026-11-30,
  cost several a7 runs): the locked/blanked session occludes every surface, Gecko
  then strips `showing` from document nodes (they read `['visible']` only — chrome
  keeps both), the daemon's visibility gate prunes the page correctly, and the
  test silently measures chrome only. Diagnose: `busctl --user call
  org.freedesktop.ScreenSaver /ScreenSaver org.freedesktop.ScreenSaver GetActive`
  must be `false`, and a document's states must include `showing`.
  SINCE VS-77 THE TRIGGERS ARE OFF IN THE IMAGE (section above): a clone of
  the baked golden, and every snapshot taken from it, boots and restores with
  no DPMS blank, no idle auto-lock, no suspend. What still holds: guest
  CONFIG governs only sessions booted after it, so an un-baked image (or a
  pre-2026-12-11 snapshot) keeps its live locker. No unlock D-Bus API exists
  on ksmserver/KSMServer, and killing `kscreenlocker_greet` just respawns it;
  the fix there is to apply `vm/provision/apply-policy.sh` and REBOOT.
  The runtime triple inhibit (`ensure_runtime`) stays as a precaution for
  measurement runs on un-baked images: powerdevil6 ignores
  `org.freedesktop.ScreenSaver.Inhibit` AND `org.freedesktop.PowerManagement.Inhibit`;
  the one that stops DPMS is `org.kde.Solid.PowerManagement.PolicyAgent`
  `/org/kde/Solid/PowerManagement/PolicyAgent` `AddInhibition(us s)` — the
  shipped inhibit holds all three. Also: `pkill -f` over ssh matches the
  launching shell's own cmdline, so it self-kills with exit 255; use a pidfile.
- Screenshots (vision): the helper (`tests/e2e/lib/probes.py::screenshot`) dumps
  the **hypervisor's framebuffer** first: `scripts/vm.sh qmp <stack> hmp
  'screendump /tmp/x.ppm'`, which qemu writes on the CONTAINER (host) side, then
  converts PPM→PNG. It yields 1280x800 in ~0.1 s on both stacks, the guest
  needs no install, and nothing in the guest can destabilise (rewritten
  2026-12-11).
  - `grim` is in the image and useless: kwin 6.7.6 advertises no capture global
    at all (its registry offers `zwlr_layer_shell_v1` and nothing screencopy
    shaped), so grim can only answer "compositor doesn't support the screen
    capture protocol" (first seen 2026-11-30, re-measured 2026-12-11 — NOT a
    sickness, do not revert over it).
  - The harness keeps `spectacle -b -n -o /tmp/s.png` (`-o` REQUIRED, proven
    2026-11-29) as the X11-stack fallback, and the helper verifies a NON-EMPTY
    file (spectacle can return 0 before the PNG lands; `end.png` went missing
    silently until that check existed). The helper NEVER attempts it on
    Wayland: it crashes kwin_wayland (AGENTS.md #7), and the helper now raises
    instead of running it there. KWin's own
    `org.kde.KWin.ScreenShot2` `/org/kde/KWin/ScreenShot2` `CaptureWorkspace` is
    the same code path and answers `Error.NoAuthorized` to a bare caller
    (measured 2026-12-11), so no supported in-session grab exists on Wayland.
  - The dump really does contain the overlay: with the hint helper showing
    `{"op":"show","chips":[{"num":1,"label":"CHIPTEST","x":300,"y":300}]}` the
    frame contains the chip (2026-12-11, kwin_wayland). The trap when
    testing that: a pipe-fed helper exits the moment stdin closes, so
    `echo '{"op":"show",...}' | overlay_qt.py` is gone long before the dump;
    hold it open with `(cat req.txt; sleep 12) | overlay_qt.py`.
  VNC (`:5901`/`:5902`) for the owner's eyeballs.
- Serial console: `../linux-voice-access-vm/serial-<stack>.log` catches pre-login breakage;
  `qemu-<stack>.out` is the qemu-side error stream.
- File findings: sidecars/dumps come back into `debug-captures/`-shaped
  artifacts; attach them to the card (`backlog task edit VS-N --append-notes`).

## Feature-test doctrine (owner ruling 2026-12-08, from the VS-7 b13 experience)

1. **Pilot real before scripting.** Before writing an e2e test, boot the REAL daemon
   in the guest (not the injector) and drive the feature with real clicks/keys,
   reading screenshots back with `read` as the first truth
   (`probes.screenshot` works on both stacks). One screenshot ends a
   stack/toolkit dead-end: the focus-gate probe's kdotool
   `windowactivate` cells emitted nothing on wayland (activation never landed), and
   a scripted run spent its windowed budget learning the same fact the pilot sees
   immediately.
2. **Every listener lane self-reports.** Any lane whose failure mode is silence —
   D-Bus signal subscriptions, event pumps — logs its state as it starts:
   registration accepted (with the reply), first event seen (with its source), and
   a no-signal timeout ("registered, 0 focused events in 30 s"), all to stderr and
   the debug event log. VS-7 proved the cost of the alternative: the harness
   connection silently never received Qt/GTK focused events, and the bug stayed
   invisible until a temporary signal-dump lane was added mid-debug. This extends
   the VS-49 rule (if the owner can measure it and the logs cannot, that is a
   logging bug) to *absence*: a lane that receives no event must log that.
3. **The scripted e2e run stays the acceptance bar.** The pilot proves the feature
   works when a human drives the real boot order; only the scripted run catches the
   production-wiring class of bug — VS-7's interface+member-filtered AddMatch rule
   silently dropped focused events for late-registered connections, and no amount
   of clicking would have hit it. Vision-read screenshots per cell remain mandatory
   (VS-62 contract); the pilot complements the suite, and it never replaces it.

## Feature-test harness (VS-62)

`tests/e2e/` is a pytest suite (`test_*.py`, marker `e2e`) that drives the
real daemon against a booted guest over SSH. `conftest.py` owns the one
`Ctx` (from `run_scenario.py`: guest handle, fixture, probes, artifact dir)
for the session; `lib/guest.py` (ssh/tar-sync), `lib/fixture.py` (desktop
state with readiness gates), `lib/probes.py` (OS-state reads) and
`lib/inject_main.py`
(an in-guest injector that delivers phrases at the daemon's `deliver()` seam,
skipping audio/engines/tray — `deliver` results surface in the debug
`events.jsonl`, never as a return value);
`lib/poll.py` (the one `wait_for` primitive — bounded, predicate-based, and
the only permitted way to wait in e2e code), `lib/focus_ops.py`
(`focus_cmd`/`send_chord`: a focus move verified in-guest before the keys
land, both stacks), `lib/evidence.py` (`InjectEvidence` parses one injection's
events + daemon stderr into verdicts, refusals, pastes, and confirm
arms/fires; the both-flows doctrine is documented there), `lib/guest.py`'s
`set_config_keys` (idempotent TOML section rewrite), and
`lib/field_reader.py` + `lib/field_text.py` (read any named AT-SPI widget's
text in-guest, generic walk with a fallback role).

**Shared-code placement (owner ruling 2026-12-27, consolidation completed the
same day):** every test-neutral e2e helper lives in `tests/e2e/lib/` —
check that package before writing any new helper. The historical
`scenarios/sN_helpers/` packages are gone: their kits, AT-SPI dump
parsers, KWin desktop queries and in-guest scripts now sit in `lib/` as
`kit.py`, `atspi_dump.py`, `kwin_desktops.py` and friends.
Test-local code that serves one test stays inside that test's file;
promote to `lib/` when a second test needs it, with a run on both stacks
as the acceptance check.
The one wait primitive is `lib/poll.py`'s async `wait_for` — no sleeps as
settles, no poll loops in test code.

Run the suite (guest must already be up — pytest never calls vm.sh):

```
scripts/vm.sh up wayland                                   # owner/main session
VOICCTL_E2E_STACK=wayland .venv/bin/python -m pytest -q -m e2e tests/e2e
```

pytest's own verdict line replaces the old `scenario <name>: PASS` line.
The session fixture re-syncs the repo and the venv pins into
`~/linux-voice-access` (idempotent) and runs `ensure_runtime` (9p models
mount + uinput ACL, plus the VS-77 policy re-assert via
`vm/provision/apply-policy.sh` — see "Idle & quiet policy").

**Artifacts per session:** `/project/linux-voice-access-vm/e2e-runs/pytest-<stack>-<UTCts>/` —
`probe.log`, `timings.json` (wall seconds for `guest_connect`,
`ensure_runtime`, `sync_repo`), the uploaded phrase files, and
per-injection debug dirs (`inject-N/debug/session-*/events.jsonl` +
`atspi-*.jsonl` node dumps). Never commit anything from
`e2e-runs/`; the commit carries test code, fixture pages
(`tests/e2e/pages/`, titles pinned by the VS-62 contract)
and bench summaries.

**VM single-tenancy (hard rule):** one session owns the guest at a time.
Only the main session boots/reverts/powers it via `scripts/vm.sh`; workers
write harness/test code and never SSH. A running e2e pytest session must not
overlap another, and while the injector runs no daemon may be up: it owns
`org.linuxvoiceaccess.Identity` on the session bus, and a second owner makes the
identity pushes land nowhere, which breaks the whole per-app-keys premise.

## Open work on this card

- `tests/e2e`: the pytest suite is the whole e2e surface (inject at the STT
  boundary via `lib/inject_main.py`; assert window/clipboard/a11y state);
  remaining: keep the both-stack run as the standing acceptance bar for new
  features, VS-50 orphaning repro, Wayland cutover drill as marquee.
- linux-voice-access inside the guest: deps (dbus-fast, pystray, silero onnx) and the repo get
  scp'd in during the e2e phase, pinned like the bench env.
