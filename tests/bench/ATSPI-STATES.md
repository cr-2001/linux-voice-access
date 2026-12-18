# Why our AT-SPI state reads return EMPTY for every node

Host under investigation: Fedora 43, Plasma X11, at-spi2-core 2.58.9,
python3.14 with system pyatspi 2.58.2 (gi-based build), Firefox 145, Qt 6.10.
Symptom: `PyAtspiBackend.states(n)` returns `frozenset()` for 557/557 nodes,
frames and elements alike, Firefox and Konsole alike — while Orca 45/46 reads
states from the same apps on the same bus without trouble.

Every claim below is labeled CONFIRMED (with a source citation I read) or
INFERENCE.

---

## Verdict per suspect

### 1. `pyatspi` exposes no `getStates()` on Accessible — CONFIRMED, ROOT CAUSE

Fedora's `python3-pyatspi` 2.58.2 is the gi-based package built from
https://gitlab.gnome.org/GNOME/pyatspi2 (Fedora Packages:
https://packages.fedoraproject.org/pkgs/pyatspi/python3-pyatspi).

Evidence chain:

- `pyatspi/__init__.py` imports `gi`, requires `Atspi 2.0`, and star-imports
  `pyatspi.Accessibility`:
  https://gitlab.gnome.org/GNOME/pyatspi2/-/raw/master/pyatspi/__init__.py
- `pyatspi/Accessibility.py` monkey-patches the legacy names onto
  `Atspi.Accessible`. At tag 2.58.2 (exactly what Fedora 43 ships) line 127 is:
  `Atspi.Accessible.getState = Atspi.Accessible.get_state_set`
  — singular `getState`. There is **no `getStates` alias anywhere in the
  package**, and no `queryState` either. Verified by grepping every file at
  refs `2.58.2` and `master` (and even the old tag `PYATSPI_2_46_1`):
  https://gitlab.gnome.org/GNOME/pyatspi2/-/raw/2.58.2/pyatspi/Accessibility.py
- `getStates` as a *name* only exists on `StateSet`, where it enumerates the
  set into a list of enums (`pyatspi/state.py:149`
  `StateSet.getStates = StateSet_getStates`; `StateSet = Atspi.StateSet`):
  https://gitlab.gnome.org/GNOME/pyatspi2/-/raw/master/pyatspi/state.py
- The underlying C library never had a `getStates` either: the introspected
  method is `atspi_accessible_get_state_set` → `get_state_set`
  (https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/atspi/atspi-accessible.h:96,
  https://docs.gtk.org/atspi2/method.Accessible.get_state_set.html).

Consequence for our client (`src/linux_voice_access/atspi.py:405-431`, `states()`):

1. `n.getStates()` → `AttributeError` (name does not exist).
2. The `except` tries `n.queryState()` → also `AttributeError` (never existed
   in any pyatspi2 tag checked).
3. The second `except` returns a bare `frozenset()` — no log, no counter.

One name typo + two swallowed exceptions = "557/557 nodes read `[]`",
identical for every toolkit. The `states_api: "pyatspi"` line in the debug
capture is *not* contradicting this: the `STATE_*` constants genuinely exist
in the `pyatspi` top-level namespace (star import from `pyatspi/state.py`),
so the constants resolver resolves fine. Only the state *getter* name is
wrong. CONFIRMED.

Note the docstring at `atspi.py:409-412` ("Host truth 2026-11-28: pyatspi
Accessible exposes `getStates()`, NOT `queryState()`") is false for this
package generation; it matches the pre-gi era API (at-spi1 `pyatspi` / very
old tutorials). [INFERENCE — origin of the claim, not verifiable from code.]

### 2. State constants wrong type for `contains()` — REFUTED

`pyatspi/state.py` defines `STATE_ACTIVE = StateType(1)`, `STATE_FOCUSED =
StateType(12)`, `STATE_SHOWING = StateType(25)`, `STATE_VISIBLE =
StateType(30)`; `StateType` subclasses `AtspiEnum`, which subclasses **`int`**
(`pyatspi/atspienum.py:21` `class AtspiEnum(int)`).
The four values are exactly the `AtspiStateType` enum values
(https://docs.gtk.org/atspi2/enum.StateType.html).
libatspi's `contains` is a bitmask test on the int
(`atspi/atspi-stateset.c:193-200`, `set->states & (1 << state)`):
https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/atspi/atspi-stateset.c
PyGObject marshals any Python int (including an int subclass) for a C-enum
argument. [INFERENCE — marshaling not re-verified in a container without gi;
the probe's idiom 5 tests it live on the host.]

So the constants were never the problem.

### 3. libatspi cache not built yet / lazy-cache empty read — REFUTED

In at-spi2-core 2.58.9:

- `atspi_accessible_get_state_set` (atspi/atspi-accessible.c:724-744) does a
  **synchronous D-Bus `GetState` call** whenever the `ATSPI_CACHE_STATES`
  bit is missing, then caches. A cached-but-unfetched read is impossible:
  https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/atspi/atspi-accessible.c
- `AtspiStateSet` itself re-fetches lazily in `refresh_states()`
  (atspi-stateset.c:121-141) before `contains()`/`get_states()`.
- The `Cache.GetItems` payload already carries each item's states
  (`_atspi_dbus_set_state` called from the item parser at
  atspi/atspi-misc.c:681, body at :1654-1670), so states are usually present
  before any per-node call at all.
  https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/atspi/atspi-misc.c

I found no 2.58-era upstream report of all-empty state sets (NEWS:
https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/main/NEWS) — none needed:
the AttributeError explanation reproduces the symptom for *all* toolkits,
which no server-side theory does.

### 4. Wrong / stale a11y bus connection — SEPARATE, TRANSIENT; NOT THE CAUSE

The warning string is real and comes from libatspi itself:
`g_warning ("AT-SPI: Unable to open bus connection: %s", ...)` at
**atspi/atspi-misc.c:380**, inside `handle_get_bus_address`.
Read order in that function (atspi-misc.c:347-400):

1. When our client first sees an app, libatspi calls the app's
   `GetApplicationBusAddress` and opens a dedicated connection to the
   **address the app itself reports**.
2. If that connect fails with `FILE_NOT_FOUND` (dead socket) it logs exactly
   the observed warning — meaning *that app* reports a stale socket such as
   `/run/user/1000/at-spi2-K5L5Y3/socket` (an old at-spi-bus-launcher
   generation; 2.58.9's launcher uses the deterministic
   `$XDG_RUNTIME_DIR/at-spi/bus_<display>` path,
   bus/at-spi-bus-launcher.c:549-575,
   https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/bus/at-spi-bus-launcher.c).
3. On failure the client **keeps using its own a11y-bus connection**
   (`app->bus` is only replaced on success) and proceeds with `GetItems` —
   that is why the probe "still worked". The warning degrades nothing that
   names/roles/actions already proved present.

How a client finds the a11y bus (`atspi_get_a11y_bus`, atspi-misc.c:~1840-1890):
`AT_SPI_BUS_ADDRESS` env → **X11 root-window property `AT_SPI_BUS`** (used
whenever `DISPLAY` is set and `WAYLAND_DISPLAY` is not — the owner's X11 case!)
→ session-bus `org.a11y.Bus.GetAddress`. The launcher rewrites the root
property on every bus creation (bus-launcher.c:601-617).

- So a stale root property or an app still holding the old address can point
  one connection generation at a dead socket. [CONFIRMED mechanism, with
  citations above.]
- That this caused the "6 apps, konsole missing" capture specifically:
  [INFERENCE — plausible only if that run resolved to a different bus
  instance; equally plausible that fewer apps were simply running then.
  The capture itself shows the same process listing 46 apps minutes later.]
- It cannot cause empty *states*: that same capture read names, roles,
  actions and `Component.getExtents` fine (rect-ok 86-98%). A wrong bus would
  have broken those first. The states failure is independent and client-side.

The probe's section 1 (env dump, `/run/user/$UID/at-spi*` listing,
`org.a11y.Bus.GetAddress` value + socket existence) settles it on the host in
one line; the app-count listing is now robust (index loops, never a bare
`next()`, so no `StopIteration`).

### 5. Firefox gates states behind AT activation — REFUTED

Firefox 145 / current central tip has **no** `accessible/atspi/` directory
(404 on hgweb): AT-SPI still flows ATK → atk-bridge.

- D-Bus handler: `impl_GetState` answers `GetState` synchronously from
  `atk_object_ref_state_set` (atk-adaptor/adaptors/accessible-adaptor.c:467-493
  and method table :596-599),
  https://gitlab.gnome.org/GNOME/at-spi2-core/-/raw/2.58.9/atk-adaptor/adaptors/accessible-adaptor.c
- Gecko side: `refStateSetCB` → `TranslateStates(acc->State(), ...)`
  (accessible/atk/AccessibleWrap.cpp:827-838, :794-825), driven by the table
  in accessible/atk/nsStateMap.h: `ATK_STATE_FOCUSED` direct (:64),
  `ATK_STATE_VISIBLE` = opposite of `states::INVISIBLE` (:77),
  `ATK_STATE_SHOWING` = opposite of `states::OFFSCREEN` (:78),
  `ATK_STATE_ACTIVE` direct (:97).
  https://hg.mozilla.org/mozilla-central/raw-file/tip/accessible/atk/AccessibleWrap.cpp
  https://hg.mozilla.org/mozilla-central/raw-file/tip/accessible/atk/nsStateMap.h

States are computed live from the a11y tree on every request; the only gate
is Gecko's accessibility activation, and that gates the *whole tree*.
Our capture has the full 15195-node tree, so activation was on and states
were on the bus. Plus Konsole (Qt) read `[]` too, which no Firefox theory can
explain. [All CONFIRMED with citations; the "no extra state-only gate" is a
direct reading of the cited code.]

### Orca's canonical idiom — CONFIRMED different from ours

Orca 45.2 never calls `getStates`. `AXObject.get_state_set` uses
`Atspi.Accessible.get_state_set(obj)` and `has_state` does
`get_state_set(obj).contains(Atspi.StateType.X)`:
https://gitlab.gnome.org/GNOME/orca/-/raw/ORCA_45_2/src/orca/ax_object.py:866-889
and https://gitlab.gnome.org/GNOME/orca/-/raw/ORCA_45_2/src/orca/ax_utilities_state.py.
(Orca imports `gi.repository.Atspi`, not `pyatspi`.)

### Other tree-query audit of `PyAtspiBackend` — no further breakage

Checked each accessor against the pyatspi 2.58.2 alias table
(Accessibility.py:66-130): `getChildAtIndex` ✓ patched (child(), atspi.py:345),
`queryAction` ✓, `queryComponent` ✓, `getAttributes` ✓ (=
`get_attributes_as_array`), `getRoleName` ✓, `childCount` ✓,
`Registry.getDesktop(0)` ✓. Only two dead names are used, both in `states()`:
`getStates` and the `queryState` fallback. Our own `GiBackend.states`
(atspi.py:506-521) already implements the correct idiom.

---

## Bottom line

- **Most likely root cause (settled, pending probe only as confirmation):**
  `PyAtspiBackend.states()` calls `Accessible.getStates()`, a name that does
  not exist in the gi-based pyatspi 2.58.2 that Fedora 43 ships. Every call
  raised `AttributeError`, the fallback `queryState()` also doesn't exist,
  and the second `except` turned that into a silent empty `frozenset` — for
  all 557 nodes, all toolkits. Orca is unaffected because it uses gi
  `Atspi.Accessible.get_state_set` + `Atspi.StateType`.
- **Exact fix for `PyAtspiBackend.states`** (`src/linux_voice_access/atspi.py:414-421`):

  ```python
  ss = n.get_state_set()  # the real name in gi + pyatspi alike
  if ss is None:
      return frozenset()
  ```

  replacing the `getStates()`/`queryState()` try-chain; keep the
  `ss.contains(const)` loop over the four constants (their int values are
  correct). `n.getState()` (pyatspi alias) also works if you prefer the
  legacy spelling; `get_state_set` works in both backends and should win.
  Remove the `queryState` fallback and the false "Host truth" docstring claim
  (atspi.py:409-412) when fixing. (Not applied here: my assignment forbids
  touching `src/`.)
- **Do the dead-socket / missing-konsole findings need a separate fix?**
  Not for the states bug — they cannot produce empty states (see suspect 4).
  They warrant: (a) the probe's bus diagnostics on the next host run, and
  (b) environment hygiene if they recur — the old randomized
  `at-spi2-XXXXXX/socket` path cannot exist on 2.58.9, so seeing it means some
  process or the X root property is holding an address from a dead launcher
  generation; a re-login (or restarting `at-spi-bus-launcher`) clears it. Any
  probe/probe-tooling fix for `StopIteration` is already solved by the new
  `bench/states_probe.py`, which never uses `next()`.

## Deliverable: bench/states_probe.py

Host one-liner: `python3 bench/states_probe.py` (system python3, no repo
imports). Prints env + bus diagnostics, the real `Accessible` attribute table
(`getStates: False` is the smoking gun), samples up to 3 apps × 12 nodes with
fully guarded walks (dead apps, vanishing children, missing attributes are
counted, never fatal), runs 5 read idioms per node, writes the table to
`bench/results/states-probe.txt` and stdout, always exits 0, and ends with
per-idiom `idiom N returns states: ...` lines plus a VERDICT that names the
root cause if idiom 1 fails while idiom 3 works. Validated in-container
against a mock that reproduces the pyatspi 2.58.2 API surface: idioms 1-2
report `AttributeError` and 0 hits, idioms 3-5 report states, verdict fires,
exit 0.

## Source index

- pyatspi2 (gi-based; master + tag 2.58.2 + tag PYATSPI_2_46_1):
  https://gitlab.gnome.org/GNOME/pyatspi2/-/tree/master/pyatspi
- at-spi2-core 2.58.9: atspi/atspi-accessible.c, atspi/atspi-stateset.c,
  atspi/atspi-misc.c, atspi/atspi-accessible.h, bus/at-spi-bus-launcher.c,
  atk-adaptor/adaptors/accessible-adaptor.c (all under
  https://gitlab.gnome.org/GNOME/at-spi2-core/-/tree/2.58.9)
- Orca ORCA_45_2: src/orca/ax_object.py, src/orca/ax_utilities_state.py
  (https://gitlab.gnome.org/GNOME/orca/-/tree/ORCA_45_2/src/orca)
- Firefox central: accessible/atk/AccessibleWrap.cpp, accessible/atk/nsStateMap.h
  (https://hg.mozilla.org/mozilla-central/ ; accessible/atspi/ absent → 404)
- Atspi.StateType / get_state_set docs: https://docs.gtk.org/atspi2/enum.StateType.html ,
  https://docs.gtk.org/atspi2/method.Accessible.get_state_set.html
- Fedora packaging: https://packages.fedoraproject.org/pkgs/pyatspi/python3-pyatspi
