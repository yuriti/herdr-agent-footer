"""Our own dictation for Claude Code and Codex: stream finished phrases into the agent's prompt."""

import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time


HC = Path.home() / ".local/bin/hc"
PREFIX = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{5}"
TITLE_ID = re.compile(r"(?:^| )(" + PREFIX + r")(?:[0-9a-f]{7}|\.\.\.)$")
TICKET = re.compile(r"[a-z0-9-]{12,80}")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
VOICE_ROW = re.compile(r"^voice(?:\s.*)?\s/voice stop$")
FRAME = struct.Struct("<IBI")
DATA, CLOSE = 0, 2
LEASE_SECONDS = 4
HELPER_PATH = Path(
    "dictation-helper/Agent Footer Dictation.app/Contents/MacOS/agent-footer-dictation"
)


def hc(*args):
    result = subprocess.run([HC, *args, "--json"], capture_output=True, text=True, timeout=3)
    if result.returncode:
        raise RuntimeError("Herdr did not confirm the terminal operation")
    return json.loads(result.stdout)


def is_claude(terminal):
    foreground = terminal.get("foreground") or {}
    argv0 = Path((foreground.get("argv") or [""])[0]).name
    return (terminal.get("status") or {}).get("app") == "claude-code" or argv0 == "claude"


def identity(terminal, prefix):
    """Who we type into: Codex by the session id in its title, Claude Code by its
    process (prefix "claude"). Any change of process or session stops the dictation."""
    foreground = terminal.get("foreground") or {}
    if terminal.get("state") != "live":
        return None
    if prefix == "claude":
        return (terminal.get("created_ms"), foreground.get("pid")) if is_claude(terminal) else None
    match = TITLE_ID.search(terminal.get("title") or "")
    if foreground.get("name") == "codex" and match and match[1] == prefix:
        return terminal.get("created_ms"), foreground.get("pid")
    return None


def observe(address, prefix, expected=None):
    before = hc("get", address)
    owner = identity(before, prefix)
    if owner is None or (expected is not None and expected != owner):
        return None, "unknown"
    screen = hc("read", address)
    after = hc("get", address)
    if identity(after, prefix) != owner:
        return None, "unknown"
    claude = prefix == "claude"
    if not claude and (before["title"].startswith("● ") or after["title"].startswith("● ")):
        return owner, "voice"
    if screen.get("how") != "screen" or not screen.get("complete"):
        return owner, "unknown"
    rows = [line.rstrip() for line in screen["text"].splitlines() if line.strip()][-12:]
    if claude:
        # Claude Code's own voice: "REC" (tap mode), "listening…", "Transcribing…".
        text = "\n".join(rows)
        if re.search(r"\bREC\b", text) or "listening…" in text or "keep holding…" in text or "Transcribing…" in text:
            return owner, "voice"
    elif any(line.strip() == "voice" or VOICE_ROW.fullmatch(line.strip()) for line in rows):
        return owner, "voice"
    if (after.get("status") or {}).get("state") == "blocked":
        return owner, "unknown"
    if claude:
        # The prompt box: a "❯" row right under a "───" rule (menus mark options with ❯ too).
        tail = rows[-10:]
        for i, line in enumerate(tail):
            if line.lstrip().startswith("❯") and i > 0 and tail[i - 1].strip().startswith("───"):
                return owner, "composer"
        return owner, "unknown"
    if any(line.lstrip().startswith("›") for line in rows[-8:]):
        return owner, "composer"
    return owner, "unknown"


def frame(channel, kind, payload=b""):
    return FRAME.pack(channel, kind, len(payload)) + payload


def request(request_id, method, **params):
    return json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    ).encode()


def response(reader, request_id):
    while header := reader.read(FRAME.size):
        if len(header) != FRAME.size:
            break
        channel, kind, length = FRAME.unpack(header)
        if length > 16 * 1024 * 1024:
            break
        data = reader.read(length)
        if len(data) != length:
            break
        if channel == 0 and kind == DATA:
            reply = json.loads(data)
            if reply.get("id") == request_id and "result" in reply:
                return reply["result"]
            if reply.get("id") == request_id:
                break
    raise RuntimeError("Herdr did not confirm terminal input")


class Typist:
    """One input channel into one Codex terminal for a whole dictation.

    It keeps what it typed (`shown`) and moves the composer to a new text by
    erasing only the diverging tail of its own text with Backspace and pasting
    the rest. Nothing else in the draft is touched, and no submit key is sent."""

    def __init__(self, address, prefix, owner):
        terminal = hc("get", address)
        if identity(terminal, prefix) != owner:
            raise RuntimeError("The Codex session changed. Dictation not started")
        self.address, self.prefix, self.owner = address, prefix, owner
        self.shown = ""
        self.replies = {}
        self.ready = threading.Condition()
        self.closed = False
        client, relay = socket.socketpair()
        self.client = client
        self.bridge = subprocess.Popen([HC, "connect"], stdin=relay, stdout=relay, stderr=subprocess.DEVNULL)
        relay.close()
        self.reader = client.makefile("rb")
        client.sendall(request(0, "hello", framed=True) + b"\n")
        if not json.loads(self.reader.readline()).get("result", {}).get("framed"):
            self.close()
            raise RuntimeError("Herdr did not open an input channel")
        threading.Thread(target=self._drain, daemon=True).start()
        self.client.sendall(frame(0, DATA, request(
            1, "terminal.attach", terminal=address, resumed=True, cols=terminal["cols"], rows=terminal["rows"])))
        attachment = self._wait(1)
        self.channel = attachment["channel"]
        if not isinstance(self.channel, int) or self.channel <= 0:
            self.close()
            raise RuntimeError("Herdr returned an invalid input channel")
        self.next_id = 2

    def _drain(self):
        # The attachment streams the terminal's output too: keep reading so herdr-core never blocks.
        try:
            while header := self.reader.read(FRAME.size):
                if len(header) != FRAME.size:
                    break
                channel, kind, length = FRAME.unpack(header)
                data = self.reader.read(length)
                if channel == 0 and kind == DATA:
                    reply = json.loads(data)
                    with self.ready:
                        self.replies[reply.get("id")] = reply
                        self.ready.notify_all()
        except (OSError, ValueError):
            pass
        with self.ready:
            self.closed = True
            self.ready.notify_all()

    def _wait(self, request_id, timeout=4):
        deadline = time.monotonic() + timeout
        with self.ready:
            while request_id not in self.replies:
                left = deadline - time.monotonic()
                if self.closed or left <= 0:
                    raise RuntimeError("Herdr did not confirm terminal input")
                self.ready.wait(left)
            reply = self.replies.pop(request_id)
        if "result" not in reply:
            raise RuntimeError("Herdr did not confirm terminal input")
        return reply["result"]

    def show(self, text):
        """Make our part of the composer read `text`."""
        if text == self.shown:
            return
        keep = 0
        for a, b in zip(self.shown, text):
            if a != b:
                break
            keep += 1
        payload = b"\x7f" * (len(self.shown) - keep)
        if text[keep:]:
            payload += b"\x1b[200~" + text[keep:].encode("utf-8") + b"\x1b[201~"
        request_id, self.next_id = self.next_id, self.next_id + 1
        self.client.sendall(frame(self.channel, DATA, payload)
                            + frame(0, DATA, request(request_id, "terminal.get", terminal=self.address)))
        self._wait(request_id)
        self.shown = text

    def close(self):
        try:
            self.client.sendall(frame(getattr(self, "channel", 0) or 0, CLOSE))
        except OSError:
            pass
        self.bridge.terminate()
        try:
            self.client.close()
        except OSError:
            pass


APP_DATA = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config/herdr-app") / "data/agent-footer"
ASR = APP_DATA / "asr"
SERVER = Path(__file__).resolve().parent / "asr_server.py"
SERVER_ENGINES = {"gigaam", "whisper", "parakeet", "openai", "deepgram"}


def engine_choice():
    """The engine id from <data>/engine: a server engine, or "apple" (anything else)."""
    try:
        choice = (APP_DATA / "engine").read_text().strip()
    except OSError:
        return "apple"
    return choice if choice in SERVER_ENGINES else "apple"


def engine_python(engine):
    """The engine's venv python (docs/asr-contract.md); GigaAM's legacy venv still counts."""
    for venv in (ASR / engine / "venv", *([APP_DATA / "gigaam/venv"] if engine == "gigaam" else [])):
        python = venv / "bin/python"
        if python.exists():
            return python
    return None


def server_ask(request, timeout):
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    try:
        conn.connect(str(ASR / "sock"))
        conn.sendall(json.dumps(request).encode() + b"\n")
        return json.loads(conn.makefile("rb").readline() or b"null")
    finally:
        conn.close()


def server_ready(engine, wait=60.0):
    """Ping the recognition server for this engine; start it (it replaces a server of another engine)."""
    python = engine_python(engine)
    if python is None:
        return False
    deadline = time.monotonic() + wait
    started = False
    while time.monotonic() < deadline:
        try:
            reply = server_ask({"ping": 1}, 1.0) or {}
            if reply.get("ok") and reply.get("engine") == engine:
                return True
        except (OSError, ValueError):
            pass
        if not started:
            subprocess.run([str(python), "-I", str(SERVER), "--engine", engine, "--daemon"], timeout=70,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            started = True
        time.sleep(0.3)
    return False


class ServerJob(threading.Thread):
    def __init__(self, directory, source):
        super().__init__(daemon=True)
        self.request = {"dir": str(directory), **({"file": source} if source else {})}
        self.reply = None
        self.start()

    def run(self):
        try:
            self.reply = server_ask(self.request, 700)
        except (OSError, ValueError) as e:
            self.reply = {"ok": False, "error": str(e)}


def capture(address, prefix, owner, helper, directory):
    heartbeat = directory / "heartbeat"
    heartbeat.touch()

    def abandoned():
        return (directory / "cancel").exists() or abs(time.time() - heartbeat.stat().st_mtime) > LEASE_SECONDS

    final = []          # finalized phrases, in order
    index = 0

    def collect():
        nonlocal index
        chunk = directory / f"chunk-{index}.txt"
        while chunk.is_file():
            text = CONTROL_CHARS.sub(" ", chunk.read_text(encoding="utf-8")).strip()
            if text:
                final.append(text)
            chunk.unlink()
            index += 1
            chunk = directory / f"chunk-{index}.txt"

    def join(parts):
        text = ""
        for part in parts:
            if text and part[0] not in ".,!?;:…)]}":
                text += " "
            text += part
        return text

    def desired(include_partial=True):
        parts = list(final)
        if include_partial:
            try:
                live = CONTROL_CHARS.sub(" ", (directory / "partial.txt").read_text(encoding="utf-8")).strip()
            except FileNotFoundError:
                live = ""
            if live:
                parts.append(live)
        return join(parts)

    cancelled = {"state": "cancelled"}
    typist = Typist(address, prefix, owner)
    try:
        deadline = time.monotonic() + 570   # the helper stops itself at 540 s
        owner_check = time.monotonic() + 0.8
        # Tests feed a recorded file instead of the microphone (AF_DICTATION_TEST_AUDIO).
        source = os.environ.get("AF_DICTATION_TEST_AUDIO")
        argv = [helper, "stream-file", source, directory] if source else [helper, "record", directory]
        env = dict(os.environ)
        job = None
        engine = engine_choice()
        if engine != "apple":
            if server_ready(engine):
                env["AF_DICTATION_ENGINE"] = engine
                job = ServerJob(directory, source)
                if source:   # tests: the server reads the file and marks pcm-done
                    argv = ["/bin/sh", "-c", 'while [ ! -e "$0/pcm-done" ] && [ ! -e "$0/stop" ]; do sleep 0.1; done',
                            str(directory)]
            else:
                env["AF_DICTATION_ENGINE"] = "dictation"   # engine unavailable: Apple instead
        else:
            env["AF_DICTATION_ENGINE"] = "dictation"
        with subprocess.Popen(
            argv, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        ) as worker:
            try:
                while True:
                    if abandoned():
                        # Left the tab / window, or the footer went away: keep what was said.
                        collect()
                        typist.show(desired())
                        return cancelled
                    collect()
                    typist.show(desired())
                    now = time.monotonic()
                    if now >= deadline:
                        (directory / "stop").touch()   # finish normally, keep the text
                    if now >= owner_check:
                        owner_check = now + 0.8
                        try:
                            current_owner, current = observe(address, prefix, owner)
                        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
                            # A slow hc answer is not a reason to drop the dictation: check again later.
                            current_owner, current = owner, "composer"
                        if current_owner != owner or current == "voice":
                            return cancelled
                    try:
                        _, errors = worker.communicate(timeout=0.12)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if worker.poll() is None:
                    worker.kill()
        if job is not None:   # the server finishes the last phrase after the audio ends
            deadline = time.monotonic() + 20
            while job.is_alive() and time.monotonic() < deadline and not abandoned():
                collect()
                typist.show(desired())
                time.sleep(0.1)
        if abandoned():
            collect()
            typist.show(desired())
            return cancelled
        if job is not None and job.reply and not job.reply.get("ok", True):
            collect()
            typist.show(desired(include_partial=False))
            return {"state": "error", "error": job.reply.get("error") or "Speech recognition failed"}
        if worker.returncode:
            lines = errors.strip().splitlines()
            collect()
            typist.show(desired(include_partial=False))
            return {"state": "error", "error": lines[-1] if lines else "Recording or speech recognition failed"}
        collect()
        typist.show(desired(include_partial=False))   # what stays: finalized text only
        return {"state": "inserted" if typist.shown else "empty"}
    finally:
        typist.close()


def dictate(address, prefix, base, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        (directory / "owner").touch(exist_ok=False)
    except FileExistsError:
        return {"state": "error", "error": "This dictation request is already running"}
    try:
        with (base / "dictation.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"state": "error", "error": "Dictation is already running in another pane"}
            if (directory / "stop").exists() or (directory / "cancel").exists():
                return {"state": "cancelled"}
            owner, state = observe(address, prefix)
            if owner is None or state != "composer":
                agent = "Claude Code" if prefix == "claude" else "Codex"
                return {"state": "error", "error": f"Open the {agent} input and stop its own voice input if it is running"}
            helper = base / HELPER_PATH
            if not helper.is_file():
                return {"state": "error", "error": "The local dictation helper is not installed"}
            return capture(address, prefix, owner, helper, directory)
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def dictation(command, address, prefix, app_home, ticket):
    base = Path(app_home) / "data" / "agent-footer"
    directory = base / "dictation-sessions" / f"{address}-{prefix}-{ticket}"
    if command == "dictation-record":
        return dictate(address, prefix, base, directory)
    if command in {"dictation-stop", "dictation-cancel"}:
        signal = command.removeprefix("dictation-")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        (directory / signal).touch()
        return {"state": "finishing" if signal == "stop" else "cancelled"}
    try:
        (directory / "heartbeat").touch()
    except FileNotFoundError:
        return {"state": "starting"}
    for marker, state in (("cancel", "cancelled"), ("stop", "finishing"), ("ready", "recording")):
        if (directory / marker).exists():
            return {"state": state}
    return {"state": "starting"}


def main():
    command, *args = sys.argv[1:]
    if (
        command in {"dictation-record", "dictation-stop", "dictation-cancel", "dictation-status"}
        and len(args) == 4
        and re.fullmatch(r"t[0-9a-z]+", args[0])
        and (args[1] == "claude" or re.fullmatch(PREFIX, args[1]))
        and TICKET.fullmatch(args[3])
    ):
        print(json.dumps(dictation(command, *args), ensure_ascii=False))
        return
    raise ValueError("Invalid agent-footer command")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
