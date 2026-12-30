"""Integração com o Spotify desktop (Windows).

SMTC (winsdk) para faixa, capa, progresso e controles; pycaw para o volume
só do Spotify. Tudo roda numa thread própria para a interface nunca travar.
"""
from __future__ import annotations

import asyncio
import ctypes
import datetime as dt
import sys
import threading
import time
import traceback
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Signal

VK_NEXT, VK_PREV, VK_PLAY = 0xB0, 0xB1, 0xB3
VK_VOL_DOWN, VK_VOL_UP = 0xAE, 0xAF


@dataclass(frozen=True)
class TrackState:
    available: bool = False
    playing: bool = False
    title: str = ""
    artist: str = ""
    position: float = 0.0   # segundos, no instante da leitura
    duration: float = 0.0
    cover: bytes = b""
    volume: int = -1         # 0-100 do Spotify; -1 = indisponível
    muted: bool = False
    repeat_mode: int = 0     # 0 = desligado, 1 = repetir música, 2 = repetir tudo
    can_repeat: bool = False


def _media_key(vk: int) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


class SpotifyBackend(QObject):
    state_changed = Signal(object)      # TrackState
    volume_changed = Signal(int, bool)  # só no fallback do volume do sistema

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._stop = False
        self._manager = None
        self._wake: asyncio.Event | None = None
        self._cover_key: tuple[str, str] = ("", "")
        self._cover = b""
        self._cover_tries = 0
        self._last = TrackState()
        self._audio: list = []
        self._audio_at = 0.0
        self._target: float | None = None
        self.level: float | None = None  # pico de áudio do Spotify (0-1), lido pela interface
        self._meters: list = []
        self._thread = threading.Thread(target=self._run, name="spotify", daemon=True)

    # ---------- chamado pela interface ----------
    def start(self) -> None:
        self._thread.start()
        self._ready.wait(2)

    def stop(self) -> None:
        self._stop = True
        self._submit(self._nudge())

    def previous(self) -> None:
        self._submit(self._command("try_skip_previous_async", VK_PREV))

    def next(self) -> None:
        self._submit(self._command("try_skip_next_async", VK_NEXT))

    def play_pause(self) -> None:
        self._submit(self._command("try_toggle_play_pause_async", VK_PLAY))

    def pause(self) -> None:
        self._submit(self._command("try_pause_async", 0))

    def set_repeat(self, mode: int) -> None:
        self._submit(self._set_repeat(mode))

    def seek(self, seconds: float) -> None:
        self._submit(self._seek(seconds))

    def set_volume(self, level: float) -> None:
        # arrastando chegam muitos valores: só o último é aplicado
        pending, self._target = self._target is not None, min(1.0, max(0.0, level))
        if not pending:
            self._submit(self._apply_volume())

    def toggle_mute(self) -> None:
        self._submit(self._mute())

    def refresh(self) -> None:
        """Acorda a leitura do estado agora (sincronia imediata com o app do Spotify)."""
        self._submit(self._nudge())

    def system_volume(self, up: bool) -> None:
        _media_key(VK_VOL_UP if up else VK_VOL_DOWN)
        self.volume_changed.emit(-1, False)

    # ---------- thread própria ----------
    def _submit(self, coro) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        else:
            coro.close()

    def _run(self) -> None:
        sys.coinit_flags = 0  # COM multithread nesta thread (pycaw + WinRT)
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._poll())
        except Exception:
            traceback.print_exc()

    async def _nudge(self) -> None:
        if self._wake:
            self._wake.set()

    async def _poll(self) -> None:
        self._wake = asyncio.Event()
        self._ready.set()
        meter = asyncio.create_task(self._meter_loop())
        while not self._stop:
            try:
                state = await self._read()
            except Exception:
                self._manager = None
                state = TrackState()
            volume, muted = self._read_volume()
            state = replace(state, volume=volume, muted=muted)
            if state != self._last:
                self._last = state
                self.state_changed.emit(state)
            try:
                await asyncio.wait_for(self._wake.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
        meter.cancel()

    async def _meter_loop(self) -> None:
        while not self._stop:
            try:
                self.level = max((m.GetPeakValue() for m in self._meters), default=None)
            except Exception:
                self._meters, self.level = [], None
            await asyncio.sleep(0.03)

    async def _session(self):
        if self._manager is None:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
            )
            self._manager = await Manager.request_async()
        for session in self._manager.get_sessions():
            if "spotify" in session.source_app_user_model_id.lower():
                return session
        return None

    async def _read(self) -> TrackState:
        session = await self._session()
        if session is None:
            return TrackState()
        info = await session.try_get_media_properties_async()
        pb = session.get_playback_info()
        playing = int(pb.playback_status) == 4
        repeat_mode = 0
        can_repeat = False
        try:
            if pb.auto_repeat_mode is not None:
                repeat_mode = int(pb.auto_repeat_mode)
            can_repeat = bool(pb.controls.is_repeat_enabled)
        except Exception:
            pass

        position = duration = 0.0
        try:
            line = session.get_timeline_properties()
            position = line.position.total_seconds()
            duration = line.end_time.total_seconds()
            if playing and duration > 0:
                age = dt.datetime.now(dt.timezone.utc) - line.last_updated_time
                position += max(0.0, age.total_seconds())
            position = min(position, duration)
        except Exception:
            pass

        key = (info.title or "", info.artist or "")
        if key != self._cover_key:
            self._cover_key, self._cover, self._cover_tries = key, b"", 0
        if not self._cover and self._cover_tries < 6 and info.thumbnail:
            self._cover_tries += 1
            try:
                self._cover = await self._thumbnail(info.thumbnail)
            except Exception:
                pass
        return TrackState(True, playing, key[0], key[1], position, duration, self._cover,
                          repeat_mode=repeat_mode, can_repeat=can_repeat)

    @staticmethod
    async def _thumbnail(reference) -> bytes:
        from winsdk.windows.storage.streams import Buffer, DataReader, InputStreamOptions

        stream = await reference.open_read_async()
        size = int(stream.size)
        if not size:
            return b""
        buffer = Buffer(size)
        await stream.read_async(buffer, size, InputStreamOptions.READ_AHEAD)
        try:
            data = bytearray(buffer.length)
            DataReader.from_buffer(buffer).read_bytes(data)
            return bytes(data)
        except TypeError:
            return bytes(memoryview(buffer))

    async def _command(self, method: str, fallback_key: int) -> None:
        done = False
        try:
            session = await self._session()
            if session is not None:
                done = bool(await getattr(session, method)())
        except Exception:
            self._manager = None
        if not done and fallback_key:
            _media_key(fallback_key)
        # duas leituras: uma já (resposta rápida) e outra logo depois (app confirmou)
        await asyncio.sleep(0.04)
        await self._nudge()
        await asyncio.sleep(0.12)
        await self._nudge()

    async def _set_repeat(self, mode: int) -> None:
        try:
            from winsdk.windows.media import MediaPlaybackAutoRepeatMode

            session = await self._session()
            if session is not None:
                await session.try_change_auto_repeat_mode_async(MediaPlaybackAutoRepeatMode(mode))
        except Exception:
            self._manager = None
        await asyncio.sleep(0.04)
        await self._nudge()
        await asyncio.sleep(0.12)
        await self._nudge()

    async def _seek(self, seconds: float) -> None:
        try:
            session = await self._session()
            if session is not None:
                await session.try_change_playback_position_async(int(seconds * 10_000_000))
                self._last = replace(self._last, position=seconds)
        except Exception:
            self._manager = None
        await asyncio.sleep(0.06)
        await self._nudge()
        await asyncio.sleep(0.12)
        await self._nudge()

    def _volumes(self) -> list:
        """Controles de volume das sessões do Spotify (lista renovada a cada 3 s).

        Procura o Spotify em TODOS os dispositivos de saída ativos, começando
        pelo padrão: com fones, HDMI, caixas virtuais etc. o Spotify pode estar
        tocando num dispositivo diferente do padrão, e aí o volume não pode
        virar "indisponível" (—) no widget.
        """
        now = time.monotonic()
        if not self._audio or now - self._audio_at > 3:
            self._audio_at = now
            controls, meters = [], []
            try:
                from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
                from pycaw.api.audiopolicy import IAudioSessionControl2
                from pycaw.api.audioclient import ISimpleAudioVolume

                spotify = set()
                try:
                    import psutil

                    for proc in psutil.process_iter(["pid", "name"]):
                        if (proc.info.get("name") or "").lower() == "spotify.exe":
                            spotify.add(proc.info["pid"])
                except Exception:
                    pass

                managers = []
                default_id = ""
                try:
                    speakers = AudioUtilities.GetSpeakers()
                    default_id = getattr(speakers, "id", "") or ""
                    if speakers is not None:
                        managers.append(speakers.AudioSessionManager)
                except Exception:
                    pass
                try:
                    for dev in AudioUtilities.GetAllDevices():
                        if "Active" not in str(getattr(dev, "state", "")):
                            continue
                        if default_id and getattr(dev, "id", "") == default_id:
                            continue  # o padrão já está na frente
                        managers.append(dev.AudioSessionManager)
                except Exception:
                    pass

                found = []  # (não está tocando?, controle, medidor): sessões ativas primeiro
                for manager in managers:
                    if manager is None:
                        continue
                    try:
                        enum = manager.GetSessionEnumerator()
                        count = enum.GetCount()
                    except Exception:
                        continue
                    for i in range(count):
                        try:
                            ctl = enum.GetSession(i)
                            pid = ctl.QueryInterface(IAudioSessionControl2).GetProcessId()
                            if pid not in spotify:
                                continue
                            try:
                                idle = 0 if int(ctl.GetState()) == 1 else 1  # 1 = sessão ativa
                            except Exception:
                                idle = 0
                            found.append((idle, ctl.QueryInterface(ISimpleAudioVolume),
                                          ctl.QueryInterface(IAudioMeterInformation)))
                        except Exception:
                            continue
                found.sort(key=lambda item: item[0])
                controls = [item[1] for item in found]
                meters = [item[2] for item in found]
            except Exception:
                controls, meters = [], []
            self._audio, self._meters = controls, meters
        return self._audio

    def _read_volume(self) -> tuple[int, bool]:
        try:
            for control in self._volumes():
                return round(control.GetMasterVolume() * 100), bool(control.GetMute())
        except Exception:
            self._audio = []
        return -1, False

    async def _apply_volume(self) -> None:
        level, self._target = self._target, None
        if level is None:
            return
        try:
            for control in self._volumes():
                control.SetMasterVolume(level, None)
                control.SetMute(0, None)
        except Exception:
            self._audio = []
        await self._nudge()

    async def _mute(self) -> None:
        try:
            muted = self._read_volume()[1]
            for control in self._volumes():
                control.SetMute(0 if muted else 1, None)
        except Exception:
            self._audio = []
        await self._nudge()
