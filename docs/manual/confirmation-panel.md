# Confirmation Before Destructive Commands

Some actions should not fire on first contact. When Linux Voice Access
recognizes one of them, it does not run it: it stores the resolved action,
shows it on screen with a countdown, and runs it only if you answer inside
that window. Say nothing, and nothing happens.

## Which actions ask first

Three kinds of action arm the panel:

1. **Command-map rows flagged `confirm = true`.** The shipped map flags
   `close window`, `quit`, and `close tab` (their spoken aliases included).
   The flag lives in `grammar/commands.toml`; add it to your own rows to
   gate them the same way. See [editing the command
   map](command-map-editing.md).
2. **Named clicks on destructive names.** `click delete` resolves against
   the focused app's accessibility tree; if the element's name matches the
   destructive-word list (`delete`, `remove`, `close`, `quit`, `discard`,
   and friends), the click arms the panel instead of firing.
3. **A dictation paste the paste gate cannot place.** With
   `[exec].paste_gate = "on"`, a paste aimed at a focus the gate cannot
   verify waits behind the panel. (The shipped `paste_gate = "off"` never
   asks.)

Names on the never-permit list (`shutdown`, `restart`, `log out`, `format`,
`erase`, `empty trash`, `force`) are refused outright — they never become a
confirmation, even with the panel off.

## What the panel shows

For a map command the panel reads, line by line:

- **Confirm** — the title.
- **Run 'close window'** — the action about to happen (the phrase you said).
- **org.kde.dolphin — kde kwin/Window Close** — the focused app and target.
- **say YES or "confirm close window"** — the two accepted answers.
- **say NO to cancel** — the cancel word.
- A **countdown** in seconds, plus the tap targets **Say "Yes"** and **Say
  "No"**.

A named click shows `Click 'Delete' (push button)` and the app instead; a
paste shows only `Paste 12 characters` and the app — the panel names a
paste's character count, never its content.

In the log, the arm announces itself with the same choices:

```
linux_voice_access.confirm: ARMED command 'close window' -> kde kwin/Window Close — say YES or "confirm close window" within 10s, or NO to cancel
```

## Your answers

- **Say `yes`** — the stored action fires, against the app that was focused
  when you spoke.
- **Say the shown phrase** (`confirm close window`) — fires the same way; it
  is the exact phrase, matched whole.
- **Say `no`** — the arm is dropped and the log says `CANCELLED — said NO;
  nothing fired`.
- **Say anything else** — the other sentence cancels the arm and is then
  routed normally (a command fires, or the words become dictation).
- **Stay silent** — when the countdown ends the arm dies:
  `EXPIRED after 10s with no answer; ... did not fire`. Nothing fires.

One guarantee applies to named clicks: before firing, the daemon re-reads
the stored element. If it is gone or changed its name, the confirmation
expires loudly — the panel never clicks a substitute for what it showed.

The panel is spoken-only: it takes no click and no keyboard focus. The words
`yes` and `no` outside a live confirmation are ordinary speech — `yes` is
not in the command map, so dictating "yes we can" still types the sentence.

## Turn it off or change the window

In `linux-voice-access.toml` (or the local overlay):

```toml
[exec]
confirm = "on"        # "off" fires confirm=true rows and blocklisted names on first contact
confirm_timeout_s = 10  # the armed window, seconds (floor 1)
```

Restart the daemon after editing. The startup line confirms the state:
`confirm: OFF — a blocklisted element name and a confirm=true command fire
on first contact (the never-permit catalog still refuses)`. Turning the lane
off never unlocks the never-permit list.

## The dialog replaces the toast

When you confirm with `yes`, the fired command does not also paint a command
toast — the dialog already named that action. A command that fires directly
paints a toast only if you turn on `[overlay].command_toasts`. The panel
shares the overlay surface with the [hint overlay](hints-and-click-by-name.md);
if that surface cannot be shown, the action does not arm and the log says
`NOT ARMED — the confirmation surface could not be shown; ... did not fire`.
