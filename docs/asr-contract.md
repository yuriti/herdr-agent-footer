# Speech recognition engines: contract

The footer's dictation has two kinds of engines:

- **Apple** (`apple`, built into macOS): the Swift helper recognises speech itself (SFSpeechRecognizer /
  SpeechTranscriber). Nothing below applies.
- **Server engines** (`gigaam`, `whisper`, `parakeet`, `openai`, `deepgram`): the Swift helper only records
  audio; `asr_server.py` turns it into text.

All paths are under `<app>` = `$HERDR_APP_HOME` or `~/.config/herdr-app`, data in `<data>` = `<app>/data/agent-footer`.

## Choice

- `<data>/engine`: one line, the engine id. Missing or unknown means `apple`. Legacy values `dictation` and
  `speech` mean Apple (its two recognisers).
- `<data>/asr.json` (optional): per engine settings, e.g.
  `{"whisper": {"model": "large-v3-turbo", "language": "auto"}, "openai": {"model": "gpt-4o-transcribe", "key_env": "OPENAI_API_KEY"}}`.
  Missing keys fall back to each engine's defaults.

## Files of one dictation (unchanged from the GigaAM version)

The Swift helper creates a state dir `<dir>` per dictation and, for a server engine:

- appends 16 kHz mono PCM16 little-endian to `<dir>/audio.pcm` while recording;
- touches `<dir>/pcm-done` when recording ends;
- writes `server` to `<dir>/engine.txt`.

The server, given `<dir>`:

- writes `<dir>/partial.txt` (the open phrase, re-transcribed about every 0.45 s);
- writes each finished phrase as `<dir>/chunk-N.txt` (N from 0), split at pauses (0.7 s) or at the engine's
  maximum phrase length;
- writes `<dir>/server-done` after the last chunk, or `<dir>/server-error` with a one-line message.

## The server: `mods/agent-footer/asr_server.py`

Runs inside the engine's venv: `<data>/asr/<engine>/venv/bin/python -I asr_server.py --engine <id> --daemon`
(cloud engines run in a small venv too, for their HTTP client, or the standard library only).

- One server at a time. Unix socket `<data>/asr/sock`, one JSON request per connection, one JSON reply:
  - `{"ping": 1}` → `{"ok": true, "engine": "<id>", "model": "<model>"}`
  - `{"dir": "<dir>"}` → transcribes that dictation as above, replies `{"ok": true}` when done (or
    `{"ok": false, "error": "..."}`)
  - `{"dir": "<dir>", "file": "<audio>"}` → the same from a file (tests)
  - `{"quit": 1}` → exits
- `--daemon` starts it in the background and returns when the socket answers ping (or exits non-zero after
  60 s). If a server for another engine is running, it is asked to quit first.
- `--quit` asks a running server to quit.
- Shared by all engines: pause splitting, the open-phrase re-transcription loop, filler cleanup, the
  chunk/partial files. An engine only implements `load(settings)` and `transcribe(samples_float32_16k) -> str`
  (optionally `language`).
- Exits after 12 hours idle, or when Herdr quits (as now).

## Listing and installing: `mods/agent-footer/asr_engines.py` (system python3, standard library only)

- `asr_engines.py list` → JSON: `[{"id", "name", "kind": "local"|"cloud", "installed": bool, "supported": bool,
  "reason": "...", "models": [...], "default_model", "languages": "ru"|"en"|"multi", "needs_key_env": "..."|null,
  "size_hint": "~1.5 GB"}]`. `supported` is false with a reason when the platform cannot run it (e.g. MLX
  engines off Apple Silicon).
- `asr_engines.py install <id> [--model M]` → creates `<data>/asr/<id>/venv` with python 3.11+, installs the
  engine's packages, downloads and warms up the model. Prints one JSON line per step:
  `{"step": "venv"|"packages"|"model"|"done"|"error", "message": "..."}`. Safe to re-run.
- `asr_engines.py remove <id>` → deletes `<data>/asr/<id>`.

Engines:

| id | Package | Default model | Notes |
|---|---|---|---|
| `gigaam` | `gigaam` (+ torch) | `v4_rnnt` | Russian; current behaviour, existing venv at `<data>/gigaam/venv` keeps working |
| `whisper` | `mlx-whisper` on Apple Silicon, else `faster-whisper` | `large-v3-turbo` | multilingual, `language` auto or fixed |
| `parakeet` | `parakeet-mlx` (Apple Silicon only) | `mlx-community/parakeet-tdt-0.6b-v2` | English |
| `openai` | standard library HTTP | `gpt-4o-transcribe` | key from env var `OPENAI_API_KEY` (name configurable); sends audio to OpenAI |
| `deepgram` | standard library HTTP | `nova-3` | key from `DEEPGRAM_API_KEY`; sends audio to Deepgram |

Cloud engines transcribe finished phrases only (no partial re-transcription, to keep the cost and requests
down); `partial.txt` stays empty for them.
