"""tests/e2e/lib/kwin_desktops.py — which virtual desktop is a window on?

b10 must assert "the move landed on the window, not on the view". KWin's
numbering is only trustworthy when READ, never guessed, so this helper
discovers its route at runtime, in this order:

  1. qdbus org.kde.KWin /KWin org.kde.KWin — introspected members. If the
     build answers `windowList` AND `getWindowInfo`, iterate the window
     refs, read each window's JSON info, and take the caption + the
     desktop-family integer member (the key is found in the JSON itself,
     never hardcoded blind).
  2. kdotool search --name <regex> + get_desktop_for_window <id> — the
     same tool the move_window executor uses, so it cannot drift from the
     command's reality; its base (0- or 1-based) is pinned by the caller's
     calibration read, not by a comment.
  3. wmctrl -lp's desktop column — a fallback that may lie on pure-Wayland
     compositors; it reports its method name so the scenario's evidence
     says which truth was used.

Every function is read-only. The returned dicts carry `method` and
`detail` so result.json records which route answered.
"""

from __future__ import annotations

import re
import shlex

_METHOD_GETWINDOWINFO = "kwin.getWindowInfo"
_METHOD_KDTOOL = "kdotool get_desktop_for_window"
_METHOD_WMCTRL = "wmctrl -lp desktop column"


def qdbus_tool(g) -> str | None:
    """The qdbus binary this guest ships (same chain as lib/probes.py)."""
    for tool in ("qdbus-qt6", "qdbus6", "qdbus"):
        if "ERR" not in g.sh_try(f"command -v {tool}"):
            return tool
    return None


def _members(g, tool: str) -> list[str]:
    """Method names of /KWin org.kde.KWin via qdbus introspection."""
    out = g.sh_try(f"{g.env_pre} {tool} org.kde.KWin /KWin org.kde.KWin")
    if out.startswith("ERR"):
        return []
    names = []
    for ln in out.splitlines():
        m = re.match(r"(?:method|signal|property)\s+\S+\s+([\w.]+)\s*\(", ln.strip())
        if m:
            names.append(m.group(1).rsplit(".", 1)[-1])
    return names


def _unquote_qdbus(text: str) -> str:
    """qdbus prints a QString with its inner quotes backslash-escaped;
    undo that once so plain JSON regexes apply."""
    return text.replace("\\\\", "\x00").replace('\\"', '"').replace("\x00", "\\")


def _via_getwindowinfo(g, tool: str, title_rx: re.Pattern) -> list[dict] | None:
    members = _members(g, tool)
    if "windowList" not in members:
        return None
    info_member = next((m for m in members if re.fullmatch(r"get[Ww]indowInfo", m)), None)
    if info_member is None:
        return None
    out = g.sh_try(f"{g.env_pre} {tool} org.kde.KWin /KWin org.kde.KWin.{info_member}")
    if out.startswith("ERR"):
        return None
    refs = [ln.strip() for ln in out.splitlines() if ln.strip().isdigit()]
    hits: list[dict] = []
    for ref in refs:
        raw = g.sh_try(
            f"{g.env_pre} {tool} org.kde.KWin /KWin org.kde.KWin.{info_member} {shlex.quote(ref)}"
        )
        if raw.startswith("ERR"):
            continue
        txt = _unquote_qdbus(raw)
        m_cap = re.search(r'"caption"\s*:\s*"([^"]*)"', txt)
        if not m_cap or not title_rx.search(m_cap.group(1)):
            continue
        desktops = re.findall(r'"(\w*[dD]esktop\w*)"\s*:\s*(-?\d+)', txt)
        desktops = [(k, int(v)) for k, v in desktops if not re.search(r"all|sticky", k, re.I)]
        if not desktops:
            continue
        key, value = desktops[0]
        hits.append(
            {
                "caption": m_cap.group(1),
                "desktop": value,
                "ref": ref,
                "method": _METHOD_GETWINDOWINFO,
                "detail": f"json key {key!r}",
            }
        )
    return hits or None


def _via_kdotool(g, title_rx: re.Pattern) -> list[dict] | None:
    # kdotool search does not do useful title matching here: its pattern
    # reaches the KWin script as a JS RegExp literal, so regex metacharacters
    # in the pattern break the script ("No such object path
    # '/Scripting/Script0'") and even a plain word answers empty for windows
    # that show it. Search with '.*' — the one literal
    # the script survives — and keep the ids whose getwindowname answers the
    # caller's regex.
    out = g.sh_try(f"{g.env_pre} kdotool search --name '.*'")
    if out.startswith("ERR"):
        return None
    # Wayland kdotool ids are KWin UUID strings "{...}"; X11 prints
    # decimals. Both are opaque here — only the verb's ANSWER must be a
    # number (get_desktop_for_window "{uuid}" -> 1 on kwin_wayland).
    ids = [
        ln.strip()
        for ln in out.splitlines()
        if ln.strip() and re.fullmatch(r"[0-9a-fA-Fx{}-]+", ln.strip())
    ]
    hits: list[dict] = []
    answered = False
    for wid in ids:
        name = g.sh_try(f"{g.env_pre} kdotool getwindowname {shlex.quote(wid)}")
        if name.startswith("ERR") or not title_rx.search(name or ""):
            continue
        val = g.sh_try(f"{g.env_pre} kdotool get_desktop_for_window {shlex.quote(wid)}")
        val = val.strip()
        if val.startswith("ERR"):
            return None  # the verb itself is absent on this build
        if val == "null":
            continue  # non-placement (dock/override) window: no desktop to report
        if not re.fullmatch(r"-?\d+", val or "x"):
            continue  # a window whose info is not ready answers empty
        answered = True
        hits.append(
            {
                "caption": name,
                "desktop": int(val),
                "ref": wid,
                "method": _METHOD_KDTOOL,
                "detail": f"window id {wid}",
            }
        )
    return hits if answered else None


def _via_wmctrl(g, title_rx: re.Pattern) -> list[dict] | None:
    out = g.sh_try(f"{g.env_pre} wmctrl -lp")
    if out.startswith("ERR"):
        return None
    hits: list[dict] = []
    for ln in out.splitlines():
        parts = ln.split(None, 4)
        if len(parts) < 5 or not title_rx.search(parts[4]):
            continue
        if not re.fullmatch(r"-?\d+", parts[0]):
            continue  # 0xFFFFFFFF = sticky: no single desktop to report
        hits.append(
            {
                "caption": parts[4],
                "desktop": int(parts[0]),
                "ref": parts[0],
                "method": _METHOD_WMCTRL,
                "detail": f"window {parts[0]} pid {parts[2]}",
            }
        )
    return hits or None


def window_desktops(g, title_regex: str) -> dict:
    """Windows whose caption matches title_regex, each with its desktop
    number and the METHOD that answered. Returns
    {"hits": [{caption, desktop, ref, method, detail}], "methods_tried":
    [...], "error": ""} — hits [] with an error only when every route
    failed. Numbering base (0- vs 1-based) is intentionally NOT assumed:
    the caller calibrates against probes.desktop() at read time.
    A regex with top-level alternation is searched once per alternative:
    kdotool search matches with QRegularExpression and anchors the whole
    pattern, so 'Move|Size' finds nothing while each alternative alone
    answers ."""

    parts = title_regex.split("|") if "|" in title_regex else [title_regex]
    alternatives = [re.compile(pat) for pat in parts] or [re.compile(title_regex)]
    tried: list[str] = []
    tool = qdbus_tool(g)
    if tool is None:
        tried.append("qdbus: no binary")
    else:
        tried.append(_METHOD_GETWINDOWINFO)
        try:
            hits = [
                hit
                for title_rx in alternatives
                for hit in (_via_getwindowinfo(g, tool, title_rx) or [])
            ]
        except Exception as e:  # never let discovery crash a scenario
            hits = None
            tried[-1] += f" ({e.__class__.__name__})"
        if hits:
            return {"hits": hits, "methods_tried": tried, "error": ""}
    tried.append(_METHOD_KDTOOL)
    try:
        hits = [
            hit
            for title_rx in alternatives
            for hit in (_via_kdotool(g, title_rx) or [])
        ]
    except Exception as e:
        hits = None
        tried[-1] += f" ({e.__class__.__name__})"
    if hits:
        return {"hits": hits, "methods_tried": tried, "error": ""}
    tried.append(_METHOD_WMCTRL)
    try:
        hits = [
            hit
            for title_rx in alternatives
            for hit in (_via_wmctrl(g, title_rx) or [])
        ]
    except Exception as e:
        hits = None
        tried[-1] += f" ({e.__class__.__name__})"
    if hits:
        return {"hits": hits, "methods_tried": tried, "error": ""}
    return {
        "hits": [],
        "methods_tried": tried,
        "error": "no KWin desktop read answered (introspection, kdotool, wmctrl all failed)",
    }
