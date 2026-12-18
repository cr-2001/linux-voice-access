# Python comment and naming standards: research notes for VS-89 and VS-92

Fetched 2026-12-15. Every URL below was read in this session; none is recalled from memory.
This report feeds VS-89 (writes `docs/WRITING.md`) and VS-92 (rewrites existing comments and
docs against it). Rules are tagged with the source keys from the table.

Normative baseline for this repo: stdlib-only Python 3.14; plain-script test files
`tests/test_*.py` run standalone by `scripts/run_tests.sh`; no pytest in the runtime path;
no linter configured (grep of `pyproject.toml` for pytest, ruff, pylint and black is empty).
Lint-enforceability therefore counts as aspirational, not enforced.

## 1. Sources

| Key | Source | URL | Authority in one line | Version / fetch |
|---|---|---|---|---|
| [P8] | PEP 8, Style Guide for Python Code | https://peps.python.org/pep-0008/ | Official style rule for the stdlib; basis of pycodestyle, flake8 and ruff E/W codes | Active, Post-History 2013-08-01; fetched 2026-12-15 |
| [P257] | PEP 257, Docstring Conventions | https://peps.python.org/pep-0257/ | Official docstring semantics; implemented by pydocstyle and ruff pydocstyle rules | Active; fetched 2026-12-15 |
| [P20] | PEP 20, The Zen of Python | https://peps.python.org/pep-0020/ | 19 aphorisms cited by PEP 8 as its rationale | Active; fetched 2026-12-15 |
| [G] | Google Python Style Guide | https://google.github.io/styleguide/pyguide.html | Mandates Google's internal Python; pylint-based; widely forked | live HTML page, undated (references pyrefly, so post-2025 revision); fetched 2026-12-15 |
| [DEV] | CPython Developer's Guide, Style guide | https://devguide.python.org/documentation/style-guide/ | Linguistic style gate for all Python documentation; enforced at doc PR review | live; fetched 2026-12-15 |
| [DEVT] | CPython Developer's Guide, Running and writing tests | https://devguide.python.org/testing/run-write-tests/ | Documents CPython's own suite: `Lib/test/test_*.py` modules, unittest invocation | live; fetched 2026-12-15 |
| [UT] | unittest docs (Python 3.15) | https://docs.python.org/3/library/unittest.html | Reference docs for stdlib runner: `test` method prefix, `test*.py` discovery, `testMethodPrefix` | Python 3.15.3 docs; fetched 2026-12-15 |
| [PT] | pytest docs, Good Integration Practices and test discovery page | https://docs.pytest.org/en/stable/explanation/goodpractices.html and https://docs.pytest.org/en/stable/example/pythoncollection.html | Defines pytest's default collection patterns `test_*.py`, `Test*`, `test*` | stable docs (pytest 9.x examples); fetched 2026-12-15 |
| [DJ] | Django Coding style | https://docs.djangoproject.com/en/stable/internals/contributing/writing-code/coding-style/ | Enforced by Django pre-commit (black, flake8) and merger review; cites PEP 8 and PEP 257 | docs 6.1; fetched 2026-12-15 |
| [RUFF] | Ruff linter docs | https://docs.astral.sh/ruff/linter/ | Shows PEP 8 adoption: E/W pycodestyle codes built in; pydocstyle D codes shipped, naming via pep8-naming group | live; fetched 2026-12-15 |
| [PYL] | Pylint optional checkers docs | https://pylint.readthedocs.io/en/latest/user_guide/checkers/extensions.html | Shows docstring-style checking (docstyle, docparams) is opt-in plugin territory in pylint | live; fetched 2026-12-15 |

`https://devguide.python.org/developer-guide/index/` returned 404; the current equivalent pages
are [DEV] and [DEVT]. No other planned source failed to fetch.

## 2. Convergent rules

### 2.1 Comments

- Comment the why, or a constraint the code cannot show; a comment you can delete with no
  information lost should be deleted. [P8][G][P20]
- If you would explain the code at review, comment it now, before the operation. [G]
- Do not restate the code. `x = x + 1  # Increment x` is wrong; `# Compensate for border` is
  the useful form. Never describe what the next line plainly says. [P8][G]
- Comments that contradict the code are worse than no comments. When code changes, updating its
  comments is part of the same change. [P8]
- Keep no comment about removed code, old revisions or the history of the edit. An obsolete
  comment is a contradicting comment. [P8][DJ]
- Use inline comments sparingly; they distract when they state the obvious. Complex logic gets
  a block comment above it instead. [P8][G]
- Comments are complete sentences: first word capitalized (never alter an identifier's case),
  sentence ends with a period. Block comment paragraphs are separated by a line holding a
  single `#`. [P8][G]
- Block comment lines start with `#` plus one space and sit at the code's indent level. [P8]
- Inline comments sit at least two spaces after the statement, start `#` plus one space. [P8][G]
- Watch punctuation, spelling and grammar; write for readers who may not speak your first
  language, so write comments in English. [P8][G][DEV]
- Avoid "we" in comments: write "Loop over", not "We loop over". [DJ]
- Wrap comments and docstrings at 72 characters (stdlib rule; Django allows 88 in code and
  keeps 79 for prose, Google uses 80). [P8][DJ][G]
- TODO comments use one searchable shape: `# TODO(tracker-link): explanation`, tied to an issue
  or a named event, never a person's name. [G]

### 2.2 Docstrings

- Docstring every public module, class, function and method. A non-public method may skip the
  docstring but gets a `#` comment after `def` saying what it does. [P8][P257]
- Use triple double quotes always. One-liners close on the same line; multi-line docstrings put
  the closing `"""` on a line of its own. [P8][P257]
- The one-line summary is a phrase ending in a period, in imperative mood: "Return the pathname"
  not "Returns the pathname". It never restates the signature. [P257]
- Multi-line layout: summary line, blank line, detail. Function docstrings cover arguments,
  return value, side effects, raised exceptions and call restrictions. [P257][G]
- Class docstrings summarize behavior and list public methods and attributes; a subclass
  docstring names the base class and states the differences. [P257][G]
- A script's module docstring doubles as its usage message: function, command line syntax,
  environment variables, files. [P257]
- The docstring is the caller's contract: enough to call without reading the body. Details that
  do not matter to callers belong in comments, not the docstring. [G]
- Delete docstrings that only repeat the name: "Tests for foo.bar." or "Tests that bar is
  applied to foo." add nothing. Keep a test docstring only when it adds how-to-run or setup
  facts. [G]
- Docstrings are documentation, not marketing: no preamble, no framing sentence, no restated
  facts. More text is not better text. [DEV][P20]

### 2.3 Naming by construct

- Modules and packages: short, all-lowercase, underscore allowed in modules when it improves
  reading; no dashes; always `.py`. [P8][G]
- Classes and exceptions: CapWords; capitalize whole acronyms (`HTTPServerError`, not
  `HttpServerError`); an error exception ends in `Error`. [P8][G]
- Functions, methods, variables, parameters: lowercase with underscores. mixedCase only where
  a legacy file already uses it. [P8][G][DJ]
- First arguments are `self` and `cls`. Against a keyword clash, append a trailing underscore
  (`class_`), never a mangled abbreviation. [P8]
- Module-level constants: `UPPER_CASE_WITH_UNDERSCORES`. [P8][G]
- One leading underscore marks internal use. Double leading underscores are only for avoiding
  subclass name clashes; Google discourages them outright and prefers a single underscore.
  Never invent `__dunder__` names. [P8][G]
- Never use single-letter `l`, `O` or `I`; single letters otherwise only for counters, `e` for
  exceptions and `f` for file handles, and proportionally to scope. [P8][G]
- Names reflect usage, not implementation or type: `id_to_name_dict` is banned as a type
  tag; avoid abbreviations unfamiliar outside the project. [P8][G]
- New code follows these rules; an existing file keeps its own style. Consistency inside one
  module outranks consistency with the guide. [P8]

### 2.4 Test naming

- Test files match `test_*.py`; that glob is pytest's default, CPython's suite layout, and this
  repo's `scripts/run_tests.sh` loop. unittest discovery accepts the wider `test*.py` by
  default. [PT][DEVT][UT]
- Every test module must be importable: a valid identifier, no dashes, `.py` extension. [UT][G]
- unittest: a method is a test when its name starts with `test` (`testMethodPrefix`); classes
  conventionally `TestCapWords`; scripts end with `unittest.main()`. [UT]
- pytest: functions and methods starting with `test` are collected; classes must start with
  `Test` and must not define `__init__`; the patterns are config (`python_files`,
  `python_classes`, `python_functions`), not law. [PT]
- A test method name states the behavior under test: `test_<method>_<state>`. [G]
- Support modules used by tests should not match the discovery glob; an underscore-prefixed
  name keeps them out of collection. [PT][UT]

## 3. Notable divergences

- One-line summary mood. PEP 257 mandates imperative phrasing and bans "Returns the …". Google
  explicitly allows descriptive style ("Fetches rows…") and demands only file-internal
  consistency. [P257][G]
- Docstring section layout. PEP 257 shows a plain `Keyword arguments:` listing. Google requires
  `Args:`, `Returns:`, `Raises:` headings with hanging indents, which is what pydocstyle's
  google convention checks. The two layouts are not interchangeable. [P257][G][PYL]
- Test docstrings. PEP 257 wants docstrings on public methods; Google exempts
  `unittest.TestCase` classes and `test_` methods unless they add information; Django requires a
  behavioral statement and bans preambles like "Tests that" and "Ensures that". [P257][G][DJ]
- Double leading underscore. PEP 8 treats name mangling as the tool for subclass-safe
  internals. Google calls it bad for readability and testability and says prefer `_x`. [P8][G]
- mixedCase. PEP 8 tolerates it only in legacy files; Google and Django reject camelCase for
  functions and variables outright. [P8][G][DJ]
- Line length. PEP 8: 79 code, 72 comments and docstrings. Google: 80. Django: 88 in code
  because black formats that way, 79 for comments and docstrings. The 72-wrap for prose blocks
  is the stable consensus. [P8][G][DJ]
- Types as documentation. PEP 8 directs new code to PEP 484 annotations and keeps type comments
  only for old-version compatibility. Google pushes annotations on all updated public APIs but
  drops the requirement to annotate every function. Both treat comments as the wrong place for
  type facts once annotations exist. [P8][G]
- Abbreviation policy. PEP 8 names three forbidden letters. Google generalizes: avoid any
  abbreviation unfamiliar to readers outside the project, and never delete letters mid-word. [P8][G]

## 4. Proposed rule set for docs/WRITING.md

Each line is decidable per comment, docstring or identifier. Format: rule, verdict condition.

Comment rules

1. A comment adds a reason, a constraint, or a fact about the outside world. Fail when the
   comment deletes with no information lost. [P8][G]
2. No comment restates or narrates what the next line plainly says. Fail on "Increment x"-class
   comments. [P8][G]
3. No comment contradicts or has gone stale against its code. Fail when the code changed in a
   recent diff and the comment describes the old behavior. [P8]
4. No comment references removed code, old rounds, task cards or the editing history. Fail on
   any mention of code that no longer exists. [P8][DJ]
5. Comments are complete sentences: capitalized first word (identifiers untouched), final
   period. Fail otherwise. [P8][G]
6. Block comment lines begin `# ` (hash plus one space), sit at code indent, paragraphs split
   by a lone `#` line. Fail otherwise. [P8]
7. Inline comments start two spaces after code, begin `# `, and only carry a non-obvious fact.
   Fail on one-space spacing or obvious content. [P8][G]
8. No "we" in comments; use the imperative ("Loop over"). Fail on "We loop". [DJ]
9. Comment and docstring text wraps at 72 columns. Fail beyond 72. [P8][DJ]
10. TODO lines use `# TODO(<issue-or-event>): text` with no person name. Fail otherwise. [G]

Docstring rules

11. Public modules, classes, functions and methods have docstrings; non-public functions have
    a `#` comment after `def`. Fail on either absence. [P8][P257]
12. Docstrings use `"""`; one-liners close on the same line; multi-liners close with `"""`
    alone on its line. Fail otherwise. [P8][P257]
13. The summary line is imperative and period-terminated ("Return the …"), never "Returns the
    …", never a restated signature. Fail otherwise. [P257]
14. Multi-line docstrings separate summary from detail by one blank line and document
    arguments, return value, side effects and raised exceptions that matter to callers. [P257][G]
15. A script module docstring states function, command line and inputs. Fail when a runnable
    script lacks them. [P257]
16. No docstring repeats the name of its object ("Tests for foo.bar."). Fail otherwise. [G]
17. Docstrings state the caller's contract only; implementation-only detail moves to a comment.
    Fail when the docstring explains internals a caller never sees. [G]

Naming rules

18. Modules: `lowercase` or `lower_with_under`, `.py`, no dashes. Fail otherwise. [P8][G]
19. Classes and exceptions: CapWords, full-cap acronyms, `Error` suffix when it is an error.
    Fail otherwise. [P8][G]
20. Functions, methods, variables, parameters: `lower_with_under`; `self`/`cls` first;
    trailing underscore beats abbreviation on keyword clash. Fail otherwise. [P8][G]
21. Module constants: `UPPER_CASE`. Internal names: one leading underscore, not two.
    Fail otherwise. [P8][G]
22. No single-letter `l`, `O`, `I`; single letters only as counters, `e`, `f`, and only in tiny
    scopes. No type-tag names like `id_to_name_dict`. Fail otherwise. [P8][G]

Test naming rules

23. Test files are `tests/test_*.py`, importable identifiers. Fail on dashes or uppercase. [PT][UT][DEVT]
24. Test functions and methods start with `test`. Fail otherwise. [UT][PT]
25. A test name states behavior plus state, `test_<what>_<condition>`. Fail on opaque names. [G]
26. Test helper modules carry names the `test_*.py` glob cannot match, e.g. `_support.py`.
    Fail when a non-test module would be collected. [PT][UT]

Already satisfied by this repo (checked read-only on 2026-12-15):

- Rule 18: all `src/linux_voice_access/` modules are lowercase or lower_with_under (`activation.py`,
  `overlay_helper.py`, `missed_speech_audit.py`); tests carry no dashes.
- Rule 19: classes are CapWords (`Service`, `AtspiHub`); error exceptions use the suffix
  (`DestructiveActionError`). `ConfirmRequired` and `HelperDown` are control-flow exceptions,
  which PEP 8 leaves suffix-free.
- Rule 20: helpers read `make_gate_session`, `frames_up`; annotations use `self`.
- Rule 21: constants are `UPPER_CASE` (`BUS_NAME`, `OBJECT_PATH`); internals take one
  underscore (`_GateCount`, `_HelperChannel`).
- Rule 23 and 26: 31 of the 32 `.py` files in `tests/` match `test_*.py`; the one exception is
  the support module `_support.py`, invisible to every discovery glob.
- Gap for rule 24: helper test functions inside standalone scripts use a `t_` prefix
  (`t_match_routes_gate_text` in `tests/test_gate.py`). Nothing collects them in this repo, so
  it breaks no tooling, but the rename to `test_` is free and future-proofs a switch to
  unittest or pytest collection.

## 5. Applicability notes for VS-92

Already covered by the VS-92 tic list, so these rules need no new ban: rule 1 and 2
(prose that restates the code, diff narration), rule 4 (comments about removed code, old
rounds, user stories), rule 16 (name-repeating docstrings), rule 17's padding half (hedges and
essayistic framing around plain facts).

Rules VS-92 does not yet cover; each is a new decidable pass over `src/`, `tests/`, `scripts/`,
`vm/` comments:

- Rule 3, stale and contradicting comments. The tic list kills bad style but not wrong facts;
  a comment describing deleted behavior passes a style check and fails this one. [P8]
- Rule 13, imperative summary mood and the banned "Returns the …" form. Purely mechanical,
  greppable as docstrings starting with a third-person verb. [P257]
- Rule 15, script usage docstrings: every standalone file under `scripts/` and `tests/` needs
  one stating function and command line. [P257]
- Rule 5 to 7, sentence form, `# `-spacing, block paragraph layout, two-space inline rule.
  Formatting facts the tic list ignores. [P8][G]
- Rule 8, first-person plural in comments. Greppable. [DJ]
- Rule 14, caller-visible side effects and exceptions documented. A missing side-effect note is
  a fact gap, not a style tic. [P257][G]
- Rule 10, TODO shape. Existing bare `TODO(name):` or undated "later" notes become decidable. [G]
- Rule 25, opaque test names: rename to behavior-plus-state while the pass touches the file. [G]

Scope caution: rules 1 to 4 and 16 to 17 apply to docstrings in `src/` even though VS-92 AC#2
names "comments"; PEP 8 and PEP 257 treat docstrings as the documented surface, and VS-89's
guide should state both so one pass catches both.
