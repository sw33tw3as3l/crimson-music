"""Artist / title cleanup shared by the library (mpd_client) and the lyrics matcher (server).

split_artists("Mahshaad FT. Mr Kiarash") -> ["Mahshaad", "Mr Kiarash"]
artist_key("Mahshaad") == artist_key("Mahshad") == "mahshad"; artist_key("Mrkiarash") == artist_key("Mr Kiarash")
parse_song(title, artist_tag, file_stem) -> (clean title, [artists])
"""
import difflib
import re
import unicodedata
from typing import List, Optional, Tuple

_SPLIT_RE = re.compile(r"\s*(?:[,;&+]|\s(?:feat|ft|featuring|vs)\.?\s|\s(?:x|X)\s)\s*", re.I)
_FEAT_RE = re.compile(r"[\(\[]\s*(?:feat|ft|featuring)\.?\s+([^\)\]]+)[\)\]]|\s(?:feat|ft|featuring)\.?\s+([^\(\[\-]+?)(?=\s*(?:-|\(|\[|$))", re.I)
_JUNK_BRACKET_RE = re.compile(
    r"[\(\[][^\)\]]*(?:official|video|lyric|audio|visuali[sz]er|\bhd\b|\b4k\b|\bhq\b|prod\.?|produced\s*by|upmusic)[^\)\]]*[\)\]]", re.I)
_VID_RE = re.compile(r"\[([A-Za-z0-9_-]{8,16})\]")
_HANDLE_RE = re.compile(r"@\S+")
_GENERIC = {"unknown artist", "unknown", "online", "various artists", "various", "va", "topic"}


def _nfkc(s) -> str:
    return unicodedata.normalize("NFKC", str(s or ""))


def artist_key(name: str) -> str:
    """Loose identity key: case, accents, spaces, punctuation and doubled letters do not matter."""
    s = unicodedata.normalize("NFKD", _nfkc(name).lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\s*-\s*topic$", "", s)
    s = re.sub(r"(vevo|official)$", "", s)
    s = re.sub(r"[^\w]|_", "", s)
    return re.sub(r"(.)\1+", r"\1", s)


def title_key(title: str) -> str:
    s = re.sub(r"[\(\[].*?[\)\]]", " ", _nfkc(title))
    return artist_key(s)


def _tidy(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip(" -–—|_.,")
    s = re.sub(r"[\(\[]\s*[\)\]]", "", s)
    return re.sub(r"\s+", " ", s).strip(" -–—|_.,")


def split_artists(text: str) -> List[str]:
    text = _nfkc(text).replace("_", " ")
    out: List[str] = []
    for part in _SPLIT_RE.split(" " + text + " "):
        part = _tidy(part)
        if not part or part.isdigit() or part.lower() in _GENERIC:
            continue
        if artist_key(part) and artist_key(part) not in [artist_key(x) for x in out]:
            out.append(part)
    return out


def _split_top_dash(s: str) -> Optional[Tuple[str, str]]:
    """Split 'Left - Right' at the first dash outside brackets (spaced dash, or one glued to a bracket)."""
    depth = 0
    for i, ch in enumerate(s):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in "-–—" and depth == 0:
            before, after = s[i - 1:i], s[i + 1:i + 2]
            if before == " " or after == " " or before in ")]" or after in "([":
                left, right = s[:i].strip(), s[i + 1:].strip()
                if left and right:
                    return left, right
    return None


def clean_title(title: str) -> str:
    s = _nfkc(title)
    s = _VID_RE.sub(" ", s)
    s = _HANDLE_RE.sub(" ", s)
    s = _JUNK_BRACKET_RE.sub(" ", s)
    s = re.sub(r"-\d{1,2}$", "", s.strip())  # '...-6' duplicate-download suffix
    return _tidy(s.replace("_", " "))


def parse_song(title: str, artist_tag: str, stem: str = "") -> Tuple[str, List[str]]:
    artists = split_artists(artist_tag)
    raw = _nfkc(title)
    if not raw:  # no title tag: use the file name, minus a leading track number ('08 - ', '05. ', '03 ')
        raw = re.sub(r"^\s*(?:\d{1,3}\s*[-–—.)]\s*|0\d\s+)", "", _nfkc(stem)) or _nfkc(stem)
    t = clean_title(raw)
    # featured artists named inside the title
    feats: List[str] = []
    def _take(m):
        feats.extend(split_artists(m.group(1) or m.group(2) or ""))
        return " "
    t = _tidy(_FEAT_RE.sub(_take, t))
    keys = [artist_key(a) for a in artists]
    feat_keys = [artist_key(a) for a in feats]
    # 'Artist - Title' inside the title (or in the file name when there were no tags)
    parts = _split_top_dash(t)
    if parts:
        left_names = split_artists(parts[0])
        left_keys = [artist_key(a) for a in left_names]
        if left_names and (not artists or set(left_keys) & set(keys) or set(keys) & set(feat_keys)):
            artists = left_names + [a for a in artists if artist_key(a) not in left_keys]
            t = _tidy(parts[1])
    for f in feats:
        if artist_key(f) not in [artist_key(a) for a in artists]:
            artists.append(f)
    return (t or _tidy(raw) or "Unknown"), artists


def query_title(title: str) -> str:
    """Title for a lyrics search: no brackets (remix notes, translations, credits)."""
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", _nfkc(title))
    return _tidy(s) or _tidy(_nfkc(title))


def similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if (a in b or b in a) and min(len(a), len(b)) >= 4:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()
