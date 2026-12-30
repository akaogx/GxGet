"""Ganho acima de 100% usando o Equalizer APO (vale para todo o som do PC)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

MAX_DB = 6.0  # 200% na barra
FILE = "spotify_widget_boost.txt"


def _config_dir() -> Path | None:
    forced = os.environ.get("EQAPO_CONFIG_DIR")
    if forced:
        return Path(forced)
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return Path(winreg.QueryValueEx(key, "ConfigPath")[0])
    except OSError:
        return None


def _replace(path: Path, text: str, tries: int = 10) -> None:
    """Grava de forma atômica; o Equalizer APO segura o arquivo por instantes ao recarregar."""
    temp = path.with_name(path.name + ".tmp")
    for attempt in range(tries):
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, path)
            return
        except PermissionError:
            time.sleep(.04)
    temp.write_text(text, encoding="utf-8")  # última tentativa deixa o erro subir
    os.replace(temp, path)


class Boost:
    def __init__(self):
        self.folder = _config_dir()
        self.level = 0          # 0-100 acima do volume máximo
        self.available = False
        self._written = ""
        if self.folder and (self.folder / "config.txt").is_file():
            try:
                self._write(0)  # nunca herda boost de uma execução anterior
                self._include()
                self.available = True
            except OSError:
                pass

    def _include(self) -> None:
        config = self.folder / "config.txt"
        text = config.read_text(encoding="utf-8", errors="replace")
        line = f"Include: {FILE}"
        if line in text:
            return
        backup = config.with_name("config.antes-do-widget.txt")
        if not backup.exists():
            try:
                backup.write_text(text, encoding="utf-8")
            except OSError:
                pass
        # a configuração de fábrica abaixa o som e aplica um EQ de exemplo
        if "Include: example.txt" in text:
            text = ""
        _replace(config, text.rstrip() + ("\n" if text.strip() else "") + line + "\n")

    def _write(self, level: int) -> None:
        content = f"Device: all\nPreamp: {MAX_DB * level / 100:.1f} dB\n"
        if content != self._written:
            _replace(self.folder / FILE, content)
            self._written = content

    def set(self, level: float) -> None:
        if not self.available:
            return
        level = int(round(max(0, min(100, level))))
        if level == self.level and self._written:
            return
        try:
            self._write(level)
            self.level = level
        except OSError:
            pass  # arquivo ocupado neste instante: tenta de novo no próximo movimento
