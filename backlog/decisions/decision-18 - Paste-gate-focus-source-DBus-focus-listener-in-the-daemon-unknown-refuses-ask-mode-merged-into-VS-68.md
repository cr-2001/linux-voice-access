VS-7 (paste gate) must refuse a paste unless the caret sits in an editable text
field. AT-SPI answers the focus half only as an event stream: the DBus protocol
has no synchronous "focused element" call (the Accessible interface exposes tree,
role and state methods only), and focus arrives as
`org.a11y.atspi.Event.Object.StateChanged` with `state="focused"`. Two placements
were on the table: an event listener inside the pyatspi/libatspi child
(`atspi_host`), or a raw-DBus subscription in the daemon. Owner rulings
2026-12-08: known upstream bugs (the libatspi double-free, VS-42) must not steer
implementation choices for unrelated features — the design must stand on
architecture alone; and the feature is a security boundary (no caret, no paste:
background speech and misheard commands must not land where the user did not
aim), so erring safe takes precedence over convenience.
1. **Focus source = raw AT-SPI DBus listener in the daemon's existing dbus-fast
   bus block** — the block that already serves `org.voicectl.Identity` and
   `org.voicectl.Activation`. One `RegisterEvent("object:state-changed:focused",
   [], "")` call on `org.a11y.atspi.Registry /org/a11y/atspi/registry`,
   StateChanged signals in, a keep-last `(bus name, object path)` focus cache,
   invalidated by the KWin activation push. No new DBus client, no extension of
   the libatspi lane: pyatspi's event API IS libatspi event dispatch (a GLib
   main loop neither process runs), and a gate read routed through `atspi_host`
   would queue behind tree walks in its single-request loop.
2. **Editable verdict from three single-property DBus reads** of the event's
   source object: `GetRoleName` (allowlist {entry, text}; role `password text`
   refused before any editable check — no-credential-entry invariant),
   `GetState` (EDITABLE=7, FOCUSED=12, READ_ONLY=43, DEFUNCT, STALE),
   `GetInterfaces` (`org.a11y.atspi.EditableText` presence). These run on focus
   changes, not at paste time.
3. **`[exec] paste_gate = off|block`.** While on, paste is allowed ONLY on a
   positive editable verdict. **UNKNOWN refuses**: no focus event, cache older
   than the last activation push, app absent from the accessibility bus, query
   raise or timeout — each refusal names its reason visibly (a gate that says
   nothing is a gate that is not working). Turning the flag off is the escape
   hatch; per-app exemptions are added only if the drill measures a need.
4. **Ask mode splits out of VS-7 and merges into VS-68** (owner ruling
   2026-12-08): the caret-unknown paste confirmation is the same on-screen
   arm→confirm→fire surface, with the same gesture rules (keyboard/mouse/number,
   never a spoken word, auto-expire). VS-7 ships `off|block`; the `ask` value
   lands in VS-68.
5. **Facts measured, never assumed** (VS-7 AC #1 probe): whether
   Kate/Konsole/Firefox/Electron emit `focused` events when only voicectl has
   registered; whether Konsole's `terminal` role reports editable (dictation
   into the shell must not die at the gate); single-object query latency.
- The paste-gate lane touches no libatspi/pyatspi code and `atspi_host` stays
  unchanged, so the VS-42 surface does not grow — and that follows from the
  event-loop and process-shape argument, not from the bug.
- Gate reads at paste time are in-process cache reads: no D-Bus round trip, no
  coupling to walk latency; the VS-3.16 dictation-latency lane is unaffected.
- The strict default accepts false refusals as the price of the security
  posture; iteration happens via the flag and the probe data, not via guesses.
- VS-68 gains one acceptance criterion (the ask tier) and names VS-7 as its
  soft prerequisite; VS-7 shrinks to `off|block` and sheds its confirm-UI
  dependency.
- Both stacks hold: the a11y bus is orthogonal to the display server, and the
  a-suite already proves AT-SPI reads on kwin_wayland and kwin_x11.

VS-7 (paste gate) must refuse a paste unless the caret sits in an editable text
field. AT-SPI answers the focus half only as an event stream: the DBus protocol
has no synchronous "focused element" call (the Accessible interface exposes tree,
role and state methods only), and focus arrives as
`org.a11y.atspi.Event.Object.StateChanged` with `state="focused"`. Two placements
were on the table: an event listener inside the pyatspi/libatspi child
(`atspi_host`), or a raw-DBus subscription in the daemon. Owner rulings
2026-12-08: known upstream bugs (the libatspi double-free, VS-42) must not steer
implementation choices for unrelated features — the design must stand on
architecture alone; and the feature is a security boundary (no caret, no paste:
background speech and misheard commands must not land where the user did not
aim), so erring safe takes precedence over convenience.
1. **Focus source = raw AT-SPI DBus listener in the daemon's existing dbus-fast
   bus block** — the block that already serves `org.voicectl.Identity` and
   `org.voicectl.Activation`. One `RegisterEvent("object:state-changed:focused",
   [], "")` call on `org.a11y.atspi.Registry /org/a11y/atspi/registry`,
   StateChanged signals in, a keep-last `(bus name, object path)` focus cache,
   invalidated by the KWin activation push. No new DBus client, no extension of
   the libatspi lane: pyatspi's event API IS libatspi event dispatch (a GLib
   main loop neither process runs), and a gate read routed through `atspi_host`
   would queue behind tree walks in its single-request loop.
2. **Editable verdict from three single-property DBus reads** of the event's
   source object: `GetRoleName` (allowlist {entry, text}; role `password text`
   refused before any editable check — no-credential-entry invariant),
   `GetState` (EDITABLE=7, FOCUSED=12, READ_ONLY=43, DEFUNCT, STALE),
   `GetInterfaces` (`org.a11y.atspi.EditableText` presence). These run on focus
   changes, not at paste time.
3. **`[exec] paste_gate = off|block`.** While on, paste is allowed ONLY on a
   positive editable verdict. **UNKNOWN refuses**: no focus event, cache older
   than the last activation push, app absent from the accessibility bus, query
   raise or timeout — each refusal names its reason visibly (a gate that says
   nothing is a gate that is not working). Turning the flag off is the escape
   hatch; per-app exemptions are added only if the drill measures a need.
4. **Ask mode splits out of VS-7 and merges into VS-68** (owner ruling
   2026-12-08): the caret-unknown paste confirmation is the same on-screen
   arm→confirm→fire surface, with the same gesture rules (keyboard/mouse/number,
   never a spoken word, auto-expire). VS-7 ships `off|block`; the `ask` value
   lands in VS-68.
5. **Facts measured, never assumed** (VS-7 AC #1 probe): whether
   Kate/Konsole/Firefox/Electron emit `focused` events when only voicectl has
   registered; whether Konsole's `terminal` role reports editable (dictation
   into the shell must not die at the gate); single-object query latency.
- The paste-gate lane touches no libatspi/pyatspi code and `atspi_host` stays
  unchanged, so the VS-42 surface does not grow — and that follows from the
  event-loop and process-shape argument, not from the bug.
- Gate reads at paste time are in-process cache reads: no D-Bus round trip, no
  coupling to walk latency; the VS-3.16 dictation-latency lane is unaffected.
- The strict default accepts false refusals as the price of the security
  posture; iteration happens via the flag and the probe data, not via guesses.
- VS-68 gains one acceptance criterion (the ask tier) and names VS-7 as its
  soft prerequisite; VS-7 shrinks to `off|block` and sheds its confirm-UI
  dependency.
- Both stacks hold: the a11y bus is orthogonal to the display server, and the
  a-suite already proves AT-SPI reads on kwin_wayland and kwin_x11.
