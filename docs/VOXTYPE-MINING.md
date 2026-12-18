# voxtype mining — dictation design research (VS-12)

Research card VS-12. Source studied: `peteonrails/voxtype` at the depth-1 clone of
2026-11-27 (`/tmp/voxtype`, Rust daemon + TUI + GTK/native OSDs, ~24.5k lines in `src/`).
voxtype is MIT licensed (`/tmp/voxtype/LICENSE`, "MIT License, Copyright (c) 2025 Peter
Jackson"), so both its design ideas and its code snippets are usable here with
attribution. Every voxtype claim below cites a file in that clone; every linux-voice-access claim
cites a file in this repo. Upstream self-descriptions (README marketing numbers) are
never repeated as fact; where mentioned they are labelled as upstream claims with a path.

Recommendation vocabulary in the tables: **adopt** = adopt-for-consideration as a
linux-voice-access work candidate; **reject** = not for linux-voice-access, reason given; **defer** = sound
idea, wrong stage or needs an owner ruling first. Effort is S/M/L of the linux-voice-access-side
work, not voxtype's.

## 1. Engine packaging and management

voxtype ships ten local engines plus remote endpoints. The engine list and per-engine
model catalog are one table in code (`src/model_catalog.rs:17-58`: whisper, parakeet,
moonshine, sensevoice, paraformer, dolphin, omnilingual, cohere, gguf, openvino); the
cloud Soniox engine sits beside them in `src/config/engines/soniox.rs`, and
`src/transcribe/remote.rs` speaks to OpenAI-compatible remote Whisper servers. GPU
selection is a compile-time feature gate: one helper registers the ONNX Runtime
execution providers in order TensorRT → CUDA → MIGraphX → CPU, and a runtime failure of
any GPU EP falls through to CPU invisibly (`src/transcribe/onnx_ep.rs:15-17,38-79`).
AMD MIGraphX support is a dedicated build recipe (`Dockerfile.onnx-migraphx`) plus a
model export script (`scripts/export-parakeet-onnx.py`). Binary variants (baseline /
avx2 / avx512 / vulkan / onnx / migraphx builds) are pre-built per tier and the backend
in use is auto-detected at runtime (`src/setup/gpu.rs:4-5,332-354`). The standout
operational detail: when a MIGraphX binary runs on a host without the ROCm libraries,
voxtype parses `ldd`-style output for `libmigraphx_c.so.3 => not found` and prints the
exact distro install command instead of silently running on CPU
(`src/setup/gpu.rs:79-138`, issue #444 cited in the comment).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| Code-registry engine+model catalog (`src/model_catalog.rs:17-58`) | Engine registry with per-engine `missing_reason()` diagnostics (`src/linux_voice_access/stt/engines.py:144,186,271,328`); parakeet/whisper/vosk + KWS (`docs/DESIGN.md:55-67`) | none — linux-voice-access already explains *why* an engine is unusable at startup, same goal, smaller scope | – | – | reject (equivalent exists) |
| EP fall-through chain TensorRT→CUDA→MIGraphX→CPU (`src/transcribe/onnx_ep.rs:15-17`) | CPU-only policy: `provider="cpu"`, threads pinned 4-8 for the GPU co-running LLM server (`src/linux_voice_access/stt/engines.py:345`; `docs/DESIGN.md:68-70`) | none — GPU inference is a deliberate non-goal while Strata owns the GPU | – | dependency | reject (design) |
| Runtime shared-library probe → exact install hint (`src/setup/gpu.rs:79-138`) | Static `missing_reason()` strings per engine (`src/linux_voice_access/stt/engines.py:144` etc.) | when sherpa-onnx/onnxruntime wheels break (the venv-drift failure mode already logged at `src/linux_voice_access/stt/engines.py:279`), print the concrete dnf/pip command like voxtype does | S | none | defer (packaging-stage polish) |
| Cloud engines as config options (soniox.rs, remote.rs) | none, by invariant (`docs/DESIGN.md:119-124`) | none | – | privacy | reject (privacy + FOSS rule) |

## 2. Spoken punctuation and inverse text normalization

This is voxtype's richest area. Spoken punctuation is one ordered replacement table
inside `TextProcessor::apply_spoken_punctuation` (`src/text/mod.rs:416-458`): ~40
phrases, multi-word first ("new paragraph" before "new line" before "period"),
word-boundary case-insensitive matching, and `ATTACH_*` sentinels so a dictated
"open parenthesis URL close parenthesis" attaches without stray spaces.
`TextConfig.spoken_punctuation` gates it (`src/config/text.rs:22-24`); default off
(`config/default.toml:292`). A related micro-feature, `smart_auto_submit`: saying
"submit" as the last word strips it and presses Enter — a trailing-punctuation-tolerant
regex (`src/text/mod.rs:180`) plus a cleanup pass that drops a dangling comma left by
"..., submit" (`src/text/mod.rs:395-412`).

Inverse text normalization ("twenty five dollars" → "$25") is a WFST converter wrapped
in a defensive gate. The module header explains why the naive converter damages prose
("no one knows" → "no 1 knows") and what the gate does: a sentence is offered to the
converter only when it contains a currency/time/unit trigger word, a per-word
NEVER_ALONE list blocks lone number words from becoming digits, and the rewrite is
reconciled word-by-word against the original (`src/text/itn.rs:1-22,27-62`,
`has_quantity_trigger`/`rewrite_is_safe`/`reconcile`). Gated off by default
(`src/config/text.rs:55-60`). Separately, for engines whose CTC output is bare lowercase
text, voxtype runs a multilingual xlm-roberta token classifier for punctuation +
true-casing (`src/text/punctuation.rs:1-40`) — loaded only for those engines
(`src/text/mod.rs:340-347`).

Stage order in `process_recording` is deliberate and documented: vocabulary → fillers →
replacements → spoken punctuation → disfluency/restart (they need real "." to key on) →
ML punctuation for CTC engines → sentence-break repair → ITN → replacements again
(`src/text/mod.rs:296-380`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| Ordered spoken-punctuation table with word-boundary matching (`src/text/mod.rs:416-458`) | none: Parakeet's native punctuation is pasted as emitted; no way to dictate a line break or comma (`src/linux_voice_access/executors.py` text route; `docs/DESIGN.md:78-93`) | a small `[dictation]` phrase→symbol table applied to the **dictation** route only, after the exact-phrase command match (grammar keeps priority); solves "new line" for terminal/chat targets where Parakeet inserts nothing | S | low (phrase collision with command map is ruled by exact-match-first) | **adopt** |
| `smart_auto_submit` "submit" → strip + Enter (`src/text/mod.rs:180,395-412`) | none; linux-voice-access commands come from the sha-audited map only (`src/linux_voice_access/grammar.py:1-8`) | none now — an always-on trigger word bypasses the map audit; a map entry `say="submit"` + args route could add it audited later | – | low | defer (design: keep triggers audited) |
| ITN with quantity-trigger gate + NEVER_ALONE + reconcile (`src/text/itn.rs:1-22,27-62`) | none; Parakeet normalizes numbers natively (`docs/DESIGN.md:57-60` engine choice rationale) | none now; the *gate* pattern (never trust a text converter on prose) is the lesson, not the feature | – | complexity | reject (engine covers it) / pattern noted |
| xlm-roberta punctuation+casing classifier (`src/text/punctuation.rs:1-40`) | unnecessary: chosen engine emits punctuated, cased text (`docs/DESIGN.md:57-60`) | none | – | dependency, latency | reject (redundant) |

## 3. Post-processing: replacement tables and cleanup stages

User replacements are a flat TOML map (`replacements = { "vox type" = "voxtype" }`,
`src/config/text.rs:26-28`, example `config/default.toml:295`) applied as case-insensitive
phrase replacements — run *before* spoken punctuation (so "slash pr" survives) and again
*after* it (so post-punctuation patterns match) (`src/text/mod.rs:321-325,373-376`).
The same file family carries the cleanup stages, each off-by-default-flaggable and each
documented with its false-positive cost: filler-word filter with held-pronunciation
matching ("uhhh" matches, "umbrella" never does — only the final character may repeat,
`src/text/mod.rs:82-108`) and per-language collision lists (filtering "um" mangles
Portuguese/German, `src/text/mod.rs:68-80`); `collapse_restarts` for self-interruptions
("the independent tool. the independent booking tool", "scratch that",
`src/config/text.rs:39-45`); `repair_sentence_breaks` (`src/config/text.rs:47-51`); and
the LARD disfluency tagger as a local VXDF model that "never downloads at startup"
(`src/config/text.rs:9-13`, `assets/models/lard-disfluency-v1.MODEL_CARD.md`). The last
cleanup stage is optional external post-processing: pipe the text through any shell
command (typically `ollama run ...`) with a timeout and fall back to the original text
on any failure (`src/output/post_process.rs:1-27`); with `edit_list = true` the model
must answer with a JSON edit list and each edit is applied only if its target occurs
exactly once in the original, all spans resolved before any apply, overlaps rejected
(`src/output/post_process.rs:536-542`, `src/config/profile.rs:50-53`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| Case-insensitive phrase replacement map, applied twice around punctuation (`src/config/text.rs:26-28`; `src/text/mod.rs:321-325,373-376`) | none: a mistranscribed term can only be fixed at the engine layer; glossary `initial_prompt` lane retired by decision-5 (`docs/DESIGN.md:61-63`) | `[dictation] replacements` TOML map on the paste route: the audited, zero-model way to fix recurring mistranscriptions after the prompt lane died | S | low (silent rewrite of user words; default-empty map) | **adopt** |
| Filler filter w/ held-pronunciation + language collisions (`src/text/mod.rs:68-108`) | none | candidate only as opt-in; the deletion-false-positive trade-off is exactly why voxtype ships it careful | M | complexity (deletes words) | defer |
| restart collapse / LARD model (`src/config/text.rs:9-13,39-45`) | none | none — per-segment ML stage in the live paste path, English-only (skipped when language uncertain, `src/text/mod.rs:290-296`) | – | dependency, latency | reject (design-boring) |
| post_process LLM pipe + JSON edit-list validation (`src/output/post_process.rs:1-27,536-542`) | no LLM in the execution path (`docs/DESIGN.md:96` "No LLM in execution"; README.md:5) | none for the route; the **edit-list validation** (apply only exact-unique targets, resolve-then-apply) is a good pattern for any future model-suggested edit anywhere in linux-voice-access | – | privacy (transcript → model), design | reject route / keep pattern note |

## 4. OSD and capture-state indication

voxtype has three feedback surfaces plus a contract. The daemon emits fixed 16-byte
audio-level frames at 100 Hz on a Unix socket, and separate OSD frontends
(egui/wgpu-native, GTK4 layer-shell, Quickshell, QML packages) consume the same IPC and
the same peak-hold/envelope math (`src/osd/mod.rs:1-32`, `src/osd/ipc.rs:3,175-227`);
OSD "theme packages" are plain TOML recipes (`examples/osd-packages/*/voxtype-osd.toml`).
For status bars there is no custom IPC at all: `voxtype status --follow --format json
--icon-theme nerd-font` emits a byte-pinned JSON shape (`text, alt, class, tooltip` key
order, escaped tooltips) that Waybar consumes as a `return-type: json` custom module,
with click → `voxtype record toggle` (`src/status_json.rs:1-28`;
`contrib/manjaro-sway/waybar/voxtype-module.jsonc`). The tray is a StatusNotifierItem
with menu actions, deriving every line from the daemon's status JSON, never local
state (`src/tray.rs:1-59`). Liveness ("is the daemon up?") is one module every caller
shares: read the lockfile, reject non-positive PIDs and PID 1 before any `kill()`
because a corrupt file reading `0`/`-1` would mass-signal the session
(`src/daemon_status.rs:1-48`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| Waveform OSD over a 100 Hz socket, multiple frontends (`src/osd/mod.rs`, `src/osd/ipc.rs:3`) | tray icon state + `spd-say` one word (`docs/DESIGN.md:97`; `src/linux_voice_access/tray.py:1-15`) | none — a whole rendering subsystem per compositor toolkit contradicts boring design; tray is the honest indicator by invariant | – | complexity | reject (design) |
| `status --follow --format json` pinned contract for existing status bars (`src/status_json.rs:1-28`) | tray + stderr prints only; a Plasma panel / waybar user must poll nothing | `linux-voice-access status --follow` on the session bus state: S work, reuses the activation bus pattern (`src/linux_voice_access/activation.py:1-12`), gives waybar/plasmoid users capture state without a tray | S | low | **adopt** |
| single liveness module w/ PID sanity (`src/daemon_status.rs:36-48`) | session-bus service is the liveness surface (`src/linux_voice_access/activation.py:1-5`); no signal-by-pid path | none — linux-voice-access never `kill()`s a pid read from disk | – | – | reject (n/a) |
| tray menu = mirror of daemon status JSON (`src/tray.rs:1-59`) | "only set_state() ever changes the icon", unknown state raises (`src/linux_voice_access/tray.py:2,159-164`) | none — same invariant, already the rule | – | – | reject (equivalent) |

## 5. Meeting recording

Meeting mode is voxtype's largest subsystem: continuous chunked transcription of mic +
PipeWire loopback (`src/meeting/mod.rs:1-27`; `src/audio/dual_capture.rs:1-8`), ML
speaker diarization (`src/meeting/diarization/ml.rs`), auto-detection of calls starting
(PipeWire mic stream + window title evidence, `src/meeting/detect/mod.rs:1-27`),
spoken recording announcement played into the call (`src/meeting/announce.rs`, clip
`assets/sounds/meeting-announcement-kokoro.wav`), crash-safe retained audio (three Ogg
Opus tracks written chunk-by-chunk through ffmpeg-on-stdin so a daemon death never
truncates a file, `src/meeting/retained_audio.rs:1-18`), exports to Markdown/JSON/SRT/VTT
(`src/meeting/export/`), calendar linking, a local assistant with a jail
(`src/meeting/assistant/jail.rs`), and summaries (`src/meeting/summary/`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| whole meeting mode (persistence by design) | invariant: transcripts non-persistent, non-logged, non-networked; mic muted outside sessions (`docs/DESIGN.md:119-124`) | none | – | **privacy (direct invariant conflict)** | **reject** |
| crash-safe ogg-chunking pattern (`src/meeting/retained_audio.rs:3-10`) | debug captures already rotate WAVs + rewrite headers; live path holds no file (`docs/DESIGN.md:29-30`) | none now | – | – | reject (n/a without persistence) |
| echo-cancel via child `pipewire -c` with `monitor.mode` — user config untouched (`src/audio/echo_cancel.rs:1-16`) | mic only, single session at a time | reference only if speaker-audio bleed ever measures as an error source | – | – | defer (reference) |

## 6. `.rpm`/`.deb` packaging and the update flow

One nfpm manifest builds both `.deb` and `.rpm`: binary + helper + a
`config|noreplace` `/etc/voxtype/config.toml` + user-level systemd unit + shell
completions + license (`nfpm.yaml:1-45`); the spec lives in `packaging/rpm/voxtype.spec`
and `packaging/debian/` with postinst/postrm. AUR recipes (source + -bin + -bin-rc),
Homebrew casks, and an AppImage sit beside it (`packaging/`). GPU binaries swap via
pkexec from the TUI, with the tiered layout `gpu.rs:4-5` describing. Update flow is
deliberately small: `voxtype check-update` hits the GitHub releases API on demand,
semver-compares, prints the release-notes excerpt (`src/app/updates.rs:1-45`); no
background fetcher. Model-file updates are the *upgrade offer* object: one pure function
of disk state + compiled backends feeds tray, TUI, waybar and CLI the same
`UpgradeStatus`, declines recorded in the state file, never in `config.toml`
(`src/model_upgrade/mod.rs:1-15`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| nfpm one-manifest deb+rpm, noreplace config + user unit (`nfpm.yaml:17-33`) | repo-run daemon, scripts/ do targeted host setup only (`scripts/install-uinput-rule.sh`, `scripts/install-toggle-shortcut.sh`) | revisit when linux-voice-access reaches "installable"; the noreplace-config + user-service combo is the boring shape to copy | M | dependency | defer (no packaging milestone) |
| tiered CPU/GPU binary variants + runtime pick (`src/setup/gpu.rs:4-5`) | Python daemon; engine speed rides pip wheels (`bench/setup_env.sh`) | none — variant choice is not linux-voice-access's layer | – | – | reject (n/a) |
| `check-update` GitHub API ping (`src/app/updates.rs:3-24`) | git-checkout install; `git pull` *is* the update flow | none — an unprompted network beacon contradicts the restraint the README claims (`README.md:5`) | – | privacy(noisy) | reject (design) |
| UpgradeStatus pure-function offers (`src/model_upgrade/mod.rs:1-15`) | models pinned by `bench/fetch_models.sh` + `fetch_models` headers (`bench/fetch_models.sh:1-15`) | none now | – | – | defer |

## 7. VAD and endpointing

voxtype's VAD exists only to *gate*: a held-PTT recording that contains no speech is
rejected before the engine sees it, to prevent Whisper silence hallucinations
(`src/vad/mod.rs:1-6`). Two backends — RMS energy, and Silero via whisper-rs — with
auto-selection by engine (`src/config/vad.rs:8-24`), a threshold and a min-speech
duration (`src/config/vad.rs:39-49`). Endpointing itself is the PTT release: the user
decides where an utterance ends. Long-utterance latency is instead attacked by
`eager`: cut the still-growing recording into disjoint chunks at energy-quiet points
while recording continues, transcribe chunks in parallel, join in order
(`src/eager.rs:1-16`, with a candid note on why overlapping chunks failed).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| energy-vs-Silero gate, engine-aware auto pick (`src/vad/mod.rs:1-14`; `src/config/vad.rs:8-24`) | streaming Silero segmenter with dynamic end-silence (0.8–3.0 s clamp, measured DETECT_LAG) (`src/linux_voice_access/vad.py:1-37`; `src/linux_voice_access/ptt.py:221`) + energy rescue catcher for VAD-missed words (`src/linux_voice_access/rescue.py:1-11`) | none — linux-voice-access's continuous live segmentation is strictly beyond a reject-gate; energy fallback already exists in rescue form | – | – | reject (linux-voice-access stronger) |
| eager quiet-point chunking (`src/eager.rs:1-16`) | live mode emits per utterance through StreamVad (`docs/DESIGN.md:31-35`) | none — linux-voice-access's segment-then-paste supersedes chunk-join | – | – | reject (superseded) |

## 8. Hotkey and activation

voxtype's built-in listener reads `/dev/input` at the kernel level (works on every
compositor, survives the display server), re-enumerates devices on inotify events for
hotplug/suspend (`src/hotkey/evdev_listener.rs:1-11`), and its own header states the
security cost — group `input` membership lets every program read every keystroke —
naming compositor keybindings as the recommended path instead (`src/hotkey/mod.rs:4-8`).
Keys carry behaviour: press/toggle modes, a cancel key, a paste-last key, a model
modifier, and modifier→profile bindings (`src/config/hotkey.rs:33-67`). Out-of-band
control is CLI→daemon through override sentinel files under the runtime dir plus a
signal (`src/app/record.rs:1-6`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| evdev hotkey listener + hotplug (`src/hotkey/evdev_listener.rs`) | pynput passive X11 listener, no grab (`src/linux_voice_access/ptt.py:7-11`), **plus** the D-Bus shortcut door that is voxtype's "recommended path" made first-class (`src/linux_voice_access/activation.py:1-12`, `docs/DESIGN.md:24-30`) | none — linux-voice-access deliberately holds the safer half of the trade | – | privacy/security | reject (linux-voice-access stronger) |
| modifier keys select model/profile per press (`src/config/hotkey.rs:57-67`) | one pinned engine+map per daemon (`docs/DESIGN.md:55-68,96`) | none now (single engine, one map) | – | – | defer |
| cancel key aborts before output (`src/config/hotkey.rs:43-47`) | live mode pastes each utterance as it closes; no "drop this segment" verb (`docs/DESIGN.md:31-35`) | a discard-next-utterance key is a real live-mode gap worth a small UX card later | S | low | defer (UX design) |
| paste-last key (`src/config/hotkey.rs:49-53`) | clipboard restore overwrites the dictation out of the clipboard (`src/linux_voice_access/text.py:52,399`) | keep last text **in RAM only** for re-paste; needs owner ruling on retention scope (session? process lifetime?) | S | privacy-adjacent | defer (owner ruling) |

## 9. Profiles and vocabulary

A voxtype profile bundles per-context post-processing (`src/config/profile.rs`):
`[profiles.X]` overrides text flags, replacements, and the post-process command;
`profile_modifiers` bind them to held keys (`src/config/hotkey.rs:63-67`).
`[profiles.X.vocabulary]` lists terms (inline or a JSON terms file) and
`src/text/vocabulary.rs` runs a conservative phonetic corrector (DoubleMetaphone
primary+alternate codes) so "Petrone Rails" fixes "petrone rails"-class mistranscriptions
(`src/text/vocabulary.rs:1-24`); vocabulary correction runs *first* in the pipeline so
later stages see canonical spellings (`src/text/mod.rs:304-308`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| phonetic vocabulary corrector (`src/text/vocabulary.rs:1-24`) | none; prompt-based glossary retired by decision-5 (`docs/DESIGN.md:61-63`) | tempting successor to the prompt lane, but fuzzy phonetic matching into paste text is the opposite of linux-voice-access's exact-match philosophy; the replacements map (area 3) covers the common cases deterministically | M | complexity (false-positive rewrites) | defer |
| per-profile post-processing bundles (`src/config/profile.rs`) | per-app-class tables already exist where they matter: paste keys, command targets (`src/linux_voice_access/text.py:61,108`; `src/linux_voice_access/grammar.py` `[command.in]`) | none — linux-voice-access scopes config per-app, not per-"mode"; revisit if `[dictation]` tables ever fork per context | – | – | reject (premature) |

## 10. Model download resilience

The download path is the model of resilience linux-voice-access should copy. Every model file is
declared with a pinned sha256 and the upstream repo+revision it was mirrored from
(`src/setup/model.rs:683-688,849-852`; catalog example `src/setup/model.rs:711-717`);
downloads hit voxtype's own R2 mirror (`models.voxtype.io`, `docs/PARAKEET.md:37-40`).
Mechanics: fetch to a hidden `.part` sibling, verify the sha256, publish by atomic
`rename(2)` in the same directory (`src/setup/model.rs:1690,1785-1803`), curl `-C -`
resumes the `.part` from an interrupted run and keeps it on failure deliberately
(`src/setup/model.rs:1804-1845`), and the verified part "replaces any damaged copy in
one rename" (`src/setup/model.rs:1750`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| sha256-pinned manifest + atomic `.part` publish + resume (`src/setup/model.rs:1690-1845`) | `dl()` = curl retry 3 → `.part` → `mv` (`bench/fetch_models.sh:27-34`) — atomicity yes, verification no; a truncated-but-renamed or substituted artifact is detected only when the engine fails to load | extend the `grammar/SHA256SUMS` audit discipline (`src/linux_voice_access/grammar.py:5-8`) to `fetch_models.sh`: a `models/SHA256SUMS` verified before `mv` | S | none | **adopt** |
| self-hosted mirror + pinned upstream revision (`src/setup/model.rs:849-852`) | direct github/HF/moonshine.ai URLs (`bench/fetch_models.sh:13-16`) | none — linux-voice-access is single-user off a pinned checkout; the sums file is the protection that pays at this scale | – | – | reject (scale mismatch) |

## 11. Paste path and clipboard restore

voxtype pastes by `wl-copy` + synthesized keystroke, falling through wtype → eitype →
ydotool (plus X11 xclip/xdotool paths), with driver order configurable
(`src/output/paste.rs:3-9,26-41`). It reads the focused window's terminal-ness and picks
Ctrl+V vs Ctrl+Shift+V (`src/output/paste.rs:64-75,215-271`). Before pasting it
snapshots the clipboard with a two-second bounded reader (child in its own process
group so a timeout kills everything it forked), a size cap, a text-type preference
order, and wl-paste-empty-vs-broken detection, then restores the snapshot after
(`src/output/clipboard_restore.rs:38-171`). Undeliverable text goes to a fallback file
with 0600 (`src/output/fallback.rs`, referenced from `src/failed_recording.rs:13`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| clipboard snapshot + restore (`src/output/clipboard_restore.rs`) | save/restore of clipboard+primary with fixed 750 ms restore window and 3.0 s clip on every selection read (`src/linux_voice_access/text.py:52-53,399`; `linux-voice-access.example.toml` `[exec] restore_ms`) | equivalent; optional later tweak: the measured per-app restore window already exists as `restore_ms` config, so voxtype adds nothing structural | – | – | reject (equivalent) |
| terminal-aware paste chord (`src/output/paste.rs:215-271`) | per-identity paste table fed by the pushed KWin identity, Konsole pre-seeded (`src/linux_voice_access/text.py:56-61,108`; `docs/DESIGN.md:78-93`) | none — linux-voice-access's is stronger (Wayland-proof identity, neutralizable built-ins) | – | – | reject (linux-voice-access stronger) |
| fallback file for undeliverable text (`src/output/fallback.rs`) | deliver failure is loud and consumed (`src/linux_voice_access/executors.py:20`) | none — writing the transcript to disk to survive a failed paste crosses the persistence invariant | – | privacy | reject (privacy) |

## 12. Reliability and failure-UX extras

Several small, high-polish pieces do not fit the numbered areas.
**Dead-input guard:** after a capture opens, watch the first frames through a 150 Hz
high-pass; if the window ends with no audible frame, verdict `Dead` and tell the user
before transcription (`src/audio/input_guard.rs:1-22`). linux-voice-access caps capture length
with a watchdog but has no "opened but silent" check (`src/linux_voice_access/capture.py:7-9`).
**MPRIS media pause:** pause playing players before recording, resume only the players
this feature actually paused, via direct D-Bus — after `playerctl` proved unreliable in
both directions (players hidden from `playerctl -l`, silent resume failures on fragile
bus names) (`src/audio/media.rs:1-14`). **Failed-recording keeper:** a transcription
failure used to discard the captured audio; now the last 20 recordings are kept in
0700/0600 dirs with a printed `voxtype transcribe <file>` retry hint, disableable via
config (`src/failed_recording.rs:1-18`). **Failure notice:** cleanup-pipe failures
surface as a desktop notice naming the setting to change
(`src/output/post_process.rs:15-16`, `src/failure_notice.rs`).

| voxtype mechanism (path) | linux-voice-access current state (path) | harvest candidate | effort | risk | recommendation |
|---|---|---|---|---|---|
| dead-input verdict before transcription (`src/audio/input_guard.rs`) | watchdog cap only (`src/linux_voice_access/capture.py:7-9`); a silent mic yields a silent paste or VAD emptiness with no diagnosis | "capture opened but heard nothing" warning on the first live session of a boot — turns the classic wrong-device failure into one sentence | S | none | **adopt** |
| MPRIS pause/resume, direct D-Bus, resume-only-what-we-paused (`src/audio/media.rs:1-14`) | none; music keeps playing into the mic during dictation | pause players for the session window; also an accuracy win — media bleed reaches Parakeet today | M | low (bus quirks; the header lists the two traps) | **adopt** |
| failed-audio keep + retry command (`src/failed_recording.rs:1-18`) | failed session audio vanishes with the session dir (capture never persists; `docs/DESIGN.md:28-30`) | opt-in only, bounded, 0600 — persisting audio is an invariant boundary the owner must rule on | M | **privacy (audio persistence)** | defer (owner ruling) |
| sound cues themes (`src/audio/feedback.rs:1-6`) | `spd-say` word + tray state (`docs/DESIGN.md:97`) | none | – | – | reject (equivalent) |

## Privacy & license screen

**License.** MIT (`/tmp/voxtype/LICENSE`). Design ideas and code snippets may be
reimplemented in linux-voice-access with attribution (e.g. "pattern from peteonrails/voxtype,
`src/text/mod.rs`"); no copyleft complication exists.

**Transcript persistence — direct conflicts.** voxtype's dictation history writes every
dictation to JSONL day files with a FTS5 search index; new installs ship
`enabled = true` in the config template, and an existing config without the table stays
off so upgrades never start writing ("`src/config/history.rs:3-5`",
`src/history/mod.rs:1-6`). Its exclude-apps list and password-manager defaults
(`src/config/history.rs:29-53`) mitigate but do not remove the conflict with linux-voice-access's
invariant "Transcripts: non-persistent, non-logged, non-networked"
(`docs/DESIGN.md:119-124`). Meeting mode is the same conflict, larger: retained Opus
audio tracks, persisted transcripts, exports (`src/meeting/retained_audio.rs`,
`src/meeting/export/`). Undeliverable-text fallback files (`src/output/fallback.rs`)
and the failed-audio keeper (`src/failed_recording.rs`) are smaller versions of the
same idea. **All rejected** on the invariant; the failed-audio keeper is the only one
listed as defer, and only as an explicit opt-in owner ruling, because it preserves
*audio*, not just text.

**Network.** voxtype's cloud options (Soniox `src/config/engines/soniox.rs`, remote
OpenAI-compatible servers `src/transcribe/remote.rs`, GitHub update ping
`src/app/updates.rs`) would send transcripts or metadata off-box: rejected on the
non-networked invariant plus the FOSS/open-weights project rule. The optional
LLM post-process pipe can talk to a localhost server only (`src/config/profile.rs:55-74`
keeps the API key in a file and the openai backend URL operator-set), but any LLM in
the dictation path still violates "No LLM in execution" (`docs/DESIGN.md:96`) and adds
seconds of latency; rejected.

**Nothing found that would put linux-voice-access audio or text on the wire or on disk
unasked-for**: every persisted artifact in voxtype (history, meetings, fallback text,
failed audio) has an explicit linux-voice-access invariant against it, and each rejection above
names the file it reads.

## Top 5 harvest list (value / effort order)

| # | candidate | where | effort | risk | recommendation |
|---|---|---|---|---|---|
| 1 | Spoken punctuation table on the dictation route ("new line", "comma"), command map keeps exact-match priority | `src/text/mod.rs:416-458` → `[dictation]` config in linux-voice-access | S | low | adopt |
| 2 | `replacements` phrase map as the deterministic successor to the retired glossary prompt lane | `src/config/text.rs:26-28` → `[dictation] replacements` | S | low | adopt |
| 3 | `models/SHA256SUMS` verification before publish in `fetch_models.sh` (same audit discipline as `grammar/SHA256SUMS`) | `src/setup/model.rs:1690-1845` → `bench/fetch_models.sh:27-34` | S | none | adopt |
| 4 | Dead-input guard: warn when a capture opens but hears nothing | `src/audio/input_guard.rs` → `src/linux_voice_access/capture.py` | S | none | adopt |
| 5 | MPRIS media pause/resume around dictation sessions (direct D-Bus, resume-only-what-we-paused) | `src/audio/media.rs:1-14` | M | low | adopt |

Honourable mentions (each in its area table): `status --follow --format json` for
status bars (adopt-adjacent, area 4), cancel/discard key and RAM-only paste-last
(defer, area 8), ITN prose-gate as a pattern (area 2), edit-list validation as a
pattern (area 3).
