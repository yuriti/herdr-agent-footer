"""Standard-library WAV encoding and HTTP transport."""
from array import array
import io
import os
import sys
import wave
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def wav_bytes(samples):
    pcm = array("h", (max(-32768, min(32767, int(x * 32768))) for x in samples))
    if sys.byteorder != "little":
        pcm.byteswap()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    return output.getvalue()


def key(settings):
    name = settings["key_env"]
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"Missing API key in environment variable {name}")
    return value


def request(url, body, headers):
    import json
    try:
        with urlopen(Request(url, data=body, headers=headers), timeout=60) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Speech API returned HTTP {exc.code}") from exc
    except URLError as exc:
        raise RuntimeError(f"Speech API request failed: {exc.reason}") from exc
