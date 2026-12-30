"""Protocolos (Interfaces) dos serviços - sem dependências de implementação."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gxget.core import (
    PinterestPin,
    TikTokVideo,
    TrackInfo,
    VideoClipInfo,
)

# ---------- Protocolos (Interfaces) ----------

class AudioResolver(Protocol):
    """Resolve URL de stream de áudio a partir de TrackInfo."""

    async def resolve(self, track: TrackInfo) -> tuple[str, float, bytes]:
        """Retorna (stream_url, duration, cover_bytes)."""
        ...


class VideoDownloader(Protocol):
    """Baixa vídeos/clipes."""

    async def download_video(self, url: str, dest: Path) -> Path:
        """Baixa vídeo e retorna caminho local."""
        ...

    async def download_clip(self, track: TrackInfo, dest: Path) -> VideoClipInfo:
        """Baixa videoclipe da faixa."""
        ...


class ImageFetcher(Protocol):
    """Busca e baixa imagens/capas."""

    async def fetch_cover(self, url: str) -> bytes:
        """Baixa imagem e retorna bytes."""
        ...

    async def search_pinterest(self, query: str, max_items: int) -> list[PinterestPin]:
        """Busca pins no Pinterest."""
        ...


class TikTokService(Protocol):
    """Serviço TikTok."""

    async def search(self, query: str) -> list[TikTokVideo]:
        """Busca vídeos no TikTok."""
        ...

    async def download(self, url: str, dest: Path) -> Path:
        """Baixa vídeo do TikTok."""
        ...


class SpotifyBackend(Protocol):
    """Backend do Spotify (leitura/control via SMTC)."""

    async def initialize(self) -> None:
        """Inicializa backend."""
        ...

    async def close(self) -> None:
        """Fecha backend."""
        ...

    async def get_state(self) -> PlaybackState:
        """Retorna estado atual do Spotify."""
        ...

    async def play_track(self, track_uri: str) -> None:
        """Abre faixa no app Spotify (spotify:track:...)."""
        ...

    async def control(self, action: str) -> None:
        """Controla reprodução: play, pause, next, prev, volume, mute, repeat."""
        ...

    async def seek(self, seconds: float) -> None:
        """Busca posição na faixa."""
        ...

    async def set_repeat(self, mode: RepeatMode) -> None:
        """Define modo de repetição."""
        ...


# ---------- DTOs ----------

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


# Forward refs para type hints
from gxget.core import PlaybackState, RepeatMode
