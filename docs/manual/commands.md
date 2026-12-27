# Command Reference

This page lists every command phrase Linux Voice Access listens for.

Some rows accept a count: say a number after the phrase — `up ten`, `page down five
times`, `up 10` — and the command runs that many times instead of once. The number goes
up to 50; a bigger one fires nothing and is refused out loud. Only the rows marked
“Accepts a count” below take one.

## Volume and media

These phrases act like the media keys on a keyboard. They start and pause music or
video, mute the sound, and change the volume.

| Say | What happens |
|---|---|
| `play`, `pause` | Presses the play/pause media key. |
| `mute` | Presses the mute media key. |
| `volume up` | Presses the volume up media key. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `volume down` | Presses the volume down media key. Accepts a count: add a number (or a number plus `times`), up to 50. |

## Keys and shortcuts

These phrases press a single key or a key combination, exactly as if you pressed it
yourself.

| Say | What happens |
|---|---|
| `page down` | Presses Page Down. In `konsole` it presses Shift+Page Down. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `page up` | Presses Page Up. In `konsole` it presses Shift+Page Up. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `enter`, `hit enter`, `press enter` | Presses Enter. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `left`, `go left` | Presses the Left arrow. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `right`, `go right` | Presses the Right arrow. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `up`, `go up` | Presses the Up arrow. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `down`, `go down` | Presses the Down arrow. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `back`, `go back` | Presses Alt+Left. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `forward`, `go forward` | Presses Alt+Right. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `escape` | Presses Escape. |
| `home` | Presses Home. |
| `end` | Presses End. |
| `reload`, `refresh` | Presses Ctrl+R. In `konsole` and `dolphin` it presses F5. |
| `space`, `space bar`, `pause this`, `play this` | Presses the Space bar. |
| `switch window`, `cycle` | Presses Alt+Tab. |
| `save` | Presses Ctrl+S. |
| `find` | Presses Ctrl+F. |
| `new tab` | Presses Ctrl+T. |
| `next tab` | Presses Ctrl+Shift+Tab. |
| `previous tab`, `cycle tab` | Presses Ctrl+Tab. |
| `tab right` | Presses Ctrl+Page Down. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `tab left` | Presses Ctrl+Page Up. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `close tab`, `close the tab` | Presses Ctrl+W. In `konsole` it presses Ctrl+Shift+W. Asks first: a yes/no panel appears, and it only acts when you say yes. |
| `word left` | Presses Ctrl+Left. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `word right` | Presses Ctrl+Right. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `delete` | Presses BackSpace. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `delete forward` | Presses Delete. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `delete word` | Presses Ctrl+BackSpace. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `delete forward word` | Presses Ctrl+Delete. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `select line` | Presses Home Shift+End. |
| `select next word`, `select word` | Presses Ctrl+Shift+Right. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `select previous word` | Presses Ctrl+Shift+Left. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `select all` | Presses Ctrl+A. |
| `copy that` | Presses Ctrl+C. |
| `cut that` | Presses Ctrl+X. |
| `paste that` | Presses Ctrl+V. In `konsole` it presses Ctrl+Shift+V. |
| `undo` | Presses Ctrl+Z. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `redo` | Presses Ctrl+Shift+Z. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `new line` | Presses Enter. Accepts a count: add a number (or a number plus `times`), up to 50. |
| `new paragraph` | Presses Enter twice. |

## Punctuation and symbols

Say one of these phrases on its own while dictating and that mark is typed at the
cursor. The whole sentence has to be the phrase, so the word period inside a longer
sentence stays the word. `new line` and `new paragraph` press Enter — listed above with
the keys they press.

| Say | What happens |
|---|---|
| `period`, `full stop`, `dot` | Types a period (`.`). |
| `comma` | Types a comma (`,`). |
| `question mark` | Types a question mark (`?`). |
| `exclamation mark`, `exclamation point` | Types an exclamation mark (`!`). |
| `colon` | Types a colon (`:`). |
| `semicolon` | Types a semicolon (`;`). |
| `ellipsis` | Types an ellipsis (`…`). |
| `hyphen` | Types a hyphen (`-`). |
| `dash`, `em dash` | Types a dash (`—`). |
| `open quote` | Types an opening double quotation mark (`“`). |
| `close quote` | Types a closing double quotation mark (`”`). |
| `open single quote` | Types an opening single quotation mark (`‘`). |
| `close single quote` | Types a closing single quotation mark (`’`). |
| `open parenthesis` | Types an opening parenthesis (`(`). |
| `close parenthesis` | Types a closing parenthesis (`)`). |
| `open bracket` | Types an opening square bracket (`[`). |
| `close bracket` | Types a closing square bracket (`]`). |
| `open brace` | Types an opening curly brace (`{`). |
| `close brace` | Types a closing curly brace (`}`). |
| `at sign` | Types an at sign (`@`). |
| `slash`, `forward slash` | Types a slash (`/`). |
| `backslash` | Types a backslash (`\`). |
| `underscore` | Types an underscore (`_`). |
| `asterisk` | Types an asterisk (`*`). |
| `percent sign` | Types a percent sign (`%`). |
| `pound sign`, `hashtag` | Types a pound sign (`#`). |
| `ampersand` | Types an ampersand (`&`). |
| `dollar sign` | Types a dollar sign (`$`). |
| `plus sign` | Types a plus sign (`+`). |
| `bullet` | Types a bullet (`•`). |

## Windows and desktops

These commands run the keyboard shortcuts that KDE already has built in, so the result
matches pressing the shortcut by hand. They cover moving, sizing and closing windows,
switching between windows and desktops, and opening the overview.

| Say | What happens |
|---|---|
| `show overview`, `overview` | Runs KDE's own shortcut "Overview". |
| `desktop one` | Runs KDE's own shortcut "Switch to Desktop 1". |
| `desktop two` | Runs KDE's own shortcut "Switch to Desktop 2". |
| `desktop three` | Runs KDE's own shortcut "Switch to Desktop 3". |
| `desktop four` | Runs KDE's own shortcut "Switch to Desktop 4". |
| `desktop five` | Runs KDE's own shortcut "Switch to Desktop 5". |
| `desktop six` | Runs KDE's own shortcut "Switch to Desktop 6". |
| `desktop seven` | Runs KDE's own shortcut "Switch to Desktop 7". |
| `desktop eight` | Runs KDE's own shortcut "Switch to Desktop 8". |
| `desktop nine` | Runs KDE's own shortcut "Switch to Desktop 9". |
| `desktop ten` | Runs KDE's own shortcut "Switch to Desktop 10". |
| `next desktop`, `desktop next` | Runs KDE's own shortcut "Switch to Next Desktop". Accepts a count: add a number (or a number plus `times`), up to 50. |
| `previous desktop`, `desktop previous`, `desktop back` | Runs KDE's own shortcut "Switch to Previous Desktop". Accepts a count: add a number (or a number plus `times`), up to 50. |
| `window to next screen` | Runs KDE's own shortcut "Window to Next Screen". Accepts a count: add a number (or a number plus `times`), up to 50. |
| `window to previous screen` | Runs KDE's own shortcut "Window to Previous Screen". Accepts a count: add a number (or a number plus `times`), up to 50. |
| `snap left` | Runs KDE's own shortcut "Window Quick Tile Left". |
| `snap right` | Runs KDE's own shortcut "Window Quick Tile Right". |
| `snap top`, `snap up` | Runs KDE's own shortcut "Window Quick Tile Top". |
| `snap bottom`, `snap down` | Runs KDE's own shortcut "Window Quick Tile Bottom". |
| `snap top left` | Runs KDE's own shortcut "Window Quick Tile Top Left". |
| `snap top right` | Runs KDE's own shortcut "Window Quick Tile Top Right". |
| `snap bottom left` | Runs KDE's own shortcut "Window Quick Tile Bottom Left". |
| `snap bottom right` | Runs KDE's own shortcut "Window Quick Tile Bottom Right". |
| `maximize` | Runs KDE's own shortcut "Window Maximize". |
| `restore` | Runs KDE's own shortcut "Window Restore". |
| `minimize`, `minimize this` | Runs KDE's own shortcut "Window Minimize". |
| `close window`, `close the window`, `close this window` | Runs KDE's own shortcut "Window Close". Asks first: a yes/no panel appears, and it only acts when you say yes. |
| `quit`, `quit app`, `exit app` | Runs KDE's own shortcut "Window Close". Asks first: a yes/no panel appears, and it only acts when you say yes. |
| `lock` | Runs KDE's own shortcut "Lock Session". |

## Moving a window to another desktop

These phrases send the window you are using to another desktop. Your own view stays on
the desktop you were looking at.

| Say | What happens |
|---|---|
| `move window to desktop one` | Moves the current window to desktop 1; your view does not change. |
| `move window to desktop two` | Moves the current window to desktop 2; your view does not change. |
| `move window to desktop three` | Moves the current window to desktop 3; your view does not change. |
| `move window to desktop four` | Moves the current window to desktop 4; your view does not change. |
| `move window to desktop five` | Moves the current window to desktop 5; your view does not change. |
| `move window to desktop six` | Moves the current window to desktop 6; your view does not change. |
| `move window to desktop seven` | Moves the current window to desktop 7; your view does not change. |
| `move window to desktop eight` | Moves the current window to desktop 8; your view does not change. |
| `move window to desktop nine` | Moves the current window to desktop 9; your view does not change. |
| `move window to desktop ten` | Moves the current window to desktop 10; your view does not change. |

## Window size and screen positions

These phrases grow, shrink or move the window you are using so that it fills a named
part of the screen.

| Say | What happens |
|---|---|
| `snap left third` | Fills the left third of the screen, touching the screen edge. |
| `snap left two thirds` | Fills the left two thirds of the screen, touching the screen edge. |
| `snap right third` | Fills the right third of the screen, touching the screen edge. |
| `snap right two thirds` | Fills the right two thirds of the screen, touching the screen edge. |
| `snap top third` | Fills the top third of the screen, touching the screen edge. |
| `snap top two thirds` | Fills the top two thirds of the screen, touching the screen edge. |
| `snap bottom third` | Fills the bottom third of the screen, touching the screen edge. |
| `snap bottom two thirds` | Fills the bottom two thirds of the screen, touching the screen edge. |
| `center` | Moves the window to the middle of the screen, keeping its size. |

## Opening installed programs by name

This phrase looks the program up by name at the moment you say it, among the programs
the desktop already knows — the ones the application menu lists. Say all of the
program's name, or enough of it that only one program can mean it.

| Say | What happens |
|---|---|
| `open` | Say `open`, then the name of a program you have installed, and it starts. The name works with the words you see in the application menu; if it could mean several programs, the program tells you which ones instead of guessing. A `[apps].aliases` word from the config or a map row naming one program outright resolves before this name lookup. |

## Bringing a window to you by name

This phrase brings an already-open window to the front of the desktop you are using. Say
the whole window title, or enough of it that only one open window can mean it; a program
name usually works too. Windows on other desktops are left where they are.

| Say | What happens |
|---|---|
| `switch to` | Say `switch to`, then the name of an open window, and that window comes to the front where you are looking. Only windows on the desktop you are on answer; if the name could mean several of them, a numbered list appears: say the number, or `cancel` to back out; an unanswered list goes away by itself after about fifteen seconds. A listed phrase like `switch window` stays its own command and always wins, so those phrases are the aliases. |

## Clicking things by name

These commands work with the buttons, menu items and fields inside the window you are
using. You name the thing you want, and the program does the clicking or the focusing
for you. `right click` and `middle click` open the thing's menu or a new tab, the way
the real mouse buttons do.

| Say | What happens |
|---|---|
| `click`, `left click` | Say `click` (or `left click`), then the name of a button, menu item or field in the window you are using, and that thing gets clicked. |
| `right click` | Say `right click`, then the name of a thing in the window you are using, and the pointer moves to its middle, presses the right mouse button — the thing's own menu opens where it is, just like a real right click — and the pointer goes back. It opens menus for things a named click cannot reach. |
| `middle click` | Say `middle click`, then the name of a link or list entry, and the pointer moves to its middle, presses the middle mouse button — a browser opens the link in a new background tab, and a file manager opens a new tab the same way — and the pointer goes back. |
| `focus on` | Say `focus on`, then the name of a field or control, and your typing moves to it. |
| `show numbers` | Puts a number beside every clickable thing in the current window; say a number to click that thing. |
| `show names` | Labels every clickable thing with its name; say a name to click that thing. |
| `hide numbers`, `hide names` | Clears the numbers and names shown by the two commands above. |

## Pointing at the screen with numbered zones

The grid points at anything on the screen, including things the desktop cannot name — a
picture, a game tile, a button drawn by the program itself. Nine numbered zones cover
the area, each number you say zooms into one zone, and a click command said with a
number clicks that zone right where you are — the grid never clicks on its own.

| Say | What happens |
|---|---|
| `show grid` | Covers the screen area under the pointer with nine numbered zones. Say one to nine and that zone splits into nine more and the pointer moves to its middle; a number alone never clicks. To click, say `click` (or `right click`, `middle click`) with a zone number, and that zone's middle is clicked at the level you are at, then the pointer goes back to where it started. The grid stays up until `hide grid`, `cancel` or another command ends it. |
| `hide grid` | Clears the numbered zones and puts the pointer back where it was when the grid appeared; nothing is clicked. While the grid is up, `cancel` and `escape` do the same. |

## Listening modes

The program listens in one mode at a time. These phrases switch between the modes, and
each mode decides what happens to words that are not commands.

| Say | What happens |
|---|---|
| `command mode`, `switch to command mode` | A safety mode: anything that is not a listed command does nothing at all; nothing is typed or pasted. |
| `default mode`, `switch to default mode` | The mode the program starts in: listed commands run, everything else is typed as text. |
| `dictation mode`, `switch to dictation mode` | Everything you say is typed exactly as heard, even words from this list. To leave this mode, say `default mode`. |

## Waking the program up

While the program sleeps, the microphone runs but answers nothing except a wake phrase.
These phrases start the sleep and end it.

| Say | What happens |
|---|---|
| `voice access activate`, `activate voice access`, `turn on voice access`, `voice access turn on` | Starts listening again after the program has gone to sleep: the microphone has been running quietly the whole time, and this phrase is the only thing it answers while asleep. |
| `voice access deactivate`, `deactivate voice access`, `turn off voice access`, `voice access turn off` | Puts the program back to sleep: the microphone keeps running, but nothing you say is typed, pasted or executed until a wake phrase comes. |
