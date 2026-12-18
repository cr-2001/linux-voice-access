# Talon Voice — capability catalog and gap analysis vs linux-voice-access (KDE Plasma)

Researched 2026-11-25. Baseline for every gap claim: `local://voicectl-current-state.md`
(linux-voice-access verified state, main @ 57d9d1a). Companion internal docs used as host-fact sources:
`docs/research/wayland-voice-control-feasibility-2026-11-25.md` and
`docs/research/windows-voice-access-gap-analysis-2026-11-25.md`.

Headline facts, all from primary sources:

- Talon 1.0 shipped 2026-09-20. It is a rewrite: the app core is now Rust instead of Qt/C++, and the
  accessibility layer (`axquery`, `labels`) was rebuilt in the same release.
  <https://talonvoice.com/dl/latest/changelog.html>
- Talon is free to use. The EULA grants "a royalty-free, non-exclusive, non-transferable license to
  install and use the Software". Funding is Patreon; paying supporters get "Talon+", the former
  "beta" line. <https://talonvoice.com/EULA.txt>, <https://talonvoice.com/dl/latest/changelog.html>
- Linux is X11-only and is being wound down: "Linux NOTE: Talon 1.0 (plus any minor fixes) is planned
  to be the last public release of Talon for Linux/X11." <https://talonvoice.com/dl/latest/changelog.html>
- Wayland is a hard no: "Wayland compositors lack the APIs necessary for Talon and Wayland support is
  not planned." <https://talonvoice.com/docs/reference/official.html>
- Consequence for us: Talon is a capability catalog and a grammar-design reference, not a platform we
  can migrate to. Every gap row below closes on KDE with our own stack.

## Method

Sources fetched and read (primary sources first).

Talon official docs (talonvoice.com):

- <https://talonvoice.com/docs/> — docs index (Commands / Globals / Python APIs).
- <https://talonvoice.com/docs/reference/official.html> — Getting started; system requirements; the
  Wayland sentence; tray menu; `~/.talon` layout.
- <https://talonvoice.com/docs/reference/guide.language.html> — `.talon` files, spoken-form grammar
  (`[]`, `|`, `^`, `$`, `+`, `*`), lists vs captures, actions, context headers, tags, settings.
- <https://talonvoice.com/docs/reference/guide.extending.html> — `Module` / `Context`, actions,
  captures, scopes, settings, lists, modes, tags, per-context overrides.
- <https://talonvoice.com/docs/reference/voice-control.html> — the 295 built-in default commands
  (window switching, eye tracking, mouse, mouse grid, labeled controls, VoiceOver, wakeup).
- <https://talonvoice.com/docs/reference/globals.actions.html> — built-in action namespaces
  (`app`, `apps`, `browser`, `edit` ×85, `labels` ×15, `tracking` ×18, `mode`, `speech`, `core`).
- <https://talonvoice.com/docs/reference/globals.captures.html>,
  `globals.lists.html`, `globals.settings.html`, `globals.tags.html`, `globals.modes.html` — built-in
  captures, lists, settings, tags (`browser`, `editor`, `terminal`), modes
  (`command`, `dictation`, `face`, `hotkey`, `noise`, `sleep`).
- <https://talonvoice.com/docs/reference/python.html> — module index; then
  `python.talon.ui.html`, `python.talon.ui.Window.html`, `python.talon.ui.Element.html`,
  `python.talon.axquery.html`, `python.talon.ctrl.html`, `python.talon.canvas.html`,
  `python.talon.screen.html`, `python.talon.clip.html`.
- <https://talonvoice.com/dl/latest/changelog.html> — 1.0 release notes, Linux/Wayland notes, Talon+
  feature list, new models, accessibility API work.
- <https://talonvoice.com/EULA.txt> — license terms, eye-tracking data restriction, paid extension
  clauses.
- <https://talonvoice.com/> — download links (`talon-linux.tar.xz` still published), Patreon link. No
  `/pricing` page exists (probed `/pricing`, `/pricing.html`, `/buy`, `/license.html`: all 404).

Community command set and docs:

- <https://github.com/talonhub/community> README + `core/README.md`, `plugin/README.md`,
  `tags/README.md`, `apps/README.md`, `core/windows_and_tabs/README.md`, `plugin/mouse/README.md`,
  `core/snippets/README.md`, `plugin/mode_indicator/README.md`, `plugin/subtitles/README.md`,
  `plugin/are_you_sure/README.md`, `plugin/gamepad/README.md`, `BREAKING_CHANGES.txt`
  (cloned at commit `e4ac900` 2026-11-23).
- Community implementation files read in full or in part:
  `core/windows_and_tabs/window_management.talon`, `windows_and_tabs.py`,
  `windows_and_tabs_linux.py`, `tabs.talon`, `window_snap.py`, `window_snap_positions.talon-list`,
  `core/app_switcher/app_switcher.py`, `core/mouse_grid/mouse_grid.py`,
  `mouse_grid_always.talon`, `mouse_grid_open.talon`, `core/menu_choose/menu_choose.py`,
  `core/modes/{modes.py,command_and_dictation_mode.talon,dictation_mode.talon,sleep_mode.talon,sleep_mode_wakeup.talon,sleep_mode_pop_twice_to_wake.py}`,
  `core/screens/screens.{py,talon}`, `plugin/desktops/{desktops.talon,desktops_linux.py}`,
  `plugin/mouse/{mouse.talon,mouse_scroll.py}`, `core/edit/edit_linux.py`, `settings.talon`.
- <https://github.com/talonvoice/default_commands> — the built-in command set, read raw:
  `window_item_interaction.talon`, `window_item_interaction_windows.talon`,
  `window_item_interaction_labels_showing.talon`, `labels_showing.talon`, `mouse_grid.talon`,
  `mouse_grid_showing.talon`, `eye_tracking.talon`.
- <https://talon.wiki> (community wiki, repo <https://github.com/TalonCommunity/Wiki>):
  `Basic Usage/basic_usage.md`, `Resource Hub/Hardware/os.md`, `Resource Hub/Hardware/hardware.md`,
  `Resource Hub/Hardware/tobii_5.md`, `Resource Hub/Talon Installation/nix.md`,
  `Integrations/accessibility.md`.
- <https://www.patreon.com/lunixbochs/posts/talon-0-4-86581552> — "Beta tier patrons had early access
  to these improvements" (0.4 release post).

KDE / Linux plumbing references used for the gap rows:

- KWin scripting `Window` QML type: <https://api.kde.org/qml-org-kde-kwin-window.html>
- KWin scripting `Workspace` QML type: <https://api.kde.org/qml-org-kde-kwin-workspace.html>
- kdotool README (command surface, "Won't support: Keyboard commands, Mouse commands"):
  <https://github.com/jinliu/kdotool> and <https://github.com/jinliu/kdotool/blob/master/src/help.rs>
- uinput (kernel): <https://www.kernel.org/doc/html/latest/input/uinput.html>
- Chromium accessibility detection and `--force-renderer-accessibility`:
  <https://www.chromium.org/developers/design-documents/accessibility/>
- Electron app API (`setAccessibilitySupportEnabled` is macOS/Windows only):
  <https://www.electronjs.org/docs/latest/api/app>
- AT-SPI2 architecture (toolkits talk D-Bus to `at-spi-registryd`):
  <https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html>
- AT-SPI enablement gate and Chromium/Electron flags in practice:
  <https://xa11y.dev/explanation/accessibility-quirks/>
- Community analysis of what Talon needs from a compositor (incl. its overlay depending on
  XWayland-style absolute positioning): <https://github.com/splondike/wayland-accessibility-notes/blob/main/talon-requirements.md>

Images inspected (10). Each line says what the file shows.

1. `plugin/mode_indicator/images/command.png` (66×42) — the mode-indicator glyph (Talon claw) drawn
   as a light-grey shape on transparency; this is the command-mode variant.
2. `plugin/mode_indicator/images/dictation.png` (65×43) — same glyph, dictation-mode variant.
3. `plugin/mode_indicator/images/mixed.png` (67×42) — same glyph, mixed-mode variant.
4. `plugin/mode_indicator/images/sleep.png` (68×43) — same glyph, sleep-mode variant; slightly
   different inner cut.
5. `plugin/subtitles/images/subtitle.png` (1525×225) — wide screenshot strip of the community
   subtitles plugin rendering a spoken phrase as a caption over a near-white field.
6. `core/snippets/images/snippets1.png` (406×457) — a single snippet definition in an editor: a
   metadata header block above a `-` separator and the template body (README caption: "Single snippet
   definition").
7. `plugin/gamepad/gamepad_tester.png` (872×785) — the gamepad tester window: line-art controller with
   stick/trigger readouts ("0", "0.0") so a user can map buttons by voice.
8. wiki `static/img/talon_menu_microphone.png` — the Talon tray menu open on macOS: About Talon,
   Microphone ▸ (None / System Default ✓ / ZoomAudioDevice / MacBook Pro Microphone / External
   Microphone), Speech Recognition, Eye Tracking, Scripting, Start on Login, Check for updates,
   Donate on Patreon, Quit Talon.
9. wiki `static/img/talon_menubar_awake.png` — macOS menu-bar strip showing Talon's icon states,
   labelled "Talon is awake" (the sleep state renders a crescent/moon glyph, see
   `talon_menubar_asleep.png`).
10. wiki `static/img/tobii_5_hardware.png` — photo of a Tobii Eye Tracker 5 bar lying on a desk with
    its cable, the device the eye-tracking lane assumes.

Not verified from a primary source, and therefore marked `[INFERENCE]` below: Talon's Linux input
injection mechanism (no doc page states it), Patreon tier prices, and the current state of any
"key grid" (see §Catalog and §Not verified).

## Talon at a glance

| Fact | Evidence |
| --- | --- |
| Current release Talon 1.0, 2026-09-20; download links still point at 0.4 for downgrade | <https://talonvoice.com/dl/latest/changelog.html> |
| Core rewritten in Rust (was Qt/C++), embedded CPython now free-threaded 3.14t | <https://talonvoice.com/dl/latest/changelog.html> |
| Free, royalty-free license; Patreon funds development and grants Talon+ (was "beta") | <https://talonvoice.com/EULA.txt>, <https://talonvoice.com/dl/latest/changelog.html> |
| Linux = X11 only; 1.0 planned as last public Linux/X11 release; "Ongoing Linux/X11 support" is listed under Talon+ features | <https://talonvoice.com/dl/latest/changelog.html> |
| Wayland not planned; the app now only "detects Wayland and warns the user about it" | <https://talonvoice.com/docs/reference/official.html>, <https://talonvoice.com/dl/latest/changelog.html> |
| Speech models: built-in Conformer (free), plus Hum / Song / Tone GPU models (2026-09-20) and Conformer D2 with command rejection | <https://talonvoice.com/dl/latest/changelog.html> |
| Recognition is always on; activation is a grammar problem, not a hardware-key problem (modes `command`/`dictation`/`sleep`, noise `pop`, `dental_click`) | <https://talonvoice.com/docs/reference/globals.modes.html>, <https://talonvoice.com/dl/latest/changelog.html> |

## Capability catalog

Mechanics are stated as documented. Commands shown are the built-in default set unless the row says
`community:` (the talonhub/community command set).

| Capability | Exact mechanics | Docs URL |
| --- | --- | --- |
| Command definition | `.talon` file = context header + `-` + `spoken form: action(args)`. Body may be one line or indented lines; `#` comments. | <https://talonvoice.com/docs/reference/guide.language.html> |
| Spoken-form algebra | `[x]` optional, `a \| b` alternation, `(…)` grouping, `+` one-or-more repeats, `*` zero-or-more, `^`/`$` anchors pin a command to the start/end of an utterance. | <https://talonvoice.com/docs/reference/guide.language.html> |
| Command chaining (continuous mode) | Commands chain inside one utterance by default: "You can normally chain Talon commands together in a single utterance. This is different from voice command systems that require saying a single command at a time". Anchors exist to opt out. Repeat last command with `repeat [that] <number_small> times`; engine actions `core.repeat_phrase`, `core.repeat_command`, `core.run_phrase`. | <https://talonvoice.com/docs/reference/guide.language.html>, <https://talonvoice.com/docs/reference/globals.actions.html> |
| Grammar contexts | Context header matches `title`, `tag`, `os`, `mode`, `language`, `code.language`, `hostname`, `app`, `app.name`, `app.bundle`, `app.exe`; most-specific header wins, so user files override bundled ones without editing them. | <https://talonvoice.com/docs/reference/guide.language.html> |
| Tags (capability flags) | `tag(): <name>` turns on a capability (built-in `browser`, `editor`, `terminal`; users declare their own). App files assert tags, shared command files consume them — that is how one command set serves ~100 apps. | <https://talonvoice.com/docs/reference/globals.tags.html>, <https://github.com/talonhub/community/blob/main/tags/README.md> |
| Modes | Built-in modes `command`, `dictation`, `sleep`, `hotkey`, `noise`, `face`. `mode.enable/disable/save/restore` switch them; custom modes are declared with `mod.mode()`. | <https://talonvoice.com/docs/reference/globals.modes.html>, <https://talonvoice.com/docs/reference/guide.extending.html> |
| Mixed command + dictation | Mixed mode = `command` and `dictation` enabled at once; "anything you say that is not a command or chain of commands will be transcribed as plain text". Talon 1.0 added engine-level mixed mode. | <https://talon.wiki/Basic%20Usage/basic_usage>, <https://talonvoice.com/dl/latest/changelog.html> |
| Sleep / capture | `go to sleep` / `stop listening` disables recognition but keeps a wake grammar alive (`^(wake up)+$` is fully anchored so background chatter cannot fire it); `pop` twice within a set window wakes Talon; `user.deep_sleep` removes even the wake grammar. | <https://github.com/talonhub/community/blob/main/core/modes/sleep_mode_wakeup.talon>, <https://github.com/talonhub/community/blob/main/core/modes/sleep_mode_pop_twice_to_wake.py> |
| Speech engines | Built-in Conformer (free) or Dragon; Talon+ adds Conformer+Whisper hybrid (GPU), Vosk/WebSpeech multilingual, Wisp, Conformer D. Microphone picked by menu or `speech.set_microphone`. | <https://talonvoice.com/dl/latest/changelog.html>, <https://talonvoice.com/docs/reference/official.html> |
| Non-speech triggers | Noise recognition (`noise(pop)`, `noise(dental_click)`, hiss-to-scroll, pop-to-click), face-expression detection (`face(presence)`, `face(gaze_xy)`), hotkey triggers in `.talon` files, gamepad plugin, Elgato Stream Deck `deck()` (Talon+). | <https://talonvoice.com/dl/latest/changelog.html>, <https://github.com/talonhub/community/blob/main/plugin/gamepad/README.md> |
| Window focus / list | Built-in `next app`, `previous app`, `show app windows`, `switch to {apps.running}`, `quit {apps.running}`; `ui.windows(**query)`, `ui.window_at(x,y)`, `ui.active_window()`. Community adds `running list` (egui overlay of generated spoken forms from `ui.apps(background=False)`), `focus <app>`, `focus$` menu, `app_name_overrides_<os>.csv`. | <https://talonvoice.com/docs/reference/voice-control.html>, <https://talonvoice.com/docs/reference/python.talon.ui.html>, <https://github.com/talonhub/community/blob/main/core/app_switcher/app_switcher.py> |
| Window open / close / hide / cycle | Engine actions `app.window_open`, `app.window_close`, `app.window_hide`, `app.window_hide_others`, `app.window_next`, `app.window_previous`; built-in `close [this] window`, `minimize [this] window`, `zoom window \| maximize window`, `enter/exit full screen`. | <https://talonvoice.com/docs/reference/globals.actions.html>, <https://talonvoice.com/docs/reference/voice-control.html> |
| Window geometry (move / resize) | `ui.Window` exposes `rect`, `screen`, `minimized`, `maximized`, `fullscreen`, `workspace` and methods `move`, `resize`, `focus`, `close`. Community snapping sets `window.rect = ui.Rect(...)`. | <https://talonvoice.com/docs/reference/python.talon.ui.Window.html>, <https://github.com/talonhub/community/blob/main/core/windows_and_tabs/window_snap.py> |
| Window snapping | `community:` 40 named positions (`snap left`, `snap top right third`, `snap center small`, `snap full`, `snap fullscreen`) from a `.talon-list`; `snap <app> <position>` targets another app's window; `snap next/last/screen N` moves across monitors with proportional or size-aware scaling. | <https://github.com/talonhub/community/blob/main/core/windows_and_tabs/window_snap_positions.talon-list>, <https://github.com/talonhub/community/blob/main/core/windows_and_tabs/window_snap.py> |
| Multi-window layout | `community:` experimental `layout (halves \| thirds \| clock)` arranges the last three windows, accepts app names, ordinals (`second`), `gap` to skip a slot, `all` to fill; repeating the command rotates the arrangement. | <https://github.com/talonhub/community/blob/main/core/windows_and_tabs/README.md> |
| Window tabs | `app.tab_open/next/previous/close/reopen/detach`; `community:` `tab new`, `tab next`, `go tab <number>`, `go tab final`, `tab (duplicate \| clone)` behind the `user.tabs` tag. | <https://talonvoice.com/docs/reference/globals.actions.html>, <https://github.com/talonhub/community/blob/main/core/windows_and_tabs/tabs.talon> |
| Virtual desktops | `community:` `desk <n>`, `desk next`, `window move desk <n>`; on Linux these call `ui.switch_workspace(n)`, `ui.active_workspace()`, `active_window().workspace = n`. | <https://github.com/talonhub/community/blob/main/plugin/desktops/desktops_linux.py> |
| UI element "press <name>" | Built-in `show names [once]` / `show numbers [once]` / `show menu numbers` label accessible controls on screen; then `press <label>`, `click <label>`, bare `<label>` all resolve to `labels.select(label)` = "Interact with a label" (native action, not a pixel click). Also `drag from <label> to <label>`, `show menu for <label>`, `start drag <label>`, `hide names`. | <https://github.com/talonvoice/default_commands/blob/main/window_item_interaction_labels_showing.talon>, <https://talonvoice.com/docs/reference/voice-control.html> |
| Element selection language | `axquery.query("window button")` / `query_all` return `ui.Element`s from a CSS-style query over the accessibility tree; the shipped queries are per-OS: macOS `[AXPosition]:action(AXPress)`, Windows `[is_content_element=1][rect]:is([patterns*="Invoke"], [patterns*="Toggle"], [patterns*="SelectionItem"], [patterns*="LegacyIAccessible"])`. `labels.show_query(query)` re-labels matches continuously. | <https://talonvoice.com/docs/reference/python.talon.axquery.html>, <https://github.com/talonvoice/default_commands/blob/main/window_item_interaction.talon>, <https://github.com/talonvoice/default_commands/blob/main/window_item_interaction_windows.talon> |
| Element tree / events | `ui.Element` has `attrs`, `actions`, `perform`, `parent`, `children`, `dump`; entry points `ui.focused_element()`, `ui.element_at(x,y)`, `ui.active_menu()`, `ui.system_element()`; 1.0 added `element_focus` events and an Accessibility Inspector. | <https://talonvoice.com/docs/reference/python.talon.ui.Element.html>, <https://talonvoice.com/dl/latest/changelog.html> |
| Element queries are OS-gated | The default set ships `os: mac` and `os: windows` label files only — no Linux file exists in the repo, so control labelling is not exposed on Linux. | <https://github.com/talonvoice/default_commands> (tree listing) |
| Mouse clicks | Built-in `single click [mouse]`, `double click`, `triple click`, `long press`, `click and hold`, `release mouse`, all with `<modifiers>` variants. `community:` `touch`, `duke`, `trip click`, `righty`, `mid click`, `<user.modifiers> touch`. | <https://talonvoice.com/docs/reference/voice-control.html>, <https://github.com/talonhub/community/blob/main/plugin/mouse/mouse.talon> |
| Drag and drop | `mouse_drag(button)` / `mouse_release(button)`; `community:` `drag`, `right drag`, `drag end`; with labels or grid: `drag from <a> to <b>`, `drop at <a>`, `start drag <a>` (keeps labels up), `long press at <a>`. | <https://talonvoice.com/docs/reference/guide.language.html>, <https://github.com/talonvoice/default_commands/blob/main/mouse_grid_showing.talon> |
| Cursor aiming without a pointer | `move [the] cursor up/down/left/right [by] <number> pixels`; `move mouse to <label>`; `copy mouse position`; `curse yes` / `curse no` hide/show the system cursor. | <https://talonvoice.com/docs/reference/voice-control.html>, <https://talon.wiki/Basic%20Usage/basic_usage> |
| Scrolling | Built-in `scroll [page] down/up`, `scroll to [the] top/bottom`, `scroll [the] mouse (up \| down \| left \| right) [ <number_small> times]`. `community:` `wheel up/down/left/right`, `wheel tiny …`, `… here` (recentre on window first), continuous `wheel upper/downer` with spoken speed 0–99 and `wheel stop`, hiss-to-scroll, pop-to-stop. | <https://talonvoice.com/docs/reference/voice-control.html>, <https://github.com/talonhub/community/blob/main/plugin/mouse/README.md> |
| Mouse grid (built-in) | `show [the] grid` → `labels.grid()`; `choose <label>` re-grids around the chosen region; click/drag/right-click/long-press commands act on the label and close the grid (`hide [the] grid` to cancel). | <https://github.com/talonvoice/default_commands/blob/main/mouse_grid.talon>, <https://github.com/talonvoice/default_commands/blob/main/mouse_grid_showing.talon> |
| Mouse grid (community, the famous one) | `MouseSnapNine`: full-screen `canvas.Canvas.from_screen` overlay, screen split into 3×3 with row-major numbers 1–9 (setting puts 1 bottom-left), one spoken digit replaces the region with that third (`rect.width // 3`), redraws 9 numbers inside it, and moves the mouse to the region centre; `grid back` / `grid reset`; `grid win` starts on the active window's rect; `grid screen <n>`; `grid <number_key>+` chains digits in one utterance; after two narrows it draws a magnified copy (1/3 screen) so digits stay legible; a click closes the grid. | <https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid.py>, <https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid_always.talon> |
| Grid cost per click | Derived arithmetic from the documented subdivision, not a doc claim: on 3840×2160 one digit leaves 1280×720, two 427×240, three 142×80, four 47×26 px — so a typical hit is 3–4 digits plus one click utterance, i.e. 4–5 phrases, or one chained `grid 4 7 2` phrase plus `touch`. | <https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid.py> |
| Key grid | Not present in Talon 1.0's docs (no key-grid action in `globals.actions.html`, no key-grid section in `voice-control.html`) and no key-grid file in talonhub/community at commit `e4ac900`. `[INFERENCE]` The "key grid" people remember is a user-file-set idea (speak a coordinate on a drawn keyboard) or the removed `M grid` variant: `BREAKING_CHANGES.txt` 2025-12-22 records "Removed deprecated `M grid` command and the associated deprecated tag `user.mouse_grid_enabled`". | <https://github.com/talonhub/community/blob/main/BREAKING_CHANGES.txt>, <https://talonvoice.com/docs/reference/globals.actions.html> |
| Eye tracking | Tobii 4C / Tobii 5 / PCEye Mini (Tobii 5 needs a one-time Windows init). Built-in commands `calibrate eye tracking`, `start eye tracking`, `stop eye tracking`; `tracking.*` exposes the algorithms: Gaze Control, Gaze Scroll, Gaze Focus (focus follows gaze), Head Control, Head Jump, Mouse Jump, Zoom (dwell-to-zoom then click), Always-On, Debug view (`camera overlay`), plus `tracking.jump`, `tracking.zoom`, `tracking.zoom_cancel`. `word.gaze` / `word.gaze_bounds` target text under the gaze for gaze+OCR cursor control. | <https://talonvoice.com/docs/reference/globals.actions.html>, <https://talon.wiki/Resource%20Hub/Hardware/hardware>, <https://talonvoice.com/dl/latest/changelog.html> |
| Text insertion | `insert`, `key(a-b c:3)` keystroke macros with `key_wait` per context, 85 `edit.*` actions (word/line/paragraph/sentence/file, extend variants, `line_swap_down`, `jump_line`), `clip.text`/`set_mime`, `word.alternate` + `word.center_ts`/`start_ts` for timed word selection. | <https://talonvoice.com/docs/reference/globals.actions.html>, <https://talonvoice.com/docs/reference/guide.language.html> |
| Dictation and formatting | Formatters (`snake`, `title`, `kebab`, `hammer`, prose variants) chainable and re-appliable (`snake that`); `<user.raw_prose>` inserts punctuation, numbers and times mid-dictation; homophones picker; `create_spoken_forms` turns arbitrary strings into sayable names; `user.context_sensitive_dictation` inspects surrounding text to decide capitalisation and spacing. | <https://github.com/talonhub/community#formatters>, <https://talon.wiki/Basic%20Usage/basic_usage>, <https://github.com/talonhub/community/blob/main/core/create_spoken_forms.py> |
| Modal draft editor | `plugin/talon_draft_window`: open a modal editor, dictate and move around there, then insert on commit — avoids dictating into the live document. | <https://github.com/talonhub/community/blob/main/plugin/talon_draft_window/README.md> |
| Feedback surfaces | Built-in "Heads Up Display w/ adjacent floating subtitles", command browser + editor (`show commands`, `what can i say`), tutorials, `command history`, `help active` / `help search <phrase>` / `help context <name>`; community adds a mode-indicator glyph and its own subtitles, both colour-configurable. | <https://talonvoice.com/dl/latest/changelog.html>, <https://talonvoice.com/docs/reference/voice-control.html>, <https://github.com/talonhub/community/tree/main/plugin/mode_indicator> |
| Destructive-action guard | `user.are_you_sure_set_on_confirmation_action(message, on_confirm, on_cancel)`; confirm with "yes I am sure", cancel with "cancel"; deliberately non-chainable. | <https://github.com/talonhub/community/blob/main/plugin/are_you_sure/README.md> |
| Scripting surface | Embedded CPython; `Module`/`Context` declarations, captures, scopes, settings, lists, modes, tags; `cron.after/interval`, `fs.watch`, `canvas` + `skia` for overlays, `egui` for tool windows, REPL, event log, `ctx`/`app.notify`. | <https://talonvoice.com/docs/reference/guide.extending.html>, <https://talonvoice.com/docs/reference/python.html> |

## How Talon is wired on Linux (exact quotes)

Engine side, in the vendor's own words:

> Linux / X11 (Ubuntu 18.04+, and most modern distros if you switch to an X11 session). Wayland
> compositors lack the APIs necessary for Talon and Wayland support is not planned.
> — <https://talonvoice.com/docs/reference/official.html>

> Linux NOTE: Talon 1.0 (plus any minor fixes) is planned to be the last public release of Talon for
> Linux/X11.
> — <https://talonvoice.com/dl/latest/changelog.html> (Talon 1.0 notes)

> Detect Wayland and warn the user about it. … Ignore CRTC display errors from X11. …
> run.sh is only needed to set up udev rules for USB devices.
> — same changelog (0.4-era Linux notes; the udev rules are for the Tobii USB device)

> Current Talon+ features (previously called "beta" …) Ongoing Linux/X11 support.
> — same changelog; continued Linux/X11 maintenance sits in the supporter tier

Community wiki, softer wording but same conclusion:

> `Linux / X11` — (Ubuntu 18.04+, and most modern distros), Wayland support is currently limited to
> XWayland — <https://talon.wiki/Resource%20Hub/Hardware/os>

The same community wiki records the eye-tracker and window-rect fallout on X11:

> Linux: support _GTK_FRAME_EXTENTS when calculating window rectangle.
> — changelog; GitHub issues it references: "Linux: `ui.active_window().rect` has incorrect position"
> (#285), "Linux: active window not detected on startup in i3" (#288), "Linux: add smooth scrolling"
> (#317)

Community command-set side, the part that matters most for our gap analysis: on Linux Talon's
window actions are just synthetic keystrokes — exactly what linux-voice-access does today.

```python
# core/windows_and_tabs/windows_and_tabs_linux.py
    def window_close():
        actions.key("alt-f4")

    def window_hide():
        actions.key("alt-space n")

    def window_hide_others():
        actions.key("win-d alt-tab")
```

(<https://github.com/talonhub/community/blob/main/core/windows_and_tabs/windows_and_tabs_linux.py>)

Generic editing on Linux is likewise key-based (`copy` = `ctrl-c`, `delete` = `backspace`):
<https://github.com/talonhub/community/blob/main/core/edit/edit_linux.py>. Tab management is
`ctrl-t` / `ctrl-tab` / `ctrl-w` on Linux
(<https://github.com/talonhub/community/blob/main/core/windows_and_tabs/windows_and_tabs_linux.py>).
Window geometry, screens and workspaces do go through engine APIs on X11 (`ui.Window.rect`,
`ui.screens()`, `ui.switch_workspace`) — that is the part the community set cannot do with keys:
<https://github.com/talonhub/community/blob/main/core/screens/screens.py>,
<https://github.com/talonhub/community/blob/main/plugin/desktops/desktops_linux.py>.

Input injection mechanism on Linux is not documented on the pages fetched. `[INFERENCE]` the Rust
core injects through X11 (XTEST-style) plus X11 window/`_NET_*` queries for window info, because (a)
Linux support is stated as X11-only, (b) the only Linux device plumbing mentioned is udev rules for
USB (eye tracker), and (c) no Wayland protocol is used. A community porting analysis supports the
same reading for overlays:

> This works fine currently because we're using XWayland which lets windows absolutely position
> themselves. — <https://github.com/splondike/wayland-accessibility-notes/blob/main/talon-requirements.md>
> (and: "But XWayland applications can do so (this is what Talon's canvas window uses)")

Implication for us: every Talon capability that works on Linux/X11 today is either (1) a keystroke we
already deliver, or (2) X11 window-system state, which we replace with KWin scripting. Nothing in
Talon's Linux path is portable to Wayland, so "do it like Talon" and "do it on Plasma Wayland" are
different designs — the gap rows below take the second reading.

## Pricing / licensing state (verified 2026-11-25)

- Base product: free, `royalty-free, non-exclusive, non-transferable license to install and use the
  Software`; "Talon is licensed, not sold"; reverse engineering only for personal knowledge.
  <https://talonvoice.com/EULA.txt>
- No store and no price page: `/pricing`, `/buy`, `/license.html` all 404 on talonvoice.com; the home
  page offers downloads and a Patreon link (`https://www.patreon.com/join/lunixbochs`).
  <https://talonvoice.com/>
- Supporters' tier is called Talon+ (formerly "beta"); the 1.0 announcement asks readers to
  "consider subscribing to the Talon Patreon, which also grants you better support and more frequent
  Talon updates", and the changelog lists Talon+ features: ongoing Linux/X11 support, `deck()` Stream
  Deck support, Parrot noise recognition, Conformer+Whisper hybrid engine (GPU), macOS keyboard
  dictation, Conformer D (de_DE), Wisp Small, Vosk/WebSpeech multilingual.
  <https://talonvoice.com/dl/latest/changelog.html>
- Historical pattern confirmed by the maintainer's 0.4 post: "Beta tier patrons had early access to
  these improvements throughout the last year". <https://www.patreon.com/lunixbochs/posts/talon-0-4-86581552>
- License clauses relevant to a self-hosted voice stack: eye-tracking gaze data may not be stored for
  research or commercial use ("because Tobii prohibits such commercial and research use with their own
  free SDK"); one license may cover multiple machines for one user; shared configs default to 0BSD.
  <https://talonvoice.com/EULA.txt>
- Patreon tier prices: `[INFERENCE]` not verified — patreon.com pages do not render for the fetcher,
  and no talonvoice.com page lists prices.

## Gap analysis

Only capabilities linux-voice-access lacks appear here. The baseline (`local://voicectl-current-state.md`)
covers: kernel-level PTT capture (evdev + uinput), Vosk gate lane, Parakeet dictation lane, TOML
command map with sha256 audit and per-app `[command.in]`, 15 phrases, keystroke/paste delivery,
energy-rescue and offer-gate timing, session fixtures. Anything in that list is not a gap.

One correction to that baseline before the table: it says delivery is "synthetic keystrokes via
kdotool". kdotool does not inject keys — "Won't support … Keyboard commands, Mouse commands"
(<https://github.com/jinliu/kdotool>). The Wayland feasibility doc reached the same conclusion today
(row 9) and names `xdotool` as the X11 key lane. Gap rows below therefore treat "key delivery" and
"window control" as two separate lanes.

| Gap | What Talon does | Closing it on KDE Plasma (technical) | Cost | X11-vs-Wayland risk |
| --- | --- | --- | --- | --- |
| Window close / minimize / restore / maximize | Built-in `close [this] window`, `minimize [this] window`, `zoom window`, backed by `app.window_close` / `app.window_hide` (<https://talonvoice.com/docs/reference/voice-control.html>) | kdotool already covers all four: `windowclose`, `windowminimize`, `windowactivate`, `windowstate (minimized on\|off)`; for maximize use `kdotool kwinscript --inline` and call KWin's `Window.setMaximize()` because `maximizeMode` is read-only (<https://api.kde.org/qml-org-kde-kwin-window.html>); each call is a generated KWin script run over `org.kde.kwin.Scripting` D-Bus (<https://github.com/jinliu/kdotool>) | S | Low. Same commands on both backends inside Plasma; kdotool's window ids are KWin `internalId` UUIDs, not X ids, so no X-only code paths |
| Named-position snapping / tiling | 40 `snap <position>` names, `snap <app> <position>`, cross-screen `snap next [screen]` (<https://github.com/talonhub/community/blob/main/core/windows_and_tabs/window_snap.py>) | Port the position table to our TOML and compute the rect from `kdotool getactivewindow getwindowgeometry` + `windowsize` + `windowmove`; for the working area use a one-line `kwinscript` reading `workspace.clientArea(MaximizeArea, w)` (so panels are respected), and `workspace.windows` + `caption` to resolve `snap <app> <position>`; note kdotool has no `maximized_horz/vert` in `windowstate`, so half-screen tiling must be geometry arithmetic, not a KWin state flag | M | Low on X11; on Wayland frame extents differ (server-side decorations) — measure against `clientGeometry`/`frameGeometry` rather than X `_NET_FRAME_EXTENTS` |
| Focus by spoken app/window name (`focus chrome`, `running list`) | Spoken forms auto-generated from `ui.apps(background=False)` into the `user.running` list; `running list` shows an overlay; overrides in `app_name_overrides_<os>.csv` (<https://github.com/talonhub/community/blob/main/core/app_switcher/app_switcher.py>) | Enumerate once per activation with `kdotool kwinscript --inline` printing `caption`/`pid`/`internalId` per window from `workspace.windows` (<https://api.kde.org/qml-org-kde-kwin-workspace.html>), turn captions into sayable tokens (the community generator is `core/create_spoken_forms.py`), cache as a phrase→id map, deliver focus with `windowactivate <id>`; a `windowAdded`/`windowRemoved` signal from a persistent KWin script keeps the cache fresh instead of polling | M | Low-medium. Enumeration works on both backends; the overlay (a `running list` window) needs its own window — Qt window with `_NET_WM_STATE_ABOVE` on X11, `zwlr_layer_shell_v1` on Wayland (KWin implements it) |
| Virtual desktop operations | `desk <n>`, `desk next`, `window move desk <n>` → `ui.switch_workspace`, `active_window().workspace` (<https://github.com/talonhub/community/blob/main/plugin/desktops/desktops_linux.py>) | kdotool: `set_desktop`, `get_desktop`, `get_num_desktops`, `set_desktop_for_window <id> <n>`; on KWin 6 virtual desktops are objects (`workspace.desktops`, `Window.desktops`), so a `kwinscript` shim gives activity-aware behaviour kdotool cannot express | S | Low. Not display-server dependent inside Plasma; our existing "show overview" shortcut stays as the visual escape hatch |
| Any mouse control (click, right-click, drag, scroll) | Built-in click/double/triple/long-press/hold, `mouse_drag`/`mouse_release`, pixel nudges, wheel up/down/left/right with counts, continuous scroll with spoken speed (<https://talonvoice.com/docs/reference/voice-control.html>) | A uinput virtual mouse device (`REL` + `BTN_LEFT/RIGHT/MIDDLE` + `BTN_EXTRA/SIDE`): move absolute by writing `ABS_X/ABS_Y` scaled to 0..65535 or relative `REL_DX/REL_DY`, click = press+release, drag = `BTN_LEFT down`, moves, `BTN_LEFT up`, scroll = `REL_WHEEL`/`REL_HWHEEL` (and high-res `REL_WHEEL_HI_RES` on 6.x kernels). Kernel API: <https://www.kernel.org/doc/html/latest/input/uinput.html>. We already create a uinput device for PTT swallowing, so the code path and the udev/group permissions are solved | M | Low. uinput is compositor-agnostic and is what our PTT lane already relies on; only absolute-position mapping (screen vs output origin, HiDPI scale) needs per-backend testing |
| Pointing at coordinates (mouse grid) | `show the grid` + `choose <label>` (built-in) or the 3×3 narrowing grid where one digit buys a third of the region and two digits buy a ninth (<https://github.com/talonhub/community/blob/main/core/mouse_grid/mouse_grid.py>) | Two pieces: (1) a click-through, transparent, always-on-top overlay that draws lines and digits — Qt/`QPainter` on a frameless translucent window set `Qt.WindowStaysOnTopHint` + `Qt.WindowTransparentForInput`, or a KWin scripted overlay; (2) the same uinput relative/absolute moves from the row above to aim. Subdivision logic is ~60 lines (integer thirds + a rect stack for `grid back`) | M | Medium. Click-through overlay + absolute positioning is where X11 and Wayland diverge: on X11 `_NET_WM_WINDOW_TYPE_DOCK`/override-redirect works, on Wayland it needs `zwlr_layer_shell_v1` (KWin 6 supports it) and absolute positioning of the *pointer* must be done via the uinput device against the compositor's global coordinates, which our current PTT lane has never exercised |
| "press <name>" — speak a control's name and act on it | `show names` runs an OS-specific accessibility query (`[AXPosition]:action(AXPress)` on macOS, UIA Invoke/Toggle/SelectionItem patterns on Windows), labels each hit, then `press <label>` calls `labels.select(label)`, i.e. the toolkit's own action, not a click (<https://github.com/talonvoice/default_commands/blob/main/window_item_interaction.talon>) | AT-SPI2, not the display server: walk the registry with pyatspi from the desktop session's a11y bus, filter to `ROLE_PUSH_BUTTON/CHECK_BOX/RADIO_BUTTON/MENU_ITEM/ENTRY…` with `state-set` visible + `ACTION` interfaces, label with the accessible name, then `Action.doAction(i)`; draw labels from `Component_extents` rects. Prerequisites to verify on the host first (that is HS-79): `at-spi-bus-launcher` running and the D-Bus gate `org.a11y.Status.IsEnabled=true` (<https://xa11y.dev/explanation/accessibility-quirks/>). Coverage is per toolkit: GTK4/Qt5/WebKit speak AT-SPI over D-Bus directly (<https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html>), while Chromium/Electron apps expose only an `application → frame` skeleton unless launched with `--force-renderer-accessibility` (plus `ACCESSIBILITY_ENABLED=1` in a bare session) (<https://www.chromium.org/developers/design-documents/accessibility/>, <https://xa11y.dev/explanation/accessibility-quirks/>); Electron's own `app.setAccessibilitySupportEnabled()` is macOS/Windows only, so on Linux the flag is the only lever (<https://www.electronjs.org/docs/latest/api/app>) | XL | Medium but inverted from intuition: AT-SPI is a D-Bus protocol, so the tree survives Wayland (<https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html>); what breaks on Wayland is turning a rect into a click target, because AT-SPI rects carry no compositor window id and scale/decoration offsets differ, so click-by-coordinate must map element rects against a KWin window snapshot. Preferring `doAction` over coordinates dodges most of that. This is HS-79 + HS-154 and they gate each other |
| Element interaction inside browsers | Browser tags plus app-level integrations (`tags/browser/browser.py`, Rango integration for navigation) (<https://github.com/talonhub/community/tree/main/tags/browser>) | Two lanes we already plan: qutebrowser `:hint` letter hints (HS-154.1) covers keyboard-driven browsing; AT-SPI covers Electron/Chromium GUIs only with the flag above. A generic Chromium extension speaking our own hint protocol is the fallback for Chrome/Brave — out of scope here | M | Low for qutebrowser (its own CDP/commands); same Wayland rect caveat as above for anything coordinate-based |
| Continuous hands-free operation (no key hold) | Recognition always on; sleep is a grammar state, wake is an anchored phrase (`^(wake up)+$`) or two pops 0.1–0.3 s apart (<https://github.com/talonhub/community/blob/main/core/modes/sleep_mode_pop_twice_to_wake.py>) | A local hotword model (e.g. openWakeWord/Porcupine-class) as the wake gate, then a mode machine mirroring Talon: `sleep` (hotword only) → `command` (Vosk gate + full phrase set) → `dictation` (Parakeet) with `speech.timeout`-style end-silence tiers we already ship. Non-speech wake (pop/dental click) is cheap to add on our existing VAD and is a good substitute for a hotword while we evaluate models | M | None. Audio-domain only; independent of the display server |
| Mixed command/dictation in one utterance | Command grammar and dictation active at once; unmatched speech falls through to text, and anchors bound where that is allowed (<https://talon.wiki/Basic%20Usage/basic_usage>) | Our gate is exact-phrase matching, which is the right privacy/precision trade; the change is routing, not replacement: run the command matcher on the streaming decode, and on miss hand the same audio to Parakeet instead of discarding it, so `page down then write: the server is down` works as one hold. Needs an explicit "dictation starts here" signal to avoid half-utterance loss; Talon's anchors are the model for that | L | None |
| Spoken punctuation, numbers, capitalisation in dictation | `<user.raw_prose>` inserts punctuation/numbers/times; formatters chain and can reformat a selection (`snake that`) (<https://talon.wiki/Basic%20Usage/basic_usage>) | Post-processing pass over Parakeet output: a punctuation word list → characters, number ITN, and a formatter set for code identifiers. We have none today ("Output = raw transcribed text"). Pure text work, no system integration | S | None |
| Mode feedback and live captions | Mode-indicator glyph with per-mode colours, built-in HUD with floating subtitles, `command history` (<https://github.com/talonhub/community/tree/main/plugin/mode_indicator>, <https://talonvoice.com/dl/latest/changelog.html>) | Same overlay window as the grid row, with three widgets: mode glyph (colour + shape), last-phrase caption, command history list. Our debug fixtures already log every event per session — this is that log, rendered | S | Medium only because of the overlay: layer-shell on Wayland, ordinary always-on-top window on X11 |
| Context-sensitive help ("what can I say here?") | `help active`, `help search <phrase>`, `help context <name>`, `command history`, plus a built-in command browser/editor (<https://talonvoice.com/docs/reference/voice-control.html>) | Our TOML map is the source of truth; render the phrases active for the focused app (per-app `[command.in]` + global) into the overlay window, numbered, and add `help <n>` as a phrase that runs the nth row. Small, and it doubles as documentation for whoever joins the setup | S | Low (same overlay caveat) |
| Confirmation for destructive phrases | `user.are_you_sure_set_on_confirmation_action` with `yes I am sure` / `cancel`, deliberately non-chainable (<https://github.com/talonhub/community/blob/main/plugin/are_you_sure/README.md>) | A `confirm:` field in the TOML command schema; on match, arm a short timeout, show the overlay prompt, and require the confirm phrase. Pairs well with our existing offer-gate plumbing | S | None |
| Multi-monitor screen numbering | `screen numbers` freezes a canvas with a big number per screen; `snap screen <n>` uses it (<https://github.com/talonhub/community/blob/main/core/screens/screens.py>) | Enumerate outputs from KWin scripting (`Window.screen`, `workspace` screen geometry) or `kscreen-doctor`, draw the numbers on the shared overlay, keep an index→geometry table for snapping | S | Low; HiDPI scale factor is the only per-output wrinkle |
| Eye tracking | Tobii 4C/5 with calibration and six Control Mouse algorithms (<https://talonvoice.com/docs/reference/globals.actions.html>) | Categorically out of scope for this stack: it needs the hardware plus vendor SDK integration (Tobii), a calibration UI, and — on Wayland — no supported path at all; the vendor's own EULA also forbids storing gaze data for anything but personal use (<https://talonvoice.com/EULA.txt>). Recommend an explicit "won't do" in the backlog rather than a parked task | XL (won't do) | Fatal. Talon itself states Wayland is not planned for Linux (<https://talonvoice.com/docs/reference/official.html>), and there is no compositor-independent gaze API to build on |

How the heavier rows actually land, in short order of operations:

1. `window ops` and `desktop ops` are one PR each: a `kdotool` wrapper with a phrase table, no new
   processes and no new permissions.
2. `mouse lane` comes next: one uinput device, one module, and it unblocks aiming, continuous
   scrolling, and every "click the thing" idea afterwards.
3. `overlay` (grid + help + mode indicator + subtitles) is one window with four render modes; build
   it once, then each feature is a draw function.
4. `element press` is HS-79 → HS-154. Verify the AT-SPI registry and per-toolkit exposure on this
   desktop before writing any UI for it; the whole row depends on that probe.
5. `continuous operation` and `mixed grammar` are the two rows that change the user experience most
   and touch only our audio lanes, so they can proceed in parallel with 1–4.

## Worth stealing (cheap design ideas, no capability cost)

- Anchored wake grammar. `^(wake up)+$` requires silence before and after, and the `+` repetition
  exists because users repeat the phrase while the recognizer times out. Our gate could borrow both
  ideas when it grows a wake phrase (`guide.language.html`, `sleep_mode_wakeup.talon`).
- Tags instead of app lists. One capability flag (`browser`, `terminal`, `editor`) asserted by an app
  file and consumed by generic command files is a clean way to make our `[command.in]` scale past
  hand-written per-app blocks.
- Generated spoken forms for arbitrary names. `create_spoken_forms.py` turns app names, contacts and
  websites into sayable tokens with collisions resolved — directly reusable for `focus <app>` over
  KWin captions.
- `… here` suffix on scroll commands: recentre the cursor on the window before scrolling, so wheel
  delivery does not depend on where the pointer happens to be.
- `snap <app> <position>`: let the target window be named in the phrase instead of requiring focus
  first; KWin scripting makes it addressable by `internalId`.
- Repeating a layout command rotates it, and `grid back` / `grid reset` give an undo stack for
  aiming. Cheap recoverability beats more grammar.
- Ordinal repetition (`go up fifth`, `select up third`) buys repeats from the same utterance without
  re-arming the gate; our repeater equivalent would ride on `repeat <n>` in the TOML schema.
- Confirmation as an explicit non-chainable step (`yes I am sure`) for anything destructive — a small
  schema field, high safety value.
- Colour-and-shape mode indicator, plus captions of the last recognised phrase. Users forgive latency
  they can see; our event log already has the data.
- Override-by-specificity: user files override defaults by having a more specific context header, so
  upstream updates never conflict. Our TOML `include` + specificity ordering could copy that.
- Settings as a first-class, per-context table (`key_wait` per app for apps that eat keystrokes,
  scroll amounts, grid numbering) rather than hard-coded constants — that is the mechanism that let
  one community set survive dozens of apps.
- The draft editor pattern: dictate into a modal buffer, edit there, then insert. It removes the whole
  class of "my dictation landed in the wrong window" failures and pairs naturally with our paste
  gate (HS-153).
- `help active` (numbered, context-scoped) is the cheapest onboarding tool in the whole design.

## Not verified / follow-ups

- Key grid: no engine action, no default command, no community file found as of commit `e4ac900`
  (2026-11-23). Treated as `[INFERENCE]`; if the design idea matters, it is our own invention to make.
- Patreon tier prices: not listed on any talonvoice.com page; patreon.com did not render.
- Talon's exact Linux injection mechanism (XTEST vs XSendEvent) is undocumented on the fetched pages;
  marked `[INFERENCE]` above. It does not affect the gap rows, since we replace that lane with
  uinput + KWin scripting anyway.
- The baseline file's "keystrokes via kdotool" line needs correcting against
  `docs/research/wayland-voice-control-feasibility-2026-11-25.md` (row 9) — that is a baseline edit
  for the main agent, not something I changed.
