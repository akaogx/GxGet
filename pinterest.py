"""Fotos do Pinterest no GxGet.

O usuário digita um termo, o GxGet pesquisa esse termo no Pinterest e
mostra em ordem aleatória as publicações mais votadas pela comunidade entre
os resultados (fotos, GIFs animados e vídeos, conforme a preferência) —
sempre na maior qualidade possível (a imagem original de cada pin, sem
recompressão).

A pesquisa e os downloads rodam em segundo plano, com cache em
%APPDATA%\\GxGet\\pinterest. O cache guarda só a pesquisa atual: ao fazer
outra pesquisa, as fotos da pesquisa anterior são apagadas.

© 2026 Gx. Todos os direitos reservados.
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import random
import re
import shutil
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

# formatos que o GxGet já sabe mostrar (fotos, GIFs animados e vídeos)
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
VIDEO_EXTS = (".mp4", ".webm", ".mov")
MEDIA_EXTS = IMAGE_EXTS + VIDEO_EXTS
TOP_PINS = 60                         # pins mais votados guardados por pesquisa
CACHE_LIMIT = 450 * 1024 * 1024       # teto de tamanho da pesquisa atual
MAX_FILES_PER_QUERY = TOP_PINS        # mídias guardadas por pesquisa
PAGE_SIZE = 50
PAGES = 3                             # 3 páginas (~95–100 pins) para escolher os mais votados
DOWNLOAD_THREADS = 4
SEARCH_TIMEOUT = 18
DOWNLOAD_TIMEOUT = 20
MAX_IMAGE_BYTES = 64 * 1024 * 1024

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class _Stale(Exception):
    """O pedido ficou velho (outra pesquisa começou ou o Pinterest foi parado)."""


# ---------------- cache ----------------
def _slug(text: str, limit: int = 28) -> str:
    norm = unicodedata.normalize("NFKD", text or "")
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", norm.casefold()).strip("-")
    return slug[:limit].strip("-") or "pesquisa"


def query_cache_dir(cache_root: Path, query: str) -> Path:
    """Pasta de cache de uma pesquisa (o mesmo termo cai sempre na mesma pasta)."""
    norm = " ".join(str(query).split()).casefold()
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:8]
    return Path(cache_root) / f"{_slug(norm)}-{digest}"


def _remove_other_queries(cache_root: Path, keep_dir: Path) -> None:
    """Apaga o cache das pesquisas anteriores; só a pesquisa atual fica guardada.

    É chamado quando uma pesquisa nova começa: as fotos da pesquisa anterior
    (inclusive de execuções antigas do app) são removidas na hora, sem esperar
    limite de espaço.
    """
    try:
        dirs = [d for d in Path(cache_root).iterdir() if d.is_dir()]
    except OSError:
        return
    keep = Path(keep_dir).resolve()
    for folder in dirs:
        try:
            if folder.resolve() == keep:
                continue
            # o que estiver sobrando de tentativas anteriores (ex.: arquivo
            # ainda em uso) é apagado agora
            shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def _prune_query_dir(folder: Path, keep: int = MAX_FILES_PER_QUERY,
                     max_bytes: int = CACHE_LIMIT) -> None:
    """Limita a pesquisa atual a `keep` mídias e a `max_bytes` (apaga as mais antigas)."""
    try:
        files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in MEDIA_EXTS]
    except OSError:
        return
    entries = []
    for f in files:
        try:
            entries.append((f.stat().st_mtime, f.stat().st_size, f))
        except OSError:
            pass
    if len(entries) <= 1:
        return
    entries.sort()
    total = sum(size for _, size, _ in entries)
    drop = 0
    while drop < len(entries) - 1 and (len(entries) - drop > keep or total > max_bytes):
        total -= entries[drop][1]
        drop += 1
    for _, _, f in entries[:drop]:
        try:
            f.unlink()
        except OSError:
            pass


def _select_top_pins(pins: list[dict], limit: int = TOP_PINS) -> list[dict]:
    """As `limit` publicações mais votadas pela comunidade (empate: imagem maior).

    Anúncios patrocinados (`is_promoted`) nunca entram na seleção, mesmo que
    tenham muitos votos.
    """
    eligible = [pin for pin in pins if isinstance(pin, dict) and not pin.get("is_promoted")]

    def rank(pin: dict) -> tuple[int, int]:
        try:
            votes = int(pin.get("votes") or 0)
        except (TypeError, ValueError):
            votes = 0
        try:
            pixels = int(pin.get("width") or 0) * int(pin.get("height") or 0)
        except (TypeError, ValueError):
            pixels = 0
        return (-votes, -pixels)
    return sorted(eligible, key=rank)[:max(1, int(limit))]


def _remove_unselected(folder: Path, pins: list[dict], include_videos: bool = False) -> None:
    """Apaga do cache da pesquisa atual as mídias que não estão entre as escolhidas."""
    stems = {_pin_stem(str(pin.get("key") or "")) for pin in pins}
    exts = MEDIA_EXTS if include_videos else IMAGE_EXTS
    try:
        files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in exts]
    except OSError:
        return
    for f in files:
        if f.stem not in stems:
            try:
                f.unlink()
            except OSError:
                pass


def _cleanup_parts(folder: Path) -> None:
    try:
        for f in folder.iterdir():
            if f.is_file() and f.suffix.lower() == ".part":
                f.unlink(missing_ok=True)
    except OSError:
        pass


def _touch(path: Path) -> None:
    try:
        os.utime(path, None)
    except OSError:
        pass


# ---------------- imagens ----------------
def _image_ext(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"BM"):
        return ".bmp"
    return ""


_ORIGINALS_SEG = re.compile(r"^(https?://[^/]+/)(?:originals|\d+x\d*)(/.*)$", re.I)


def _originals_url(url: str) -> str:
    """Troca /236x/, /474x/, /736x/… por /originals/ (a maior qualidade do Pinterest)."""
    return _ORIGINALS_SEG.sub(r"\1originals\2", url, count=1)


def _pin_gif_url(pin: dict) -> bool:
    """True quando o pin tem alguma versão em GIF (os GIFs dos resultados são aceitos)."""
    images = pin.get("images")
    if not isinstance(images, dict):
        return False
    for info in images.values():
        if not isinstance(info, dict):
            continue
        url = info.get("url")
        if isinstance(url, str) and urllib.parse.urlparse(url).path.lower().endswith(".gif"):
            return True
    return False


def _pin_video_candidates(pin: dict) -> dict | None:
    videos = pin.get("videos")
    if not isinstance(videos, dict):
        return None
    vlist = videos.get("video_list")
    if not isinstance(vlist, dict):
        return None
    entries = []
    for _k, info in vlist.items():
        if not isinstance(info, dict):
            continue
        url = info.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            continue
        try:
            w = int(info.get("width") or 0)
            h = int(info.get("height") or 0)
        except (TypeError, ValueError):
            w = h = 0
        is_mp4 = 1 if urllib.parse.urlparse(url).path.lower().endswith(".mp4") else 0
        entries.append((is_mp4, w * h, w, h, url))
    if not entries:
        return None
    entries.sort(reverse=True)
    urls: list[str] = []
    for _m, _a, _w, _h, url in entries:
        if url not in urls:
            urls.append(url)
    best = entries[0]
    pin_id = str(pin.get("id") or "")
    return {
        "id": pin_id,
        "key": pin_id or urls[0],
        "urls": urls,
        "width": best[2],
        "height": best[3],
        "kind": "video",
        "votes": _pin_votes(pin),
    }


def _pin_votes(pin: dict) -> int:
    """Votos da comunidade no pin: soma de todas as reações (curtidas e afins)."""
    counts = pin.get("reaction_counts")
    if not isinstance(counts, dict):
        return 0
    total = 0
    for value in counts.values():
        try:
            total += max(0, int(value))
        except (TypeError, ValueError):
            pass
    return total


def _pin_candidates(pin: dict, include_videos: bool = False) -> dict | None:
    """URLs de um pin com foto, GIF ou vídeo, da maior qualidade para a menor."""
    if not isinstance(pin, dict) or pin.get("type") != "pin":
        return None
    if pin.get("is_promoted"):
        return None  # anúncio patrocinado não entra na escolha das mais votadas
    # pin de vídeo (mp4/HLS) não é foto; mas se o original for GIF, entra como foto/GIF
    if pin.get("videos") and not _pin_gif_url(pin):
        return _pin_video_candidates(pin) if include_videos else None
    images = pin.get("images")
    if not isinstance(images, dict):
        return None
    variants = []
    for name, info in images.items():
        if not isinstance(info, dict):
            continue
        url = info.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            continue
        try:
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
        except (TypeError, ValueError):
            width = height = 0
        # maior área primeiro; em empate, a versão "orig" ganha
        variants.append((width * height, 1 if name == "orig" else 0, name, width, height, url))
    if not variants:
        return None
    variants.sort(reverse=True)
    urls: list[str] = []
    for _, is_orig, _name, _w, _h, url in variants:
        # primeiro tenta a versão original (sem o redimensionamento /736x/ etc.);
        # se ela não existir, cai para a própria variante e depois para as menores
        original = url if is_orig else _originals_url(url)
        for candidate in (original, url):
            if candidate not in urls:
                urls.append(candidate)
    best = variants[0]
    pin_id = str(pin.get("id") or "")
    return {
        "id": pin_id,
        "key": pin_id or urls[0],
        "urls": urls,
        "width": best[3],
        "height": best[4],
        "kind": "image",
        "votes": _pin_votes(pin),
    }


def _pin_stem(key: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", key)[:60] or "pin"
    if safe != key:
        safe += "-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]
    return safe


def _existing_file(dest: Path, key: str, include_videos: bool = False) -> Path | None:
    stem = _pin_stem(key)
    exts = MEDIA_EXTS if include_videos else IMAGE_EXTS
    for ext in exts:
        candidate = dest / f"{stem}{ext}"
        try:
            if candidate.is_file() and candidate.stat().st_size > 250:
                return candidate
        except OSError:
            pass
    return None


def _download_video(pin: dict, dest: Path, is_stale) -> Path | None:
    stem = _pin_stem(pin["key"])
    dest.mkdir(parents=True, exist_ok=True)
    tid = threading.get_ident()
    for url in pin["urls"]:
        if is_stale():
            raise _Stale()
        path_lower = urllib.parse.urlparse(url).path.lower()
        if path_lower.endswith(".mp4"):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": _UA,
                    "Referer": "https://www.pinterest.com/",
                })
                with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp:
                    data = resp.read(MAX_IMAGE_BYTES + 1)
                if len(data) > 250 and len(data) <= MAX_IMAGE_BYTES:
                    if is_stale():
                        raise _Stale()
                    temp = dest / f"{stem}.{tid}.part"
                    temp.write_bytes(data)
                    target = dest / f"{stem}.mp4"
                    os.replace(temp, target)
                    return target
            except _Stale:
                raise
            except Exception:
                continue
        else:
            try:
                import yt_dlp

                temp_tpl = str(dest / f"{stem}.{tid}.%(ext)s")
                opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "format": "bestvideo[ext=mp4]/bestvideo/best",
                    "outtmpl": temp_tpl,
                    "nopart": True,
                    "noplaylist": True,
                    "cookies_from_browser": None,
                }
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                for ext in VIDEO_EXTS:
                    part = dest / f"{stem}.{tid}{ext}"
                    if part.is_file() and part.stat().st_size > 250:
                        if is_stale():
                            part.unlink(missing_ok=True)
                            raise _Stale()
                        target = dest / f"{stem}{ext}"
                        os.replace(part, target)
                        return target
            except _Stale:
                raise
            except Exception:
                continue
    return None


def _download_pin(pin: dict, dest: Path, is_stale) -> Path | None:
    """Baixa a melhor versão disponível do pin, sem recompressão, para `dest`."""
    if pin.get("kind") == "video":
        return _download_video(pin, dest, is_stale)
    stem = _pin_stem(pin["key"])
    dest.mkdir(parents=True, exist_ok=True)
    for url in pin["urls"]:
        if is_stale():
            raise _Stale()
        for attempt in range(2):
            if is_stale():
                raise _Stale()
            try:
                request = urllib.request.Request(url, headers={
                    "User-Agent": _UA,
                    "Referer": "https://www.pinterest.com/",
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                })
                with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                    ctype = (response.headers.get("Content-Type") or "").lower()
                    if ctype.startswith("text/") or "json" in ctype:
                        break  # endereço errado: tenta a próxima versão
                    try:
                        length = int(response.headers.get("Content-Length") or 0)
                    except ValueError:
                        length = 0
                    if length > MAX_IMAGE_BYTES:
                        break
                    data = response.read(MAX_IMAGE_BYTES + 1)
                if len(data) > MAX_IMAGE_BYTES:
                    break
                ext = _image_ext(data)
                if ext and len(data) > 250:
                    if is_stale():
                        raise _Stale()
                    # nome temporário único por thread: outra pesquisa pode estar
                    # baixando o mesmo pin ao mesmo tempo
                    temp = dest / f"{stem}.{threading.get_ident()}.part"
                    temp.write_bytes(data)
                    target = dest / f"{stem}{ext}"
                    for other in IMAGE_EXTS:
                        if other != ext:
                            try:
                                (dest / f"{stem}{other}").unlink(missing_ok=True)
                            except OSError:
                                pass
                    os.replace(temp, target)
                    return target
                break  # não é imagem válida: tenta a próxima URL
            except _Stale:
                raise
            except urllib.error.HTTPError as exc:
                code = exc.code
                try:
                    exc.close()
                except Exception:
                    pass
                if code in (403, 404, 410):
                    break  # essa versão não existe: tenta a próxima
                if attempt == 0 and not is_stale():
                    time.sleep(0.35)
                    continue
                break
            except Exception:
                if attempt == 0 and not is_stale():
                    time.sleep(0.35)
                    continue
                break
        if is_stale():
            raise _Stale()
    return None


# ---------------- pesquisa no Pinterest ----------------
def _friendly_error(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (403, 429):
            return "O Pinterest recusou a pesquisa; tente de novo em instantes"
        if exc.code >= 500:
            return "O Pinterest está instável; tente de novo em instantes"
        return "O Pinterest não respondeu; tente de novo"
    text = str(exc).lower()
    if any(marker in text for marker in (
            "timed out", "timeout", "getaddrinfo", "name or service", "urlopen error",
            "connection", "network", "ssl", "proxy", "remote end closed")):
        return "Sem conexão para pesquisar no Pinterest"
    if isinstance(exc, (urllib.error.URLError, OSError)):
        return "Sem conexão para pesquisar no Pinterest"
    return "Não foi possível pesquisar no Pinterest"


class _Session:
    """Sessão HTTP do Pinterest: pega cookies/CSRF e consulta a busca de pins."""

    def __init__(self, query: str):
        self.query = query
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""
        self.referer = ""
        self.page_url = "https://www.pinterest.com/search/pins/?q=" + urllib.parse.quote(query)

    def _get_page(self, url: str) -> None:
        headers = {
            "User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
        }
        with self.opener.open(urllib.request.Request(url, headers=headers),
                              timeout=SEARCH_TIMEOUT) as response:
            self.referer = response.geturl() or url
            response.read(4096)  # só interessam os cookies da resposta

    def _grab_csrf(self) -> None:
        self.csrf = next((c.value for c in self.jar
                          if c.name.lower() == "csrftoken" and c.value), "")

    def prepare(self) -> None:
        self._get_page(self.page_url)
        self._grab_csrf()
        if not self.csrf:
            try:
                self._get_page("https://www.pinterest.com/")
                self._grab_csrf()
            except Exception:
                pass

    def search_page(self, bookmark: str | None) -> tuple[list[dict], str | None]:
        options = {
            "options": {
                "article": "", "appliedProductFilters": "---", "price_max": None,
                "price_min": None, "query": self.query, "scope": "pins",
                "auto_correction_disabled": "", "top_pin_id": "", "filters": "",
                "page_size": PAGE_SIZE, "bookmarks": [bookmark] if bookmark else [],
            },
            "context": {},
        }
        data = urllib.parse.quote(json.dumps(options, separators=(",", ":")))
        api = ("https://www.pinterest.com/resource/BaseSearchResource/get/?source_url="
               + urllib.parse.quote("/search/pins/?q=" + self.query) + "&data=" + data)
        headers = {
            "User-Agent": _UA,
            "Accept": "application/json, text/javascript, */*, q=0.01",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            "X-Requested-With": "XMLHttpRequest",
            "X-APP-STATE": json.dumps({"section": "search", "appType": "web", "loggedIn": False}),
            "X-Pinterest-AppState": "active",
            "X-Pinterest-PWS-Handler": "www/search/pins.js",
            "Referer": self.referer or self.page_url,
            "Origin": "https://www.pinterest.com",
            "X-CSRFToken": self.csrf,
            "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin",
        }
        with self.opener.open(urllib.request.Request(api, headers=headers),
                              timeout=SEARCH_TIMEOUT) as response:
            raw = response.read().decode("utf-8", "replace")
        doc = json.loads(raw)
        resp = doc.get("resource_response") if isinstance(doc, dict) else None
        if not isinstance(resp, dict):
            return [], None
        payload = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        results = payload.get("results") if isinstance(payload.get("results"), list) else []
        bookmark_next = resp.get("bookmark") or payload.get("bookmark")
        return results, (str(bookmark_next) if bookmark_next else None)


def _search_pins(query: str, is_stale, include_videos: bool = False) -> list[dict]:
    """Pesquisa o termo e devolve os pins (sem repetir), já com as URLs."""
    last_exc: BaseException | None = None
    for attempt in range(2):
        if is_stale():
            raise _Stale()
        try:
            session = _Session(query)
            session.prepare()
            pins: list[dict] = []
            seen_keys: set[str] = set()
            seen_urls: set[str] = set()
            bookmark: str | None = None
            for _ in range(PAGES):
                if is_stale():
                    raise _Stale()
                results, bookmark = session.search_page(bookmark)
                for item in results:
                    cand = _pin_candidates(item, include_videos=include_videos)
                    if cand is None:
                        continue
                    first_url = cand["urls"][0]
                    key = cand["id"] or first_url
                    if key in seen_keys or first_url in seen_urls:
                        continue
                    seen_keys.add(key)
                    seen_urls.add(first_url)
                    pins.append(cand)
                if not bookmark:
                    break
            return pins
        except _Stale:
            raise
        except Exception as exc:  # noqa: BLE001 - tenta de novo uma vez
            last_exc = exc
            if attempt == 0 and not is_stale():
                time.sleep(0.5)
                continue
            raise
    raise last_exc or RuntimeError("Pinterest search failed")


# ---------------- busca em segundo plano ----------------
class PinterestFeed(QObject):
    """Pesquisa no Pinterest e baixa as fotos (na maior qualidade) em segundo plano."""

    found = Signal(int, int, int, str)        # pedido, total de pins, já em cache, consulta
    image_ready = Signal(int, str, int, int)  # pedido, caminho, prontas, total
    finished = Signal(int, int, int)          # pedido, prontas, total
    failed = Signal(int, str)                 # pedido, mensagem amigável

    def __init__(self, cache_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.cache_dir = Path(cache_dir)
        self._cond = threading.Condition()
        self._pending: tuple[int, str] | None = None
        self._req = 0
        self._closed = False
        self._thread: threading.Thread | None = None

    # ----- API da interface (thread principal) -----
    def search(self, query: str, include_videos: bool = False) -> int:
        query = " ".join(str(query or "").split())[:120]
        with self._cond:
            self._req += 1
            req = self._req
            self._pending = (req, query, bool(include_videos)) if query else None
            if self._pending is not None and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._worker, name="mxwidget-pinterest", daemon=True)
                self._thread.start()
            self._cond.notify_all()
        if not query:
            QTimer.singleShot(0, lambda: self.failed.emit(req, "Digite o que você quer pesquisar"))
        return req

    def cancel(self) -> None:
        with self._cond:
            self._req += 1
            self._pending = None
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._req += 1
            self._pending = None
            self._cond.notify_all()

    def _is_stale(self, req: int) -> bool:
        with self._cond:
            return self._closed or req != self._req

    # ----- thread de trabalho -----
    def _worker(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                job, self._pending = self._pending, None
            req, query, include_videos = job
            if self._is_stale(req):
                continue
            try:
                self._run(req, query, include_videos=include_videos)
            except _Stale:
                continue
            except Exception as exc:  # noqa: BLE001 - erro de rede vira aviso amigável
                if not self._is_stale(req):
                    self.failed.emit(req, _friendly_error(exc))

    def _run(self, req: int, query: str, include_videos: bool = False) -> None:
        def stale() -> bool:
            return self._is_stale(req)

        dest = query_cache_dir(self.cache_dir, query)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            # nova pesquisa: as fotos da pesquisa anterior são apagadas; só a
            # pesquisa atual fica guardada
            _remove_other_queries(self.cache_dir, dest)
            dest.mkdir(parents=True, exist_ok=True)
            _cleanup_parts(dest)
        except OSError:
            pass

        pins = _search_pins(query, stale, include_videos=include_videos)
        if stale():
            return
        if not pins:
            self.failed.emit(req, "Nenhuma foto encontrada no Pinterest")
            return
        # só as mais votadas pela comunidade (e maiores em caso de empate)
        pins = _select_top_pins(pins, TOP_PINS)
        if stale():
            return
        try:
            _remove_unselected(dest, pins, include_videos=include_videos)
        except OSError:
            pass
        random.shuffle(pins)  # ordem aleatória, como se fossem sorteadas
        total = len(pins)

        # o que já está em cache não precisa baixar de novo
        cached: set[int] = set()
        for i, pin in enumerate(pins):
            existing = _existing_file(dest, pin["key"], include_videos=include_videos)
            if existing is not None:
                cached.add(i)
                _touch(existing)
        done = len(cached)
        self.found.emit(req, total, done, query)

        pending = [pin for i, pin in enumerate(pins) if i not in cached]
        ready = done
        count_lock = threading.Lock()
        work_lock = threading.Lock()
        cursor = 0

        def next_pin():
            nonlocal cursor
            with work_lock:
                if cursor >= len(pending):
                    return None
                pin = pending[cursor]
                cursor += 1
                return pin

        def downloader() -> None:
            nonlocal ready
            while not stale():
                pin = next_pin()
                if pin is None:
                    return
                try:
                    path = _download_pin(pin, dest, stale)
                except _Stale:
                    return
                except Exception:  # noqa: BLE001 - um pin com problema não para os outros
                    path = None
                if path is None or stale():
                    continue
                with count_lock:
                    ready += 1
                    done_now = ready
                _touch(path)
                self.image_ready.emit(req, str(path), done_now, total)

        if pending:
            threads = [threading.Thread(target=downloader, name=f"mxwidget-pin-{i}", daemon=True)
                       for i in range(min(DOWNLOAD_THREADS, len(pending)))]
            for thread in threads:
                thread.start()
            for thread in threads:
                while thread.is_alive():
                    thread.join(timeout=0.2)
                    if stale():
                        # as threads são daemon e o download em curso tem timeout
                        # curto; elas param sozinhas no próximo pin
                        return
        if stale():
            return
        _prune_query_dir(dest)
        self.finished.emit(req, ready, total)
