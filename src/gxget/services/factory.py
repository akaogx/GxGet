"""Factory de serviços - injeção de dependência e mocks para testes."""
from __future__ import annotations

from gxget.services.pinterest import get_pin_downloader
from gxget.services.spotify import get_spotify_backend
from gxget.services.tiktok import get_tiktok_service
from gxget.services.youtube import get_audio_resolver, get_video_downloader


class ServiceFactory:
    """Fábrica de serviços - permite injeção de dependências e mocks em testes."""

    _audio_resolver = None
    _video_downloader = None
    _image_fetcher = None
    _pin_downloader = None
    _tiktok_service = None
    _spotify_backend = None

    @classmethod
    def get_audio_resolver(cls):
        if cls._audio_resolver is None:
            cls._audio_resolver = get_audio_resolver()
        return cls._audio_resolver

    @classmethod
    def get_video_downloader(cls):
        if cls._video_downloader is None:
            cls._video_downloader = get_video_downloader()
        return cls._video_downloader

    @classmethod
    def get_image_fetcher(cls):
        if cls._image_fetcher is None:
            from gxget.services.pinterest import PinterestImageFetcher
            cls._image_fetcher = PinterestImageFetcher()
        return cls._image_fetcher

    @classmethod
    def get_pin_downloader(cls):
        if cls._pin_downloader is None:
            cls._pin_downloader = get_pin_downloader()
        return cls._pin_downloader

    @classmethod
    def get_tiktok_service(cls):
        if cls._tiktok_service is None:
            cls._tiktok_service = get_tiktok_service()
        return cls._tiktok_service

    @classmethod
    async def get_spotify_backend(cls):
        if cls._spotify_backend is None:
            cls._spotify_backend = await get_spotify_backend()
        return cls._spotify_backend

    @classmethod
    def override(cls, **services) -> None:
        """Substitui serviços (para testes)."""
        for name, service in services.items():
            if hasattr(cls, f"_{name}"):
                setattr(cls, f"_{name}", service)

    @classmethod
    def reset(cls) -> None:
        """Reseta para implementações reais."""
        cls._audio_resolver = None
        cls._video_downloader = None
        cls._image_fetcher = None
        cls._pin_downloader = None
        cls._tiktok_service = None
        cls._spotify_backend = None
