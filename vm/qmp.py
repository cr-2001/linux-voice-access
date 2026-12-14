#!/usr/bin/env python3
"""Minimal QMP client for the VS-51 test VM (stdlib only).

Usage: qmp.py <socket> <subcommand> [args]
  status | powerdown | reset
  save <name> | load <name>        snapshot-save / snapshot-load (waits for the job)
  shot <file.ppm> [device] [head]  framebuffer dump (QMP screendump; HMP's
                                   parser takes only the bare filename, the
                                   per-head form needs the QMP args)
  hmp '<monitor command>'          human-monitor passthrough (info snapshots, delvm...)

Snapshot commands go through the HMP passthrough: the QMP snapshot-save/snapshot-load
forms need explicit vmstate+device node lists per QEMU version, while `savevm`/`loadvm`
address the one qcow2 the guest has, which is exactly our shape.
"""

import json
import os
import socket
import sys
import time


class Qmp:
    def __init__(self, path: str) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(600)  # snapshot jobs on a slow disk are minutes
        self.sock.connect(path)
        self.f = self.sock.makefile("rw", encoding="utf-8")
        self._read()  # greeting
        self.cmd("qmp_capabilities")

    def _read(self) -> dict:
        line = self.f.readline()
        if not line:
            raise SystemExit("qmp: connection closed — is the guest running?")
        return json.loads(line)

    def cmd(self, name: str, **args) -> dict:
        self.f.write(json.dumps({"execute": name, "arguments": args} if args
                                else {"execute": name}) + "\n")
        self.f.flush()
        while True:
            msg = self._read()
            if "error" in msg:
                raise SystemExit(f"qmp: {name}: {msg['error'].get('class')}: "
                                 f"{msg['error'].get('desc')}")
            if "return" in msg:
                return msg["return"]
            # else: async event — keep reading

    def hmp(self, line: str) -> str:
        # human-monitor-command answers with the HMP output as a JSON STRING
        # (cmd() already extracted it); errors arrive in that text too, with
        # a clean QMP "return" — so text starting with Error is a real
        # failure and must not look like success.
        out = self.cmd("human-monitor-command", **{"command-line": line})
        out = out if isinstance(out, str) else out.get("", "")
        if out.lstrip().startswith("Error"):
            raise SystemExit(f"qmp hmp: {line}: {out.strip()}")
        return out

    def wait_jobs(self) -> None:
        while True:
            jobs = self.cmd("query-jobs")
            if not jobs:
                return
            time.sleep(2)


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    path, sub, rest = os.path.expanduser(sys.argv[1]), sys.argv[2], sys.argv[3:]
    q = Qmp(path)
    if sub == "status":
        print(json.dumps(q.cmd("query-status")))
    elif sub == "powerdown":
        q.cmd("system_powerdown")
    elif sub == "reset":
        q.cmd("system_reset")
    elif sub == "save":
        out = q.hmp(f"savevm {rest[0]}")
        q.wait_jobs()
        print(out.strip() or f"saved: {rest[0]}")
    elif sub == "load":
        out = q.hmp(f"loadvm {rest[0]}")
        q.wait_jobs()
        print(out.strip() or f"loaded: {rest[0]}")
    elif sub == "shot":
        # screendump over QMP, where the per-head form actually parses (HMP
        # takes only a bare filename). device/head are optional: with
        # neither this dumps the primary console, exactly like the HMP form.
        args = {"filename": rest[0]}
        if len(rest) >= 2:
            args["device"] = rest[1]
        if len(rest) >= 3:
            args["head"] = int(rest[2])
        q.cmd("screendump", **args)
        print(f"dumped: {rest[0]}"
              + (f" device={rest[1]}" if len(rest) >= 2 else ""))
    elif sub == "hmp":
        print(q.hmp(rest[0]).strip())
    else:
        raise SystemExit(f"unknown subcommand: {sub}")


if __name__ == "__main__":
    main()
