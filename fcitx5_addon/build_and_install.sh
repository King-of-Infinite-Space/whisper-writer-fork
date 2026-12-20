#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INCLUDE_ROOT="${FCITX5_INCLUDE_DIR:-/usr/include/Fcitx5}"
INSTALL_LIB_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/whisper-writer/fcitx5"
ADDON_CONF_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/fcitx5/addon"

if [ ! -d "$INCLUDE_ROOT/Core/fcitx" ] || [ ! -d "$INCLUDE_ROOT/Utils/fcitx-utils" ]; then
    echo "Error: Fcitx5 headers not found under $INCLUDE_ROOT" >&2
    echo "Install fcitx5-devel or set FCITX5_INCLUDE_DIR=/path/to/include/Fcitx5" >&2
    exit 1
fi

mkdir -p "$INSTALL_LIB_DIR" "$ADDON_CONF_DIR"

LIB_CORE="$(ldconfig -p | awk '/libFcitx5Core\.so\.[0-9]+ /{print $NF; exit}')"
LIB_UTILS="$(ldconfig -p | awk '/libFcitx5Utils\.so\.[0-9]+ /{print $NF; exit}')"

if [ -z "$LIB_CORE" ] || [ -z "$LIB_UTILS" ]; then
    echo "Error: Could not locate libFcitx5Core.so or libFcitx5Utils.so" >&2
    exit 1
fi

OUT_SO="$INSTALL_LIB_DIR/libwhisper-writer-fcitx5.so"

g++ -std=c++20 -O2 -fPIC -shared \
    -I"$INCLUDE_ROOT/Core" \
    -I"$INCLUDE_ROOT/Config" \
    -I"$INCLUDE_ROOT/Utils" \
    "$SCRIPT_DIR/whisper_writer_fcitx5.cpp" \
    "$LIB_CORE" "$LIB_UTILS" \
    -o "$OUT_SO"

cat > "$ADDON_CONF_DIR/whisper-writer.conf" <<EOF
[Addon]
Name=Whisper Writer
Comment=Commits Whisper Writer dictations into the focused text field
Category=Module
Version=1
Library=$INSTALL_LIB_DIR/libwhisper-writer-fcitx5
Type=SharedLibrary
OnDemand=False
Configurable=False
EOF

echo "Installed $OUT_SO"
echo "Installed $ADDON_CONF_DIR/whisper-writer.conf"
