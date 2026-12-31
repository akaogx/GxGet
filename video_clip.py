"""Videoclipe do GxGet.

Procura o videoclipe oficial da música que está tocando no Spotify (YouTube,
via yt-dlp), guarda em cache na pasta do app e toca só o vídeo, sem som — a
música continua vindo do Spotify.

O download roda numa thread própria; o player usa o QtMultimedia (ffmpeg).
© 2026 Gx. Todos os direitos reservados.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage

try:  # QtMultimedia vem do pacote PySide6-Addons (incluído no instalador)
    from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
    MULTIMEDIA_OK = True
except Exception:  # instalação de desenvolvimento sem os Addons
    QMediaPlayer = QVideoSink = None
    MULTIMEDIA_OK = False

CACHE_LIMIT = 1024 * 1024 * 1024  # 1 GB de clipes em cache (os mais antigos saem)
VIDEO_EXTS = (".mp4", ".webm", ".mkv")

# formato: só o vídeo (o áudio vem do Spotify), na MAIOR resolução que o clipe
# tiver — 2160p/4K quando disponível, depois 1440p, 1080p... O FFmpeg que vem
# no QtMultimedia decodifica AV1, VP9 e H.264.
_FORMAT = "bestvideo/best"


# ---------------- texto / pontuação de resultados ----------------
def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def track_key(title: str, artist: str) -> str:
    return f"{_norm(artist)}|{_norm(title)}"


def clean_title(title: str) -> str:
    """Tira do título ruídos de versão (feat., remaster, official video…)."""
    text = title or ""
    bracket = re.compile(r"\s*[\(\[\{]([^\)\]\}]*)[\)\]\}]\s*")
    noise = re.compile(
        r"(?i)\b(official|video|v[ií]deo|music|m[úu]sica|clipe|videoclipe|lyrics?|"
        r"letra|legendado|legenda|audio|áudio|remaster|remastered|explicit|clean|"
        r"version|vers[ãa]o|mono|stereo|hd|4k|visualizer|ao vivo|live|acoustic|"
        r"ac[úu]stico|radio edit|single|album|bonus|feat|ft|with)\b")
    text = bracket.sub(lambda m: " " if noise.search(m.group(1)) else m.group(0), text)
    text = re.sub(
        r"(?i)\s+-\s+(?:remaster(?:ed)?(?:\s+\d{4})?|radio edit|single version|"
        r"album version|bonus track|ao vivo|live|acoustic|acústico)\s*$", "", text)
    return " ".join(text.split()).strip() or (title or "").strip()


_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|&|/|\bfeat\.?\b|\bft\.?\b|\bwith\b)\s*", re.I)
_STOP = {"the", "a", "an", "of", "and", "to", "in", "on", "my", "me", "i", "de",
         "da", "do", "dos", "das", "e", "o", "os", "as", "em", "para"}
_BAD_MARKERS = (
    "lyrics", "lyric video", "letra", "legendado", "legenda", "audio", "áudio",
    "topic", "auto generated", "cover", "covers", "live", "ao vivo", "remix",
    "sped up", "speed up", "slowed", "reverb", "nightcore", "karaoke",
    "instrumental", "tutorial", "reaction", "react", "gameplay", "8d",
    "bass boosted", "mashup", "full album", "playlist", "behind the scenes",
    "making of", "interview", "trailer", "teaser", "shorts", "short version",
)
_GOOD_STRONG = ("official music video", "official video", "clipe oficial",
                "videoclipe oficial", "video oficial", "vídeo oficial",
                "official 4k video", "official hd video", "official 4k remaster")
_GOOD_WEAK = ("official", "videoclipe", "clipe", "music video")


def score_candidate(entry: dict, title: str, artist: str, spotify_duration: float = 0.0) -> float:
    """Nota um resultado do YouTube (quanto maior, mais provável ser o clipe certo)."""
    name = _norm(entry.get("title") or "")
    chan = _norm(entry.get("channel") or entry.get("uploader") or "")
    if not name:
        return -99.0
    try:
        dur = float(entry.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    try:
        views = float(entry.get("view_count") or 0)
    except (TypeError, ValueError):
        views = 0.0

    first_artist = _ARTIST_SPLIT.split(artist or "", maxsplit=1)[0]
    a_tokens = [t for t in _norm(first_artist).split() if t not in _STOP] or \
        _norm(first_artist).split() or ["?"]
    t_clean = clean_title(title)
    t_tokens = [t for t in _norm(t_clean).split() if t not in _STOP] or \
        _norm(t_clean).split() or ["?"]
    name_tokens, chan_tokens = set(name.split()), set(chan.split())

    score = 0.0
    # artista no título e/ou no canal
    a_name = sum(1 for t in a_tokens if t in name_tokens) / len(a_tokens)
    a_chan = sum(1 for t in a_tokens if t in chan_tokens) / len(a_tokens)
    score += 2.5 * a_name + 3.0 * a_chan
    if a_name >= 1.0:
        score += 1.5
    # título da música
    t_frac = sum(1 for t in t_tokens if t in name_tokens) / len(t_tokens)
    if _norm(t_clean) and _norm(t_clean) in name:
        score += 2.0
    score += 3.0 * t_frac
    if t_frac < 0.34:
        score -= 5.0  # é outra música
    # oficial / clipe
    if any(g in name for g in _GOOD_STRONG):
        score += 2.6
    elif any(g in name for g in _GOOD_WEAK):
        score += 1.0
    if "official" in chan or (chan_tokens & set(a_tokens)):
        score += 0.9
    # canal "Topic" é arte estática/áudio, não videoclipe
    if chan.endswith("topic") or " topic" in chan:
        score -= 5.0
    # letras, cover, live, remix…
    bad = 0
    for marker in _BAD_MARKERS:
        if re.search(rf"(?<![a-z0-9]){re.escape(marker)}(?![a-z0-9])", name):
            bad += 1
    if bad:
        score -= 3.2 * min(bad, 2)
    # duração parecida com a da música (clipes costumam ter intro/outro)
    if dur > 0 and spotify_duration > 0:
        diff = dur - spotify_duration
        if -15 <= diff <= 45:
            score += 2.0
        elif -40 <= diff <= 95:
            score += 1.2
        elif diff < -40:
            score -= 2.5
        elif diff > 150:
            score -= 1.0
    # popularidade só como desempate
    if views > 0:
        score += min(1.6, math.log10(views) / 6.0)
    return score


# ---------------- yt-dlp ----------------
class _QuietLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


class _Stale(Exception):
    """O pedido ficou velho (mudou a música ou o usuário desligou o videoclipe)."""


class _NotFound(Exception):
    pass


def _friendly_error(exc: BaseException) -> str:
    text = str(exc).lower()
    if any(m in text for m in (
            "urlopen error", "getaddrinfo", "timed out", "timeout", "name or service not known",
            "temporary failure in name resolution", "connection reset", "connection refused",
            "network is unreachable", "ssl", "proxyerror", "unable to download webpage",
            "unable to download api page", "http error 5", "remote end closed")):
        return "Sem conexão para buscar o videoclipe"
    if "sign in to confirm" in text or "not a bot" in text:
        return "O YouTube pediu confirmação; tente de novo"
    return "Videoclipe não encontrado"


class ClipResolver(QObject):
    """Busca e baixa (em segundo plano) o videoclipe de uma música."""

    resolved = Signal(int, str, object)   # pedido, chave da música, dados do clipe
    failed = Signal(int, str, str)        # pedido, chave, mensagem amigável
    progress = Signal(int, float)         # pedido, % baixado (0–100)

    def __init__(self, cache_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.cache_dir = Path(cache_dir)
        self._index_path = self.cache_dir / "index.json"
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._pending: tuple | None = None
        self._req = 0
        self._closed = False
        self._thread: threading.Thread | None = None
        self._index = self._load_index()
        self._last_progress = 0.0

    # ----- API da interface (thread principal) -----
    def request(self, key: str, title: str, artist: str, duration: float = 0.0,
                video_id: str = "") -> int:
        """Pede o clipe da música.

        `video_id` (opcional): quando a música está tocando direto de um link
        do YouTube, baixa exatamente aquele vídeo, sem procurar por título.
        """
        cached = self._lookup(key)
        with self._cond:
            self._req += 1
            req = self._req
            self._pending = None if cached is not None else (
                req, key, title or "", artist or "", float(duration or 0.0),
                str(video_id or ""))
            if cached is None and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._worker, name="mxwidget-video", daemon=True)
                self._thread.start()
            self._cond.notify()
        if cached is not None:
            # assíncrono: o widget ainda vai guardar o id do pedido ao voltar de request()
            QTimer.singleShot(0, lambda: self._emit_resolved(req, key, cached))
        return req

    def cancel(self) -> None:
        with self._cond:
            self._req += 1
            self._pending = None
            self._cond.notify()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._req += 1
            self._pending = None
            self._cond.notify()

    def invalidate(self, key: str, video_id: str = "") -> None:
        """Esquece um clipe em cache (ex.: o arquivo não tocou)."""
        with self._lock:
            entry = self._index["tracks"].pop(key, None)
            self._save_index_locked()
            if entry and entry.get("path"):
                path = Path(entry["path"])
                still = any(t.get("path") == str(path) for t in self._index["tracks"].values())
                if not still:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass

    # ----- cache / índice -----
    def _load_index(self) -> dict:
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("tracks"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"tracks": {}}

    def _save_index_locked(self) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temp = self._index_path.with_suffix(".tmp")
            temp.write_text(json.dumps(self._index, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self._index_path)
        except OSError:
            pass

    def _lookup(self, key: str) -> dict | None:
        with self._lock:
            entry = self._index["tracks"].get(key)
            if not entry:
                return None
            path = entry.get("path")
            if not path or not Path(path).is_file():
                self._index["tracks"].pop(key, None)
                self._save_index_locked()
                return None
            if int(entry.get("height") or 0) <= 0:
                # clipe baixado por versão antiga (limitado a 720p): descarta
                # para baixar de novo na maior resolução que o clipe tiver
                self._index["tracks"].pop(key, None)
                self._save_index_locked()
                still = any(t.get("path") == path for t in self._index["tracks"].values())
                if not still:
                    try:
                        Path(path).unlink(missing_ok=True)
                    except OSError:
                        pass
                return None
            entry["last_used"] = time.time()
            self._save_index_locked()
            return dict(entry)

    def _emit_resolved(self, req: int, key: str, clip: dict) -> None:
        self.resolved.emit(req, key, clip)

    def _is_stale(self, req: int) -> bool:
        with self._cond:
            return self._closed or req != self._req

    def _emit_progress(self, req: int, pct: float) -> None:
        now = time.monotonic()
        if pct < 100.0 and now - self._last_progress < 0.12:
            return
        self._last_progress = now
        self.progress.emit(req, pct)

    # ----- thread de trabalho -----
    def _worker(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                job, self._pending = self._pending, None
            req, key, title, artist, duration, video_id = job
            if self._is_stale(req):
                continue
            try:
                self._resolve(req, key, title, artist, duration, video_id)
            except _Stale:
                self._cleanup_parts()
            except Exception as exc:  # noqa: BLE001 - erro de rede/yt-dlp vira aviso
                if self._is_stale(req):
                    self._cleanup_parts()
                    continue
                self.failed.emit(req, key, _friendly_error(exc))

    def _resolve(self, req: int, key: str, title: str, artist: str, duration: float,
                 video_id: str = "") -> None:
        try:
            import yt_dlp  # noqa: F401
        except Exception:
            self.failed.emit(req, key, "Componente de videoclipe não instalado")
            return
        if video_id:
            # link do YouTube colado: o vídeo é exatamente aquele
            candidates = [{"id": video_id}]
        else:
            candidates = self._search(req, title, artist, duration)
        if self._is_stale(req):
            return
        if not candidates:
            self.failed.emit(req, key, "Videoclipe não encontrado")
            return
        last_exc: BaseException | None = None
        for cand in candidates:
            if self._is_stale(req):
                return
            vid = cand.get("id")
            if not vid:
                continue
            try:
                clip = self._download(req, key, vid, title, artist)
            except _Stale:
                raise
            except Exception as exc:  # noqa: BLE001 - tenta o próximo candidato
                last_exc = exc
                continue
            if self._is_stale(req):
                return  # fica em cache para quando a música voltar
            self.resolved.emit(req, key, clip)
            return
        if last_exc is not None:
            self.failed.emit(req, key, _friendly_error(last_exc))
        else:
            self.failed.emit(req, key, "Videoclipe não encontrado")

    def _search(self, req: int, title: str, artist: str, spotify_duration: float) -> list[dict]:
        import yt_dlp
        query = " ".join(p for p in (artist.strip(), clean_title(title), "official video") if p)
        opts = {
            "quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True,
            "playlist_items": "1-8", "noplaylist": True, "logger": _QuietLogger(),
            "socket_timeout": 12, "retries": 2, "cachedir": False,
            "cookies_from_browser": None,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch8:{query}", download=False) or {}
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict) and e.get("id")]
        scored = [(score_candidate(e, title, artist, spotify_duration), i, e)
                  for i, e in enumerate(entries)]
        scored = [(sc, i, e) for sc, i, e in scored if sc >= 1.5]
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [e for _, _, e in scored[:3]]

    def _download(self, req: int, key: str, video_id: str, title: str, artist: str) -> dict:
        import yt_dlp
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        def hook(d):
            if self._is_stale(req):
                raise _Stale()
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                got = d.get("downloaded_bytes") or 0
                if total:
                    self._emit_progress(req, max(0.0, min(99.0, got * 100.0 / total)))
            elif status == "finished":
                self._emit_progress(req, 100.0)

        opts = {
            "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "logger": _QuietLogger(),
            "format": _FORMAT,
            "outtmpl": str(self.cache_dir / "%(id)s.%(ext)s"),
            "windowsfilenames": True, "overwrites": True, "continuedl": False,
            "retries": 2, "fragment_retries": 2, "socket_timeout": 15,
            "progress_hooks": [hook], "cachedir": False,
            "cookies_from_browser": None,
        }
        # o googlevideo às vezes devolve 403 no meio do download; cada tentativa
        # pede uma URL nova (o link expira/é recusado de vez em quando)
        info, last_exc = None, None
        for attempt in range(3):
            if self._is_stale(req):
                raise _Stale()
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True) or {}
                break
            except _Stale:
                raise
            except Exception as exc:  # noqa: BLE001 - tenta de novo com URL nova
                last_exc = exc
                info = None
                self._cleanup_parts()
                if self._is_stale(req):
                    raise _Stale()
                text = str(exc).lower()
                if attempt < 2 and any(m in text for m in (
                        "403", "forbidden", "unable to download video data", "timed out",
                        "connection reset", "http error 5")):
                    time.sleep(0.4 + 0.4 * attempt)
                    continue
                raise
        if info is None:
            raise last_exc or _NotFound("Videoclipe não encontrado")
        requested = (info.get("requested_downloads") or [{}])[0]
        filepath = requested.get("filepath")
        path = Path(filepath) if filepath else None
        if path is None or not path.is_file():
            path = None
            for ext in VIDEO_EXTS:
                cand = self.cache_dir / f"{video_id}{ext}"
                if cand.is_file():
                    path = cand
                    break
        if path is None or not path.is_file() or path.stat().st_size < 50_000:
            raise _NotFound("Videoclipe não encontrado")
        clip = {
            "video_id": video_id,
            "path": str(path),
            "width": int(info.get("width") or requested.get("width") or 0),
            "height": int(info.get("height") or requested.get("height") or 0),
            "title": info.get("title") or title,
            "uploader": info.get("uploader") or info.get("channel") or artist,
            "duration": float(info.get("duration") or 0.0),
            "webpage_url": info.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}",
            "track_title": title, "track_artist": artist,
            "saved_at": time.time(),
        }
        with self._lock:
            self._index["tracks"][key] = dict(clip, last_used=time.time())
            self._prune_locked(keep=str(path))
        return clip

    def _prune_locked(self, keep: str = "") -> None:
        """Mantém o cache dentro do limite, apagando os clipes mais antigos."""
        try:
            files = [p for p in self.cache_dir.iterdir()
                     if p.is_file() and p.suffix.lower() in VIDEO_EXTS + (".part", ".ytdl")]
        except OSError:
            files = []
        entries, total = [], 0
        for f in files:
            try:
                st = f.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, f))
            total += st.st_size
        if total > CACHE_LIMIT:
            entries.sort()
            for _, size, f in entries:
                if total <= CACHE_LIMIT:
                    break
                if str(f) == keep:
                    continue
                try:
                    f.unlink()
                    total -= size
                except OSError:
                    pass
        # tira do índice o que não existe mais no disco
        for k, v in list(self._index["tracks"].items()):
            p = v.get("path")
            if p and not Path(p).is_file():
                self._index["tracks"].pop(k, None)
        self._save_index_locked()

    def _cleanup_parts(self) -> None:
        try:
            for f in self.cache_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".part", ".ytdl"):
                    f.unlink(missing_ok=True)
        except OSError:
            pass


# ---------------- player (QtMultimedia) ----------------
class VideoPlayer(QObject):
    """Toca um arquivo de vídeo local, mudo, entregando os quadros como QImage."""

    frame_ready = Signal()
    loaded = Signal()
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.frame: QImage | None = None
        self.frame_no = 0              # muda a cada quadro novo (cache de pintura)
        self.loaded_ok = False
        # faixa útil do quadro (topo, base em fração): corta as tarjas pretas
        # de clipes em formato cinema (2.35:1) gravados dentro do 16:9
        self.frame_band: tuple[float, float] = (0.0, 1.0)
        self._band_votes: list[tuple[float, float]] = []
        self._source = ""
        self._accept_frames = False   # ignora quadros atrasados depois do clear()
        self._at_end = False
        self.max_fps = 60.0           # fluidez: quadros acima disso são descartados
        self._next_frame_at = 0.0
        self.speed = 1.0              # velocidade de reprodução (0,5x a 3x)
        self._player = None
        self._sink = None
        if MULTIMEDIA_OK:
            self._player = QMediaPlayer(self)
            self._sink = QVideoSink(self)
            self._player.setVideoSink(self._sink)
            self._sink.videoFrameChanged.connect(self._on_frame)
            self._player.mediaStatusChanged.connect(self._on_status)
            self._player.errorOccurred.connect(self._on_error)

    def _apply_speed(self) -> None:
        if self._player is None:
            return
        try:
            self._player.setPlaybackRate(self.speed)
        except Exception:
            pass

    def set_speed(self, rate: float) -> None:
        """Define a velocidade de reprodução do vídeo (ex.: 2.0 = 2x)."""
        try:
            value = float(rate)
        except (TypeError, ValueError):
            value = 1.0
        self.speed = max(0.25, min(4.0, value))
        self._apply_speed()

    def set_max_fps(self, fps: float) -> None:
        """Limita a fluidez do vídeo (30, 60, 120 ou 240 quadros por segundo)."""
        try:
            value = float(fps)
        except (TypeError, ValueError):
            value = 60.0
        self.max_fps = max(1.0, min(240.0, value))
        self._next_frame_at = 0.0

    def load(self, path: str, loop: bool = False) -> None:
        if self._player is None:
            return
        self.frame = None
        self.frame_no = 0
        self.frame_band = (0.0, 1.0)
        self._band_votes = []
        self._next_frame_at = 0.0
        self.loaded_ok = False
        self._at_end = False
        self._source = str(path)
        self._player.stop()
        self.set_loop(loop)
        self._player.setSource(QUrl.fromLocalFile(self._source))
        self._apply_speed()
        self._accept_frames = True
        self._player.play()  # começa a carregar; o widget sincroniza quando ficar pronto

    def set_loop(self, enabled: bool) -> None:
        if self._player is None:
            return
        try:
            loops = QMediaPlayer.Loops.Infinite if enabled else 1
            if self._player.loops() != loops:
                self._player.setLoops(loops)
        except Exception:
            pass

    def clear(self) -> None:
        if self._player is None:
            return
        self._source = ""
        self._accept_frames = False
        self._at_end = False
        self._next_frame_at = 0.0
        self.loaded_ok = False
        self.frame_band = (0.0, 1.0)
        self._band_votes = []
        self._player.stop()
        self.set_loop(False)
        self._player.setSource(QUrl())
        self.frame = None
        self.frame_no += 1

    def play(self) -> None:
        if self._player is not None:
            self._at_end = False
            self._apply_speed()
            self._player.play()

    def restart(self) -> None:
        """Recomeça o vídeo do início de forma contínua (sem pausar ou piscar preto)."""
        if self._player is None or not self._source:
            return
        self._at_end = False
        self._next_frame_at = 0.0
        self._apply_speed()
        self._player.setPosition(0)
        self._player.play()

    def pause(self) -> None:
        if self._player is not None:
            self._player.pause()

    def seek(self, seconds: float) -> None:
        if self._player is None:
            return
        self._at_end = False
        self._player.setPosition(int(max(0.0, float(seconds)) * 1000))

    def position(self) -> float:
        if self._player is None:
            return 0.0
        return max(0.0, self._player.position() / 1000.0)

    def duration(self) -> float:
        if self._player is None:
            return 0.0
        return max(0.0, self._player.duration() / 1000.0)

    def is_playing(self) -> bool:
        return (self._player is not None and
                self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def at_end(self) -> bool:
        return self._at_end

    def _on_frame(self, frame) -> None:
        # depois do clear() o FFmpeg ainda pode entregar um quadro atrasado do
        # vídeo antigo; guardá-lo manteria um quadro 4K (~33 MB) na memória à toa
        if not self._accept_frames:
            return
        # fluidez escolhida (30/60/120/240 fps): descarta os quadros que
        # chegariam mais rápido do que isso, antes de convertê-los
        if self.max_fps > 0:
            now = time.monotonic()
            if now < self._next_frame_at:
                return
            interval = 1.0 / self.max_fps
            # atraso grande (busca/recarregamento) recomeça a contagem do zero;
            # o resto mantém o ritmo médio para não acumular deriva
            self._next_frame_at = now + interval if now - self._next_frame_at > interval * 3 else self._next_frame_at + interval
        try:
            image = frame.toImage()
        except Exception:
            return
        if image.isNull():
            return
        self.frame = image
        self.frame_no += 1
        self._update_band(image)
        self.frame_ready.emit()

    @staticmethod
    def _detect_band(image: QImage) -> tuple[float, float] | None:
        """Acha as tarjas pretas em cima/baixo olhando uma miniatura do quadro."""
        tw, th = 24, 48
        try:
            small = image.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.FastTransformation)
            small = small.convertToFormat(QImage.Format.Format_RGB888)
            stride = small.bytesPerLine()
            bits = small.constBits()
            rows = [max(bits[y * stride:y * stride + tw * 3]) for y in range(th)]
        except Exception:
            return None
        dark = 24
        top = 0
        while top < th and rows[top] < dark:
            top += 1
        if top >= th:
            return None  # quadro todo preto (transição): não mexe na faixa
        base = th
        while base > top and rows[base - 1] < dark:
            base -= 1
        if (base - top) / th < 0.35:
            return None  # não é tarja de cinema, é cena escura
        # quantiza para evitar tremidas de 1 px
        t = round(top / th * 48) / 48
        b = round(base / th * 48) / 48
        return (max(0.0, t), min(1.0, b))

    def _update_band(self, image: QImage) -> None:
        band = self._detect_band(image)
        if band is None:
            return
        self._band_votes.append(band)
        if len(self._band_votes) > 3:
            self._band_votes.pop(0)
        if len(self._band_votes) < 3:
            return
        tops = [v[0] for v in self._band_votes]
        bases = [v[1] for v in self._band_votes]
        if max(tops) - min(tops) > 0.03 or max(bases) - min(bases) > 0.03:
            return  # ainda mudando (ex.: abertura do clipe)
        cand = (sum(tops) / 3, sum(bases) / 3)
        if (abs(cand[0] - self.frame_band[0]) > 0.015 or
                abs(cand[1] - self.frame_band[1]) > 0.015):
            self.frame_band = cand

    def _on_status(self, status) -> None:
        if self._player is None:
            return
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            if not self.loaded_ok and self._source:
                self.loaded_ok = True
                self.loaded.emit()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia and self._source:
            self._at_end = True

    def _on_error(self, error, message="") -> None:
        if self._player is None or not self._source:
            return
        if error == QMediaPlayer.Error.NoError:
            return
        self.failed.emit(message or str(error))
