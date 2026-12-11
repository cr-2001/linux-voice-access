VS-68 (destructive-action confirmation lane) and the paste `ask` tier split out of VS-7
(decision-18 #4) both need the same thing: a way to do a risky thing after the speaker
sees it and agrees. Today there is no such thing. The destructive-name blocklist
(`atspi._DANGEROUS_WORDS`) is one flat list and a hard refusal, so `click close`, `click
trash` and `click format` all cost the speaker the same dead end, and VS-15 (close the
active window by voice) has nowhere to land. The paste gate refuses on an UNKNOWN caret
verdict, which is the price that made it unusable for daily dictation (VS-7 parked off on
the host).
Two things had to be settled before any code. Which destructive candidates may be
confirmed at all, and what the confirmation gesture IS. On the second, the card carried a
"HARD RULES: the confirm gesture must not be a spoken word" clause attributed to the
owner; git provenance (commit 9760621) shows it was agent-inserted and never owner-ruled,
and the owner removed it on 2026-12-11: confirmation is VOICE, through the same
deterministic exact-phrase channel as every other command.
1. **Three tiers per action.** Tier 1 (safe) fires as today. Tier 2 (arms) is a
   destructive candidate: an AT-SPI element NAME matched by the blocklist regex after the
   spoken name resolves to one element, or a command-map entry flagged `confirm = true`
   (a new per-entry boolean, any action). Tier 3 (never-permit catalog) is a fixed
   catalog of unrecoverable or session-ending words — shutdown, restart, reboot, log out,
   format, erase, empty trash, force — matched BEFORE the blocklist: no arm, no surface,
   no confirmation, and it stays refused with `confirm = off`. `[atspi].extra_destructive`
   words join tier 2, never the catalog. v1 has no per-app opt-outs: the catalog and the
   flag are the whole tuning surface.
2. **The confirmation vocabulary is voice, two forms, both accepted.** (a) the
   whole-utterance short pair `yes` (confirm) / `no` (cancel); (b) the verb-bearing phrase
   the surface SHOWS — `confirm <label>`, e.g. `confirm close`, `confirm paste`. Matching
   reuses `grammar.normalize` and whole-utterance equality: no fuzzy match, no partial
   prefix. The short pair's decode risk is taken knowingly (VAD drops 100–200 ms isolated
   words and the routing gate decodes exactly those windows, HS-76.7). Both forms resolve
   to NOTHING while no arm is live — they are not map entries and never reach the router,
   so a "yes" in dictation stays prose. While an arm is live the gate is consulted BEFORE
   the router, so the armed word confirms rather than dictating.
3. **`[exec].confirm = on|off`, default on.** `on` arms tier 2 and shows the surface;
   `off` removes the lane: tier 2 fires directly (the name half of the blocklist becomes
   advisory, the deliberate content of the opt-out) and the paste `ask` leg degrades to
   the pre-VS-68 refusal. Tier 3 and the ACTION-name half of the blocklist are unaffected
   by the flag. `[exec].confirm_timeout_s` (default 10 s, floor 1 s) is the armed window;
   an unknown value or a non-number fails at startup like every other `[exec]` key.
4. **One-shot nonce + stored action + revalidation.** An arm is raised only AFTER the
   action is resolved — the spoken name has already picked exactly one element — and it
   stores that resolved action plus a nonce. A confirmation consumes the nonce exactly
   once: the next `yes` finds no arm and resolves to nothing, so a click+voice burst
   cannot double-fire. Before firing, the stored AT-SPI element is revalidated: gone,
   defunct, or a name/role that changed logs a loud expiry and fires NOTHING — a
   confirmation never fires a substitute for the thing it showed. The window closes on a
   timer, not a poll: at `confirm_timeout_s` the arm dies, the surface comes down, the log
   says so. Any other utterance cancels the arm and is then processed normally; a dead
   surface process cancels the arm the same way (fail closed).
5. **The surface is the existing overlay helper process (decision-21) with one new
   `confirm` op.** The panel names the action, the target, both gestures and the
   countdown; the helper draws, the daemon times. The helper answers immediately and paints
   the countdown locally, so a show never blocks the utterance lane. Counts-only privacy
   holds: the shown strings ride the pipe and are drawn, and are never written to a log
   file; a paste arm shows the app and a character count, never the content.
6. **The paste `ask` tier reuses the same gate.** With `paste_gate = block`, an UNKNOWN
   caret verdict (no focus event yet, stale cache, app off the accessibility bus, a query
   that raised or timed out, an object that died before the paste-time re-check) arms the
   same panel with the paste as the action. A DEFINITE not-editable verdict and a password
   field keep today's hard refusal: confirming does not make a label editable, and the
   no-credential-entry invariant is not a confirmation candidate.
- VS-15 and VS-7's `ask` value need no new mechanism: both are tier-2 traffic on one lane.
  The VS-46 refusal for a bare `click <name>` on a blocklisted name becomes an arm; the
  tab-qualified exemption (`click tab <name>` onto a page tab) and the ACTION-name guard
  stay exactly as they are — action-name refusals never become confirmation material.
- `confirm = off` is a real downgrade and is documented as one: with the flag off a tier-2
  phrase fires on first contact. It is the owner's escape hatch, the same shape as
  `paste_gate = off`, and it is not a safety property.
- Voice confirmation costs no input channel — no keyboard grab, no click-through surface,
  no focus stealing — and buys one isolated-word decode. The residual risk is a misheard
  `yes` inside the armed window, bounded by the never-permit catalog, the element
  revalidation and the 10 s default.
- One arm at a time: a second tier-2 phrase while armed replaces the live arm (re-arm), it
  never queues, so the state machine holds exactly one nonce.
- The helper is Wayland-layer-shell today (decision-21); the panel needs a surface on X11
  too, so the helper paints it in a plain input-transparent frameless window there and in
  the existing KeyboardInteractivityNone layer-shell surface on Wayland — a normal Wayland
  window would take focus on map and move the next paste, which is exactly the hazard this
  lane exists to avoid.

VS-68 (destructive-action confirmation lane) and the paste `ask` tier split out of VS-7
(decision-18 #4) both need the same thing: a way to do a risky thing after the speaker
sees it and agrees. Today there is no such thing. The destructive-name blocklist
(`atspi._DANGEROUS_WORDS`) is one flat list and a hard refusal, so `click close`, `click
trash` and `click format` all cost the speaker the same dead end, and VS-15 (close the
active window by voice) has nowhere to land. The paste gate refuses on an UNKNOWN caret
verdict, which is the price that made it unusable for daily dictation (VS-7 parked off on
the host).
Two things had to be settled before any code. Which destructive candidates may be
confirmed at all, and what the confirmation gesture IS. On the second, the card carried a
"HARD RULES: the confirm gesture must not be a spoken word" clause attributed to the
owner; git provenance (commit 9760621) shows it was agent-inserted and never owner-ruled,
and the owner removed it on 2026-12-11: confirmation is VOICE, through the same
deterministic exact-phrase channel as every other command.
1. **Three tiers per action.** Tier 1 (safe) fires as today. Tier 2 (arms) is a
   destructive candidate: an AT-SPI element NAME matched by the blocklist regex after the
   spoken name resolves to one element, or a command-map entry flagged `confirm = true`
   (a new per-entry boolean, any action). Tier 3 (never-permit catalog) is a fixed
   catalog of unrecoverable or session-ending words — shutdown, restart, reboot, log out,
   format, erase, empty trash, force — matched BEFORE the blocklist: no arm, no surface,
   no confirmation, and it stays refused with `confirm = off`. `[atspi].extra_destructive`
   words join tier 2, never the catalog. v1 has no per-app opt-outs: the catalog and the
   flag are the whole tuning surface.
2. **The confirmation vocabulary is voice, two forms, both accepted.** (a) the
   whole-utterance short pair `yes` (confirm) / `no` (cancel); (b) the verb-bearing phrase
   the surface SHOWS — `confirm <label>`, e.g. `confirm close`, `confirm paste`. Matching
   reuses `grammar.normalize` and whole-utterance equality: no fuzzy match, no partial
   prefix. The short pair's decode risk is taken knowingly (VAD drops 100–200 ms isolated
   words and the routing gate decodes exactly those windows, HS-76.7). Both forms resolve
   to NOTHING while no arm is live — they are not map entries and never reach the router,
   so a "yes" in dictation stays prose. While an arm is live the gate is consulted BEFORE
   the router, so the armed word confirms rather than dictating.
3. **`[exec].confirm = on|off`, default on.** `on` arms tier 2 and shows the surface;
   `off` removes the lane: tier 2 fires directly (the name half of the blocklist becomes
   advisory, the deliberate content of the opt-out) and the paste `ask` leg degrades to
   the pre-VS-68 refusal. Tier 3 and the ACTION-name half of the blocklist are unaffected
   by the flag. `[exec].confirm_timeout_s` (default 10 s, floor 1 s) is the armed window;
   an unknown value or a non-number fails at startup like every other `[exec]` key.
4. **One-shot nonce + stored action + revalidation.** An arm is raised only AFTER the
   action is resolved — the spoken name has already picked exactly one element — and it
   stores that resolved action plus a nonce. A confirmation consumes the nonce exactly
   once: the next `yes` finds no arm and resolves to nothing, so a click+voice burst
   cannot double-fire. Before firing, the stored AT-SPI element is revalidated: gone,
   defunct, or a name/role that changed logs a loud expiry and fires NOTHING — a
   confirmation never fires a substitute for the thing it showed. The window closes on a
   timer, not a poll: at `confirm_timeout_s` the arm dies, the surface comes down, the log
   says so. Any other utterance cancels the arm and is then processed normally; a dead
   surface process cancels the arm the same way (fail closed).
5. **The surface is the existing overlay helper process (decision-21) with one new
   `confirm` op.** The panel names the action, the target, both gestures and the
   countdown; the helper draws, the daemon times. The helper answers immediately and paints
   the countdown locally, so a show never blocks the utterance lane. Counts-only privacy
   holds: the shown strings ride the pipe and are drawn, and are never written to a log
   file; a paste arm shows the app and a character count, never the content.
6. **The paste `ask` tier reuses the same gate.** With `paste_gate = block`, an UNKNOWN
   caret verdict (no focus event yet, stale cache, app off the accessibility bus, a query
   that raised or timed out, an object that died before the paste-time re-check) arms the
   same panel with the paste as the action. A DEFINITE not-editable verdict and a password
   field keep today's hard refusal: confirming does not make a label editable, and the
   no-credential-entry invariant is not a confirmation candidate.
- VS-15 and VS-7's `ask` value need no new mechanism: both are tier-2 traffic on one lane.
  The VS-46 refusal for a bare `click <name>` on a blocklisted name becomes an arm; the
  tab-qualified exemption (`click tab <name>` onto a page tab) and the ACTION-name guard
  stay exactly as they are — action-name refusals never become confirmation material.
- `confirm = off` is a real downgrade and is documented as one: with the flag off a tier-2
  phrase fires on first contact. It is the owner's escape hatch, the same shape as
  `paste_gate = off`, and it is not a safety property.
- Voice confirmation costs no input channel — no keyboard grab, no click-through surface,
  no focus stealing — and buys one isolated-word decode. The residual risk is a misheard
  `yes` inside the armed window, bounded by the never-permit catalog, the element
  revalidation and the 10 s default.
- One arm at a time: a second tier-2 phrase while armed replaces the live arm (re-arm), it
  never queues, so the state machine holds exactly one nonce.
- The helper is Wayland-layer-shell today (decision-21); the panel needs a surface on X11
  too, so the helper paints it in a plain input-transparent frameless window there and in
  the existing KeyboardInteractivityNone layer-shell surface on Wayland — a normal Wayland
  window would take focus on map and move the next paste, which is exactly the hazard this
  lane exists to avoid.
