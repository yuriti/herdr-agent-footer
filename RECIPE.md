# Agent Footer

A 32px strip at the bottom of every pane that runs Claude Code or Codex. On the left it shows the session's tokens, how full the context is and the plan limits; on the right a mic button dictates into the agent's prompt (hold to talk, release to stop). Other terminals keep the regular pane header.

![Agent Footer](preview.png)

## What you see

A header at the bottom of each terminal pane, 32px high, always visible (`reveal: always`, `position: bottom`), full pane width. Background `theme().background`, 1px top border `theme().border`, 10px side padding, 8px gap, base text 11px. Left to right:

- **Pane title** (12px, clickable, focuses the pane): the pane header from `pane.js` (program icon, agent name or terminal title, folder, status), then a 1px x 14px divider in `border`.
- **Model** (`muted`): short name and effort, e.g. `Opus 4.7 · high` (from `claude-opus-4-7-…` / `gpt-5.x` ids), then a divider.
- **Usage block** (grows, clickable, tooltip with the full numbers): `NN.Nk tokens` (`muted`), the context percentage (`≈` appended when the window is estimated; `—` without data), then one ring per plan limit: a 10px label (`5h`, `wk`, `$`) and a 12px ring, grey track `theme().input`, 2px arc clockwise from 12 o'clock in `accent`, `working` from 70% and `blocked` from 90%. The context number uses the same three colors.
- **Right group**: on hover, the pane buttons (split, zoom, close); the engine button (20px high, 6px padding, 5px radius, `dim`, text = engine name, e.g. `Apple`) on hover while Codex/Claude dictation is possible; a progress word (`Starting…`, `Recording…`, `Recognizing…`; when the microphone goes live and `Recording…` appears, the macOS `Ping` system sound plays once); and the 24px mic button (15px `mic.svg`, 5px radius).

Narrow strips drop parts in this order (width in px at zoom 1): weekly ring below 720, tokens below 620, context below 520, 5h ring below 440, model below 340. The title and the mic stay.

## How it behaves

- **Statistics**: every 2s (only for the focused tab, visible window, local terminals) it runs Agent Manager's `amctl.py usage --terminal <address>` and shows tokens, context %, model and limits. Remote terminals: tooltip `Stats are available for local sessions only`. Clicking the usage block toggles a details line (`in · out · cache · reasoning · model · session`).
- **Mic button**: idle = `muted` icon (`dim` and inactive when Codex has no session id in its title; tooltip says so). Press starts dictation; release after more than 400ms stops it (hold = push-to-talk); a shorter click leaves it on until the next click. While listening: icon `accent`, `selected` background and a pulsing 1px accent ring (opacity 0.25 to 1, 1100ms). Finished phrases are typed into the agent's prompt as they are recognised.
- **Space** while an agent terminal has focus: a short press types a space; two presses less than 150ms apart (key repeat) erase the typed spaces and start dictation until the repeats stop. `Escape` stops dictation (instead of interrupting the agent) and `Enter` finishes it; both are bound only while dictation runs. The mod adds `space`, `escape`, `enter` to the `terminal` section of `~/.config/herdr-app/keys.json` as `agent-footer.space|escape|enter` when an agent terminal is focused and removes them otherwise, never replacing a key the person already uses.
- **Hotkey**: `agent-footer.voice` (bind it in `keys.json`) toggles; a held key is detected by repeats (stops 260ms after the last one).
- **Engines**: command palette entries `Dictation: Apple (built into macOS)`, `GigaAM (local, Russian)`, `Whisper (local, many languages)`, `Parakeet (local, English, Apple Silicon)`, `OpenAI (cloud, needs a key)`, `Deepgram (cloud, needs a key)` (commands `agent-footer.engine-<id>`). An engine that is not installed is installed first (toast `Installing …`), then selected (toast `Recognition: <name>`). The footer's engine button cycles through installed, supported engines. The choice is the one line in `data/agent-footer/engine`.
- **Helpers grid**: helpers of the person's own session open in a grid to its right (up to three rows per column), arranged by the root session's footer.
- **Demo mode**: prop `demo: true` shows made-up stats for a Claude Code session, calls no core, starts no helper and the mic only shows a toast `demo`. An open mod instance keeps its old props.
- **Not implemented**: no setting for the strip's height or colors; the engine button and the pane buttons appear only on hover.

## Built from

**Mod** `mods/agent-footer/` with `mod.json` `{ "place": "none", "title": "Agent footer (Claude Code, Codex)", "palette": [ six "Dictation: …" entries with `command: agent-footer.engine-<id>` ] }`. `main.js` is a class `AgentFooter` extending `Pane` (`pane.js`) using `gpui-kit` (`div, svg, PathBuilder`), `gpui-base` (`h_flex, v_flex`) and `herdr` (`appHome, checking, exec, focused, hc, nextCommand, notify, panes, props, readTextFile, run, settings, terminals, theme, window, writeTextFile`). Props from Herdr: `pane`, `terminal`; optional `demo` (boolean). Layout use:

```json
"pane": { "header": { "content": { "mod": "agent-footer" }, "reveal": "always", "height": 32, "position": "bottom" } }
```

Files: `main.js`, `pane.js`, `codex-dictation.js` (dictation state per terminal), `codex-dictation.py` (one dictation: starts the helper, streams finished phrases into the prompt), `keyd.py` (types keys into a terminal through Herdr's connection, instant and ordered), `asr_server.py` + `asr_engines.py` + `asr/engines/*.py` (recognition engines, contract in `docs/asr-contract.md`), `dictation.swift` + `DictationInfo.plist` + `build-dictation.sh` (the Swift helper app), `mic.svg`.

**Programs it runs:** `python3` (always `-I`), `~/.local/bin/hc` (`get`, `keys`, `connect`), `xcrun swiftc` and `codesign` (build only), the helper `~/.config/herdr-app/data/agent-footer/dictation-helper/Agent Footer Dictation.app/Contents/MacOS/agent-footer-dictation`, `/bin/sh` (writes a key request to a named pipe), and for local engines `python -m venv` and `pip install`. Statistics: `~/.config/herdr-app/mods/agent-manager/core/amctl.py usage --terminal <address>` (Agent Manager mod required).

**Data** under `~/.config/herdr-app/data/agent-footer/`: `engine`, `language`, `vocabulary.txt`, `asr.json` (all optional), `asr/<engine>/` (venv, models, `sock`), `keyd/`, `dictation-sessions/` (temporary audio), `dictation-helper/`.

**Engines:** Apple (SpeechTranscriber, language from `language` or the system, vocabulary hints from a built-in developer list plus `vocabulary.txt`, 500 words max); server engines `gigaam` (`gigaam`, `v4_rnnt`), `whisper` (`mlx-whisper` or `faster-whisper`, `large-v3-turbo`), `parakeet` (`parakeet-mlx`), `openai` (`gpt-4o-transcribe`, `https://api.openai.com/v1/audio/transcriptions`), `deepgram` (`nova-3`, `https://api.deepgram.com/v1/listen`). Audio is 16 kHz mono PCM16; phrases split at 0.7s pauses or 22s; the open phrase is re-transcribed about every 0.45s (local engines only).

`install.sh` links the mod into `~/.config/herdr-app/mods/`, builds the helper and warns if `mods/agent-manager` is missing.

## Watch out

- **What it reaches.** Programs: those listed above, including the Swift toolchain at build time. Network: none for Apple, GigaAM, Whisper and Parakeet at run time; installing a local engine downloads packages and a model (PyPI, Hugging Face); OpenAI and Deepgram upload each finished phrase of audio to their API, with the key from an environment variable of the server process (`OPENAI_API_KEY` / `DEEPGRAM_API_KEY`, or `key_env` in `asr.json`). Herdr is a GUI app: set the variable with `launchctl setenv` or start Herdr from a shell that has it. Files outside its folder: reads and writes `~/.config/herdr-app/data/agent-footer/` and `~/.config/herdr-app/keys.json` (adds and removes its own three keys); reads Agent Manager's core and, through it, Claude Code and Codex session data. Microphone and speech recognition: macOS asks once for "Agent Footer Dictation". Tell the person this before installing.
- **The mod alone does nothing useful.** Without the Agent Manager mod there are no numbers; without the built helper there is no dictation. Gallery installers copy only `mods/agent-footer/`; run `build-dictation.sh` (or `install.sh`) afterwards. The helper needs macOS 26+ and the Xcode command line tools.
- **Codex** is recognised by the session id in its terminal title; without it the mic is disabled. Claude Code is recognised by its process (`claude`).
- **Keys.** The mod edits `keys.json`; a key the person already bound (`space`, `escape`, `enter` in `terminal`) is never replaced, and then that key does not dictate. Escape and Enter are captured only while dictation records.
- **Limits.** Cell and row sizes used for the helper grid are approximate (8.5px, 17px). One dictation runs at a time per machine; a second pane gets `Dictation is already running in another pane`. Local engines are loaded once and kept in memory until Herdr quits or 12 hours idle.
- **Tested:** Apple and GigaAM. Whisper, Parakeet, OpenAI and Deepgram are implemented but untested.

## Done when

- `herdr-app check` passes for `mods/agent-footer`; with Agent Manager installed, a Claude Code pane shows tokens, a context percentage and limit rings within a few seconds.
- A plain shell pane keeps its regular pane header and no mic.
- Holding the mic button, speaking and releasing types the recognised text into the agent prompt; a short click starts it and a second click stops it.
- Holding Space in a focused agent terminal dictates; a single Space still types a space; Escape stops dictation without interrupting the agent.
- `Dictation: GigaAM` in the palette installs the engine on first use and switches `data/agent-footer/engine` to `gigaam`; the footer's engine button then cycles between installed engines.
- `python3 -m unittest discover -s mods/agent-footer/tests` passes; no engine other than the cloud ones makes network requests while dictating.
