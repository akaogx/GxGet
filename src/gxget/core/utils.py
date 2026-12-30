"""Utilitários de texto e scoring para busca de mídia."""
from __future__ import annotations

import re
import unicodedata

# ---------- Normalização de texto ----------

def _norm(text: str) -> str:
    """Normaliza texto para comparação."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def track_key(title: str, artist: str) -> str:
    """Chave única para faixa."""
    return f"{_norm(artist)}|{_norm(title)}"


def clean_title(title: str) -> str:
    """Remove ruídos do título (feat., remaster, official video...)."""
    text = title or ""
    bracket = re.compile(r"\s*[\(\[\{]([^\)\]\}]*)[\)\]\}]\s*")
    noise = re.compile(
        r"(?i)\b(official|video|v[ií]deo|music|m[úu]sica|clipe|videoclipe|lyrics?|"
        r"letra|legendado|legenda|audio|áudio|remaster|remastered|explicit|clean|"
        r"version|vers[ãa]o|mono|stereo|hd|4k|visualizer|ao vivo|live|acoustic|"
        r"ac[úu]stico|radio edit|single|album|bonus|feat|ft|with)\b")
    text = bracket.sub(lambda m: " " if noise.search(m.group(1)) else m.group(0), text)
    text = re.sub(
        r"(?i)\s+-\s+(?:remaster(?:ed)?(?:\s+\d{4})?|radio edit|single version|"
        r"album version|bonus track|ao vivo|live|acoustic|acústico)\s*$", "", text)
    return " ".join(text.split()).strip() or (title or "").strip()


_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|&|/|\bfeat\.?\b|\bft\.?\b|\bwith\b)\s*", re.I)
_STOP = {"the", "a", "an", "of", "and", "to", "in", "on", "my", "me", "i", "de",
         "da", "do", "dos", "das", "e", "o", "os", "as", "em", "para"}
_BAD_MARKERS = (
    "lyrics", "lyric video", "letra", "legendado", "legenda", "audio", "áudio",
    "topic", "auto generated", "cover", "covers", "live", "ao vivo", "remix",
    "sped up", "speed up", "slowed", "reverb", "nightcore", "karaoke",
    "instrumental", "tutorial", "reaction", "react", "gameplay", "8d",
    "bass boosted", "mashup", "full album", "playlist", "behind the scenes",
    "making of", "interview", "trailer", "teaser", "shorts", "short version",
)
_GOOD_STRONG = ("official music video", "official video", "clipe oficial",
                "videoclipe oficial", "video oficial", "vídeo oficial",
                "official 4k video", "official hd video", "official 4k remaster")
_GOOD_WEAK = ("official", "videoclipe", "clipe", "music video")


def score_candidate(entry: dict, title: str, artist: str, spotify_duration: float = 0.0) -> float:
    """Pontua candidato do YouTube (maior = mais provável ser o clipe certo)."""
    name = _norm(entry.get("title") or "")
    chan = _norm(entry.get("channel") or entry.get("uploader") or "")
    if not name:
        return -99.0
    try:
        dur = float(entry.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    try:
        views = float(entry.get("view_count") or 0)
    except (TypeError, ValueError):
        views = 0.0

    first_artist = _ARTIST_SPLIT.split(artist or "", maxsplit=1)[0]
    a_tokens = [t for t in _norm(first_artist).split() if t not in _STOP] or [_norm(first_artist)]
    t_tokens = [t for t in _norm(title).split() if t not in _STOP] or [_norm(title)]

    # Artista no nome/canal
    artist_match = any(a in name or a in chan for a in a_tokens)
    title_match = any(t in name for t in t_tokens)

    if not artist_match and not title_match:
        return -10.0

    score = 0.0
    # Título exato
    if name == _norm(title):
        score += 20
    elif title_match:
        score += 10

    # Artista exato
    if any(a == chan for a in a_tokens):
        score += 15
    elif artist_match:
        score += 8

    # Marcadores bons
    low = name
    for m in _GOOD_STRONG:
        if m in low:
            score += 12
            break
    for m in _GOOD_WEAK:
        if m in low:
            score += 5
            break

    # Marcadores ruins
    for m in _BAD_MARKERS:
        if m in low:
            score -= 8
            break

    # Duração próxima à do Spotify
    if spotify_duration > 0 and dur > 0:
        diff = abs(dur - spotify_duration)
        if diff < 3:
            score += 5
        elif diff < 10:
            score += 2
        elif diff > 30:
            score -= 5

    # Visualizações (log)
    if views > 0:
        import math
        score += min(math.log10(views) - 3, 10)

    return score
