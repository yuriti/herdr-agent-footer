"""Shared speech recognition server for footer dictation."""
import argparse
from array import array
import importlib
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
DATA = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config/herdr-app") / "data/agent-footer"
HOME = DATA / "asr"
SOCK = HOME / "sock"
RATE, FRAME, PAUSE, MAX_PHRASE, MIN_SPEECH = 16000, 480, 0.7, 22.0, 0.2
IDLE_EXIT = 12 * 3600
FILLERS = {"oh", "ooh", "yeah", "yea", "uh", "uhh", "um", "umm", "hmm", "hm", "mm", "mhm", "ah", "ahh", "eh", "huh", "ha"}
SENTENCE = re.compile(r"[^.!?…]+[.!?…]*")
DEFAULTS = {
    "gigaam": {"model": os.environ.get("AF_GIGAAM_MODEL", "v4_rnnt")},
    "whisper": {"model": "large-v3-turbo", "language": "auto"},
    "parakeet": {"model": "mlx-community/parakeet-tdt-0.6b-v2"},
    "openai": {"model": "gpt-4o-transcribe", "key_env": "OPENAI_API_KEY"},
    "deepgram": {"model": "nova-3", "key_env": "DEEPGRAM_API_KEY"},
}


def settings_for(engine):
    settings = dict(DEFAULTS[engine])
    try:
        content = json.loads((DATA / "asr.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        content = {}
    override = content.get(engine, {})
    if not isinstance(override, dict):
        raise ValueError(f"Settings for {engine} must be an object")
    settings.update(override)
    settings["data_dir"] = str(DATA)
    return settings


def clean(text):
    kept = []
    for part in SENTENCE.findall(text):
        words = [w for w in re.split(r"[\s,;:—-]+", part.lower().strip(" .!?…")) if w]
        if words and all(w in FILLERS for w in words):
            continue
        kept.append(part.strip())
    return " ".join(k for k in kept if k)


def write(path, text):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Job:
    def __init__(self, directory, engine, cloud=False):
        self.dir, self.engine, self.cloud = Path(directory), engine, cloud
        self.audio = array("f")
        self.start = self.index = self.levelled = 0
        self.history = []
        self.shown = ""

    def feed(self, samples):
        self.audio.extend(samples)

    def levels(self, a, b):
        return [math.sqrt(sum(x * x for x in self.audio[i:i + FRAME]) / FRAME + 1e-12)
                for i in range(a, b - FRAME + 1, FRAME)]

    def threshold(self):
        n = len(self.audio) // FRAME
        if n > self.levelled:
            self.history.extend(self.levels(self.levelled * FRAME, n * FRAME))
            self.levelled = n
        if not self.history:
            return 0.006
        ordered = sorted(self.history)
        p = (len(ordered) - 1) * 0.1
        lo = int(p)
        noise = ordered[lo] + (ordered[min(lo + 1, len(ordered) - 1)] - ordered[lo]) * (p - lo)
        return max(0.004, noise * 3.0)

    def finish_phrase(self, end):
        text = ""
        if end - self.start > RATE * 0.25:
            threshold = self.threshold()
            voiced = sum(level > threshold for level in self.levels(self.start, end)) * FRAME / RATE
            if voiced >= MIN_SPEECH:
                text = clean(self.engine.transcribe(self.audio[self.start:end]))
        if text:
            write(self.dir / f"chunk-{self.index}.txt", text)
            self.index += 1
        write(self.dir / "partial.txt", "")
        self.shown = ""
        self.start = end

    def step(self, final=False):
        end = len(self.audio)
        lv = self.levels(self.start, end)
        if not lv:
            if final:
                self.finish_phrase(end)
            return
        thr = self.threshold()
        speech = [level > thr for level in lv]
        if not any(speech) and end - self.start > RATE:
            self.start = max(self.start, end - int(0.5 * RATE))
            if final:
                write(self.dir / "partial.txt", "")
            return
        quiet_tail = 0
        for value in reversed(speech):
            if value:
                break
            quiet_tail += 1
        if final:
            self.finish_phrase(end)
        elif quiet_tail * FRAME / RATE >= PAUSE:
            self.finish_phrase(end - quiet_tail * FRAME + int(0.25 * RATE))
        elif (end - self.start) / RATE >= MAX_PHRASE:
            window = lv[-int(3 * RATE / FRAME):]
            cut = end - (len(window) - window.index(min(window))) * FRAME
            self.finish_phrase(cut)
        elif not self.cloud:
            text = clean(self.engine.transcribe(self.audio[self.start:end]))
            if text != self.shown:
                write(self.dir / "partial.txt", text)
                self.shown = text


def decode_pcm(data):
    samples = array("h")
    samples.frombytes(data[:len(data) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    return array("f", (x / 32768.0 for x in samples))


def run_job(request, engine, cloud=False):
    directory = Path(request["dir"])
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("server-done", "server-error"):
        (directory / name).unlink(missing_ok=True)
    write(directory / "partial.txt", "")
    job = Job(directory, engine, cloud)
    try:
        if request.get("file"):
            path = Path(request["file"])
            if path.suffix.lower() == ".wav":
                with wave.open(str(path), "rb") as wav:
                    if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
                        raise ValueError("Audio must be 16 kHz mono PCM16")
                    data = wav.readframes(wav.getnframes())
            else:
                data = path.read_bytes()
            samples = decode_pcm(data)
            for i in range(0, len(samples), RATE // 10):
                job.feed(samples[i:i + RATE // 10])
                if (i // (RATE // 10)) % 5 == 4:
                    job.step()
            job.step(final=True)
        else:
            pcm, offset, last = directory / "audio.pcm", 0, 0.0
            while True:
                done = (directory / "pcm-done").exists()
                if (directory / "cancel").exists():
                    return {"ok": True, "cancelled": True}
                try:
                    with pcm.open("rb") as handle:
                        handle.seek(offset)
                        data = handle.read()
                except FileNotFoundError:
                    data = b""
                data = data[:len(data) // 2 * 2]
                offset += len(data)
                if data:
                    samples = decode_pcm(data)
                    if done:
                        for i in range(0, len(samples), RATE // 2):
                            job.feed(samples[i:i + RATE // 2])
                            job.step()
                    else:
                        job.feed(samples)
                if done:
                    job.step(final=True)
                    break
                now = time.monotonic()
                if now - last >= 0.45:
                    last = now
                    job.step()
                time.sleep(0.05)
        (directory / "server-done").touch()
        return {"ok": True}
    except Exception as exc:
        message = " ".join(str(exc).splitlines()) or type(exc).__name__
        write(directory / "server-error", message)
        return {"ok": False, "error": message}


def ask(request, timeout=2):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(str(SOCK))
        conn.sendall(json.dumps(request).encode() + b"\n")
        return json.loads(conn.makefile("rb").readline())


def serve(engine_id):
    import fcntl
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "server.lock").open("a") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        settings = settings_for(engine_id)
        engine = importlib.import_module(f"asr.engines.{engine_id}")
        engine.load(settings)
        SOCK.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(SOCK))
        os.chmod(SOCK, 0o600)
        server.listen(4)
        server.settimeout(1)
        legacy = DATA / "gigaam/sock"
        if engine_id == "gigaam":
            legacy.parent.mkdir(parents=True, exist_ok=True)
            legacy.unlink(missing_ok=True)
            legacy.symlink_to(SOCK)
        stop = threading.Event()
        herdr_seen = False
        next_process_check = 0.0
        busy = set()
        last = [time.monotonic()]

        def handle(conn):
            busy.add(threading.current_thread())
            try:
                request = json.loads(conn.makefile("rb").readline() or b"{}")
                if request.get("quit"):
                    reply = {"ok": True}
                    stop.set()
                elif request.get("ping"):
                    reply = {"ok": True, "engine": engine_id, "model": settings["model"]}
                else:
                    reply = run_job(request, engine, engine_id in {"openai", "deepgram"})
                conn.sendall(json.dumps(reply).encode() + b"\n")
            except (OSError, ValueError, KeyError):
                pass
            finally:
                conn.close()
                busy.discard(threading.current_thread())
                last[0] = time.monotonic()
        try:
            while not stop.is_set():
                now = time.monotonic()
                if not busy and now - last[0] >= IDLE_EXIT:
                    break
                if now >= next_process_check:
                    next_process_check = now + 30
                    try:
                        running = subprocess.run(["/usr/bin/pgrep", "-x", "Herdr"], capture_output=True).returncode == 0
                        if herdr_seen and not running and not busy:
                            break
                        herdr_seen = herdr_seen or running
                    except OSError:
                        pass
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                last[0] = time.monotonic()
                threading.Thread(target=handle, args=(conn,), daemon=True).start()
        finally:
            server.close()
            SOCK.unlink(missing_ok=True)
            if legacy.is_symlink() and os.readlink(legacy) == str(SOCK):
                legacy.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=DEFAULTS, default="gigaam")
    parser.add_argument("--daemon", action="store_true")
    parser.add_argument("--quit", action="store_true")
    args = parser.parse_args()
    if args.quit:
        try:
            ask({"quit": 1})
        except (OSError, ValueError):
            pass
        return 0
    if args.daemon:
        try:
            response = ask({"ping": 1})
            if response.get("engine") == args.engine:
                return 0
            ask({"quit": 1})
        except (OSError, ValueError):
            pass
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                ask({"ping": 1}, 0.2)
            except (OSError, ValueError):
                break
            time.sleep(0.1)
        child = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "--engine", args.engine],
                                 start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True)
        while time.monotonic() < deadline:
            try:
                if ask({"ping": 1}, 1).get("engine") == args.engine:
                    return 0
            except (OSError, ValueError):
                pass
            if child.poll() is not None:
                return 1
            time.sleep(0.2)
        child.terminate()
        return 1
    serve(args.engine)
    return 0


if __name__ == "__main__":
    sys.exit(main())
