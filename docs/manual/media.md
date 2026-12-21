# Media, Volume and Per-App Keys

Four phrases do the work of a keyboard's media keys. The full phrase list is in the
[command reference](commands.md).

## Play, pause, mute, volume

`play` and `pause` are one row: both press the play/pause media key, so saying
`play` again stops what is playing. `mute` presses the mute key. `volume up` and
`volume down` press the two volume keys.

The daemon only presses the key. Plasma's mixer does the rest, so how far one
phrase moves the volume is your KDE setting. Which player answers `play` is the
desktop's choice too: the media key reaches the player Plasma last played, not the
window you are looking at.

## Pausing the window in front

`space`, `space bar`, `pause this` and `play this` press the Space bar into the
focused window instead. Use these when the media key reaches the wrong player,
because the app in front runs its own Space binding.

## konsole and dolphin

Some keys mean something else in a terminal or a file manager, so three rows change
shape per app. The command map carries these overrides under `[command.in]`, keyed by
the app's lower-cased id:

| Say | In `konsole` | In `dolphin` | Everywhere else |
|---|---|---|---|
| `page up` | Shift+Page Up | Page Up | Page Up |
| `page down` | Shift+Page Down | Page Down | Page Down |
| `reload`, `refresh` | F5 | F5 | Ctrl+R |
| `close tab`, `close the tab` | Ctrl+Shift+W | Ctrl+W | Ctrl+W |

A terminal scrolls its history with Shift held, and the plain Page keys only move
through the shell's own input. Ctrl+R is the shell's reverse search, so `reload`
presses F5 in `konsole` and in `dolphin`. `konsole` ignores Ctrl+W, so `close tab`
presses Ctrl+Shift+W there. `close tab` asks first: a yes/no panel appears and only
your yes fires it.

## Adding your own override

To give one app a different chord, add its id under `[command.in]` in the row of the
command map `grammar/commands.toml`, then bless the new bytes as that file's header
describes. The id is the app's `WM_CLASS` class on `kwin_x11` and its app id on
`kwin_wayland`, always lower-cased, so `konsole` matches on both stacks.
