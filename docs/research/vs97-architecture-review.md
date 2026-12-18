# VS-97 — Detection-stack architecture review (layers, interactions, reducibility)

Read-only analysis for the owner, 2026-12-15. Scope: the live detection stack only
(`vad.py`, `rescue.py`, `denoise.py`, `capture.py`, `commandgate.py`, `decide.py`,
`activation.py`, and the `LiveSession` glue in `daemon.py`). Repo-wide organization is a
sibling review, not this one. No production file was touched; no tests were run.

Evidence base: direct reading of every detection module, the `LiveSession` reader/worker
loop, the shipped `linux-voice-access.toml`, the config readers in `ptt.py`/`daemon.py`, the test
docstrings and check names, the DESIGN.md changelog, the board decision files, git history
per file, and the VS-96 perf bench notes.

Every claim carries a `file:line`. Where a provenance chain exists only inside a code
comment and not in a decision file, it is marked *[unverified]*. `HS-76.*` identifiers are
inherited probe epic ids (the board was seeded by migration — decision-1,
`backlog/decisions/decision-1 - 2026-11-25-—-Board-seeded-by-migration-from-probe-60-cards-ids-VS-N.md`);
they are quoted verbatim from the code that cites them.

---

## 1. LAYER INVENTORY

One live audio frame traverses the stack in this order (`daemon.py:1043-1075`): raw frame →
debug tee + dead-input check → `EnergyRescuer` (raw tap) → optional `DenoiseStage` → gate
rolling copy → `StreamVad` → segments with `SegmentBounds` → queue → worker → `decide.py`
routing → gate decode or ASR → paste. Rescue candidates enter the same queue through an
offer gate. Each layer below is inventoried as the card asks: what it does, the field
failure it guards, the tests that pin it, and its knobs with current values and bound
behavior.

### 1.1 `capture.py` — Recorder (transport, not a detector)

**What it does.** One `pw-record` child per session writes a 16 kHz mono s16le wav; in live
mode `frame()` tails the growing temp wav and hands out fixed 160 ms frames
(`capture.py:1-9`, `capture.py:145-196`). It drains the RIFF header (`capture.py:30-49`)
and carries odd bytes so the VAD never sees half a sample (`capture.py:199-224`). A
wall-clock cap (`cap_s`, file mode) kills a mic left open by a lost keyup.

**Field failure it guards.** "HS-76.2, DESIGN.md pipeline 2" (module docstring,
`capture.py:1-2`); the cap watchdog guards "a lost keyup (X11 focus change eats keyup
events) may keep the mic open" (`capture.py:8-9`). Stream mode's tail-the-file design
records two dead pipe attempts: "pipes died on the host: libsndfile refuses wav-to-pipe"
(`capture.py:126-129`) *[unverified — no pipe design survives in-tree to test]*.

**Tests.** `tests/test_live.py` section 6 pins the frame transport end to end: temp
`vc-live-*.wav` unlinked by `stop()`, wav header absorbed, growing-file tail re-read, odd
byte carried, EOF → None (docstring `tests/test_live.py:20-25`).

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `FRAME_S` | 0.16 s (`capture.py:26`) | unset (0.16) | not clamped; `frame_s` ctor arg (`capture.py:114-119`) | measured 80/50 ms variants gained nothing: 166/176 verdicts identical, latency moved 1–9 ms (`backlog/decisions/decision-29 - Live-capture-frame-stays-160-ms-VS-3.22-measured-against-80-50-ms.md`, Context) |
| `cap_s` | 15.0 s (`capture.py:114`) | file mode only, live unbounded | — | live bound becomes the VAD's `max_speech_duration` instead (`daemon.py:107-110`) |
| `_POLL_S` | 0.02 s (`capture.py:27`) | unset | not exposed | bounds added latency on top of pw-record's flush cadence |

### 1.2 `denoise.py` — optional cleanup stage (HS-76.11)

**What it does.** Streaming noise-floor gate (minimum-statistics spectral gate) plus
ratio-preserving AGC plus true-peak limiter, 160 ms int16 frames in, same length out
(`denoise.py:1-45`). With the flag on, everything downstream (VAD, gate ring) sees cleaned
frames; the debug tee and the rescuer deliberately do not (`daemon.py:1056-1062`).

**Field failure it guards.** Room noise lowering ASR accuracy — the original HS-76.11
rationale — but the current shipping ruling is narrower and recent: "[denoise] stage
RE-ENABLED, decision-29's deprecation withdrawn (owner ruling, same day). The follow-up
latency measurement … showed the flag is neutral on detection timing, but ON the stage
keeps two of eight `command mode` words on the VAD lane where OFF they fall to the RESCUE
lane — and rescue exists only to recover detection failures" (`docs/DESIGN.md:1493-1503`,
changelog decision-30, 2026-12-14). The preceding entry records the opposite ruling the
same day: "DISABLED and DEPRECATED … 0 regressions, 0 improvements and an identical 7.1%
dictation WER" (`docs/DESIGN.md:1477-1490`). The same reversal is restated in
`linux-voice-access.toml:101-108`. The ASR-input hazard (HS-76.17: "the denoise stage attenuates
exactly these short words", `rescue.py:6-7`) is recorded as closed by the gate's restricted
grammar, not by this stage (`docs/DESIGN.md:1484-1487`).
**Citation hazard:** the decision numbers 29/30 used by `docs/DESIGN.md`,
`linux-voice-access.toml:103` and `denoise.py:2-4` collide with different board files of the same ids
(board decision-29 = 160 ms frame, board decision-30 = rescue offer delay;
`docs/DESIGN.md:1505` and `:1515` explicitly note the offset "decision-31 (board
decision-30)"). See finding F-4.

**Tests.** `tests/test_denoise.py` (synthetic only, docstring `tests/test_denoise.py:1-24`):
frame shape 2560-in/2560-out; floor drop ≥ 2.5 dB with speech-band SNR ratio-preserved
within 0.5 dB; AGC pushes −35 dBFS speech +6..+14 dB toward −14 and leaves −8 dBFS
unducked; limiter keeps a 0.95 burst below −1 dBFS; streaming equals whole-file (≤ 2 LSB);
`reset()` bit-exact; p95 frame cost < 25 ms.

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `[denoise].enabled` | False (`daemon.py:1658`) | **true** (`linux-voice-access.toml:111`) | bool | off = byte-identical pre-HS-76.11 frame path (`daemon.py:183-186`) |
| `agc_target_dbfs` | −14.0 (`denoise.py:86`, `daemon.py:128`) | −14.0 (`linux-voice-access.toml:112`) | −24..−6 (`daemon.py:129`) | "below −24 the stage boosts a silent mic into noise, above −6 speech lands in the limiter" (`daemon.py:1645-1647`) |

Runtime cost is the largest in the detection path: `reader.denoise_feed` 27.86 s CPU per
corpus pass = 0.21 of one core, max 62 ms/call (`tests/bench/results/perf-2026-12-14/README.md:92-104`).

### 1.3 `vad.py` — Silero VAD: the neural segmenter core (HS-76.2 / HS-76.5)

**What it does.** The live segmenter is already a neural VAD: sherpa-onnx loads
`models/silero_vad.onnx` and converts frames into binary speech/non-speech segments
(`vad.py:1-5`, `vad.py:75-106`). `StreamVad.feed()` takes recorder frames and returns each
completed segment as PAD_S-padded 16 kHz floats (`vad.py:297-327`); `Vad.trim()` is the
same detector for the non-live file path (`vad.py:109-166`, used at `daemon.py:2786` and
`ptt.py:41`). Segment audio is sliced from the class's own raw copy, because "sherpa's
segment samples start at the speech onset and hide the pre-onset audio the VAD clips"
(`vad.py:180-183`).

**Field failures it guards.** Its absence was the failure: engines saw dead air
(HS-76.2, "engines see speech only", `vad.py:1-2`); live paste needs a close event per
utterance (HS-76.5, "that is what pastes an utterance without a keypress",
`vad.py:176-178`). Detector misbehavior is guarded by a pass-through: no speech found →
whole input goes to the engine with a one-time warning, because "silently feeding silence
to transcribe() would look like the user said nothing when the threshold may simply be too
high" (`vad.py:125-130`).

**Tests.** The static-path arithmetic is pinned inside `tests/test_live.py` ("StreamVad._pop()'s
pad/index arithmetic", `tests/test_live.py:11-13`); the detector-shape facts that the
dynamic machine is anchored on (pop arrival = end + silence, `raw_end` = true speech end)
are re-proved against real sherpa in `tests/test_dynamic_end_silence.py` (`check("real
sherpa: raw_end stable across end_silence …")`, `check("real sherpa: pop arrival moves with
end_silence …")`).

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `vad_threshold` | 0.5 (`ptt.py:50`) | **0.3** (`linux-voice-access.toml:63`) | clamp 0.1–0.9 (`ptt.py:51`) | 0.5 "never opened ~5 quiet utterances in 260 s"; 0.3 recovered them with "zero noise-only segments" (`linux-voice-access.toml:55-62`); toward 0.9 the quiet-utterance misses return, toward 0.1 noise segments open (same note) |
| `min_speech_duration` (confirmation floor) | 0.10 (`ptt.py:61`) | unset → 0.10 | clamp 0.05–0.5 (`ptt.py:62`) | at 0.25 (sherpa's own default) "the 0.25 floor drops every word whose above-threshold energy is shorter than a quarter second — 'down' among them", 0.10 confirms 29/32 measured words (`ptt.py:272-277`); below ~0.05 "plosive tails and desk noise start opening segments", above 0.5 the rescued commands are dropped again (`ptt.py:279-281`) |
| `end_silence_s` (static close) | 1.5 s (`ptt.py:48`) | unset → 1.5 | clamp 0.8–3.0 (`ptt.py:49`) | static path only (dynamic is ON, see 1.5); bound rationale in `ptt.py:223-227` |
| `max_speech_duration` | 15.0 s hard-wired (`vad.py:234`) | not a config key | — | per-segment force-end replacing the live cap (`daemon.py:107-110`) |
| `PAD_S` | 0.15 s hard-wired (`vad.py:24-25`) | — | — | "the VAD clips word onsets/ends by roughly this much" |
| `DETECT_LAG` | 0.42 s hard-wired (`vad.py:27-38`) | — | — | see coupling F-2: measured under the shipped floor |

### 1.4 Preroll ring (`vad.py` inside `StreamVad`) — HS-76.7

**What it does.** Every emitted slice starts at `raw_start − preroll_s` (clamped by the
previous emitted `hi`, the retained ring, and session start — `vad.py:415-437`), and a
ring of the last `preroll_s + PAD_S` seconds is kept so the back-fill is always addressable
(`vad.py:243-255`, `vad.py:305-310`). Detector semantics stay in `raw_start/raw_end`; the
extra head is reported as `SegmentBounds.preroll_applied` (`vad.py:41-59`).

**Field failure it guards.** Two shapes, measured (tests/bench/results/vad-preroll-2026-11-24.md):
"the detector surfaces an onset ~0.35 s after it happens and its own back-fill is PAD_S, so
a bare word ('down') often never crosses min_speech_duration and 'page down' loses its
first word" (`tests/test_preroll.py:3-7`). The ring's precise role is headroom, not the
fix: "single-word recovery is the confirmation floor's job (min_speech_duration); the ring
is headroom … sherpa's back-filled raw_start already lands at or BEFORE the true RMS onset
for the median word (median −42 ms, p95 96 ms, worst case 278 ms), so the ring's role is to
cover that worst case with margin and survive a future VAD swap whose onset reporting is
worse" (`vad.py:208-219`).

**Tests.** `tests/test_preroll.py` (whole file): slice starts at `onset − preroll_s`;
duplication guard ("second slice starts at the first hi, not earlier"); byte equality
("audio bytes == stream[lo:hi]"); `preroll_applied` bookkeeping; ring capacity/capping;
preroll-off byte-identity to pre-HS-76.7; dynamic-mode merged slices carry preroll; config
clamps (1.0/0.10 shipped defaults pinned).

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `preroll_s` | 1.0 (`ptt.py:59`) | unset → 1.0 | clamp 0.5–2.0 (`ptt.py:60`) | "<0.5 s the back-fill stops covering clipped word onsets again, above 2.0 s every segment drags seconds of dead air into the engine" (`ptt.py:257-260`) |

Note: a constructor value of 0.0 is reachable through tests and disables all ring math
byte-identically (`vad.py:241`, `vad.py:417-419`), but the *config* floor is 0.5 — the
shipped rule cannot reach the disabled state.

### 1.5 Dynamic end-silence (`vad.py` hold-and-merge machine) — HS-76.16

**What it does.** A hold-and-merge layer above ONE detector built at
`end_silence_short_s`: a popped segment whose speech is shorter than `long_after_s` emits
~`short` after end-of-speech (fast command close); a longer one is HELD until
`end_silence_long_s` of silence with nothing merging (mid-sentence breaths survive), and a
later pop whose onset starts before `held_true_end + end_silence_long_s` merges into one
continuous re-sliced emission with the deadline re-armed (`vad.py:189-207`,
`vad.py:503-588`). Release additionally waits `DETECT_LAG` past the deadline so a
continuation whose onset is inside the merge window is always visible before the decision
(`vad.py:27-38`, `vad.py:556-587`).

**Field failure it guards.** One fixed end-silence window serves two contradictory
audiences: commands want to close fast, dictation must not split at a breath. Measured
effect: "short chunks paste ~0.96 s earlier; noisy-command session chunks 9/9 identical to
static" (`linux-voice-access.toml:65-73`). The merge side is anchored on measured sherpa semantics
("seg.start + len(seg.samples) is the TRUE end of the speech, it does NOT include the
trailing silence", `vad.py:511-515`) re-proved by a fixture probe in
`tests/test_dynamic_end_silence.py`.

**Tests.** `tests/test_dynamic_end_silence.py`: scripted-detector state machine (hold, merge,
deadline re-arm, cap flush, flush merges hold+tail into ONE emission, reset/close drop the
hold); real-sherpa semantics re-proofs; the owner's chunk-equivalence ruling ("static
(1.5 s) and dynamic emit the SAME chunks on the same audio — same count, same
[raw_start, raw_end) within 20 ms — only the emit moment may move", docstring
`tests/test_dynamic_end_silence.py:13-18`); config clamps including "daemon startup:
short>=long refuses with exit 2 naming both keys".

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `dynamic_end_silence` | False (`ptt.py:52`) | **true** (`linux-voice-access.toml:73`) | bool | off = byte-identical static path (`vad.py:228-230`) |
| `end_silence_short_s` | 0.5 (`ptt.py:53`) | 0.5 | clamp 0.3–1.5 (`ptt.py:54`) | "below 0.3 s sherpa cannot confirm the close and room noise starts ending commands" (`ptt.py:304-306`) |
| `end_silence_long_s` | 1.5 (`ptt.py:55`) | 1.5 | clamp 1.0–3.0 (`ptt.py:56`) | lower bound: "the owner-tuned dictation window must not be shrunk below a conversational breath"; upper: bounds the last paste of a long utterance (`ptt.py:306-308`) |
| `long_after_s` | 2.0 (`ptt.py:57`) | 2.0 | clamp 0.5–5.0 (`ptt.py:58`) | "<0.5 s every two-word phrase counts as an 'utterance' and nothing gets the fast close; above 5 s even full sentences keep the fast close and dictation starts splitting" (`ptt.py:308-310`); cross-layer effects: finding F-1 |
| (cross-check) | — | — | short ≥ long raises at startup | "the fast close would fire after the long window had already expired" (`ptt.py:331-334`) |

### 1.6 `rescue.py` — EnergyRescuer (HS-76.18)

**What it does.** A floor-relative energy catcher fed the RAW pre-denoise frames: each
160 ms frame becomes an RMS dBFS value; the noise floor is the p20 of a rolling 30 s window;
a burst opens ≥ floor + `min_snr_db`, closes after ~250 ms sub-floor, is dropped if longer
than 2.5 s ("probably dictation"), and is returned with ±0.5 s context sliced from a bounded
ring (`rescue.py:13-49`, `rescue.py:232-300`). A speech-mode latch marks dictation-length
loud runs so mid-sentence bursts are dropped (`rescue.py:32-40`, `rescue.py:258-280`). It
never transcribes, never pastes, never persists audio; the candidate's decode happens in
the worker through the command gate, and every miss is dropped, never routed to the ASR
(`daemon.py:1346-1365`).

**Field failure it guards.** Word-class recall, verbatim: "the silero VAD misses isolated
100-200 ms words ('up') entirely — no vad_onset event at any threshold down to 0.1 — while
the same windows decoded by the vosk restricted-grammar gate hit 11/11. The live VAD sees
the CLEANED stream; the denoise stage attenuates exactly these short words (HS-76.17). So
the rescue taps the RAW pre-denoise frames" (`rescue.py:3-9`). Provenance is host-bench
measurements `tests/bench/results/vad-preroll-2026-11-24.md` and
`bench/find_missed_utterances.py` (now `tests/bench/`) *[unverified — original bench note]*.
Offline replay of the same detector is the product of `missed_speech_audit.py`, which
"replays the audio through the PRODUCTION detector … and RANKS the bursts that no VAD event
covers" (`missed_speech_audit.py:1-11`, pinned by `tests/test_missed_speech_audit.py`).

**Tests.** `tests/test_rescue.py` (docstring `tests/test_rescue.py:1-30`): (a) state machine
on synthetic audio — open/close/warmup/cap, floor tracking on ramped noise, gap merge,
reset; (b) LiveSession wiring on fakes — candidate → gate-only decode → one paste of 'up';
non-match → zero pastes AND zero transcribes; VAD overlap → suppressed; disabled/gate-less
→ no rescuer; offer-delay ordering, hold replacement, miss-fires-after-hold; (c) real vosk —
the four missed-'up' fixtures from `debug-captures/session-20261124T203048` match 'up' 4/4
under the live 8-phrase map, the session's noise-floor minute matches nothing; (d)
double-fire guard — a VAD-claimed 'page down' is never rescue-decoded, and a standalone
rescue decode matches 'page down', not 'down'. The word-strict matching cases
(`'down down' matches neither word once nor twice`, `'end' alone fires; 'the end of the
meeting' (3.0 s) does not`) pin the gate's word rules through this file too.

**Knobs.** Only three are config keys; the rest are module constants the loader clamps or
the class clamps directly.
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `[commands].energy_rescue` | True (`daemon.py:1682`) | unset → **true** (no `[commands]` table in `linux-voice-access.toml`) | bool | off = byte-identical pre-rescue frame path (`daemon.py:220-222`) |
| `rescue_min_snr_db` | 8.0 (`rescue.py:61`, `daemon.py:137`) | 8.0 | clamp 4–16 (`rescue.py:62`) | "below 4 the room's own transients open bursts, above 16 the target words stop being catchable" (`rescue.py:20-24`); the missed words measured 12–18 dB over a −41 dBFS floor |
| `rescue_offer_delay_s` | 0.5 (`daemon.py:156`) | 0.5 | clamp 0–2 (`daemon.py:157`) | decision-30 (board): the 1.0 s floor was latency, not guard — "163/168 offers … sat out the whole timer while the `in_utterance` veto had already released the audio"; "above 2 s the hold starts eating the 0.3–0.8 s command-cadence bursts rescue exists to catch" (`daemon.py:139-155`, `docs/DESIGN.md:1505-1514`) |
| `close_ms` | 250 (`rescue.py:63`) | not exposed | clamp 150–500 (`rescue.py:64`) | burst-close hangover, frame-quantized (`rescue.py:141-143`) |
| warmup / cap / context / window / p20 | 2.0 s / 2.5 s / 0.5 s / 30 s / 0.20 (`rescue.py:65-70`) | not exposed | ctor args | cap drop ⇒ dictation never enters the gate lane (`rescue.py:289-293`); context mirrors `GATE_CTX_S` (finding F-5) |
| speech-mode latch | `speech_mode_s = long_after_s` (daemon wires, `daemon.py:987-989`); `SPEECH_GAP_S=0.4`, `SPEECH_MODE_END_S=1.0` (`rescue.py:77-78`) | — | 0.0 disables | owner ruling 2026-11-24: "speech mode kills command detection" (`rescue.py:32-40`) |

### 1.7 `commandgate.py` — vosk routing decode

**What it does.** Decodes a segment's continuous context slice with the command map's
phrases as a closed vocabulary (plus `[unk]`), then matches the decode with difflib ratio
≥ 0.7 (multi-word) or exact-single-word-only + ≤ 1.3 s speech (single words). On a match
`text()` returns THE MAP PHRASE; on a miss it returns the raw decode, which the caller
drops (`commandgate.py:1-33`, `commandgate.py:112-176`). It decides routing only: "its text
never reaches a paste as heard" (`commandgate.py:22-27`).

**Field failures it guards.** Two named failures: "Parakeet mishears short 'page down'
clips and pastes them as dictation" (`commandgate.py:5-6`), and the single-word hijack: "a
full sentence containing an audible /daʊn/ decodes to the word through the closed
vocabulary (owner field log 2026-11-24 21:43 — ten utterances, ten hijacks)"
(`commandgate.py:71-74`) — hence `WORD_SPEECH_MAX_S = 1.3` (`commandgate.py:83`). The
winning config (restricted grammar + 0.7 floor, "noisy 14/14, quiet 10/10, dictation guards
0/2") is the sweep in `tests/bench/results/gate-tune-2026-11-24.md` (`commandgate.py:2-3`).

**Tests.** `tests/test_gate.py` in three parts (docstring `tests/test_gate.py:1-30`): fake
plumbing (match pastes phrase + skips the engine; non-match text NEVER pasted; a raise
disables the gate for the session with one line; `gate=None` byte-identical); unit match
rules (cross-talk zero, `'[unk] page down' still fires`, strict single words, `'back' vs
'go back' 0.727` attractor guard); real vosk regression on every `tests/audio/pagedown*`
fixture: 10/10 quiet + 14/14 noisy raw AND denoised, both dictation guards stay off.

**Knobs.**
| knob | default | shipped | bounds | what breaks at the bound |
|---|---|---|---|---|
| `FUZZY_RATIO` | 0.7 (`commandgate.py:69`) | not exposed | class constant | "0.7 is the sweep's floor — 'page down' (0.78) fires, 'pitch down' (0.63) does not" (`commandgate.py:14-16`); lower ⇒ near-strings fire, higher ⇒ noisy decodes stop firing (sweep tables) |
| `WORD_SPEECH_MAX_S` | 1.3 s (`commandgate.py:83`) | not exposed | class constant | "measured real words run to ~0.8 s, so 1.3 s rejects sentences" (`commandgate.py:76-78`); also the rescue word-class cap (`daemon.py:1141-1146`) |
| `GATE_CTX_S` | 0.50 s (`daemon.py:279-283`) | not exposed | class constant | "0.5 s passes 14/14 noisy + 10/10 quiet fixtures; real adjacent audio, never zero padding" (sweep measured silence padding "strictly weaker", `commandgate.py:106-111`) |

### 1.8 `decide.py` — the words decision

**What it does.** Pure routing rules over data, no effects: `segment_route` orders the
live-segment rules (one-utterance-one-command skip → gate wired check → speech-mode skip →
gate decode → match or transcribe) and `utterance_route` the finished-transcript router
(lock, mode switch, dictation demotion, console decline, args capture, hint dialogue,
miss-refuse) (`decide.py:47-105`, `decide.py:107-181`). The rules "live here once" so tests
and the corpus runner call the same functions (`decide.py:1-10`).

**Field failures it guards.** Rule 1 and the speech-mode skip are the same double-fire
class: "A mid-sentence phrase whose restricted decode contains a map phrase must never
route the whole segment (the live double-fire bug); the sentence is transcribed instead"
(`decide.py:57-60`). The delivered-skip rule is the ledger direction of the HS-76.18
double-fire bug ("a rescue fires ~0.5 s before the same utterance's segment closes, so the
segment always won the second paste", `daemon.py:421-428`). Provenance is the code comments
*[unverified — no separate decision file for the move]*; the module was extracted so the
corpus runner could drive production decisions (`git log`: "test(corpus): production-session
audio runner; decisions moved to decide.py").

**Tests.** Routing semantics are pinned through `tests/test_gate.py` part 1 (match → paste +
engine skip; non-match → engine text; raise → disable once) and `tests/test_rescue.py` b/d
(delivered skip, containment, `dup_phrase`); `decide.py` itself has no dedicated test file —
its branches are reached only through the LiveSession seams *[finding F-6: the module's own
docstring advertises "a test … calls the same functions", but no test imports `decide`
directly]*.

**Knobs.** None; the only tunable entering the rules is `long_after_s` (via the caller),
which is a `[ptt]` key — see F-1.

### 1.9 `activation.py` — NOT a detection layer (naming trap)

**What it does.** The Wayland-proof session trigger: a D-Bus service
(`org.linuxvoiceaccess.Activation.Toggle`) answered on the daemon's session bus, adapting the
daemon's own `press()/release()` pair plus a `session_open` predicate into one stateless
toggle (`activation.py:1-30`, `activation.py:160-185`). Lock-gate refusal, tray state and
debug events are press()/release() internals it cannot bypass (`activation.py:10-17`).

**Field failure it guards.** Wayland: only the compositor delivers keys, and "An evdev read
would machine-wide-keylog every other key to catch one" (`activation.py:23-29`); the
double-toggle hazard ("shortcut" source means the daemon never constructs the `Ptt` —
"the shortcut IS the trigger, so one press is exactly one toggle", `activation.py:20-23`).
Cards: VS-33 (bound activation), VS-38 (single toggle brain shared with the tray),
decision-8 (`backlog/decisions/decision-8 - Voice-activation-on-Wayland-D-Bus-Toggle-service-KDE-command-shortcut.md`).
It is part of the *trigger* lane, upstream of capture, and shares no state with the
detectors except `LiveSession.is_open` (`daemon.py:445-451`).

**Tests.** `tests/test_activation.py`: config reader (invalid source fails like
`ptt_mode`), `make_toggle` adapter texts, raising handler → `error:` line not a crash,
`build_synced_toggle` engage/disarm sync, shortcut source ⇒ `Ptt` never constructed,
headless-import purity (no pynput, dbus-fast wrapped) (docstring
`tests/test_activation.py:1-21`).

**Knobs.** `[ptt].source` — "listener" default, shipped "shortcut"
(`activation.py:71-73`, `linux-voice-access.toml:53`); an invalid value raises at startup rather than
falling back, because "which key path arms the mic is a safety behaviour"
(`activation.py:94-104`).

**Verdict-relevant note:** the card lists `activation.py` among the detection layers, but
nothing in it inspects audio. Any "simpler detector" discussion that counts it as a layer
of the detection stack overstates the stack by one. See finding F-7.

### 1.10 `LiveSession` glue (`daemon.py`) — the ordering that makes the layers work

Not a detector itself, but three of its mechanisms ARE behavior the reduction verdict has
to preserve:

- **Reader ordering** (`daemon.py:1043-1193`): rescue taps the raw frame BEFORE the stage;
  the gate ring appends the frame the VAD will see; segments are ringed into
  `_rescue_emitted` before the offer check runs the same frame — "offer AFTER this frame's
  emissions were ringed" (`daemon.py:1188-1192`).
- **Offer gate** (`daemon.py:864-922`, `daemon.py:1085-1193`): a closed candidate is held
  `rescue_offer_delay_s` of real audio; an `in_utterance` veto defers it while the
  segmentation pipeline still owns the audio (`vad.py:329-338`); the VS-100 speech-class
  release bypasses both when the open utterance already holds ≥ `long_after_s` of speech
  (`daemon.py:1124-1160`, decision-31 board / decision-32 DESIGN). Then two guards:
  speech-mode drop (frozen at burst close, `daemon.py:1094-1100`) and emitted-bounds
  overlap (±0.15/0.30 s, `daemon.py:300-308`, `daemon.py:909-918`).
- **Ledgers** (`daemon.py:411-436`, `daemon.py:1245-1276`, `daemon.py:1400-1422`):
  `_rescue_delivered` (worker skips a word segment whose audio a rescue already delivered),
  `_contained_delivered` (whole span inside a delivered window — VS-100), `_rescue_fired`
  (same-phrase repeat over overlapping windows, `daemon.py:1403-1412`). "one-utterance-one-command"
  is distributed across these three rings plus `decide.segment_route` rule 1.

---

## 2. INTERACTION MAP

### 2.1 The segment pipeline (live mode, shipped config)

```mermaid
flowchart TD
  MIC["pw-record child"] -->|"160 ms frame (FRAME_S)"| RAW["raw frame tap"]
  RAW --> TEE["debug tee + dead-input peak check"]
  RAW -->|"RAW frames (never denoised)"| RESC["EnergyRescuer p20 floor, burst open/close, speech-mode latch"]
  RAW -->|"if [denoise].enabled"| DEN["DenoiseStage gate + AGC + limiter"]
  DEN -->|cleaned frame| VADIN["segmenter input"]
  RAW -->|"flag off"| VADIN
  VADIN --> VAD["StreamVad sherpa silero (threshold, min_speech) + hold-and-merge (dynamic) + preroll ring (PAD_S floor)"]
  VADIN --> GRING["gate rolling copy GATE_RAW_CAP_S = 8 s"]
  RESC -->|"candidate (raw + 0.5 s ctx)"| OFFER{"offer gate: 1. offer floor 0.5 s 2. in_utterance veto 3. VS-100 speech-class release"}
  VAD -.->|"emitted bounds ring (_rescue_emitted, 16 deep)"| OFFER
  OFFER -->|"survives speech_mode + overlap guards"| Q["session queue"]
  VAD -->|"segment + SegmentBounds (+ gctx slice)"| Q
  Q --> W["worker: decide.segment_route"]
  Q -->|rescue candidate| RR["_rescue_route gate decode ONLY"]
  GRING -->|"[lo−0.5, hi+0.5) slice"| W
  W -->|"command"| P["paste map phrase"]
  W -->|"speech_mode / delivered / miss → transcribe"| ASR["parakeet"] --> P2["paste text + ' '"]
  RR -->|match| LED["ledgers: _rescue_delivered / _rescue_fired"] --> P
  RR -->|"every miss → drop"| X["(never reaches ASR)"]
  W -.->|"delivered-ledger skip (overlaps/contained)"| LED
```

### 2.2 Where one knob silently changes another layer

| # | Knob | Layer it names | Other layers it actually moves | Evidence |
|---|---|---|---|---|
| F-1 **HIGH** | `long_after_s` | dynamic end-silence hold classification (speech ≥ this holds for the long window) | (2) `EnergyRescuer` speech-mode latch — the daemon wires `speech_mode_s=self._long_after_s` so the command lane stands down on dictation runs; (3) `decide.segment_route` speech-mode skip — segments ≥ this never touch the gate; (4) VS-100 speech-class release threshold for rescue offers | `daemon.py:381-385`, `daemon.py:987-989`, `daemon.py:1262-1268`, `daemon.py:1141-1146`, `decide.py:75`, `vad.py:556-562`. One integer redefines the command↔dictation boundary in four places at once; no test pins all four uses together. |
| F-2 **MED** | `min_speech_duration` (0.10, clamp 0.05–0.5) | VAD confirmation floor | `DETECT_LAG = 0.42 s` is hard-wired as "min_speech_duration confirmation + window quantization; measured identical on all 14 owner-corpus utterances" — the lag scales with the confirmation floor. Raising the floor above the shipped 0.10 lengthens onset surfacing past `DETECT_LAG`, and the dynamic hold's "watertight merge window" argument (`vad.py:35-38`, `vad.py:556-571`) silently loses its guarantee: a continuation audible but not yet visible at release could split into two emissions. [inference from the measured semantics; direction derivable, magnitude not] | `vad.py:27-38`, `vad.py:545-555`, `ptt.py:61-62` |
| F-3 **MED** | `vad_threshold` | VAD sensitivity | Rescue traffic volume: more segments open → the `_rescue_emitted` ring suppresses more candidates → the rescue lane degrades invisibly without any rescue knob moving. The shipped 0.3 was tuned against noise-only segments (`linux-voice-access.toml:55-63`); raising it re-creates the exact miss class rescue exists for, while the 4–16 dB SNR clamp gives no warning that the VAD lane, not rescue, is now failing. | `daemon.py:909-918`, `linux-voice-access.toml:55-63` |
| F-4 **MED** | decision-number drift (denoise 29/30, rescue 31/32) | documentation | Code comments cite DESIGN.md changelog numbers that collide with different board decision files: `denoise.py:2-4` says ON by "decision-30" while board decision-30 is the rescue offer delay (`backlog/decisions/decision-30 - Rescue-offer-delay…`); `linux-voice-access.toml:103` cites "decision-30, reversing decision-29" while board decision-29 is the 160 ms frame. DESIGN itself flags the offset at 31/32 ("decision-31 (board decision-30)", `docs/DESIGN.md:1505,1515`) but not at 29/30. Provenance tracing from code hits the wrong decision file. |
| F-5 **LOW** | `GATE_CTX_S` 0.5 s | gate slice around a segment | Mirrored by `rescue.CONTEXT_S` (0.5 s, `rescue.py:67-68`) and by the rescue burst cap/ring geometry ("the 3 s a burst can occupy at most", `rescue.py:11-14`). Gate re-tuning must move `CONTEXT_S` in lockstep or rescue candidates arrive under-tuned for the same matcher. |
| F-6 **LOW** | `FRAME_S` | recorder frame tick | Rescue and denoise each hardcode 2560 samples as their own constant (`rescue.py:56-57`, `denoise.py:45`), with the coupling documented only in comments. They survive a mismatch (rescue buffers to its own frame, `rescue.py:225-231`; denoise emits fixed FRAME steps, `denoise.py:281-289`), but every timing quantization (close frames, warmup frames, AGC ramps, the VS-3.19 `held_s` contract) silently changes granularity, and `decision-29`'s measurement already shows why a change is tempting but pointless. `GATE_RAW_CAP_S`' geometry comment counts `end_silence_s` of the static path ("the shipped 1.5 s end silence … covers every segment up to 6.0 s", `daemon.py:284-297`) while the shipped config runs dynamic mode, where the detector closes at 0.5 s and the hold machine can delay an emission by up to `long + DETECT_LAG ≈ 1.9 s` instead — the cap still covers, but the stated invariant no longer matches the shipped config. |
| F-7 **LOW** | — | naming | "activation" (D-Bus door), "activation gate" (card wording), "gate" (command gate), "paste gate" (`[exec].paste_gate`) and "offer gate" are five different doors with three words. The card's own phrasing ("activation gate", "energy VAD vs activation gate deciding the same question") pairs two modules that decide different questions: `activation.py` decides *when a session is armed*; the energy/`decide` pair decides *whether audio is speech and which lane it routes* — see §3. |
| F-8 **LOW** | `preroll_s` | segment slice start | Gate eligibility near session start: `_gate_slice` returns None "whenever a truthful slice cannot exist… the left edge before session sample 0" (`daemon.py:845-850`). `lo` includes the preroll back-fill, so with `preroll_s = 1.0` the first segment of a session only gets a gate decode if its onset is > 1.0 s + 0.5 s after the press — with PAD_S alone the bound was 0.15 + 0.5. First-utterance commands spoken immediately after arming lose gate routing earlier than the config reader would suggest. [derivation from the two code rules; not a measured regression] |

### 2.3 Ordering/timing couplings a maintainer could get wrong

1. **Rescue must tap before the stage.** "the rescue taps the RAW pre-denoise frames"
   because the stage attenuates the very words it catches (`rescue.py:6-9`,
   `daemon.py:1051-1062`). Reordering the two lines in `_read` would silently re-introduce
   HS-76.17 with no test that checks the tap order directly (only the RAW-content
   `check("candidate audio is RAW …")` in `tests/test_rescue.py` catches it downstream).
2. **Ring-before-offer.** The offer check must run after the current frame's emissions are
   appended to `_rescue_emitted`; the shipped code comments the rule ("offer AFTER this
   frame's emissions were ringed", `daemon.py:1188-1192`). Moving the block changes which
   side wins a same-frame race and would re-open the double-fire class the 250 ms
   close-advantage note describes (`daemon.py:140-143`).
3. **Speech-mode flag frozen at close.** The latch state is captured when the burst closes
   and travels with the candidate, because the offer-delay hold "always outlives the quiet
   that ends the latch" (`daemon.py:870-877`, `daemon.py:1094-1100`). Reading
   `.in_speech_mode` at offer time "would resurrect every mid-sentence candidate"
   (`daemon.py:872-876`).
4. **Hold consumes nothing.** A pending dynamic hold keeps its audio in `_raw` until it
   emits, which is what makes merge re-slicing continuous audio and keeps the duplication
   guard (`_consumed` = previous emitted hi) honest (`vad.py:62-71`, `vad.py:427-432`,
   `vad.py:589-612`). Any future "release early" shortcut that consumes a held span would
   corrupt both the merge slice and the preroll guard.
5. **`seg.samples` excludes trailing silence.** The whole hold machine is anchored on the
   measured fact that `raw_end` is the true end of speech, not the close point
   (`vad.py:511-530`), re-proved by a shipped fixture probe. A sherpa/model update that
   changed that semantics would not raise; it would silently add one window of silence to
   every `true_end`, shifting every deadline. The probe in
   `tests/test_dynamic_end_silence.py` is the guard — it must never be skipped silently on
   a host where sherpa exists.
6. **One shared clock.** Suppression math only works because stage output preserves frame
   length, so raw and cleaned sample indices coincide ("stage.feed preserves frame length,
   so cleaned and raw sample indices coincide", `daemon.py:1081-1083`). A denoise change
   with latency (a lookahead hop) would desynchronize the rescuer's positions, the bounds,
   and all three ledgers at once — `decision-29` already observed the small version of this
   ("the cleaned stream also trails the raw feed by under a denoise hop, wobbling rescue
   bookkeeping", board decision-29 Context).

---

## 3. REDUCIBILITY VERDICT

### 3.1 Genuine overlaps

- **`EnergyRescuer` vs `StreamVad`: not redundant — complementary detectors with the same
  job.** Both answer "is someone speaking, and where". The overlap is total in purpose and
  near-zero in mechanism: silero misses 100–200 ms words *at every threshold* (0.1 included)
  while the floor-relative energy detector catches them (`rescue.py:3-6`). Deleting either
  side today fails a pinned behavior: delete rescue → the four missed-'up' fixtures stop
  firing (`tests/test_rescue.py` §c); delete the neural side → every pasted segment loses
  its close event and dictation ordering. The stack is a convolution only in the sense that
  the recall problem was patched with a second detector instead of fixing the first.
- **Preroll vs rescue re-audio: no overlap, one shared mechanism.** Preroll back-fills the
  head of audio the VAD *did* claim; rescue recovers audio it never claimed. What they
  duplicate is code, not behavior: three separate bounded-raw-ring implementations
  (`vad.py` preroll ring `vad.py:243-255`/`_take` `vad.py:452-466`; `rescue.py` ring
  `rescue.py:151-154`/`_step` `rescue.py:232-241`; `LiveSession._raw_buf` ring
  `daemon.py:822-834`) with the same extend/truncate/base-advance logic. That is a tidy
  target, not a merge of lanes.
- **"Energy VAD vs activation gate": a category error (F-7).** `activation.py` never sees
  audio. The real same-question pair is the **dynamic end-silence classification** and the
  **decide/gate speech-mode skip**: "speech ≥ `long_after_s` is transcription-class" is
  decided three times — in `_pop_dynamic` (`vad.py:556-562`), in the worker's
  `segment_route` skip (`decide.py:75-77` via `daemon.py:1262-1268`), and in the offer
  gate's speech-class release (`daemon.py:1141-1146`). Three copies of one predicate are the
  clearest candidate for consolidation without behavior change.
- **`DenoiseStage`: the only layer whose measured verdict is neutral.** Disabled: "0
  regressions, 0 improvements and an identical 7.1% dictation WER"
  (`docs/DESIGN.md:1479-1483`). Enabled: kept for a 2-word lane shift observed on one take
  (`docs/DESIGN.md:1498-1502`). It is also the dominant CPU cost of the detection path
  (0.21 core vs ≤ 0.02 for everything else, `tests/bench/results/perf-2026-12-14/README.md:92-104`).
  Its own changelog entry says the reversal is "one take deep: if the VS-99 noisy-room take
  or a bigger sample contradicts this, re-open the question" (`linux-voice-access.toml:105-108`).

### 3.2 Behaviors a merged detector must preserve (the pinned list)

Any replacement must ship green versions of all of these; they are the contract:

1. Bare 100–200 ms command words fire as commands (rescue fixtures: 4/4 'up';
   `tests/test_rescue.py` §c).
2. Word-strict matching: near-strings and longer speech never fire single words
   (`tests/test_rescue.py` d + `'end'/'the end of the meeting'` checks; `commandgate.py:71-83`).
3. Gate text never pasted on a miss; only map phrases paste (`tests/test_gate.py` part 1).
4. One utterance → at most one command, in both directions: rescue-then-VAD-skip
   (`_rescue_delivered` + `decide` rule 1) and VAD-claimed-then-rescue-suppress
   (`_rescue_emitted` overlap ring) (`daemon.py:299-308`, `daemon.py:419-436`,
   `tests/test_rescue.py` b/d).
5. Fast close for commands, breaths preserved in dictation, and chunk equivalence:
   same chunk count and same [raw_start, raw_end) within 20 ms between static and dynamic
   (owner ruling, `tests/test_dynamic_end_silence.py`, `vad.py:222-230`).
6. Word heads survive slicing (preroll slice-start and duplication-guard checks;
   `tests/test_preroll.py`).
7. Gate slice = real adjacent ±0.5 s context, never zero-padded, absent rather than lying
   (`daemon.py:836-856`, `commandgate.py:106-111`).
8. Mid-sentence map phrases must not hijack: speech-mode gate skip (`decide.py:57-60`,
   `tests/test_rescue.py` HS-76.13 guard case).
9. Rescue misses never reach the ASR; rescue never persists audio
   (`daemon.py:1346-1365`, `rescue.py:10-12`, privacy invariants `daemon.py:253-258`).
10. Kill switch and lock gate cut every lane including rescue (`daemon.py:1302`,
    `daemon.py:1413-1420`; `tests/test_gate.py` "kill during the gate call").
11. Fail-closed sentinels: unmeasurable open-speech returns −1.0, never `inf`
    (`daemon.py:949-962`, decision-31 board: the `inf` fallback "passed its own >= test").
12. Byte-identical degradation paths: `denoise=False`, `energy_rescue=False`, `gate=None`
    each reproduce the pre-feature frame path (docstrings `daemon.py:183-186`,
    `daemon.py:220-222`, `tests/test_gate.py` "gate=None").

### 3.3 Verdict: keep-and-tidy now; two real merge candidates, one retire candidate

The evidence does **not** support merging detector layers today, because the two detectors
guard disjoint failure sets (silero's word-miss vs energy's dictation-blur, each pinned by
different fixtures). What the evidence does support, in order of confidence:

1. **TIDY (keep):** collapse the three "≥ `long_after_s` ⇒ transcription-class" predicates
   into one named function used by `_pop_dynamic`, `segment_route`, and the offer gate
   (F-1/F-3.1); extract the duplicated bounded-raw-ring into one helper; pin the
   multi-site uses of `long_after_s` in one test. Behavior-neutral; every listed test keeps
   passing because behavior does not move. Risk to pinned tests: ~none, but §3.2 items
   3.5/3.8 must stay green (they exercise the merged predicate).
2. **MERGE candidate (defensible, needs a decision, not this review):** retire
   `DenoiseStage` behind its flag. A/B is measured neutral on verdicts and latency, its
   retention argument is one take deep, its cost is ~85% of detection-path CPU
   (`perf-2026-12-14/README.md:92-104`), and it permanently tethers the rescue lane's raw
   tap and the index-sharing invariant (2.3.1, 2.3.6). This is owner decision territory
   (decision-30 DESIGN reversed decision-29 DESIGN the same day); the honest evidence
   position is: keep the flag ON only until VS-99's noisy take lands, then let the
   scoreboard decide once.
3. **REPLACE candidate (measurement question, see §4):** the rescue lane plus its offer
   gate and three ledgers (~530 lines of `rescue.py` + the offer/ledger machinery in
   `daemon.py`) exist entirely because the primary detector has a word-recall hole. If a
   detection front-end closes that hole with margin, the whole command-lane-race apparatus
   becomes dead weight — that is the one true reducibility on offer, and it is a swap, not
   a merge. Until such a detector is demonstrated on this box's corpus, every line of it is
   load-bearing.

---

## 4. CANDIDATE FRAMINGS (analysis only — no measurements taken here)

The repo already owns the settlement machinery: the 17/18-take corpus replay through
`tests/bench/run.py` + `compare.py` under the no-trade rule (any baseline-pass →
candidate-fail is exit 1, `docs/DESIGN.md:1488-1491`) plus `tests/bench/perf_probe.py`
stage-CPU accounting (`tests/bench/results/perf-2026-12-14/README.md`). VS-97 AC2/AC4 make
that compare gate the acceptance bar for anything adopted, so "what measurement would
settle it" below means: run that gate, plus the named extra.

### 4.1 Neural VAD swap (Silero-class → a more sensitive model or post-processor)

Framing note: the stack is *already* Silero-class (`vad.py:1-5`, `vad.py:91-99` loads
`models/silero_vad.onnx`, ~2 MB, license: Silero model weights are free for non-commercial
use under the Silero license; sherpa-onnx is BSD-3 *[unverified — vendored weights not
audited in this review; VS-97 AC3 requires the license check before trusting any
projection]*). "Swap" therefore means a different neural model (e.g. a newer
Silero release, a pyannote-style segmentation model, or sherpa's other detectors) or the
same model with a confidence-output post-processor — not "add a neural VAD".

- **Layers it deletes:** `rescue.py` entirely (lane, latch, offer gate, `_rescue_emitted`
  overlap guard) and potentially the preroll ring (a model whose onsets don't lag makes
  PAD_S + a smaller floor sufficient). The `_rescue_delivered`/`_rescue_fired`/
  `_contained_delivered` ledgers, the offer floor, the `in_utterance` veto and the VS-100
  release all exist only to arbitrate two detectors racing the same audio
  (`daemon.py:139-155`, `daemon.py:419-436`) — one detector removes the race.
- **Behaviors it must reproduce:** §3.2 items 1 (word recall *at threshold 0.3 on this
  mic*, with the 0.5→0.3 margin history as the prior: "noise floor ~−30 dBFS leaves only
  5–8 dB speech margin", `linux-voice-access.toml:55-62`), 5 (chunk equivalence against the current
  machine), 6 (word heads), 8 (no mid-sentence hijack — the gate skip stays regardless),
  and false-activation zero on the ambient takes (decision-29's no-trade bar).
- **Migration risk:** the whole suppression geometry is sample-index arithmetic pinned to
  sherpa's measured semantics (2.3.5) — a new model invalidates `DETECT_LAG` (F-2), the
  `raw_end == true_end` anchor, and the ±0.15/0.30 suppression windows simultaneously. The
  preroll ring was explicitly sized to "survive a future VAD swap whose onset reporting is
  worse" (`vad.py:213-216`), so the swap has a designated safety margin to fall back on.
  Host CPU must respect the Strata coexistence rule (`linux-voice-access.toml:14-17`, OMP threads 4).
- **Measurement that settles it:** recall sweep on the exact failure set — the missed-word
  windows of `debug-captures/session-20261124T203048` plus the 32-word fixture set behind
  `vad-preroll-2026-11-24.md` — must catch at ≥ the rescue lane's 11/11 with zero noise
  opens on the 300 s quiet capture, then full compare-gate run (verdicts + latency +
  ambient silence) and a `perf_probe` pass for CPU. Anything less and rescue stays.

### 4.2 Confidence-driven segmentation

Replace the binary-pop + hold-and-merge state machine with a per-frame confidence stream,
and let segmentation close points (and later the command/transcribe routing) consume the
score trace directly — e.g. hysteresis thresholds for open/close, and duration + score
integrals replacing the `long_after_s` classification, possibly with ASR/gate confidence
feeding routing instead of the duration rule.

- **Layers it deletes:** the `_pop_dynamic` hold-and-merge machine and `DETECT_LAG`
  (`vad.py:503-588`, `vad.py:27-38`), the three-site transcription-class predicate (merged
  into one scoring rule), and one detector rebuild path (`_build_detector` per
  `end_silence_s` change, `vad.py:257-276`). sherpa's Python-facing `SpeechSegment`
  interface would need the raw probability trace (its C buffer exposes only popped
  segments *[unverified — interface capability not probed here]*) — a real feasibility
  unknown for this framing.
- **Behaviors it must reproduce:** §3.2 item 5 (the owner's chunk-equivalence ruling is the
  hardest: fast command close AND breath merge AND identical chunk boundaries — today
  guaranteed by construction, would become an emergent property), 1/2 (word class
  survives), 4 (one-utterance-one-command across the lanes).
- **Migration risk:** highest of the four — it removes the two *measured* anchors (2.3.5)
  and turns a constructively-correct machine into a tuned threshold surface. Every clamp
  today encodes a failure bound (`ptt.py:303-310`); a confidence surface re-opens all of
  them at once.
- **Measurement that settles it:** replay both machines over the corpus emitting chunk
  lists; require equivalence on boundaries (≤ 20 ms, the shipped tolerance) and the
  latency gain of the short-chunk close (measured at −0.96 s, `linux-voice-access.toml:68-69`)
  preserved or beaten, at zero new ambient activations.

### 4.3 Donor pattern adoption (vocalinux / voxd / Dictee / neru)

AGENTS scope note: "Dictation tools (vocalinux, voxd, Dictee) and grid engines (neru) are
reference/donor code — read freely, respect licenses (AGPL: read OK, linking requires the
same license), do not fork them into the daemon" (`AGENTS.md:67-69`). Precedent of the
sanctioned pattern: VS-53 adopted the voxtype *idea* (dead-input guard) as an independent
implementation with a cited comment, not imported code (`daemon.py:119-124`,
`daemon.py:1171-1177`).

- **Layers it deletes:** nothing by import — donors are whole pipelines; the only
  admissible adoption is a *pattern* (their VAD choice, their energy fallback, their
  end-of-speech rule), and each such pattern lands back in one of framings 4.1/4.2 with
  this repo's tests around it. As a detector-simplification route it is a wrapper, not an
  alternative.
- **Behaviors it must reproduce:** all of §3.2 — donor designs do not get exemptions, and
  the repo-specific ones (lock gate parity, kill switch, ledgers, privacy bounds
  `daemon.py:253-258`) exist in no donor.
- **Migration risk:** licensing (any AGPL-derived code would relicense the daemon or is
  excluded outright) plus the "do not fork" rule; the practical risk is re-importing the
  exact failure classes already pinned here, since the pinned failures were measured on
  THIS mic and room, not theirs.
- **Measurement that settles it:** the same compare-gate run as 4.1; nothing donor-specific
  needs inventing. Only worth running for a donor whose detector beats 4.1's candidates on
  the word-recall set.

### 4.4 Keep-and-tidy

Keep all layers; execute §3.3 item 1 (single transcription-class predicate, one ring helper,
one test pinning `long_after_s`'s four uses, comment fixes for F-4/F-6/F-7, `GATE_RAW_CAP_S`
comment re-derived for dynamic mode). Optionally fold the denoise question into the VS-99
take (§3.3 item 2) instead of deciding now.

- **Layers it deletes:** zero (code duplication only).
- **Behaviors it must reproduce:** the full §3.2 list is already pinned; tidy work must
  leave every test green *unmodified* — that is its acceptance test.
- **Migration risk:** lowest. The residual risk is the one the card suspects: the stack
  stays a convolution and the next field failure adds layer N+1.
- **Measurement that settles it:** none beyond the standard suite — nothing user-visible
  moves. CPU cost stays at the measured floor (everything except denoise < 0.05 core,
  `perf-2026-12-14/README.md:92-104`).

**Defensible position from code evidence alone:** keep-and-tidy is the only framing this
review can recommend without a new measurement. The rescue-lane reduction (4.1) is the real
prize and it is strictly gated on a word-recall demonstration over §3.2 item 1's fixtures;
4.3 is a wrapper around 4.1/4.2 and barred from shortcutting via imports; 4.2 has the
highest behavior-preservation load and an unprobed interface prerequisite.

---

## 5. SUMMARY TABLE

| layer | guards (failure + provenance) | tests | knobs (shipped) | verdict |
|---|---|---|---|---|
| `capture.py` Recorder | dead air to engines / lost keyup (HS-76.2, `capture.py:1-9`) | `tests/test_live.py` §1,6 | FRAME_S 0.16 (decision-29: don't change) | keep |
| `denoise.py` | room noise → ASR; re-enabled for fewer rescue rides (HS-76.11; DESIGN decision-29→30 reversal, `docs/DESIGN.md:1477-1503`) | `tests/test_denoise.py` | enabled=true (was OFF); agc −14 | **retire candidate** — decide after VS-99's noisy take; cost 0.21 core |
| `vad.py` StreamVad (silero core) | no per-utterance close event (HS-76.5); "engines see speech only" (HS-76.2) | `tests/test_live.py`, dynamic test's real-sherpa section | vad_threshold 0.3; min_speech 0.10; end_silence 1.5 static | keep — core; replace only via 4.1 with measured word recall |
| preroll ring (`vad.py`) | clipped word heads / onset back-fill undershoot (HS-76.7, `tests/test_preroll.py:3-7`) | `tests/test_preroll.py` | preroll 1.0 (0.5–2.0) | keep; fold ring code into one shared helper |
| dynamic end-silence (`vad.py`) | commands slow vs dictation splits at breaths (HS-76.16; owner chunk-equivalence ruling) | `tests/test_dynamic_end_silence.py` | dyn ON, 0.5/1.5/2.0 | keep; merge candidate under 4.2 |
| `rescue.py` EnergyRescuer | silero misses 100–200 ms words at any threshold (HS-76.18, `rescue.py:3-6`) | `tests/test_rescue.py`, `test_missed_speech_audit.py` | ON, snr 8 (4–16), offer floor 0.5 (0–2) | keep today; **replace/retire iff 4.1 lands** — it dies with a fix to the core's word recall |
| offer gate + 3 ledgers (`daemon.py`) | double-fire both directions; VS-100 fast commands (HS-76.19, decision-30/31 board) | `tests/test_rescue.py` b/d | offer floor (shared with rescue) | keep; collapses automatically when the core's recall is fixed |
| `commandgate.py` | parakeet mishears command clips; word-phrase hijack (gate-tune sweep; owner log 2026-11-24, `commandgate.py:5-8,71-74`) | `tests/test_gate.py` | 0.7 ratio / 1.3 s word cap / ±0.5 s ctx (not exposed) | keep — orthogonal to detection; only consumer routing must stay gate-decoded |
| `decide.py` | mid-sentence phrase double-fire, rules "live here once" | via `test_gate.py`/`test_rescue.py` seams (no direct import — F-6) | none | keep; add direct unit tests |
| `activation.py` | Wayland trigger door (VS-33/VS-38, decision-8) | `tests/test_activation.py` | `[ptt].source` = shortcut | keep — NOT a detection layer (F-7); exclude from any detector reduction |
| LiveSession glue | ordering, clocks, privacy bounds (HS-76.5/13/18) | `tests/test_live.py` + wiring sections of the above | GATE_CTX 0.5; ring cap 8.0; suppress 0.15/0.30 | keep; the §2.3 invariants deserve named functions + one invariant test each |
