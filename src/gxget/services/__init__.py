"""Serviços de I/O externo - adaptadores para APIs e serviços."""
from __future__ import annotations

from gxget.core import (
    MediaNotFoundError,
    NetworkError,
    PinterestError,
    PinterestPin,
    PlaybackSource,
    SearchResult,
    SpotifyError,
    TikTokError,
    TikTokVideo,
    TrackInfo,
    VideoClipInfo,
    YouTubeError,
)

# Factory
from gxget.services.factory import ServiceFactory
from gxget.services.pinterest import (
    PinDownloader,
    PinterestImageFetcher,
    get_image_fetcher,
    get_pin_downloader,
)
from gxget.services.protocols import (
    AudioResolver,
    DownloadProgress,
    ImageFetcher,
    Protocol,
    ResolvedAudio,
    SpotifyBackend,
    TikTokService,
    VideoDownloader,
    dataclass,
)
from gxget.services.spotify import (
    NullSpotifyBackend,
    SpotifyBackendImpl,
    close_spotify_backend,
    get_spotify_backend,
)
from gxget.services.tiktok import (
    TikTokServiceImpl,
    get_tiktok_service,
)

# Re-export das classes principais dos submódulos
from gxget.services.youtube import (
    YouTubeAudioResolver,
    YouTubeVideoDownloader,
    get_audio_resolver,
    get_video_downloader,
)

__all__ = [
    # Core exports
    "MediaNotFoundError",
    "NetworkError",
    "PinterestPin",
    "PlaybackSource",
    "SearchResult",
    "TikTokVideo",
    "TrackInfo",
    "VideoClipInfo",
    "YouTubeError",
    "PinterestError",
    "TikTokError",
    "SpotifyError",
    # Protocols
    "AudioResolver",
    "VideoDownloader",
    "ImageFetcher",
    "TikTokService",
    "SpotifyBackend",
    "ResolvedAudio",
    "DownloadProgress",
    "Protocol",
    # Implementations
    "YouTubeAudioResolver",
    "YouTubeVideoDownloader",
    "get_audio_resolver",
    "get_video_downloader",
    "PinterestImageFetcher",
    "PinDownloader",
    "get_image_fetcher",
    "get_pin_downloader",
    "TikTokServiceImpl",
    "get_tiktok_service",
    "SpotifyBackendImpl",
    "NullSpotifyBackend",
    "get_spotify_backend",
    "close_spotify_backend",
    # Factory
    "ServiceFactory",
]


# ---------- Protocolos (Interfaces) ----------

class AudioResolver(Protocol):
    """Resolve URL de stream de áudio a partir de TrackInfo."""

    async def resolve(self, track: TrackInfo) -> str:
        """Retorna URL direta de stream de áudio."""


class VideoDownloader(Protocol):
    """Baixa vídeos/clipes."""

    async def download_video(self, url: str, dest: Path) -> Path:
        """Baixa vídeo e retorna caminho local."""

    async def download_clip(self, track: TrackInfo, dest: Path) -> VideoClipInfo:
        """Baixa videoclipe da faixa."""


class ImageFetcher(Protocol):
    """Busca e baixa imagens/capas."""

    async def fetch_cover(self, url: str) -> bytes:
        """Baixa imagem e retorna bytes."""

    async def search_pinterest(self, query: str, max_items: int) -> list[PinterestPin]:
        """Busca pins no Pinterest."""


class TikTokService(Protocol):
    """Serviço TikTok."""

    async def search(self, query: str) -> list[TikTokVideo]:
        """Busca vídeos no TikTok."""

    async def download(self, url: str, dest: Path) -> Path:
        """Baixa vídeo do TikTok."""


class SpotifyBackend(Protocol):
    """Backend do Spotify (leitura/control via SMTC)."""

    async def get_state(self) -> PlaybackSource | None:
        """Retorna estado atual se Spotify tocando."""

    async def play_track(self, track_uri: str) -> None:
        """Toca faixa no app Spotify."""

    async def control(self, action: str) -> None:
        """play, pause, next, prev, volume, etc."""


# ---------- Exceções de serviço ----------

class ServiceError(NetworkError):
    """Erro genérico de serviço externo."""


class YouTubeError(ServiceError):
    """Erro específico do YouTube/yt-dlp."""


class PinterestError(ServiceError):
    """Erro específico do Pinterest."""


class TikTokError(ServiceError):
    """Erro específico do TikTok."""


class SpotifyError(ServiceError):
    """Erro específico do Spotify."""


# ---------- DTOs para comunicação entre camadas ----------

@dataclass(slots=True, frozen=True)
class ResolvedAudio:
    """Áudio resolvido pronto para tocar."""
    stream_url: str
    duration: float
    cover_bytes: bytes


@dataclass(slots=True, frozen=True)
class DownloadProgress:
    """Progresso de download."""
    url: str
    downloaded: int
    total: int
    percent: float

    @property
    def is_complete(self) -> bool:
        return self.percent >= 100.0


# ---------- Factory para criar serviços reais ----------

class ServiceFactory:
    """Fábrica de serviços - permite injeção de dependências e mocks em testes."""

    _audio_resolver: AudioResolver | None = None
    _video_downloader: VideoDownloader | None = None
    _image_fetcher: ImageFetcher | None = None
    _tiktok_service: TikTokService | None = None
    _spotify_backend: SpotifyBackend | None = None

    @classmethod
    def get_audio_resolver(cls) -> AudioResolver:
        if cls._audio_resolver is None:
            from gxget.services.youtube import YouTubeAudioResolver
            cls._audio_resolver = YouTubeAudioResolver()
        return cls._audio_resolver

    @classmethod
    def get_video_downloader(cls) -> VideoDownloader:
        if cls._video_downloader is None:
            from gxget.services.youtube import YouTubeVideoDownloader
            cls._video_downloader = YouTubeVideoDownloader()
        return cls._video_downloader

    @classmethod
    def get_image_fetcher(cls) -> ImageFetcher:
        if cls._image_fetcher is None:
            from gxget.services.pinterest import PinterestImageFetcher
            cls._image_fetcher = PinterestImageFetcher()
        return cls._image_fetcher

    @classmethod
    def get_tiktok_service(cls) -> TikTokService:
        if cls._tiktok_service is None:
            from gxget.services.tiktok import TikTokServiceImpl
            cls._tiktok_service = TikTokServiceImpl()
        return cls._tiktok_service

    @classmethod
    def get_spotify_backend(cls) -> SpotifyBackend:
        if cls._spotify_backend is None:
            from gxget.services.spotify import SpotifyBackendImpl
            cls._spotify_backend = SpotifyBackendImpl()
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
        cls._tiktok_service = None
        cls._spotify_backend = None
