# herdr-agent-footer

> A 32px strip under each Claude Code / Codex terminal in [Herdr](https://herdr.dev): session tokens, context fill and
> plan limits, plus voice dictation into the agent prompt — hold the mic (or a key) and talk.

Unofficial; not affiliated with Herdr.

For the Herdr mod gallery (herdr.dev/mods), see [RECIPE.md](RECIPE.md).

## What it is

Agent Footer is a Herdr mod that puts a thin strip at the bottom of every pane that runs Claude Code or Codex:

- **session tokens**, **context fill** (a percentage, coloured as it fills) and **plan limits** (5-hour and weekly
  rings; reset times in the tooltip);
- **dictation**: our own, for both Claude Code and Codex. Push-to-talk by holding the mic button or a key; finished
  phrases are typed straight into the agent prompt. Short press toggles it on and off.

Other terminals keep the regular pane header.

## Screenshot

![Agent Footer under a Claude Code terminal](preview.png)

Demo mode for screenshots: set `"props": {"demo": true}` on the footer in your layout. It then shows made-up stats,
calls no core and the mic does nothing. Herdr keeps an already open mod instance when props change, so use a new tab
or restart to see the change.

## Requirements

- [Herdr](https://herdr.dev) desktop app.
- The [Agent Manager](https://github.com/yuriti/herdr-agent-manager) mod: tokens, context and limits come from its
  core (`mods/agent-manager/core/amctl.py usage`). Without it the strip shows no numbers.
- Python 3.11+ (`python3` on your `PATH` or in `/opt/homebrew/bin`, `/usr/local/bin`).
- For dictation: macOS 26+ and the Xcode command line tools (`xcode-select --install`): a small Swift helper records
  the microphone and runs Apple recognition. The stats strip itself needs no helper.
- Tested on macOS only.

## Install

```sh
git clone https://github.com/yuriti/herdr-agent-footer.git
cd herdr-agent-footer
./install.sh
```

`install.sh` links `mods/agent-footer` into `~/.config/herdr-app/mods/`, builds the dictation helper into
`~/.config/herdr-app/data/agent-footer/dictation-helper/` and warns if Agent Manager is missing. It never
overwrites a real folder: if one is in the way it tells you what to move.

Then use the mod as the bottom header of your terminal panes in a layout:

```json
"pane": { "header": { "content": { "mod": "agent-footer" }, "reveal": "always", "height": 32, "position": "bottom" } }
```

The first time you dictate, macOS asks for microphone and speech recognition permission for "Agent Footer Dictation".

Or ask your agent: `Read ~/.config/herdr-app/AGENTS.md, then add this mod: https://github.com/yuriti/herdr-agent-footer`.

## Using dictation

- **Mouse**: press and hold the mic button, speak, release. A short click turns dictation on until you click again.
- **Space**: while an agent terminal has focus, hold Space. The mod adds `space` (and, only while it is recording,
  `escape` and `enter`) to the `terminal` section of `~/.config/herdr-app/keys.json` and removes them again when no
  agent terminal is focused. Escape stops dictation instead of interrupting the agent.
- **Your own key**: bind `agent-footer.voice` in `keys.json`, for example `"terminal": { "cmd-space": "agent-footer.voice" }`.
  Herdr sends no key-up, so a held key is detected by its auto-repeat.
- Codex needs its session id in the terminal title (Agent Manager provides it for local sessions).

## Configure

Everything lives in `~/.config/herdr-app/data/agent-footer/` (created on demand). All files are optional.

| File | What |
|---|---|
| `engine` | One line: `apple`, `gigaam`, `whisper`, `parakeet`, `openai` or `deepgram`. Missing means `apple`. Normally written for you by the palette. |
| `language` | Apple recognition language, e.g. `en-US` or `de-DE`. Missing means the system language. |
| `vocabulary.txt` | Extra words to prefer, one per line (names, project terms). Apple engine only, up to 500 words. |
| `asr.json` | Per-engine settings, e.g. `{"whisper": {"model": "large-v3-turbo", "language": "auto"}, "openai": {"model": "gpt-4o-transcribe", "key_env": "OPENAI_API_KEY"}}`. Missing keys use the defaults below. |

### Engines

Choose one with the command palette: **Dictation: Apple / GigaAM / Whisper / Parakeet / OpenAI / Deepgram**. An engine
that is not installed yet is installed on first choice (its own virtualenv and model under
`data/agent-footer/asr/<engine>/`; local models are large downloads, dictation keeps working meanwhile). The engine
button in the footer (visible on hover) cycles through the installed engines.

| Engine | Kind | Languages | Default model | Status |
|---|---|---|---|---|
| Apple | built into macOS, on device | system languages | SpeechTranscriber | default; works |
| GigaAM | local (torch) | Russian | `v4_rnnt` | works; tested |
| Whisper | local (`mlx-whisper` on Apple Silicon, else `faster-whisper`) | many | `large-v3-turbo` | implemented, not yet tested — please open an issue |
| Parakeet | local (`parakeet-mlx`, Apple Silicon only) | English | `parakeet-tdt-0.6b-v2` | implemented, not yet tested — please open an issue |
| OpenAI | cloud | many | `gpt-4o-transcribe` | implemented, not yet tested — please open an issue |
| Deepgram | cloud | many | `nova-3` | implemented, not yet tested — please open an issue |

The engine contract is in [docs/asr-contract.md](docs/asr-contract.md); adding an engine means one small module.

### Cloud engines

OpenAI and Deepgram **send your audio to their servers**. The API key is read from an environment variable of the
recognition server process (`OPENAI_API_KEY` / `DEEPGRAM_API_KEY`; rename it with `key_env` in `asr.json`). Herdr is a
GUI app and does not see your shell profile: set the variable for the GUI session with
`launchctl setenv OPENAI_API_KEY sk-...` and restart Herdr, or start Herdr from a shell that has it. The key is
never written to a file by this mod.

## Privacy

Apple, GigaAM, Whisper and Parakeet recognise on your machine; audio does not leave it. (Installing a local engine
downloads packages and a model from PyPI and Hugging Face.) Cloud engines upload each finished phrase. Audio is kept
only in `data/agent-footer/dictation-sessions/` while a dictation runs and deleted when it ends. Nothing is sent anywhere else; the mod has no telemetry.

## How it works

```
Herdr pane footer (main.js) ── amctl usage ──► Agent Manager core ──► tokens, context, limits
        │
        ├─ mic / Space ─► codex-dictation.py ─► Swift helper records ─► asr_server.py (engine) ─► text
        │                                        (Apple: recognises itself)        │
        └─ keyd.py ◄──────────── types the text and keys into the agent terminal ◄──┘
```

The Swift helper only records (or runs Apple recognition); `asr_server.py` keeps the chosen engine in memory, splits
speech at pauses and writes finished phrases that are typed into the prompt through Herdr's terminal connection.

## Tests

```sh
python3 -m unittest discover -s mods/agent-footer/tests
```

Before every commit run `scripts/check-private.sh .`: it fails if the tree contains secrets or personal data.

## License

[MIT](LICENSE). Herdr and gpui-kit are Apache-2.0 and are not redistributed here; the generated `gpui-kit.d.ts`,
`herdr.d.ts` and `jsconfig.json` are rewritten by Herdr on every start and are git-ignored.
