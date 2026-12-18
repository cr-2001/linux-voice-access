# VS-8 number-word decode curve (espeak-ng → vosk restricted → router)

model: vosk-small-en-us-0.15 · map: 74 phrases · synthetic voice (espeak en-us) — measures model+grammar, not an accent


## rate 130 wpm: 10/40 exact

  - 11 ("click eleven") → decoded "click you left" → arg 'you left' → None
  - 12 ("click twelve") → decoded "click [unk]" → arg 'unk' → None
  - 13 ("click thirteen") → decoded "click [unk]" → arg 'unk' → None
  - 14 ("click fourteen") → decoded "click four [unk]" → arg 'four unk' → None
  - 15 ("click fifteen") → decoded "click save ten" → arg 'save ten' → None
  - 16 ("click sixteen") → decoded "click save [unk]" → arg 'save unk' → None
  - 17 ("click seventeen") → decoded "click seven [unk]" → arg 'seven unk' → None
  - 18 ("click eighteen") → decoded "click eight" → arg 'eight' → 8
  - 19 ("click nineteen") → decoded "click nine" → arg 'nine' → 9
  - 20 ("click twenty") → decoded "click [unk]" → arg 'unk' → None
  - 21 ("click twenty one") → decoded "click window to one" → arg 'window to one' → None
  - 22 ("click twenty two") → decoded "click window to" → arg 'window to' → None
  - 23 ("click twenty three") → decoded "click window three" → arg 'window three' → None
  - 24 ("click twenty four") → decoded "click [unk] four" → arg 'unk four' → None
  - 25 ("click twenty five") → decoded "click [unk] five" → arg 'unk five' → None
  - 26 ("click twenty six") → decoded "click window six" → arg 'window six' → None
  - 27 ("click twenty seven") → decoded "click [unk]" → arg 'unk' → None
  - 28 ("click twenty eight") → decoded "click window to eight" → arg 'window to eight' → None
  - 29 ("click twenty nine") → decoded "click [unk] hide" → arg 'unk hide' → None
  - 30 ("click thirty") → decoded "click [unk]" → arg 'unk' → None
  - 31 ("click thirty one") → decoded "click one" → arg 'one' → 1
  - 32 ("click thirty two") → decoded "click [unk] two" → arg 'unk two' → None
  - 33 ("click thirty three") → decoded "click [unk] three" → arg 'unk three' → None
  - 34 ("click thirty four") → decoded "click [unk] four" → arg 'unk four' → None
  - 35 ("click thirty five") → decoded "click [unk] five" → arg 'unk five' → None
  - 36 ("click thirty six") → decoded "click [unk] six" → arg 'unk six' → None
  - 37 ("click thirty seven") → decoded "click [unk]" → arg 'unk' → None
  - 38 ("click thirty eight") → decoded "click [unk] eight" → arg 'unk eight' → None
  - 39 ("click thirty nine") → decoded "click [unk]" → arg 'unk' → None
  - 40 ("click forty") → decoded "click forward eight" → arg 'forward eight' → None

## rate 175 wpm: 10/40 exact

  - 11 ("click eleven") → decoded "[unk]" → no click route
  - 12 ("click twelve") → decoded "click [unk]" → arg 'unk' → None
  - 13 ("click thirteen") → decoded "click" → arg '' → None
  - 14 ("click fourteen") → decoded "click four" → arg 'four' → 4
  - 15 ("click fifteen") → decoded "click save" → arg 'save' → None
  - 16 ("click sixteen") → decoded "click six" → arg 'six' → 6
  - 17 ("click seventeen") → decoded "click [unk]" → arg 'unk' → None
  - 18 ("click eighteen") → decoded "click eight" → arg 'eight' → 8
  - 19 ("click nineteen") → decoded "click nine" → arg 'nine' → 9
  - 20 ("click twenty") → decoded "click window" → arg 'window' → None
  - 21 ("click twenty one") → decoded "click window one" → arg 'window one' → None
  - 22 ("click twenty two") → decoded "click window to" → arg 'window to' → None
  - 23 ("click twenty three") → decoded "click one three three" → arg 'one three three' → None
  - 24 ("click twenty four") → decoded "click one three four" → arg 'one three four' → None
  - 25 ("click twenty five") → decoded "click one three five" → arg 'one three five' → None
  - 26 ("click twenty six") → decoded "click one three six" → arg 'one three six' → None
  - 27 ("click twenty seven") → decoded "click three seven" → arg 'three seven' → None
  - 28 ("click twenty eight") → decoded "click window to eight" → arg 'window to eight' → None
  - 29 ("click twenty nine") → decoded "click to nine" → arg 'to nine' → None
  - 30 ("click thirty") → decoded "click [unk]" → arg 'unk' → None
  - 31 ("click thirty one") → decoded "click one" → arg 'one' → 1
  - 32 ("click thirty two") → decoded "click three two" → arg 'three two' → None
  - 33 ("click thirty three") → decoded "click [unk] three" → arg 'unk three' → None
  - 34 ("click thirty four") → decoded "click [unk] four" → arg 'unk four' → None
  - 35 ("click thirty five") → decoded "click [unk] five" → arg 'unk five' → None
  - 36 ("click thirty six") → decoded "click [unk] six" → arg 'unk six' → None
  - 37 ("click thirty seven") → decoded "click [unk]" → arg 'unk' → None
  - 38 ("click thirty eight") → decoded "click [unk] eight" → arg 'unk eight' → None
  - 39 ("click thirty nine") → decoded "click [unk] hide" → arg 'unk hide' → None
  - 40 ("click forty") → decoded "click forward eight" → arg 'forward eight' → None

Total misses: 60 — each is a spoken number the router could not act on; the wording fixes are rephrase candidates, and the owner-corpus re-run confirms on a real voice.

## Production-lane verification

The command lane IS this shape: `make_command_gate` (daemon.py:1957) always arms
`CommandGate(get_engine("vosk", profile), cmap.phrases())` — vosk restricted decode,
regardless of the dictation engine (`engine = "parakeet"` in linux-voice-access.toml only
serves dictation). So this curve is the real decode every hint number goes
through on the owner box.

## Findings (owner decision point)

- one..ten: 10/10 exact at both rates — single number WORDS decode reliably.
- 11 and above: 0/30 exact at both rates. Teens/tens are crushed to `[unk]`,
  or onto neighbouring map phrases: "twenty one" -> "window to one"
  (move-window phrases!), "forty" -> "forward eight", "thirty" -> "one three".
- The dangerous class is TRUNCATION that decodes to ANOTHER valid number:
  "eighteen" -> "click eight", "nineteen" -> "click nine", "thirty one" ->
  "click one" — said 18, fired 8. The resolver cannot refuse what the decoder
  already made valid; this is upstream of hints.spoken_number.

Consequences on offer (decision-22 left the cap to this measurement):
1. cap chips at 10 (numbers one..ten): decode-reliable end to end, fits tab
   strips/dialogs, not full pages;
2. digit-separated chip numbers ("one one" for eleven) — changes the
   scheme AND the refuse rule decision-22 set, needs an owner ruling;
3. accept >10 as "may refuse or truncate — confirm before destructive".
Owner-corpus (real voice) re-run still pending; synthetic voice understates
noise but the [unk]/phrase-crush failures are vocabulary-level.
