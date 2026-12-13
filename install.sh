#!/usr/bin/env bash
# Crimson Music installer: one command, no root for the app itself.
#
#   curl -fsSL https://raw.githubusercontent.com/sw33tw3as3l/crimson-music/main/install.sh | bash
#
# or from a clone:  ./install.sh
# Options: -y/--yes (no questions)  --no-deps (skip package install)  --no-services (do not touch mpd services)
set -euo pipefail

REPO="sw33tw3as3l/crimson-music"
BRANCH="main"
TMP_DIR=""
cleanup() { [ -n "$TMP_DIR" ] && rm -rf "$TMP_DIR"; return 0; }
trap cleanup EXIT

main() {
  local YES=0 NO_DEPS=0 NO_SERVICES=0 a
  for a in "$@"; do
    case "$a" in
      -y|--yes) YES=1 ;;
      --no-deps) NO_DEPS=1 ;;
      --no-services) NO_SERVICES=1 ;;
      -h|--help) echo "Usage: install.sh [-y|--yes] [--no-deps] [--no-services]"; return 0 ;;
      *) echo "Unknown option: $a" >&2; return 2 ;;
    esac
  done

  local c_red="" c_dim="" c_off=""
  if [ -t 1 ]; then c_red=$'\033[38;5;203m'; c_dim=$'\033[2m'; c_off=$'\033[0m'; fi
  say()  { printf '%s==>%s %s\n' "$c_red" "$c_off" "$*"; }
  note() { printf '    %s%s%s\n' "$c_dim" "$*" "$c_off"; }
  warn() { printf '%s!!%s  %s\n' "$c_red" "$c_off" "$*" >&2; }
  die()  { warn "$*"; exit 1; }
  have() { command -v "$1" >/dev/null 2>&1; }
  confirm() {
    [ "$YES" = 1 ] && return 0
    [ -r /dev/tty ] || return 0
    local ans; read -r -p "$1 [Y/n] " ans </dev/tty || return 0
    case "${ans:-y}" in [Yy]*) return 0 ;; *) return 1 ;; esac
  }

  [ "$(uname -s)" = "Linux" ] || die "Crimson Music is Linux only."
  [ "$(id -u)" -ne 0 ] || die "Run this as your normal user, not root (it installs into your home folder)."

  # --- 1. find the source: a clone next to this script, or download the repo ---
  local self="${BASH_SOURCE[0]:-}" src=""
  if [ -n "$self" ] && [ -f "$(dirname "$self")/crimson/app.py" ]; then
    src="$(cd "$(dirname "$self")" && pwd)"
  else
    have curl || die "curl is needed to download Crimson Music."
    have tar  || die "tar is needed to unpack Crimson Music."
    TMP_DIR="$(mktemp -d)"
    say "Downloading Crimson Music ($REPO@$BRANCH)"
    curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" </dev/null | tar -xz -C "$TMP_DIR" --strip-components=1
    src="$TMP_DIR"
  fi
  [ -f "$src/crimson/app.py" ] || die "Source files not found in $src"

  local PY; PY="$(command -v /usr/bin/python3 || command -v python3 || true)"
  [ -n "$PY" ] || die "python3 is required."

  py_ok() { "$PY" - <<'EOF' >/dev/null 2>&1
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gtk, WebKit
import mutagen
EOF
  }

  # --- 2. dependencies ---
  if [ "$NO_DEPS" = 0 ]; then
    local need=0
    py_ok || need=1
    for a in mpd cava yt-dlp ffmpeg; do have "$a" || need=1; done
    if [ "$need" = 1 ]; then
      local mgr="" pkgs=""
      if have pacman;       then mgr=pacman; pkgs="python python-gobject python-mutagen gtk4 webkitgtk-6.0 mpd mpd-mpris cava yt-dlp ffmpeg"
      elif have apt-get;    then mgr=apt;    pkgs="python3 python3-gi python3-mutagen gir1.2-gtk-4.0 gir1.2-webkit-6.0 mpd cava yt-dlp ffmpeg"
      elif have dnf;        then mgr=dnf;    pkgs="python3 python3-gobject python3-mutagen gtk4 webkitgtk6.0 mpd cava yt-dlp ffmpeg-free"
      fi
      if [ -z "$mgr" ]; then
        warn "Unknown package manager. Install these yourself, then re-run:"
        warn "  Python 3 + PyGObject, GTK 4, WebKitGTK 6.0, python-mutagen, mpd, cava, yt-dlp, ffmpeg"
      else
        say "Missing packages. Will install with $mgr (needs sudo):"
        note "$pkgs"
        if confirm "Install them now?"; then
          case "$mgr" in
            pacman) sudo pacman -S --needed --noconfirm $pkgs </dev/null ;;
            apt)    sudo apt-get update </dev/null && sudo apt-get install -y $pkgs </dev/null ;;
            dnf)    sudo dnf install -y $pkgs </dev/null ;;
          esac || warn "Package install reported an error; continuing so you can see what is still missing."
        else
          warn "Skipped. Crimson needs those packages to run."
        fi
      fi
    fi
    py_ok || die "Python cannot load GTK 4 + WebKitGTK 6.0 + mutagen yet. Install them and re-run (see README)."
    have mpd    || warn "mpd is not installed; Crimson cannot play without it."
    have cava   || warn "cava is not installed; the visualizer will stay empty."
    have yt-dlp || warn "yt-dlp is not installed; online search and radio will not work."
  fi

  # --- 3. app files and launchers ---
  local share="${XDG_DATA_HOME:-$HOME/.local/share}" bin="$HOME/.local/bin" f
  local appdir="$share/crimson"
  say "Installing to $appdir"
  mkdir -p "$appdir" "$bin" "$share/applications" "$share/icons/hicolor/scalable/apps"
  for f in app.py appearance.py hypr_ctl.py mpd_client.py names.py server.py toggle.py ui.html; do
    install -m 644 "$src/crimson/$f" "$appdir/$f"
  done
  chmod 755 "$appdir/app.py" "$appdir/toggle.py"
  mkdir -p "$appdir/extras" && cp "$src"/extras/* "$appdir/extras/"

  printf '#!/bin/sh\nexec %s "%s/app.py" "$@"\n'    "$PY" "$appdir" > "$bin/crimson"
  printf '#!/bin/sh\nexec %s "%s/toggle.py" "$@"\n' "$PY" "$appdir" > "$bin/crimson-toggle"
  chmod 755 "$bin/crimson" "$bin/crimson-toggle"

  install -m 644 "$src/assets/crimson.svg" "$share/icons/hicolor/scalable/apps/dev.kiarez.Crimson.svg"
  cat > "$share/applications/dev.kiarez.Crimson.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Crimson Music
GenericName=Music Player
Comment=Red/black frosted-glass music player with live visualizer, synced lyrics and YouTube radio
Exec=$bin/crimson %U
Icon=dev.kiarez.Crimson
Terminal=false
Categories=AudioVideo;Audio;Player;
StartupWMClass=dev.kiarez.Crimson
MimeType=audio/mpeg;audio/flac;audio/ogg;audio/opus;audio/mp4;audio/wav;audio/x-wav;
EOF
  have update-desktop-database && update-desktop-database "$share/applications" >/dev/null 2>&1 || true
  have gtk-update-icon-cache  && gtk-update-icon-cache -q -t "$share/icons/hicolor" >/dev/null 2>&1 || true

  # --- 4. MPD config (never overwrites yours; only adds what Crimson needs) ---
  local cfgdir="${XDG_CONFIG_HOME:-$HOME/.config}" conf changed=0
  mkdir -p "$HOME/.local/share/mpd/playlists" "$HOME/.local/state/mpd" "$HOME/Music"
  if [ -f "$cfgdir/mpd/mpd.conf" ]; then conf="$cfgdir/mpd/mpd.conf"
  elif [ -f "$HOME/.mpdconf" ]; then conf="$HOME/.mpdconf"
  else conf=""; fi
  if [ -z "$conf" ]; then
    conf="$cfgdir/mpd/mpd.conf"
    mkdir -p "$(dirname "$conf")"
    install -m 644 "$src/extras/mpd.conf" "$conf"
    changed=1
    say "Wrote MPD config: $conf (music folder: ~/Music)"
  else
    local add=""
    grep -q 'state/mpd/socket' "$conf" || add="${add}bind_to_address \"~/.local/state/mpd/socket\"
"
    grep -q '/tmp/mpd.fifo' "$conf" || add="${add}audio_output {
    type   \"fifo\"
    name   \"Cava Visualizer\"
    path   \"/tmp/mpd.fifo\"
    format \"44100:16:2\"
}
"
    if [ -n "$add" ]; then
      cp "$conf" "$conf.bak-crimson-$(date +%Y%m%d%H%M%S)"
      printf '\n# --- added by Crimson Music installer ---\n%s' "$add" >> "$conf"
      changed=1
      say "Added the socket/visualizer lines Crimson needs to $conf (backup saved next to it)"
    else
      note "Your MPD config already has what Crimson needs ($conf)"
    fi
  fi

  # --- 5. start MPD ---
  if [ "$NO_SERVICES" = 0 ] && have mpd; then
    if have systemctl && systemctl --user cat mpd.service >/dev/null 2>&1; then
      if [ "$changed" = 1 ]; then systemctl --user enable mpd.service >/dev/null 2>&1 || true; systemctl --user restart mpd.service || warn "Could not start mpd.service (run: systemctl --user status mpd)"
      else systemctl --user enable --now mpd.service >/dev/null 2>&1 || warn "Could not start mpd.service (run: systemctl --user status mpd)"; fi
      if systemctl --user cat mpd-mpris.service >/dev/null 2>&1; then systemctl --user enable --now mpd-mpris.service >/dev/null 2>&1 || true; fi
    elif ! pgrep -u "$(id -u)" -x mpd >/dev/null 2>&1; then
      mpd "$conf" </dev/null || warn "Could not start mpd. Start it yourself with: mpd"
    elif [ "$changed" = 1 ]; then
      warn "mpd is already running outside systemd; restart it so the new settings apply."
    fi
  fi

  # --- 6. smoke test ---
  if ! (cd "$appdir" && "$PY" -c 'import server, hypr_ctl, mpd_client, names, appearance' >/dev/null 2>&1); then
    warn "Installed, but the Python modules did not import. Run: $PY $appdir/app.py  to see the error."
  fi

  say "Done. Start it with:  crimson   (or find 'Crimson Music' in your app launcher)"
  note "Put music in ~/Music or drag files onto the window. Update later by running this command again."
  case ":$PATH:" in *":$bin:"*) ;; *) warn "$bin is not in your PATH; add it, or launch from the app menu." ;; esac
  if have hyprctl; then
    say "Hyprland detected. Optional: floating glass window + Super+M toggle."
    note "Lua config (0.56+): copy the rules from $appdir/extras/hyprland.lua into your config"
    note "Details in the README under 'Hyprland extras'."
  fi
}

main "$@"
