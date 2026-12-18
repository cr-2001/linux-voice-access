---
id: decision-37
title: 'License: GPL-3.0-or-later for the whole tree'
date: '2026-12-18T02:52:00Z'
status: accepted
---
## Context

VS-90 requires one copyleft license chosen on recorded reasons: the AGPL
donor sources (vocalinux, voxd, Dictee, neru) would force AGPL if any of
their code had ever been copied rather than read; AGPL's network clause
must be judged against a daemon that runs purely locally; and the choice
must be compatible with what voicectl links. Owner ruling 2026-12-18:
adopt GPL unless the audit prohibits it, and keep the change minimal — no
SPDX header in every source file.

Audit result — no AGPL coupling:

- Git history adds no donor filenames (`git log --diff-filter=A` over all
  commits searches vocalinux/voxd/dictee/neru: zero paths).
- Donor names appear only in research records (docs/research-2026-11-02.md,
  docs/voice-control-plan.md, docs/research/vs97-architecture-review.md),
  and those verdicts read them as reference only: "AGPL = fine to read,
  not to link".
- No `copied from` / `ported from` / `adapted from` attribution exists in
  src/, scripts/, bench/ or vm/.
- Nothing links AGPL code; the dictation tool comparison stayed a design
  record.

Network clause: the daemon is local-only by invariant (transcripts are
never persisted, logged, or networked; nothing leaves the machine). AGPL
section 13 triggers when users interact with software running on a remote
server over a network; a personal-desktop voice plane never presents that
surface. The owner judged the AGPL extra — hypothetical protection against
a thin-client host republishing the daemon — not worth the obligations on
every downstream contributor, and chose GPL.

Compatibility of everything the tree actually uses: dbus-fast (MIT),
sherpa-onnx (Apache-2.0), onnxruntime (MIT), vosk-python (Apache-2.0),
pynput (LGPL-3.0), pyatspi (LGPL, system GI binding); external executors
run as separate processes (xdotool GPL-2, xclip, kdotool, kglobalaccel) —
aggregation, no linking; the KWin script talks over D-Bus. LGPL-3 and
Apache-2.0 combine cleanly with GPL-3.0-or-later; MIT is compatible. Model
weights are data assets with their own notices, unchanged by the code
license (Parakeet CC-BY-4.0, Moonshine MIT, Vosk Apache-2.0, Silero MIT).
Nothing prohibits GPL-3.0-or-later.

## Decision

The whole tree is licensed GPL-3.0-or-later (SPDX `GPL-3.0-or-later`).
LICENSE, pyproject.toml and the README front page carry it; the README
adds the license badge. Deliberately minimal: no per-file SPDX headers and
no notice lines inside grammar/commands.toml or docs — owner ruling
(2026-12-18), recorded here as an accepted deviation from VS-90's
header-based acceptance criteria #3 and #5.

## Consequences

- Derivative lineages stay open by copyleft; a cloud/thin-client host that
  modifies voicectl and serves it needs only GPL's source-offer, not
  AGPL's network clause.
- Contributors can land LGPL/MIT/Apache code without a license trap;
  AGPL-origin code stays prohibited as before.
- VS-28 (publish) and VS-94 (README front page) proceed on these terms;
  the README carries the badge they consume.


