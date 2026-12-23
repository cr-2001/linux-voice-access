---
id: decision-45
title: 'Hotword lane: always-on Vosk wake lane, eight locked phrases, default on'
date: '2026-12-23T03:04:00Z'
status: Approved
---
## Context

VS-35 adds Windows-VA-style sleep/listening: while "off" (transcription and
command execution disarmed), a cheap always-on lane must still hear a spoken
wake command. The old card text proposed an A/B bench of Vosk vs the FOSS
library openWakeWord and used a "voicectl wake up" example phrase. The
product ships as Linux Voice Access; Windows Voice Access and Android Voice
Access both use the plain words "Voice Access", so the brand words are free
to use as phrases.

## Decision

Architecture (owner ruling 2026-12-23, replaces the separate-lane idea):
asleep does NOT spawn its own recognizer. The existing live pipeline —
microphone capture, VAD speech detection, the Vosk command gate ("the
rescue") — keeps running exactly as it does during an armed session. What
changes while asleep is routing: every command and dictation result is
gated off except the four wake phrases. Engine: **Vosk only** (openWakeWord
dropped). Phrase table (owner-locked 2026-12-23) — WAKE: "voice access
activate", "activate voice access", "turn on voice access", "voice access
turn on". SLEEP: "voice access deactivate", "deactivate voice access",
"turn off voice access", "voice access turn off". Config:
`[activation] hotword_enabled = true` — default ON (matches Windows and
macOS defaults), off-switch mandatory. Semantics: asleep disarms
transcription and command execution only; capture and the command gate stay
live. Nothing is transcribed, held or persisted while asleep beyond the
phrase match itself, and the lane must never arm through the screen lock
(LockGate). Tray distinguishes asleep / listening-session / mic-off.
Threads pinned away from the local LLM server per host-safety rule.

## Consequences

The privacy invariant narrows from "mic never open outside a session" to
"mic open continuously with routing gated to the four wake phrases" —
recorded here per AC1 before code. AC2's bench numbers (idle CPU of the
full pipeline while asleep, wake latency, false-wake rate) gate the merge.
Execution-state parity between asleep and listening is near-total, so wake
latency equals today's command latency. Sleep phrases are routed like any
command, so dictating one literally sleeps the session — accepted,
mirroring "voice access sleep" on Windows. Users of Windows Voice Access in
the same room can be woken by the shared phrase; accepted. With
hotword_enabled = false the mic-off behavior is exactly pre-VS-35.

