"""Deepgram transcription using WAV uploads."""
from urllib.parse import urlencode
from . import cloud

settings = {}


def load(config):
    global settings
    settings = config


def transcribe(samples):
    token = cloud.key(settings)
    params = {"model": settings["model"], "smart_format": "true"}
    if settings.get("language") and settings["language"] != "auto":
        params["language"] = settings["language"]
    result = cloud.request("https://api.deepgram.com/v1/listen?" + urlencode(params), cloud.wav_bytes(samples),
                           {"Authorization": "Token " + token, "Content-Type": "audio/wav"})
    return result["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
