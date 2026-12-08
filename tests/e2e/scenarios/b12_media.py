#!/usr/bin/env python3
"""b12_media.py — VS-62.11 (card B12): "play"/"pause" flips mpv through the
consumer key, and the VS-30 inventory of what a consumer key does when two
players are registered.

Fixture order (each call is a readiness gate):
  1. fixture.close_all()
  2. fixture.mpv_idle(media=WAV, pause=True) — mpv with a window and a
     loaded paused track; registers org.mpris.MediaPlayer2.mpv on the
     session bus. A real stream is REQUIRED: bare --idle has nothing to
     play, so XF86AudioPlay leaves PlaybackStatus Stopped forever (live
     2026-11-29). mpv-mpris package needed on Fedora 43 (mpv 0.40 core
     ships no MPRIS); installed when absent.
  3. activate that mpv's window           — the consumer key needs a focused
                                           recipient to mean anything; the
                                           window is found by matching the
                                           wmctrl PID column against the mpv
                                           processes, then activated through
                                           the fixture's own search path

Phrases, verbatim from grammar/commands.toml: `play` (and its alias `pause`)
is ONE map entry — target XF86AudioPlay, action keys — because consumer
keyboards and both MPRIS and KDE model a single Play/Pause toggle. So "play"
twice is the documented way to get Playing and then Paused.

  1. play, play      -> two deliver rows route=command action=keys
                        target=XF86AudioPlay; the MPRIS timeline shows
                        baseline -> Playing -> Paused in that order; the final
                        PlaybackStatus poll confirms Paused within 10 s

The intermediate state is the reason for s3_helpers/mpris_watch.py: ctx.inject
blocks for the whole phrase list, so nothing in the scenario can sample
PlaybackStatus between the two presses. The watcher runs beside the injector
and records every transition; the ordered sequence in one file IS the
"Playing then Paused" evidence.

  2. play (with a second player up)     -> VS-30 inventory, NEVER a failure:
     a second mpv (--idle --player-name=e2eb --title='E2E Player Beta')
     registers org.mpris.MediaPlayer2.e2eb — a distinct bus name AND a title
     that does not contain "mpv", so the window probes still tell the two
     instances apart — and its bus name is found by bus introspection;
     the helper inventory records name/Identity/PID/full command line for both
     (the command line is the only thing that tells two mpv instances apart),
     and the watcher for THIS press names which player changed state and which
     stayed put.

  3. pause, three focus positions       -> VS-30 fix, ASSERTED
     (org.mpris.MediaPlayer2.clementine joins as a second APP — the second
     mpv instance shares identity "mpv", so it can never prove per-app
     routing):
       mpv focused          -> mpv goes Paused, clementine stays Playing
       clementine focused   -> clementine goes Paused (identity
                               org.kde.clementine -> the short service name),
                               mpv stays put
       konsole (no player)  -> the keysym fallback still fires and some
                               player answers — the owner's kept fallback
     "stays put" is proven with a change-poll that must time out.

Cleanup is a gate, not a hope: the extra player and clementine are killed and
their bus names are required to disappear (the default player is left alone;
close_all of the next scenario owns it).

Exit 0 = the flip rows, the three focused-player steps and cleanup verified.
The inventory part can contribute findings and notes but never a failed step.
"""
from __future__ import annotations

import json
import re
import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s3_helpers import kit
else:
    from .s3_helpers import kit

PLAY = "play"                                    # alias of the same entry:
PAUSE_ALIAS = "pause"                            # grammar/commands.toml
MPV_DEFAULT = "org.mpris.MediaPlayer2.mpv"
EXTRA_PLAYER_NAME = "e2eb"
MPV_EXTRA = f"org.mpris.MediaPlayer2.{EXTRA_PLAYER_NAME}"
EXTRA_ARG = f"--player-name={EXTRA_PLAYER_NAME}"
#: the second instance gets a title that does NOT contain "mpv", so a window
#: probe can still tell the two apart (mpv's own default title does)
EXTRA_TITLE = "E2E Player Beta"


def run(ctx) -> int:  # noqa: C901 — a linear evidence script, by design
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    art = ctx.art
    steps: list[dict] = []
    findings: list[str] = []
    notes: list[str] = []
    result = {
        "scenario": "b12_media", "card": "VS-62.11",
        "fixture_order": ["close_all", "mpv_idle()",
                          "activate the default mpv window (by PID)"],
        "phrases": [], "steps": steps, "mpris": {}, "timeline": {},
        "vs30_inventory": {}, "cleanup": {}, "findings": findings,
        "notes": notes,
    }

    def finish(rc: int) -> int:
        stop_watchers()
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str,
             ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b12/{name}: expected {expect}, got {observed}")
            return False
        return True

    watchers: list[str] = []

    def start_watcher(tag: str, duration: float) -> str:
        out = f"/tmp/e2e-mpris-b12-{stamp}-{tag}.jsonl"
        kit.start_guest_watcher(ctx, "mpris_watch.py",
                                ("--out", out, "--duration", str(duration),
                                 "--interval", "0.4"))
        watchers.append(out)
        ctx.log(f"watcher[{tag}]: {out}")
        return out

    def stop_watchers() -> None:
        for out in watchers:
            kit.stop_guest_watcher(ctx, out)

    def timeline(out: str, tag: str, need: int, timeout: float) -> list[dict]:
        """Pull the watcher file until it holds `need` change rows (or the
        timeout), archive it, and return the rows."""
        rows: list[dict] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            raw = kit.guest_cat(ctx, out)
            rows = kit.jsonl(raw)
            if len([r for r in rows if r.get("phase") == "change"]) >= need:
                break
            time.sleep(1.0)
        (art / f"mpris-timeline-{tag}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + ("\n" if rows else ""),
            encoding="utf-8")
        result["timeline"][tag] = rows
        kit.stop_guest_watcher(ctx, out)
        return rows

    def status(name: str = MPV_DEFAULT) -> str:
        """PlaybackStatus of one bus name — probes.mpris_status for the
        default player (the lib's own probe), the same qdbus call for the
        named one."""
        if name == MPV_DEFAULT:
            try:
                return ctx.probes.mpris_status(ctx.g)
            except ctx.probes.ProbeError as e:
                return f"<probe error: {e}>"
        out = ctx.g.sh_try(
            f"{ctx.g.env_pre} {ctx.fixture.qdbus()} {name} "
            f"/org/mpris/MediaPlayer2 org.freedesktop.DBus.Properties.Get "
            f"org.mpris.MediaPlayer2.Player PlaybackStatus")
        return "<unreadable>" if out.startswith("ERR") else out.strip()

    def inventory(tag: str) -> dict:
        """The in-guest MPRIS inventory (bus name, Identity, PID, command
        line) — evidence for VS-30, never an assertion."""
        try:
            raw = kit.run_guest_py(ctx, "mpris_inventory.py", (), timeout=90)
        except kit.KitError as e:
            notes.append(f"mpris_inventory.py ({tag}) failed: {e}")
            return {"error": str(e)}
        try:
            data = json.loads(raw.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as e:
            notes.append(f"mpris_inventory.py ({tag}) output unparsable: "
                         f"{raw[:200]!r} ({e})")
            return {"error": "unparsable", "raw": raw[:400]}
        result["vs30_inventory"][tag] = data
        ctx.log(f"inventory[{tag}]: {data.get('count')} player(s)")
        return data

    def mpv_pids() -> dict:
        """{pid: cmdline} for every live mpv, classified by the presence of
        --player-name=e2eb, from /proc (the bus gives a pid, the command line
        is what says WHICH instance it is)."""
        raw = ctx.g.sh_try("for p in $(pgrep -x mpv); do "
                           "printf '%s\\t%s\\n' \"$p\" "
                           "\"$(tr '\\0' ' ' < /proc/$p/cmdline)\"; done")
        out = {"default": {}, "extra": {}}
        if raw.startswith("ERR"):
            return out
        for ln in raw.splitlines():
            pid, _, cmd = ln.partition("\t")
            if not pid.strip().isdigit():
                continue
            cmd = cmd.strip()
            out["extra" if EXTRA_ARG in cmd else "default"][pid.strip()] = cmd
        return out

    def focus_default_mpv() -> tuple[bool, str, str]:
        """Activate the DEFAULT mpv's window (not "a" mpv window): find the
        window whose wmctrl pid belongs to an mpv process without
        --player-name=e2eb, then activate it by its exact title through the
        fixture's own search path. Once two mpv windows share a title, a
        title regex alone cannot say which one KWin will pick — and the extra
        instance is launched with --title, so this is the only ambiguity to
        solve."""
        pids = set(mpv_pids()["default"])
        if not pids:
            return False, "no default mpv process", ""
        try:
            wins = ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            return False, f"wmctrl unreadable: {e}", ""
        for wid, w in wins.items():
            if str(w["pid"]) not in pids:
                continue
            title = w["title"]
            try:
                ctx.fixture.focus_window(re.escape(title))
            except ctx.probes.ProbeError as e:
                return False, f"focus_window({title!r}) failed: {e}", title
            return True, f"activated window {wid} titled {title!r} " \
                f"(pid {w['pid']})", title
        return False, f"no window listed for mpv pids {sorted(pids)}", ""

    def focused_player(pids: dict) -> str:
        """Which instance owns the focused window right now, as an observed
        fact: the active window's title, matched back to the window list,
        classified by its pid."""
        try:
            active = ctx.probes.active_window(ctx.g)
            wins = ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            return f"unknown (probe failed: {e})"
        pid = ""
        for w in wins.values():
            if w["title"] == active or active in w["title"]:
                pid = str(w["pid"])
                break
        if pid in pids["default"]:
            return MPV_DEFAULT
        if pid in pids["extra"]:
            return MPV_EXTRA
        return f"unknown (active window {active!r}, pid {pid or '?'})"

    # -- fixture -------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        # The guest image ships no mpv (live 2026-11-29: the mpv_idle gate
        # just timed out on a missing binary). a4/a5 self-install their
        # deps via ensure_dep; b12's one package takes the same
        # check-then-dnf route inline. (Image layering is VS-65's job.)
        if ctx.g.sh_try("rpm -q mpv-mpris").startswith("ERR"):
            ctx.log("b12/deps: mpv MPRIS plugin missing — installing")
            # Fedora 43 split MPRIS out of mpv 0.40: the core binary has
            # no MPRIS at all (no --mpris option, no MediaPlayer2
            # strings — live 2026-11-29); the plugin lives in mpv-mpris.
            ctx.g.sh("sudo dnf -y install mpv mpv-mpris", timeout=900)
        # 120 s sine WAV (stdlib wave): with NO stream mpv sits Stopped
        # forever and the flip steps can never fire — a loaded, paused
        # track makes press1->Playing press2->Paused observable (live
        # sequence proof 2026-11-29). Regenerated every run (guest /tmp
        # is per-boot anyway).
        ctx.g.sh(
            "python3 -c \"import wave,struct,math; "
            "w=wave.open('/tmp/e2e-tone.wav','wb'); w.setnchannels(1); "
            "w.setsampwidth(2); w.setframerate(8000); "
            "w.writeframes(b''.join(struct.pack('<h',int(12000*math.sin("
            "i*0.05))) for i in range(8000*120))); w.close()\"")
        ctx.fixture.mpv_idle(media="/tmp/e2e-tone.wav", pause=True)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b12/fixture: mpv with a registered MPRIS name never "
                 f"appeared: {e}")
        return finish(1)
    pids = mpv_pids()
    result["mpris"]["mpv_processes"] = pids
    ok, note, _ = focus_default_mpv()
    if not step("focus-mpv", "(fixture)",
                "the default mpv window is the focused window", note, ok):
        findings.append("without a focused mpv window the consumer key's "
                        "recipient is whatever Plasma hands the key to; the "
                        "flip rows below should be read with that in mind")
    ok, active = kit.active_wait(ctx, r"(?i)mpv", timeout=6.0)
    result["mpris"]["active_window"] = active
    if not ok:
        notes.append(f"active window after focusing mpv: {active!r}")

    baseline = status()
    result["mpris"]["baseline_default"] = baseline
    inventory("before_second_player")
    notes.append("fixture mpv loads a looped 120 s WAV paused (see the "
                 "tone-generation comment): baseline is then Paused and "
                 "the flip sequence is Paused->Playing->Paused — the "
                 "card's (Playing, then Paused) with a real stream behind "
                 "it; bare --idle can only ever read Stopped")

    # -- the flip: play, play in ONE inject, timeline as the witness ---------
    out_flip = start_watcher("flip", 180.0)
    result["phrases"].append([PLAY, PLAY])
    try:
        inj1 = kit.inject(ctx, [PLAY, PLAY])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b12/inject-play-twice: {e}")
        return finish(1)
    rows = inj1.delivers(inj1.g_of(1)) + inj1.delivers(inj1.g_of(2))
    observed = "; ".join(f"{inj1.g_of(i)}: route={d.get('route')} "
                         f"cmd={d.get('cmd')!r} action={d.get('action')!r} "
                         f"target={d.get('target')!r} "
                         f"error={d.get('error')!r}"
                         for i in (1, 2) for d in inj1.delivers(inj1.g_of(i)))
    ok = len(rows) == 2 and all(
        d.get("route") == "command" and d.get("action") == "keys"
        and d.get("target") == "XF86AudioPlay" and d.get("error") is None
        for d in rows)
    step("play-delivered-twice", f"{PLAY}, {PLAY}",
         "two deliver rows route=command action=keys target=XF86AudioPlay "
         "(the map's single Play/Pause entry; 'pause' is its alias)",
         observed or "no deliver events", ok)

    tl = timeline(out_flip, "flip", need=2, timeout=15.0)
    changes = [r for r in tl if r.get("phase") == "change"
               and r.get("name") == MPV_DEFAULT]
    seq = [f"{r.get('name', '').rsplit('.', 1)[-1]}={r.get('status')}"
           for r in tl if r.get("phase") in ("baseline", "change")]
    result["mpris"]["flip_sequence"] = seq
    got1 = changes[0].get("status") if len(changes) >= 1 else "<no change>"
    got2 = changes[1].get("status") if len(changes) >= 2 else "<no change>"
    step("play1-playing", PLAY,
         f"PlaybackStatus goes to Playing (baseline was {baseline!r})",
         f"first transition -> {got1!r} (sequence {seq})", got1 == "Playing")
    step("play2-paused", PLAY,
         "PlaybackStatus goes to Paused on the second press",
         f"second transition -> {got2!r} (sequence {seq})", got2 == "Paused")
    ok, waited = kit.poll(lambda: status() == "Paused", 10.0, 2.0)
    final = status()
    result["mpris"]["final_default"] = final
    step("final-state-paused", f"{PLAY}, {PLAY}",
         "live PlaybackStatus poll settles on Paused within 10 s",
         f"PlaybackStatus={final!r} after {waited:.1f} s", ok)

    # -- VS-30 inventory: a second player, then ONE press --------------------
    extra = {"launched": False}
    result["vs30_inventory"]["extra_player"] = extra
    try:
        ctx.fixture.launch("mpv", "--idle", EXTRA_ARG,
                           f"--title={EXTRA_TITLE}", "--force-window",
                           "--no-audio")
        extra["launched"] = True
    except (ctx.probes.ProbeError, RuntimeError) as e:
        findings.append(f"could not launch the second player: {e}")
    if extra["launched"]:
        found, _ = kit.poll(
            lambda: bool(kit.bus_names_matching(ctx,
                                                re.escape(MPV_EXTRA))),
            30.0, 2.0)
        extra["bus_name_seen"] = found
        if not found:
            findings.append(f"{MPV_EXTRA} never appeared on the bus — the "
                            "inventory below is one-player evidence only")
    inv = inventory("after_second_player")
    extra["names"] = [p.get("bus_name") for p in inv.get("players", [])]
    extra["identities"] = {p.get("bus_name"): p.get("identity")
                           for p in inv.get("players", [])}
    extra["cmdlines"] = {p.get("bus_name"): p.get("cmdline")
                         for p in inv.get("players", [])}

    pids2 = mpv_pids()
    result["vs30_inventory"]["mpv_processes"] = pids2
    fok, fnote, _ftitle = focus_default_mpv()
    extra["focus_note"] = fnote
    extra["focused_player"] = focused_player(pids2)
    if not fok:
        findings.append(f"the focused half of the inventory is weaker here: "
                        f"{fnote}")

    out_inv = start_watcher("inventory", 90.0)
    result["phrases"].append([PLAY])
    try:
        inj2 = kit.inject(ctx, [PLAY])
    except (kit.KitError, RuntimeError) as e:
        ctx.fail(f"b12/inject-play-inventory: {e}")
        return finish(1)
    d = inj2.deliver(inj2.g_of(1))
    step("inventory-press-delivered", PLAY,
         "deliver route=command action=keys target=XF86AudioPlay",
         (f"route={d.get('route')} action={d.get('action')} "
          f"target={d.get('target')!r}") if d else "no deliver event",
         bool(d) and d.get("route") == "command")
    tl2 = timeline(out_inv, "inventory", need=1, timeout=12.0)
    changed_names = sorted({r.get("name") for r in tl2
                            if r.get("phase") == "change" and r.get("name")})
    baselined = sorted({r.get("name") for r in tl2
                        if r.get("phase") == "baseline"})
    reacted = [n for n in baselined if n in changed_names]
    silent = [n for n in baselined if n not in changed_names]
    extra["timeline"] = tl2
    focused_player_now = extra.get("focused_player", "")
    result["vs30_inventory"]["press_with_two_players"] = {
        "players_seen": baselined,
        "reacted": reacted,
        "did_not_react": silent,
        "focused_player": focused_player_now,
        "reading": (
            "the focused player's MPRIS name changed state and the other "
            "did not" if focused_player_now in reacted
            and len(silent) == len(baselined) - len(reacted) and silent
            else "no focused-vs-other conclusion: see the rows above"),
    }
    findings.append(
        "VS-30 inventory press: with the players "
        f"{', '.join(baselined) or 'none seen'}, focused player "
        f"{focused_player_now or 'unknown'}, the press moved "
        f"{reacted or 'nobody'} and left {silent or 'nobody'} alone")
    notes.append("with the VS-30 fix the focused player answers from the "
                 "executor itself (executors._route_media_to_focused): a "
                 "media-target keys whose focused app owns an MPRIS name is "
                 "sent PlayPause on the bus instead of the keysym; the "
                 "inventory above now records that route, and the leg below "
                 "asserts it")

    # -- VS-30 fix: the focused player answers (asserted leg) ----------------
    CLEM = "org.mpris.MediaPlayer2.clementine"

    def qbus_call(name: str, member: str, *extra: str) -> str:
        return ctx.g.sh_try(
            f"{ctx.g.env_pre} {ctx.fixture.qdbus()} {name} "
            f"/org/mpris/MediaPlayer2 {member}"
            + "".join(f" {shlex.quote(x)}" for x in extra))

    def focus_app(app: str) -> tuple[bool, str]:
        """Focus one app's window, by PID then exact title (the fixture's
        own search path): titles can be TRACK names (clementine shows
        "tone", a substring of mpv's "e2e-tone.wav - MPV"), so the PID
        picks the window and the regex is anchored — an unanchored
        substring match once activated mpv while meaning clementine."""
        raw = ctx.g.sh_try(f"pgrep -x {shlex.quote(app)}")
        pids = {ln.strip() for ln in raw.splitlines()
                if ln.strip().isdigit()}
        if not pids:
            return False, f"no {app} process"
        try:
            wins = ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            return False, f"windows probe failed: {e}"
        for wid, w in wins.items():
            if str(w["pid"]) in pids:
                try:
                    ctx.fixture.focus_window(rf"^{re.escape(w['title'])}$")
                except ctx.probes.ProbeError as e:
                    return False, f"focus_window({w['title']!r}) failed: {e}"
                return True, (f"activated window {wid} titled "
                              f"{w['title']!r} (pid {w['pid']})")
        return False, f"no window listed for {app} pids {sorted(pids)}"

    try:
        ctx.fixture.clementine_ready()
        qbus_call(CLEM, "org.mpris.MediaPlayer2.Player.OpenUri",
                  "file:///tmp/e2e-tone.wav")
        qbus_call(CLEM, "org.mpris.MediaPlayer2.Player.Play")
        qbus_call(MPV_DEFAULT, "org.mpris.MediaPlayer2.Player.Play")
    except (ctx.probes.ProbeError, RuntimeError) as e:
        ctx.fail(f"b12/vs30-leg: clementine never became a registered "
                 f"player: {e}")
        return finish(1)
    ok, _ = kit.poll(lambda: status(CLEM) == "Playing", 15.0, 2.0)
    step("two-players-playing", "(fixture)",
         "mpv and clementine both report PlaybackStatus Playing",
         f"mpv={status(MPV_DEFAULT)!r} clementine={status(CLEM)!r}", ok)

    # 1. mpv focused: pause reaches mpv, clementine does not move.
    fok, fnote, _ftitle = focus_default_mpv()
    kit.active_wait(ctx, r"(?i)mpv", timeout=6.0)
    result["phrases"].append([PAUSE_ALIAS])
    if fok:
        try:
            kit.inject(ctx, [PAUSE_ALIAS])
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b12/inject-focus-mpv: {e}")
            return finish(1)
        moved, _ = kit.poll(lambda: status(MPV_DEFAULT) == "Paused", 10.0,
                            2.0)
        step("focus-mpv-pauses-mpv", PAUSE_ALIAS,
             "the focused player's own MPRIS status goes to Paused",
             f"mpv={status(MPV_DEFAULT)!r} ({fnote})", moved)
        drifted, _ = kit.poll(lambda: status(CLEM) != "Playing", 4.0, 2.0)
        step("focus-mpv-keeps-clementine", PAUSE_ALIAS,
             "the unfocused clementine stays Playing for 4 s "
             "(no misroute, no Plasma side-effect)",
             f"clementine={status(CLEM)!r}", not drifted)

    # 2. clementine focused: pause reaches clementine, mpv does not move.
    #    Both players are put Playing immediately before this press (the
    #    leg's own precondition, live 2026-12-08: a press that lands
    #    nowhere must not be able to hide behind a stale leg-1 state) — so
    #    correct routing ends (clementine Paused, mpv Playing) and any
    #    misroute ends the opposite way.
    qbus_call(CLEM, "org.mpris.MediaPlayer2.Player.Play")
    qbus_call(MPV_DEFAULT, "org.mpris.MediaPlayer2.Player.Play")
    kit.poll(lambda: status(CLEM) == "Playing"
             and status(MPV_DEFAULT) == "Playing", 10.0, 2.0)
    fok, fnote = focus_app("clementine")
    if not step("focus-clementine-window", "(fixture)",
                "clementine's window becomes the active window", fnote, fok):
        findings.append("the clementine leg is weaker: " + fnote)
    if fok:
        kit.active_wait(ctx, r"(?i)clementine|tone", timeout=6.0)
        result["phrases"].append([PAUSE_ALIAS])
        try:
            kit.inject(ctx, [PAUSE_ALIAS])
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b12/inject-focus-clementine: {e}")
            return finish(1)
        moved, _ = kit.poll(lambda: status(CLEM) == "Paused", 10.0, 2.0)
        step("focus-clementine-pauses-clementine", PAUSE_ALIAS,
             "clementine's own MPRIS status goes to Paused (identity "
             "org.kde.clementine resolves to the clementine service)",
             f"clementine={status(CLEM)!r} mpv={status(MPV_DEFAULT)!r}",
             moved)
        drifted, _ = kit.poll(lambda: status(MPV_DEFAULT) != "Playing",
                              4.0, 2.0)
        step("focus-clementine-keeps-mpv", PAUSE_ALIAS,
             "the unfocused mpv stays Playing for 4 s",
             f"mpv={status(MPV_DEFAULT)!r}", not drifted)

    # 3. Fallback invariant: with NO player focused, the keysym still
    #    fires and a player still answers — the owner's kept behavior.
    fallback: dict = {}
    result["vs30_inventory"]["fallback"] = fallback
    try:
        ctx.fixture.launch("konsole")
        ctx.fixture.wait_window(r"Konsole", timeout=30)
        fok3, fnote3 = focus_app("konsole")
        if not fok3:
            raise ctx.probes.ProbeError(f"konsole focus: {fnote3}")
        # Answering is proven as a CHANGE from the pre-press snapshot, not
        # against an assumed permutation of the two players' states: with
        # any player Playing, the keysym must move something within 10 s.
        before = {MPV_DEFAULT: status(MPV_DEFAULT), CLEM: status(CLEM)}
        qbus_call(MPV_DEFAULT, "org.mpris.MediaPlayer2.Player.Play")
        kit.poll(lambda: status(MPV_DEFAULT) == "Playing", 10.0, 2.0)
        before[MPV_DEFAULT] = status(MPV_DEFAULT)
        result["phrases"].append([PAUSE_ALIAS])
        kit.inject(ctx, [PAUSE_ALIAS])

        def answered() -> bool:
            return any(status(n) != v for n, v in before.items())
        ok, _ = kit.poll(answered, 10.0, 2.0)
        fallback = {"before": before, "mpv": status(MPV_DEFAULT),
                    "clementine": status(CLEM), "answered": ok}
        result["vs30_inventory"]["fallback"] = fallback
        step("fallback-nonplayer-focus", PAUSE_ALIAS,
             "konsole focused: no MPRIS name for the focused app, the "
             "keysym fires and some player's status changes",
             f"before={ {k.rsplit('.', 1)[-1]: v for k, v in before.items()} } "
             f"after={ {n: status(n) for n in before} }", ok)
    except (ctx.probes.ProbeError, kit.KitError, RuntimeError) as e:
        ctx.fail(f"b12/fallback-leg: {e}")

    # -- cleanup -------------------------------------------------------------
    ctx.g.sh_try(f"pkill -f {shlex.quote(EXTRA_ARG)}")
    gone, _ = kit.poll(
        lambda: not kit.bus_names_matching(ctx, re.escape(MPV_EXTRA)), 20.0,
        2.0)
    if not gone:
        ctx.g.sh_try(f"pkill -9 -f {shlex.quote(EXTRA_ARG)}")
        gone, _ = kit.poll(
            lambda: not kit.bus_names_matching(ctx, re.escape(MPV_EXTRA)),
            10.0, 2.0)
    result["cleanup"]["extra_player_gone"] = gone
    step("cleanup-extra-player", "(cleanup)",
         f"{MPV_EXTRA} gone from the bus (the next scenario starts clean)",
         f"gone={gone}", gone)
    ctx.g.sh_try("pkill -x clementine")
    gone, _ = kit.poll(
        lambda: not kit.bus_names_matching(ctx, re.escape(CLEM)), 20.0, 2.0)
    if not gone:
        ctx.g.sh_try("pkill -9 -x clementine")
        gone, _ = kit.poll(
            lambda: not kit.bus_names_matching(ctx, re.escape(CLEM)),
            10.0, 2.0)
    result["cleanup"]["clementine_gone"] = gone
    step("cleanup-clementine", "(cleanup)",
         f"{CLEM} gone from the bus (the next scenario starts clean)",
         f"gone={gone}", gone)
    stop_watchers()
    result["cleanup"]["watchers_stopped"] = watchers
    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario "
                     "b12_media")
