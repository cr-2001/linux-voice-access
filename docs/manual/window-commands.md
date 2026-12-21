# Window and Desktop Commands

These commands move, size and close windows, and they change which virtual desktop
you see. The complete phrase list is in the
[command reference](commands.md). This page explains what runs behind each phrase,
and what you see when a phrase cannot run.

## Two ways a window command runs

Half of these rows ask KWin to run one of its own workspace actions. The daemon
calls the action through `qdbus` on the KDE global-shortcut service, so the result
matches pressing the same keyboard shortcut by hand. `snap left` runs "Window Quick
Tile Left", `desktop three` runs "Switch to Desktop 3", `show overview` runs
"Overview".

The other half places the window itself. KDE has no action for a third of a screen
or for centering, so the daemon reads the window's size with
`kdotool getwindowgeometry`, reads the rectangle of the enabled screen with
`kscreen-doctor -o`, does the arithmetic, then writes the result back with
`kdotool windowmove` and `kdotool windowsize`. After the write it reads the window
again and checks the placement landed. `center` moves only; it never resizes.

## Which window the command uses

`center`, the `snap ... third` rows and `move window to desktop ...` act on the
window KWin reports active, read with `kdotool getactivewindow`. When nothing is
active, the command names that and touches nothing:

    no active window to place — kdotool getactivewindow answered nothing

The geometry rows place against one screen. With two screens enabled they refuse
rather than guess which one you meant, and the refusal names how many it found:

    the geometry verbs place against one screen — kscreen-doctor -o reported 2 enabled outputs

## Switching windows

Say `switch window` or `cycle`. The daemon presses Alt+Tab once, the key KDE's own
window switcher uses. Which window that lands on is KDE's decision, exactly as when
you tap Alt+Tab by hand. This row is a plain key press: it works on both stacks and
needs nothing from KWin.

## Tiling and sizing

`snap left`, `snap right`, `snap top` (also `snap up`), `snap bottom` (also `snap
down`) and the four corner rows fill half or a corner of the screen through KWin's
quick-tile actions.

`snap left third`, `snap left two thirds` and the same pair for right, top and
bottom come from the geometry lane. A band touches the screen edge it names and spans
the screen in the other direction, so `snap left third` gives a column one third of
the screen wide and as tall as the screen.

When KWin moves the window back, the second read shows it. The daemon names the band,
the rectangle it asked for and the rectangle it read back:

    kdotool could not hold 'left-third' at (0, 0, 640, 1080) — the window read (12, 30, 900, 700) after the retry ...

## Maximize, restore, minimize

`maximize` toggles. Say it again to unmaximize, on both stacks.

`restore` runs KWin's "Window Restore" action, which exists on `kwin_wayland` only.
On `kwin_x11` the daemon refuses by name instead of doing nothing:

    'Window Restore' is a kwin_wayland-only action ... on X11, 'maximize' toggles a maximized window back

`minimize` hides the window. Bring it back by clicking its task entry or saying
`switch window`.

## Virtual desktops

`desktop one` through `desktop ten`, `next desktop` (also `desktop next`) and
`previous desktop` (also `desktop previous`, `desktop back`) run KDE's own switching
actions. How many desktops exist is your KDE setting; the daemon only asks for the
switch.

`move window to desktop one` through `move window to desktop ten` send the active
window to that desktop and leave your view where it is. The number you say is the
number KWin shows, counting from one. To follow the window there, say `desktop four`
after the move.

## Moving a window between screens

`window to next screen` and `window to previous screen` run KWin's own actions. The
daemon first checks that a window has focus, so the phrase on an empty desktop names
the missing window instead of reporting success:

    no active window to move between screens — kdotool getactivewindow answered nothing

## Overview

`show overview` (also `overview`) runs KWin's Overview effect. Dictation works
differently on that screen, because the paste chord never reaches the overview's
search field, see [dictation](dictation.md).

## When a command cannot run

Nothing here fails quietly. The panel widget shows the command's phrase, and the
daemon writes one line naming the reason to its own output, always prefixed
`linux_voice_access.daemon:`:

    linux_voice_access.daemon: command 'restore' -> kde FAILED: RuntimeError: ...

The reasons you can meet, and what each one says:

| Reason in the log | What it means |
|---|---|
| `none of qdbus-qt6, qdbus6, qdbus found — dnf install qdbus-qt6` | No tool to reach the KDE shortcut service. |
| `kdotool not found — dnf install kdotool` | The move and placement rows are missing their tool. |
| `kscreen-doctor not found — dnf install libkscreen` | The placement rows cannot read the screen rectangle. |
| `no active window ...` | No window had focus when you spoke. |
| `'Window Restore' is a kwin_wayland-only action ...` | You said `restore` on `kwin_x11`; use `maximize`. |
| `kdotool could not hold '<band>' at ...` | KWin moved the window back after the placement. |

Every row on this page except `switch window` needs KWin. On another desktop those
rows answer with one of the reasons above and change nothing. Key pressing and the
clipboard routes are not KWin-bound, see [media](media.md) and
[dictation](dictation.md).
