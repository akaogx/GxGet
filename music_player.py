"""Busca e reprodução de músicas no GxGet.

A busca por texto procura no catálogo do Spotify (site aberto num navegador
headless, sem login) e o resultado escolhido toca no próprio app do Spotify
(link spotify:track:...), de onde o widget acompanha a reprodução. Se o
Spotify não estiver disponível, cai no iTunes/YouTube e toca no widget.

Opção "Player local" (ligada no menu): em vez de abrir o Spotify, o resultado
escolhido toca no player interno do widget (áudio resolvido no YouTube pelo
artista + título), separado do Spotify. Faixas com url spotify:... também são
aceitas aqui e viram essa busca de áudio.

Links colados na busca continuam funcionando:
- YouTube (vídeo, Shorts, playlist): o áudio vem do próprio vídeo; com o
  "Videoclipe / vídeo" ligado, o vídeo aparece no cartão junto com a música;
- SoundCloud (faixa ou playlist): o áudio vem do SoundCloud.

Nesses links os endereços de mídia são resolvidos na hora com o yt-dlp (nada
é baixado para tocar) e o som sai pelo QMediaPlayer do próprio widget.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    AUDIO_OK = True
except Exception:
    QAudioOutput = QMediaPlayer = None
    AUDIO_OK = False

from spotify_backend import TrackState

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# links que o GxGet toca diretamente (colados no campo de busca)
_YT_URL = re.compile(
    r"^https?://(?:(?:www|m|music)\.)?"
    r"(?:youtube\.com/(?:watch(?:\?|/)|shorts/|live/|embed/|playlist\?|v/)|youtu\.be/)", re.I)
_SC_URL = re.compile(r"^https?://(?:(?:www|m|on)\.)?soundcloud\.com/", re.I)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)


def link_source(text: str) -> str:
    """'youtube' ou 'soundcloud' quando o texto é um link desses serviços; senão ''."""
    raw = (text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return ""
    url = raw
    if not _SCHEME.match(url):
        if re.match(r"^(?:(?:www|m|music)\.)?(?:youtube\.com|youtu\.be)/", url, re.I):
            url = "https://" + url
        elif re.match(r"^(?:(?:www|m|on)\.)?soundcloud\.com/", url, re.I):
            url = "https://" + url
        else:
            return ""
    if _YT_URL.match(url):
        return "youtube"
    if _SC_URL.match(url):
        return "soundcloud"
    return ""


def normalize_link(text: str) -> str:
    raw = (text or "").strip()
    if raw and not _SCHEME.match(raw):
        return "https://" + raw
    return raw


def _url_like(text: str) -> bool:
    """Parece um endereço colado (ex.: https://site.com/...) e não uma busca."""
    raw = (text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    return bool(re.match(r"^(?:[a-z][a-z0-9+.-]*://|www\.|[\w-]+(?:\.[\w-]+)+/)", raw, re.I))


def _friendly_link_error(exc: BaseException) -> str:
    text = str(exc).lower()
    if any(m in text for m in ("unsupported url", "is not a valid url", "no video formats",
                               "incomplete youtube id", "truncated", "invalid url")):
        return "Esse link não é de um vídeo ou música"
    if any(m in text for m in ("private", "sign in", "login", "members-only",
                               "confirm your age", "age-restricted")):
        return "Esse link não está disponível sem login"
    if any(m in text for m in ("404", "not found", "unavailable", "removed", "does not exist")):
        return "Esse link não está mais disponível"
    if any(m in text for m in ("timed out", "timeout", "getaddrinfo", "urlopen error", "connection",
                               "network", "ssl", "proxy", "unable to download", "remote end closed")):
        return "Sem conexão para abrir esse link"
    return "Não consegui abrir esse link"


@dataclass(frozen=True)
class TrackResult:
    title: str
    artist: str
    duration: float = 0.0
    cover_url: str = ""
    video_id: str = ""
    source: str = "itunes"       # spotify | itunes | youtube | soundcloud
    url: str = ""                # spotify:track:<id> ou link do YouTube/SoundCloud


# ----- Spotify: busca no catálogo público pelo site (navegador headless) -----
_SPOTIFY_TRACK = re.compile(
    r'href="(?:/intl-[a-z-]+)?/track/([A-Za-z0-9]{22})"[^>]*>(.*?)</a>', re.I | re.S)
_SPOTIFY_ARTIST = re.compile(
    r'href="(?:/intl-[a-z-]+)?/artist/[A-Za-z0-9]{22}"[^>]*>(.*?)</a>', re.I | re.S)
_SPOTIFY_COVER = re.compile(r'src="(https://i\.scdn\.co/image/[A-Za-z0-9]+)"')


def _browser_candidates() -> list[str]:
    """Edge/Chrome instalados (usados em modo headless para ler a busca do Spotify)."""
    paths: list[str] = []
    if sys.platform == "win32":
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if not base:
                continue
            paths.append(os.path.join(base, r"Microsoft\Edge\Application\msedge.exe"))
            paths.append(os.path.join(base, r"Google\Chrome\Application\chrome.exe"))
    else:
        paths += ["/usr/bin/microsoft-edge", "/usr/bin/google-chrome", "/usr/bin/chromium",
                  "/usr/bin/chromium-browser"]
    out: list[str] = []
    for path in paths:
        if os.path.isfile(path) and path not in out:
            out.append(path)
    return out


def _html_text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment or "")).split())


def music_cover_url(url: str) -> str:
    """Capa em alta (640 px) a partir do endereço da capa no Spotify/iTunes/YouTube."""
    url = str(url or "").strip()
    if "i.scdn.co/image/" in url:
        # o final do id indica o tamanho: 00004851 = 64 px, 00001e02 = 300 px, 0000b273 = 640 px
        for small in ("ab67616d00004851", "ab67616d00001e02", "ab67616d0000e5eb"):
            if small in url:
                return url.replace(small, "ab67616d0000b273")
    return url


def parse_spotify_dom(dom: str, limit: int = 8) -> list[TrackResult]:
    """Extrai as faixas (título, artista, capa, id) do HTML da busca do Spotify."""
    out: list[TrackResult] = []
    if not dom:
        return out
    seen: set[str] = set()
    for match in _SPOTIFY_TRACK.finditer(dom):
        tid = match.group(1)
        if tid in seen:
            continue
        title = _html_text(match.group(2))
        if not title:
            continue
        tail = dom[match.end(): match.end() + 900]
        artist_match = _SPOTIFY_ARTIST.search(tail)
        artist = _html_text(artist_match.group(1)) if artist_match else ""
        head = dom[max(0, match.start() - 1500): match.start()]
        covers = _SPOTIFY_COVER.findall(head)
        cover = music_cover_url(covers[-1]) if covers else ""
        seen.add(tid)
        out.append(TrackResult(title=title, artist=artist, duration=0.0, cover_url=cover,
                               source="spotify", url=f"spotify:track:{tid}"))
        if len(out) >= limit:
            break
    return out


_SPOTIFY_LOCK = threading.Lock()  # um navegador headless por vez no perfil compartilhado
_SPOTIFY_BUDGETS = (3000, 7000)   # tempo "virtual" da página: o 1º já basta quase sempre
_SPOTIFY_BROWSER_FLAGS = (
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-sync", "--disable-default-apps",
    "--disable-background-networking", "--disable-component-update",
    "--disable-features=msEdgeSidebarV2,msEdgeCollections,msEdgeShopping,msEdgeDiscover",
    "--no-service-autorun", "--password-store=basic", "--disable-breakpad",
    "--metrics-recording-only", "--no-pings", "--disable-domain-reliability",
    "--disable-client-side-phishing-detection", "--disable-background-mode",
    "--disk-cache-size=20971520",
)


def _spotify_profile() -> str:
    """Perfil fixo do navegador headless no temp: as próximas buscas iniciam ~3 s mais rápido."""
    profile = os.path.join(tempfile.gettempdir(), "GxGet_navegador")
    os.makedirs(profile, exist_ok=True)
    return profile


def _search_spotify(query: str, limit: int = 8) -> list[TrackResult]:
    """Pesquisa faixas no Spotify pelo site público, sem login nem API key.

    Usa Edge/Chrome em modo headless com um perfil reaproveitado (início mais
    rápido); cada resultado vem com url spotify:track:<id>, que o app do
    Spotify toca. Se a página ainda não tiver carregado os resultados, repete
    uma vez com mais tempo de espera.
    """
    url = "https://open.spotify.com/search/" + urllib.parse.quote(query, safe="") + "/tracks"
    browsers = _browser_candidates()
    if not browsers:
        return []
    dom = ""
    with _SPOTIFY_LOCK:
        profile = _spotify_profile()
        for budget in _SPOTIFY_BUDGETS:
            for exe in browsers:
                cmd = [exe, *_SPOTIFY_BROWSER_FLAGS, "--user-data-dir=" + profile,
                       f"--virtual-time-budget={budget}", "--dump-dom", url]
                kwargs: dict = {"capture_output": True, "timeout": 40}
                if sys.platform == "win32":
                    kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                try:
                    done = subprocess.run(cmd, **kwargs)
                    dom = done.stdout.decode("utf-8", "replace")
                except Exception:
                    dom = ""
                results = parse_spotify_dom(dom, limit)
                if results:
                    return results
    return parse_spotify_dom(dom, limit)


def _search_itunes(query: str, limit: int = 6) -> list[TrackResult]:
    q = urllib.parse.urlencode({"term": query, "entity": "song", "limit": limit, "country": "BR"})
    req = urllib.request.Request(f"https://itunes.apple.com/search?{q}", headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=6) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    out: list[TrackResult] = []
    seen: set[tuple[str, str]] = set()
    for item in data.get("results", []):
        title = (item.get("trackName") or "").strip()
        artist = (item.get("artistName") or "").strip()
        if not title:
            continue
        key = (title.casefold(), artist.casefold())
        if key in seen:
            continue
        seen.add(key)
        cover = (item.get("artworkUrl100") or "").replace("100x100bb", "300x300bb")
        dur = float(item.get("trackTimeMillis") or 0) / 1000.0
        out.append(TrackResult(title=title, artist=artist, duration=dur, cover_url=cover, source="itunes"))
    return out


def _search_youtube(query: str, limit: int = 6) -> list[TrackResult]:
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True,
            "cookies_from_browser": None}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    out: list[TrackResult] = []
    for entry in (info or {}).get("entries") or []:
        vid = (entry.get("id") or "").strip()
        title = (entry.get("title") or "").strip()
        if not vid or not title:
            continue
        artist = (entry.get("uploader") or entry.get("channel") or "YouTube").strip()
        dur = float(entry.get("duration") or 0.0)
        thumbs = entry.get("thumbnails") or []
        cover = thumbs[-1].get("url", "") if thumbs else ""
        out.append(TrackResult(title=title, artist=artist, duration=dur, cover_url=cover,
                               video_id=vid, source="youtube"))
    return out


def _track_from_info(info: dict, kind: str, fallback_url: str) -> TrackResult | None:
    """Monta um TrackResult com os metadados que o yt-dlp leu de um link."""
    if not isinstance(info, dict):
        return None
    title = (info.get("title") or info.get("fulltitle") or "").strip()
    if not title:
        return None
    artist = (info.get("uploader") or info.get("channel") or info.get("creator") or "").strip()
    if not artist:
        artist = "YouTube" if kind == "youtube" else "SoundCloud"
    try:
        dur = float(info.get("duration") or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    cover = info.get("thumbnail") or ""
    if not cover:
        thumbs = info.get("thumbnails") or []
        if thumbs and isinstance(thumbs[-1], dict):
            cover = thumbs[-1].get("url", "")
    url = info.get("webpage_url") or info.get("original_url") or ""
    if not url and str(info.get("url") or "").startswith("http"):
        url = str(info.get("url"))
    vid = ""
    if kind == "youtube":
        vid = str(info.get("id") or "")
        if not vid and url:
            found = re.search(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([A-Za-z0-9_-]{11})", url)
            vid = found.group(1) if found else ""
        # entradas de playlist vêm "planas" (sem webpage_url): cada faixa aponta
        # para o próprio vídeo, e não para o link da playlist
        if vid and not re.search(r"[?&]v=" + re.escape(vid), url):
            url = f"https://www.youtube.com/watch?v={vid}"
    if not url:
        url = fallback_url
    return TrackResult(title=title, artist=artist, duration=dur, cover_url=cover,
                       video_id=vid, source=kind, url=url)


def _resolve_link(url: str, kind: str) -> list[TrackResult]:
    """Lê um link do YouTube ou SoundCloud (vídeo, faixa ou playlist) com o yt-dlp."""
    import yt_dlp

    class _Quiet:
        def debug(self, msg): pass
        def info(self, msg): pass
        def warning(self, msg): pass
        def error(self, msg): pass

    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 15,
            "playlistend": 12, "extract_flat": "in_playlist", "logger": _Quiet(),
            "cookies_from_browser": None}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(normalize_link(url), download=False) or {}
        entries = info.get("entries")
        out: list[TrackResult] = []
        if entries is not None:
            for entry in entries:
                # sets do SoundCloud vêm sem título no modo "flat": lê a faixa
                # individualmente para obter título, artista, capa e duração
                if (isinstance(entry, dict) and not (entry.get("title") or entry.get("fulltitle"))
                        and str(entry.get("url") or "").startswith("http")):
                    try:
                        full = ydl.extract_info(entry["url"], download=False)
                    except Exception:
                        full = None
                    if isinstance(full, dict):
                        entry = full
                track = _track_from_info(entry, kind, url)
                if track is not None:
                    out.append(track)
            return out
    track = _track_from_info(info, kind, url)
    return [track] if track is not None else []


class MusicSearcher(QObject):
    results_ready = Signal(int, list)
    failed = Signal(int, str)
    CACHE_TTL = 15 * 60  # segundos: resultados recentes voltam na hora

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._req_id = 0
        self._cache: dict[str, tuple[float, list[TrackResult]]] = {}
        self._inflight: dict[str, int] = {}
        self._lock = threading.Lock()

    @staticmethod
    @staticmethod
    def _key(query: str, use_youtube: bool = False) -> str:
        mode = "yt" if use_youtube else "sp"
        return f"{mode}:" + " ".join(str(query or "").split()).casefold()

    def cached(self, query: str, use_youtube: bool = False) -> list[TrackResult] | None:
        """Resultados recentes para o texto (sem nova busca), ou None."""
        hit = self._cache.get(self._key(query, use_youtube))
        if hit and time.time() - hit[0] < self.CACHE_TTL and hit[1]:
            return list(hit[1])
        return None

    def search(self, query: str, use_youtube: bool = False) -> int:
        self._req_id += 1
        req_id = self._req_id
        key = self._key(query, use_youtube)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self.CACHE_TTL and hit[1]:
            results = list(hit[1])
            QTimer.singleShot(0, lambda rid=req_id, res=results: self._deliver(rid, res))
            return req_id
        with self._lock:
            running = self._inflight.get(key)
            if running:
                self._req_id = running
                return running
            self._inflight[key] = req_id
        threading.Thread(target=self._worker, args=(req_id, query, use_youtube), daemon=True).start()
        return req_id

    def _deliver(self, req_id: int, results: list[TrackResult]) -> None:
        if req_id == self._req_id:
            self.results_ready.emit(req_id, results)

    def cancel(self) -> None:
        self._req_id += 1

    def _worker(self, req_id: int, query: str, use_youtube: bool = False) -> None:
        results: list[TrackResult] = []
        error = ""
        kind = link_source(query)
        if not kind and _url_like(query):
            self._finish_inflight(query, req_id, use_youtube)
            if req_id == self._req_id:
                self.failed.emit(req_id, "Esse link não é do YouTube nem do SoundCloud")
            return
        if kind:
            try:
                results = _resolve_link(query, kind)
            except Exception as exc:  # noqa: BLE001 - erro de rede/link vira aviso amigável
                error = _friendly_link_error(exc)
            if not results and not error:
                error = "Não encontrei nada nesse link"
        elif use_youtube:
            # Player local ligado: busca diretamente no YouTube
            try:
                results = _search_youtube(query, limit=8)
            except Exception as exc:
                if req_id == self._req_id:
                    self.failed.emit(req_id, f"Erro ao pesquisar no YouTube: {exc}")
                self._finish_inflight(query, req_id, use_youtube)
                return
        else:
            # Player local desligado: busca no catálogo do Spotify (toca no app do Spotify)
            try:
                results = _search_spotify(query, limit=8)
            except Exception:
                results = []
            if not results:
                try:
                    results = _search_itunes(query, limit=8)
                except Exception:
                    results = []
                if not results:
                    try:
                        results = _search_youtube(query, limit=8)
                    except Exception as exc:
                        if req_id == self._req_id:
                            self.failed.emit(req_id, f"Erro ao pesquisar: {exc}")
                        self._finish_inflight(query, req_id, use_youtube)
                        return
        self._finish_inflight(query, req_id, use_youtube)
        if results:
            self._cache[self._key(query, use_youtube)] = (time.time(), list(results))
        if req_id != self._req_id:
            return
        if not results:
            self.failed.emit(req_id, error or "Nenhuma música encontrada")
        else:
            self.results_ready.emit(req_id, results)

    def _finish_inflight(self, query: str, req_id: int, use_youtube: bool = False) -> None:
        key = self._key(query, use_youtube)
        with self._lock:
            if self._inflight.get(key) == req_id:
                self._inflight.pop(key, None)


class WidgetMusicPlayer(QObject):
    state_changed = Signal(object)   # TrackState
    resolved = Signal(int, str, bytes, float)  # req_id, stream_url, cover_bytes, duration
    resolve_failed = Signal(int, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.active = False
        self.queue: list[TrackResult] = []
        self.queue_index = -1
        self.repeat_mode = 0  # 0 = off, 1 = track, 2 = list
        self._volume = 85
        self._muted = False
        self._req_id = 0
        self._cover = b""
        self._duration = 0.0
        self._playing = False
        self._loading = False
        self._retries = 0

        self.player: QMediaPlayer | None = None
        self.audio: QAudioOutput | None = None
        if AUDIO_OK:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setVolume(self._volume / 100.0)
            self.player.setAudioOutput(self.audio)
            self.player.playbackStateChanged.connect(self._on_playback_state)
            self.player.mediaStatusChanged.connect(self._on_media_status)
            self.player.durationChanged.connect(self._on_duration)
            self.player.errorOccurred.connect(self._on_error)

        self.resolved.connect(self._on_resolved)
        self.resolve_failed.connect(self._on_resolve_failed)

        self._ticker = QTimer(self, interval=400, timeout=self._emit_state)

    @property
    def current_track(self) -> TrackResult | None:
        if 0 <= self.queue_index < len(self.queue):
            return self.queue[self.queue_index]
        return None

    def play_from_results(self, results: list[TrackResult], index: int) -> None:
        if not AUDIO_OK or self.player is None:
            self.resolve_failed.emit(self._req_id, "Player de áudio indisponível")
            return
        if not (0 <= index < len(results)):
            return
        self.queue = list(results)
        self.queue_index = index
        self.active = True
        self._retries = 0
        self._start_current()

    def _start_current(self) -> None:
        track = self.current_track
        if track is None or self.player is None:
            return
        self._req_id += 1
        req_id = self._req_id
        self._loading = True
        self._playing = False
        self._cover = b""
        self._duration = track.duration
        self.player.stop()
        self._emit_state()
        threading.Thread(target=self._resolve_worker, args=(req_id, track), daemon=True).start()

    def _resolve_worker(self, req_id: int, track: TrackResult) -> None:
        cover_bytes = b""
        if track.cover_url:
            try:
                req = urllib.request.Request(track.cover_url, headers={"User-Agent": _UA})
                with urllib.request.urlopen(req, timeout=6) as r:
                    cover_bytes = r.read()
            except Exception:
                cover_bytes = b""

        try:
            import yt_dlp

            # Preferir m4a/webm (containers que funcionam bem com streaming direto no Qt)
            # Evitar DASH manifests fragmentados que expiram ou não têm duration correta
            opts = {"quiet": True, "no_warnings": True,
                    "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio[ext=opus]/bestaudio",
                    "skip_download": True, "noplaylist": True, "socket_timeout": 20,
                    "cookies_from_browser": None,
                    "youtube_include_dash_manifest": False,
                    "youtube_include_hls_manifest": False}
            if track.url and not track.url.startswith("spotify:"):
                # link colado (YouTube/SoundCloud): toca o áudio desse próprio link
                target = normalize_link(track.url)
            elif track.video_id:
                target = f"https://www.youtube.com/watch?v={track.video_id}"
            else:
                # player local (inclusive faixas escolhidas no catálogo do Spotify):
                # procura o áudio no YouTube pelo artista + título
                query = " ".join(part for part in (track.artist.strip(), track.title.strip()) if part)
                target = f"ytsearch1:{query} official audio"
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target, download=False)
            entry = info["entries"][0] if "entries" in (info or {}) and info["entries"] else info
            stream_url = (entry or {}).get("url") or ""
            dur = float((entry or {}).get("duration") or track.duration or 0.0)
            if not stream_url:
                raise RuntimeError("Áudio não encontrado")
            if req_id == self._req_id:
                self.resolved.emit(req_id, stream_url, cover_bytes, dur)
        except Exception as exc:
            if req_id == self._req_id:
                if track.url:
                    self.resolve_failed.emit(req_id, _friendly_link_error(exc))
                else:
                    self.resolve_failed.emit(req_id, f"Não consegui tocar: {exc}")

    def _on_resolved(self, req_id: int, stream_url: str, cover_bytes: bytes, duration: float) -> None:
        if req_id != self._req_id or not self.active or self.player is None:
            return
        self._loading = False
        self._cover = cover_bytes
        if duration > 0:
            self._duration = duration
        self.player.setSource(QUrl(stream_url))
        self.player.play()
        self._playing = True
        self._ticker.start()
        self._emit_state()

    def _on_resolve_failed(self, req_id: int, _msg: str) -> None:
        if req_id != self._req_id:
            return
        self._loading = False
        self._playing = False
        self._emit_state()

    def play_pause(self) -> None:
        if not self.active or self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def next(self) -> None:
        if not self.active or not self.queue:
            return
        if self.queue_index + 1 < len(self.queue):
            self.queue_index += 1
            self._retries = 0
            self._start_current()
        elif self.repeat_mode == 2:
            self.queue_index = 0
            self._retries = 0
            self._start_current()

    def previous(self) -> None:
        if not self.active or not self.queue or self.player is None:
            return
        if self.player.position() > 3000:
            self.player.setPosition(0)
            self._emit_state()
        elif self.queue_index > 0:
            self.queue_index -= 1
            self._retries = 0
            self._start_current()
        elif self.repeat_mode == 2:
            self.queue_index = len(self.queue) - 1
            self._retries = 0
            self._start_current()
        else:
            self.player.setPosition(0)
            self._emit_state()

    def seek(self, seconds: float) -> None:
        if self.active and self.player is not None:
            self.player.setPosition(max(0, int(seconds * 1000)))
            self._emit_state()

    def set_volume(self, level: float) -> None:
        pct = round(max(0.0, min(1.0, level)) * 100)
        self._volume = pct
        self._muted = False
        if self.audio is not None:
            self.audio.setMuted(False)
            self.audio.setVolume(pct / 100.0)
        if self.active:
            self._emit_state()

    def toggle_mute(self) -> None:
        self._muted = not self._muted
        if self.audio is not None:
            self.audio.setMuted(self._muted)
        if self.active:
            self._emit_state()

    def set_repeat(self, mode: int) -> None:
        self.repeat_mode = mode % 3
        if self.active:
            self._emit_state()

    def stop(self) -> None:
        self._req_id += 1
        self.active = False
        self._loading = False
        self._playing = False
        self._ticker.stop()
        if self.player is not None:
            self.player.stop()

    def _on_playback_state(self, state) -> None:
        self._playing = (state == QMediaPlayer.PlaybackState.PlayingState)
        if self.active:
            self._emit_state()

    def _on_duration(self, ms: int) -> None:
        if ms > 0:
            self._duration = ms / 1000.0
            if self.active:
                self._emit_state()

    def _on_media_status(self, status) -> None:
        if not self.active or self.player is None:
            return
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.repeat_mode == 1:
                self.player.setPosition(0)
                self.player.play()
            elif self.queue_index + 1 < len(self.queue):
                self.next()
            elif self.repeat_mode == 2 and self.queue:
                self.queue_index = 0
                self._start_current()
            else:
                self._playing = False
                self._emit_state()

    def _on_error(self, _err, _msg: str) -> None:
        self._loading = False
        self._playing = False
        if self.active and self.current_track is not None and self._retries < 2:
            # o googlevideo às vezes devolve 403 numa URL recém-gerada: pede
            # outra URL ao yt-dlp e tenta de novo (no máximo 2 vezes por faixa)
            self._retries += 1
            QTimer.singleShot(350, self._retry_current)
            return
        if self.active:
            self._emit_state()

    def _retry_current(self) -> None:
        if (self.active and self.current_track is not None and self.player is not None
                and not self._loading and not self._playing):
            self._start_current()

    def _emit_state(self) -> None:
        if not self.active:
            return
        track = self.current_track
        if track is None:
            return
        pos = (self.player.position() / 1000.0) if self.player is not None else 0.0
        dur = self._duration or track.duration
        title = f"Carregando: {track.title}" if self._loading else track.title
        self.state_changed.emit(TrackState(
            available=True,
            playing=self._playing,
            title=title,
            artist=track.artist,
            position=min(pos, dur) if dur > 0 else pos,
            duration=dur,
            cover=self._cover,
            volume=self._volume,
            muted=self._muted,
            repeat_mode=self.repeat_mode,
            can_repeat=True,
        ))
