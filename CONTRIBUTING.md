# Contributing

Contributions to Linux Voice Access are welcome. The license is
GPL-3.0-or-later, so anything submitted must be compatible with it. The
AGPL-licensed dictation tools listed in the docs are reference reading,
not code to lift from.

## AI-generated code is welcome

There is no rule against LLM-written code; the repository's own history is
agent-authored. One condition applies: the human submitting the change has
read and understood every line, is convinced the code is implemented
correctly, and can answer review questions about it. Having an agent write
it is fine; having an agent review it instead of you is not.

State in the pull request which parts were AI-generated. That is not a
disfavour — it tells the reviewer where to look harder.

## Human-written prose, always

Code may be machine-generated; your words may not. Pull-request
descriptions, review replies, and issue comments must be written by the
human submitting them. If text in your PR reads as unmarked AI filler, the
maintainer will ignore the pull request without further questions, and
repeat offenses can get you blocked from the repository. There is no appeal
debate about whether a given passage is slop — writing it that way was the
offense. The GPL gives you any right you want to the software; it gives you
no right to the maintainer's time.

## The bar, for any author

- `./scripts/run_tests.sh` stays green (it prints `ALL GREEN` with the test
  count).
- A behavior change ships with proof: a test, a measured number, or the
  transcript of a real run that exercises it.
- Changes to the command map (`grammar/commands.toml`) come as a reviewable
  diff with the `grammar/SHA256SUMS` audit updated in the same commit.
- The privacy invariants hold: transcripts are never persisted, logged, or
  networked, and the microphone stays muted outside active sessions.
