"""List, install and remove footer speech recognition engines (stdlib only)."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

DATA = Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config/herdr-app") / "data/agent-footer"
ENGINES = {
    "gigaam": ("GigaAM", "local", ["v4_rnnt"], "ru", None, "~1.5 GB"),
    "whisper": ("Whisper", "local", ["large-v3-turbo"], "multi", None, "~3 GB"),
    "parakeet": ("Parakeet", "local", ["mlx-community/parakeet-tdt-0.6b-v2"], "en", None, "~1.5 GB"),
    "openai": ("OpenAI", "cloud", ["gpt-4o-transcribe"], "multi", "OPENAI_API_KEY", "small"),
    "deepgram": ("Deepgram", "cloud", ["nova-3"], "multi", "DEEPGRAM_API_KEY", "small"),
}


def apple_silicon():
    return platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64")


def listing():
    result = []
    for name, (label, kind, models, languages, key, size) in ENGINES.items():
        supported = name != "parakeet" or apple_silicon()
        venv = DATA / "asr" / name / "venv/bin/python"
        legacy = DATA / "gigaam/venv/bin/python"
        result.append({"id": name, "name": label, "kind": kind,
                       "installed": venv.is_file() or (name == "gigaam" and legacy.is_file()),
                       "supported": supported, "reason": "" if supported else "Requires macOS on Apple Silicon",
                       "models": models, "default_model": models[0], "languages": languages,
                       "needs_key_env": key, "size_hint": size})
    return result


def python_for_venv():
    for candidate in ("python3.12", "python3.11", "/opt/homebrew/bin/python3", "python3"):
        executable = shutil.which(candidate)
        if not executable:
            continue
        check = subprocess.run([executable, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                               capture_output=True, text=True, check=False)
        try:
            version = tuple(map(int, check.stdout.strip().split(".")))
        except ValueError:
            continue
        if check.returncode == 0 and len(version) == 2 and version >= (3, 11):
            return executable
    raise RuntimeError("Python 3.11 or newer is required")


def emit(step, message):
    print(json.dumps({"step": step, "message": message}), flush=True)


def install(name, model=None):
    info = next(entry for entry in listing() if entry["id"] == name)
    if not info["supported"]:
        raise RuntimeError(info["reason"])
    model = model or info["default_model"]
    target = DATA / "asr" / name / "venv"
    python = target / "bin/python"
    emit("venv", f"Creating environment for {name}")
    if not python.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([python_for_venv(), "-m", "venv", str(target)], check=True, stdout=sys.stderr)
    packages = {"gigaam": ["gigaam", "torch"], "whisper": ["mlx-whisper" if apple_silicon() else "faster-whisper"],
                "parakeet": ["parakeet-mlx"], "openai": [], "deepgram": []}[name]
    emit("packages", "Installing dependencies" if packages else "No external dependencies required")
    if packages:
        subprocess.run([str(python), "-m", "pip", "install", *packages], check=True, stdout=sys.stderr)
    emit("model", "Downloading and warming up model" if info["kind"] == "local" else "Cloud model requires no download")
    if info["kind"] == "local":
        server_dir = Path(__file__).resolve().parent
        code = ("import importlib,sys; sys.path.insert(0,sys.argv[1]); "
                "m=importlib.import_module('asr.engines.'+sys.argv[2]); "
                "m.load({'model':sys.argv[3], 'language':'auto', 'data_dir':sys.argv[4]})")
        subprocess.run([str(python), "-I", "-c", code, str(server_dir), name, model, str(DATA)],
                       check=True, stdout=sys.stderr)
    emit("done", f"Installed {name}")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    add = sub.add_parser("install")
    add.add_argument("id", choices=ENGINES)
    add.add_argument("--model")
    remove = sub.add_parser("remove")
    remove.add_argument("id", choices=ENGINES)
    args = parser.parse_args()
    if args.command == "list":
        print(json.dumps(listing()))
    elif args.command == "remove":
        shutil.rmtree(DATA / "asr" / args.id, ignore_errors=False) if (DATA / "asr" / args.id).exists() else None
    else:
        try:
            install(args.id, args.model)
        except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
            emit("error", " ".join(str(exc).splitlines()))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
