"""lib/fixture.py — desktop-state builder with readiness gates (VS-62).

Every Fixture method is idempotent against a fresh login (autologin tester)
and ENDS with a readiness gate: poll with timeout, never a blind sleep
longer than 2 s. A method returning means the desktop is in the promised
state; a failure raises ProbeError (shared with lib/probes.py) naming the
gate that timed out, so a scenario failure says which state never formed.

KWin is never reconfigured (banned — decision record VS-36 v3: it destroys
the Alt+Tab chain) and nothing is installed on disk. Desktop knobs use:
kwriteconfig6 (+ KWin's KConfigWatcher hot-reload), qdbus introspection
discovered AT RUNTIME (never a guessed signature), and one-shot /Scripting
JS as the last resort — the kwinscript.py _one_shot pattern.
"""
from __future__ import annotations

import re
import shlex
import time
from pathlib import Path

from .guest import REPO
from .probes import ProbeError, windows

PAGES_DIR = REPO / "tests" / "e2e" / "pages"


def _wait(pred, timeout_s: float, what: str, interval_s: float = 1.0) -> None:
    """Poll pred() until truthy or raise ProbeError(what). The one gate
    primitive — interval <= 2 s per the contract's timing rule."""
    deadline = time.monotonic() + timeout_s
    while True:
        if pred():
            return
        if time.monotonic() >= deadline:
            raise ProbeError(f"readiness gate timed out: {what}")
        time.sleep(interval_s)


def _wid_arg(tool: str, wid) -> str:
    """Per-tool window-id argument shape, live on kwin_wayland 2026-11-29:
    kdotool ids are `{uuid}` strings and the braces are SYNTAX — a bare
    uuid parses as a (nonexistent) command; xdotool takes numeric ids
    verbatim."""
    s = str(wid)
    if tool == "kdotool" and not s.startswith("{"):
        return "{" + s + "}"
    return s


def _page_title(url: str) -> str | None:
    """Title of a file:// URL that points into tests/e2e/pages/ — read from
    the HOST copy of the page (synced byte-identical to the guest), so
    firefox_page can gate on the exact <title> the contract pins."""
    m = re.match(r"file://(/home/tester/voicectl/tests/e2e/pages/[^?#]+)",
                 url)
    if not m:
        return None
    local = PAGES_DIR / Path(m.group(1)).name
    if not local.is_file():
        return None
    t = re.search(r"<title[^>]*>(.*?)</title>",
                  local.read_text(encoding="utf-8"), re.S | re.I)
    return t.group(1).strip() if t else None


class Fixture:
    """Builder over one Guest handle. All calls run through g.sh/env_pre."""

    def __init__(self, g) -> None:
        self.g = g
        self._qdbus_tool: str | None = None

    # -- spawning -----------------------------------------------------------

    def launch(self, app: str, *argv: str, env: str | None = None) -> None:
        """Detached spawn that cannot hang ssh: setsid + all three fds off the
        sshd pipes (e2e_replay lesson: an inherited pipe keeps ssh open until
        the app dies). env defaults to the desktop environment."""
        pre = self.g.env_pre if env is None else env
        cmd = shlex.join([app, *argv])
        self.g.sh(f"{pre} setsid {cmd} < /dev/null > /dev/null 2>&1 & "
                  "echo LAUNCHED")

    def firefox_page(self, url: str, new_window: bool = False,
                     profile: str = "/tmp/e2e-ff") -> None:
        """Open url in Firefox (own profile, --no-remote so an existing
        window never swallows the request). Gate: the page's <title> shows up
        in wmctrl within 30 s; a non-repo url gates on any Firefox window."""
        argv = ["--no-remote", "--profile", profile]
        if new_window:
            argv.append("--new-window")
        argv.append(url)
        # Firefox refuses to CREATE the --profile dir: a missing path
        # yields a "Profile Missing" dialog and no page window (live
        # 2026-11-29, b9 breaker) — pre-create it.
        self.g.sh(f"mkdir -p {shlex.quote(profile)}")
        self.launch("firefox", *argv)
        title = _page_title(url)
        if title is not None:
            self.wait_window(re.escape(title), timeout=30)
        else:
            self.wait_window(r"(?i)firefox", timeout=30)

    def konsole_tabs(self, n: int, tab_title: str) -> None:
        """One Konsole with n tabs, tab i titled '<tab_title> <i>'.
        Readiness gate: Konsole's DBus session objects (discovered at
        runtime) reach n — the tab count as KWin-agnostic truth. Titles are
        set through org.kde.konsole.Session.setTabTitle when introspection
        finds it; without it the tabs exist but keep default titles (a
        printed note, not a failure — scenarios match tabs by position)."""
        self.launch("konsole")
        _wait(lambda: self._konsole_service() is not None, 30,
              "konsole appeared on the session bus")
        svc = self._konsole_service()
        for want in range(2, n + 1):
            if len(self._konsole_sessions()) < want:
                # `konsole --new-tab` blocks forever under Wayland (it
                # resolves the "active window" X11-style and finds
                # nothing) — create tabs on the live instance via D-Bus:
                # org.kde.konsole.Window.newSession on /Windows/1 returns
                # the new session id and grows /Sessions (live 2026-11-29).
                self.g.sh(f"{self.g.env_pre} {self.qdbus()} "
                          f"{shlex.quote(svc)} /Windows/1 "
                          "org.kde.konsole.Window.newSession")
            _wait(lambda w=want: len(self._konsole_sessions()) >= w, 15,
                  f"konsole reached {want} tab(s)")
        sessions = sorted(self._konsole_sessions(),
                          key=lambda o: int(o.rsplit("/", 1)[-1]))
        titled = False
        for i, obj in enumerate(sessions[:n], 1):
            if "setTabTitle" in self._dbus_members(svc, obj,
                                                   "org.kde.konsole.Session"):
                # dot member syntax + env_pre: the spaces form is dead
                # and a bare qdbus call has no session-bus address
                # (both live facts, 2026-11-29)
                out = self.g.sh_try(
                    f"{self.g.env_pre} {self.qdbus()} {shlex.quote(svc)} "
                    f"{obj} org.kde.konsole.Session.setTabTitle "
                    f"{shlex.quote(f'{tab_title} {i}')}")
                titled = "ERR" not in out
        if not titled:
            print(f"[fixture] note: konsole setTabTitle unavailable on this "
                  f"build — tabs keep default titles", flush=True)
        self.wait_window(r"(?i)konsole", timeout=30)

    def dolphin(self, path: str) -> None:
        """Dolphin showing `path`. Gate: wmctrl shows a Dolphin window whose
        title carries the directory's basename (Dolphin titles windows by
        folder name), 30 s."""
        self.launch("dolphin", path)
        base = Path(path).name or path
        self.wait_window(rf"(?i){re.escape(base)}.*Dolphin|Dolphin",
                         timeout=30)

    def mpv_idle(self, media: str = "", pause: bool = False) -> None:
        """mpv with a window, registered on MPRIS (gate: the bus name,
        30 s). Missing binary fails LOUD (the image lacks mpv — callers
        install it). `media` = a path mpv loads (looped): PlaybackStatus
        can then actually transition — with bare --idle and no stream
        there is nothing to play, so 'play' keys leave it Stopped forever
        (live 2026-11-29); `pause` starts it paused so the first key
        press reads a Playing transition. NOTE Fedora 43's mpv 0.40 core
        has no MPRIS at all — the `mpv-mpris` plugin package must be
        installed too (b12 installs both)."""
        if self.g.sh_try("command -v mpv").startswith("ERR"):
            raise ProbeError("mpv is not installed on the guest")
        argv = ["--force-window"]
        if media:
            argv += ["--loop-file=inf", *(["--pause"] if pause else []),
                     media]
        else:
            argv += ["--idle", "--no-audio"]
        self.launch("mpv", *argv)
        _wait(lambda: any("mpris" in ln and ".mpv" in ln
                          for ln in self.g.sh_try(
                              f"{self.g.env_pre} {self.qdbus()}").splitlines()),
              30, "mpv registered org.mpris.MediaPlayer2.mpv")

    def transmission(self) -> None:
        """Transmission-Qt GUI — the Fedora binary is `transmission-gtk`
        (verified on the guest 2026-11-29); missing fails loud like
        mpv_idle."""
        if self.g.sh_try("command -v transmission-gtk").startswith("ERR"):
            raise ProbeError("transmission-gtk is not installed on the "
                             "guest")
        self.launch("transmission-gtk")
        self.wait_window(r"(?i)transmission", timeout=30)

    # -- windows ------------------------------------------------------------

    def wait_window(self, title_regex: str, timeout: int = 30) -> str:
        """Gate on a window title matching title_regex (probes.windows —
        kdotool/KWin, both stacks; wmctrl is X11-only); returns "<wid>
        <title>"."""
        hit: list[str] = []

        def pred() -> bool:
            for wid, w in windows(self.g).items():
                if re.search(title_regex, w["title"]):
                    hit.append(f"{wid} {w['title']}")
                    return True
            return False

        _wait(pred, timeout, f"window matching {title_regex!r} in the "
                             f"KWin window list")
        return hit[-1]

    def focus_window(self, title_regex: str) -> str:
        """Activate the first window matching title_regex (kdotool
        windowactivate — NO --sync flag on this kdotool build and ids must
        be braced `{uuid}`, live 2026-11-29; xdotool fallback keeps
        --sync for the X11 stack). Returns the window id used."""
        wid = self._search_id(title_regex)
        for tool in ("kdotool", "xdotool"):
            verb = (f"windowactivate {_wid_arg(tool, wid)}"
                    if tool == "kdotool"
                    else f"windowactivate --sync {wid}")
            out = self.g.sh_try(f"{self.g.env_pre} {tool} {verb}")
            if "ERR" in out:
                continue
            want = _wid_arg(tool, wid)

            def activated(want=want) -> bool:
                g = self.g.sh_try(
                    f"{self.g.env_pre} {tool} getactivewindow").strip()
                return g == want or g.strip("{}") == str(wid).strip("{}")

            try:
                _wait(activated, 8, f"activation of {wid} to land "
                                    f"(getactivewindow == {want})",
                      interval_s=0.5)
            except ProbeError:
                continue
            return wid
        raise ProbeError(f"focus_window: no tool could activate {wid} "
                         f"matching {title_regex!r}")

    def move_window(self, title_regex: str, x: int, y: int,
                    w: int, h: int) -> str:
        """Move+size the first matching window (kdotool windowmove/
        windowsize per contract, braced ids; xdotool fallback for the
        X11 stack)."""
        wid = self._search_id(title_regex)
        for tool in ("kdotool", "xdotool"):
            wa = _wid_arg(tool, wid)
            r1 = self.g.sh_try(f"{self.g.env_pre} {tool} windowmove {wa} "
                               f"{x} {y}")
            r2 = self.g.sh_try(f"{self.g.env_pre} {tool} windowsize {wa} "
                               f"{w} {h}")
            if "ERR" not in r1 and "ERR" not in r2:
                return wid
        raise ProbeError(f"move_window: no tool could move {wid} "
                         f"matching {title_regex!r}")

    def close_all(self) -> None:
        """pkill the fixture apps; gate: wmctrl shows none of their classes
        within 15 s (a dying window still listed would poison the next
        scenario's window probes)."""
        self.g.sh_try("pkill -f firefox; pkill -f konsole; pkill -f dolphin; "
                      "pkill -f 'mpv '; pkill -f transmission; true")
        pat = re.compile(r"(?i)firefox|konsole|dolphin|mpv|transmission")

        def gone() -> bool:
            return not any(pat.search(w["title"])
                           for w in windows(self.g).values())

        _wait(gone, 15, "fixture windows gone from the KWin window list")

    # -- virtual desktops -----------------------------------------------------

    def set_desktops(self, n: int) -> None:
        """Virtual-desktop count = n, idempotently, over the live D-Bus
        surface. KWin 6.5 (guest, verified 2026-11-29):
        org.kde.KWin /VirtualDesktopManager — `count` is READ-ONLY, there is
        no setNumberOfDesktops, kwinrc [desktops] Number= does NOT hot-apply
        via KConfigWatcher, and no JS setter is reachable. The working
        mutation is per-desktop: createDesktop(position, name) /
        removeDesktop(id) — so grow/shrink by delta, then gate on count.
        NEVER /KWin reconfigure (VS-36 v3 ruling)."""
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            count = self._desktop_count()
            if count == n:
                return
            if count < n:
                self.g.sh(f"{self.g.env_pre} {self.qdbus()} org.kde.KWin "
                          "/VirtualDesktopManager "
                          "org.kde.KWin.VirtualDesktopManager.createDesktop "
                          f"{count + 1} ''")
            else:
                # remove the LAST desktop: ids come from the `desktops`
                # property rows "id number name"; highest number last.
                # --literal: the property type is a(uss); plain qdbus
                # refuses to render it at all (live 2026-11-29).
                out = self.g.sh(
                    f"{self.g.env_pre} {self.qdbus()} --literal org.kde.KWin "
                    "/VirtualDesktopManager "
                    "org.kde.KWin.VirtualDesktopManager.desktops")
                rows = [ln.split() for ln in out.splitlines() if ln.strip()]
                rows.sort(key=lambda r: int(r[1]) if len(r) > 1 and
                         r[1].lstrip("-").isdigit() else 0)
                victim = rows[-1][0] if rows and rows[-1] else ""
                if not victim:
                    raise ProbeError(f"cannot shrink desktops: no id in "
                                     f"desktops property: {out[:200]}")
                self.g.sh(f"{self.g.env_pre} {self.qdbus()} org.kde.KWin "
                          "/VirtualDesktopManager "
                          "org.kde.KWin.VirtualDesktopManager.removeDesktop "
                          f"{victim}")
            # each call moves the count by exactly one — wait for the
            # DELTA, never for the final n (a fixed 3-step cap and a
            # wait-for-n both bit b10 round 6, 2026-11-29)
            _wait(lambda prev=count: self._desktop_count() != prev, 10,
                  f"desktop count to move from {count}", interval_s=0.5)
        raise ProbeError(f"desktop count stuck at {self._desktop_count()}, "
                         f"wanted {n}")

    def desktop_count(self) -> int:
        return self._desktop_count()

    # -- qdbus / KWin plumbing ----------------------------------------------

    def qdbus(self) -> str:
        """The qdbus binary this guest ships (same chain as
        executors._KDE_TOOLS), cached per Fixture."""
        if self._qdbus_tool is None:
            for tool in ("qdbus-qt6", "qdbus6", "qdbus"):
                if "ERR" not in self.g.sh_try(f"command -v {tool}"):
                    self._qdbus_tool = tool
                    break
            else:
                raise ProbeError("no qdbus binary (dnf install qdbus-qt6)")
        return self._qdbus_tool

    def _dbus_members(self, service: str, path: str, iface: str) -> list[str]:
        """Method/signal/property names of one interface, from qdbus' own
        object dump (`qdbus <svc> <path>` — the third qdbus argument is a
        METHOD call, never an interface filter: passing the iface there is
        an error, and that silently zeroed every lookup — b10 breaker
        2026-11-29). Dump lines, verified live on KWin 6.5:
          method uint org.kde.KWin.X.count()
          signal void org.kde.KWin.X.changed(uint c)
          property read uint org.kde.KWin.X.count
          property readwrite QString org.kde.KWin.X.current
        — properties carry an access token and NO parens. Unparseable
        output yields [] — locators FAIL LOUD instead of guessing."""
        out = self.g.sh_try(f"{self.g.env_pre} {self.qdbus()} "
                            f"{service} {path}")
        if out.startswith("ERR"):
            return []
        names = []
        for ln in out.splitlines():
            ln = ln.strip()
            if iface not in ln:
                continue
            m = (re.match(r"(?:method|signal)\s+\S+\s+([\w.]+)\s*\(", ln)
                 or re.match(r"property\s+(?:read|readwrite|write)\s+\S+\s+"
                             r"([\w.]+)\s*$", ln))
            if m and m.group(1).startswith(iface + "."):
                names.append(m.group(1).rsplit(".", 1)[-1])
        return names

    def _desktop_count(self) -> int:
        """Current number of virtual desktops: the `count` property of
        org.kde.KWin /VirtualDesktopManager (KWin 6.5's surface, verified
        live 2026-11-29; the older /VirtualDesktops object does not exist
        on this build). Checked against introspection, never guessed."""
        svc, path, iface = ("org.kde.KWin", "/VirtualDesktopManager",
                            "org.kde.KWin.VirtualDesktopManager")
        if not any(re.search(r"count|numberOfDesktops", m, re.I)
                   for m in self._dbus_members(svc, path, iface)):
            raise ProbeError("no KWin virtual-desktops object exposes a "
                             "desktop count member (introspected: none)")
        out = self.g.sh_try(f"{self.g.env_pre} {self.qdbus()} {svc} {path} "
                            f"{iface}.count")
        out = out.strip()
        if out.startswith("ERR"):
            raise ProbeError(f"desktop count read failed: {out[:200]}")
        try:
            return int(out.split()[-1])
        except ValueError:
            raise ProbeError(f"desktop count is not a number: {out[:200]}")

    # -- konsole discovery ----------------------------------------------------

    def _konsole_service(self) -> str | None:
        for ln in self.g.sh_try(f"{self.g.env_pre} {self.qdbus()}").splitlines():
            ln = ln.strip()
            if ln.lower().startswith("org.kde.konsole"):
                return ln
        return None

    def _konsole_sessions(self) -> list[str]:
        """DBus object paths of the konsole Session objects — one per tab."""
        svc = self._konsole_service()
        if svc is None:
            return []
        out = self.g.sh_try(f"{self.g.env_pre} {self.qdbus()} "
                            f"{shlex.quote(svc)}")
        return [ln.strip() for ln in out.splitlines()
                if re.fullmatch(r"/Sessions/\d+", ln.strip())]

    def konsole_screen_text(self) -> str | None:
        """Visible text of the FIRST Konsole tab via D-Bus
        (org.kde.konsole.Session.getAllDisplayedText — Konsole 6; the old
        screenText method is gone, live 2026-11-29) — what makes a Konsole
        row in a paste matrix checkable: the right chord inserts text, the
        wrong chord is an invisible no-op. None when no surface answers
        (callers note, never crash)."""
        svc = self._konsole_service()
        if svc is None:
            return None
        sessions = sorted(self._konsole_sessions(), key=lambda s: int(
            s.rsplit("/", 1)[-1]))
        if not sessions:
            return None
        out = self.g.sh_try(f"{self.g.env_pre} {self.qdbus()} {svc} "
                            f"{sessions[0]} org.kde.konsole.Session."
                            "getAllDisplayedText")
        if out.startswith("ERR"):
            return None
        return out

    def _search_id(self, title_regex: str) -> str:
        """Window id for title_regex via kdotool/xdotool search, falling back
        to the wmctrl hex id (usable by xdotool on the X11 stack)."""
        for tool in ("kdotool", "xdotool"):
            out = self.g.sh_try(f"{self.g.env_pre} {tool} search "
                                f"{shlex.quote(title_regex)}")
            # kdotool answers {uuid} ids, xdotool digits — accept both
            # (digit-only parsing silently dead-ended every Wayland
            # _search_id on the wmctrl fallback, latent until b8 2026-11-29)
            ids = [ln.strip() for ln in out.splitlines()
                   if ln.strip().isdigit() or ln.strip().startswith("{")]
            if ids:
                return ids[0]
        for wid, w in windows(self.g).items():
            if re.search(title_regex, w["title"]):
                return wid
        raise ProbeError(f"no window id found for {title_regex!r}")
