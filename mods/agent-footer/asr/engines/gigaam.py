"""GigaAM inference using the legacy model cache."""
from pathlib import Path
import threading

model = None
lock = threading.Lock()


def load(settings):
    global model
    import gigaam
    import numpy as np
    import torch
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = gigaam.load_model(settings["model"], download_root=str(Path(settings["data_dir"]) / "gigaam/models"), device=device)
    transcribe(np.zeros(16000, dtype=np.float32))


def transcribe(samples):
    import numpy as np
    import torch
    with lock, torch.inference_mode():
        wav = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).to(model._device).unsqueeze(0)
        length = torch.full([1], wav.shape[-1], device=model._device)
        encoded, encoded_len = model.forward(wav, length)
        decoded = model._decode(encoded, encoded_len, length, False)
    if isinstance(decoded, dict):
        decoded = decoded.get("e2e") or next(iter(decoded.values()))
    return (decoded[0][0] or "").strip()
