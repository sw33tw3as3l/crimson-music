"""Lightweight, thread-safe MPD UNIX-socket client with binary album-art support."""
import os
import socket
import threading
from pathlib import Path

import names
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_SOCKET = os.environ.get("CRIMSON_MPD_SOCKET") or str(Path.home() / ".local" / "state" / "mpd" / "socket")


def _escape(val: str) -> str:
    return '"' + str(val).replace("\\", "\\\\").replace('"', '\\"') + '"'


class MPDError(Exception):
    pass


class MPDClient:
    def __init__(self, socket_path: str = DEFAULT_SOCKET):
        self.socket_path = socket_path
        self._lock = threading.RLock()
        self._sock: Optional[socket.socket] = None
        self._rfile = None

    def _connect(self) -> None:
        self._close()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(8.0)
        s.connect(self.socket_path)
        rf = s.makefile("rb")
        banner = rf.readline().decode("utf-8", errors="replace").strip()
        if not banner.startswith("OK MPD"):
            s.close()
            raise MPDError(f"Unexpected MPD banner: {banner}")
        self._sock = s
        self._rfile = rf

    def _close(self) -> None:
        try:
            if self._rfile:
                self._rfile.close()
        except Exception:
            pass
        try:
            if self._sock:
                self._sock.close()
        except Exception:
            pass
        self._sock = None
        self._rfile = None

    def _send_and_read_lines(self, cmd_line: str) -> List[Tuple[str, str]]:
        with self._lock:
            for attempt in range(2):
                try:
                    if self._sock is None:
                        self._connect()
                    self._sock.sendall((cmd_line + "\n").encode("utf-8"))
                    pairs: List[Tuple[str, str]] = []
                    while True:
                        raw = self._rfile.readline()
                        if not raw:
                            raise ConnectionResetError("MPD closed connection")
                        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                        if line == "OK":
                            return pairs
                        if line.startswith("ACK "):
                            raise MPDError(line)
                        if ": " in line:
                            k, v = line.split(": ", 1)
                            pairs.append((k, v))
                except MPDError:
                    raise
                except Exception:
                    self._close()
                    if attempt == 1:
                        raise

    def command(self, name: str, *args: Any) -> List[Tuple[str, str]]:
        parts = [name] + [_escape(a) for a in args]
        return self._send_and_read_lines(" ".join(parts))

    def command_kv(self, name: str, *args: Any) -> Dict[str, str]:
        return dict(self.command(name, *args))

    def _parse_songs(self, pairs: List[Tuple[str, str]]) -> List[Dict[str, Any]]:
        songs: List[Dict[str, Any]] = []
        cur: Optional[Dict[str, Any]] = None
        for k, v in pairs:
            lk = k.lower()
            if lk == "file":
                if cur is not None:
                    songs.append(cur)
                cur = {"file": v}
            elif cur is not None:
                if lk in cur:
                    if isinstance(cur[lk], list):
                        cur[lk].append(v)
                    else:
                        cur[lk] = [cur[lk], v]
                else:
                    cur[lk] = v
        if cur is not None:
            songs.append(cur)
        return [self._normalize_song(s) for s in songs]

    @staticmethod
    def _normalize_song(s: Dict[str, Any]) -> Dict[str, Any]:
        uri = s.get("file", "")
        fname = os.path.basename(uri)
        stem = os.path.splitext(fname)[0]
        title = s.get("title")
        artist = s.get("artist") or s.get("albumartist")
        if isinstance(title, list):
            title = title[0]
        if isinstance(artist, list):
            artist = ", ".join(artist)
        # Clean titles and split credits ("A & B", "A FT. B", "Artist - Song" in the title or file name).
        title, artists = names.parse_song(title or "", artist or "", stem)
        artist = ", ".join(artists) if artists else "Unknown Artist"
        album = s.get("album") or ""
        if isinstance(album, list):
            album = album[0]
        dur = 0.0
        try:
            dur = float(s.get("duration") or s.get("time") or 0)
        except Exception:
            dur = 0.0
        folder = os.path.dirname(uri) or "Music"
        ext = os.path.splitext(fname)[1].lstrip(".").upper() or "AUDIO"
        out: Dict[str, Any] = {
            "file": uri,
            "title": title,
            "artist": artist,
            "artists": artists,
            "artist_keys": [names.artist_key(a) for a in artists],
            "album": album,
            "duration": dur,
            "folder": folder,
            "ext": ext,
        }
        if "id" in s:
            try:
                out["id"] = int(s["id"])
            except Exception:
                pass
        if "pos" in s:
            try:
                out["pos"] = int(s["pos"])
            except Exception:
                pass
        return out

    def status(self) -> Dict[str, Any]:
        raw = self.command_kv("status")
        def _f(k: str, default: float = 0.0) -> float:
            try:
                return float(raw.get(k, default))
            except Exception:
                return default
        def _i(k: str, default: int = 0) -> int:
            try:
                return int(raw.get(k, default))
            except Exception:
                return default
        return {
            "state": raw.get("state", "stop"),
            "volume": _i("volume", 100),
            "repeat": raw.get("repeat", "0") == "1",
            "random": raw.get("random", "0") == "1",
            "single": raw.get("single", "0"),
            "consume": raw.get("consume", "0") == "1",
            "elapsed": _f("elapsed", 0.0),
            "duration": _f("duration", 0.0),
            "bitrate": _i("bitrate", 0),
            "song": _i("song", -1),
            "songid": _i("songid", -1),
            "playlistlength": _i("playlistlength", 0),
            "updating": "updating_db" in raw,
            "audio": raw.get("audio", ""),
        }

    def currentsong(self) -> Optional[Dict[str, Any]]:
        pairs = self.command("currentsong")
        if not pairs:
            return None
        songs = self._parse_songs(pairs)
        return songs[0] if songs else None

    def queue(self) -> List[Dict[str, Any]]:
        return self._parse_songs(self.command("playlistinfo"))

    def library(self) -> List[Dict[str, Any]]:
        return self._parse_songs(self.command("listallinfo"))

    def read_binary_art(self, uri: str) -> Optional[Tuple[bytes, str]]:
        """Read embedded cover via MPD readpicture, falling back to albumart."""
        for cmd in ("readpicture", "albumart"):
            try:
                buf = bytearray()
                mime = "image/jpeg"
                offset = 0
                total = None
                with self._lock:
                    while True:
                        if self._sock is None:
                            self._connect()
                        line_cmd = f"{cmd} {_escape(uri)} {offset}\n"
                        self._sock.sendall(line_cmd.encode("utf-8"))
                        chunk_size = 0
                        while True:
                            raw = self._rfile.readline()
                            if not raw:
                                raise ConnectionResetError("EOF")
                            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                            if line == "OK":
                                break
                            if line.startswith("ACK "):
                                raise MPDError(line)
                            if line.startswith("size: "):
                                total = int(line[6:])
                            elif line.startswith("type: "):
                                mime = line[6:].strip() or mime
                            elif line.startswith("binary: "):
                                chunk_size = int(line[8:])
                                data = self._rfile.read(chunk_size)
                                buf.extend(data)
                                # Consume trailing newline after binary chunk
                                self._rfile.readline()
                        if chunk_size == 0 or total is None:
                            break
                        offset += chunk_size
                        if offset >= total:
                            break
                if buf:
                    return bytes(buf), mime
            except Exception:
                self._close()
                continue
        return None


def watch_mpd_events(callback, stop_event: threading.Event, socket_path: str = DEFAULT_SOCKET) -> None:
    """Dedicated connection running MPD `idle` for zero-polling state updates."""
    while not stop_event.is_set():
        s = None
        rf = None
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(30.0)
            s.connect(socket_path)
            rf = s.makefile("rb")
            banner = rf.readline().decode("utf-8", errors="replace").strip()
            if not banner.startswith("OK MPD"):
                raise MPDError(banner)
            while not stop_event.is_set():
                s.sendall(b"idle player mixer playlist options update\n")
                changed = []
                while not stop_event.is_set():
                    try:
                        raw = rf.readline()
                    except socket.timeout:
                        # Wake up cleanly to check stop_event
                        try:
                            s.sendall(b"noidle\n")
                            raw = rf.readline()
                        except Exception:
                            break
                    if not raw:
                        raise ConnectionResetError("EOF")
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line == "OK":
                        break
                    if line.startswith("changed: "):
                        changed.append(line[9:])
                if changed and not stop_event.is_set():
                    callback(changed)
        except Exception:
            if not stop_event.is_set():
                stop_event.wait(1.0)
        finally:
            try:
                if rf:
                    rf.close()
            except Exception:
                pass
            try:
                if s:
                    s.close()
            except Exception:
                pass
