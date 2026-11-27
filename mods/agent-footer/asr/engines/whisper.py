"""Whisper inference with MLX on Apple Silicon, faster-whisper elsewhere."""
import platform

settings = {}
model = None
mlx = False


def load(config):
    global settings, model, mlx
    settings = config
    mlx = platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64")
    if mlx:
        import mlx_whisper
        model = mlx_whisper
        import numpy as np
        transcribe(np.zeros(16000, dtype=np.float32))
    else:
        from faster_whisper import WhisperModel
        model = WhisperModel(settings["model"], device="cpu", compute_type="int8")
        import numpy as np
        transcribe(np.zeros(16000, dtype=np.float32))


def transcribe(samples):
    import numpy as np
    audio = np.asarray(samples, dtype=np.float32)
    language = settings.get("language", "auto")
    language = None if language == "auto" else language
    if mlx:
        model_id = settings["model"]
        if "/" not in model_id:
            model_id = "mlx-community/whisper-" + model_id
        return model.transcribe(audio, path_or_hf_repo=model_id, language=language)["text"].strip()
    segments, _ = model.transcribe(audio, language=language)
    return " ".join(segment.text.strip() for segment in segments).strip()
