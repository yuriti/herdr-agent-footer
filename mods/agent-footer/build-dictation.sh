#!/bin/sh
set -eu

source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
app_home=${1:-${HERDR_APP_HOME:-"$HOME/.config/herdr-app"}}
bundle="$app_home/data/agent-footer/dictation-helper/Agent Footer Dictation.app"
contents="$bundle/Contents"
binary="$contents/MacOS/agent-footer-dictation"

/bin/mkdir -p "$contents/MacOS"
build_dir=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/agent-footer-dictation.XXXXXX")
trap '/bin/rm -rf -- "$build_dir"' EXIT

/usr/bin/xcrun swiftc -swift-version 6 -O \
    "$source_dir/dictation.swift" -o "$build_dir/agent-footer-dictation"
/bin/cp "$source_dir/DictationInfo.plist" "$contents/Info.plist"
/bin/mv -f "$build_dir/agent-footer-dictation" "$binary"
/usr/bin/codesign --force --sign - "$bundle"
/usr/bin/codesign --verify --strict "$bundle"
printf '%s\n' "$binary"
