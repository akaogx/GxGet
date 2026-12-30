"""Serviço Pinterest - busca e download de pins."""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gxget.config import get_settings
from gxget.core import (
    MediaNotFoundError,
    NetworkError,
    PinterestError,
    PinterestPin,
)

# ---------- Config ----------

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
_PINTEREST_SEARCH = "https://www.pinterest.com/resource/BaseSearchResource/get/"
_DOWNLOAD_TIMEOUT = 20
_VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov")


@dataclass
class PinPage:
    """Página de resultados do Pinterest."""
    pins: list[dict[str, Any]]
    bookmarks: list[str]


class PinterestImageFetcher:
    """Busca e baixa imagens/vídeos do Pinterest."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._cache_dir = self._settings.get_pinterest_dir()
        self._session_cookies: dict[str, str] = {}
        self._csrf_token: str = ""
        self._lock = threading.Lock()

    async def search_pinterest(self, query: str, max_items: int | None = None) -> list[PinterestPin]:
        """Busca pins no Pinterest e retorna lista rankeada."""
        max_items = max_items or self._settings.pinterest_max_items
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._search_sync, query, max_items)

    def _search_sync(self, query: str, max_items: int) -> list[PinterestPin]:
        self._ensure_session()

        pins_data: list[dict[str, Any]] = []
        bookmarks: list[str] = [""]
        pages_fetched = 0

        while len(pins_data) < max_items and pages_fetched < 3 and bookmarks:
            bookmark = bookmarks[-1]
            page = self._fetch_page(query, bookmark)
            if not page or not page.pins:
                break

            for pin in page.pins:
                if pin.get("is_promoted"):
                    continue
                pins_data.append(pin)
                if len(pins_data) >= max_items:
                    break

            bookmarks = page.bookmarks or [""]
            pages_fetched += 1

        # Rankear por votos (repin_count)
        pins_data.sort(key=lambda p: p.get("repin_count", 0), reverse=True)
        pins_data = pins_data[:max_items]

        return [
            PinterestPin(
                key=pin["id"],
                urls=self._extract_urls(pin),
                kind="video" if pin.get("video") else "image",
                title=pin.get("title") or pin.get("description") or "",
                width=pin.get("images", {}).get("orig", {}).get("width", 0),
                height=pin.get("images", {}).get("orig", {}).get("height", 0),
            )
            for pin in pins_data
        ]

    def _ensure_session(self) -> None:
        """Obtém cookies/CSRF do Pinterest."""
        with self._lock:
            if self._session_cookies and self._csrf_token:
                return

            try:
                req = urllib.request.Request(
                    "https://www.pinterest.com/",
                    headers={"User-Agent": _UA},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    # Cookies vêm no header Set-Cookie
                    for header, value in resp.headers.items():
                        if header.lower() == "set-cookie":
                            for cookie in value.split(","):
                                if "=" in cookie:
                                    k, v = cookie.split("=", 1)[0].strip(), cookie.split("=", 1)[1].split(";")[0]
                                    self._session_cookies[k] = v

                # CSRF token geralmente está no HTML ou cookies
                self._csrf_token = self._session_cookies.get("csrftoken", "")

            except Exception as e:
                raise NetworkError(f"Falha ao obter sessão Pinterest: {e}") from e

    def _fetch_page(self, query: str, bookmark: str) -> PinPage | None:
        """Busca uma página de resultados."""
        data = {
            "source_url": f"/search/pins/?q={urllib.parse.quote(query)}",
            "data": {
                "options": {
                    "query": query,
                    "scope": "pins",
                    "bookmarks": [bookmark] if bookmark else [],
                    "page_size": 25,
                },
                "context": {},
            },
            "_": int(time.time() * 1000),
        }

        headers = {
            "User-Agent": _UA,
            "Content-Type": "application/json",
            "X-CSRFToken": self._csrf_token,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"https://www.pinterest.com/search/pins/?q={urllib.parse.quote(query)}",
        }

        cookie_header = "; ".join(f"{k}={v}" for k, v in self._session_cookies.items())
        if cookie_header:
            headers["Cookie"] = cookie_header

        req = urllib.request.Request(
            _PINTEREST_SEARCH,
            data=json.dumps(data).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                result = json.loads(resp.read().decode("utf-8"))

            resource = result.get("resource_response", {})
            pins = resource.get("data", [])
            bookmarks = resource.get("bookmark", [""])

            return PinPage(pins=pins, bookmarks=bookmarks if isinstance(bookmarks, list) else [bookmarks])

        except Exception as e:
            raise PinterestError(f"Erro na busca Pinterest: {e}") from e

    def _extract_urls(self, pin: dict[str, Any]) -> list[str]:
        """Extrai URLs de mídia do pin (qualidade máxima)."""
        urls: list[str] = []
        images = pin.get("images", {})

        # Ordem de preferência: orig > 736x > 474x > 236x
        for key in ("orig", "736x", "474x", "236x"):
            img = images.get(key)
            if img and img.get("url"):
                urls.append(img["url"])

        # Vídeos
        if pin.get("video"):
            video = pin["video"]
            for key in ("video_quality_1080p", "video_quality_720p", "video_quality_480p", "hls"):
                v = video.get(key)
                if v and v.get("url"):
                    urls.append(v["url"])

        return urls


    async def fetch_cover(self, url: str) -> bytes:
        """Baixa imagem/capa de URL."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._download_image_sync, url)

    def _download_image_sync(self, url: str) -> bytes:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": _UA,
                "Referer": "https://www.pinterest.com/",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=_DOWNLOAD_TIMEOUT) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if ctype.startswith("text/") or "json" in ctype:
                    raise MediaNotFoundError("URL não é imagem válida")
                data = resp.read(5 * 1024 * 1024)  # max 5MB
                return data
        except Exception as e:
            raise NetworkError(f"Falha ao baixar imagem: {e}") from e


# ---------- Pin Downloader (para baixar mídia completa) ----------

class PinDownloader:
    """Baixa mídia completa de pins (fotos originais, vídeos)."""

    def __init__(self, fetcher: PinterestImageFetcher | None = None) -> None:
        self._fetcher = fetcher or PinterestImageFetcher()
        self._settings = get_settings()
        self._cache_dir = self._settings.get_pinterest_dir()

    async def download_pin(self, pin: PinterestPin) -> Path:
        """Baixa a melhor versão disponível do pin."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._download_sync, pin)

    def _download_sync(self, pin: PinterestPin) -> Path:
        self._cache_dir.mkdir(parents=True, exist_ok=True)

        if pin.kind == "video":
            return self._download_video(pin)

        stem = self._pin_stem(pin.key)
        dest = self._cache_dir / f"{stem}"

        for url in pin.urls:
            try:
                ext = self._guess_ext(url)
                target = dest.with_suffix(ext)

                req = urllib.request.Request(url, headers={
                    "User-Agent": _UA,
                    "Referer": "https://www.pinterest.com/",
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                })
                with urllib.request.urlopen(req, timeout=_DOWNLOAD_TIMEOUT) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if ctype.startswith("text/") or "json" in ctype:
                        continue
                    with open(target, "wb") as f:
                        f.write(resp.read())
                    return target

            except Exception:
                continue

        raise MediaNotFoundError("Não consegui baixar o pin")

    def _download_video(self, pin: PinterestPin) -> Path:
        import yt_dlp

        stem = self._pin_stem(pin.key)
        temp_tpl = str(self._cache_dir / f"{stem}.%(ext)s")

        opts = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestvideo[ext=mp4]/bestvideo/best",
            "outtmpl": temp_tpl,
            "nopart": True,
            "noplaylist": True,
            "cookies_from_browser": None,
        }

        for url in pin.urls:
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])

                for ext in _VIDEO_EXTS:
                    part = self._cache_dir / f"{stem}{ext}"
                    if part.is_file() and part.stat().st_size > 250:
                        target = self._cache_dir / f"{stem}{ext}"
                        if part != target:
                            part.rename(target)
                        return target
            except Exception:
                continue

        raise MediaNotFoundError("Não consegui baixar vídeo do pin")

    def _pin_stem(self, key: str) -> str:
        h = hashlib.sha1(key.encode()).hexdigest()[:12]
        return f"pin-{h}"

    def _guess_ext(self, url: str) -> str:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.lower()
        for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"):
            if ext in path:
                return ext
        return ".jpg"


# ---------- Instância singleton ----------

_image_fetcher: PinterestImageFetcher | None = None
_pin_downloader: PinDownloader | None = None


def get_image_fetcher() -> PinterestImageFetcher:
    global _image_fetcher
    if _image_fetcher is None:
        _image_fetcher = PinterestImageFetcher()
    return _image_fetcher


def get_pin_downloader() -> PinDownloader:
    global _pin_downloader
    if _pin_downloader is None:
        _pin_downloader = PinDownloader()
    return _pin_downloader
