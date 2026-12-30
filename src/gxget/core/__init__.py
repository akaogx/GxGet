"""Domínio central do GxGet - modelos puros sem I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, StrEnum
from pathlib import Path
from typing import Literal

from gxget.core.utils import (
    _norm,
    clean_title,
    score_candidate,
    track_key,
)


class MediaType(StrEnum):
    """Tipo de mídia suportada."""
    PHOTO = "photo"
    GIF = "gif"
    VIDEO = "video"
    AUDIO = "audio"


class PlaybackSource(StrEnum):
    """Fonte de reprodução de áudio."""
    SPOTIFY = "spotify"
    YOUTUBE = "youtube"
    SOUNDCLOUD = "soundcloud"
    LOCAL = "local"
    ITUNES = "itunes"


class RepeatMode(int, Enum):
    """Modo de repetição."""
    OFF = 0
    TRACK = 1
    ALL = 2


@dataclass(slots=True, frozen=True)
class TrackInfo:
    """Informações de uma faixa musical."""
    title: str
    artist: str
    duration: float = 0.0
    cover_url: str = ""
    source: PlaybackSource = PlaybackSource.LOCAL
    url: str = ""
    video_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", self.title.strip())
        object.__setattr__(self, "artist", self.artist.strip())


@dataclass(slots=True, frozen=True)
class PlaybackState:
    """Estado atual da reprodução."""
    available: bool = False
    playing: bool = False
    title: str = ""
    artist: str = ""
    position: float = 0.0
    duration: float = 0.0
    cover: bytes = b""
    volume: int = 85
    muted: bool = False
    repeat_mode: RepeatMode = RepeatMode.OFF
    can_repeat: bool = True


@dataclass(slots=True, frozen=True)
class PhotoItem:
    """Item de foto/GIF no slideshow."""
    path: Path
    name: str
    size: int
    modified: datetime
    framing: int = 100  # % (100 = preencher, <100 = afastar)
    motion: bool = True

    @property
    def is_gif(self) -> bool:
        return self.path.suffix.lower() == ".gif"

    @property
    def media_type(self) -> MediaType:
        if self.is_gif:
            return MediaType.GIF
        return MediaType.PHOTO


@dataclass(slots=True, frozen=True)
class VideoClipInfo:
    """Informações de um videoclipe em cache."""
    video_id: str
    path: Path
    width: int
    height: int
    title: str
    uploader: str
    duration: float
    webpage_url: str
    track_title: str
    track_artist: str
    saved_at: float

    @property
    def aspect_ratio(self) -> float:
        if self.height == 0:
            return 1.0
        return self.width / self.height


@dataclass(slots=True, frozen=True)
class PinterestPin:
    """Pin do Pinterest."""
    key: str
    urls: list[str]
    kind: Literal["image", "video"]
    title: str = ""
    width: int = 0
    height: int = 0

    @property
    def aspect_ratio(self) -> float:
        if self.height == 0:
            return 1.0
        return self.width / self.height


@dataclass(slots=True, frozen=True)
class TikTokVideo:
    """Vídeo do TikTok."""
    title: str
    author: str
    url: str
    video_id: str = ""

    @property
    def is_valid(self) -> bool:
        return bool(self.url and self.title)


@dataclass(slots=True)
class SearchResult:
    """Resultado de busca unificado."""
    tracks: list[TrackInfo] = field(default_factory=list)
    query: str = ""
    source: str = ""
    cached: bool = False


# Erros de domínio
class GxGetError(Exception):
    """Erro base do GxGet."""


class NetworkError(GxGetError):
    """Erro de rede/I/O externo."""


class MediaNotFoundError(GxGetError):
    """Mídia não encontrada."""


class PlaybackError(GxGetError):
    """Erro de reprodução."""


class ConfigError(GxGetError):
    """Erro de configuração."""


class YouTubeError(GxGetError):
    """Erro específico do YouTube/yt-dlp."""


class PinterestError(GxGetError):
    """Erro específico do Pinterest."""


class TikTokError(GxGetError):
    """Erro específico do TikTok."""


class SpotifyError(GxGetError):
    """Erro específico do Spotify."""
