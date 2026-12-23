# Editing the command map

The command map is `grammar/commands.toml`: the list of spoken phrases and the
action each one fires. Whatever phrase sits in that file is executable by voice,
so treat an edit like a change to a script you run: read the diff, then bless the
new bytes. This page covers the file's shape, how matching works, the audit step,
and the phrase collisions to watch for.
[commands.md](commands.md) lists the phrases the shipped map listens for.

## The shape of a map row

The file starts with `version = 1`. The loader refuses any other version and
refuses an unknown top-level key. Below it, each row is a `[[command]]` table.
This is a real row from the file:

```toml
[[command]]
say = "reload"
also = ["refresh"]
action = "keys"
target = "Ctrl+r"
[command.in]
konsole = "F5"
dolphin = "F5"
```

| Key | Meaning |
|---|---|
| `say` | The spoken phrase. Required, one per row. |
| `also` | An optional array of extra phrases that fire the same row. |
| `action` | The executor: `keys`, `kde`, `launch`, `open_app`, `atspi`, `move_window`, `geometry`, `mode`, `hotword`, `insert`. |
| `target` | The action's payload. `keys`: a keysym or chord. `kde`: `"component/Shortcut Name"` as System Settings lists it. `launch`: a command line. `atspi`: one of `click`, `focus`, `list`, `show_numbers`, `show_names`, `hide_numbers`. `move_window`: a desktop number. `geometry`: `<side>-third`, `<side>-two-thirds` or `center`. `mode`: `command`, `default` or `dictation`. `hotword`: `wake` or `sleep`. `insert`: the exact text to type. `open_app`: none — the words spoken after the verb name an installed app, resolved at fire time. |
| `[command.in]` | Optional per-app `target` overrides, keyed by the lower-cased app id: the WM_CLASS class on X11, the app_id on Wayland. |
| `args = true` | Optional. The phrase is a verb and the rest of the utterance is its argument, so `click save as` fires the `click` row with the argument `save as`. |
| `confirm = true` | Optional. The row arms the on-screen confirmation panel instead of firing on the first utterance. See [confirmation-panel.md](confirmation-panel.md). |

Category headings in the file are plain `#` comments above a group of rows:
`# Scrolling.`, `# Media playback:`, `# Virtual desktops.`. The daemon ignores
them, and the generated reference page groups rows by `action` instead.

## How a phrase matches

`normalize` in src/linux_voice_access/grammar.py turns both the map phrase and
your utterance into a match key: NFKC form, casefolded, every punctuation
character replaced by a space, whitespace collapsed. So `page-down` and
`Page Down` both match the row whose `say` is `"page down"`, and `page-down`
never welds into `pagedown`.

A row fires only when the whole normalized utterance equals `say` or one `also`
phrase. `match_command` compares and returns nothing else, and there is no fuzzy
matching. So `save the file` does not fire the `save` row: it stays dictation.

Three more rules keep sentences out of the command lane:

1. Speech of at least `[segmentation].long_after_s` seconds is transcription-class, and
   src/linux_voice_access/decide.py never hands such a segment to the command
   lane. It transcribes the sentence instead.
2. Dictation mode turns every reviewed phrase back into words. The router reports
   the phrase as demoted and keeps the heard text.
3. A verb row (`args = true`) is consulted only after the exact match misses, so
   `press enter` stays the `enter` chord rather than a click on something named
   "enter". When two verbs could both match, the longest phrase wins.

## Add or change a phrase

1. Edit `grammar/commands.toml`. For a new synonym of an action you already have,
   add the phrase to that row's `also` array. For a new action, copy a
   neighbouring `[[command]]` block and change `say`, `action` and `target`.
2. Bless the new bytes, from `grammar/`, so the audit file matches:

   ```bash
   cd grammar
   sha256sum commands.toml > SHA256SUMS
   ```

3. Regenerate the command reference page:

   ```bash
   python3 scripts/generate_command_reference.py
   ```

   It prints
   `Wrote docs/manual/commands.md from grammar/commands.toml: 84 commands, 111 phrases.`
   Two runs on an unchanged map write identical bytes.
   `tests/test_command_reference.py` fails when the map changed and the page did
   not, so commit both files together.
4. Restart the daemon and read its load line, which names the map, its digest and
   the row count:
   `linux_voice_access.grammar: command map <repo>/grammar/commands.toml sha256 <digest> — 84 commands`.
   The count grows when you added a row, so this line confirms the running daemon
   holds the bytes you wrote.

## The audit trail

`load_map` hashes the map bytes with sha256 and compares that digest with the
`commands.toml` line in `grammar/SHA256SUMS` before it parses a single character
of TOML. When the two disagree, the daemon prints one line and exits 2:

```text
linux_voice_access.daemon: command map changed without re-audit: commands.toml is sha256 <your digest> but SHA256SUMS says <blessed digest>; review the diff, then re-run sha256sum commands.toml > SHA256SUMS (run in <repo>/grammar)
```

The mic never opens on unaudited bytes. Because the hash check runs first, an edit
that broke the TOML at the same time still reports this line rather than a parse
error. A map with rows and no `SHA256SUMS` beside it also exits 2, naming the
missing audit file.

An absent or blank map is not an error: the daemon logs
`linux_voice_access.grammar: no command map at <path> — commands disabled
(dictation/paste only)` and dictates only. `[exec].command_map` points the daemon
at another file, and relative paths there resolve against the repo root.

## When a new phrase collides

Two rows cannot own one phrase. `load_map` stops the startup when the same
normalized phrase sits in `say` or `also` twice, in one row or in two:
`duplicate phrase 'back' — command #7 and #12 both match it; the router would be
ambiguous, fix the map`. `say` and `also` are one match space, so the router never
holds two answers for one word.

A short phrase fires whenever a whole segment normalizes to it. When the word is
also text you dictate, keep it on the row that should own it and give the other
meaning a longer phrase. The shipped map does exactly that: `say = "play"` owns
`also = ["pause"]`, which presses the desktop play/pause media key, so the
focused-app variant sits under `say = "space"` as
`also = ["space bar", "pause this", "play this"]`. Nobody dictates the whole
utterance `pause this`, so the media key keeps the bare word `pause`.

Where a one-word phrase is safe, the map keeps it short: its note at the `save`
row states that the whole-utterance rule keeps a dictated sentence containing
"save" as dictation.

For open-ended names, add no rows. The verb row `say = "click"` with
`args = true` takes the rest of the utterance as the element name, so
`click save as` needs no phrase per dialog. Per-app differences belong in
`[command.in]`, not in a new phrase: `reload` presses `Ctrl+r` and overrides to
`F5` in `konsole` and `dolphin`.
