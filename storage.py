"""Gerenciamento dos downloads do GxGet.

O GxGet baixa muita coisa (fotos e vídeos do Pinterest, vídeos do TikTok,
videoclipes da música): tudo isso fica em pastas de cache dentro de
%APPDATA%\\GxGet e precisa caber no computador. Aqui ficam as contas de
espaço e a limpeza usada tanto no uso normal (limites automáticos) quanto na
janela "Armazenamento e limpeza".

As suas fotos (%APPDATA%\\GxGet\\fotos) nunca são apagadas por este módulo.

© 2026 Gx. Todos os direitos reservados.
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

PHOTO_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv")
MEDIA_EXTS = PHOTO_EXTS + VIDEO_EXTS

# Limites automáticos de cada pasta de download
TIKTOK_MAX_FILES = 10                     # vídeos do TikTok guardados por vez
TIKTOK_MAX_BYTES = 300 * 1024 * 1024      # ... e no máximo 300 MB
TIKTOK_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".part", ".ytdl")
CLIP_EXTS = (".mp4", ".webm", ".mkv", ".part", ".ytdl")
PART_MAX_AGE = 300.0                      # downloads inacabados somem depois de 5 min


def human_size(size: float) -> str:
    """Tamanho legível: '0 KB', '850 KB', '12,4 MB', '1,20 GB'."""
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            if unit == "KB":
                return f"{int(round(value))} KB"
            text = f"{value:.1f}".replace(".", ",")
            return f"{text} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def folder_usage(folder: Path, exts: tuple[str, ...] = MEDIA_EXTS) -> tuple[int, int]:
    """(bytes, quantidade de arquivos) das mídias de uma pasta."""
    total = count = 0
    try:
        entries = list(Path(folder).iterdir())
    except OSError:
        return 0, 0
    for f in entries:
        try:
            if f.is_file() and f.suffix.lower() in exts:
                total += f.stat().st_size
                count += 1
        except OSError:
            continue
    return total, count


def tree_usage(folder: Path) -> tuple[int, int]:
    """(bytes, arquivos) de tudo que existe dentro de uma pasta (recursivo)."""
    total = count = 0
    root = Path(folder)
    if not root.is_dir():
        return 0, 0
    for f in root.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
                count += 1
        except OSError:
            continue
    return total, count


def _media_files(folder: Path, exts: tuple[str, ...]) -> list[tuple[float, int, Path]]:
    out: list[tuple[float, int, Path]] = []
    try:
        entries = list(Path(folder).iterdir())
    except OSError:
        return out
    for f in entries:
        try:
            if f.is_file() and f.suffix.lower() in exts:
                st = f.stat()
                out.append((st.st_mtime, st.st_size, f))
        except OSError:
            continue
    return out


def cleanup_parts(folder: Path, exts: tuple[str, ...] = (".part", ".ytdl"),
                  max_age: float = PART_MAX_AGE) -> int:
    """Apaga restos de downloads inacabados (arquivos .part/.ytdl antigos)."""
    freed = 0
    now = time.time()
    for mtime, size, f in _media_files(folder, exts):
        if now - mtime < max_age:
            continue
        try:
            f.unlink()
            freed += size
        except OSError:
            pass
    return freed


def prune_folder(folder: Path, max_files: int, max_bytes: int,
                 exts: tuple[str, ...] = MEDIA_EXTS, keep: set[str] | None = None) -> int:
    """Mantém a pasta dentro dos limites apagando os arquivos mais antigos.

    `keep` são caminhos (em texto) que não podem ser apagados (ex.: o vídeo que
    está tocando agora). Devolve os bytes liberados.
    """
    keep_set = {str(Path(k).resolve()).casefold() for k in (keep or set())}
    entries = sorted(_media_files(folder, exts), key=lambda item: item[0])
    media = [e for e in entries if e[2].suffix.lower() not in (".part", ".ytdl")]
    total = sum(size for _, size, _ in media)
    protected = [e for e in media if str(e[2].resolve()).casefold() in keep_set]
    freeable = [e for e in media if str(e[2].resolve()).casefold() not in keep_set]
    freed = 0
    count = len(media)
    # primeiro os mais antigos, até caber em quantidade e em bytes
    while freeable and (count > max_files or total > max_bytes):
        _mtime, size, f = freeable.pop(0)
        try:
            f.unlink()
            freed += size
            total -= size
            count -= 1
        except OSError:
            break
    # restos de downloads inacabados também saem
    freed += cleanup_parts(folder, (".part", ".ytdl"))
    return freed


def clear_folder(folder: Path, exts: tuple[str, ...] = MEDIA_EXTS,
                 keep: set[str] | None = None) -> int:
    """Apaga todo o conteúdo de uma pasta de cache (menos `keep`). Devolve bytes liberados."""
    root = Path(folder)
    if not root.is_dir():
        return 0
    keep_set = {str(Path(k).resolve()).casefold() for k in (keep or set())}
    freed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_dir():
                dir_bytes, _ = tree_usage(entry)
                shutil.rmtree(entry, ignore_errors=True)
                if not entry.exists():
                    freed += dir_bytes
                continue
            if entry.suffix.lower() not in exts:
                continue
            if str(entry.resolve()).casefold() in keep_set:
                continue
            size = entry.stat().st_size
            entry.unlink()
            freed += size
        except OSError:
            continue
    return freed
