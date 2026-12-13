<h1 align="center">Crimson Music</h1>

<p align="center">A red/black frosted-glass desktop music player for Linux.<br>
Live visualizer, synced lyrics, endless YouTube radio. Built with GTK 4 + WebKitGTK and MPD.</p>

<p align="center"><img src="assets/screenshot.png" alt="Crimson Music" width="820"></p>

## Install (one command)

```sh
curl -fsSL https://raw.githubusercontent.com/sw33tw3as3l/crimson-music/main/install.sh | bash
```

Then run `crimson`, or open **Crimson Music** from your app launcher.
Put music in `~/Music` or drag files onto the window.

The installer:

- installs the missing packages (asks for sudo once; Arch is tested, Debian/Ubuntu and Fedora are supported but untested),
- copies the app to `~/.local/share/crimson` and adds a launcher + desktop entry (no root needed for that),
- sets up a user-level MPD **without touching your existing config**. If you already have `mpd.conf`, it only adds the two lines Crimson needs (a socket and a visualizer pipe) and saves a backup first.

Prefer to read the script first? `git clone https://github.com/sw33tw3as3l/crimson-music && cd crimson-music && ./install.sh`.
Update by running the command again. Remove with `./uninstall.sh` (`--purge` also deletes the lyrics cache and settings; your music is never touched).

## Features

- **Live visualizer**: bars, pulse ring or waveform (`V` to switch), driven by [cava](https://github.com/karlstav/cava).
- **Synced lyrics** from [LRCLIB](https://lrclib.net) or a local `.lrc` file next to the song. A result is only used if title and artist match, otherwise you get no lyrics instead of the wrong song.
- **Endless radio**: search YouTube or SoundCloud, add a track, and Crimson keeps pulling related ones (`A`).
- **Library** with artist grouping that merges spelling variants of the same artist, plus a queue you can drag files into.
- **Mini corner mode** (`C`): a small pinned player in the screen corner (Hyprland only).
- Cover art from tags or folders, a Vibe mode (`F`), keyboard-first control.
- **Appearance settings** (the *Settings* tab): accent colour (Crimson, Ember, Rose, Violet, Ice, Mint), window glass opacity, interface size, visualizer style, cover glow and a calm mode with no animations. Saved between launches in `~/.local/state/crimson/prefs.json`.

## Keys

| Key | Action | Key | Action |
|---|---|---|---|
| `Space` | play / pause | `V` | switch visualizer |
| `N` / `P` | next / previous | `L` | lyrics |
| `←` `→` | seek 5 s | `F` | vibe mode |
| `↑` `↓` | volume | `A` | endless radio |
| `S` / `R` | shuffle / repeat | `C` | mini corner mode |
| `M` | mute | `/` | search online |

## Who can use it

Any Linux desktop with **GTK 4, WebKitGTK 6.0, MPD, cava, yt-dlp, ffmpeg** and Python 3.10+ (with PyGObject and mutagen). On Wayland and X11 it runs as a normal window.

Only these parts are **Hyprland-specific** and simply stay off elsewhere: the Super+M drop-down, mini corner mode, and the glass blur (blur needs a compositor that blurs transparent windows). The Super+M / mini mode code uses Hyprland's **Lua config API (0.56+)**.

Tested on Arch Linux + Hyprland 0.57. Reports from other distros welcome.

### Hyprland extras

Optional, for the floating centered glass window and `Super+M`. Add the contents of [`extras/hyprland.lua`](extras/hyprland.lua) to your Lua config (after install it is also at `~/.local/share/crimson/extras/`). For a classic `hyprland.conf`, [`extras/hyprland.conf`](extras/hyprland.conf) has a window rule (untested; syntax differs between versions).

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `CRIMSON_MUSIC_DIR` | `music_directory` from your `mpd.conf`, else `~/Music` | where your library and the `Streams/` cache live |
| `CRIMSON_MPD_SOCKET` | `~/.local/state/mpd/socket` | MPD socket to connect to |
| `CRIMSON_COOKIES_FROM_BROWSER` | off | e.g. `firefox`: lets yt-dlp use that browser's login cookies for YouTube. Off by default |

## Privacy and network use

No account, no telemetry. Crimson only talks to:

- `lrclib.net` for lyrics (sends title, artist, album and duration),
- YouTube / SoundCloud through `yt-dlp` when you use search or radio,
- MPD on a local socket, and its own web UI on `127.0.0.1` with a random per-launch token.

Downloaded streams are cached in `~/Music/Streams`. Crimson does not ship or provide any music. Using `yt-dlp` with YouTube or SoundCloud may be restricted by their terms and by copyright law in your country; use it for content you are allowed to listen to.

## Troubleshooting

- **Nothing plays / library empty**: check `systemctl --user status mpd` and that your music is in `~/Music`.
- **Visualizer is flat**: install `cava` and make sure MPD has the `fifo` output at `/tmp/mpd.fifo` (the installer adds it).
- **YouTube says "confirm you're not a bot"**: Crimson falls back to SoundCloud for that song. You can also set `CRIMSON_COOKIES_FROM_BROWSER=firefox` (or `chromium`).
- **`crimson: command not found`**: add `~/.local/bin` to your `PATH`.

## License

MIT. See [LICENSE](LICENSE).
