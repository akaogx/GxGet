"""Auto-updater do GxGet — checa GitHub Releases e instala atualizações silenciosas.

Uso:
    from updater import AutoUpdater
    updater = AutoUpdater("usuario/repo", current_version="1.3.3")
    updater.check_and_update()  # roda em background, não bloqueia UI
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

try:
    from PySide6.QtCore import QObject, Signal, QTimer
    QT_AVAILABLE = True
except Exception:
    QT_AVAILABLE = False


class UpdateInfo:
    def __init__(self, version: str, url: str, notes: str = "", mandatory: bool = False):
        self.version = version
        self.url = url
        self.notes = notes
        self.mandatory = mandatory


class AutoUpdater(QObject if QT_AVAILABLE else object):
    """Checa e aplica atualizações do GitHub Releases.

    Emite sinais (se Qt disponível):
        update_available(UpdateInfo)  # nova versão encontrada
        download_progress(int)        # 0-100
        update_ready(str)             # instalador baixado, caminho
        update_error(str)             # erro
    """

    if QT_AVAILABLE:
        update_available = Signal(object)
        download_progress = Signal(int)
        update_ready = Signal(str)
        update_error = Signal(str)

    def __init__(
        self,
        repo: str,                    # "usuario/repo"
        current_version: str,
        check_interval_hours: int = 6,
        on_update_available: Optional[Callable[[UpdateInfo], None]] = None,
        on_update_ready: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ):
        if QT_AVAILABLE:
            super().__init__()
        self.repo = repo
        self.current_version = current_version
        self.check_interval = check_interval_hours * 3600
        self._on_update_available = on_update_available
        self._on_update_ready = on_update_ready
        self._on_error = on_error
        self._timer: Optional[QTimer] = None
        self._running = False
        self._last_check = 0.0

    # ---------- API pública ----------

    def check_and_update(self, force: bool = False) -> None:
        """Dispara verificação em background (não bloqueia)."""
        if self._running:
            return
        if not force and time.time() - self._last_check < self.check_interval:
            return
        self._last_check = time.time()
        threading.Thread(target=self._worker, name="mxwidget-updater", daemon=True).start()

    def start_periodic(self) -> None:
        """Inicia verificação periódica (precisa de Qt)."""
        if not QT_AVAILABLE:
            return
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setInterval(self.check_interval * 1000)
            self._timer.timeout.connect(lambda: self.check_and_update())
            self._timer.start()
        self.check_and_update(force=True)

    def stop_periodic(self) -> None:
        if self._timer:
            self._timer.stop()
            self._timer = None

    # ---------- Interno ----------

    def _worker(self) -> None:
        self._running = True
        try:
            info = self._fetch_latest()
            if info and self._is_newer(info.version):
                self._emit("update_available", info)
                if self._on_update_available:
                    self._on_update_available(info)
                # baixa o instalador
                installer_path = self._download_installer(info)
                if installer_path:
                    self._emit("update_ready", installer_path)
                    if self._on_update_ready:
                        self._on_update_ready(installer_path)
        except Exception as exc:
            self._emit("update_error", f"Erro ao checar atualizações: {exc}")
            if self._on_error:
                self._on_error(str(exc))
        finally:
            self._running = False

    def _fetch_latest(self) -> Optional[UpdateInfo]:
        """Busca latest release do GitHub."""
        url = f"https://api.github.com/repos/{self.repo}/releases/latest"
        req = urllib.request.Request(url, headers={
            "User-Agent": "GxGet-Updater",
            "Accept": "application/vnd.github.v3+json",
        })
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        # procura asset .exe (instalador)
        for asset in data.get("assets", []):
            name = asset.get("name", "").lower()
            if name.endswith(".exe") and "setup" in name:
                return UpdateInfo(
                    version=data.get("tag_name", "").lstrip("v"),
                    url=asset.get("browser_download_url", ""),
                    notes=data.get("body", ""),
                    mandatory=data.get("prerelease", False),
                )
        return None

    def _is_newer(self, version: str) -> bool:
        """Compara versões semânticas simples (x.y.z)."""
        def parse(v: str) -> tuple[int, ...]:
            return tuple(int(x) for x in (v or "0").split(".")[:3])
        return parse(version) > parse(self.current_version)

    def _download_installer(self, info: UpdateInfo) -> Optional[str]:
        """Baixa o instalador para %TEMP% e retorna o caminho."""
        if not info.url:
            return None
        temp_dir = Path(os.environ.get("TEMP", "."))
        fname = f"GxGet-Setup-{info.version}.exe"
        dest = temp_dir / fname
        try:
            req = urllib.request.Request(info.url, headers={"User-Agent": "GxGet-Updater"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                total = int(resp.headers.get("Content-Length", 0) or 0)
                downloaded = 0
                chunk_size = 8192
                with open(dest, "wb") as f:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            pct = int(downloaded * 100 / total)
                            self._emit("download_progress", pct)
            return str(dest)
        except Exception as exc:
            self._emit("update_error", f"Falha no download: {exc}")
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass
            return None

    def _emit(self, signal: str, *args) -> None:
        if QT_AVAILABLE and hasattr(self, signal):
            getattr(self, signal).emit(*args)


# ---------- Função de conveniência para instalar e reiniciar ----------

def install_and_restart(installer_path: str, silent: bool = True) -> None:
    """Executa o instalador NSIS e reinicia o app atual.

    Deve ser chamado da thread principal (Qt) ou antes de sair.
    """
    args = [installer_path]
    if silent:
        args.append("/S")
    # NSIS /S roda silencioso, fecha app antigo (macro StopGxGet), instala, abre novo
    subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    # dá tempo do instalador iniciar e fechar este processo
    time.sleep(1.5)
    os._exit(0)