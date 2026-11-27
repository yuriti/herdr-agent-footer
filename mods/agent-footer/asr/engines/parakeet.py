"""Parakeet MLX inference."""
import os
import tempfile
import wave
from array import array

model = None


def load(settings):
    global model
    from parakeet_mlx import from_pretrained
    model = from_pretrained(settings["model"])
    transcribe([0.0] * 16000)


def transcribe(samples):
    pcm = array("h", (max(-32768, min(32767, int(x * 32768))) for x in samples))
    if os.sys.byteorder != "little":
        pcm.byteswap()
    with tempfile.NamedTemporaryFile(suffix=".wav") as file:
        with wave.open(file.name, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
        return model.transcribe(file.name).text.strip()
