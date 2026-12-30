"""Serviço YouTube/yt-dlp - resolução de áudio e download de vídeo."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp

from gxget.config import get_settings
from gxget.core import (
    MediaNotFoundError,
    NetworkError,
    TrackInfo,
    VideoClipInfo,
    YouTubeError,
)

# ---------- Configuração yt-dlp ----------

_YT_URL_RE = re.compile(
    r"^https?://(?:(?:www|m|music)\.)?"
    r"(?:youtube\.com/(?:watch(?:\?|/)|shorts/|live/|embed/|v/)|youtu\.be/)",
    re.I,
)

_YTDLP_BASE_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "skip_download": True,
    "noplaylist": True,
    "socket_timeout": 20,
    "cookies_from_browser": None,
    "youtube_include_dash_manifest": False,
    "youtube_include_hls_manifest": False,
}


def is_youtube_url(url: str) -> bool:
    return bool(_YT_URL_RE.match(url))


def extract_video_id(url: str) -> str | None:
    """Extrai video_id de URL do YouTube."""
    patterns = [
        r"(?:v=|youtu\.be/|shorts/|live/|embed/)([A-Za-z0-9_-]{11})",
        r"^([A-Za-z0-9_-]{11})$",
    ]
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def normalize_youtube_url(url: str) -> str:
    """Normaliza URL do YouTube para formato padrão."""
    vid = extract_video_id(url)
    if vid:
        return f"https://www.youtube.com/watch?v={vid}"
    return url


# ---------- Audio Resolver ----------

class YouTubeAudioResolver:
    """Resolve URL de stream de áudio do YouTube."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._format = self._settings.ytdlp_format

    async def resolve(self, track: TrackInfo) -> tuple[str, float, bytes]:
        """
        Resolve track para (stream_url, duration, cover_bytes).
        Retorna tupla pronta para player.
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._resolve_sync, track)

    def _resolve_sync(self, track: TrackInfo) -> tuple[str, float, bytes]:
        # Determina target URL
        if track.url and is_youtube_url(track.url):
            target = normalize_youtube_url(track.url)
        elif track.video_id:
            target = f"https://www.youtube.com/watch?v={track.video_id}"
        else:
            # Busca por artista + título
            query = " ".join(p for p in (track.artist, track.title) if p)
            target = f"ytsearch1:{query} official audio"

        opts = {**_YTDLP_BASE_OPTS, "format": self._format}

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target, download=False)

            entry = info["entries"][0] if info.get("entries") else info
            if not entry:
                raise MediaNotFoundError(f"Nenhum resultado para: {track.title}")

            stream_url = entry.get("url") or ""
            if not stream_url:
                raise MediaNotFoundError("Stream URL não encontrado")

            duration = float(entry.get("duration") or track.duration or 0.0)

            # Baixa capa
            cover_bytes = b""
            thumb_url = entry.get("thumbnail") or ""
            if thumb_url:
                try:
                    import urllib.request
                    req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        cover_bytes = resp.read()
                except Exception:
                    pass

            return stream_url, duration, cover_bytes

        except yt_dlp.utils.DownloadError as e:
            raise YouTubeError(f"Erro yt-dlp: {e}") from e
        except Exception as e:
            raise NetworkError(f"Falha ao resolver áudio: {e}") from e


# ---------- Video Downloader ----------

@dataclass
class ClipCandidate:
    """Candidato a videoclipe com score."""
    video_id: str
    title: str
    channel: str
    duration: float
    view_count: int
    score: float


class YouTubeVideoDownloader:
    """Baixa videoclipes (apenas vídeo, sem áudio)."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._cache_dir = self._settings.get_video_cache_dir()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._format = "bestvideo/best"  # apenas vídeo, maior resolução

    async def download_clip(self, track: TrackInfo, dest: Path | None = None) -> VideoClipInfo:
        """Baixa videoclipe da faixa."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._download_sync, track, dest)

    def _download_sync(self, track: TrackInfo, dest: Path | None) -> VideoClipInfo:
        if track.video_id:
            candidates = [ClipCandidate(
                video_id=track.video_id,
                title=track.title,
                channel=track.artist,
                duration=track.duration,
                view_count=0,
                score=100.0,
            )]
        else:
            candidates = self._search_candidates(track)

        if not candidates:
            raise MediaNotFoundError("Videoclipe não encontrado")

        last_exc: Exception | None = None
        for cand in candidates[:3]:
            try:
                return self._download_single(cand, track, dest)
            except Exception as e:
                last_exc = e
                continue

        raise last_exc or MediaNotFoundError("Videoclipe não encontrado")

    def _search_candidates(self, track: TrackInfo) -> list[ClipCandidate]:
        from gxget.core import clean_title, score_candidate

        parts = [track.artist.strip(), clean_title(track.title), "official video"]
        query = " ".join(p for p in parts if p)
        opts = {**_YTDLP_BASE_OPTS, "extract_flat": True, "playlist_items": "1-8"}

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch8:{query}", download=False) or {}

        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict) and e.get("id")]
        scored = [
            (score_candidate(e, track.title, track.artist, track.duration), i, e)
            for i, e in enumerate(entries)
        ]
        scored = [(sc, i, e) for sc, i, e in scored if sc >= 1.5]
        scored.sort(key=lambda x: (-x[0], x[1]))

        return [
            ClipCandidate(
                video_id=e["id"],
                title=e.get("title", ""),
                channel=e.get("channel") or e.get("uploader", ""),
                duration=float(e.get("duration") or 0),
                view_count=int(e.get("view_count") or 0),
                score=sc,
            )
            for sc, _, e in scored[:3]
        ]

    def _download_single(
        self, cand: ClipCandidate, track: TrackInfo, dest: Path | None
    ) -> VideoClipInfo:
        self._cache_dir.mkdir(parents=True, exist_ok=True)

        def progress_hook(d: dict[str, Any]) -> None:
            pass  # progress callback se necessário

        opts = {
            **_YTDLP_BASE_OPTS,
            "format": self._format,
            "outtmpl": str(self._cache_dir / "%(id)s.%(ext)s"),
            "windowsfilenames": True,
            "overwrites": True,
            "continuedl": False,
            "retries": 2,
            "fragment_retries": 2,
            "socket_timeout": 15,
            "progress_hooks": [progress_hook],
        }

        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(
                        f"https://www.youtube.com/watch?v={cand.video_id}", download=True
                    ) or {}
                break
            except yt_dlp.utils.DownloadError as e:
                last_exc = e
                if attempt < 2:
                    import time
                    time.sleep(0.4 + 0.4 * attempt)
                    continue
                raise

        if not info:
            raise last_exc or MediaNotFoundError("Videoclipe não encontrado")

        requested = (info.get("requested_downloads") or [{}])[0]
        filepath = requested.get("filepath")
        path = Path(filepath) if filepath else None

        if path is None or not path.is_file():
            for ext in (".mp4", ".webm", ".mkv"):
                p = self._cache_dir / f"{cand.video_id}{ext}"
                if p.is_file():
                    path = p
                    break

        if path is None or not path.is_file() or path.stat().st_size < 50_000:
            raise MediaNotFoundError("Videoclipe não encontrado")

        clip = VideoClipInfo(
            video_id=cand.video_id,
            path=path,
            width=int(info.get("width") or requested.get("width") or 0),
            height=int(info.get("height") or requested.get("height") or 0),
            title=info.get("title") or track.title,
            uploader=info.get("uploader") or info.get("channel") or track.artist,
            duration=float(info.get("duration") or 0.0),
            webpage_url=info.get("webpage_url") or f"https://www.youtube.com/watch?v={cand.video_id}",
            track_title=track.title,
            track_artist=track.artist,
            saved_at=__import__("time").time(),
        )

        # Prune cache
        self._prune_cache(keep=path)

        return clip

    def _prune_cache(self, keep: Path) -> None:
        """Mantém cache dentro do limite (1 GB)."""
        limit = self._settings.video_clip_cache_gb * 1024 * 1024 * 1024
        try:
            files = [
                p for p in self._cache_dir.iterdir()
                if p.is_file() and p.suffix.lower() in (".mp4", ".webm", ".mkv", ".part", ".ytdl")
            ]
        except OSError:
            return

        entries = []
        total = 0
        for f in files:
            try:
                st = f.stat()
                entries.append((st.st_mtime, st.st_size, f))
                total += st.st_size
            except OSError:
                continue

        if total > limit:
            entries.sort()
            for _, size, f in entries:
                if total <= limit:
                    break
                if f == keep:
                    continue
                try:
                    f.unlink()
                    total -= size
                except OSError:
                    pass


# ---------- Instâncias singleton ----------

_audio_resolver: YouTubeAudioResolver | None = None
_video_downloader: YouTubeVideoDownloader | None = None


def get_audio_resolver() -> YouTubeAudioResolver:
    global _audio_resolver
    if _audio_resolver is None:
        _audio_resolver = YouTubeAudioResolver()
    return _audio_resolver


def get_video_downloader() -> YouTubeVideoDownloader:
    global _video_downloader
    if _video_downloader is None:
        _video_downloader = YouTubeVideoDownloader()
    return _video_downloader
