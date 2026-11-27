"""Types keys into Herdr terminals the way the window does: through a terminal
attachment (`hc connect`, terminal.attach), so there is no "draft" pause and
order is kept. `hc keys` waits ~3 s after the person's last key, which made a
space typed by the footer land late and out of order.

Runs as one background process per user. The footer writes lines
"<terminal> <space|backspace> <count>" into the FIFO `in`; it exits after
20 idle minutes, and the footer starts it again when needed.
"""
import fcntl
import json
import os
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HC = str(Path.home() / ".local/bin/hc")
DIR = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config/herdr-app") / "data/agent-footer/keyd"
FRAME = struct.Struct("<IBI")
DATA, CLOSE = 0, 2
KEYS = {"space": b" ", "backspace": b"\x7f", "escape": b"\x1b", "enter": b"\r", "warm": b""}
IDLE_EXIT, ATTACH_IDLE = 20 * 60, 120


def frame(channel, kind, payload=b""):
    return FRAME.pack(channel, kind, len(payload)) + payload


def request(rid, method, **params):
    return json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()


def terminal_info(address):
    return json.loads(subprocess.run([HC, "get", address, "--json"], capture_output=True, text=True, timeout=3).stdout)


class Attachment:
    def __init__(self, address, info=None):
        info = info or terminal_info(address)
        self.size = (info.get("cols"), info.get("rows"))
        if info.get("state") != "live":
            raise RuntimeError("terminal not live")
        client, relay = socket.socketpair()
        self.client = client
        self.bridge = subprocess.Popen([HC, "connect"], stdin=relay, stdout=relay, stderr=subprocess.DEVNULL)
        relay.close()
        self.reader = client.makefile("rb")
        client.sendall(request(0, "hello", framed=True) + b"\n")
        if not json.loads(self.reader.readline()).get("result", {}).get("framed"):
            raise RuntimeError("no framed channel")
        client.sendall(frame(0, DATA, request(1, "terminal.attach", terminal=address, resumed=True,
                                              cols=info["cols"], rows=info["rows"])))
        self.channel = None
        self.alive = True
        got = threading.Event()

        def drain():
            try:
                while header := self.reader.read(FRAME.size):
                    if len(header) != FRAME.size:
                        break
                    channel, kind, length = FRAME.unpack(header)
                    data = self.reader.read(length)
                    if channel == 0 and kind == DATA and self.channel is None:
                        reply = json.loads(data)
                        if reply.get("id") == 1:
                            self.channel = (reply.get("result") or {}).get("channel")
                            got.set()
            except (OSError, ValueError):
                pass
            self.alive = False
            got.set()

        threading.Thread(target=drain, daemon=True).start()
        got.wait(2)
        if not isinstance(self.channel, int) or self.channel <= 0:
            self.close()
            raise RuntimeError("attach failed")
        self.used = time.monotonic()

    def write(self, payload):
        self.client.sendall(frame(self.channel, DATA, payload))
        self.used = time.monotonic()

    def close(self):
        try:
            self.client.sendall(frame(self.channel or 0, CLOSE))
        except OSError:
            pass
        self.bridge.terminate()
        try:
            self.client.close()
        except OSError:
            pass


def serve():
    DIR.mkdir(parents=True, exist_ok=True)
    lock = open(DIR / "lock", "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    fifo = DIR / "in"
    if fifo.exists() and not fifo.is_fifo():
        fifo.unlink()
    if not fifo.exists():
        os.mkfifo(fifo, 0o600)
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)   # RDWR: never sees EOF between writers
    (DIR / "pid").write_text(str(os.getpid()))
    attachments, buffer, last = {}, b"", time.monotonic()
    try:
        while time.monotonic() - last < IDLE_EXIT:
            ready, _, _ = select.select([fd], [], [], 5)
            now = time.monotonic()
            for address, a in list(attachments.items()):
                if not a.alive or now - a.used > ATTACH_IDLE:
                    a.close()
                    attachments.pop(address)
            if not ready:
                continue
            try:
                buffer += os.read(fd, 4096)
            except BlockingIOError:
                continue
            last = now
            *lines, buffer = buffer.split(b"\n")
            for line in lines:
                parts = line.decode(errors="ignore").split()
                if len(parts) != 3 or parts[1] not in KEYS or not parts[2].isdigit():
                    continue
                address, key, count = parts[0], parts[1], min(int(parts[2]), 50)
                for attempt in (0, 1):
                    try:
                        # Typing makes this attachment the active viewer, and the core then
                        # sizes the terminal to the size it attached with. Herdr's own view may
                        # have been resized since (window, split, sidebar), so a stale size would
                        # narrow the program until the window typed again. Reattach on a change.
                        info = terminal_info(address)
                        a = attachments.get(address)
                        if a is not None and (not a.alive or a.size != (info.get("cols"), info.get("rows"))):
                            a.close()
                            attachments.pop(address, None)
                            a = None
                        if a is None:
                            a = attachments[address] = Attachment(address, info)
                        if KEYS[key]:
                            a.write(KEYS[key] * count)
                        break
                    except Exception:
                        attachments.pop(address, None)
                        if attempt and KEYS[key]:
                            subprocess.run([HC, "keys", address, *[key] * count], capture_output=True, timeout=10)
    finally:
        for a in attachments.values():
            a.close()
        try:
            fifo.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        if os.fork():
            sys.exit(0)
        os.setsid()
        if os.fork():
            os._exit(0)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
    serve()
