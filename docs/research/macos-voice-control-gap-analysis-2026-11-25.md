# Apple Voice Control (macOS) — capability catalog, unique features, and gap analysis vs linux-voice-access (KDE Plasma)

Date: 2026-11-25. Baseline: `local://voicectl-current-state.md` (verified 2026-11-25, main @ 57d9d1a —
keys delivered with `xdotool key`, KDE global shortcuts with `kdotool shortcut`, window operations through
KWin scripting). Companion internal docs: `docs/research/windows-voice-access-gap-analysis-2026-11-25.md`
and `docs/research/talon-gap-analysis-2026-11-25.md`; this doc keeps their column shapes so the three read
as one set, and does not repeat their content.

Headline findings, all sourced below:

- Voice Control (VC) is an OS-level accessibility **client of the macOS Accessibility API**. It reaches
  controls through named actions (`AXPress` and friends) on elements that carry a name, a role and a rect —
  the same shape of information AT-SPI2 exposes on Linux. The Linux gap is coverage per toolkit, not the API
  idea. See §Implementation layer.
- VC never dictates a wake word: it is **always listening** after you turn it on ("Voice Control is always
  listening for commands so there's no need to get its attention—just say a command"), and everything after
  the one-time language download runs **on-device, offline**. Both points match what linux-voice-access already does
  with a push-to-talk key; the difference is that Apple's recognition is continuous.
- Apple publishes the *feature* but not the *grammar*: the complete command list exists only inside System
  Settings. The verbatim grammar in §Catalog therefore comes from two community dumps of that window,
  cross-checked against Apple's own pages and against a screenshot of the macOS 27 Commands window.
- **macOS is behind Windows Voice Access on window management.** The documented window grammar is
  "Close window", "Minimise window", "Next app", "Previous app", "Open/Quit/Hide `<application name>`", tabs.
  There is no spoken move, resize, snap, tile or full-screen command — Sequoia/Tahoe window tiling is
  pointer, menu and keyboard only. Our HS-163/164/171 are therefore *beyond* macOS parity, not at it.
- Three things Apple has that neither Windows VA nor Talon has are cheap for us: an **item-names overlay**
  (labels spoken directly, persistent if you want), **near-miss command suggestions** with an audible
  confirmation cue, and a **spoken repetition command** ("Repeat `<count>` times"). See §Unique-to-macOS.

## §Method

Pages fetched and read (reader mode) on 2026-11-25.

Apple user guide, `https://support.apple.com/guide/mac-help/`:

- `use-voice-control-commands-mh40719/mac` (macOS 27 Golden Gate), `…/15/mac/15` (Sequoia),
  `…/11.0/mac/11.0` (Big Sur, then titled "Control your Mac and apps using Voice Control") — commands,
  overlays, modes, VoiceOver bridge, always-listening statement, `Go to sleep` / `Wake up` wording.
- `turn-voice-control-on-or-off-mchl63d14732/mac` — one-time online download, offline afterwards, two menu-bar
  icon states, Siri as a switch.
- `change-voice-control-settings-spc002/mac` and `…/11.0/mac/11.0` — the settings table, including the Overlay
  option wording in both eras, `Fade overlay after inactivity`, `Improve assistive voice features`, the
  Commands list categories and the per-command checkbox rule.
- `customize-voice-control-mchl9899c8a5/mac` and `enable-disable-create-commands-voice-control-mchl9899c8a5/11.0/mac/11.0`
  — custom command editor (phrase rules, app scope, documented actions), `Make this speakable`,
  import/export/delete-all of custom commands, 2019-era `Run Workflow` action.
- `use-a-custom-vocabulary-mchl3eb7b79a/mac` — 1000-term cap, per-term **recorded pronunciation**, per-language
  lists, text-file import/export, `Add to vocabulary`.
- `item-number-grid-overlays-voice-control-mchl26854b08/11.0/mac/11.0` — number overlay mechanics, the
  `…continuously` commands that write back to the Overlay setting, grid geometry in a figure caption,
  `Click 15`, `Zoom in 11`, drag-by-number.
- `commands-for-dictating-text-on-mac-mh40695/mac` — the full spoken punctuation / typography / formatting /
  capitalisation / math / currency / emoticon / IP tables.
- `use-dictation-mh40584/mac` — standard Dictation as a separate feature, auto-punctuation toggle, blue-underline
  ambiguous-word alternatives, on-device disclosure text, Apple Intelligence on-device dictation model (macOS 27).
- `tile-app-windows-mchlef287e5d/mac` — the five tiling methods; none of them is voice.
- `have-your-mac-speak-text-thats-on-the-screen-mh27448/mac` — Read & Speak: Speak selection, Option-Esc,
  the onscreen controller, announcement speech.
- `use-vocal-shortcuts-mchlf4548bb6/mac`, `accessibility-features-for-speech-mchl6972f04a/mac`,
  `quickly-turn-accessibility-features-on-or-off-mchlp2975/mac`, `turn-on-and-activate-siri-mchlb66b4ad6/mac`
  — Vocal Shortcuts, the speech feature map, Option-Command-F5 / triple-press Touch ID, Siri activation.
- `https://www.apple.com/accessibility/features/?mobility` — Read & Speak product copy; Speak Screen setup is
  listed for iPhone/iPad/Vision Pro only.
- `https://www.apple.com/accessibility/pdf/Voice_Control_Tech_Brief_Sept_2019.pdf` — Apple's own architecture
  brief: on-device processing, endpoint detection that splits dictation from commands, Item Numbers/Item Names/
  Numbered Grid, recorded commands and custom gestures as iOS/iPadOS features, Attention Aware as a TrueDepth
  feature, VC versus Siri.
- `https://support.apple.com/guide/iphone/use-voice-control-iph2c21a3c88/ios` and
  `https://support.apple.com/en-us/118275` — iOS feature set used only to separate Mac from iOS: Flexible Item
  Names (Apple Intelligence), *Continuous Overlay*, *Show Confirmation*, grid drill-down wording, and the iOS
  custom-command actions *Insert text*, *Run Custom Gesture*, *Playback Recorded Commands*, *Run Shortcut*.
- `https://support.apple.com/en-us/121115` — Apple Intelligence availability; verbatim line "Use flexible item
  names with Voice Control commands (English US, UK, Canada, Australia): iPhone, iPad".

Apple developer documentation:

- `https://developer.apple.com/library/archive/documentation/Accessibility/Conceptual/AccessibilityMacOSX/OSXAXmodel.html`
  — the accessibility client/provider model, hierarchy, action semantics, and a worked example of exactly the
  query loop a voice product performs.
- `https://developer.apple.com/documentation/applicationservices/axuielement`,
  `…/1462091-axuielementperformaction`, `…/1462053-axuielementcopyactionnames`,
  `https://developer.apple.com/documentation/appkit/nsaccessibilitycustomaction`,
  `https://developer.apple.com/documentation/accessibility/voice-control`.
- `AXActionConstants.h` from a public SDK mirror
  (`https://raw.githubusercontent.com/alexey-lysiuk/macos-sdk/main/MacOSX26.5.sdk/…/HIServices.framework/…/AXActionConstants.h`)
  — verbatim action strings; Apple's documentation pages render the same constants behind JavaScript.

Community sources, used only where Apple documents nothing (the complete command grammar and the current
Settings wording):

- <https://www.tempertemper.net/blog/voice-control-for-macos-commands-cheatsheet> — a line-by-line copy of the
  macOS 11 Commands window; the most complete verbatim grammar available outside the OS.
- <https://myaccessibility.ai/downloads/Voice%20Control%20for%20macOS%20commands%20cheatsheet.pdf> — the same
  grammar, condensed; agrees with the dump above.
- <https://mcmw.abilitynet.org.uk/how-to-control-your-computer-using-voice-control-in-macos-26-tahoe> — the
  current Settings wording (overlay styles Item Numbers / Item Names / Numbered Grid) and everyday commands.
- <https://suprflow.app/guides/mac-voice-control-commands-list> — confirms there is no published PDF list and
  records the `Go to sleep` → `Stop listening` wording change.
- <https://www.macstories.net/stories/hello-computer-inside-apples-voice-control> — release window
  (macOS Catalina + iOS 13), the Siri-engine lineage, opt-in audio sharing, and user reports of noise sensitivity.
- <https://applevis.com/blog/apple-releases-macos-sierra-10124-watchos-32-tvos-102> — used to rule out
  10.12.4 (2017) as the introduction date.

Figures fetched (16) and visually inspected (11; one asset URL in the archived 2019 page is dead and four
fetched files duplicate another figure). One line each on what the file shows:

1. macOS 27 **Commands window** beside a Notes document: category tree with Basic Navigation expanded and the
   verbatim rows `Show Dock`, `Open Siri`, `Open <application name>`, `Quit <application name>`, `Quit application`,
   `Click <item name>`, `Open Voice Control Tutorial`, `Show commands`, `Show vocabulary`,
   `Search Spotlight for <phrase>`, `Show keyboard`, `Hide keyboard`, `Stop listening`, `Stop listening Mac`,
   `Repeat <count> times`, `Make this speakable`, `Hide <application name>`, `Hide application`, `Next app`,
   `Previous app`, `New item`, `Open document`, `Save document`, `Close window`.
2. macOS 27 **numbers overlay on Mail**: grey pills with white digits 1…56 over every menu-bar menu, toolbar
   button, message row, date, attachment and search field.
3. macOS 27 **numbered grid on Mail**: 7 columns × 4 rows, cells numbered 1–28 with a small pill in each cell,
   thin lines, the grid covering the Dock as well; the menu-bar Voice Control icon is lit.
4. Sequoia-era **drilled-down grid**: a fine grid of cells 1–25 confined to one screen corner, i.e. the grid
   after one drill-in.
5. Big Sur-era **grid over Maps plus the feedback window**: the same 7 × 4, 1–28 geometry, with the floating
   mic tile and its `Sleep` button.
6. Big Sur-era **System Preferences, Accessibility → Voice Control, with item numbers on**: every control in the
   pane is numbered, and the Overlay pop-up reads `Item Numbers`; the pane shows Enable Voice Control, Language,
   Microphone, Overlay, Show hints, Play sound when command is recognized, Commands…, Vocabulary…
7. **Suggested Commands** panel: a small list (`Hide <application name>`, `Quit <application name>`,
   `Open Finder`, `Click Finder`) above the mic tile — the near-miss hint surface.
8. **Menu-bar menu** open: `Voice Control`, `Stop Listening`, `Start Listening`, `Language` (English ✓,
   Spanish (Mexico)), `Microphone` (Automatic ✓, MacBook Pro Microphone), `Voice Control Settings…`, with a
   pill at the top-left of the desktop reading `Minimize window` and the caption "Recognized commands and
   command suggestions".
9. **Voice Control Tutorial** window, lesson "Press keys" (4 of 6): checklist `“Press escape key”` ✓,
   `“Press delete key”` ✓, `“Press return key”` and a drawn keyboard with the matching key highlighted.
10. **Read & Speak controller** over Notes: rate `1×`, skip backward, pause, stop, skip forward,
    Open Accessibility Reader.
11. Duplicate render of the Mail numbers/grid pair (counted once).

## §Catalog

Categories follow the eight groups Apple uses in the Commands window (Basic Navigation, Overlays & Mouse,
Dictation, Text Selection, Text Navigation, Text Editing, Text Deletion, Accessibility) plus the settings and
adjacent features. Commands are quoted; angle brackets are placeholders. Apple's own dumps use British
spellings (`Minimise`, `Capitalise`); US spelling is assumed to work too. `[INFERENCE]`

| Category | Verbatim commands | Mechanics | Source |
| --- | --- | --- | --- |
| Activation | System Settings → Accessibility → Voice Control; Siri: "Turn on Voice Control"; Option-Command-F5 (or triple-press Touch ID) → Accessibility Shortcuts panel | First enable downloads the language files once (internet required); after that everything runs offline. Toggling via Siri or the hardware shortcut needs no wake word, no menu navigation | [mchl63d14732], [mchlp2975], [techbrief] |
| Attention model | (none) — "Voice Control is always listening for commands so there's no need to get its attention—just say a command" | No hotword, no push-to-talk. The recognizer stays up; Apple separates commands from dictation with ML endpoint detection instead of a mode key: "Happy birthday. Tap send." sends only the greeting | [mh40719], [techbrief] |
| Sleep / wake | "Stop listening" / "Start listening"; older releases: "Go to sleep" / "Wake up"; also a `Sleep` / `Wake Up` button in the feedback window and both items in the menu-bar menu | Sleeping stops command and dictation parsing but the process keeps listening — "Start listening" is understood. On iPhone/iPad only, Attention Aware wakes the feature when you look at the screen | [mh40719], [suprflow], [techbrief] |
| Status surfaces | — | Menu-bar icon with two glyphs (not listening / listening); a floating feedback window whose mic tile fluctuates with input level; a pill at the top of the desktop showing the last recognized command or the suggestions; optional earcon ("Play sound when command is recognized") | [mchl63d14732], [spc002] |
| Self-discovery | "Show commands" / "Hide commands"; "Open Voice Control Tutorial"; "Show vocabulary"; "Open Voice Control preferences" | The Commands window is context-dependent — formatting commands appear in a document, not in a file dialog — and is searchable, with a description and example per command. The Tutorial is a 6-lesson interactive drill ("Press keys": say "Press escape key") | [mh40719], [spc002] |
| Near-miss help | "Show hints" (a setting, on by default) | Say something close to a command and a Suggested Commands panel lists the accepted forms: "Start Finder" → `Open Finder`, `Click Finder`. Users are told to repeat with the correct phrase | [mh40719], [spc002] |
| Numbers overlay | "Show numbers"; "Show numbers continuously"; "Hide numbers"; "Click 36"; bare "<number>" | "Numbered next to each item"; **numbers are always shown in menus** without any command; `…continuously` writes the setting (Overlay = Item Numbers) and `Hide numbers` resets it to None. Saying the number performs the chosen verb | [mchl26854b08], [mh40719] |
| Names overlay | "Show names" / "Hide names"; Overlay = Item Names | Prints the element's **accessibility label** beside it; you then say the name ("click New Message"). Not present in the 2019–2021 command list; documented in the current guide and in the current Settings copy | [mh40719], [spc002], [abilitynet] |
| Text numbering | "Show text numbers" / "Hide text numbers" | Progressive overlay inside the text area: each **line** gets a number; select a line (or any range) and each **word** gets one; select one word and each **character** gets one. Then "Delete 3", "Uppercase 3" | [mh40719] |
| Grid overlay | "Show grid" / "Show window grid" / "Hide grid"; "Show grid continuously"; "<number>"; "Click 15"; "Zoom in 11" | The grid is **7 columns × 4 rows, cells numbered 1–28** (Apple's own figure), not 3 × 3. Saying a cell number re-grids inside that cell; you can drill repeatedly; when a region cannot be subdivided further the numbers lose their frames and a bare number performs Click. No letter labels anywhere | [mchl26854b08], [mh40719] |
| Pointer and clicks | "Move cursor left/right/up/down `<count>` pixels"; "Single-click"; "Double-click"; "Triple-click"; "Long press"; "Click and hold mouse"; "Release mouse"; "Choose `<number>`" | Fixed-distance pointer steps plus click verbs that work with a name, a number or a grid cell. There is no continuous 8-direction motion, no speed control and no drag-then-drop-by-motion — drag is expressed by endpoints | [mh40719], [tempertemper] |
| Drag and drop | "Drag `<item name or number>` to `<location name or number>`"; "Start drag `<number>`"; "Drop `<number>`"; "Click and hold `<number>`" | Endpoints may be names, item numbers or grid cells in any combination, so a drag works on an unlabeled target | [mh40719], [mchl26854b08] |
| Element and menu targeting | "Click `<item name>`"; "`<item name>`"; "Press OK"; "Click `<menu name>` menu"; "Click `<menu item name>`"; "Close menu" | Name match against the element's accessibility label. Menus are opened by name and their items are **pre-numbered**, so the second step is a digit. There is no documented partial-match or disambiguation prompt equivalent to VA's "Which one?" | [mh40719], [tempertemper] |
| Apps, windows, tabs | "Open `<application name>`"; "Quit `<application name>`" / "Quit application"; "Hide `<application name>`" / "Hide application"; "Next app"; "Previous app"; "Close window"; "Minimise window"; "New item"; "Open document"; "Save document"; "New tab"; "Close tab"; "Go back"; "Go forward"; "Show Dock"; "Show desktop" is absent | Launch/quit/hide by name, next/previous app, and only two window verbs. **No spoken move, resize, maximize, snap, tile or full-screen command exists**; macOS tiling (drag to edge, Option-drag, green button, Window ▸ Move & Resize, key shortcuts) has no voice entry | [tempertemper], [mchlef287e5d] |
| Scrolling and zoom | "Scroll up"; "Scroll down"; "Scroll to top"; "Scroll to bottom"; "Scroll preview up/down"; "Zoom in"; "Zoom out"; "Zoom in `<number>`"; "Zoom out `<number>`" | Two verbs, no target argument: the scrollable area is whatever is under the pointer or in the focused document. The candidate phrasings "`Scroll the page`" / "`Scroll up in this area`" appear in neither the macOS Commands dump nor the iOS guide text fetched `[INFERENCE]` (absence). `Zoom … <number>` is document/app magnification, not screen zoom | [tempertemper], [mchl26854b08] |
| Not on macOS (iOS-only surfaces) | iOS: "Show Confirmation" ("a visual confirmation appears at the top of the screen"), setting *Continuous Overlay* ("Display numbers, names, or a grid over screen elements"), custom-command actions *Insert text*, *Run Custom Gesture*, *Playback Recorded Commands*, *Run Shortcut*. Never found on any Mac surface: quick-command buttons, "Bring `<item>` to screen front", an onscreen Edit-menu panel, dictation shortcodes | These are the items the assignment flagged as candidates; the Mac grammar is genuinely narrower. `Insert text` is the iOS route for a spoken token that expands to different written text, and its Mac equivalent is a custom command whose action is `Paste Text` — so the capability exists, the shortcode *editor* does not. The Mac discovery surface is the searchable Commands window, not an onscreen menu | [iphonevc], [118275], [tempertemper] |
| System search and utilities | "Search Spotlight for `<phrase>`"; "Search for `<phrase>`"; "Search now"; "Open result"; "Close Spotlight"; "Previous result"; "Next result"; "Scroll preview up/down"; "Show keyboard" / "Hide keyboard"; "Open Siri" / "Close Siri"; "Make this speakable"; "Turn off Voice Control"; "Send that" | Spotlight is driven as a staged flow: open, refine, step through results, open one. `Show keyboard` opens the Accessibility Keyboard. `Make this speakable` opens the custom-command sheet with a sensible action preselected from the current selection | [tempertemper], [mchl9899c8a5] |
| Reading modes | "Dictation mode"; "Spelling mode"; "Command mode"; "Swift mode" | Dictation (default): anything unmatched becomes text. Spelling: character by character, with an in-field glyph and the phonetic alphabet accepted ("Alfa Bravo Charlie" = abc); not available in every language. Command: unmatched speech is **discarded**, with a crossed-out cursor glyph drawn inside the field. Swift mode (macOS 27) writes Swift, handling spacing, operators and medial capitals | [mh40719] |
| Spoken punctuation and symbols | "period" / "point" / "dot" / "full stop"; "comma"; "question mark"; "exclamation mark"; "ellipsis"; "hyphen"; "dash"; "colon"; "semicolon"; "open/close square bracket"; "open parenthesis"; "open brace"; "open angle bracket"; "quote" / "end quote"; "begin single quote"; "apostrophe"; "ampersand"; "asterisk"; "at sign"; "backslash"; "forward slash"; "caret"; "vertical bar"; "underscore"; "hashtag/pound sign"; "percent sign"; "degree sign"; "center dot"; "large center dot"; "equal sign"; "plus sign"; "minus sign"; "multiplication sign"; "greater than sign"; "less than sign"; "dollar sign"; "cent sign"; "euro sign"; "pound sterling sign"; "yen sign"; "copyright sign"; "registered sign"; "trademark sign"; "smiley face"; "frowny face"; "winky face"; "cross-eyed laughing face"; "`<phrase>` emoji" | One deterministic spoken phrase per character or glyph, always available while dictating. The tables in [mh40695] are a complete, user-known vocabulary we can adopt verbatim | [mh40695] |
| Dictation flow control | "new line"; "new paragraph"; "tab key"; "no space on" / "no space off"; "caps on" / "caps off"; "all caps"; "all caps on" / "all caps off"; "numeral"; "roman numeral"; "Press Return key"; "Press Escape key"; "Insert date"; "Type `<phrase>`" | Several of these are **stateful spans**, not one-shots: `no space on` keeps joining words until `no space off`, likewise `caps on`. `numeral` and `roman numeral` reformat only the next phrase. `Type` is the literal escape for words that match a command | [mh40695], [tempertemper] |
| Ambiguity repair | "Correct that" / "Correct `<phrase>`"; click the blue underline | The recognizer keeps alternatives: ambiguous words are underlined in blue and clicking offers the other candidates; `Correct love` opens a list of alternative words **and emoji**. This is self-correction as a UI, not as grammar | [mh40584], [techbrief] |
| Text selection | "Select that"; "Select all"; "Select `<phrase>`"; "Select word / previous word / next word"; "Select `<count>` words"; "Select previous `<count>` characters"; "Select line / sentence / paragraph"; "Extend selection `<count>` words"; "Extend selection back `<count>` characters"; "Deselect that" | Five units (character, word, sentence, paragraph, line), each in bare, previous, next and counted forms, plus grow-the-selection in either direction. `that` = the last dictated stretch | [tempertemper], [techbrief] |
| Text navigation | "Move up/down/left/right"; "Scroll up/down"; "Scroll to top/bottom"; "Move to beginning/end of word / sentence / paragraph / line / selection"; "Move forward/back `<count>` words"; "Move right/left `<count>` characters"; "Move after `<phrase>`"; "Move before `<phrase>`" | Caret placement by unit, by count, or by literal-string search — the last two need real text access, not keystrokes | [tempertemper] |
| Text editing and formatting | "Replace `<x>` with `<y>`"; "Insert `<x>` after/before `<y>`"; "Undo that"; "Redo that"; "Cut that"; "Copy that"; "Paste that"; "Capitalise / Lowercase / Uppercase that \| `<phrase>`"; "Bold / Italicise / Underline that \| `<phrase>`"; "Go to previous field"; "Go to next field"; "Find the next `<phrase>`"; "Find next" | Each formatting verb has `… that`, `… this` and `… selection` phrasings. `Undo that` drives the **application's** undo stack. There is no spoken font, size or colour command | [tempertemper], [spc002] |
| Text deletion | "Delete that"; "Delete all"; "Delete `<phrase>`"; "Delete word / previous word / next word"; "Delete `<count>` words"; "Delete previous `<count>` characters"; "Delete paragraph / line / sentence" | Same unit-and-count grid as selection, applied as delete, both directions | [tempertemper] |
| Custom vocabulary | Settings → Vocabulary; "Add to vocabulary" (with a word selected) | Up to **1000 terms per language**, entered as text and then **spoken once so the system records your pronunciation** (recording needs Dictation enabled; you can save unrecorded and do it later from a control-click menu; recorded terms carry a speaker glyph). Plain-text import (one term per line), export with format+language, delete one or all | [mchl3eb7b79a] |
| Custom commands | Settings → Commands → +; "Make this speakable"; "Create command" | Phrase rules are explicit: two or more words, no single-syllable names ("Make text smaller", not "Smaller"), no proper names or near-duplicates, and a warning icon when a name collides. Scope is **any app or one specific app**. Documented actions: `Paste Text`, `Press Keyboard Shortcut`, `Run Shortcut` (and `Run Workflow` for Automator in the 2019–2021 UI). Import/export as one file; Delete All Custom Commands | [mchl9899c8a5] |
| Command scoping | per-command checkboxes in the Commands window | "Voice Control listens only for selected commands" — every built-in verb can be switched off individually, which is the sanctioned way to stop a phrase firing in one app | [spc002], [mchl9899c8a5] |
| Screen-reader bridge | "VoiceOver rotor"; "VoiceOver read all"; "VoiceOver select first item"; "VoiceOver show Item Chooser" | VC is also a command layer over the screen reader; the commands live in the Accessibility category. Apple suggests headphones so VC hears only you | [mh40719] |
| Trained non-speech trigger (adjacent) | Vocal Shortcuts: any word or sound you train, mapped to an action or a Siri Request | Aimed at "moderate to severe atypical speech". Apple silicon only, "Audio is processed on device", and an **orange dot on the Control Center icon** marks that this listener is live | [vocal] |
| Speech out (adjacent) | Read & Speak: "Speak selection" on Option-Esc; Edit ▸ Speech ▸ Start/Stop Speaking; "Speak announcements" | The reverse direction on Mac is selection speech, not whole-screen speech (Speak Screen stays iPhone/iPad/Vision). Optional word/sentence highlighting in chosen colours and a transport controller with rate and skip | [mh27448], [mobility] |

## §Implementation layer — how Voice Control reaches the UI, and what maps to AT-SPI

### The client side

Voice Control is an **accessibility client**, the same class of program as VoiceOver or Accerciser. Apple's
Accessibility Programming Guide states the model exactly: "To be accessible, an app must provide information to
the accessibility client about its user interface and capabilities", through three mechanisms — informational
properties, **action methods** that "simulate button presses, mouse clicks and selections", and notifications
([axmodel]).

The hierarchy it walks is the one we would walk on Linux: "the accessible elements representing the menu bar and
windows in an app are children of the application-level accessible element… an accessibility client might query
the systemwide accessible element to find out which running app has keyboard focus". Elements that are pure
implementation detail set `accessibilityElement` false and disappear from the tree — which is also why an app
that over-flattens its tree has nothing left to click.

Apple then describes, in a numbered example, the precise loop a spoken command runs:

> The screen reader sends a message to the app's accessible element, asking for a reference to the menu bar
> accessible element. It then queries the menu bar for a list of its children and queries each child for its
> title… Finally, the screen reader tells the Preferences menu item to perform the press action.
> — [axmodel]

That is "Click File menu" → open → "Click 6" implemented as tree walk + action call, with no pixel involved.
The guide also states the design rule that makes the whole scheme tractable: "actions correspond to things a
user can do with a single mouse click… the accessible element representing a button supports the press action".

### The action surface is small and named

From `AXActionConstants.h` ([axheader]) — the complete set, verbatim strings: `AXPress` ("Simulate clicking the
UIElement, such as a button"), `AXIncrement`, `AXDecrement`, `AXConfirm` ("Simulate pressing Return in the
UIElement, such as a text field"), `AXCancel`, `AXShowAlternateUI` / `AXShowDefaultUI` ("often used to trigger
the same change that would occur on a mouse hover"), `AXRaise`, `AXShowMenu`, and the obsolete `AXPick` ("Select
the UIElement, such as a menu item"). The header comment adds the scroll-bar case: "A scroll bar has several
actions: page up, page down, up one line, down one line" — i.e. scrolling can be an element action, not a wheel
emulation. The client APIs are `AXUIElementCopyActionNames` (what can I do here) and
`AXUIElementPerformAction` (do it).

Apps that need to expose more than a click add **custom actions**: `NSAccessibilityCustomAction(name:handler:)`
added to an element's `accessibilityCustomActions`, and "Assistive apps display custom actions in response to
specific user cues" ([nscustom]). The action carries a *localized name*, so a voice product can match a spoken
verb against the actions an element offers — a capability Apple exposes and both Windows VA and Talon leave
unused in their documented command sets.

### Who must opt in, and where the tree lies

Standard AppKit controls are already exposed ("much of the work has been done for you"), custom-drawn views are
not. For the web stack the gate is explicit and inverted compared with Linux:

> Mac OS X: Chromium turns on or off accessibility support based on whether it sees a client, such as VoiceOver,
> has set the `AXEnhancedUserInterface` attribute on the main application window.
> Override: `--force-renderer-accessibility`, or `chrome://accessibility` — [chromium]

Chromium's Mac support is listed as "NSAccessibility (complete)", and Electron only exposes a manual switch
(`app.setAccessibilitySupportEnabled`) on macOS and Windows ([electron]). Practically: on macOS, launching
Voice Control makes Chrome/Electron build their tree; on our desktop, Chromium and Electron need the flag or an
AT-SPI-triggered enablement and coverage varies — exactly the HS-79/HS-154.2 assumption.

### Names, values and text

Names come from the element's label (`NSAccessibility` informational properties; the docs note that overriding
only the getter tells the client the property is read-only, while overriding the setter "tells the accessibility
client that it also has write access"). Write access to value and selection is what makes "Replace cat with
dog", "Select previous word" and dictation into a field work without keystrokes; the menu bar being part of every
app's tree is why "Click `<menu name>` menu" works even inside Electron, whose chrome is native AppKit.

Apple documents no keyboard or pointer injection path for Voice Control. `[INFERENCE]` Text and selection
edits go through accessibility value/selection mutation; synthetic events (CGEvents / XTEST-style) are needed
only for `Press Keyboard Shortcut` custom commands and for the grid and `Move cursor … pixels` commands, which
Apple describes as coordinate aiming.

### AT-SPI2 parity, row by row

| macOS Accessibility API | AT-SPI2 equivalent (Linux) | Delta that matters for us |
| --- | --- | --- |
| Systemwide element → app element → window / menu bar → children | `AtspiDesktop` → `AtspiAccessible` apps → windows → widgets ([atspiarch]) | Same shape. The desktop root is available on the a11y bus; whether each app is *on* the bus is the open question (HS-79) |
| `AXUIElementCopyActionNames` + `AXUIElementPerformAction` (`AXPress`, `AXShowMenu`, `AXIncrement`…) | `org.a11y.atspi.Action` — `getNActions`, `getName(i)`, `doAction(i)` ([atspi:Action]) | Direct match, and AT-SPI gives the action *name* too, which Apple's C API exposes as the action string. Phrase → action-name matching is available to us for free |
| Element name / role / value / help (`NSAccessibility` properties) | `getAccessibleName()`, `getRole()`, `getRelation(LABELLED_BY)`, value interface | Direct match. Name quality is the failure mode on both platforms |
| `AXFrame` / `AXPosition`, `AXSize` | `org.a11y.atspi.Component.getExtents(DESKTOP)`, `grabFocus()` ([atspi:Component]) | Direct match; the only real risk is rects reported as (0,0) or stale |
| Menu bar and menu items as elements, pre-numbered by Voice Control | `ROLE_MENU_BAR` / `ROLE_MENU_ITEM` under each app | Direct match — so "click File menu" then a digit is implementable without a grid |
| Text read/write: value, selected text, insertion point | `org.a11y.atspi.Text` (`getTextContents`, caret/offset/attribute queries) ([atspi:Text]) | Parity for reading and caret placement; unit-level *editing* is easier with keystrokes, as the Windows doc's G4 says |
| Hover-only affordances via `AXShowAlternateUI` | no standard equivalent | Skip; menus and visible buttons cover our cases |
| App-side custom actions (`NSAccessibilityCustomAction`) | AT-SPI action names on the element | We can *consume* them now; nothing to implement on our side |
| AT client auto-detection by providers (`AXEnhancedUserInterface`) | toolkit bridges: GTK via atk-bridge, Qt/GTK4/WebKit talk D-Bus directly ([atspiarch]) | Different failure mode: macOS auto-enables Chromium when a client shows up; on Linux the app may stay silent until the bridge is present. Our probes must say so per app |
| VoiceOver/VC coexistence | Orca + linux-voice-access | No OS bridge needed; both are AT-SPI clients. Orca speech remains out of scope, as in the Windows doc (G10) |

**Parity answer.** Conceptually the two stacks are the same design — a tree of named, roled, rect-bearing
elements with a small set of named actions — so every Apple mechanic in §Catalog that is built on tree walk +
action + rect can be rebuilt on AT-SPI2 with pyatspi, and the numbered/name overlay (HS-154.2, HS-172) is the
same program with different bus calls. Two deltas decide the plan, not the API: **coverage is not guaranteed on
Linux** (no platform obligation like AppKit's default tree, and Chromium/Electron may be silent), and Apple's
progressive *text* overlay needs per-character extents, which AT-SPI `Text` can answer but only for apps that
expose text at all. AT-SPI is not behind macOS here; the desktop around it is.

## §Gap table vs the linux-voice-access baseline

Baseline: 11 commands / 15 phrases; keys via `xdotool` (X11), KDE shortcuts via `kdotool`; no mouse, no element
targeting, no window operations; raw dictation output; push-to-talk activation only.

| Gap | What macOS Voice Control does (verbatim) | Closing it on KDE Plasma — mechanism and card | Cost | X11 / Wayland risk |
| --- | --- | --- | --- | --- |
| M1 Element targeting by name and number | "Click `<item name>`", "Click 36", "Show numbers", "Show names", menus pre-numbered | Exactly HS-172 + HS-154.2: AT-SPI walk of the focused window, name match, `Action.doAction(i)`, rects from `Component.getExtents`. macOS adds one free win: the menu bar is in the tree, so menu flows need no overlay | M (already sized) | Low for `doAction`; overlay rects are the Wayland caveat |
| M2 Always-on names overlay | "Show names", Overlay = Item Names, "Hide names" | Same overlay code as M1, rendering `getAccessibleName()` instead of an index, plus a persistent mode. No new card; extend HS-154.2 | S on top of M1 | As above |
| M3 Grid aiming | "Show grid", "Show window grid", 7 × 4 with drill-down, "Click 15", "Drag 4 to 9" | HS-154.2's grid sibling: layer-shell overlay + uinput warps (`ABS_X/ABS_Y`) | M | Medium: overlay + absolute warp is the split point between X11 and Wayland |
| M4 Grid geometry choice | 7 × 4 = 28 cells per look, vs VA/Talon 3 × 3 = 9 | Make the subdivision an `[exec]` knob (`grid_cols`, `grid_rows`); one integer pair in the grid module | S | None (logic only) |
| M5 Pointer and drag verbs | "Move cursor right 5 pixels", "Single-click", "Long press", "Click and hold mouse", "Release mouse", "Start drag 12", "Drop 20" | One uinput mouse device (`REL_*`, `ABS_*`, `BTN_*`, `REL_WHEEL_HI_RES`) as in the Talon doc's mouse row | M | Medium (uinput needs the udev/group door we already opened for PTT) |
| M6 Window lifecycle | only "Close window", "Minimise window", "Next app", "Previous app", "Hide `<app>`" | **Already beyond macOS**: HS-163 (kdotool `windowclose/windowminimize/windowstate` + one `kwinscript` call for `setMaximize`), HS-171 (`windowFocus` by caption match) | S–M | Low inside Plasma |
| M7 Tiling and snapping | **no voice tiling at all** on macOS | HS-164 (KWin tiling shortcuts via `kdotool shortcut`, geometry arithmetic where shortcuts fall short) keeps its scope; nothing to copy from Apple | M | Low |
| M8 Modes and in-field state | "Dictation mode" / "Command mode" / "Spelling mode", each with a glyph drawn *inside* the text field; Command mode discards unmatched speech | HS-77.4 (tray + Super+V cycle) plus one addition worth stealing: show the current mode at the caret as well as in the tray, which needs no focus-role detection (OSD at pointer/caret position) | S–M | Low |
| M9 Spoken punctuation, symbols, case, spelling | the [mh40695] tables verbatim, `no space on/off`, `caps on/off`, `numeral`, `roman numeral`, `tab key`, `<phrase> emoji`, Spelling mode with the phonetic alphabet | HS-167 with Apple's table as the phrase map (and its stateful spans modelled as open/close tokens, not per-word rules); Spelling mode = a held dictation mode whose decoder path is letters + phonetic-alphabet table | S–M | None |
| M10 Editing grammar with units and counts | "Select previous 3 words", "Delete next word", "Extend selection back 4 characters", "Move to end of line", "Undo that", "Bold that" | HS-166's chord macros **plus the counted forms**: a count is a chord repeat, so it is macro-safe. Only "Move before `<phrase>`" and literal ranges need [atspi:Text] | S–M | Low (keys move to uinput under HS-162) |
| M11 Correction without grammar | blue-underlined ambiguous words, "Correct `<phrase>`" listing alternatives **and emoji** | Needs N-best from the dictation model; Parakeet TDT exposes a single hypothesis. Cheap partial: keep the last inserted string (HS-168's history) and offer `Correct that` as a 3-option OSD from the Vosk lattice or a small local re-rank | M–L | None |
| M12 Custom commands | `Paste Text`, `Press Keyboard Shortcut`, `Run Shortcut`, per-app scope, collision warning, import/export | Our TOML is already stronger (sha256-audited, per-app `[command.in]`, git review). What to copy is authoring ergonomics, not the editor: phrase-collision check at load, and a `linux-voice-access learn` capture step for `Make this speakable` | S | None |
| M13 Per-command suppression | per-command checkboxes; "Voice Control listens only for selected commands" | A `disable: [...]` list in the command map, global and per-app, so one chatty phrase can be muted in one app without deleting it | S | None |
| M14 Repetition | "Repeat `<count>` times" | A `repeat: <n>` field on any map entry (pairs with HS-169's `steps` and `wait_ms`) | S | None |
| M15 Near-miss feedback | `Show hints`: "Start Finder" → a list of accepted forms on screen | Fold into HS-155: when the gate misses but k candidates exist, render them (that OSD *is* the feature); pair with M16's earcon so it works with eyes elsewhere | S–M | Low (same overlay as M2) |
| M16 Confirmation feedback | last-command pill at the top of the desktop; `Play sound when command is recognized` | Two lines of work: an OSD line with the matched phrase and the target app, and a short earcon through the existing audio path. Turns "it didn't do anything" into a diagnosable state | S | Low |
| M17 Trained non-speech trigger | Vocal Shortcuts (any trained sound → action, on-device, visible mic state) | A NEW capability, not a re-scope: an always-on micro-lane running a user-trained keyword/openWakeWord-class model, firing map entries. Our PTT stays the default | L | None (audio domain) |
| M18 Vocabulary that learns your pronunciation | 1000 terms, **recorded per-term audio**, `Add to vocabulary` | Our engines cannot be pronunciation-biased. Realistic version: a fuzzy "sounds-like" table per term (metaphone/phoneme edit distance) applied in the gate, plus a spoken `add to vocabulary` that writes it | M | None |
| M19 On-demand language models | one-time download per language, then offline; per-language commands and vocabulary | Ship the models outside the repo/package and download on first use, keyed by language, exactly as Apple does; keeps the image small and the privacy rule intact | S | None |

## §Unique-to-macOS findings

"Unique" is judged against both siblings: Windows Voice Access (VA) and Talon. Cost is ours: S ≤ a day,
M ≈ a week, L = multi-week, XL = platform work.

| macOS mechanic (verbatim) | Exact mechanics | Unique? | Verdict for linux-voice-access |
| --- | --- | --- | --- |
| Names overlay: "Show names" / "Hide names", Overlay = Item Names | The accessibility label of every actionable element is drawn beside it and becomes a spoken handle | vs VA **yes** (VA labels with numbers only); vs Talon **no** (`show names` exists) | **GOOD-ADD** — same overlay as HS-154.2 rendering `getAccessibleName()`; M (inside HS-154.2's scope) |
| Persistent overlay + "Fade overlay after inactivity" with a *Fade by* slider | Overlay survives across apps and windows; after idle it dims by a set amount instead of vanishing. iOS names the setting *Continuous Overlay* ("Display numbers, names, or a grid over screen elements"), which is the behaviour we should copy | **Yes** — VA's labels auto-dismiss on any physical input; Talon's labels are session-scoped | **GOOD-ADD** — a `[overlay] persist`, `fade_after_s`, `fade_alpha` triple in a layer-shell surface; S |
| "Show text numbers": lines → words → characters | Numbering follows the selection: line numbers, then word numbers inside a selected range, then character numbers inside a selected word | **Yes** — neither VA nor Talon numbers text this way | **NICE** — needs `org.a11y.atspi.Text` character extents ([atspi:Text]); L→XL, and only worth it if HS-79 shows good text coverage. Ship the line-number-only subset if it lands cheap |
| Grid geometry: 7 × 4 = 28 cells, unframed leaf ⇒ bare number = Click | More targets per glance than 3 × 3; the leaf convention removes one utterance at the end of a drill | Partly — drill-down is common (VA, Talon), the geometry and the leaf cue are Apple's | **GOOD-ADD** — `grid_cols`/`grid_rows` in `[exec]` + the unframed-leaf rule in the drill state machine; S |
| Near-miss suggestions: "Show hints" | A near-miss ("Start Finder") raises a *Suggested Commands* panel with the accepted forms; the user repeats | **Yes** — VA's "What can I say" lists everything; Talon has no fuzzy lane | **GOOD-ADD** — this is HS-155's missing half: show the top-k candidates, don't only pick one; S–M |
| Confirmation pair: last-command pill at top of desktop + "Play sound when command is recognized" | Every recognized command is echoed visually and, optionally, as an earcon | Half-unique: VA shows the heard phrase in its bar; an earcon is Apple's | **GOOD-ADD** — one OSD line (phrase + target app, from the log we already write) + one short sample; S |
| "Repeat `<count>` times" | Repeats the previous command N times as its own utterance | Not unique (Talon `repeat that <n> times`; VA embeds counts per command) | **GOOD-ADD** — `repeat: n` in the map schema, composable with HS-169 `steps`; S |
| Per-command checkboxes: "Voice Control listens only for selected commands" | Any built-in verb can be disabled, individually | Semi — VA toggles only user shortcuts | **GOOD-ADD** — `disable = [...]` global and per-app in the map; S |
| Custom-command authoring rules: ≥2 words, no single syllable, no near-duplicates, **collision warning icon** | The editor refuses to let two phrases sound alike silently | Semi — VA has groups but documents no collision check | **GOOD-ADD (small)** — a load-time near-duplicate report across the whole map (our gate is exact-match, so collisions are silent today); S |
| "Make this speakable" / "Create command" | Select an item, say the phrase, and the command sheet opens with app scope and action pre-filled | **Yes** | **NICE** — a `linux-voice-access learn "<phrase>"` CLI/tray step that reads the focused app from the log and appends a staged map entry for review; S–M |
| Action primitive `Run Shortcut` (and formerly `Run Workflow`) | A spoken phrase hands off to the system automation engine, so one phrase can drive a multi-step recipe | Semi — VA covers open-url/file/app + keys; Talon reaches for Python | **NICE** — our `steps` (HS-169) covers it; the idea worth keeping is exposing D-Bus/KWin-script recipes as named actions in the map, no new engine |
| Custom vocabulary with **recorded pronunciation** (1000 terms, per language, plain-text import/export) | You say the term once; the recognizer keeps your audio for it | Semi — VA has custom vocabulary, without per-term audio | **NICE** — we cannot bias Vosk/Parakeet; implement a per-term *sounds-like* table (phoneme/metaphone distance) fed by a spoken `add to vocabulary`; M |
| Vocal Shortcuts: a trained word **or any sound** → an action, "Audio is processed on device", orange dot on the mic icon | User trains one utterance (repeat it a few times); the action fires whenever it is heard, with a visible always-listening state | **Yes** — Talon's `pop`/dental click are fixed, not trained; VA has no equivalent | **GOOD-ADD** — NEW card: always-on hotword micro-lane (openWakeWord-class, user-trained, local), gated so it cannot fire mid-PTT; L |
| Mode glyph **inside** the text field (crossed-out cursor for Command mode, letter glyph for Spelling mode) | The mode is drawn where the typing will land, not only in a system UI | **Yes** — VA shows mode in its bar; Talon uses a menu-bar/tray glyph | **GOOD-ADD** — HS-77.4 should also draw the mode at the caret/pointer; it costs nothing and answers "will my words type?" where the user is looking; S |
| Endpoint detection across one utterance: "Happy birthday. Tap send." | One stream, mixed commands and dictation, split by an ML endpoint model rather than by a mode key | Not unique — Talon chains commands in one utterance and falls through to text | **NICE** — design confirmation for the routing change the Talon doc calls "mixed grammar": run the gate on the stream, hand the remainder to Parakeet instead of dropping it |
| Domain mode: "Swift mode" ("Pronounce the code just as you'd read it out loud… handles formatting automatically") | A dictation mode per content domain with its own formatting rules | vs VA **yes**; vs Talon **no** (formatters + `raw_prose`) | **NICE** — a code dictation mode on top of HS-167's post-processing (symbol words, `camelCase`, `snake_case`); S–M |
| Fully on-device, offline after a one-time per-language download; opt-in anonymous sharing ("Improve assistive voice features") | Language packs downloaded on demand; the feature works with no network at all | Not unique — VA is on-device too, and local-only is our baseline | **NICE** — copy the *packaging*: per-language model fetch on first use; S |
| Attention Aware (wake when you look at the screen) | TrueDepth gaze gates the listener | **Not on macOS** — iPhone/iPad only ([techbrief]) | **SKIP** — no Mac implementation, and no compositor-independent gaze API on Linux |
| Flexible item names with Apple Intelligence ("Tap the blue button at the bottom") | Natural-language description resolves to an element instead of an exact label | **Not on macOS** — "Use flexible item names with Voice Control commands (English US, UK, Canada, Australia): iPhone, iPad" ([121115]) | **WATCH** — this will become the expected UX; our HS-172 name matching should keep a slot for a later embedding/LLM re-ranker, offline |
| "Speak selection" / Read & Speak controller (Option-Esc) | TTS of the selection or window text with highlighting and a transport controller | Not unique — VA has Narrator, Orca covers Linux | **SKIP** — same reasoning as the Windows doc's G10 row; speech output is Orca's job |
| "Background noise handling" (candidate) | Nothing is documented: no beam-forming, no noise gate, no confidence UX. Apple's advice is headphones when VoiceOver runs; users report noise degrades accuracy ([macstories]) | n/a | **SKIP** — nothing to copy; our denoise work (HS-76.11 / HS-76.17) is ahead of Apple here |
| Command history / "undo that" (candidate) | `Undo that` / `Redo that` drive the **app's** undo stack; there is no voice-command history list, only the last-command pill | Not unique | **SKIP** as a separate feature; the pill (row 6) is the useful half |

## §Vocabulary and format harvest

Phrases worth adding that the Windows doc's harvest does **not** already contain (Apple's wording, because it
is shorter and already user-known). Keys/actions as in `commands.toml`.

| Spoken phrase | Target |
| --- | --- |
| "start listening" / "stop listening" | mic-lane armed state (prefer these over the VA-flavoured "linux-voice-access wake up"; both can be aliases) |
| "command mode" / "dictation mode" / "spelling mode" | mode cycle (HS-77.4) — three named targets instead of a blind cycle |
| "show names" / "hide names" | name overlay (extends the harvested `show numbers` pair) |
| "show text numbers" / "hide text numbers" | in-text numbering, if the `Text` interface probe passes |
| "show window grid" | grid over the active window only (clip rects to the focused window) |
| "show commands" / "hide commands" | render the phrases active for the focused app into the overlay (the Talon doc's `help active`) |
| "repeat `<n>` times" | re-fire the last matched entry |
| "next app" / "previous app" | `kdotool` focus next/previous, or Meta+Tab via `kdotool shortcut` |
| "click `<menu>` menu" / "click `<menu item>`" / "close menu" | AT-SPI menu-bar path (M1); `close menu` = Escape alias distinct from `dismiss` |
| "go to next field" / "go to previous field" | Tab / Shift+Tab |
| "new tab" / "close tab" | Ctrl+T / Ctrl+W (app-scoped via `[command.in]`) |
| "search for `<phrase>`" / "open result" / "close search" | KRunner, then numbered results (G9 of the Windows doc) |
| "show dock" | alias to our existing "show overview" |
| "insert date" | dictation-lane date token expansion |
| "press return key" / "press escape key" | Return / Escape (worded aliases users already say) |
| "type `<phrase>`" | literal escape: send the rest of the utterance to the dictation lane verbatim |
| "correct that" | show the 3-candidate OSD (M11), not an app undo |
| "send that" | the focused app's send chord (app-scoped) |
| "zoom in" / "zoom out" | Ctrl++ / Ctrl+- (app zoom), *not* screen magnification |
| "make this speakable" | `linux-voice-access learn` staged entry for review |
| "add to vocabulary" | append the selection to the per-term sounds-like table |

Format and interaction patterns worth copying beyond wording:

- Adopt Apple's dictation phrase table wholesale, including the **stateful** pairs `no space on/off` and
  `caps on/off` (an open/close token in the post-processing pass, not a per-word rule) and the one-shot
  reformaters `numeral`, `roman numeral`.
- Aliasing convention `verb that` / `verb this` / `verb selection` — three phrases, one action, near-zero cost.
- Context-scoped command list: render only the entries valid for the focused app (our `[command.in]` already
  knows this), which is also the cheapest onboarding surface.
- Authoring-time diagnostics: phrase-collision report and a "two words, not one syllable" lint for map entries.
- Flat-file import/export of commands and vocabulary is the workflow our sha-audited TOML + git already gives
  us — the takeaway is that Apple's users ask for it; keep the export path first-class.
- The **phonetic alphabet as letters**: accept "Alfa Bravo Charlie" (Apple) alongside "alpha bravo charlie"
  (NATO/VA) in spelling mode — accept both spellings in the table.
- Feedback convention: an earcon for "recognized", a visual echo of the phrase, and a *distinct* cue for
  "recognized but suppressed" (Command mode), so silence is never ambiguous.

## §Not verified

- The macOS release that added `Show names`: absent from the 2020 macOS 11 command dump, present in the current
  guide and in current Settings copy ⇒ introduced between 2021 and 2023. `[INFERENCE]`
- The full action list in the custom-command editor beyond `Paste Text`, `Press Keyboard Shortcut`,
  `Run Shortcut`, `Run Workflow`: Apple documents examples ("For example:"), not the menu. `[INFERENCE]`
- `Zoom in` / `Zoom out` with a number ("Zoom in 11") is read as document/app zoom here; whether it can drive
  screen magnification is not stated. `[INFERENCE]`
- Voice Control's text-insertion and keystroke path is undocumented; only the accessibility-based route is
  sourced. `[INFERENCE]`
- Dictation shortcodes (spoken token → written replacement): no macOS page found; the documented Mac routes are
  a custom command with `Paste Text` (Apple's own example is "insert home address") and ordinary keyboard text
  replacements. `[INFERENCE]` (absence)
- US spellings for the dumped British forms (`Minimise`, `Capitalise`, `Italicise`). `[INFERENCE]`
- The complete current command set: only System Settings has it; §Catalog reflects a 2020 dump plus a macOS 27
  screenshot of the same window, so newer rows (e.g. `Turn up volume`, `Take screenshot`) may exist unlisted.
- Whether Plasma's panel/tray expose an AT-SPI tree at all (carried from the Windows doc; still HS-79's job).

## §Sources

Apple user guide (all `https://support.apple.com/guide/mac-help/`): [mh40719] · [mchl63d14732] · [spc002] ·
[mchl9899c8a5] · [mchl3eb7b79a] · [mchl26854b08] · [mh40695] · [mh40584] · [mchlef287e5d] · [mh27448] ·
[vocal] · [speechfeatures] · [mchlp2975] · [siri] · [mobility].
Apple elsewhere: [techbrief] · [iphonevc] · [118275] · [121115] · [applefeatures].
Apple developer docs: [axmodel] · [axelem] · [axperform] · [axcopynames] · [nscustom] · [vcdev] · [axheader]
(SDK mirror of `AXActionConstants.h`).
Community, where Apple is silent: [tempertemper] · [mymac] · [abilitynet] · [suprflow] · [macstories] ·
[applevis].
Linux / KDE plumbing cited in the gap table: [atspiarch] · [atspi:Action] · [atspi:Text] · [atspi:Component] ·
[chromium] · [electron] · [kdotool] · [kwinwindow] · [kwinws] · [uinput].

Link definitions:

[mh40719]: https://support.apple.com/guide/mac-help/use-voice-control-commands-mh40719/mac
[mchl63d14732]: https://support.apple.com/guide/mac-help/turn-voice-control-on-or-off-mchl63d14732/mac
[spc002]: https://support.apple.com/guide/mac-help/change-voice-control-settings-spc002/mac
[mchl9899c8a5]: https://support.apple.com/guide/mac-help/customize-voice-control-mchl9899c8a5/mac
[mchl3eb7b79a]: https://support.apple.com/guide/mac-help/use-a-custom-vocabulary-mchl3eb7b79a/mac
[mchl26854b08]: https://support.apple.com/guide/mac-help/item-number-grid-overlays-voice-control-mchl26854b08/11.0/mac/11.0
[mh40695]: https://support.apple.com/guide/mac-help/commands-for-dictating-text-on-mac-mh40695/mac
[mh40584]: https://support.apple.com/guide/mac-help/use-dictation-mh40584/mac
[mchlef287e5d]: https://support.apple.com/guide/mac-help/tile-app-windows-mchlef287e5d/mac
[mh27448]: https://support.apple.com/guide/mac-help/have-your-mac-speak-text-thats-on-the-screen-mh27448/mac
[vocal]: https://support.apple.com/guide/mac-help/use-vocal-shortcuts-mchlf4548bb6/mac
[speechfeatures]: https://support.apple.com/guide/mac-help/accessibility-features-for-speech-mchl6972f04a/mac
[mchlp2975]: https://support.apple.com/guide/mac-help/quickly-turn-accessibility-features-on-or-off-mchlp2975/mac
[siri]: https://support.apple.com/guide/mac-help/turn-on-and-activate-siri-mchlb66b4ad6/mac
[mobility]: https://www.apple.com/accessibility/features/?mobility
[techbrief]: https://www.apple.com/accessibility/pdf/Voice_Control_Tech_Brief_Sept_2019.pdf
[iphonevc]: https://support.apple.com/guide/iphone/use-voice-control-iph2c21a3c88/ios
[118275]: https://support.apple.com/en-us/118275
[121115]: https://support.apple.com/en-us/121115
[applefeatures]: https://www.apple.com/accessibility/features/
[axmodel]: https://developer.apple.com/library/archive/documentation/Accessibility/Conceptual/AccessibilityMacOSX/OSXAXmodel.html
[axelem]: https://developer.apple.com/documentation/applicationservices/axuielement
[axperform]: https://developer.apple.com/documentation/applicationservices/1462091-axuielementperformaction
[axcopynames]: https://developer.apple.com/documentation/applicationservices/1462053-axuielementcopyactionnames
[nscustom]: https://developer.apple.com/documentation/appkit/nsaccessibilitycustomaction
[vcdev]: https://developer.apple.com/documentation/accessibility/voice-control
[axheader]: https://raw.githubusercontent.com/alexey-lysiuk/macos-sdk/main/MacOSX26.5.sdk/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/HIServices.framework/Versions/A/Headers/AXActionConstants.h
[tempertemper]: https://www.tempertemper.net/blog/voice-control-for-macos-commands-cheatsheet
[mymac]: https://myaccessibility.ai/downloads/Voice%20Control%20for%20macOS%20commands%20cheatsheet.pdf
[abilitynet]: https://mcmw.abilitynet.org.uk/how-to-control-your-computer-using-voice-control-in-macos-26-tahoe
[suprflow]: https://suprflow.app/guides/mac-voice-control-commands-list
[macstories]: https://www.macstories.net/stories/hello-computer-inside-apples-voice-control/
[applevis]: https://applevis.com/blog/apple-releases-macos-sierra-10124-watchos-32-tvos-102
[atspiarch]: https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/architecture.html
[atspi:Action]: https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/doc-org.a11y.atspi.Action.html
[atspi:Text]: https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/doc-org.a11y.atspi.Text.html
[atspi:Component]: https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/doc-org.a11y.atspi.Component.html
[chromium]: https://www.chromium.org/developers/design-documents/accessibility/
[electron]: https://www.electronjs.org/docs/latest/api/app
[kdotool]: https://github.com/jinliu/kdotool
[kwinwindow]: https://api.kde.org/qml-org-kde-kwin-window.html
[kwinws]: https://api.kde.org/qml-org-kde-kwin-workspace.html
[uinput]: https://www.kernel.org/doc/html/latest/input/uinput.html



