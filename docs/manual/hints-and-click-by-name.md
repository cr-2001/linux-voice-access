# Clicking Things by Name and by Number

These commands work on the buttons, menu items, links and fields inside the window you
are using. The full phrase list is in the [command reference](commands.md).

## How the daemon sees a window

The app publishes its own interface tree on the Linux accessibility bus (AT-SPI). The
daemon walks that tree for the focused app, matches the words you said against the
element names, and fires the element's own action. The daemon uses no coordinates and
no per-app key table, which is why named clicking works on both stacks.

## Name a thing

`click save as` fires the element named "save as". `focus on url bar` moves your
typing to the field named "url bar" instead of pressing anything. The daemon matches
the words after the verb against the app's own names.

Each of these phrases walks the tree again at the moment you speak, so it answers from
the window as it is then. The walk has a per-utterance budget of 1500 elements in 1.5
seconds, 3.0 seconds once it is inside a document, so a very large page can answer
with fewer elements than it has.

The daemon reads one window at a time. For an app with several windows it picks the
one whose title matches the window in front. When none matches, it says so rather than
clicking in a background window:

    atspi: none of <app>'s windows matches the active title '<title>' — nothing was walked; say it again after clicking into the window once

## When a name matches more than one thing

Nothing fires. The daemon prints the candidates, with their role and position in the
tree, and asks for a better name:

    atspi: that name is ambiguous (4): Save (push button @ ...); Save (menu item @ ...) — name it more precisely

On `kwin_wayland` an ambiguous `click` turns into a dialogue instead: numbered chips
appear over the candidates, at most ten, and you answer with a bare number. A bare
number is understood only while that dialogue is up. `focus on` keeps the plain
refusal, because a focus request never fires anything.

## Right click and middle click

`right click <name>` and `middle click <name>` address exactly what `click`
addresses — an element name, or a number from `show numbers`, with the chips up
or hidden — but they deliver a real mouse button at the element's middle instead
of running its own action: a right click opens the thing's context menu there,
and a middle click opens a browser link in a new background tab or a file
manager's list entry in a new tab. The pointer briefly moves to the element and
returns to where it was. Because these buttons have no in-app equivalent, they
never fall back: if the button cannot be delivered, the command refuses and the
pointer does not move. A name the confirmation panel would ask about is refused
outright for these two buttons — a confirmation could only re-fire a plain click.
Say `left click <name>` as a second way to say `click <name>`.

## Find out what is clickable

Say `show numbers`. The daemon
writes the names of up to 15 clickable elements to its own output and fires nothing:

    linux_voice_access.executors: 15 of 40 clickable in firefox — say "click <name>":

## Show numbers and show names

`show numbers` puts a small numbered chip beside every clickable thing in the focused
window. Say the number as a word: `click seven` fires the element under chip 7. The
spoken-number table covers 1 to 999.

`show names` draws the same chips labelled with the element's own name instead of a
number, and you click it by name as usual.

`hide numbers` (also `hide names`) clears the chips. One hide clears whichever style
you showed.

Where the chips go: a separate overlay process draws one full-screen transparent layer
per screen, and it passes clicks through, so a click on a chip still reaches the app.
Each chip sits at the top-left corner of its element's rectangle. When two chips would
overlap, the second steps straight down. The daemon gives no chip to an element with no
readable rectangle, and skips an element that is mostly scrolled off screen.

## Chips are a snapshot

There is no timer on the chips. They stay until one of these clears them:

- you say `hide numbers`,
- focus moves to another window,
- a chip fires, or a destructive name brings up the yes/no panel,
- any other utterance routes at all,
- a fresh walk replaces them, which the log calls `hint session dismissed (replaced by
  a new walk)`.

Any `click <name>` or `show numbers` re-walks the tree, and the chips on screen come
down before that walk, because a number must never fire an element it was not spoken
against.

Chips therefore describe the page as it looked when you asked. If the page changed, the
numbers can have shifted, and `click seven` would then fire whatever holds number 7 now.
Say `show numbers` again after anything on the page moves.

## Destructive names still ask

`click` on an element whose name contains a risky word, such as close, quit, cancel or
delete, shows the yes/no panel first and fires only on your yes. The daemon refuses
names that cannot be undone outright, such as format, erase, empty trash, force or log
out, and `[exec].confirm = "off"` does not change that. `[atspi].extra_destructive` adds
words to the list. `focus on` is never blocked, because it only moves focus.

## What the apps need

The daemon switches the accessibility bus on itself when it starts, by writing
`IsEnabled = true` on the bus. Browsers read that switch when they launch, so start
them after the daemon or restart them. Qt apps expose their tree only when the bus is
on; Qt 6 exposes itself too; force it on with `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1` (`QT_ACCESSIBILITY` is read by Chromium). GTK and
Gecko apps publish themselves.

The chips need more than the tree: they need each element's screen position. Drawing
them is `kwin_wayland`-only for now, so on `kwin_x11` the two show phrases answer with
a refusal and `hide numbers` does nothing:

    hint overlay is not available on X11 yet

Named clicking, `focus on` and `show numbers` work on both stacks, because they
read the accessibility bus and fire the element directly. Turn the whole layer off with
`[atspi].enabled = false`.
