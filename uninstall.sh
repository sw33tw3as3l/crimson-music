#!/usr/bin/env bash
# Removes Crimson Music. Your music and your MPD config are left alone.
# Add --purge to also delete Crimson's cache (lyrics) and saved settings.
set -euo pipefail
share="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$share/crimson"
rm -f "$HOME/.local/bin/crimson" "$HOME/.local/bin/crimson-toggle" \
      "$share/applications/dev.kiarez.Crimson.desktop" \
      "$share/icons/hicolor/scalable/apps/dev.kiarez.Crimson.svg"
if [ "${1:-}" = "--purge" ]; then
  rm -rf "$HOME/.cache/crimson" "$HOME/.local/state/crimson"
fi
echo "Crimson Music removed. MPD, your music (including ~/Music/Streams) and mpd.conf were not touched."
