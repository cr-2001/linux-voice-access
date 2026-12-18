# Focus-gate probe — VS-7 per-app measurements (2026-12-08)

Probe: `bench/probe_focus.py`, run INSIDE each guest with the same raw
D-Bus handshake the daemon's gate uses (session bus `org.a11y.Bus`
`GetAddress` -> a11y bus -> `RegisterEvent("object:state-changed:focused", [], "")`
on `org.a11y.atspi.Registry`; keep-last event; per-cell source resolved
from the event's context variant, falling back to the signal's own
sender+path for Gecko, which sends `Variant('i', 0)` there).
Each cell kills every other candidate app first (the probe reads the LAST
focused event; an un-killed Konsole silently owned early "firefox" rows —
the correction is why run 1's 'layered pane' konsole role was wrong).

Raw rows: `focus-gate-2026-12-08-x11.jsonl` (+ `.log` with the human
lines); the Wayland raw rows were retired with the capture and are
regenerated inside the guests by the same command:

    scripts/vm.sh ssh <stack> 'XDG_RUNTIME_DIR=/run/user/1000 \
      DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
      WAYLAND_DISPLAY=wayland-0 XDG_SESSION_TYPE=wayland HOME=/home/tester \
      ~/linux_voice_access/.venv/bin/python ~/linux_voice_access/bench/probe_focus.py \
      --apps konsole,kate,dolphin,transmission,firefox,chromium \
      --jsonl /tmp/focus.jsonl'
    # x11: drop WAYLAND_DISPLAY, add DISPLAY=:0 XAUTHORITY=/home/tester/.Xauthority

Verdict column below was printed under decision-18's role allowlist
({entry, text}); per the ruling of 2026-12-08 the SHIPPED ladder decides
editability by EVIDENCE — `org.a11y.atspi.EditableText` interface AND
`STATE_EDITABLE` (plus FOCUSED, not DEFUNCT/STALE/READ_ONLY) — never by
role name, and the tables must be read with that rule applied.

**Ladder correction — deciding probe rows (same jsonl):** every measured
editable cell carries BOTH evidence bits, under four different role names:
Kate `text`, Dolphin search `text`, Gecko page entry `entry`, Firefox URL
bar `combo box`, GTK search `text box` — all EDITABLE + EditableText →
the evidence rule yields PASTE for all five (the role allowlist had
refused combo box and text box). Counter-example pinning the interface
half: the wayland Gecko Tab rows report role `text` + EDITABLE but NO
EditableText interface → the evidence rule refuses them, as does the
table below. Roles refusing BEFORE the evidence check: `password text`
(invariant) and `terminal` (owner ruling pending; Konsole's measured
terminal row carries neither evidence bit anyway — FOCUSED only — so it
refuses under both ladders). Force-allow: `[exec] paste_gate_allow =
["org.kde.konsole"]` pastes a listed window class whenever the focused
object reports STATE_FOCUSED.

## X11 stack (Firefox 161, Qt6, gtk 4.1.x; 17 cells, 23 events)

| app / focus move | event | role | states | EditableText | verdict |
|---|---|---|---|---|---|
| konsole window active | yes | **terminal** | FOCUSED | no | REFUSE |
| kate window active | yes | text | EDITABLE FOCUSED | yes | **ALLOW** |
| dolphin window active | no | — | — | — | REFUSE (no event) |
| dolphin Ctrl+F | yes | text | EDITABLE FOCUSED | yes | **ALLOW** |
| transmission active | no | — | — | — | REFUSE (no event) |
| transmission Tab x2 | yes | toggle button | FOCUSED | no | REFUSE |
| transmission Tab x3 | yes | **text box** | EDITABLE FOCUSED | yes | REFUSE (role) |
| firefox active | no | — | — | — | REFUSE (no event) |
| firefox Ctrl+L | yes | **combo box** | EDITABLE FOCUSED | yes | REFUSE (role) |
| firefox Tab x1-5 | yes | button / link | FOCUSED | mixed | REFUSE |
| firefox Tab x6 (Notes field) | yes | **entry** | EDITABLE FOCUSED | yes | **ALLOW** |
| firefox Escape | no | — | — | — | REFUSE (no event) |

## Wayland stack (25 cells, 17 events)

Focus events arrive on the wayland a11y bus and the ladder behaves the
same (query latency 0.97-1.53 ms):

| app / focus move | event | role | states | EditableText | verdict |
|---|---|---|---|---|---|
| transmission Tab x1-3 | yes | push button | FOCUSED | no | REFUSE |
| firefox Tab x1-12 | yes | push button / **text** | text: EDITABLE FOCUSED | text: **no** | REFUSE |
| firefox Escape | yes | text | EDITABLE FOCUSED | **no** | REFUSE (no iface) |

**Unresolved on wayland (recorded, not smoothed over):** the probe's
window-activation cells (konsole, kate, dolphin file view, dolphin
Ctrl+F, firefox Ctrl+L, chromium) produced NO focused event on wayland —
kdotool `windowactivate` did not deliver keyboard focus in the probe's
non-login ssh env even with `WAYLAND_DISPLAY=wayland-0` set (the e2e
fixture's `focus_window` + inject harness path is not yet proven there).
The first wayland attempt additionally launched apps without
`WAYLAND_DISPLAY` (a displayless "successful" launch — every eventless
cell of run 1 was that); fixed for run 2, activation still open. The b13
e2e scenario is the planned wayland re-measurement.

## Key measured facts (both stacks unless noted)

1. RegisterEvent works raw; the registry normalizes the name to
   `Object:StateChanged:Focused`; Qt signals arrive as
   `(s,i,i,v,a{sv})`, atk as `(s,s,b,v)`; **Gecko puts no object in the
   variant (`Variant('i',0)`) — the source rides on the signal's sender +
   path headers** (the gate falls back to those).
2. **Konsole's focus source is role `terminal` with no EDITABLE state and
   no EditableText interface.** Dictation into the Konsole shell therefore
   REFUSES under `paste_gate = block` on evidence alone (and `terminal`
   refuses pre-evidence pending the owner's ruling). The escape hatch
   shipped the same day and, per the owner's follow-up ruling, ON BY
   DEFAULT: `[exec] paste_gate_allow` defaults to ["org.kde.konsole"] —
   the caret-trusts-the-terminal stopgap (a stray transcript can land on
   the prompt line; no Enter, nothing executes) until a better terminal
   mechanism is designed. The role rule stands: any other terminal refuses.
3. **Firefox 161 URL bar (Ctrl+L): role `combo box`** — EDITABLE, FOCUSED
   and EditableText all TRUE. Under decision-18's role allowlist it
   refused; the owner requires URL-bar pastes, and the owner's-agent
   ruling of 2026-12-08 moved the ladder to the evidence pair, so it now
   PASTES. The role name alone proved unreliable (this row + #5 + #2).
4. **Web page textarea/entry IS allowed**: the fixture page's Notes field
   reports role `entry` + EDITABLE + EditableText (x11 tab-walk reached
   it; positive control for Gecko). On wayland the Tab-walk never showed
   an entry node (12 stops, none entry) — the production `focus on Notes
   field` lane is the way b13 reaches it.
5. **GTK names entries `text box`** (transmission search): EDITABLE +
   EditableText TRUE — same divergence class as the Firefox combo box;
   under the evidence ladder it PASTES on x11. On wayland the same Tab
   stops measured push buttons (no editable stop reached); the ruled b13
   expectation is paste on both stacks and the run reports the measured
   truth if wayland diverges.
6. Clicking a page body / pressing Escape emits NO focus event (x11); the
   keeplast cache alone would answer from the PREVIOUS object's verdict —
   closed by the owner ruling of 2026-12-08: check() re-verifies focus at
   paste time with one GetState on the cached source (FOCUSED required,
   DEFUNCT/STALE refused, a raise refuses too). Window-to-window moves DO
   push a KWin activation (identity anchor -> stale refusal); in-page
   focus moves are the case the re-check covers.
7. Window activation alone emits no focused event for dolphin,
   transmission, firefox (and kate); Qt apps do emit on activation for
   konsole/kate on x11. Cells with no event must refuse naming the reason.
8. Single-object query latency (GetRoleName+GetState+GetInterfaces):
   0.86-20.1 ms x11, 0.97-1.53 ms wayland; 30 ms was a first-call outlier
   in run 1. The gate's check() is a cache read anyway (zero round trips).
9. `password text` refusal path: pinned by unit tests
   (`tests/test_focusgate.py`), not exercised on guests (no password
   fixture).

## Matrix rows not run

- **Electron: no Electron app on the guest image** (VSCodium not in the
  fixture set) — reported skipped per the assignment. Chromium
  (`chromium-browser`, Blink — the adjacent engine) launched on wayland
  but produced no events in the probe's activation cells (same wayland
  activation gap); no usable Chromium row.
- **LibreWolf: not installed** on either guest — skip (its off-bus
  refusal reason remains unit-test-only evidence, VS-39 open).
