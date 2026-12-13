"""Local loopback HTTP + SSE backend for Crimson Music (with Lyrics & YouTube Radio Autoplay)."""
import base64
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import glob
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mutagen import File as MutagenFile
from mpd_client import MPDClient, MPDError, watch_mpd_events
import names
import appearance


def _find_music_dir() -> Path:
    """Where mpd's library lives: $CRIMSON_MUSIC_DIR, else music_directory from the user's mpd.conf, else ~/Music."""
    env = os.environ.get("CRIMSON_MUSIC_DIR")
    if env:
        return Path(env).expanduser()
    cfg_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    for conf in (cfg_home / "mpd" / "mpd.conf", Path.home() / ".mpdconf", Path("/etc/mpd.conf")):
        try:
            for line in conf.read_text(errors="ignore").splitlines():
                m = re.match(r'\s*music_directory\s+"?([^"#]+?)"?\s*(#.*)?$', line)
                if m:
                    return Path(m.group(1).strip()).expanduser()
        except OSError:
            continue
    return Path.home() / "Music"


MUSIC_DIR = _find_music_dir()
STREAMS_DIR = MUSIC_DIR / "Streams"
CACHE_DIR = Path.home() / ".cache" / "crimson"
LYRICS_CACHE_DIR = CACHE_DIR / "lyrics"
STATE_DIR = Path.home() / ".local" / "state" / "crimson"
PREFS_FILE = STATE_DIR / "prefs.json"
APP_DIR = Path(__file__).resolve().parent

ALLOWED_THUMB_HOSTS = (
    "i.ytimg.com",
    "i9.ytimg.com",
    "img.youtube.com",
    "lh3.googleusercontent.com",
    "i1.sndcdn.com",
    "a1.sndcdn.com",
)

LRC_TS_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\]")
VID_TAG_RE = re.compile(r"\[([A-Za-z0-9_-]{8,16})\]")


def _clean_query_text(s: str) -> str:
    if not s:
        return ""
    s = VID_TAG_RE.sub(" ", s)
    s = re.sub(r"@\S+", " ", s)
    s = re.sub(
        r"[\(\[][^)\]]*(?:official|music\s*video|lyric|audio|hd|4k|hq|upmusic|produced\s*by|ft\.?|feat\.?)[^)\]]*[\)\]]",
        " ",
        s,
        flags=re.I,
    )
    s = s.replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip(" -–—|")
    return s


def _parse_lrc(lrc_text: str) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    for raw_line in lrc_text.splitlines():
        matches = list(LRC_TS_RE.finditer(raw_line))
        if not matches:
            continue
        text = LRC_TS_RE.sub("", raw_line).strip()
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac[:3])
            t = mins * 60.0 + secs + ms / 1000.0
            lines.append({"time": round(t, 3), "text": text})
    lines.sort(key=lambda x: x["time"])
    # Collapse consecutive empty spacer lines
    out: List[Dict[str, Any]] = []
    for item in lines:
        if not item["text"] and out and not out[-1]["text"]:
            continue
        out.append(item)
    return out


def _extract_mutagen_art(file_path: Path) -> Optional[Tuple[bytes, str]]:
    try:
        audio = MutagenFile(str(file_path))
        if not audio:
            return None
        tags = getattr(audio, "tags", None)
        if tags:
            for k, v in tags.items():
                if k.startswith("APIC") and hasattr(v, "data") and v.data:
                    return bytes(v.data), (getattr(v, "mime", None) or "image/jpeg")
            if "covr" in tags and tags["covr"]:
                c = tags["covr"][0]
                mime = "image/png" if getattr(c, "imageformat", 0) == 14 else "image/jpeg"
                return bytes(c), mime
            if "metadata_block_picture" in tags:
                from mutagen.flac import Picture
                pic = Picture(base64.b64decode(tags["metadata_block_picture"][0]))
                if pic.data:
                    return bytes(pic.data), (pic.mime or "image/jpeg")
        pics = getattr(audio, "pictures", None)
        if pics:
            p = pics[0]
            if p.data:
                return bytes(p.data), (p.mime or "image/jpeg")
    except Exception:
        return None
    return None


class Broadcaster:
    def __init__(self, maxsize: int = 32):
        self._lock = threading.Lock()
        self._subs: List[queue.Queue] = []
        self._maxsize = maxsize

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=self._maxsize)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            try:
                self._subs.remove(q)
            except ValueError:
                pass

    def publish(self, payload: str) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    pass


class CavaRunner:
    def __init__(self, broadcaster: Broadcaster, stop_event: threading.Event, bars: int = 48):
        self.broadcaster = broadcaster
        self.stop_event = stop_event
        self.bars = bars
        self._proc: Optional[subprocess.Popen] = None
        self._cfg_path: Optional[str] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if not shutil.which("cava"):
            return
        fd, path = tempfile.mkstemp(prefix="crimson_cava_", suffix=".conf")
        self._cfg_path = path
        cfg = (
            "[general]\n"
            "framerate = 60\n"
            f"bars = {self.bars}\n"
            "autosens = 1\n"
            "sensitivity = 100\n"
            "lower_cutoff_freq = 45\n"
            "higher_cutoff_freq = 12000\n"
            "[input]\n"
            "method = fifo\n"
            "source = /tmp/mpd.fifo\n"
            "sample_rate = 44100\n"
            "sample_bits = 16\n"
            "channels = 2\n"
            "[output]\n"
            "method = raw\n"
            "raw_target = /dev/stdout\n"
            "data_format = ascii\n"
            "ascii_max_range = 100\n"
            "[smoothing]\n"
            "integral = 65\n"
            "gravity = 115\n"
            "noise_reduction = 70\n"
        )
        with os.fdopen(fd, "w") as f:
            f.write(cfg)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        zero_streak = 0
        while not self.stop_event.is_set():
            try:
                self._proc = subprocess.Popen(
                    ["cava", "-p", self._cfg_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                assert self._proc.stdout is not None
                for line in self._proc.stdout:
                    if self.stop_event.is_set():
                        break
                    s = line.strip().rstrip(";")
                    if not s:
                        continue
                    is_zero = all(ch in "0;" for ch in s)
                    if is_zero:
                        zero_streak += 1
                        if zero_streak > 45:
                            continue
                    else:
                        zero_streak = 0
                    self.broadcaster.publish(s)
            except Exception:
                pass
            finally:
                self._kill_proc()
            if not self.stop_event.is_set():
                self.stop_event.wait(1.0)

    def _kill_proc(self) -> None:
        p = self._proc
        self._proc = None
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=1.5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    def stop(self) -> None:
        self._kill_proc()
        if self._cfg_path:
            try:
                os.unlink(self._cfg_path)
            except Exception:
                pass
            self._cfg_path = None


class CrimsonBackend:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.mpd = MPDClient()
        self.stop_event = threading.Event()
        self.state_bus = Broadcaster(maxsize=16)
        self.cava_bus = Broadcaster(maxsize=4)
        self.cava = CavaRunner(self.cava_bus, self.stop_event, bars=48)
        self._cover_cache: Dict[str, Optional[Tuple[bytes, str]]] = {}
        self._cover_lock = threading.Lock()
        self._downloads_lock = threading.Lock()
        self._downloads: Dict[str, Dict[str, Any]] = {}
        self._server: Optional[ThreadingHTTPServer] = None
        self._server_thread: Optional[threading.Thread] = None
        self._watcher_thread: Optional[threading.Thread] = None
        self.port: int = 0
        self.on_window_action = None
        self.on_appearance = None  # called (any thread) after the look changes
        self.appearance = appearance.sanitize(self._load_prefs().get("appearance"))

        # Persisted preferences + Radio state
        self.mini_mode: bool = False
        self._radio_lock = threading.Lock()
        self.radio_enabled: bool = self._load_prefs().get("radio", False)
        self.radio_status: str = ""
        self._radio_busy: bool = False
        self._radio_last_err_ts: float = 0.0
        self._radio_seen_ids: set = set()
        self._radio_seen_titles: set = set()

    def _load_prefs(self) -> Dict[str, Any]:
        try:
            if PREFS_FILE.is_file():
                return json.loads(PREFS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
        return {}

    def _save_prefs(self) -> None:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            PREFS_FILE.write_text(
                json.dumps({"radio": self.radio_enabled, "appearance": self.appearance}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def start(self) -> int:
        STREAMS_DIR.mkdir(parents=True, exist_ok=True)
        LYRICS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        backend = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _check_auth(self, parsed) -> bool:
                if parsed.path in ("/", "/index.html"):
                    return True
                qs = urllib.parse.parse_qs(parsed.query)
                tok = self.headers.get("X-Crimson-Token") or (qs.get("token") or [""])[0]
                return secrets.compare_digest(tok, backend.token)

            def _send_json(self, obj: Any, code: int = 200) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _send_bytes(self, data: bytes, ctype: str, code: int = 200, cache: str = "no-store") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if not self._check_auth(parsed):
                    self._send_json({"error": "unauthorized"}, 403)
                    return

                if parsed.path in ("/", "/index.html"):
                    html = (APP_DIR / "ui.html").read_text(encoding="utf-8")
                    html = html.replace("__CRIMSON_TOKEN__", backend.token)
                    self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
                    return

                if parsed.path == "/api/state":
                    try:
                        self._send_json(backend.get_full_state())
                    except Exception as e:
                        self._send_json({"error": str(e)}, 500)
                    return

                if parsed.path == "/api/library":
                    try:
                        self._send_json({"tracks": backend.mpd.library()})
                    except Exception as e:
                        self._send_json({"error": str(e)}, 500)
                    return

                if parsed.path == "/api/cover":
                    qs = urllib.parse.parse_qs(parsed.query)
                    uri = (qs.get("uri") or [""])[0]
                    art = backend.get_cover(uri)
                    if not art:
                        self._send_bytes(b"", "text/plain", code=404, cache="max-age=60")
                        return
                    data, mime = art
                    self._send_bytes(data, mime, code=200, cache="public, max-age=86400")
                    return

                if parsed.path == "/api/thumb":
                    qs = urllib.parse.parse_qs(parsed.query)
                    url = (qs.get("url") or [""])[0]
                    res = backend.fetch_thumb(url)
                    if not res:
                        self._send_bytes(b"", "text/plain", code=404, cache="max-age=60")
                        return
                    data, mime = res
                    self._send_bytes(data, mime, code=200, cache="public, max-age=3600")
                    return

                if parsed.path == "/api/lyrics":
                    qs = urllib.parse.parse_qs(parsed.query)
                    uri = (qs.get("uri") or [""])[0]
                    title = (qs.get("title") or [""])[0]
                    artist = (qs.get("artist") or [""])[0]
                    try:
                        dur = float((qs.get("duration") or ["0"])[0] or 0)
                    except Exception:
                        dur = 0.0
                    refresh = (qs.get("refresh") or ["0"])[0] == "1"
                    try:
                        data = backend.get_lyrics(uri, title, artist, dur, refresh=refresh)
                        self._send_json(data)
                    except Exception as e:
                        self._send_json({"synced": [], "plain": "", "source": "error", "error": str(e)})
                    return

                if parsed.path == "/api/search/online":
                    qs = urllib.parse.parse_qs(parsed.query)
                    q = (qs.get("q") or [""])[0].strip()
                    src = (qs.get("src") or ["yt"])[0]
                    try:
                        items = backend.search_online(q, src)
                        self._send_json({"results": items})
                    except Exception as e:
                        self._send_json({"error": str(e), "results": []}, 200)
                    return

                if parsed.path == "/api/stream/state":
                    self._serve_sse(backend.state_bus, initial=json.dumps(backend.get_full_state(), ensure_ascii=False))
                    return

                if parsed.path == "/api/stream/cava":
                    self._serve_sse(backend.cava_bus, initial=None)
                    return

                self._send_json({"error": "not found"}, 404)

            def _serve_sse(self, bus: Broadcaster, initial: Optional[str]) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = bus.subscribe()
                try:
                    if initial is not None:
                        self.wfile.write(f"data: {initial}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    while not backend.stop_event.is_set():
                        try:
                            msg = q.get(timeout=15.0)
                            self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except Exception:
                    pass
                finally:
                    bus.unsubscribe(q)

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                if not self._check_auth(parsed):
                    self._send_json({"error": "unauthorized"}, 403)
                    return
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(min(length, 2_000_000)) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    body = {}

                if parsed.path == "/api/action":
                    try:
                        res = backend.handle_action(body)
                        self._send_json(res)
                    except Exception as e:
                        self._send_json({"ok": False, "error": str(e)}, 400)
                    return

                if parsed.path == "/api/stream/fetch":
                    try:
                        res = backend.start_online_fetch(body)
                        self._send_json(res)
                    except Exception as e:
                        self._send_json({"ok": False, "error": str(e)}, 400)
                    return

                self._send_json({"error": "not found"}, 404)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._server_thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._server_thread.start()

        self._watcher_thread = threading.Thread(
            target=watch_mpd_events,
            args=(self._on_mpd_change, self.stop_event),
            daemon=True,
        )
        self._watcher_thread.start()
        self.cava.start()
        return self.port

    def stop(self) -> None:
        self.stop_event.set()
        self.cava.stop()
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

    def _on_mpd_change(self, changed: List[str]) -> None:
        self.broadcast_state(library_changed=("database" in changed or "update" in changed))
        if "player" in changed or "playlist" in changed:
            self._maybe_trigger_radio()

    def broadcast_state(self, library_changed: bool = False) -> None:
        try:
            st = self.get_full_state()
            if library_changed:
                st["library_changed"] = True
            self.state_bus.publish(json.dumps(st, ensure_ascii=False))
        except Exception:
            pass

    def get_full_state(self) -> Dict[str, Any]:
        status = self.mpd.status()
        current = self.mpd.currentsong()
        q = self.mpd.queue()
        with self._downloads_lock:
            dls = list(self._downloads.values())
        return {
            "status": status,
            "current": current,
            "queue": q,
            "downloads": dls,
            "radio": self.radio_enabled,
            "radio_status": self.radio_status,
            "mini_mode": self.mini_mode,
            "ts": time.time(),
        }

    # ── Cover art ─────────────────────────────────────────────────────────────
    def get_cover(self, uri: str) -> Optional[Tuple[bytes, str]]:
        if not uri:
            return None
        with self._cover_lock:
            if uri in self._cover_cache:
                return self._cover_cache[uri]
        art: Optional[Tuple[bytes, str]] = None
        if uri.startswith("file://"):
            p = Path(urllib.parse.unquote(uri[7:]))
        else:
            p = MUSIC_DIR / uri
        if p.is_file():
            art = _extract_mutagen_art(p)
        if art is None:
            art = self.mpd.read_binary_art(uri)
        with self._cover_lock:
            if len(self._cover_cache) > 128:
                self._cover_cache.clear()
            self._cover_cache[uri] = art
        return art

    def fetch_thumb(self, url: str) -> Optional[Tuple[bytes, str]]:
        try:
            u = urllib.parse.urlparse(url)
            if u.scheme not in ("https", "http"):
                return None
            if u.hostname not in ALLOWED_THUMB_HOSTS:
                return None
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read(2_000_000)
                ctype = resp.headers.get("Content-Type", "image/jpeg").split(";")[0]
                return data, ctype
        except Exception:
            return None

    # ── Synced Lyrics (local .lrc + LRCLIB + disk cache) ─────────────────────
    def get_lyrics(self, uri: str, title: str, artist: str, duration: float = 0.0, refresh: bool = False) -> Dict[str, Any]:
        # 1. Local sidecar .lrc next to the audio file always wins.
        if uri:
            audio_p = Path(urllib.parse.unquote(uri[7:])) if uri.startswith("file://") else (MUSIC_DIR / uri)
            lrc_p = audio_p.with_suffix(".lrc")
            if lrc_p.is_file():
                raw = lrc_p.read_text(encoding="utf-8", errors="replace")
                synced = _parse_lrc(raw)
                return {"synced": synced, "plain": raw if not synced else "", "source": "local"}

        # 2. Disk cache (v2: results from the old matcher, which accepted other songs, are ignored).
        cache_key = hashlib.sha1(f"v2|{uri}|{title}|{artist}".encode("utf-8")).hexdigest()
        cache_file = LYRICS_CACHE_DIR / f"{cache_key}.json"
        if not refresh and cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                age = time.time() - float(cached.get("ts", 0))
                if cached.get("source") != "none" or age < 86400:
                    return cached
            except Exception:
                pass

        song_title, artists = names.parse_song(title, artist)
        q_title = names.query_title(song_title)
        q_key = names.title_key(q_title)
        artist_keys = [names.artist_key(a) for a in artists]

        def _fetch_json(url: str) -> Any:
            req = urllib.request.Request(url, headers={"User-Agent": "CrimsonMusic/1.2 (https://github.com/sw33tw3as3l/crimson-music)"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))

        def _judge(item: Dict[str, Any]) -> Optional[Tuple]:
            """None when the candidate is (probably) a different song; otherwise a sort key, higher is better."""
            if not isinstance(item, dict) or not (item.get("syncedLyrics") or item.get("plainLyrics")):
                return None
            t_sim = names.similar(q_key, names.title_key(item.get("trackName") or ""))
            if t_sim < 0.75:
                return None
            cand_keys = [names.artist_key(a) for a in names.split_artists(item.get("artistName") or "")]
            a_sim = max((names.similar(a, c) for a in artist_keys for c in cand_keys), default=0.0)
            cand_dur = float(item.get("duration") or 0)
            d_diff = abs(cand_dur - duration) if (duration > 10 and cand_dur > 0) else None
            if d_diff is not None and d_diff > 12:
                return None
            if artist_keys:
                if a_sim < 0.85:
                    return None  # same title, different artist: a different song
            elif d_diff is None or d_diff > 4 or t_sim < 0.9:
                return None  # no artist to check: demand a near-exact title and length
            return (round(a_sim, 2), -(d_diff if d_diff is not None else 6.0), 1 if item.get("syncedLyrics") else 0, t_sim)

        candidates: List[Dict[str, Any]] = []
        seen_ids = set()

        def _add(items: Any) -> None:
            for it in (items if isinstance(items, list) else [items]):
                if isinstance(it, dict) and it.get("id") not in seen_ids:
                    seen_ids.add(it.get("id"))
                    candidates.append(it)

        if q_title:
            # 3a. Exact lookups, one per credited artist
            for a in artists[:3]:
                params = {"track_name": q_title, "artist_name": a}
                if duration > 10:
                    params["duration"] = str(int(round(duration)))
                try:
                    _add(_fetch_json("https://lrclib.net/api/get?" + urllib.parse.urlencode(params)))
                except Exception:
                    pass
                if any(_judge(c) for c in candidates):
                    break
            # 3b. Field searches, then a free-text search; every hit is checked by _judge
            if not any(_judge(c) for c in candidates):
                searches = [{"track_name": q_title, "artist_name": a} for a in artists[:2]]
                searches.append({"q": f"{artists[0]} {q_title}" if artists else q_title})
                if artists:
                    searches.append({"track_name": q_title})
                for params in searches:
                    try:
                        _add(_fetch_json("https://lrclib.net/api/search?" + urllib.parse.urlencode(params)))
                    except Exception:
                        continue
                    if any(_judge(c) for c in candidates):
                        break

        judged = [(k, c) for c in candidates for k in [_judge(c)] if k]
        best = max(judged, key=lambda kc: kc[0])[1] if judged else None

        if best:
            synced = _parse_lrc(best.get("syncedLyrics") or "")
            plain = (best.get("plainLyrics") or "").strip()
            result = {
                "synced": synced,
                "plain": plain,
                "source": "lrclib",
                "matched_title": best.get("trackName") or "",
                "matched_artist": best.get("artistName") or "",
                "ts": time.time(),
            }
        else:
            result = {"synced": [], "plain": "", "source": "none", "ts": time.time()}

        try:
            LYRICS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return result

    # ── Endless Autoplay / YouTube Radio ─────────────────────────────────────
    def _maybe_trigger_radio(self, force: bool = False) -> None:
        if not self.radio_enabled and not force:
            return
        with self._radio_lock:
            if self._radio_busy:
                return
            if not force and (time.time() - self._radio_last_err_ts) < 25.0:
                return
        try:
            st = self.mpd.status()
            cur = self.mpd.currentsong()
            q = self.mpd.queue()
        except Exception:
            return
        if not cur:
            return
        if not force:
            if st["state"] != "play":
                return
            if st["repeat"] or st["single"] != "0":
                return
            remaining = st["playlistlength"] - 1 - st["song"]
            if remaining > 1:
                return

        with self._radio_lock:
            if self._radio_busy:
                return
            self._radio_busy = True

        threading.Thread(target=self._radio_worker, args=(cur, q), daemon=True).start()

    def _radio_worker(self, seed_song: Dict[str, Any], current_queue: List[Dict[str, Any]]) -> None:
        try:
            # Record already-queued video IDs and titles so we never repeat
            for item in current_queue:
                m = VID_TAG_RE.search(item.get("file", ""))
                if m:
                    self._radio_seen_ids.add(m.group(1))
                t_norm = _clean_query_text(item.get("title", "")).lower()
                if t_norm:
                    self._radio_seen_titles.add(t_norm)

            self.radio_status = "Finding next vibe…"
            self.broadcast_state()

            # 1. Resolve seed YouTube video ID
            seed_vid = None
            m = VID_TAG_RE.search(seed_song.get("file", ""))
            if m:
                seed_vid = m.group(1)
            else:
                q_str = _clean_query_text(f"{seed_song.get('artist', '')} {seed_song.get('title', '')}")
                if not q_str:
                    raise RuntimeError("No track metadata for radio")
                p = subprocess.run(
                    ["yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings", "--skip-download", f"ytsearch1:{q_str}"],
                    capture_output=True, text=True, timeout=18,
                )
                for line in p.stdout.splitlines():
                    try:
                        d = json.loads(line)
                        if d.get("id"):
                            seed_vid = str(d["id"])
                            break
                    except Exception:
                        pass

            if not seed_vid:
                raise RuntimeError("Radio needs VPN / YouTube access")

            self._radio_seen_ids.add(seed_vid)

            # 2. Fetch YouTube algorithmic Radio Mix (RD<vid>)
            mix_url = f"https://www.youtube.com/watch?v={seed_vid}&list=RD{seed_vid}"
            p = subprocess.run(
                [
                    "yt-dlp", "--flat-playlist", "--playlist-items", "2:16",
                    "--dump-json", "--no-warnings", "--skip-download", mix_url,
                ],
                capture_output=True, text=True, timeout=22,
            )

            pick = None
            seed_title_norm = _clean_query_text(seed_song.get("title", "")).lower()
            for line in p.stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                vid = str(d.get("id") or "")
                title = str(d.get("title") or "").strip()
                dur = float(d.get("duration") or 0)
                if not vid or vid in self._radio_seen_ids:
                    continue
                if dur and (dur < 45 or dur > 540):
                    continue
                t_norm = _clean_query_text(title).lower()
                if not t_norm or t_norm in self._radio_seen_titles:
                    continue
                if seed_title_norm and len(seed_title_norm) > 4 and seed_title_norm in t_norm:
                    continue
                url = d.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                pick = {"id": vid, "title": title, "url": url}
                break

            if not pick:
                raise RuntimeError("No fresh related track found")

            self._radio_seen_ids.add(pick["id"])
            self._radio_seen_titles.add(_clean_query_text(pick["title"]).lower())

            # 3. Reuse cached stream or download cleanly
            cached = self._find_cached_stream(pick["id"])
            if cached and cached.is_file():
                rel = str(cached.relative_to(MUSIC_DIR))
                self._ensure_mpd_indexed_and_enqueue(rel, play_now=False)
                self.radio_status = f"Queued: {pick['title'][:36]}"
                self.broadcast_state()
                time.sleep(3.0)
                self.radio_status = ""
                self.broadcast_state()
                return

            self.radio_status = f"Queuing: {pick['title'][:34]}…"
            self.broadcast_state()

            safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", pick["id"])[:40]
            out_tmpl = str(STREAMS_DIR / f"%(title).70s [{safe_id}].%(ext)s")
            cmd = [
                "yt-dlp",
                "-f", "bestaudio[ext=m4a]/bestaudio/best",
                "--extract-audio", "--audio-format", "opus", "--audio-quality", "0",
                "--embed-thumbnail", "--add-metadata",
                "--no-playlist", "--no-warnings", "--restrict-filenames",
                "-o", out_tmpl,
                pick["url"],
            ]
            res = self._fetch_audio(cmd, pick["url"], pick.get("title") or "", out_tmpl, safe_id)
            if res.returncode != 0:
                raise RuntimeError("YouTube and SoundCloud fetch failed")
            found = self._find_cached_stream(pick["id"])
            if not found:
                raise RuntimeError("Radio file missing after fetch")
            rel = str(found.relative_to(MUSIC_DIR))
            self._ensure_mpd_indexed_and_enqueue(rel, play_now=False)
            self.radio_status = f"Up next: {pick['title'][:34]}"
            self.broadcast_state(library_changed=True)
            time.sleep(3.5)
            self.radio_status = ""
            self.broadcast_state()
        except Exception as e:
            self._radio_last_err_ts = time.time()
            self.radio_status = f"Radio: {str(e)[:44]}"
            self.broadcast_state()
            time.sleep(5.0)
            self.radio_status = ""
            self.broadcast_state()
        finally:
            with self._radio_lock:
                self._radio_busy = False

    # ── Actions ──────────────────────────────────────────────────────────────
    def handle_action(self, body: Dict[str, Any]) -> Dict[str, Any]:
        act = body.get("action", "")
        if act == "toggle":
            st = self.mpd.status()
            if st["state"] == "play":
                self.mpd.command("pause", 1)
            elif st["state"] == "pause":
                self.mpd.command("pause", 0)
            else:
                if st["playlistlength"] > 0:
                    self.mpd.command("play", max(0, st["song"]))
        elif act == "play":
            self.mpd.command("play")
        elif act == "pause":
            self.mpd.command("pause", 1)
        elif act == "stop":
            self.mpd.command("stop")
        elif act == "next":
            self.mpd.command("next")
        elif act == "prev":
            st = self.mpd.status()
            if st["elapsed"] > 4.0 and st["state"] in ("play", "pause"):
                self.mpd.command("seekcur", 0)
            else:
                self.mpd.command("previous")
        elif act == "seek":
            pos = max(0.0, float(body.get("pos", 0.0)))
            self.mpd.command("seekcur", f"{pos:.2f}")
        elif act == "seek_rel":
            delta = float(body.get("delta", 0.0))
            sign = "+" if delta >= 0 else ""
            self.mpd.command("seekcur", f"{sign}{delta:.1f}")
        elif act == "volume":
            val = max(0, min(100, int(body.get("val", 80))))
            self.mpd.command("setvol", val)
        elif act == "play_id":
            self.mpd.command("playid", int(body["id"]))
        elif act == "play_uri":
            uri = str(body["uri"])
            q = self.mpd.queue()
            existing = next((x for x in q if x["file"] == uri), None)
            if existing and "id" in existing:
                self.mpd.command("playid", existing["id"])
            else:
                res = self.mpd.command_kv("addid", uri)
                if "Id" in res:
                    self.mpd.command("playid", int(res["Id"]))
        elif act == "play_uris":
            uris = [str(u) for u in (body.get("uris") or []) if u][:500]
            if uris:
                self.mpd.command("clear")
                for u in uris:
                    try:
                        self.mpd.command("add", u)
                    except MPDError:
                        pass
                self.mpd.command("play", 0)
        elif act == "add_uri":
            self.mpd.command("add", str(body["uri"]))
        elif act == "remove_id":
            self.mpd.command("deleteid", int(body["id"]))
        elif act == "clear":
            self.mpd.command("clear")
        elif act == "shuffle_queue":
            self.mpd.command("shuffle")
        elif act == "play_all":
            self.mpd.command("clear")
            self.mpd.command("add", "/")
            self.mpd.command("play", 0)
        elif act == "random":
            st = self.mpd.status()
            self.mpd.command("random", 0 if st["random"] else 1)
        elif act == "repeat":
            st = self.mpd.status()
            self.mpd.command("repeat", 0 if st["repeat"] else 1)
        elif act == "rescan":
            self.mpd.command("update")
        elif act == "radio_toggle":
            self.radio_enabled = not self.radio_enabled
            self._save_prefs()
            self.broadcast_state()
            if self.radio_enabled:
                self._maybe_trigger_radio()
            return {"ok": True, "radio": self.radio_enabled}
        elif act == "radio_next":
            self._maybe_trigger_radio(force=True)
            return {"ok": True}
        elif act in ("appearance_get", "appearance_set", "appearance_reset"):
            if act == "appearance_set":
                self.appearance = appearance.sanitize(body.get("values"), self.appearance)
            elif act == "appearance_reset":
                self.appearance = dict(appearance.DEFAULTS)
            if act != "appearance_get":
                self._save_prefs()
                if self.on_appearance:
                    self.on_appearance()
            return {"ok": True, "appearance": self.appearance, "palettes": appearance.public_palettes()}
        elif act == "window":
            if self.on_window_action:
                self.on_window_action(str(body.get("cmd", "")))
        else:
            return {"ok": False, "error": f"unknown action: {act}"}
        self.broadcast_state()
        return {"ok": True}

    # ── Online search & cached streaming ─────────────────────────────────────
    def search_online(self, q: str, src: str = "yt") -> List[Dict[str, Any]]:
        if not q:
            return []
        is_url = q.startswith("http://") or q.startswith("https://")
        target = q if is_url else (f"scsearch10:{q}" if src == "sc" else f"ytsearch10:{q}")
        cmd = [
            "yt-dlp", "--flat-playlist", "--dump-json", "--no-warnings", "--skip-download", target,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=22)
        items: List[Dict[str, Any]] = []
        for line in p.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            url = d.get("webpage_url") or d.get("url") or ""
            if url and not url.startswith("http"):
                vid = d.get("id") or url
                url = f"https://www.youtube.com/watch?v={vid}"
            thumbs = d.get("thumbnails") or []
            thumb = d.get("thumbnail") or (thumbs[-1].get("url") if thumbs else "")
            vid_id = str(d.get("id") or hashlib.sha1(url.encode()).hexdigest()[:12])
            cached = self._find_cached_stream(vid_id)
            items.append({
                "id": vid_id,
                "title": d.get("title") or "Untitled",
                "artist": d.get("channel") or d.get("uploader") or d.get("artist") or "Online",
                "duration": float(d.get("duration") or 0),
                "url": url,
                "thumb": thumb,
                "source": "soundcloud" if ("soundcloud" in url or src == "sc") else "youtube",
                "cached": cached is not None,
            })
        if not items and p.stderr:
            raise RuntimeError(p.stderr.strip().splitlines()[-1][:180])
        return items

    def _fetch_audio(self, cmd, url: str, title: str, out_tmpl: str, safe_id: str):
        """Download with yt-dlp. YouTube sometimes blocks datacenter/VPN IPs ("confirm you're not a bot"),
        so YouTube links can use a browser's login cookies (opt-in via CRIMSON_COOKIES_FROM_BROWSER), and fall back to the same song on SoundCloud."""
        is_yt = "youtube.com" in url or "youtu.be" in url
        first = list(cmd)
        browser = os.environ.get("CRIMSON_COOKIES_FROM_BROWSER", "").strip()  # opt-in, e.g. "firefox"
        if is_yt and browser:
            first[1:1] = ["--cookies-from-browser", browser]
        res = subprocess.run(first, capture_output=True, text=True, timeout=150)
        if res.returncode == 0 or not is_yt:
            return res
        q = re.sub(r"\((official|lyric|lyrics|audio|video|music video|hd|4k)[^)]*\)|\[[^\]]*\]", " ", title, flags=re.I)
        q = re.sub(r"\b(official( music)? video|official audio|lyrics?|music video)\b", " ", q, flags=re.I)
        q = re.sub(r"[|_]+", " ", q)
        q = re.sub(r"\s+", " ", q).strip()
        if not q:
            return res
        sc = list(cmd[:-1]) + ["scsearch1:" + q]
        res2 = subprocess.run(sc, capture_output=True, text=True, timeout=150)
        for stray in STREAMS_DIR.glob("*" + glob.escape(f"[{safe_id}].") + "*"):
            if stray.suffix.lower() in (".webp", ".jpg", ".png", ".part", ".ytdl"):
                try:
                    stray.unlink()
                except OSError:
                    pass
        return res2 if res2.returncode == 0 else res

    def _find_cached_stream(self, vid_id: str) -> Optional[Path]:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", vid_id)[:40]
        if not safe:
            return None
        for p in STREAMS_DIR.glob("*" + glob.escape(f"[{safe}].") + "*"):
            if p.suffix.lower() in (".opus", ".m4a", ".mp3", ".ogg", ".flac", ".webm"):
                return p
        return None

    def start_online_fetch(self, body: Dict[str, Any]) -> Dict[str, Any]:
        url = str(body.get("url") or "").strip()
        title = str(body.get("title") or "Track").strip()
        vid_id = str(body.get("id") or hashlib.sha1(url.encode()).hexdigest()[:12])
        play_now = bool(body.get("play_now", True))
        if not url:
            return {"ok": False, "error": "missing url"}

        cached = self._find_cached_stream(vid_id)
        if cached and cached.is_file():
            rel = str(cached.relative_to(MUSIC_DIR))
            self._ensure_mpd_indexed_and_enqueue(rel, play_now)
            return {"ok": True, "cached": True, "uri": rel}

        job_id = f"dl_{vid_id}_{int(time.time()*1000)}"
        with self._downloads_lock:
            self._downloads[job_id] = {
                "id": job_id,
                "vid_id": vid_id,
                "title": title,
                "status": "downloading",
                "error": None,
            }
        self.broadcast_state()

        def worker():
            try:
                STREAMS_DIR.mkdir(parents=True, exist_ok=True)
                safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", vid_id)[:40]
                out_tmpl = str(STREAMS_DIR / f"%(title).70s [{safe_id}].%(ext)s")
                cmd = [
                    "yt-dlp",
                    "-f", "bestaudio[ext=m4a]/bestaudio/best",
                    "--extract-audio", "--audio-format", "opus", "--audio-quality", "0",
                    "--embed-thumbnail", "--add-metadata",
                    "--no-playlist", "--no-warnings", "--restrict-filenames",
                    "-o", out_tmpl,
                    url,
                ]
                res = self._fetch_audio(cmd, url, title, out_tmpl, safe_id)
                if res.returncode != 0:
                    err = (res.stderr or res.stdout or "yt-dlp failed").strip().splitlines()[-1][:160]
                    raise RuntimeError(err)

                found = self._find_cached_stream(vid_id)
                if not found:
                    raise RuntimeError("Downloaded file not found")

                with self._downloads_lock:
                    if job_id in self._downloads:
                        self._downloads[job_id]["status"] = "indexing"
                self.broadcast_state()

                rel = str(found.relative_to(MUSIC_DIR))
                self._ensure_mpd_indexed_and_enqueue(rel, play_now)

                with self._downloads_lock:
                    if job_id in self._downloads:
                        self._downloads[job_id]["status"] = "done"
                self.broadcast_state(library_changed=True)
                time.sleep(2.5)
                with self._downloads_lock:
                    self._downloads.pop(job_id, None)
                self.broadcast_state()
            except Exception as e:
                with self._downloads_lock:
                    if job_id in self._downloads:
                        self._downloads[job_id]["status"] = "error"
                        self._downloads[job_id]["error"] = str(e)
                self.broadcast_state()
                time.sleep(6.0)
                with self._downloads_lock:
                    self._downloads.pop(job_id, None)
                self.broadcast_state()

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "job_id": job_id}

    def _ensure_mpd_indexed_and_enqueue(self, rel_uri: str, play_now: bool) -> None:
        self.mpd.command("update", "Streams")
        for _ in range(20):
            try:
                res = self.mpd.command_kv("addid", rel_uri)
                if "Id" in res:
                    if play_now:
                        self.mpd.command("playid", int(res["Id"]))
                    self.broadcast_state(library_changed=True)
                    return
            except MPDError:
                time.sleep(0.2)
        abs_uri = f"file://{MUSIC_DIR / rel_uri}"
        res = self.mpd.command_kv("addid", abs_uri)
        if play_now and "Id" in res:
            self.mpd.command("playid", int(res["Id"]))
        self.broadcast_state(library_changed=True)
