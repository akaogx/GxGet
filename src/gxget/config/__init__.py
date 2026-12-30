"""Configuração tipada do GxGet usando Pydantic Settings."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Configurações principais da aplicação."""

    model_config = SettingsConfigDict(
        env_prefix="GXGET_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    app_name: str = "GxGet"
    version: str = "1.3.3"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Diretórios (resolvidos em runtime)
    data_dir: Path | None = None
    photo_dir: Path | None = None
    video_cache_dir: Path | None = None
    pinterest_dir: Path | None = None
    tiktok_dir: Path | None = None

    # Spotify
    spotify_client_id: str | None = None
    spotify_client_secret: str | None = None

    # yt-dlp / YouTube
    ytdlp_format: str = "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio"
    ytdlp_socket_timeout: int = 20
    youtube_include_dash_manifest: bool = False
    youtube_include_hls_manifest: bool = False

    # Pinterest
    pinterest_videos: bool = True
    pinterest_max_items: int = 60
    pinterest_max_mb: int = 450

    # TikTok
    tiktok_max_items: int = 10
    tiktok_max_mb: int = 300
    tiktok_max_resolution: int = 1080

    # Videoclipe
    video_clip_enabled: bool = False
    video_clip_fps: int = 60
    video_clip_cache_gb: int = 1

    # Equalizer APO (boost > 100%)
    boost_enabled: bool = False
    boost_max_db: float = 6.0

    # Auto-updater
    updater_repo: str = "akaogx/GxGet"
    updater_check_interval_hours: int = 6

    # UI
    window_opacity: float = 1.0
    window_topmost: bool = True
    window_width: int = 300
    motion_enabled: bool = True
    glow_enabled: bool = True
    local_player: bool = True

    @field_validator("data_dir", "photo_dir", "video_cache_dir", "pinterest_dir", "tiktok_dir", mode="before")
    @classmethod
    def _resolve_path(cls, v: str | Path | None) -> Path | None:
        if v is None:
            return None
        return Path(v).expanduser().resolve()

    def get_data_dir(self) -> Path:
        """Resolve diretório de dados (%APPDATA%/GxGet por padrão)."""
        if self.data_dir:
            return self.data_dir
        import os
        base = Path(os.getenv("APPDATA") or Path.home())
        return base / "GxGet"

    def get_photo_dir(self) -> Path:
        if self.photo_dir:
            return self.photo_dir
        return self.get_data_dir() / "fotos"

    def get_video_cache_dir(self) -> Path:
        if self.video_cache_dir:
            return self.video_cache_dir
        return self.get_data_dir() / "videoclipes"

    def get_pinterest_dir(self) -> Path:
        if self.pinterest_dir:
            return self.pinterest_dir
        return self.get_data_dir() / "pinterest"

    def get_tiktok_dir(self) -> Path:
        if self.tiktok_dir:
            return self.tiktok_dir
        return self.get_data_dir() / "tiktok"


_settings: AppSettings | None = None


def get_settings() -> AppSettings:
    """Retorna instância singleton de configurações."""
    global _settings
    if _settings is None:
        _settings = AppSettings()
    return _settings


def reload_settings() -> AppSettings:
    """Força recarregamento das configurações."""
    global _settings
    _settings = AppSettings()
    return _settings
