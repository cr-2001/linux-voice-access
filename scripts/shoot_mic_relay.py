#!/usr/bin/env python3
"""Host-microphone relay for demo recordings (VS-118), out-of-band tooling.

Why a relay: QEMU here cannot open a host audio backend — the container has
no PipeWire socket and no /dev/snd, only the shared network namespace. The
mic therefore travels over TCP: the host desktop runs pw-record piped into
`nc -l 44101`, this relay joins that loopback socket and serves the bytes to
the guest over SLIRP (guest connects to 10.0.2.2:44100), and
scripts/shoot_guest_mic.sh turns the stream into a PipeWire source inside
the guest. Nothing in vm.sh, the golden image, or the e2e lane changes.

Run on the container (QEMU) side while the guest is up:

    python3 scripts/shoot_mic_relay.py            # serve the host mic
    python3 scripts/shoot_mic_relay.py --tone     # 440 Hz self-test, no mic

On the desktop (owner, one command, records until Ctrl-C; pw-record to
"-" emits a header-free s16le 16 kHz mono stream):

    while true; do pw-record --rate=16000 --channels=1 - | nc -l 44101; done

Ctrl-C stops it. One guest connection is served at a time; a reconnecting
guest (reboot, revert) is accepted again automatically.
"""

import argparse
import array
import contextlib
import math
import socket
import threading

LISTEN_PORT = 44100  # SLIRP lands guest 10.0.2.2:44100 connections here
UPSTREAM_PORT = 44101  # host pw-record | nc -l 44101 binds this
RATE = 16000
CHUNK = 1024
TONE_HZ = 440


def pump(src: socket.socket, dst: socket.socket) -> None:
    try:
        while data := src.recv(CHUNK):
            dst.sendall(data)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            dst.shutdown(socket.SHUT_WR)


def tone_stream(conn: socket.socket) -> None:
    """440 Hz s16le mono self-test instead of the upstream mic."""
    frames = array.array("h", (
        int(12000 * math.sin(2 * math.pi * TONE_HZ * sample / RATE))
        for sample in range(RATE)
    ))
    blob = frames.tobytes()
    try:
        while True:
            conn.sendall(blob[: CHUNK * 2])
    except OSError:
        pass


def accept_loop(listen: socket.socket, upstream_port: int, tone: bool) -> None:
    mode = "tone self-test" if tone else f"upstream 127.0.0.1:{upstream_port}"
    print(f"mic relay on 127.0.0.1:{listen.getsockname()[1]} -> {mode}", flush=True)
    while True:
        guest, addr = listen.accept()
        with guest:
            print(f"guest connected: {addr}", flush=True)
            if tone:
                tone_stream(guest)
                continue
            try:
                host = socket.create_connection(("127.0.0.1", upstream_port))
            except OSError as err:
                print(f"upstream refused — start pw-record|nc on the desktop first ({err})",
                      flush=True)
                continue
            with host:
                print("upstream joined; streaming mic to guest", flush=True)
                to_guest = threading.Thread(target=pump, args=(host, guest), daemon=True)
                to_host = threading.Thread(target=pump, args=(guest, host), daemon=True)
                to_guest.start()
                to_host.start()
                to_guest.join()
                to_host.join()
                print("connection closed", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Serve the host microphone to the guest over TCP (VS-118 shoot tooling)")
    parser.add_argument("--tone", action="store_true",
                        help="serve a 440 Hz tone instead of the upstream mic")
    parser.add_argument("--listen-port", type=int, default=LISTEN_PORT)
    parser.add_argument("--upstream-port", type=int, default=UPSTREAM_PORT)
    args = parser.parse_args()

    listen = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen.bind(("127.0.0.1", args.listen_port))
    listen.listen(1)
    try:
        accept_loop(listen, args.upstream_port, args.tone)
    except KeyboardInterrupt:
        pass
    finally:
        listen.close()


if __name__ == "__main__":
    main()
