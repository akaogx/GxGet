"""Backend Spotify - leitura/control via SMTC (System Media Transport Controls)."""
from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, replace

from gxget.config import get_settings
from gxget.core import (
    PlaybackState,
    RepeatMode,
    SpotifyError,
)

try:
    import winsdk.windows.media.control as wmc
    import winsdk.windows.storage.streams as wss
    WINRT_AVAILABLE = True
except ImportError:
    WINRT_AVAILABLE = False


# ---------- Estado interno ----------

@dataclass(slots=True, frozen=True)
class SpotifyTrackState:
    """Estado da faixa no Spotify."""
    available: bool
    playing: bool
    title: str
    artist: str
    position: float
    duration: float
    cover_url: str = ""
    volume: int = -1
    muted: bool = False
    repeat_mode: RepeatMode = RepeatMode.OFF


class SpotifyBackendImpl:
    """
    Backend Spotify usando SMTC (Windows 10+).
    Lê estado de TODOS os dispositivos de saída ativos.
    """

    def __init__(self) -> None:
        if not WINRT_AVAILABLE:
            raise SpotifyError("winsdk não disponível (Windows 10+ necessário)")

        self._settings = get_settings()
        self._manager: wmc.GlobalSystemMediaTransportControlsSessionManager | None = None
        self._session: wmc.GlobalSystemMediaTransportControlsSession | None = None
        self._last_state = SpotifyTrackState(
            available=False, playing=False, title="", artist="",
            position=0.0, duration=0.0
        )
        self._state_lock = asyncio.Lock()
        self._poll_task: asyncio.Task | None = None
        self._running = False

    async def initialize(self) -> None:
        """Inicializa gerenciador SMTC."""
        self._manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
        self._running = True
        self._poll_task = asyncio.create_task(self._poll_loop())

    async def close(self) -> None:
        self._running = False
        if self._poll_task:
            self._poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poll_task

    # ---------- API pública ----------

    async def get_state(self) -> PlaybackState:
        """Retorna estado atual do Spotify."""
        async with self._state_lock:
            return self._to_playback_state(self._last_state)

    async def play_track(self, track_uri: str) -> None:
        """Abre faixa no app Spotify (spotify:track:...)."""
        import os
        try:
            if track_uri.startswith("spotify:"):
                os.startfile(track_uri)  # type: ignore[attr-defined]
            else:
                raise ValueError("URI deve ser spotify:track:...")
        except Exception as e:
            raise SpotifyError(f"Falha ao abrir no Spotify: {e}") from e

    async def control(self, action: str) -> None:
        """Controla reprodução: play, pause, next, prev, volume, mute, repeat."""
        if not self._session:
            return

        try:
            if action == "play":
                await self._session.try_play_async()
            elif action == "pause":
                await self._session.try_pause_async()
            elif action == "next":
                await self._session.try_skip_next_async()
            elif action == "prev":
                await self._session.try_skip_previous_async()
            elif action == "volume_up":
                await self._adjust_volume(5)
            elif action == "volume_down":
                await self._adjust_volume(-5)
            elif action == "mute":
                await self._toggle_mute()
            elif action.startswith("volume_"):
                level = int(action.split("_")[1])
                await self._set_volume(level)
            elif action == "repeat":
                await self._cycle_repeat()
        except Exception as e:
            raise SpotifyError(f"Falha no controle: {e}") from e

    async def seek(self, seconds: float) -> None:
        if not self._session:
            return
        try:
            from winsdk.windows.foundation import TimeSpan
            ts = TimeSpan(int(seconds * 10_000_000))  # 100ns units
            await self._session.try_change_playback_position_async(ts)
        except Exception:
            pass

    async def set_repeat(self, mode: RepeatMode) -> None:
        """SMTC não expõe repeat mode diretamente; mantemos local."""
        async with self._state_lock:
            self._last_state = replace(self._last_state, repeat_mode=mode)

    # ---------- Interno ----------

    async def _poll_loop(self) -> None:
        """Poll contínuo do estado do Spotify."""
        while self._running:
            with contextlib.suppress(Exception):
                await self._update_state()
            await asyncio.sleep(0.25)  # 4 Hz

    async def _update_state(self) -> None:
        """Atualiza estado lendo de todas as sessões ativas."""
        if not self._manager:
            return

        sessions = self._manager.get_sessions()
        spotify_session = None

        for session in sessions:
            try:
                src_id = session.source_app_user_model_id
                if src_id and "spotify" in src_id.lower():
                    spotify_session = session
                    break
            except Exception:
                continue

        if not spotify_session:
            async with self._state_lock:
                if self._last_state.available:
                    self._last_state = SpotifyTrackState(
                        available=False, playing=False, title="", artist="",
                        position=0.0, duration=0.0
                    )
            return

        self._session = spotify_session

        try:
            pb_info = await spotify_session.try_get_media_properties_async()
            pb_state = spotify_session.get_playback_info()

            title = str(pb_info.title) if pb_info.title else ""
            artist = str(pb_info.artist) if pb_info.artist else ""
            has_duration = hasattr(pb_info, 'duration')
            if has_duration:
                duration_val = self._to_seconds(pb_info.playback_type, pb_info.duration)
            else:
                duration_val = 0.0
            duration = duration_val

            # Posição
            position = 0.0
            try:
                timeline = spotify_session.get_timeline_properties()
                if timeline and timeline.start_time:
                    position = timeline.start_time / 10_000_000  # 100ns -> seconds
            except Exception:
                pass

            # Volume (via SMTC não dá volume do app, usamos fallback)
            volume = -1
            muted = False

            playing_status = wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
            playing = pb_state.playback_status == playing_status
            new_state = SpotifyTrackState(
                available=bool(title),
                playing=playing,
                title=title,
                artist=artist,
                position=position,
                duration=duration,
                volume=volume,
                muted=muted,
                repeat_mode=self._last_state.repeat_mode,
            )

            async with self._state_lock:
                self._last_state = new_state

        except Exception:
            pass

    def _to_playback_state(self, state: SpotifyTrackState) -> PlaybackState:
        return PlaybackState(
            available=state.available,
            playing=state.playing,
            title=state.title,
            artist=state.artist,
            position=state.position,
            duration=state.duration,
            cover=b"",  # capa baixada separadamente
            volume=state.volume if state.volume >= 0 else 85,
            muted=state.muted,
            repeat_mode=state.repeat_mode,
            can_repeat=True,
        )

    def _to_seconds(self, playback_type: object, duration: object) -> float:
        try:
            if hasattr(duration, 'duration'):
                return duration.duration / 10_000_000  # type: ignore[attr-defined]
            return float(duration) / 10_000_000 if duration else 0.0  # type: ignore[return-value]
        except Exception:
            return 0.0

    async def _adjust_volume(self, delta: int) -> None:
        # Volume via SMTC não é exposto por app individual
        pass

    async def _toggle_mute(self) -> None:
        pass

    async def _set_volume(self, level: int) -> None:
        pass

    async def _cycle_repeat(self) -> None:
        async with self._state_lock:
            mode_map = {
                RepeatMode.OFF: RepeatMode.TRACK,
                RepeatMode.TRACK: RepeatMode.ALL,
                RepeatMode.ALL: RepeatMode.OFF,
            }
            next_mode = mode_map.get(self._last_state.repeat_mode, RepeatMode.OFF)
            self._last_state = replace(self._last_state, repeat_mode=next_mode)


# ---------- Fallback para quando winsdk não disponível ----------

class NullSpotifyBackend:
    """Backend nulo para testes/ambientes sem winsdk."""

    async def initialize(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def get_state(self) -> PlaybackState:
        return PlaybackState()

    async def play_track(self, track_uri: str) -> None:
        raise SpotifyError("Spotify backend não disponível")

    async def control(self, action: str) -> None:
        pass

    async def seek(self, seconds: float) -> None:
        pass

    async def set_repeat(self, mode: RepeatMode) -> None:
        pass


# ---------- Factory ----------

_spotify_backend: SpotifyBackendImpl | NullSpotifyBackend | None = None


async def get_spotify_backend() -> SpotifyBackendImpl | NullSpotifyBackend:
    global _spotify_backend
    if _spotify_backend is None:
        if WINRT_AVAILABLE:
            _spotify_backend = SpotifyBackendImpl()
            await _spotify_backend.initialize()
        else:
            _spotify_backend = NullSpotifyBackend()
    return _spotify_backend


async def close_spotify_backend() -> None:
    global _spotify_backend
    if _spotify_backend and hasattr(_spotify_backend, 'close'):
        await _spotify_backend.close()
    _spotify_backend = None
