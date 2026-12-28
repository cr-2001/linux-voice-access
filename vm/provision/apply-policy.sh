#!/bin/bash
# Bake screen-blank / auto-lock / suspend OFF + quiet-session policy into the
# test VM guest. Runs INSIDE the guest as tester (sudo -n for the system part).
# Single source of truth: vm.sh provision pipes this over ssh at first clone boot
# (and `vm.sh provision <stack>` re-applies on demand), the golden build runs it from
# the seed ISO (vm/cloud-init/user-data.tmpl), and tests/e2e ensure_runtime re-runs
# the synced copy every scenario. Every step converges — safe at every boot.
#
# All keys below were MEASURED on the Fedora 43 / Plasma 6.7.6 golden guest
# (both stacks) — file/group/key/value table in the card notes and
# docs/VM-PLAYBOOK.md. Battery profile groups do not exist (the VM has no battery;
# only [AC] sections appear in powermanagementprofilesrc).
set -u
SUDO=""
[ "$(id -u)" != 0 ] && SUDO="sudo -n"
# sshd gives no session environment; systemctl --user needs the user bus.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"

kwc() { # kwc <file> <group> [subgroup] <key> <value>
  if [ $# -eq 5 ]; then kwriteconfig6 --file "$1" --group "$2" --group "$3" --key "$4" "$5"
  else kwriteconfig6 --file "$1" --group "$2" --key "$3" "$4"; fi
}

# --- 1. idle / power triggers OFF -------------------------------------------------
# powerdevil AC profile idle timers (DPMS power-off, dim, suspend). On this image the
# DPMS timers have no reader (no kwin sleepdisplay plugin, no consumer of
# displayPowerOffTimeout in any shipped binary) — zeroing them is belt-and-braces.
kwc powermanagementprofilesrc AC DPMS timeout 0
kwc powermanagementprofilesrc AC DPMSInfo displayPowerOffTimeout 0
kwc powermanagementprofilesrc AC DimDisplay timeout 0
kwc powermanagementprofilesrc AC SuspendSession idleTimeout 0
# THE screen-locker off switch. Plasma 6 hosts the kscreenlocker daemon inside
# ksmserver (X11) / kwin_wayland (Wayland), so [Daemon] Autostart=false changes
# nothing there — the daemon still ran and auto-locked at the 5-minute default
# (engaged at ~5:55 idle with Autostart=false). The real
# lever is kscreenlockersettings.kcfg: ksldapp.cpp registers an idle timeout only
# when `autolock() && timeout() > 0` — Autolock=false never arms it. LockGrace=5
# was the greeter's --graceTime 5000. LockOnResume=false drops the resume-lock
# path; LockOnStart=false is already the default (set explicitly anyway).
kwc kscreenlockerrc Daemon Autostart false
kwc kscreenlockerrc Daemon Autolock false
kwc kscreenlockerrc Daemon Timeout 0
kwc kscreenlockerrc Daemon LockOnResume false
kwc kscreenlockerrc Daemon LockOnStart false
# Night Color explicit off (pixel-stable screenshots; /usr/share/config.kcfg/
# nightlightsettings.kcfg: group NightColor, key Active, default false; Plasma 6.7
# has no separate automation keys).
kwc kwinrc NightColor Active false
# Session restore off: ksmserver restores windows only when loginMode is
# restorePreviousLogout or restoreSavedSession (binary-measured literals); any other
# value starts a fresh session.
kwc ksmserverrc General loginMode none

# --- 2. quiet session ---------------------------------------------------------------
# Notification SOUNDS off (libKF6Notifications: [Sounds] group of kdeglobals, key
# PlayEventSounds). Popups stay ON: linux-voice-access's own KDE notifications are the daemon
# feedback path (third-party popups are silenced via the autostart masks below).
kwc kdeglobals Sounds PlayEventSounds false
# KDE donation popup (Plasma >= 6.2 kded donationmessage module; December-only,
# annual). The module's own suppression lever (plasma-workspace
# donationmessage.cpp, measured): it skips when [ShowDonationMessage]
# yearLastSuppressedOrDonated in plasmashellstaterc equals the current year —
# exactly the "No Thanks" effect, and the year is written live each run so the
# December re-ask can never fire. Full path required: the module reads from
# GenericStateLocation, not ~/.config where kwc would place a bare filename.
mkdir -p ~/.local/state
kwriteconfig6 --file ~/.local/state/plasmashellstaterc --group ShowDonationMessage \
  --key yearLastSuppressedOrDonated "$(date +%Y)"
# Close every notification bubble this session already raised (the donation
# popup carries the Persistent flag and would squat on screen all session).
# qdbus6 is NOT on the guest PATH — gdbus is. The FDO interface has no
# enumeration method, so sweep the low id range: closing an already-closed
# id is a documented no-op. Provisioning/ensure_runtime runs before any
# daemon feedback, so nothing legitimate is lost.
for _nid in $(seq 1 64); do
  timeout 2 gdbus call --session --dest org.freedesktop.Notifications \
    --object-path /org/freedesktop/Notifications \
    --method org.freedesktop.Notifications.CloseNotification "$_nid" \
    >/dev/null 2>&1 || true
done
# baloo file indexing off — baloo_file.desktop autostart-condition reads exactly
# this key (measured), so next login does not start the indexer at all.
kwc baloofilerc "Basic Settings" Indexing-Enabled false
# Per-user autostart masks (Hidden=true beats every autostart phase):
#   org.kde.discover.notifier           update applet popups
#   org.freedesktop.problems.applet     abrt crash-dialog popup
#   org.kde.plasma-fallback-session-restore  crash-fallback window resurrection
#   localsearch-3                       GNOME indexer autostart (indexing class)
mkdir -p ~/.config/autostart
for f in org.kde.discover.notifier org.freedesktop.problems.applet \
         org.kde.plasma-fallback-session-restore localsearch-3; do
  [ -f ~/.config/autostart/$f.desktop ] && grep -q '^Hidden=true' ~/.config/autostart/$f.desktop || \
    printf '[Desktop Entry]\nHidden=true\n' > ~/.config/autostart/$f.desktop
done
# Virtual desktops: the suite's floor is TWO, always, before any test runs —
# window moves speak desktop numbers, and KWin rejects a move to a desktop
# that does not exist ('Invalid desktop number 2' with the single-desktop
# default). Baked here so the golden image and every clone boot carry the
# floor; kwin reads [Desktops] at session start, and the harness starts
# every suite run with a fresh session. Tests never create desktops of
# their own — the environment guarantees the floor.
kwc kwinrc Desktops Number 2
# Kill what this session already started — config alone only binds the next session.
# NOTE: pkill -x cannot match kscreenlocker_greet / DiscoverNotifier — the kernel
# comm name is truncated to 15 chars. These patterns cannot appear in this script's
# own argv (it runs as `bash -s` or `bash .../apply-policy.sh`), so -f is safe here
# (the playbook self-kill hazard was an inline ssh one-liner carrying the pattern).
pkill -f DiscoverNotifier 2>/dev/null
pkill -x abrt-applet 2>/dev/null
pkill -x baloo_file 2>/dev/null
pkill -f baloo_file_extractor 2>/dev/null
pkill -f 'kscreenlocker_greet --graceTime' 2>/dev/null
true

# --- 3. system: sleep targets, update stack, crash handlers, ssh keepalive ----------
$SUDO systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1
# PackageKit (D-Bus-activated update backend; apper + dnf-automatic are NOT installed —
# verified: `rpm -q apper` / `rpm -q dnf-automatic` both absent, and no
# flatpak user/system refresh timers exist; only the units below were found).
$SUDO systemctl mask --now packagekit.service packagekit-offline-update.service >/dev/null 2>&1
# repo-metadata refresh timer + flatpak's Fedora-repos seeding service
$SUDO systemctl disable --now dnf-makecache.timer >/dev/null 2>&1
$SUDO systemctl disable --now flatpak-add-fedora-repos.service >/dev/null 2>&1
# abrt crash capture chain (dialog path abrt-journal-core -> abrtd -> abrt-applet).
# drkonqi arrives via systemd-coredump -> drkonqi-coredump-launcher.socket (user),
# masked here too. Crash probe (kill -SEGV) after this policy: no dialog.
$SUDO systemctl mask --now abrtd.service abrt-journal-core.service abrt-oops.service \
     abrt-vmcore.service abrt-xorg.service >/dev/null 2>&1
timeout 10 systemctl --user mask --now drkonqi-coredump-launcher.socket \
     drkonqi-coredump-pickup.service drkonqi-coredump-cleanup.timer >/dev/null 2>&1
# The abrt applet also has a user D-Bus ACTIVATION entry
# (org.freedesktop.problems.applet.service) — masking the activated unit makes
# the name unstartable even if something calls it.
timeout 10 systemctl --user mask org-freedesktop-problems-applet.service >/dev/null 2>&1
# harness SSH: SLIRP idle-drops quiet connections; keepalive probes stop that.
if ! $SUDO test -f /etc/ssh/sshd_config.d/99-linux-voice-access-keepalive.conf; then
  printf 'ClientAliveInterval 60\nClientAliveCountMax 1000\n' |
    $SUDO tee /etc/ssh/sshd_config.d/99-linux-voice-access-keepalive.conf >/dev/null
  $SUDO sshd -t && $SUDO systemctl reload sshd
fi
echo "vs77-policy: applied"
