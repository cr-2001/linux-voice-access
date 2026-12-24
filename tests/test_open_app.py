#!/usr/bin/env python
"""tests/test_open_app.py — the `open <app>` verb (VS-22): the installed-app
catalog and its resolution ladder, proven headless against fixture
`.desktop` trees, and the launch route proven through the
runner/finder seam without execing anything.

The catalog (apps.py) reads `.desktop` files; the ladder answers exactly
one app, or refuses by name and launches nothing. The verb row's argument
reaches the one systemd-run launch route as the entry's own argv — never
a shell string. Exact map rows keep priority over the verb: the shipped
`open parenthesis` row stays the punctuation command while any longer
`open ...` utterance reaches the verb.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import apps
import linux_voice_access.executors as ex
from linux_voice_access import decide, grammar

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"


def raises_msg(exc: type, run_fn, *args, **kwargs) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        run_fn(*args, **kwargs)
    except exc as e:
        return str(e)
    return None


class Cmd:
    """Duck-typed routed command, exactly the shape grammar.py hands
    executors.run."""

    def __init__(self, action: str, target: str):
        self.action = action
        self.target = target
        self.in_: dict[str, str] = {}


class FakeRunner:
    """Records every (argv, kwargs) call; returns returncode 0."""

    def __init__(self):
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, timeout=None, capture_output=False):
        self.calls.append((list(argv), {"timeout": timeout, "capture_output": capture_output}))
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


class FakeFinder:
    """shutil.which stand-in: records exactly which binaries a call probed."""

    def __init__(self, present=()):
        self.present = set(present)
        self.queries: list[str] = []

    def __call__(self, name: str) -> str | None:
        self.queries.append(name)
        return f"/usr/bin/{name}" if name in self.present else None


def desktop_entry(name: str, exec_line: str = "run-it", extra: str = "") -> str:
    """The minimal launchable `[Desktop Entry]` body; `extra` adds filter
    keys (NoDisplay, Hidden, Template, a wrong Type...)."""
    return f"[Desktop Entry]\nName={name}\nType=Application\nExec={exec_line}\n{extra}"


def write_desktop(directory: Path, file_name: str, body: str | bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / file_name
    if isinstance(body, bytes):
        path.write_bytes(body)
    else:
        path.write_text(body, encoding="utf-8")
    return path


def entry(name: str, exec_argv: tuple[str, ...] = ()) -> apps.AppEntry:
    """One catalog entry with no file behind it — the ladder tests need
    the name and the argv, nothing else."""
    lowered = name.lower()
    return apps.AppEntry(
        name=name,
        desktop_id=f"{lowered}.desktop",
        path=Path(f"/fixture/{lowered}.desktop"),
        exec_argv=exec_argv or (lowered,),
    )


def quiet_build(dirs: list[Path]) -> apps.AppCatalog:
    """build_app_catalog with the informational line silenced."""
    return apps.build_app_catalog(dirs, log=lambda message: None)


# --- the catalog: what gets listed --------------------------------------------


def test_the_catalog_excludes_filtered_entries_and_logs_the_counts(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "firefox.desktop", desktop_entry("Firefox", "firefox %U"))
    filtered: dict[str, str] = {
        "hidden.desktop": desktop_entry("Hidden App", "hidden-app", "NoDisplay=true\n"),
        "gone.desktop": desktop_entry("Gone App", "gone-app", "Hidden=true\n"),
        "link.desktop": "[Desktop Entry]\nName=Link Thing\nType=Link\nURL=https://x\n",
        "template.desktop": desktop_entry("Text File", "kate %U", "Template=true\n"),
        "nameless.desktop": "[Desktop Entry]\nType=Application\nExec=nameless-app\n",
    }
    for file_name, body in filtered.items():
        write_desktop(apps_dir, file_name, body)
    write_desktop(apps_dir, "noexec.desktop", "[Desktop Entry]\nName=No Exec\nType=Application\n")
    write_desktop(apps_dir, "broken.desktop", "not an ini file at all [[[\n")
    write_desktop(apps_dir, "nosection.desktop", "Name=Headerless\nExec=nope\n")
    write_desktop(apps_dir, "borked.desktop", b"\xff\xfe\x00Rubbish bytes\n")

    logged: list[str] = []
    catalog = apps.build_app_catalog([apps_dir], log=logged.append)

    assert len(catalog) == 1, "only the clean Application entry survives"
    assert catalog.resolve("firefox").entry is not None
    summary = "\n".join(logged)
    assert "3 unparsable" in summary, "broken file, missing header and bad bytes are counted"
    assert "5 filtered" in summary, "hidden, template, non-Application and nameless are counted"
    assert "1 without Exec" in summary, "a missing Exec is skipped with a count, not a crash"


def test_the_user_directory_beats_the_system_directory_for_the_same_app(tmp_path):
    user_dir = tmp_path / "user" / "applications"
    system_dir = tmp_path / "system" / "applications"
    write_desktop(user_dir, "firefox.desktop", desktop_entry("Firefox", "firefox-user %U"))
    write_desktop(system_dir, "firefox.desktop", desktop_entry("Firefox", "firefox-system %U"))

    logged: list[str] = []
    catalog = apps.build_app_catalog([user_dir, system_dir], log=logged.append)

    answer = catalog.resolve("firefox").entry
    assert answer is not None and answer.exec_argv == ("firefox-user",)
    assert answer.path.parent == user_dir, "the user copy is the winning copy"
    assert "1 duplicates" in "\n".join(logged), "the system copy is the duplicate"


def test_the_same_exec_under_two_file_ids_is_one_app(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "firefox.desktop", desktop_entry("Firefox", "firefox %U"))
    body = desktop_entry("Firefox Nightly", "firefox %U")
    write_desktop(apps_dir, "firefox-mozilla-build.desktop", body)

    logged: list[str] = []
    catalog = apps.build_app_catalog([apps_dir], log=logged.append)

    assert len(catalog) == 1, "same Exec under two ids is the same app"
    assert catalog.resolve("firefox").entry is not None
    assert "1 duplicates" in "\n".join(logged)


def test_names_and_queries_match_space_and_punctuation_insensitively():
    firefox = entry("Firefox Web Browser", ("firefox",))
    catalog = apps.AppCatalog([firefox])

    assert apps.app_key("Firefox Web Browser") == "firefoxwebbrowser"
    for query in ("firefoxwebbrowser", "Firefox Web Browser", "FIREFOX  web--browser"):
        answer = catalog.resolve(query)
        assert answer.entry is firefox, f"{query!r} must reach the same entry"


# --- the catalog: the resolution ladder ---------------------------------------


def test_the_whole_normalized_name_answers_exactly():
    catalog = apps.AppCatalog([entry("Firefox"), entry("GIMP")])
    for query in ("Firefox", "firefox", "FIREFOX", "Firefox "):
        answer = catalog.resolve(query)
        assert answer.entry is not None and answer.entry.name == "Firefox", (
            f"{query!r} is the whole name"
        )


def test_a_unique_prefix_launches_and_no_word_of_a_name_is_dropped(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "firefox.desktop", desktop_entry("Firefox", "firefox %U"))
    write_desktop(apps_dir, "gimp.desktop", desktop_entry("GIMP", "gimp %U"))
    full = desktop_entry("GNU Image Manipulation Program", "gimp-full %U")
    write_desktop(apps_dir, "gimp-full.desktop", full)
    catalog = quiet_build([apps_dir])

    firefo = catalog.resolve("firefo")
    assert firefo.entry is not None and firefo.entry.name == "Firefox"
    gnu = catalog.resolve("gnu image")
    assert gnu.entry is not None and gnu.entry.name == "GNU Image Manipulation Program", (
        "the prefix stands for the whole key — every word of a multi-word "
        "name stays part of that name"
    )
    assert catalog.resolve("manipulation").entry is None, "a middle word is not a prefix"


def test_an_ambiguous_prefix_refuses_naming_the_candidates(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "xournal.desktop", desktop_entry("Xournal", "xournal %U"))
    write_desktop(apps_dir, "xfce.desktop", desktop_entry("Xfce", "xfce %U"))
    catalog = quiet_build([apps_dir])

    answer = catalog.resolve("x")
    assert answer.entry is None, "ambiguity never launches"
    assert answer.candidates == ("Xfce", "Xournal"), (
        "both names are spoken back, in the catalog's own (file) order"
    )
    only_xfce = catalog.resolve("xf")
    assert only_xfce.entry is not None and only_xfce.entry.name == "Xfce"


def test_an_unknown_or_empty_query_answers_nothing(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "firefox.desktop", desktop_entry("Firefox", "firefox %U"))
    catalog = quiet_build([apps_dir])

    assert catalog.resolve("firefox").entry is not None
    assert catalog.resolve("firefoxx").entry is None, "no fuzzy forgiveness"
    answer = catalog.resolve("gimp")
    assert answer.entry is None and answer.candidates == ()
    assert catalog.resolve("   ").entry is None, "an empty query never matches"


# --- the catalog: Exec parsing --------------------------------------------------


def test_exec_field_codes_are_dropped_and_quoted_arguments_survive(tmp_path):
    apps_dir = tmp_path / "applications"
    quoted = '"/usr/bin/my app" --name "voice control" %U %f %%'
    write_desktop(apps_dir, "quoter.desktop", desktop_entry("Quoter", quoted))
    catalog = quiet_build([apps_dir])

    answer = catalog.resolve("quoter").entry
    assert answer is not None
    assert answer.exec_argv == ("/usr/bin/my app", "--name", "voice control", "%"), (
        "quotes keep arguments whole, field codes are gone, %% folds to one percent"
    )


def test_a_spec_env_prefix_exec_is_hoisted_behind_the_env_command(tmp_path):
    apps_dir = tmp_path / "applications"
    fast = desktop_entry("FastTool", "APP_MODE=fast my-tool %f")
    write_desktop(apps_dir, "fasttool.desktop", fast)
    write_desktop(apps_dir, "envtool.desktop", desktop_entry("EnvTool", "env DISPLAY=:0 tool %u"))
    catalog = quiet_build([apps_dir])

    hoisted = catalog.resolve("fasttool").entry
    assert hoisted is not None and hoisted.exec_argv == ("env", "APP_MODE=fast", "my-tool")
    kept = catalog.resolve("envtool").entry
    assert kept is not None and kept.exec_argv == ("env", "DISPLAY=:0", "tool"), (
        "an Exec that already starts with env stays as it is"
    )


def test_an_entry_without_exec_is_skipped_and_counted(tmp_path):
    apps_dir = tmp_path / "applications"
    write_desktop(apps_dir, "noexec.desktop", "[Desktop Entry]\nName=No Exec\nType=Application\n")

    logged: list[str] = []
    catalog = apps.build_app_catalog([apps_dir], log=logged.append)

    assert len(catalog) == 0
    assert "1 without Exec" in "\n".join(logged)


# --- the catalog: where the files come from -------------------------------------


def test_catalog_directories_follow_the_environment():
    dirs = apps.app_catalog_dirs(
        env={"XDG_DATA_HOME": "/user-data", "XDG_DATA_DIRS": "/srv:/opt/share"},
        home=Path("/home/u"),
    )
    assert dirs == (
        Path("/user-data/applications"),
        Path("/srv/applications"),
        Path("/opt/share/applications"),
        Path("/user-data/flatpak/exports/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    ), "user first, then each system dir, then the flatpak exports"
    default = apps.app_catalog_dirs(env={}, home=Path("/home/u"))
    assert default[:3] == (
        Path("/home/u/.local/share/applications"),
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ), "XDG defaults, user first"


def test_without_an_injected_catalog_the_environment_directories_are_read(
    tmp_path, monkeypatch, capsys
):
    data_home = tmp_path / "xdg"
    write_desktop(
        data_home / "applications", "firefox.desktop", desktop_entry("Firefox", "firefox %U")
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "sys"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    runner = FakeRunner()
    ex.run(Cmd("open_app", ""), None, runner, FakeFinder(()), arg="firefox")

    argv, _kwargs = runner.calls[0]
    assert argv[:4] == ["systemd-run", "--user", "--collect", "--"]
    assert argv[4:] == ["firefox"], "the app was read from $XDG_DATA_HOME/applications"
    assert "app catalog:" in capsys.readouterr().err, "the build logs its counts"


# --- the executor: the one launch route ------------------------------------------


FIREFOX = entry("Firefox", ("firefox", "--private-window"))
GIMP = entry("GIMP", ("gimp",))


def open_run(arg, catalog, runner, finder=None):
    """run() one open_app command through the fake seams."""
    ex.run(
        Cmd("open_app", ""),
        None,
        runner,
        finder if finder is not None else FakeFinder(()),
        arg=arg,
        catalog=catalog,
    )


def test_the_launch_route_gets_the_entrys_argv_never_a_shell_string():
    runner = FakeRunner()
    finder = FakeFinder(())
    open_run("firefo", apps.AppCatalog([FIREFOX, GIMP]), runner, finder)

    argv, kwargs = runner.calls[0]
    assert argv == ["systemd-run", "--user", "--collect", "--", "firefox", "--private-window"], (
        "the catalog's Exec argv joins the one systemd-run route"
    )
    assert all(isinstance(token, str) for token in argv), "argv tokens, not one shell string"
    assert "shell" not in kwargs, "the subprocess call is never a shell"
    assert finder.queries == [], "like launch, open_app probes no binary (systemd-run is always there)"


def test_a_configured_app_alias_resolves_before_the_catalog():
    runner = FakeRunner()
    ex.set_app_aliases([], {"console": "konsole"})
    try:
        open_run("console", apps.AppCatalog([entry("Konsole", ("konsole",))]), runner)
    finally:
        ex.set_app_aliases([])
    argv, _kwargs = runner.calls[0]
    assert argv[-1] == "konsole", "the alias word launched the app it names"


def test_an_ambiguous_prefix_refuses_and_launches_nothing():
    runner = FakeRunner()
    catalog = apps.AppCatalog([entry("Xournal"), entry("Xfce Terminal")])
    message = raises_msg(RuntimeError, open_run, "x", catalog, runner)

    assert message is not None and "matches more than one app" in message
    assert "Xournal" in message and "Xfce Terminal" in message, "the refusal names the candidates"
    assert runner.calls == [], "ambiguity launches nothing"


def test_the_ambiguity_message_names_at_most_three_apps():
    many = apps.AppCatalog([entry(name) for name in ("Xone", "Xtwo", "Xthree", "Xfour")])
    message = raises_msg(RuntimeError, open_run, "x", many, FakeRunner())

    assert "Xone, Xtwo, Xthree and 1 more" in message
    assert "Xfour" not in message, "the cap keeps it one utterance"


def test_an_unknown_app_refuses_by_name():
    message = raises_msg(RuntimeError, open_run, "gimp", apps.AppCatalog([FIREFOX]), FakeRunner())
    assert message is not None and "unknown app 'gimp'" in message


def test_open_without_a_name_refuses():
    runner = FakeRunner()
    message = raises_msg(RuntimeError, open_run, "", apps.AppCatalog([FIREFOX]), runner)

    assert message is not None and "open needs a name" in message
    assert runner.calls == []


# --- routing: exact rows beat the verb, the shipped map included -------------------


MAP_WITH_VERB = """
[[command]]
say = "open editor"
action = "launch"
target = "gedit"

[[command]]
say = "open"
action = "open_app"
args = true
"""


def load_silenced(path: Path) -> grammar.CommandMap:
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(path)


def write_map(tmp: Path, rows: str) -> Path:
    """Synthetic map (always named commands.toml, the SUMS entry name) +
    matching audit file."""
    path = tmp / "commands.toml"
    path.write_text(f"version = 1\n{rows}", encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return path


def test_an_exact_map_row_beats_the_open_verb(tmp_path):
    cmap = load_silenced(write_map(tmp_path, MAP_WITH_VERB))

    editor = decide.utterance_route("open editor", cmap, None)
    assert (editor.command.action, editor.command.target) == ("launch", "gedit")
    assert editor.arg is None, "the exact row carries no argument"
    verb_row, verb_arg = cmap.match_prefixed_command("open editor")
    assert verb_row.say == "open" and verb_arg == "editor", (
        "the verb COULD have answered — exact-first ordering is what protects the row"
    )

    runner = FakeRunner()
    gedit_app = entry("Gedit", ("gedit-shell",))
    ex.run(Cmd("launch", "gedit"), None, runner, FakeFinder(()), catalog=apps.AppCatalog([gedit_app]))
    assert runner.calls[0][0] == ["systemd-run", "--user", "--collect", "--", "gedit"], (
        "the row stays gedit-only even with a 'Gedit' app installed"
    )

    firefo = decide.utterance_route("open firefox", cmap, None)
    assert firefo.command.say == "open" and firefo.command.action == "open_app"
    assert firefo.command is not cmap.match_command("open editor"), "different rows"
    assert firefo.arg == "firefox"


def test_the_shipped_map_routes_a_launch_name_to_the_open_verb():
    shipped = load_silenced(SHIPPED_MAP)

    konsole = decide.utterance_route("open konsole", shipped, None)
    assert konsole.command.say == "open" and konsole.command.action == "open_app", (
        "no exact row answers the launch name — the verb route takes it"
    )
    assert konsole.arg == "konsole", "the name reaches the verb as its argument"

    firefo = decide.utterance_route("open firefox", shipped, None)
    assert firefo.command.say == "open" and firefo.command.action == "open_app"
    assert firefo.arg == "firefox", "the verb row is in the shipped map"


def test_the_open_parenthesis_punctuation_row_beats_the_verb():
    shipped = load_silenced(SHIPPED_MAP)
    alone = decide.utterance_route("open parenthesis", shipped, None)
    assert alone.command.action == "insert" and alone.command.target == "(", (
        "said whole, the punctuation phrase is the command — exact rows come "
        "before the verb, punctuation rows included"
    )
    captured = decide.utterance_route("open parenthesis never closes", shipped, None)
    assert captured.kind == "command" and captured.command.action == "open_app", (
        "an utterance that merely starts with `open` is the verb's — the "
        "same accepted verb tradeoff as `click ...` sentences; dictation "
        "mode still types them verbatim"
    )


def test_a_target_on_the_verb_row_is_rejected_at_load(tmp_path):
    rows = '[[command]]\nsay = "open"\naction = "open_app"\ntarget = "anything"\nargs = true\n'
    message = raises_msg(ValueError, load_silenced, write_map(tmp_path, rows))
    assert message is not None and "no target" in message, "open_app resolves at fire time"
