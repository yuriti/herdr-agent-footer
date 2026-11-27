"""OpenAI transcription using multipart WAV uploads."""
import uuid
from . import cloud

settings = {}


def load(config):
    global settings
    settings = config


def transcribe(samples):
    token = cloud.key(settings)
    boundary = "asr-" + uuid.uuid4().hex
    parts = []
    for name, value in (("model", settings["model"]), ("language", settings.get("language"))):
        if value and value != "auto":
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + cloud.wav_bytes(samples) + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    result = cloud.request("https://api.openai.com/v1/audio/transcriptions", b"".join(parts),
                           {"Authorization": "Bearer " + token, "Content-Type": "multipart/form-data; boundary=" + boundary})
    return result["text"].strip()
