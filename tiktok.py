"""Vídeos do TikTok no GxGet (por link direto ou por pesquisa).

- Link colado (tiktok.com, vm.tiktok.com, vt.tiktok.com…): o yt-dlp baixa o
  vídeo na maior resolução que tiver (até 1080p) para
  %APPDATA%\\GxGet\\tiktok.
- Pesquisa na barra: a página de busca do TikTok é aberta no Edge/Chrome em
  modo oculto (headless), que executa o próprio site e devolve os vídeos da
  pesquisa; o usuário escolhe um e o yt-dlp baixa.

Os arquivos são temporários: o GxGet apaga cada vídeo depois de exibi-lo e
mantém a pasta dentro de um limite (veja storage.py).

© 2026 Gx. Todos os direitos reservados.
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

_URL_RE = re.compile(r"https?://\S+|(?:www\.|vm\.|vt\.)?tiktok\.com/\S+", re.I)
_VIDEO_LINK_RE = re.compile(
    r"https?://(?:www\.)?tiktok\.com/@[^\"'<>/?#]+/video/\d+", re.I)
_BROWSER_TIMEOUT = 55          # segundos até desistir de uma pesquisa no navegador
_BROWSER_BUDGET = 3500         # ms de "tempo virtual" dentro da página do TikTok
_MAX_RESULTS = 12


@dataclass(frozen=True)
class TikTokResult:
    title: str
    author: str
    url: str
    duration: float = 0.0


def is_tiktok_url(text: str) -> bool:
    return bool(_URL_RE.search((text or "").strip()))


def normalize_tiktok_url(text: str) -> str:
    s = (text or "").strip()
    if s and not s.lower().startswith(("http://", "https://")):
        s = "https://" + s
    return s


# ---------------- navegador oculto (pesquisa) ----------------
def _browser_candidates() -> list[Path]:
    """Navegadores Chromium instalados que sabem rodar em modo headless."""
    env = os.environ
    roots = [
        env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        env.get("ProgramFiles", r"C:\Program Files"),
        env.get("LOCALAPPDATA", ""),
        env.get("PROGRAMFILES", ""),
    ]
    rels = (
        r"Microsoft\Edge\Application\msedge.exe",
        r"Google\Chrome\Application\chrome.exe",
    )
    found: list[Path] = []
    for root in roots:
        if not root:
            continue
        for rel in rels:
            p = Path(root) / rel
            if p.is_file() and p not in found:
                found.append(p)
    return found


def _clean_description(raw: str) -> tuple[str, str]:
    """Separa a legenda e o autor do texto alternativo da capa do TikTok.

    Ex.: "Pov: gatos #gatos criado por Brasil Zueiro com a música som original"
    """
    text = " ".join(html.unescape(raw or "").split())
    author = ""
    match = re.search(r"\s+criad[oa] por\s+(.+?)\s+com (?:a|o)\s+", text)
    if not match:
        match = re.search(r"\s+created by\s+(.+?)\s+with\s+", text, re.I)
    if match:
        author = match.group(1).strip()
        text = text[:match.start()].strip()
    if not text:
        text = "Vídeo do TikTok"
    return text, author


def parse_search_dom(dom: str) -> list[TikTokResult]:
    """Extrai os vídeos da página de resultados do TikTok (HTML já renderizado)."""
    results: list[TikTokResult] = []
    seen: set[str] = set()
    cards = re.split(r'<div[^>]+data-e2e="search_top-item"', dom or "")[1:]
    for card in cards:
        link = re.search(r'href="(https?://(?:www\.)?tiktok\.com/@[^"/]+/video/\d+)', card)
        if not link:
            continue
        url = link.group(1)
        if url in seen:
            continue
        seen.add(url)
        alt = re.search(r'<img[^>]+alt="([^"]+)"', card)
        title, author = _clean_description(alt.group(1)) if alt else ("Vídeo do TikTok", "")
        if not author:
            m = re.search(r"tiktok\.com/@([^/]+)/video/", url)
            author = m.group(1) if m else "TikTok"
        results.append(TikTokResult(title=title[:160], author=author, url=url))
        if len(results) >= _MAX_RESULTS:
            break
    if not results:
        # página com outra marcação: pega qualquer link de vídeo que apareça
        for url in _VIDEO_LINK_RE.findall(dom or ""):
            if url in seen:
                continue
            seen.add(url)
            m = re.search(r"tiktok\.com/@([^/]+)/video/", url)
            results.append(TikTokResult(title="Vídeo do TikTok", author=m.group(1) if m else "TikTok", url=url))
            if len(results) >= _MAX_RESULTS:
                break
    return results


def _browser_search(query: str, browser: Path, cancel=None) -> list[TikTokResult]:
    """Pesquisa no TikTok abrindo a página de busca no navegador em modo oculto."""
    profile = tempfile.mkdtemp(prefix="mxwidget-tt-")
    url = "https://www.tiktok.com/search?q=" + urllib.parse.quote(query) + "&lang=pt-BR"
    args = [
        str(browser), "--headless=new", "--disable-gpu", "--no-first-run",
        "--no-default-browser-check", "--disable-extensions", "--disable-sync",
        "--disable-background-networking", "--mute-audio", "--hide-scrollbars",
        "--user-data-dir=" + profile, "--virtual-time-budget=%d" % _BROWSER_BUDGET,
        "--dump-dom", url,
    ]
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    # O DOM dump passa de 500 KB. Se for para um PIPE que ninguém lê enquanto o
    # navegador roda, ele entope e o processo fica bloqueado até o timeout (o
    # HTML chega truncado). Gravar direto num arquivo evita esse deadlock.
    out_path = Path(profile) / "dom.html"
    try:
        with open(out_path, "wb") as out_file:
            proc = subprocess.Popen(args, stdout=out_file, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, creationflags=creation)
            deadline = time.monotonic() + _BROWSER_TIMEOUT
            while proc.poll() is None and time.monotonic() < deadline:
                if cancel is not None and cancel():
                    proc.kill()
                    try:
                        proc.wait(timeout=4)
                    except Exception:
                        pass
                    return []
                time.sleep(0.15)
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=4)
                except Exception:
                    pass
        try:
            out = out_path.read_bytes()
        except OSError:
            out = b""
        dom = out.decode("utf-8", "replace")
        return parse_search_dom(dom)
    finally:
        shutil.rmtree(profile, ignore_errors=True)


class TikTokManager(QObject):
    search_ready = Signal(int, list)       # req_id, list[TikTokResult]
    search_failed = Signal(int, str)       # req_id, message
    downloaded = Signal(int, str)          # req_id, file_path
    download_failed = Signal(int, str)     # req_id, message

    def __init__(self, cache_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.cache_dir = Path(cache_dir)
        self._search_req = 0
        self._dl_req = 0

    def cancel_search(self) -> None:
        self._search_req += 1

    def search(self, query: str) -> int:
        self._search_req += 1
        req_id = self._search_req
        threading.Thread(target=self._search_worker, args=(req_id, query), daemon=True).start()
        return req_id

    def download(self, url: str) -> int:
        self._dl_req += 1
        req_id = self._dl_req
        threading.Thread(target=self._download_worker, args=(req_id, url), daemon=True).start()
        return req_id

    def _search_worker(self, req_id: int, query: str) -> None:
        query = " ".join(str(query or "").split())[:120]
        if not query:
            self.search_failed.emit(req_id, "Digite o que você quer pesquisar")
            return
        browsers = _browser_candidates()
        if not browsers:
            self.search_failed.emit(req_id, "Pesquisa do TikTok precisa do Edge ou Chrome instalado")
            return
        try:
            out: list[TikTokResult] = []
            for browser in browsers[:2]:
                if req_id != self._search_req:
                    return
                out = _browser_search(query, browser, cancel=lambda: req_id != self._search_req)
                if out:
                    break
            if req_id != self._search_req:
                return
            if not out:
                self.search_failed.emit(req_id, "Não foi possível pesquisar no TikTok; tente de novo")
            else:
                self.search_ready.emit(req_id, out)
        except Exception:  # noqa: BLE001 - erro vira aviso amigável
            if req_id == self._search_req:
                self.search_failed.emit(req_id, "Não foi possível pesquisar no TikTok; tente de novo")

    def _download_worker(self, req_id: int, url: str) -> None:
        try:
            import yt_dlp

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
            existing = self.cache_dir / f"tt-{digest}.mp4"
            if existing.is_file() and existing.stat().st_size > 1000:
                if req_id == self._dl_req:
                    self.downloaded.emit(req_id, str(existing))
                return

            tid = threading.get_ident()
            temp_tpl = str(self.cache_dir / f"tt-{digest}.{tid}.%(ext)s")
            opts = {
                "quiet": True,
                "no_warnings": True,
                # maior resolução disponível, em mp4 (H.264/HEVC + áudio)
                "format": "bestvideo[ext=mp4]/best[ext=mp4]/bestvideo/best",
                "outtmpl": temp_tpl,
                "nopart": True,
                "noplaylist": True,
                "socket_timeout": 20,
                "retries": 2,
                "cookies_from_browser": None,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])

            for ext in (".mp4", ".webm", ".mov", ".mkv"):
                part = self.cache_dir / f"tt-{digest}.{tid}{ext}"
                if part.is_file() and part.stat().st_size > 1000:
                    target = self.cache_dir / f"tt-{digest}{ext}"
                    os.replace(part, target)
                    if req_id == self._dl_req:
                        self.downloaded.emit(req_id, str(target))
                    return
            for leftover in self.cache_dir.glob(f"tt-{digest}.{tid}.*"):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            if req_id == self._dl_req:
                self.download_failed.emit(req_id, "Não consegui baixar esse vídeo")
        except Exception as exc:  # noqa: BLE001 - erro vira aviso amigável
            text = str(exc).lower()
            if any(m in text for m in ("unsupported url", "is not a valid url", "no video formats")):
                message = "Esse link não é de um vídeo do TikTok"
            elif any(m in text for m in ("timed out", "timeout", "getaddrinfo", "urlopen error",
                                         "connection", "network", "ssl", "proxy")):
                message = "Sem conexão para baixar o vídeo do TikTok"
            elif "private" in text or "login" in text or "sign in" in text:
                message = "Esse vídeo do TikTok não está disponível sem login"
            else:
                message = "Não consegui baixar esse vídeo do TikTok"
            if req_id == self._dl_req:
                self.download_failed.emit(req_id, message)
