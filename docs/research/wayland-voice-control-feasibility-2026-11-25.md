# Wayland and voice control: can linux-voice-access survive the migration, and is Windows-Voice-Access parity possible on Wayland?

Researched 2026-11-25. Scope: linux-voice-access's current stack (`local://voicectl-current-state.md`) against
KDE Plasma Wayland, wlroots compositors (Hyprland / Sway / niri / labwc / COSMIC) and GNOME/Mutter.
Companion doc: `docs/research/windows-voice-access-gap-analysis-2026-11-25.md`.

Two corrections to existing repo assumptions come out of this, and they are load-bearing:

1. **kdotool cannot inject keystrokes.** It is a window-control tool only. Our key lane is `xdotool`
   (XTEST), which is dead on Wayland. So today the command lane has **no** Wayland-capable key-delivery path.
2. **The X11 escape hatch is closing under us.** Plasma 6.7 is the last X11 release, Plasma 6.8 removes the
   X11 session upstream, and the Fedora 44 update already obsoleted `kwin-x11` / `plasma-workspace-x11`.

---

## Method

Everything below is from primary sources (protocol XML + support registries, compositor source, portal
docs, kernel docs, project READMEs) plus two maintained community field guides. Secondary sources are used
only for cross-desktop support matrices and are labelled as such.

Wayland core and architecture:

- Wayland architecture (compositor owns evdev, routes input to the focused surface):
  <https://wayland.freedesktop.org/architecture.html>
- Wayland FAQ (scope of the protocol; no X-style global hooks): <https://wayland.freedesktop.org/faq.html>
- Kernel uinput (userspace-emulated input devices): <https://docs.kernel.org/input/uinput.html>

Protocol registries (implementation support tables, all read 2026-11-25, KWin column = 6.7, Mutter = 51):

- virtual keyboard (wtype): <https://wayland.app/protocols/virtual-keyboard-unstable-v1>
- input method v1: <https://wayland.app/protocols/input-method-unstable-v1> · v2:
  <https://wayland.app/protocols/input-method-unstable-v2>
- text input v3 (app side): <https://wayland.app/protocols/text-input-unstable-v3>
- ext-foreign-toplevel-list (staging, read-only):
  <https://wayland.app/protocols/ext-foreign-toplevel-list-v1>
- wlr-foreign-toplevel-management (unstable, with control requests):
  <https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1>
- wlr-layer-shell (overlays): <https://wayland.app/protocols/wlr-layer-shell-unstable-v1>
- ext-data-control (background clipboard): <https://wayland.app/protocols/ext-data-control-v1>
- KDE's private window protocol: <https://wayland.app/protocols/kde-plasma-window-management>

KDE / KWin:

- KWin scripting API (`Window` type: `minimized`, `closeable`, `maximizeMode`, `desktops`, `keepAbove`,
  `opacity`, `moveable`, `internalId` …): <https://api.kde.org/qml-org-kde-kwin-window.html> and
  <https://develop.kde.org/docs/plasma/kwin/api/>
- KWin scripting tutorial (scripts are JS/QML loaded into KWin): <https://develop.kde.org/docs/plasma/kwin>
- KWin `org.kde.kwin.Scripting` D-Bus interface (loadScript/start):
  <https://invent.kde.org/plasma/kwin/-/blob/master/src/scripting/scripting.cpp>
- KWin's own list of input-method interfaces (`zwp_input_panel_v1`, `zwp_input_method_v1` — i.e. v1, not v2),
  in `src/wayland_server.cpp`:
  <https://invent.kde.org/plasma/kwin/-/blob/ac646923159f04748e342a634639bc6eb2ebe72b/src/wayland_server.cpp>
- KWin screenshot D-Bus API XML: <https://invent.kde.org/plasma/kwin/-/raw/v6.8.0/src/plugins/screenshot/org.kde.KWin.ScreenShot2.xml>
  and its implementation (no caller allow-list, the caller PID is used only to hide the caller's own window):
  <https://invent.kde.org/plasma/kwin/-/raw/v6.8.0/src/plugins/screenshot/screenshotdbusinterface2.cpp>
- KWin refuses wlr-foreign-toplevel: bug 502647 **RESOLVED WONTFIX**
  (<https://bugs.kde.org/show_bug.cgi?id=502647>); KWin has no virtual-keyboard: bug 497774 **CONFIRMED (open)**
  (<https://bugs.kde.org/show_bug.cgi?id=497774>)
- KWin restricts `ext_data_control_manager_v1` to unsandboxed clients:
  <https://invent.kde.org/plasma/kwin/-/commit/ac646923159f04748e342a634639bc6eb2ebe72b>
- kdotool (window control via KWin scripting; explicitly no keyboard/mouse):
  <https://github.com/jinliu/kdotool> and its help text <https://github.com/jinliu/kdotool/blob/master/src/help.rs>
- Plasma going Wayland-only: <https://blogs.kde.org/2025/11/26/going-all-in-on-a-wayland-future>,
  last-X11 release prep <https://blog.davidedmundson.co.uk/blog/596>,
  Plasma 6.8 retires X11 <https://www.gentoo.org/support/news-items/2026-10-15-plasma68-retires-x11.html>,
  Fedora 44 fallout <https://lwn.net/Articles/1105130>,
  <https://discussion.fedoraproject.org/t/why-the-obsoletes-kwin-x11-and-plasma-workspace-x11-in-6-8/206847>

GNOME:

- mutter: "Support `virtual-keyboard-unstable-v1`" still an open request:
  <https://gitlab.gnome.org/GNOME/mutter/-/issues/1974>
- mutter: `ext-data-control` support request: <https://gitlab.gnome.org/GNOME/mutter/-/issues/3941>

Portals and libei:

- Remote Desktop portal (`ConnectToEIS` = libei input injection):
  <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html>
- Input Capture portal (read real input): <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.InputCapture.html>
- Clipboard portal (only extends Remote Desktop / Input Capture sessions):
  <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Clipboard.html>
- Screenshot portal (entitlement-gated, can prompt, targets screen/window/area):
  <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Screenshot.html>
- libei/EIS state of play, including Xwayland 23.2+ forwarding XTEST through the portal (Peter Hutterer):
  <https://who-t.blogspot.com/2026/07/libei-integrations-in-xdg-remotedesktop.html>
- libei protocol docs: <https://libinput.pages.freedesktop.org/libei>

Input tools:

- ydotool (uinput daemon, root/`input` perms, layout-blind keycodes):
  <https://github.com/ReimuNotMoe/ydotool/blob/master/README.md>
- wtype (virtual-keyboard client): <https://github.com/atx/wtype>
- wl-clipboard: <https://github.com/bugaevc/wl-clipboard>
- xdotool's own Wayland warning: <https://github.com/jordansissel/xdotool>
- AutoKey for Wayland (evdev + uinput for input, KWin scripts for window control, wl-clipboard for clipboard):
  <https://autokey-wayland.readthedocs.io/en/latest/technical.html>
- uinput permission model in practice: <https://discussion.fedoraproject.org/t/implications-of-change-permissions-on-uinput/128865>,
  <https://bbs.archlinux.org/viewtopic.php?id=302674>,
  <https://github.com/ValveSoftware/steam-devices/issues/71> (uinput grant as a sandbox escape)
- Upstream udev rules (input devices are group `input`; only joysticks get a `uaccess` ACL that would let a
  logged-in user read them): `50-udev-default.rules` lines 51-52 and `70-uaccess.rules` line 61 in systemd,
  <https://cgit.freedesktop.org/systemd/systemd/tree/src/udev/rules.d/50-udev-default.rules>,
  <https://cgit.freedesktop.org/systemd/systemd/tree/src/udev/rules.d/70-uaccess.rules>

Accessibility (element targeting):

- AT-SPI2 stack is a D-Bus protocol, independent of the display server:
  <https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html>
- Per-toolkit gotchas (a11y bus `IsEnabled`, Chromium/Electron `--force-renderer-accessibility` +
  `ACCESSIBILITY_ENABLED=1`, Firefox env, role/rect quirks):
  <https://xa11y.dev/explanation/accessibility-quirks/>
- Arch wiki troubleshooting list (Qt/GTK env knobs, `at-spi2-core`):
  <https://wiki.archlinux.org/title/Accessibility>
- Chromium's own AT-detection docs: <https://www.chromium.org/developers/design-documents/accessibility>

How other voice / desktop-automation projects actually cope:

- Talon's own requirement line ("Wayland compositors lack the APIs necessary for Talon and Wayland support
  is not planned"): <https://talonvoice.com/docs/sources/human/Documentation-main/core_talon/getting_started.md>
- splondike's Talon-requirements-vs-Wayland capability matrix, per desktop family:
  <https://github.com/splondike/wayland-accessibility-notes/blob/main/talon-requirements.md>
- Community Talon-on-Wayland guide (conclusion: use an X11 session): <https://github.com/dporkka/talon-guide>
- Talon uinput bridge for eye tracking on GNOME/Mutter: <https://github.com/AnarchySC/talon-wayland-bridge>
- Handy (open-source dictation) Linux setup, per desktop: <https://handy.computer/docs/linux> and
  paste tools <https://handy.computer/docs/paste-methods.html>
- computer-use-linux (AT-SPI + window targeting + input across GNOME/KDE/Hyprland/niri/COSMIC/i3/Sway/labwc);
  its per-compositor capability tables are the best available field data:
  <https://github.com/agent-sh/computer-use-linux>
- wdotool (libei + wlroots-protocol xdotool replacement, emerging): <https://github.com/cushycush/wdotool>
- Community clipboard-protocol matrix, 18 compositors (secondary):
  <https://clipmer.app/wayland-clipboard-support>

Verification limits, stated plainly:

- This research was done inside a Fedora 44 **container** (`/dev/input` and `/dev/uinput` absent, no session).
  No claim below was tested on the live host. Every host-specific fact is listed in the checklist at the end
  and is marked `[HOST VERIFY]`.
- Support tables from `wayland.app` are a maintained registry, not a vendor statement. Where a claim matters,
  it is backed by the compositor's own bug tracker or source (KWin bugs above, mutter issues above).
- Anything written `[INFERENCE]` is my reasoning, not a source.

---

## Breakage audit

| # | Claim | True? | Mechanism / reality | Evidence |
|---|-------|-------|---------------------|----------|
| 1 | "The compositor owns input; no client can see or inject keys globally" | **True (by design)** | The compositor owns evdev and KMS and sends events only to the surface under focus; there is no root window, no XTEST, no global grab at protocol level. | <https://wayland.freedesktop.org/architecture.html> (steps 1-3); <https://autokey-wayland.readthedocs.io/en/latest/technical.html> |
| 2 | "Reading `/dev/input` with evdev bypasses Wayland entirely" | **True** | evdev is below the compositor: the daemon reads raw key events before any compositor sees them, so it works identically on X11, Wayland, TTY. | <https://autokey-wayland.readthedocs.io/en/latest/technical.html>; <https://docs.kernel.org/input/uinput.html> |
| 3 | "evdev read needs the `input` group / a udev rule; distros restrict it" | **True** | Upstream udev gives `SUBSYSTEM=="input"` the group `input` and tags **only joysticks** with `uaccess`, so a normal logged-in user has no ACL on keyboards/mice; access needs group membership or a custom rule. Fedora ships an `input` group (confirmed present in the Fedora container's `/etc/group`); Arch guidance is to avoid the group and use uaccess rules instead. `[HOST VERIFY]` actual mode/group on our host. | systemd `50-udev-default.rules:51-52`, `70-uaccess.rules:61`; <https://bbs.archlinux.org/viewtopic.php?id=302674> |
| 4 | "uinput virtual devices bypass the compositor's isolation" | **True** | uinput creates a real kernel input device; libinput/the compositor treats it as hardware, so injected keys hit compositor keybindings, XWayland and Wayland clients alike. Compositor-independent by construction. | <https://docs.kernel.org/input/uinput.html>; ydotool README ("uses the uinput framework of the Linux kernel"); splondike items 16-18 rated G+/K+/W+ |
| 5 | "`/dev/uinput` is root-only; opening it is a security decision" | **True** | ydotool's README: the daemon "requires access to `/dev/uinput`. **This usually requires root permissions**". Distros leave it 0600; users add `KERNEL=="uinput", GROUP="input", MODE="0660"`. Consequence, quoted from Handy's docs: "being in the `input` group lets any app you run read what you type and type for you, not just ydotool". Valve closed a request to widen it as a sandbox-escape risk. | ydotool README; <https://discussion.fedoraproject.org/t/implications-of-change-permissions-on-uinput/128865>; <https://handy.computer/docs/linux>; <https://github.com/ValveSoftware/steam-devices/issues/71> |
| 6 | "xdotool is broken under Wayland" | **True, with one narrow exception** | XTEST only reaches X clients. Under a Wayland session that covers only XWayland windows, and only while an XWayland window has focus. Narrow exception: since Xwayland 23.2, XTEST can be translated to libei and asked through the Remote Desktop portal, i.e. with a user consent dialog. | xdotool README warning; <https://who-t.blogspot.com/2026/07/libei-integrations-in-xdg-remotedesktop.html>; <https://handy.computer/docs/linux> |
| 7 | "ydotool / uinput tools work under Wayland" | **True** | Kernel-level injection; requires the persistent `ydotoold` daemon (mandatory since v1.0) and uinput permissions; `key` takes raw keycodes so it is layout-blind (custom layouts need per-device config). | ydotool README (Runtime + "Custom keyboard layouts") |
| 8 | "wtype works on KDE and GNOME" | **False** | `zwp_virtual_keyboard_manager_v1` is implemented by Sway 1.11, Hyprland, niri, labwc, COSMIC, river, Qtile, Mir, phoc, Treeland, Jay, Mango, flakewm — and **not** by KWin 6.7 or Mutter 51. KWin's bug is CONFIRMED-open (497774); mutter's is an open request (1974). So `wtype` fails on both mainstream desktops and works on the wlroots family. | <https://wayland.app/protocols/virtual-keyboard-unstable-v1>; <https://bugs.kde.org/show_bug.cgi?id=497774>; <https://gitlab.gnome.org/GNOME/mutter/-/issues/1974> |
| 9 | "kdotool delivers keystrokes (so keys survive on Wayland)" | **False — our plan is wrong here** | kdotool's README: "Won't support … You can use `ydotool`, `dotool`, etc. for these: Keyboard commands, Mouse commands". Its help text lists only window query/action and desktop commands plus `kwinscript`. KWin scripting itself has no key-synthesis API, and computer-use-linux records "KDE Plasma (KWin): One `SeatInterface` and no per-window input request". Our gap-analysis rows that say `kdotool key` (snap chords, `press <key>`) need re-planning. | <https://github.com/jinliu/kdotool> ; <https://github.com/jinliu/kdotool/blob/master/src/help.rs> ; <https://github.com/agent-sh/computer-use-linux> |
| 10 | "kdotool works on Plasma, X11 and Wayland alike" | **True** (for windows) | It generates a KWin script per invocation and runs it through KWin's D-Bus scripting interface, so it is compositor-backend agnostic inside Plasma. | <https://github.com/jinliu/kdotool> |
| 11 | "KDE exposes full window control via scripting/DBus" | **True** | `Window` QML type exposes caption, `internalId` (uuid), pid, geometry, `minimized`, `minimizable`, `maximizeMode`, `keepAbove/Below`, `onAllDesktops`, `desktops`, `activities`, `opacity`, `tile`, plus `Workspace` window lists and `activateWindow`. Loading is via `org.kde.kwin.Scripting` (`loadScript` / `start`). A community integration notes KWin Wayland "exposes no readable active-window D-Bus API; the only reliable route is its scripting API". | <https://api.kde.org/qml-org-kde-kwin-window.html>; <https://invent.kde.org/plasma/kwin/-/blob/master/src/scripting/scripting.cpp>; <https://github.com/docloulou/Wayland-Wheeltani/blob/main/integrations/kde/wheeltani-kwin-active-window.sh> |
| 12 | "There is no generic Wayland window-management protocol" | **True** | The staged `ext-foreign-toplevel-list-v1` is "intentionally minimalistic" and only lists a toplevel's `title`, `app_id`, `identifier` — control must come from an extension protocol or compositor API. No stable, universal close/minimize/resize protocol exists. | <https://wayland.app/protocols/ext-foreign-toplevel-list-v1> |
| 13 | "wlroots foreign-toplevel is read-only-ish" | **Partly true — the read-only one is the `ext` protocol** | `wlr-foreign-toplevel-management-unstable-v1` does have `activate`, `close`, `set_maximized/unset`, `set_minimized/unset`, `set_rectangle` — but every one is a *request* ("there is no guarantee the toplevel will be actually activated"), it is unstable, and support is wlroots-family only: KWin closed the request **WONTFIX** (502647), Mutter does not implement it, and the `ext` successor is list-only. Snapping to corners/halves is not in either protocol. | <https://wayland.app/protocols/wlr-foreign-toplevel-management-unstable-v1>; <https://bugs.kde.org/show_bug.cgi?id=502647>; <https://github.com/pop-os/cosmic-comp/issues/3002> (ext list "alone is not enough") |
| 14 | "Compositor-specific protocols can be used instead" | **True, with a warning label** | KDE's `org_kde_plasma_window` does expose `close`, `set_state` (minimized/maximized/keep-above/…), `set_virtual_desktop`, stacking order — but the XML states: "The protocol described in this file is a desktop environment implementation detail. Regular clients must not use this protocol. Backward incompatible changes may be added". So on KDE the sanctioned path is KWin scripting, not that protocol. | <https://wayland.app/protocols/kde-plasma-window-management> |
| 15 | "Clipboard access needs the portal" | **False as stated; the portal is the wrong door** | Background clipboard access needs `ext-data-control-v1` (or the deprecated `wlr-data-control`): KWin 6.7 yes, Hyprland/Sway/niri/COSMIC/labwc/Mir/Qtile/phoc yes, Mutter **neither** (issue open since 2023). Two caveats found: KWin marks `ext_data_control_manager_v1` restricted — "allowed for all unsandboxed clients and blocked for all sandboxed clients" — so our systemd-user daemon is fine but a Flatpak-packaged helper would not be; and wl-clipboard only learned `ext-data-control` in 2.3.0 (2026-03-22), so distro builds before that cannot read the clipboard on Plasma at all. The Clipboard **portal** is not a general clipboard API: it "does not create its own sessions" and only extends Remote Desktop / Input Capture sessions. | <https://wayland.app/protocols/ext-data-control-v1>; <https://gitlab.gnome.org/GNOME/mutter/-/issues/3941>; <https://invent.kde.org/plasma/kwin/-/commit/ac646923159f04748e342a634639bc6eb2ebe72b>; <https://clipmer.app/wayland-clipboard-support>; <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Clipboard.html> |
| 16 | "Screen content needs the screencopy/screenshot portal" | **Partly true; on Plasma and wlroots it does not** | The Screenshot portal exists but is entitlement-gated, may prompt, and in v3 targets screen/window/area picked with the user. On Plasma there is a prompt-free D-Bus API, `org.kde.KWin.ScreenShot2` (`CaptureScreen`, `CaptureArea`, `CaptureActiveWindow`, `CaptureWindow`), and reading its implementation shows the caller PID is used only to hide the caller's own window — no allow-list. On wlroots compositors any client can use the screencopy protocol directly (that is how `grim` works). Only GNOME forces the portal/extension path. | <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Screenshot.html>; <https://invent.kde.org/plasma/kwin/-/raw/v6.8.0/src/plugins/screenshot/org.kde.KWin.ScreenShot2.xml>; <https://invent.kde.org/plasma/kwin/-/raw/v6.8.0/src/plugins/screenshot/screenshotdbusinterface2.cpp> |
| 17 | "AT-SPI does not work under Wayland" | **False** | AT-SPI2 is a set of D-Bus interfaces; toolkits talk to `dbus-daemon`, and readers (Orca, accerciser, pyatspi) talk back over the same bus. The display server is not in the path, so the tree survives Wayland. The real failures are toolkit-side and identical on X11: the a11y bus `org.a11y.Status.IsEnabled` gate, Chromium/Electron needing `--force-renderer-accessibility` (+ `ACCESSIBILITY_ENABLED=1` in a bare session), Firefox needing an env var, Qt needing `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` in some launch contexts. | <https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html>; <https://xa11y.dev/explanation/accessibility-quirks/>; <https://wiki.archlinux.org/title/Accessibility>; <https://www.chromium.org/developers/design-documents/accessibility> |
| 18 | "AT-SPI element rects can be used as click targets directly on Wayland" | **True only with work** | Rects come from the toolkit in its own coordinate convention; scaling and decoration offsets differ, and there is no spec-level way to tie an AT-SPI accessible to a compositor window id (splondike's matrix rates that correlation unknown on all three families). A real implementation maps AT-SPI frames against a compositor window/output snapshot and verifies scale, per computer-use-linux's documented KDE-Wayland path. | <https://github.com/splondike/wayland-accessibility-notes/blob/main/talon-requirements.md> (items 26-27); <https://github.com/agent-sh/computer-use-linux> ("On KDE Wayland, element clicks … map the target separately to physical capture pixels (uinput) and logical desktop coordinates (portal)") |
| 19 | "Global hotkey grabbing needs a portal with a dialog" | **True** | The Global Shortcuts portal allows one binding per app and expects the user to be able to change it; there is open work to make it dynamic for assistive tech. This is exactly why our evdev/uinput push-to-talk design is the right one. | splondike item 21 + <https://github.com/flatpak/xdg-desktop-portal/issues/1046>; <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.InputCapture.html> |
| 20 | "An always-on-top transparent overlay needs layer-shell, which is not everywhere" | **True** | `zwlr_layer_shell_v1` is implemented by KWin 6.7 (v5), Hyprland, niri, COSMIC, labwc, Sway, river, Wayfire, Mir, phoc, Treeland, Jay — and **not** by Mutter or Weston. That is why an overlay on GNOME needs a Shell extension (computer-use-linux renders its indicator as native Shell actors) and why Talon's canvas still piggy-backs on XWayland positioning. | <https://wayland.app/protocols/wlr-layer-shell-unstable-v1>; <https://github.com/agent-sh/computer-use-linux>; splondike item 23 |
| 21 | "We can defer all of this and stay on X11" | **False, and the window is short** | Plasma 6.7 is the last release with an X11 session; Plasma 6.8 removes it upstream ("Support for starting a Plasma X11 session" retired); the Fedora 44 update obsoleted `kwin-x11` and `plasma-workspace-x11`, which surprised users, and Fedora's KDE SIG has not supported Plasma X11 since Fedora 40. Our host is Fedora 43 + Plasma on an X11 session. | <https://blogs.kde.org/2025/11/26/going-all-in-on-a-wayland-future>; <https://www.gentoo.org/support/news-items/2026-10-15-plasma68-retires-x11.html>; <https://lwn.net/Articles/1105130>; <https://discussion.fedoraproject.org/t/why-the-obsoletes-kwin-x11-and-plasma-workspace-x11-in-6-8/206847> |

Two things that are *not* broken and are usually assumed broken: kernel-level input (rows 2-5) and AT-SPI
(row 17). Those are our two strongest assets — the entire activation lane and the entire element-targeting
plan survive Wayland untouched.

---

## Per-component preservation, for linux-voice-access's actual stack

Legend: **as-is** = unchanged | **perms** = same code, needs the udev/group grant | **swap** = same design,
different tool behind the seam | **portal** = needs a portal (prompt/pairing, or not applicable to a daemon)
**compositor-specific** = works only on some desktops | **dead** = no path | `[HOST VERIFY]` = must be tested
before it is believed.

| Component (from baseline) | Plasma X11 (today) | Plasma Wayland | wlroots Wayland (Hyprland / Sway / niri / labwc) | GNOME / Mutter Wayland |
|---|---|---|---|---|
| PTT: RIGHTALT evdev read + uinput swallow | as-is | **as-is** `[HOST VERIFY]` (needs `input` group on `/dev/input/event*` and `/dev/uinput`; compositor-agnostic by construction) | as-is + perms | as-is + perms |
| Command keys, current impl: `xdotool key` (XTEST) | as-is | **dead** | dead | dead |
| Command keys, needed impl: uinput (`ydotool`/`dotool`/own python-uinput) | as-is (works on X11 too) | **perms** — works, hits KWin shortcuts as if typed | perms | perms |
| KDE actions ("show overview"): kdotool / `kglobalaccel` D-Bus | as-is | **compositor-specific but works** — KWin scripting is the sanctioned route on Plasma Wayland; `kglobalaccel` D-Bus needs no injection at all | dead (no KWin) → must re-express as compositor keybindings or injected chords | dead → GNOME keybindings via gsettings or injected chord |
| kdotool as key injector (as claimed in the gap-analysis rows) | **does not exist** (never did) | does not exist | does not exist | does not exist |
| Dictation text: clipboard write (xclip) | as-is | **swap** → `wl-copy` ≥ 2.3.0 (KWin `ext-data-control`, restricted to unsandboxed clients — our systemd user service qualifies) | swap → any data-control tool (both protocols on Hyprland/Sway/niri/COSMIC/labwc) | **hard** → no data-control at all: needs a Shell extension, or own-focus tricks, or chord typing |
| Dictation text: paste chord (Ctrl+V / Ctrl+Shift+V) | as-is (`xdotool`) | **perms** via uinput | perms | perms |
| Alternative text lane: become the active input method (`zwp_input_method`) | n/a | compositor-specific: KWin implements **input-method-v1** only | compositor-specific: wlroots compositors implement **input-method-v2** only | registry shows neither v1 nor v2 for Mutter (GNOME's IME path is its own ibus integration) `[INFERENCE]` |
| Planned AT-SPI element read (HS-79: menu bars, names, roles, rects) | as-is | **as-is** (D-Bus, display-server-independent) + app-side flags; `org.a11y.Status.IsEnabled` must be on and our probe must report per-toolkit emptiness | as-is | as-is |
| Planned voice-click via AT-SPI **actions** (`Click`, `Toggle`, `Jump`) | as-is | **as-is** — no pointer, no coords, so no scale/decoration problem. Best Wayland-safe targeting we can build | as-is | as-is |
| Planned voice-click via **coords** (letter hints → click at rect) | as-is | **perms + compositor-specific math**: uinput absolute pointer, and AT-SPI-rect → output/scale/decoration mapping must be verified per monitor | perms (same, generally simpler geometry) | perms, but overlay is the blocker (next row) |
| Planned letter-hint **overlay** (full-screen transparent surface) | as-is (X11 override-redirect) | **compositor-specific**: KWin 6.7 supports `wlr-layer-shell` v5 → works | works (`wlr-layer-shell` everywhere in the family) | **dead** as a standalone client: Mutter has no layer-shell → needs a Shell extension (computer-use-linux does exactly this) or XWayland |
| Window ops (planned: close/minimize/switch/snap/move) | as-is (EWMH/xdotool) | **compositor-specific**: kdotool / KWin scripting gives list+focus+minimize+close+move+resize+desktop; snapping = fire Plasma's own tile shortcuts (Meta+arrows) via uinput, or use KWin's `tile` object | partial: `wlr-foreign-toplevel` activate/close/min/max on Sway/Hyprland/niri/labwc, plus each compositor's own IPC for snapping; no universal snap grammar | **extension-only**: GNOME exposes nothing to plain clients (window-calls / ExtensionHub pattern) |
| Screen content for a grid/OCR lane (planned) | as-is | **compositor-specific, no prompt**: `org.kde.KWin.ScreenShot2` | direct screencopy (`grim`) | portal prompt, or extension |
| Tray / status icon + kill switch | as-is (SNI on panel) | works (SNI via StatusNotifier; KDE native) | works with a layer-shell-capable tray (waybar); Sway's own tray has no popup menus | works only with the appindicator extension |
| Overlay/lock-screen coverage (SDDM, screensaver) | partial (X11 grant) | **perms only, at the raw level**: uinput works on the login/lock screen because it is below the session — that is a capability, not a UI integration | same | same |

Reading the table as a whole: the **activation lane, the ASR lane, the AT-SPI lane and (on Plasma) the window
lane all survive**. What dies is *synthetic keystrokes*, which every one of our 11 commands currently rides,
and it is replaced by a permission decision rather than by a code rewrite.

---

## Verdict

### Preserve the current command implementation? Per desktop.

**Plasma on X11 (today):** preserve it unchanged, and stop treating it as a stable base rather than as work
in progress. xdotool + xclip + kdotool + KWin scripting is exactly the right implementation for X11, and the
kdotool half of it already speaks a Wayland-capable API (KWin scripting), which is why the migration is a
key-delivery problem and not a rewrite. The pressure is external: Plasma 6.7 is the last X11 session and the
Fedora 44 update already obsoleted the X11 session packages, so the owner will be pushed onto Wayland by an
ordinary `dnf update`, not by a decision.

**Plasma on Wayland:** yes — preserve the design and re-point one seam. Keys go to uinput instead of xdotool
(the same `keys` executor, `ydotool key`/`dotool`/our own uinput writer), clipboard goes to `wl-copy` ≥ 2.3.0
via KWin's `ext-data-control` (unsandboxed clients are allowed, and our daemon is unsandboxed), KDE actions
stay on kdotool/`kglobalaccel`, window ops stay on kdotool, screen content goes to `ScreenShot2`, overlays go
to layer-shell (KWin implements it). Nothing on Plasma needs a portal and nothing needs a user prompt. The
cost is a one-time udev/group grant plus coordinate-mapping care for the hint overlay, and the honest caveat
that we are the only thing standing between "no app can type into another app" and "our app types anywhere".

**Generic Wayland — wlroots (Hyprland/Sway/niri/labwc/COSMIC):** preserve the architecture, accept a
compositor-specific window lane, and the desktop gets *easier* in some ways. Keys and text go to uinput
everywhere, `wtype` additionally works here (it does not on Plasma), clipboard is best-supported here (both
data-control protocols), and overlays just work. Window ops are a per-compositor problem with three tiers:
`wlr-foreign-toplevel-management` for list/activate/close/minimize/maximize (unstable, and every request can
be refused), each compositor's own IPC for tiling (`hyprctl`, niri socket, swaymsg), and nothing at all for a
portable "snap to top-left corner" grammar. If the owner ever moves off KDE, this is the second-best target.

**GNOME / Mutter Wayland:** do not promise voice *control* here; promise voice *dictation* only. wtype is out
(virtual-keyboard not implemented), background clipboard is out (no data-control protocol at all), and
layer-shell is out, so the two things that make a hint overlay and a grid possible both require a Shell
extension, which is a different project with a different maintenance risk per GNOME release. What survives
unchanged is evdev/uinput (keys, clicks, PTT) and AT-SPI, so element-level voice clicking via AT-SPI actions
still works on GNOME — that is the ceiling. Talon, the most serious tool in this space, reached the same
conclusion from the other side: its own docs say "Wayland compositors lack the APIs necessary for Talon and
Wayland support is not planned", and the community guide for it says to switch back to an X11 session.

### Windows-Voice-Access parity: KDE vs generic.

**On KDE Plasma Wayland: parity is achievable, and the gap is engineering, not permission.** Every VA pillar
has a working substrate: activation (evdev/uinput, already built), keystroke commands (uinput), text insertion
(uinput + clipboard, or the input-method path as a later refinement), element targeting and named-element
clicking (AT-SPI, display-server-independent, with `Click`/`Toggle`/`Jump` actions doing the click for us),
window grammar (KWin scripting: enumerate, focus, minimize, close, move, resize, virtual desktop, activities),
screen content for the "show numbers" grid (`ScreenShot2`, no prompt), and an always-on-top numbered overlay
(layer-shell, v5 on KWin 6.7). The pieces that will stay weaker than VA are its accessibility-quality-dependent
ones, not the Wayland ones: Chromium/Electron trees need flags, and app-level polish (taskbar numbering,
lock-screen dictation) depends on Plasma's own surfaces, not on the protocol.

**On non-KDE Wayland: the ceiling is "dictation + element clicking + a limited window grammar", and it is set
by four missing protocols.** No universal window control (`ext-foreign-toplevel-list-v1` is list-only by
design; the controlling variant is wlroots-unstable and WONTFIX on KWin), no universal key/pointer injection
(virtual-keyboard is wlroots-only, portals are not finished), no universal overlay surface (no layer-shell on
Mutter), no universal screenshot path without a prompt. On wlroots compositors the practical ceiling is high
(all four exist in some form); on GNOME it is low without an extension.

**Named hard blockers, plainly:**

1. **No portable, unprivileged key injection.** uinput is the only route that works everywhere, and it needs
   a device-group grant. Portals (Remote Desktop `ConnectToEIS` via libei, with session pairing and consent,
   persistence only since portal 1.21.0) are the sanctioned future, but the model is a remote-desktop session,
   not a local daemon acting on the user's own seat, and support is still arriving per compositor.
2. **No generic window management.** Anything beyond "list windows + titles" is compositor-specific forever,
   or requires a Shell extension (GNOME) / KWin script (KDE) / IPC socket (Hyprland, niri, Sway).
3. **Overlay on GNOME requires living inside Mutter** (a Shell extension), which puts a voice overlay on the
   GNOME-version treadmill.
4. **Background clipboard is compositor policy, not a standard.** Mutter has no data-control protocol; KWin's
   implementation is explicitly on KWin's *restricted interface* list, allowed for unsandboxed clients and
   blocked for sandboxed ones — so a Flatpak/podman-spawned helper loses it.
5. **`input` group membership is a machine-wide keyboard grant.** It buys PTT, key injection and pointer
   injection at once, for every process running as that user, and it also hands them a global keylogger
   (evdev read). There is no finer upstream permission boundary today.
6. **AT-SPI has no window identity and no reliable geometry.** Element targeting works; "which compositor
   window owns this accessible" and "which output+scale is this rect on" are ours to solve, per desktop.

### How existing Linux voice tools cope today (evidence for the above)

- **Talon**: X11-only by policy. Official docs state Wayland compositors lack the required APIs and support is
  not planned. Community workarounds are (a) switch session to X11, (b) run target apps and Talon together
  under XWayland, (c) a separate uinput bridge that lets Talon's pointer events reach Mutter.
  Sources in §Method.
- **splondike's Talon-requirements matrix** is the closest thing to a Wayland voice-control feasibility study:
  it grades 27 capabilities under GNOME/KDE/wlroots and rates *all* window-state items as only
  "seems possible (non-optimal)", while pointer movement, button press, key emulation, clipboard and capture
  are rated possible on all three families — which matches our per-component table.
- **Handy** (maintained open-source dictation app) documents exactly the per-desktop split we derived:
  on Wayland its own global shortcut cannot be global, so users bind `handy --toggle-transcription` in the
  desktop's shortcut settings, and pasting needs `ydotool` + `wl-clipboard` on GNOME/KDE but `wtype` +
  `wl-clipboard` on Sway/Hyprland, with an explicit warning about the `input` group and a "Paste Method:
  None" fallback. That is the same conclusion: push-to-talk moves to the desktop, keys move to uinput,
  clipboard moves to data-control.
- **AutoKey for Wayland** rebuilt the same three seams and names them: evdev+uinput for keyboard/mouse,
  compositor integration (a GNOME Shell extension; generated KWin scripts for KDE) for window control, and
  wl-clipboard for the clipboard.
- **computer-use-linux** is the most complete existing implementation of "Windows-VA-like control on Linux":
  AT-SPI trees plus a per-compositor window registry ("GNOME Shell extension, GNOME Shell Introspect, COSMIC
  Wayland helper, KWin DBus scripting, `hyprctl`, the niri IPC socket, `umbriel`, i3 IPC, `labwc.sock`,
  wlr-foreign-toplevel-management, generic X11/EWMH in order"), input via "/`/dev/uinput` or
  `org.freedesktop.portal.RemoteDesktop`", and an indicator overlay that uses "native Shell actors" on GNOME
  and layer-shell elsewhere. Its capability table also documents a Wayland trick we should note but not
  bank on: per-seat background input exists on Sway (`ext-transient-seat-v1`) and Hyprland (`sendkeystate`)
  but explicitly **not** on KWin ("One `SeatInterface` and no per-window input request").

---

## Migration recommendations (cheap first)

1. **Add a `--doctor` report to the daemon and run it on every start (hours).** One JSON block recording
   `XDG_SESSION_TYPE`, `WAYLAND_DISPLAY`, whether `/dev/uinput` is openable, whether `org.a11y.Bus` reports
   `IsEnabled`, which data-control protocol the compositor advertises (`wayland-info | grep -i data_control`),
   whether layer-shell is advertised, and which of `xdotool`/`ydotool`/`wl-copy`/`kdotool` exist. Every
   statement in this document becomes a host fact at that point instead of a document claim. This is also the
   acceptance test for "we are ready for Wayland".
2. **Fix the wrong assumption in our own docs before it costs anything (minutes).** `docs/voice-control-plan.md`
   and the gap-analysis rows that use `kdotool key` describe a capability that does not exist: kdotool has no
   keyboard commands. Mark those rows as uinput work.
3. **Move the `keys` executor behind one seam with two backends (half a day).** Same argv contract,
   `backend: xdotool | uinput`. Keep xdotool on X11; on Wayland use `dotool` or `ydotool key <keycode…>` — or
   write the 40 lines of `python-evdev`/`uinput` we already effectively have for PTT, which avoids a second
   daemon and keeps one process holding the grant. Verify all 11 phrases fire on Wayland: page up/down,
   play/pause (media keycodes need `KEY_PLAYPAUSE`-style uinput capability bits, which XTEST gave us for free),
   overview, console, back/forward, escape, home, end.
4. **Do the permission change deliberately, in writing, once (15 minutes, and it is also a security review).**
   Our PTT already needs `/dev/input/event*` read; injection needs `/dev/uinput`. Write the rule in one file,
   record the trade-off (any process as this user can now read every keystroke and type anywhere — Handy's docs
   say it plainly) in `docs/host-hardening.md`, and keep the daemon as the *only* consumer: prefer in-process
   uinput over installing `ydotool` system-wide, because a group grant given to a CLI tool is given to every
   shell on the machine.
   - Corollary for the PTT design: our uinput virtual keyboard is a device the daemon also reads. Filter our own
     device out of the PTT listener (match by `name`/devnode) or a typed command can re-trigger the listener;
     and if the swallow relies on `EVIOCGRAB`, remember it is exclusive — another evdev reader (a screen
     recorder, keyd, Waydroid) will fight us for the keyboard.
5. **Keep the KDE lane on KWin-native APIs, not injection (already true; extend it).** "show overview" via
   `kglobalaccel` D-Bus needs no keystrokes at all, so it is Wayland-proof by construction. Prefer
   D-Bus-service actions over injected chords wherever a service exists — that lane is the cheapest
   Wayland insurance we have.
6. **Clipboard lane: `wl-copy`/`wl-paste` via data-control, version-pinned (a few hours).** On Plasma check
   `wl-copy --version` ≥ 2.3.0: the community matrix records that KWin implements only `ext-data-control` and
   that wl-clipboard learned that protocol in 2.3.0 (2026-03-22), so older distro builds find no clipboard
   protocol in common with KWin. Verify the version gate on the host (`wayland-info`) rather than trusting the
   matrix. Keep the HS-153 paste gate. Do not plan on the Clipboard portal: it only exists as an add-on to a
   Remote Desktop / Input Capture session.
7. **HS-79 (AT-SPI probe): keep it, and make the probe report the failure modes.** Same code works on Wayland.
   The probe should return, per app: whether the tree is non-empty, whether the a11y bus gate is on, whether
   it is a Chromium/Electron app whose tree is empty without `--force-renderer-accessibility`, and whether
   `Component.getExtents` returns plausible rects — so that the HS-154 hint lane is designed on facts.
8. **Sequence the Wayland feature work by what the desktop already gives us (each is independently useful).**
   First the hint overlay on **Plasma X11** (works today, layer-shell-free), then AT-SPI rect → click mapping
   with the uinput pointer, then window grammar via kdotool, then the numbered grid via `ScreenShot2`. Only the
   uinput parts need Wayland to be tested; everything else can be built and used while we are still on X11.
9. **Test on a real Plasma Wayland session now, on purpose (one evening), and keep X11 as a fallback for one
   more release cycle.** Fedora 43 still offers the X11 session; Fedora 44 removed it. Do the drill on a spare
   user account: log in, run `--doctor`, run the 11 phrases, run dictation into Konsole/qutebrowser, run the
   PTT swallow, and record the output in `linux_voice_access/bench/results/`. This is the only item that can turn an
   unexpected Fedora upgrade into an outage.
10. **Watch libei / RemoteDesktop, do not build on it yet (no action).** It is the sanctioned end-state for
    injection without a device-group grant (portal 1.17 introduced it, 1.21.0 added session persistence,
    Xwayland 23.2+ already forwards XTEST through it, Hyprland's portal support landed in 2026). Revisit when
    a "type into my own session without pairing" flow exists; until then it is a remote-desktop consent model.
11. **If the owner ever moves to wlroots, budget one new abstraction (not now).** `list_windows` /
    `activate` / `close` / `minimize` / `snap` needs a KWin backend, a `wlr-foreign-toplevel` backend, and
    per-compositor tiling via `hyprctl`/niri-socket/swaymsg, with the snap grammar defined as "fire the
    compositor's own tiling shortcut" rather than a computed geometry.

---

## Host verification checklist `[HOST VERIFY]`

Read-only, run on the host as the desktop user, then paste into `linux_voice_access/bench/results/hostfacts.md`:

```
echo "$XDG_SESSION_TYPE / $WAYLAND_DISPLAY"; rpm -q plasma-desktop kwin kwin-x11 2>/dev/null
ls -l /dev/uinput /dev/input/event* ; getent group input ; id -nG | tr ' ' '\n' | grep -E '^(input|uinput)$'
wayland-info 2>/dev/null | grep -Ei 'virtual_keyboard|data_control|layer_shell|foreign_toplevel|input_method' || weston-info 2>/dev/null
busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled
wl-copy --version ; ydotool --version 2>/dev/null ; kdotool --version 2>/dev/null
```

Expected-by-this-document answers, so a mismatch is visible: `input` group exists but the daemon user is not
in it and `/dev/uinput` is `0600` (fix in recommendation 4); no `virtual_keyboard` global on Plasma;
`ext_data_control` present, `zwlr_layer_shell_v1` present, no `zwlr_foreign_toplevel_manager_v1` on Plasma.
