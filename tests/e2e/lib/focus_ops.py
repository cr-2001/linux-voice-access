"""Host-side builders for the verified focus lane, shared by every e2e
test that moves focus or types chords on the guest.

A focus move here is not a blind activate: tests/e2e/lib/guest_focus.py
activates the window, polls until the window manager agrees, and — with
an app named — polls until that app owns the active accessibility seat
before anything is typed. A move that cannot be proven exits nonzero with
a name, so chords chained behind `&&` never fire at a wrong window. The
chords themselves carry one fixed time: a 0.2 s throttle between
successive injections, because client event loops coalesce fast
synthetic bursts.
"""

from __future__ import annotations

import shlex

from e2e.lib.guest import GUEST_PY, GUEST_REPO


def focus_cmd(
    ctx,
    title_rx: str,
    keys: tuple[str, ...] = (),
    click_at: tuple[int, int] | None = None,
    app_name: str = "",
) -> str:
    """The verified focus move (+ optional chords and click) as ONE
    command string for an inject_main run: hook. Keys: xdotool (XTEST) on
    x11, the daemon's own uinput VirtualKeyboard on Wayland ('F4' has no
    keysym there); clicks use xdotool vs guest_mouse.py. guest_focus
    verifies the AT-SPI seat (which app owns the ACTIVE frame), not just
    the WM's active-window claim: kdotool activation reports the move
    while the real keyboard focus stays behind, and then the chords
    type into the wrong app."""

    stack = getattr(ctx, "stack", "wayland")
    pat = title_rx.replace("(?i)", "")
    move = (
        f"{GUEST_PY} {GUEST_REPO}/tests/e2e/lib/guest_focus.py --stack {stack} "
        f"--title-pat {shlex.quote(pat)}"
        + (f" --app {shlex.quote(app_name)}" if app_name else "")
    )
    if stack == "x11":
        keys_part = "".join(
            f" && sleep 0.2 && xdotool key {shlex.quote(key)}" for key in keys
        )
        click_part = (
            f" && sleep 0.2 && xdotool mousemove {click_at[0]} {click_at[1]} click 1"
            if click_at is not None
            else ""
        )
    else:
        keyboard_program = (
            f"import sys; sys.path.insert(0, {GUEST_REPO!r} + '/src'); "
            "from linux_voice_access.uinput import VirtualKeyboard; VirtualKeyboard()"
        )
        keys_part = "".join(
            f" && sleep 0.2 && {GUEST_PY} -c "
            f"{shlex.quote(keyboard_program + '.send_paste_chord(' + repr(key) + ')')}"
            for key in keys
        )
        click_part = (
            f" && sleep 0.2 && {GUEST_PY} {GUEST_REPO}/tests/e2e/lib/guest_mouse.py "
            f"click {click_at[0]} {click_at[1]}"
            if click_at is not None
            else ""
        )
    # The chain runs wherever the caller puts it (direct ssh shell or an
    # inject_main hook), and sshd gives no session environment: export the
    # stack's prefix once so every link — guest_focus.py and the wmctrl/
    # xdotool inside it, the chords, the click — inherits DISPLAY/XAUTHORITY
    # (x11) or the runtime/dir/bus trio (wayland). The e2e guest contract
    # requires the desktop env on every such command.
    chain = move + keys_part + click_part
    env_pre = getattr(ctx.g, "env_pre", "")
    return f"export {env_pre} && {chain}" if env_pre else chain


def role_focus_cmd(app: str, role_rx: str, name: str = "") -> str:
    """One hook `run:` command that focuses the first accessibility node
    with a matching role (optionally name fragment) inside the app owning
    the ACTIVE frame: tests/e2e/lib/role_focus.py says why this replaces
    keyboard Tab navigation for cells that need a hyperlink focused.
    pyatspi needs the session bus, so this command runs only inside a
    shell that already carries env_pre — an inject_main hook, whose
    launch carries it, never a bare ssh shell."""
    cmd = (
        f"{GUEST_PY} {GUEST_REPO}/tests/e2e/lib/role_focus.py --app {shlex.quote(app)} "
        f"--role-regex {shlex.quote(role_rx)}"
    )
    if name:
        cmd += f" --name {shlex.quote(name)}"
    return cmd


def send_chord(ctx, chord: str) -> None:
    """One keyboard chord to the focused app, stack-native lane: x11 =
    xdotool (XTEST); wayland = the daemon's own uinput VirtualKeyboard."""
    if getattr(ctx, "stack", "wayland") == "x11":
        ctx.g.sh_try(f"{ctx.g.env_pre} xdotool key {chord}")
    else:
        keyboard_program = (
            f"import sys; sys.path.insert(0, {GUEST_REPO!r} + '/src'); "
            "from linux_voice_access.uinput import VirtualKeyboard; "
            f"VirtualKeyboard().send_paste_chord({chord!r})"
        )
        ctx.g.sh_try(f"{GUEST_PY} -c {shlex.quote(keyboard_program)}")
