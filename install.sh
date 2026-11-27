#!/usr/bin/env bash
# Link the mod into Herdr's mods folder and build the dictation helper.
# Never overwrites a real folder or file.
# Usage: ./install.sh
#   HERDR_APP_HOME   Herdr's config folder (default: ~/.config/herdr-app)
#   SKIP_BUILD=1     do not build the Swift dictation helper (tests, non-macOS)
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_HOME="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
MODS="$APP_HOME/mods"
status=0

link() {  # link <source> <target>
  src="$1"; dst="$2"
  mkdir -p "$(dirname "$dst")"
  if [ -L "$dst" ]; then
    ln -sfn "$src" "$dst" && echo "linked   $dst -> $src"
  elif [ -e "$dst" ]; then
    echo "SKIPPED  $dst exists and is not a symlink. Move or remove it, then run install.sh again:" >&2
    echo "           mv \"$dst\" \"$dst.bak\"" >&2
    status=1
  else
    ln -s "$src" "$dst" && echo "linked   $dst -> $src"
  fi
}

link "$ROOT/mods/agent-footer" "$MODS/agent-footer"

if [ "${SKIP_BUILD:-}" = "1" ]; then
  echo "skipped  dictation helper build (SKIP_BUILD=1)"
elif [ "$(uname -s)" != "Darwin" ]; then
  echo "NOTE: the dictation helper is macOS only; the stats strip works without it."
elif ! xcrun --find swiftc >/dev/null 2>&1; then
  echo "SKIPPED  dictation helper: Xcode command line tools are missing. Run: xcode-select --install, then ./install.sh again." >&2
  status=1
elif "$ROOT/mods/agent-footer/build-dictation.sh" "$APP_HOME"; then
  echo "built    dictation helper"
else
  echo "FAILED   dictation helper build (see the messages above). Dictation needs macOS 26+." >&2
  status=1
fi

if [ ! -d "$MODS/agent-manager" ]; then
  echo "WARNING: the Agent Manager mod is not in $MODS/agent-manager." >&2
  echo "         Tokens, context and limits come from its core. Install it: https://github.com/yuriti/herdr-agent-manager" >&2
fi

echo "Next: add the footer to your layout as the bottom header of your agent panes (see README.md, Install)."
exit $status
