import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from array import array

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import asr_server as server
import asr_engines as engines


class FakeEngine:
    def __init__(self):
        self.calls = 0

    def transcribe(self, samples):
        self.calls += 1
        return "Hello world."


class Tests(unittest.TestCase):
    def test_file_job_splits_and_completes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pcm = array("h", [0] * 8000 + [12000] * 8000 + [0] * 16000 + [12000] * 8000 + [0] * 8000)
            if sys.byteorder != "little":
                pcm.byteswap()
            file = root / "input.pcm"
            file.write_bytes(pcm.tobytes())
            fake = FakeEngine()
            self.assertEqual(server.run_job({"dir": temp, "file": str(file)}, fake, cloud=True), {"ok": True})
            self.assertEqual([p.read_text() for p in sorted(root.glob("chunk-*.txt"))], ["Hello world."] * 2)
            self.assertEqual(fake.calls, 2)
            self.assertTrue((root / "server-done").exists())
            self.assertEqual((root / "partial.txt").read_text(), "")

    def test_completed_pcm_buffer_is_split(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "audio.pcm").write_bytes(array("h", [0] * 8000 + [12000] * 8000 + [0] * 16000 + [12000] * 8000 + [0] * 8000).tobytes())
            (root / "pcm-done").touch()
            self.assertTrue(server.run_job({"dir": temp}, FakeEngine(), cloud=True)["ok"])
            self.assertEqual(len(list(root.glob("chunk-*.txt"))), 2)

    def test_error_file(self):
        from asr.engines import openai
        openai.load({"key_env": "MISSING_ASR_TEST_KEY", "model": "x"})
        with tempfile.TemporaryDirectory() as temp:
            pcm = Path(temp) / "a.pcm"
            pcm.write_bytes(array("h", [0] * 8000 + [9000] * 8000 + [0] * 8000).tobytes())
            with mock.patch.dict(os.environ, {}, clear=True):
                reply = server.run_job({"dir": temp, "file": str(pcm)}, openai, cloud=True)
            self.assertFalse(reply["ok"])
            self.assertIn("MISSING_ASR_TEST_KEY", (Path(temp) / "server-error").read_text())
            self.assertFalse((Path(temp) / "server-done").exists())

    def test_settings_merge(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(server, "DATA", Path(temp)):
            (Path(temp) / "asr.json").write_text('{"whisper":{"language":"ru"}}')
            self.assertEqual(server.settings_for("whisper")["model"], "large-v3-turbo")
            self.assertEqual(server.settings_for("whisper")["language"], "ru")

    def test_list(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(engines, "DATA", Path(temp)):
            rows = engines.listing()
            self.assertEqual({r["id"] for r in rows}, set(engines.ENGINES))
            self.assertEqual(set(rows[0]), {"id", "name", "kind", "installed", "supported", "reason", "models", "default_model", "languages", "needs_key_env", "size_hint"})
            legacy = Path(temp) / "gigaam/venv/bin/python"
            legacy.parent.mkdir(parents=True)
            legacy.touch()
            self.assertTrue(engines.listing()[0]["installed"])

    def test_install_commands(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(engines, "DATA", Path(temp)), \
             mock.patch.object(engines, "python_for_venv", return_value="/python3.12"), \
             mock.patch.object(engines, "apple_silicon", return_value=False), \
             mock.patch.object(engines.subprocess, "run") as run:
            engines.install("whisper", "custom")
            calls = [call.args[0] for call in run.call_args_list]
            self.assertEqual(calls[0][:3], ["/python3.12", "-m", "venv"])
            self.assertEqual(calls[1][1:], ["-m", "pip", "install", "faster-whisper"])
            self.assertEqual(calls[2][-3:], ["whisper", "custom", temp])

    def test_fake_engine_through_socket(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "data/agent-footer"
            home = data / "asr"
            sock = home / "sock"
            pcm = root / "input.pcm"
            pcm.write_bytes(array("h", [0] * 8000 + [12000] * 8000 + [0] * 16000 + [12000] * 8000 + [0] * 8000).tobytes())
            fake = FakeEngine()
            fake.load = lambda settings: None
            with mock.patch.object(server, "DATA", data), mock.patch.object(server, "HOME", home), \
                 mock.patch.object(server, "SOCK", sock), mock.patch.object(server.importlib, "import_module", return_value=fake):
                worker = threading.Thread(target=server.serve, args=("openai",))
                worker.start()
                try:
                    for _ in range(100):
                        if sock.exists():
                            break
                        time.sleep(.01)
                    reply = server.ask({"dir": str(root), "file": str(pcm)}, timeout=10)
                    self.assertTrue(reply["ok"])
                    self.assertEqual(len(list(root.glob("chunk-*.txt"))), 2)
                    self.assertTrue((root / "server-done").exists())
                finally:
                    server.ask({"quit": 1})
                    worker.join(timeout=5)
                    self.assertFalse(worker.is_alive())

    def test_socket_ping_quit(self):
        with tempfile.TemporaryDirectory() as temp:
            env = {**os.environ, "HERDR_APP_HOME": temp}
            proc = subprocess.Popen([sys.executable, str(ROOT / "asr_server.py"), "--engine", "openai"], env=env)
            sock = Path(temp) / "data/agent-footer/asr/sock"
            try:
                for _ in range(100):
                    if sock.exists():
                        break
                    time.sleep(.05)
                def ask(message):
                    with socket.socket(socket.AF_UNIX) as conn:
                        conn.connect(str(sock))
                        conn.sendall(json.dumps(message).encode() + b"\n")
                        return json.loads(conn.makefile("rb").readline())
                self.assertEqual(ask({"ping": 1}), {"ok": True, "engine": "openai", "model": "gpt-4o-transcribe"})
                self.assertTrue(ask({"quit": 1})["ok"])
                self.assertEqual(proc.wait(timeout=5), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main()
