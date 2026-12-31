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

import atexit
import base64
import gzip
import html
import json
import os
import re
import shutil
import socket
import struct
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
_SPOTIFY_BUDGETS = (3000, 7000)   # tempo "virtual" da página no método antigo (reserva)
_SPOTIFY_BROWSER_FLAGS = (
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--disable-extensions", "--disable-sync", "--disable-default-apps",
    "--disable-background-networking", "--disable-component-update",
    "--disable-features=msEdgeSidebarV2,msEdgeCollections,msEdgeShopping,msEdgeDiscover",
    "--no-service-autorun", "--password-store=basic", "--disable-breakpad",
    "--metrics-recording-only", "--no-pings", "--disable-domain-reliability",
    "--disable-client-side-phishing-detection", "--disable-background-mode",
    "--window-size=1280,900",
)


def _spotify_profile() -> str:
    """Perfil fixo do navegador headless no temp: as próximas buscas iniciam mais rápido."""
    profile = os.path.join(tempfile.gettempdir(), "GxGet_navegador")
    os.makedirs(profile, exist_ok=True)
    return profile


def _clear_profile_locks(profile: str) -> None:
    for name in ("DevToolsActivePort", "SingletonLock", "SingletonCookie",
                 "SingletonSocket", "lockfile"):
        try:
            os.remove(os.path.join(profile, name))
        except OSError:
            pass


class _WebSocket:
    """Cliente WebSocket mínimo (RFC 6455, sem dependências) para falar com o DevTools."""

    def __init__(self, url: str, timeout: float = 15.0):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = u.path + ("?" + u.query if u.query else "")
        request = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
                   "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket fechou no handshake")
            buf += chunk
        head, self._buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket recusado")

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("websocket fechado")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def recv(self, timeout: float = 20.0) -> str:
        self.sock.settimeout(timeout)
        frags = b""
        while True:
            b0, b1 = self._read(2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if (b1 & 0x80) else b""
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping
                self.sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode == 0x8:  # close
                raise ConnectionError("websocket fechado pelo navegador")
            if opcode in (0x1, 0x2, 0x0):
                frags += payload
                if fin:
                    return frags.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class _DevTools:
    """Chamadas JSON-RPC do Chrome DevTools Protocol sobre o WebSocket."""

    def __init__(self, ws: _WebSocket):
        self.ws = ws
        self._id = 0

    def call(self, method: str, params: dict | None = None, timeout: float = 20.0) -> dict:
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            msg = json.loads(self.ws.recv(timeout=max(0.05, end - time.monotonic())))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}
        raise TimeoutError(method)

    def js(self, expression: str, timeout: float = 10.0):
        res = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True},
                        timeout=timeout)
        return (res.get("result") or {}).get("value")


class _SpotifyBrowser:
    """Edge/Chrome headless mantido aberto e controlado por CDP.

    O método antigo (--dump-dom) abria um navegador novo a cada busca (~7 s, às vezes
    falhava com o perfil travado). Aqui o navegador sobe uma vez, é aquecido quando a
    busca abre e cada pesquisa é só uma navegação na mesma aba (~1,5 s).
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._ws: _WebSocket | None = None
        self._cdp: _DevTools | None = None
        self._seq = 0

    def _launch_locked(self, exe: str, profile: str) -> bool:
        _clear_profile_locks(profile)
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [exe, *_SPOTIFY_BROWSER_FLAGS, "--remote-debugging-port=0",
               "--user-data-dir=" + profile, "about:blank"]
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except Exception:
            return False
        port_file = os.path.join(profile, "DevToolsActivePort")
        port = None
        end = time.monotonic() + 12.0
        while time.monotonic() < end:
            if proc.poll() is not None:
                break
            try:
                with open(port_file, "r", encoding="utf-8") as fh:
                    lines = fh.read().strip().splitlines()
                if lines:
                    port = int(lines[0])
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        cdp = ws = None
        if port is not None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list",
                                            timeout=5) as resp:
                    targets = json.loads(resp.read().decode("utf-8", "replace"))
                page = next((t for t in targets if t.get("type") == "page"
                             and t.get("webSocketDebuggerUrl")), None)
                if page is None:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/new?about:blank",
                                                timeout=5) as resp:
                        page = json.loads(resp.read().decode("utf-8", "replace"))
                ws = _WebSocket(page["webSocketDebuggerUrl"])
                cdp = _DevTools(ws)
                cdp.call("Page.enable", timeout=5)
            except Exception:
                cdp = None
                if ws is not None:
                    ws.close()
                ws = None
        if cdp is None:
            try:
                proc.kill()
            except Exception:
                pass
            return False
        self._proc, self._ws, self._cdp = proc, ws, cdp
        return True

    def _ensure_locked(self) -> bool:
        if (self._cdp is not None and self._proc is not None
                and self._proc.poll() is None):
            return True
        self._close_locked()
        browsers = _browser_candidates()
        if not browsers:
            return False
        profile = _spotify_profile()
        if self._launch_locked(browsers[0], profile):
            return True
        fresh = tempfile.mkdtemp(prefix="GxGet_nav_")
        for exe in browsers:
            if self._launch_locked(exe, fresh):
                return True
        return False

    def _close_locked(self) -> None:
        cdp, self._cdp = self._cdp, None
        ws, self._ws = self._ws, None
        if cdp is not None:
            try:
                cdp.call("Browser.close", timeout=1.0)
            except Exception:
                pass
        if ws is not None:
            ws.close()
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def warm(self) -> None:
        """Sobe o navegador e já abre a busca do Spotify em segundo plano."""
        with self._lock:
            if not self._ensure_locked():
                return
            try:
                self._cdp.call("Page.navigate", {"url": "https://open.spotify.com/search"},
                               timeout=5)
            except Exception:
                self._close_locked()

    def search(self, query: str, limit: int = 8) -> list[TrackResult] | None:
        """Pesquisa faixas no site do Spotify; None se o navegador falhar."""
        with self._lock:
            if not self._ensure_locked():
                return None
            self._seq += 1
            marker = f"gx={self._seq}"
            url = ("https://open.spotify.com/search/" + urllib.parse.quote(query, safe="")
                   + "/tracks?" + marker)
            try:
                self._cdp.call("Page.navigate", {"url": url}, timeout=10)
            except Exception:
                self._close_locked()
                return None
            start = time.monotonic()
            end = start + 14.0
            while time.monotonic() < end:
                raw = None
                try:
                    raw = self._cdp.js(
                        "JSON.stringify({u:location.href,r:document.readyState,"
                        "n:document.querySelectorAll('a[href*=\"/track/\"]').length,"
                        "t:(document.body?document.body.innerText.slice(0,3000):'')})",
                        timeout=4)
                except Exception:
                    raw = None
                if raw:
                    try:
                        st = json.loads(raw)
                    except ValueError:
                        st = {}
                    if marker in str(st.get("u", "")) and st.get("n", 0) > 0:
                        html = ""
                        try:
                            html = self._cdp.js("document.documentElement.outerHTML",
                                                timeout=6) or ""
                        except Exception:
                            html = ""
                        parsed = parse_spotify_dom(html, limit)
                        if parsed:
                            return parsed
                    elif (marker in str(st.get("u", "")) and st.get("r") == "complete"
                          and time.monotonic() - start > 0.8):
                        text = str(st.get("t", "")).lower()
                        if any(msg in text for msg in (
                                "nenhum resultado", "no results found", "não encontramos",
                                "nao encontramos", "não foi possível")):
                            return []
                time.sleep(0.12)
            return []


_SPOTIFY_BROWSER = _SpotifyBrowser()
atexit.register(_SPOTIFY_BROWSER.close)


def warm_spotify_search() -> None:
    """Aquece o navegador da busca do Spotify (chamado ao abrir o campo de busca)."""
    threading.Thread(target=_SPOTIFY_BROWSER.warm, daemon=True).start()


def _search_spotify_dumpdom(query: str, limit: int = 8) -> list[TrackResult]:
    """Reserva: abre o navegador uma vez com --dump-dom (mais lento, sem CDP)."""
    url = "https://open.spotify.com/search/" + urllib.parse.quote(query, safe="") + "/tracks"
    browsers = _browser_candidates()
    if not browsers:
        return []
    dom = ""
    with _SPOTIFY_LOCK:
        profile = _spotify_profile()
        for budget in _SPOTIFY_BUDGETS:
            for exe in browsers:
                _clear_profile_locks(profile)
                cmd = [exe, *_SPOTIFY_BROWSER_FLAGS,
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


def _search_spotify(query: str, limit: int = 8) -> list[TrackResult]:
    """Pesquisa faixas no site público do Spotify, sem login nem API key.

    Usa um Edge/Chrome headless reaproveitado via DevTools (rápido e sem o
    problema de perfil travado); se o navegador não subir, tenta o método
    antigo de --dump-dom.
    """
    results = _SPOTIFY_BROWSER.search(query, limit)
    if results is not None:
        return results
    return _search_spotify_dumpdom(query, limit)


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


_YT_DURATION = re.compile(r"^(\d+):(\d{1,2})(?::(\d{1,2}))?$")


def _collect_video_renderers(node, out: list, cap: int) -> None:
    if len(out) >= cap:
        return
    if isinstance(node, dict):
        v = node.get("videoRenderer")
        if isinstance(v, dict):
            out.append(v)
            return
        for value in node.values():
            if len(out) >= cap:
                return
            if isinstance(value, (dict, list)):
                _collect_video_renderers(value, out, cap)
    elif isinstance(node, list):
        for value in node:
            if len(out) >= cap:
                return
            if isinstance(value, (dict, list)):
                _collect_video_renderers(value, out, cap)


def _search_youtube_http(query: str, limit: int = 8) -> list[TrackResult]:
    """Lê a página de resultados do YouTube direto (rápido, sem abrir o yt-dlp)."""
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode(
        {"search_query": query, "hl": "pt", "gl": "BR"})
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, identity",
        "Cookie": "CONSENT=YES+cb; SOCS=CAI",
    })
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            data = gzip.decompress(data)
    page = data.decode("utf-8", "replace")
    found = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", page, re.S)
    if not found:
        found = re.search(r'ytInitialData"\s*:\s*(\{.*?\})\s*,\s*"ytInitialPlayerResponse', page, re.S)
    if not found:
        return []
    try:
        data_json = json.loads(found.group(1))
    except ValueError:
        return []
    nodes: list = []
    _collect_video_renderers(data_json, nodes, limit * 4)
    out: list[TrackResult] = []
    seen: set[str] = set()
    for v in nodes:
        vid = str(v.get("videoId") or "").strip()
        title = "".join(part.get("text", "") for part in
                        (v.get("title", {}).get("runs") or [])).strip()
        if not title:
            title = str(v.get("title", {}).get("simpleText") or "").strip()
        if not vid or not title or vid in seen:
            continue
        seen.add(vid)
        runs = (v.get("ownerText", {}).get("runs")
                or v.get("longBylineText", {}).get("runs") or [])
        artist = str(runs[0].get("text", "") if runs else "").strip() or "YouTube"
        dur_text = str(v.get("lengthText", {}).get("simpleText") or "").strip()
        dur = 0.0
        dm = _YT_DURATION.match(dur_text)
        if dm:
            a, b, c = dm.groups()
            dur = (float(int(a) * 3600 + int(b) * 60 + int(c)) if c is not None
                   else float(int(a) * 60 + int(b)))
        thumbs = v.get("thumbnail", {}).get("thumbnails") or []
        cover = thumbs[-1].get("url", "") if thumbs else ""
        out.append(TrackResult(title=title, artist=artist, duration=dur, cover_url=cover,
                               video_id=vid, source="youtube"))
        if len(out) >= limit:
            break
    return out


def _search_youtube_ytdlp(query: str, limit: int = 6) -> list[TrackResult]:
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


def _search_youtube(query: str, limit: int = 6) -> list[TrackResult]:
    try:
        results = _search_youtube_http(query, limit)
        if results:
            return results
    except Exception:
        pass
    return _search_youtube_ytdlp(query, limit)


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
