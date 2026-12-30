"""Serviço TikTok - busca e download de vídeos."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

from gxget.config import get_settings
from gxget.core import (
    MediaNotFoundError,
    NetworkError,
    TikTokError,
    TikTokVideo,
)

# ---------- Config ----------

_TIKTOK_URL_RE = re.compile(
    r"^https?://(?:(?:www|m|vm|vt)\.)?tiktok\.com/",
    re.I,
)

_TIKTOK_EMBED_RE = re.compile(
    r'<meta property="og:title" content="([^"]*)"',
    re.I,
)


@dataclass
class SearchResult:
    """Resultado de busca do TikTok."""
    videos: list[TikTokVideo]
    query: str


class TikTokServiceImpl:
    """Implementação do serviço TikTok via yt-dlp."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._cache_dir = self._settings.get_tiktok_dir()
        self._search_lock = threading.Lock()
        self._last_search: SearchResult | None = None
        self._search_query: str = ""

    def is_tiktok_url(self, url: str) -> bool:
        return bool(_TIKTOK_URL_RE.match(url))

    def normalize_url(self, url: str) -> str:
        if not url.startswith("http") and _TIKTOK_URL_RE.match("https://" + url):
            return "https://" + url
        return url

    async def search(self, query: str) -> list[TikTokVideo]:
        """Busca vídeos no TikTok (via yt-dlp search)."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._search_sync, query)

    def _search_sync(self, query: str) -> list[TikTokVideo]:
        with self._search_lock:
            if query == self._search_query and self._last_search:
                return self._last_search.videos

            opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": True,
                "skip_download": True,
                "playlistend": 12,
                "socket_timeout": 30,
                "cookies_from_browser": None,
            }

            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    search_query = f"ytsearch12:{query} site:tiktok.com"
                    info = ydl.extract_info(search_query, download=False) or {}

                entries = info.get("entries") or []
                videos = []

                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    vid = entry.get("id")
                    title = entry.get("title", "").strip()
                    if not vid or not title:
                        continue

                    # Limpa título do TikTok
                    clean_title = self._clean_title(title)

                    videos.append(TikTokVideo(
                        title=clean_title[:160],
                        author=entry.get("uploader") or entry.get("channel") or "TikTok",
                        url=f"https://www.tiktok.com/@{entry.get('channel','')}/video/{vid}",
                        video_id=vid,
                    ))

                self._last_search = SearchResult(videos=videos, query=query)
                self._search_query = query
                return videos

            except Exception as e:
                raise TikTokError(f"Erro na busca TikTok: {e}") from e

    def _clean_title(self, title: str) -> str:
        # Remove ruídos comuns do TikTok
        title = re.sub(r"#\w+", "", title)
        title = re.sub(r"@\w+", "", title)
        title = re.sub(r"\s+", " ", title).strip()
        return title[:160]

    async def download(self, url: str, dest: Path | None = None) -> Path:
        """Baixa vídeo do TikTok."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._download_sync, url, dest)

    def _download_sync(self, url: str, dest: Path | None) -> Path:
        self._cache_dir = get_settings().get_tiktok_dir()
        self._cache_dir.mkdir(parents=True, exist_ok=True)

        url = self.normalize_url(url)
        digest = hashlib.sha1(url.encode()).hexdigest()[:12]
        tid = threading.get_ident()

        existing = self._cache_dir / f"tt-{digest}.mp4"
        if existing.is_file() and existing.stat().st_size > 1000:
            return existing

        temp_tpl = str(self._cache_dir / f"tt-{digest}.{tid}.%(ext)s")

        opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestvideo[ext=mp4]/best[ext=mp4]/bestvideo/best",
            "outtmpl": temp_tpl,
            "nopart": True,
            "noplaylist": True,
            "socket_timeout": 20,
            "retries": 2,
            "cookies_from_browser": None,
        }

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])

            for ext in (".mp4", ".webm", ".mov", ".mkv"):
                part = self._cache_dir / f"tt-{digest}.{tid}{ext}"
                if part.is_file() and part.stat().st_size > 1000:
                    target = self._cache_dir / f"tt-{digest}{ext}"
                    if part != target:
                        part.rename(target)
                    return target

            # Cleanup
            for leftover in self._cache_dir.glob(f"tt-{digest}.{tid}.*"):
                with contextlib.suppress(OSError):
                    leftover.unlink()

            raise MediaNotFoundError("Não consegui baixar esse vídeo")

        except yt_dlp.utils.DownloadError as e:
            err = str(e).lower()
            if any(m in err for m in ("unsupported url", "is not a valid url", "no video formats")):
                raise MediaNotFoundError("Esse link não é de um vídeo do TikTok") from e
            if any(m in err for m in ("private", "login", "sign in", "age-restricted")):
                msg = "Esse vídeo do TikTok não está disponível sem login"
                raise MediaNotFoundError(msg) from e
            raise TikTokError(f"Erro ao baixar: {e}") from e
        except Exception as e:
            raise NetworkError(f"Falha no download: {e}") from e


# ---------- Instância singleton ----------

_tiktok_service: TikTokServiceImpl | None = None


def get_tiktok_service() -> TikTokServiceImpl:
    global _tiktok_service
    if _tiktok_service is None:
        _tiktok_service = TikTokServiceImpl()
    return _tiktok_service
