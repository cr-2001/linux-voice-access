# Dictation

Words that match no command phrase become text at your cursor. The
[command reference](commands.md) lists the command phrases; this page covers what
happens to everything else, and how the text reaches the app.

## What counts as text

The whole segment has to equal a phrase for a command to fire. A sentence that
contains the word `save` stays text, because the words around it never match a row.
Speech of 2.0 seconds or longer is text by rule (`[segmentation].long_after_s` in
`linux-voice-access.toml`), so a long sentence cannot be read as a command.

## Three modes

The mode decides what happens to words that match no row. The overlay names the mode
you switch to, and the panel widget shows `def`, `cmd` or `dict`.

| Say | What happens to words that match no command |
|---|---|
| `default mode` | The daemon puts the text at the cursor. This is the mode every daemon start begins in. |
| `command mode` | Nothing at all. The daemon logs that the segment was not dictated, and types and pastes nothing. |
| `dictation mode` | The daemon puts the text at the cursor, and command phrases become text too: `switch window` types its own words instead of switching windows. Say `default mode` to leave. |

## The paste route

Normally the daemon delivers text through the clipboard, in this order:

1. It reads your clipboard and your middle-click selection, and keeps both.
2. It writes the dictated text to the clipboard.
3. It presses the paste chord once.
4. It waits `[exec].restore_ms` (750 ms as shipped) and puts your old clipboard back,
   so what you copied earlier is still there when the paste finishes.

The chord is `[exec].paste_keys`, `ctrl+v` as shipped. Some apps do nothing on
Ctrl+V, so `[exec].paste_keys_by_class` ships `konsole = "ctrl+shift+v"`. When
another app ignores the chord, add its app id to that table.

The clipboard tool follows the stack. The daemon chooses it once when it starts:
`xclip` on `kwin_x11`, `wl-copy` on `kwin_wayland`. A `wl-copy` older than 2.2.0 stops
the paste route openly instead of pasting badly:

    cannot paste: wl-copy >= 2.2.0 not found (dnf install wl-clipboard) — dictation paste route disabled

The paste chord travels through the kernel keyboard (`[delivery].backend = "uinput"`,
the shipped value), so it reaches the app the same way your own keystroke does.

## The typed route

While the KDE overview is open, the paste chord never reaches its search field, but
plain keystrokes do. There the daemon types the text character by character instead.
It also drops the punctuation that ends a dictated sentence, because the overview
filters by plain substring and a dictated "firefox." would match no window title. The
log names which route ran:

    linux_voice_access.daemon: typed 7 chars into the open overview (kwin effect detected)

## The focus gate

Some apps ignore a synthetic paste, and a paste aimed at a window that cannot take
text lands wherever the keys go. `[exec].paste_gate = "on"` puts a check in front of
every paste. The daemon listens for focus changes on the accessibility bus and pastes
only when the focused object proves it is an editable text field.

With the gate on:

- a password field always refuses; the daemon never types into one,
- a focused object that is not editable refuses,
- a focus the daemon cannot read shows the yes/no panel first, naming the app and the
  character count and never the text; the paste runs only when you say yes,
- the app ids in `[exec].paste_gate_allow` (`org.kde.konsole` as shipped) always get
  the chord.

A refused paste touches nothing: no clipboard write, no chord, and no caption in the
widget. The reason goes to the daemon's output:

    linux_voice_access.daemon: dictation NOT pasted — paste gate: the focused object is not an editable text field

The gate is off as shipped (`[exec].paste_gate = "off"`): every paste goes straight
through, whatever has focus. The gate reads what has focus; it cannot tell whether the
app accepted the paste. An app that swallows the chord needs its own chord in
`[exec].paste_keys_by_class`, not the gate.

## The caption you can see

The panel widget shows the last segment. Your dictated words appear inside curly
quotes; a fired command appears without quotes, because it names an action the machine
ran, and the words that complete a verb command come through in the same quotes: saying
`open console` shows `open “console”`. Dictation never gets an overlay toast at all. The
widget stores nothing: its own width is the only setting it keeps.

## What never happens

Your words are not saved, not logged and not sent anywhere. Recognition runs on your
own CPU against a local model. The one exception is debug logging you enable
yourself: debug mode records what was said, because reading it is the point of
debug mode, and with debug off nothing is written. The daemon's normal log
carries counts instead of content:

    linux_voice_access.daemon: pasted 24 chars (clipboard restored after 750 ms)

The daemon presses the paste chord and nothing else, so a dictation never presses
Enter for you. Between sessions the tray reads `idle — not recording`, and it reads
`RECORDING — mic live` while the microphone is armed.

One exception you control: the debug capture writes session audio and transcripts to
`debug-captures/` so you can replay a problem later. It is off as shipped
(`[debug].enabled = false`), and off it records nothing at all.
