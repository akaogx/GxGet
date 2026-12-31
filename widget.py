"""GxGet — fotos em slideshow (com adicionar/remover e atualização automática da pasta) + controle do Spotify.

© 2026 Gx. Todos os direitos reservados.
"""
from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import (QByteArray, QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QTimer,
                            QUrl, QVariantAnimation, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QConicalGradient, QCursor, QDesktopServices, QDragEnterEvent, QDropEvent, QFont, QFontMetricsF,
                           QGuiApplication, QIcon, QImage, QImageReader, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QSystemTrayIcon, QWidget)

# O runtime embarcadivel usa um arquivo ._pth e nao coloca a pasta do script no
# sys.path sozinho; garante que boost.py e spotify_backend.py sejam encontrados.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# backend de video do QtMultimedia (incluido no instalador); precisa ser
# definido antes de o QtMultimedia ser carregado
os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")

from boost import Boost
from music_player import (MusicSearcher, TrackResult, WidgetMusicPlayer, link_source,
                          music_cover_url, warm_spotify_search)
from pinterest import PinterestFeed, query_cache_dir as pinterest_cache_dir
from spotify_backend import SpotifyBackend, TrackState
from storage import (CLIP_EXTS, MEDIA_EXTS as STORAGE_MEDIA_EXTS, TIKTOK_EXTS,
                     TIKTOK_MAX_BYTES, TIKTOK_MAX_FILES, clear_folder, cleanup_parts,
                     folder_usage, human_size, prune_folder, tree_usage)
from tiktok import TikTokManager, TikTokResult, is_tiktok_url, normalize_tiktok_url
from video_clip import (ClipResolver, VideoPlayer, MULTIMEDIA_OK,
                        track_key as video_track_key)

# auto-updater (opcional)
try:
    from updater import AutoUpdater, install_and_restart
    UPDATER_AVAILABLE = True
except Exception:
    AutoUpdater = install_and_restart = None
    UPDATER_AVAILABLE = False

HAS_VIDEO = MULTIMEDIA_OK

APP_NAME = "GxGet"
APP_VERSION = "1.3.3"
COPYRIGHT = "© 2026 Gx. Todos os direitos reservados."
INSTANCE = "GxGet-single-instance"
BASE = Path(__file__).resolve().parent
ICON_PATH = BASE / "assets" / "icone-app.ico"
DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "GxGet"
CONFIG_PATH = DATA_DIR / "config.json"
PHOTO_DIR = DATA_DIR / "fotos"
VIDEO_CACHE_DIR = DATA_DIR / "videoclipes"
PINTEREST_DIR = DATA_DIR / "pinterest"
TIKTOK_DIR = DATA_DIR / "tiktok"

SHADOW = 18
ASPECT = 1359 / 1179  # altura / largura do formato Retrato (padrão)
MIN_W, MAX_W, STEP = 220, 1100, 30
PRESETS = [("Pequeno", 240), ("Médio", 300), ("Grande", 380),
           ("Extra grande", 500), ("Gigante", 680)]
# Formatos retangulares do widget: (nome exibido, chave salva, altura / largura)
FORMATS = (
    ("Retrato", "retrato", ASPECT),
    ("Quadrado", "quadrado", 1.0),
    ("Paisagem", "paisagem", 9 / 16),
    ("Cinema", "cinema", 9 / 21),
)
FORMAT_ASPECT = {key: factor for _, key, factor in FORMATS}
DEFAULT_FORMAT = "retrato"
# Velocidades de reprodução dos GIFs e vídeos (0,5x a 3x)
PLAY_SPEEDS = (0.5, 1.0, 1.5, 2.0, 3.0)
# transições suaves: esmaecer (crossfade) e esmaecer com um leve zoom
TRANSITIONS = ("fade", "zoom_in", "zoom_out")
GREEN = QColor(30, 215, 96)
MX_RED = QColor(226, 58, 72)
BOOST_HINT = "Acima de 100%: instale o Equalizer APO (INSTALAR-BOOST.bat)"
FRAMINGS = (100, 92, 85, 78, 70)  # % do enquadramento; abaixo de 100 afasta a foto
FACE_PHOTOS = ("02-foto", "03-foto", "04-foto", "05-foto", "07-foto",
               "08-foto", "11-foto")  # closes de rosto: já começam afastadas (com a borda esticada)
ADJUST_ZOOM_MIN, ADJUST_ZOOM_MAX = 1.0, 4.0  # zoom do ajuste livre (fotos, GIFs e vídeos)
VIDEO_FPS = (30, 60, 120, 240)  # fluidez (quadros por segundo) do vídeo no fundo
# Menu lateral (design system próprio):
#  - MENU_W / MENU_MIN_H: largura e altura-base em unidades de escala (s do cartão)
#  - MENU_ITEMS: (chave, rótulo, ícone, tipo) — tipo: action | toggle
#  - MENU_SECTIONS: agrupamento visual, na ordem exibida; "@fps" é o bloco de fluidez
MENU_W = 232
MENU_MIN_H = 620
MENU_ITEMS = (
    ("menu_item_0", "Música", "note", "action"),
    ("menu_player", "Player local", "headphones", "localplayer"),
    ("menu_item_4", "Videoclipe", "clapper", "video"),
    ("menu_item_5", "Ajuste livre", "move", "adjust"),
    ("menu_item_1", "Fotos", "photo", "action"),
    ("menu_item_2", "Pinterest", "pin", "action"),
    ("menu_item_3", "TikTok", "film", "action"),
    ("menu_item_7", "Armazenamento", "storage", "action"),
    ("menu_item_8", "Sobre", "info", "action"),
)
MENU_BY_KEY = {key: (key, label, icon, kind) for key, label, icon, kind in MENU_ITEMS}
MENU_SECTIONS = (
    ("Música", ("menu_item_0", "menu_player")),
    ("Vídeo", ("menu_item_4", "menu_item_5", "@speed", "@fps")),
    ("Conteúdo", ("menu_item_1", "menu_item_2", "menu_item_3")),
    ("Sistema", ("@format", "menu_item_7", "menu_item_8")),
)


def speed_label(value: float) -> str:
    """Texto do chip de velocidade: 0,5x, 1x, 1,5x..."""
    return f"{float(value):g}".replace(".", ",") + "x"


def speed_key(value: float) -> str:
    return f"menu_speed_{float(value):g}"


# Blocos segmentados do menu (desenhados antes de "Armazenamento"):
# (chave do bloco, rótulo, [(chave do chip, texto), ...])
MENU_SEGMENTS = (
    (
        "menu_format",
        "FORMATO DO WIDGET",
        tuple((f"menu_fmt_{key}", name) for name, key, _ in FORMATS),
    ),
    (
        "menu_speed",
        "VELOCIDADE (GIFS E VÍDEOS)",
        tuple((speed_key(value), speed_label(value)) for value in PLAY_SPEEDS),
    ),
    (
        "menu_fps",
        "FLUIDEZ DO VÍDEO",
        tuple((f"menu_fps_{value}", f"{value}") for value in VIDEO_FPS),
    ),
)
MENU_SEGMENT_KEYS = tuple(key for key, *_ in MENU_SEGMENTS)
MENU_CHIP_KEYS = tuple(chip for _, _, chips in MENU_SEGMENTS for chip, _ in chips)

# ---------------- sistema visual (tokens) ----------------
# Grade de 8 px (meia unidade = 4) para espaçamento; raios, durações e curvas
# únicos para menu, diálogos e (nas próximas fases) o restante do app.
GRID = 8
SP = {n: n * GRID for n in (1, 2, 3, 4, 6)}  # 8, 16, 24, 32, 48
RADII = {"sm": 8, "md": 12, "lg": 16, "xl": 24}
DUR = {"press": 0.12, "hover": 0.18, "menu": 0.30, "screen": 0.28}
MOTION_SPRING = (420.0, 34.0)       # (rigidez, amortecimento) do menu
PILL_SPRING = (520.0, 38.0)         # indicador deslizante dos segmentados
SURFACE = {
    "hi": QColor(34, 34, 40, 240),
    "base": QColor(24, 24, 28, 242),
    "lo": QColor(18, 18, 22, 245),
    "text": QColor(255, 255, 255),
    "text_dim": 150,
    "border": 88,
    "danger": QColor("#FF6961"),
    "danger_bg": QColor(255, 69, 58, 38),
    "on": QColor("#30D158"),
    "off": QColor(120, 120, 128, 92),
    "off_hover": QColor(120, 120, 128, 126),
    "chip": QColor(118, 118, 128, 62),
    "chip_on": QColor(99, 99, 102, 235),
}


def video_crop_rect(iw: float, ih: float, band: tuple[float, float] | None,
                    card_w: float, card_h: float, zoom: float = 1.0,
                    cx: float = 0.5, cy: float = 0.5) -> QRectF:
    """Retângulo de origem, no quadro do vídeo, que preenche o cartão.

    zoom 1 = preencher o cartão (recorte centralizado); zoom maior aproxima.
    cx/cy (0–1) dizem qual ponto da faixa útil fica no centro do cartão.
    O recorte nunca sai da imagem: não sobram tarjas nem bordas vazias.
    """
    top, bottom = band if band else (0.0, 1.0)
    top, bottom = max(0.0, min(0.45, top)), max(0.55, min(1.0, bottom))
    if bottom - top < 0.3:
        top, bottom = 0.0, 1.0
    y0, vh = ih * top, ih * (bottom - top)
    zoom = max(ADJUST_ZOOM_MIN, min(ADJUST_ZOOM_MAX, float(zoom or 1.0)))
    scale = max(card_w / max(1e-6, iw), card_h / max(1e-6, vh)) * zoom
    sw, sh = min(iw, card_w / scale), min(vh, card_h / scale)
    cx = max(0.0, min(1.0, float(cx)))
    cy = max(0.0, min(1.0, float(cy)))
    x = max(0.0, min(iw - sw, cx * iw - sw / 2))
    y = max(y0, min(y0 + vh - sh, y0 + cy * vh - sh / 2))
    return QRectF(x, y, sw, sh)


# ---------------- ícones vetoriais ----------------
def _svg(body: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'


def _filled(d: str) -> str:
    return (f'<path d="{d}" fill="COLOR" stroke="COLOR" stroke-width="1.6" '
            'stroke-linejoin="round" stroke-linecap="round"/>')


def _line(d: str) -> str:
    return (f'<path d="{d}" fill="none" stroke="COLOR" stroke-width="1.9" '
            'stroke-linejoin="round" stroke-linecap="round"/>')


_SPEAKER = _filled("M11 5.5 6.8 9H3.8v6h3L11 18.5z")
ICONS = {
    "play": _svg(_filled("M8 5.6 18.6 12 8 18.4z")),
    "pause": _svg('<rect x="6.6" y="5" width="3.8" height="14" rx="1.5" fill="COLOR"/>'
                  '<rect x="13.6" y="5" width="3.8" height="14" rx="1.5" fill="COLOR"/>'),
    "prev": _svg(_filled("M19 6.2 9.8 12l9.2 5.8z") + _line("M5.6 6v12")),
    "next": _svg(_filled("M5 6.2 14.2 12 5 17.8z") + _line("M18.4 6v12")),
    "vol_down": _svg(_SPEAKER + _line("M15.3 9.2a4 4 0 0 1 0 5.6")),
    "vol_mute": _svg(_SPEAKER + _line("M15.5 9.5l5 5M20.5 9.5l-5 5")),
    "vol_up": _svg(_SPEAKER + _line("M15.3 9.2a4 4 0 0 1 0 5.6M18.2 6.6a7.8 7.8 0 0 1 0 10.8")),
    "search": _svg(_line("M10.5 4.5a6 6 0 1 1 0 12a6 6 0 1 1 0-12M15 15l4.8 4.8")),
    "minimize": _svg(_line("M6.5 12h11")),
    "close": _svg(_line("M7 7l10 10M17 7 7 17")),
    "note": _svg(_line("M9 17.5V6l10-2v11.5") +
                 '<circle cx="6.5" cy="17.5" r="2.6" fill="COLOR"/>'
                 '<circle cx="16.5" cy="15.5" r="2.6" fill="COLOR"/>'),
    "plus": _svg(_line("M12 5.5v13M5.5 12h13")),
    "photo": _svg(_line("M4.5 6.5h15v11h-15zM4.8 15.4l4.3-4.1 3.6 3.3 2.3-2.1 4.2 3.8") +
                  '<circle cx="8.9" cy="9.7" r="1.35" fill="COLOR"/>'),
    "film": _svg(_line("M3.8 6.5h16.4v11H3.8zM8 6.5v11M16 6.5v11M3.8 10h4.2M3.8 14h4.2M16 10h4.2M16 14h4.2")),
    "repeat": _svg(_line("M17 2.8l3.2 3.2-3.2 3.2M3.8 10.5v-.5a4 4 0 0 1 4-4h12.4"
                         "M7 21.2l-3.2-3.2 3.2-3.2M20.2 13.5v.5a4 4 0 0 1-4 4H3.8")),
    "repeat_one": _svg(_line("M17 2.8l3.2 3.2-3.2 3.2M3.8 10.5v-.5a4 4 0 0 1 4-4h12.4"
                             "M7 21.2l-3.2-3.2 3.2-3.2M20.2 13.5v.5a4 4 0 0 1-4 4H3.8"
                             "M11.2 10.2l1.2-.9v5.4")),
    "next_photo": _svg(_line("M5.5 12h12.5M12.5 6.5L18 12l-5.5 5.5")),
    "menu": _svg(_line("M4.5 7h15M4.5 12h15M4.5 17h15")),
    "info": _svg(_line("M12 3.5a8.5 8.5 0 1 1 0 17a8.5 8.5 0 1 1 0-17M12 11.2v5.2") +
                 '<circle cx="12" cy="7.9" r="1.3" fill="COLOR"/>'),
    "chevron": _svg(_line("M9.5 6l6 6-6 6")),
    # ícones próprios de cada item do menu (mesmo traço, 24×24)
    "headphones": _svg(_line("M4.2 14.2v-2.4a7.8 7.8 0 0 1 15.6 0v2.4") +
                       '<rect x="3.4" y="13.4" width="4.2" height="6.8" rx="2" fill="COLOR"/>'
                       '<rect x="16.4" y="13.4" width="4.2" height="6.8" rx="2" fill="COLOR"/>'),
    "clapper": _svg(_line("M3.8 9.8 20.2 6.4l.8 3.4L4.6 13.2zM4.6 13.2v6.6h14.8v-9.2") +
                    '<path d="M8.2 9l1.6 2.9M12.6 8.1l1.6 2.9M17 7.2l1.6 2.9" fill="none" '
                    'stroke="COLOR" stroke-width="1.7" stroke-linecap="round"/>'),
    "move": _svg(_line("M12 3.6v16.8M3.6 12h16.8M12 3.6 9.6 6M12 3.6 14.4 6M12 20.4 9.6 18"
                       "M12 20.4 14.4 18M3.6 12 6 9.6M3.6 12 6 14.4M20.4 12 18 9.6M20.4 12 18 14.4")),
    "pin": _svg(_line("M12 20.6s-5.9-5.4-5.9-10A5.9 5.9 0 0 1 17.9 10.6c0 4.6-5.9 10-5.9 10z") +
                '<circle cx="12" cy="10.4" r="2.1" fill="COLOR"/>'),
    "storage": _svg(_line("M4.8 7c0-1.5 3.2-2.7 7.2-2.7s7.2 1.2 7.2 2.7-3.2 2.7-7.2 2.7S4.8 8.5 4.8 7z"
                          "M4.8 7v10c0 1.5 3.2 2.7 7.2 2.7s7.2-1.2 7.2-2.7V7M4.8 12c0 1.5 3.2 2.7 7.2 2.7"
                          "s7.2-1.2 7.2-2.7")),
}
_renderers: dict[tuple[str, str], QSvgRenderer] = {}


MENU_BADGES = {
    "menu_item_0": _svg(
        '<rect width="24" height="24" rx="6" fill="#1DB954"/>'
        '<path d="M5.6 9.3c4.1-1.2 8.7-.9 12.6 1.2" fill="none" stroke="#FFFFFF" stroke-width="2.1" stroke-linecap="round"/>'
        '<path d="M6.8 12.9c3.4-.9 7.2-.7 10.4 1" fill="none" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round"/>'
        '<path d="M7.9 16.2c2.7-.7 5.7-.5 8.1.8" fill="none" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>'
    ),
    "menu_player": _svg(
        '<defs><linearGradient id="am" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#FF5E7E"/><stop offset="1" stop-color="#FA233B"/></linearGradient></defs>'
        '<rect width="24" height="24" rx="6" fill="url(#am)"/>'
        '<path d="M10.2 15.8V8.1l7.1-1.5v7.6" fill="none" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
        '<circle cx="8.3" cy="16.2" r="2.1" fill="#FFFFFF"/>'
        '<circle cx="15.4" cy="14.7" r="2.1" fill="#FFFFFF"/>'
    ),
    "menu_item_4": _svg(
        '<rect width="24" height="24" rx="6" fill="#FF0033"/>'
        '<path d="M9.4 7.7 17 12l-7.6 4.3z" fill="#FFFFFF" stroke="#FFFFFF" stroke-width="1.1" stroke-linejoin="round"/>'
    ),
    "menu_item_5": _svg(
        '<defs><linearGradient id="mv" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#409CFF"/><stop offset="1" stop-color="#0A84FF"/></linearGradient></defs>'
        '<rect width="24" height="24" rx="6" fill="url(#mv)"/>'
        '<path d="M12 5.2v13.6M5.2 12h13.6M12 5.2 9.8 7.5M12 5.2l2.2 2.3M12 18.8l-2.2-2.3M12 18.8l2.2-2.3'
        'M5.2 12l2.3-2.2M5.2 12l2.3 2.2M18.8 12l-2.3-2.2M18.8 12l-2.3 2.2" '
        'fill="none" stroke="#FFFFFF" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "menu_item_1": _svg(
        '<defs><linearGradient id="ph" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#FF9F0A"/><stop offset="0.5" stop-color="#FF375F"/><stop offset="1" stop-color="#5E5CE6"/>'
        '</linearGradient></defs>'
        '<rect width="24" height="24" rx="6" fill="url(#ph)"/>'
        '<circle cx="9.1" cy="8.8" r="1.8" fill="#FFFFFF"/>'
        '<path d="M5.2 16.5l4.1-4.3 3.1 3.1 2.5-2.6 3.9 3.8z" fill="#FFFFFF"/>'
    ),
    "menu_item_2": _svg(
        '<rect width="24" height="24" rx="6" fill="#E60023"/>'
        '<path d="M12.2 5.4c-3.8 0-5.8 2.5-5.8 5.2 0 1.3.7 2.8 1.9 3.3.2.1.3 0 .4-.2l.3-1.1c0-.2 0-.3-.1-.5'
        '-.4-.4-.6-1-.6-1.7 0-2 1.5-3.8 4-3.8 2.2 0 3.5 1.4 3.5 3.3 0 2.5-1.2 4.3-2.9 4.3-.9 0-1.6-.7-1.4-1.7'
        '.3-1.1.8-2.2.8-3 0-.7-.4-1.3-1.2-1.3-.9 0-1.6.9-1.6 2.1 0 .8.3 1.3.3 1.3l-1.1 4.6c-.2 1-.1 2.3 0 2.6'
        ' 0 .1.2.1.3 0 .2-.2 1.4-1.8 1.8-3.3l.6-2.2c.3.6 1.2 1 2.2 1 2.9 0 5-2.7 5-6.1 0-3.2-2.6-5.6-6-5.6z" fill="#FFFFFF"/>'
    ),
    "menu_item_3": _svg(
        '<rect width="24" height="24" rx="6" fill="#0B0B0F"/>'
        '<path d="M14.3 5.2v8.2a2.7 2.7 0 1 1-2.1-2.6V8.6a4.8 4.8 0 1 0 4.3 4.8V9.4a5.2 5.2 0 0 0 3.1 1V8.2a3.3 3.3 0 0 1-3.1-3z" '
        'fill="#25F4EE" transform="translate(-0.7 -0.4)"/>'
        '<path d="M14.3 5.2v8.2a2.7 2.7 0 1 1-2.1-2.6V8.6a4.8 4.8 0 1 0 4.3 4.8V9.4a5.2 5.2 0 0 0 3.1 1V8.2a3.3 3.3 0 0 1-3.1-3z" '
        'fill="#FE2C55" transform="translate(0.7 0.4)"/>'
        '<path d="M14.3 5.2v8.2a2.7 2.7 0 1 1-2.1-2.6V8.6a4.8 4.8 0 1 0 4.3 4.8V9.4a5.2 5.2 0 0 0 3.1 1V8.2a3.3 3.3 0 0 1-3.1-3z" '
        'fill="#FFFFFF"/>'
    ),
    "menu_item_7": _svg(
        '<defs><linearGradient id="st" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#7D7AFF"/><stop offset="1" stop-color="#5E5CE6"/></linearGradient></defs>'
        '<rect width="24" height="24" rx="6" fill="url(#st)"/>'
        '<ellipse cx="12" cy="7.6" rx="5.8" ry="2.2" fill="none" stroke="#FFFFFF" stroke-width="1.6"/>'
        '<path d="M6.2 7.6v8.8c0 1.2 2.6 2.2 5.8 2.2s5.8-1 5.8-2.2V7.6M6.2 12c0 1.2 2.6 2.2 5.8 2.2s5.8-1 5.8-2.2" '
        'fill="none" stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round"/>'
    ),
    "menu_item_8": _svg(
        '<defs><linearGradient id="in" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#8E8E93"/><stop offset="1" stop-color="#48484A"/></linearGradient></defs>'
        '<rect width="24" height="24" rx="6" fill="url(#in)"/>'
        '<circle cx="12" cy="7.6" r="1.4" fill="#FFFFFF"/>'
        '<path d="M12 10.8v6" fill="none" stroke="#FFFFFF" stroke-width="2.1" stroke-linecap="round"/>'
    ),
}
_badge_renderers: dict[str, QSvgRenderer] = {}


def draw_badge_icon(p: QPainter, key: str, rect: QRectF) -> None:
    if key not in _badge_renderers:
        _badge_renderers[key] = QSvgRenderer(QByteArray(MENU_BADGES[key].encode()))
    _badge_renderers[key].render(p, rect)


def draw_icon(p: QPainter, name: str, rect: QRectF, color: str = "#ffffff") -> None:
    key = (name, color)
    if key not in _renderers:
        _renderers[key] = QSvgRenderer(QByteArray(ICONS[name].replace("COLOR", color).encode()))
    _renderers[key].render(p, rect)


def rounded(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def white(alpha: float) -> QColor:
    return QColor(255, 255, 255, max(0, min(255, int(alpha))))


def black(alpha: float) -> QColor:
    return QColor(0, 0, 0, max(0, min(255, int(alpha))))


def ease(x: float) -> float:
    return 4 * x ** 3 if x < .5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def mix_color(a: QColor, b: QColor, t: float) -> QColor:
    """Interpola duas cores (RGBA) sem sair do intervalo."""
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
        round(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def reduce_motion_enabled() -> bool:
    """True quando o sistema pediu para reduzir movimento (Windows)."""
    env = os.environ.get("GXGET_REDUCE_MOTION")
    if env is not None:
        return env.strip() not in ("", "0", "false", "False", "no")
    if sys.platform == "win32":
        try:
            import ctypes
            enabled = ctypes.c_int(1)
            # SPI_GETCLIENTAREAANIMATION: animações de interface do Windows
            if ctypes.windll.user32.SystemParametersInfoW(
                    0x1042, 0, ctypes.byref(enabled), 0):
                return not bool(enabled.value)
        except Exception:
            pass
    return False


def spring_step(x: float, v: float, target: float, dt: float,
                stiffness: float = None, damping: float = None) -> tuple[float, float, bool]:
    """Passo de mola amortecida (subdividido para estabilidade a 60 fps).

    Devolve (posição, velocidade, ainda_animando); pode ser reinterrompida no
    meio mantendo x e v (retarget suave).
    """
    stiff, damp = MOTION_SPRING if stiffness is None else (stiffness, damping or 0.0)
    dt = max(0.0, min(0.1, dt))
    h = 1.0 / 120.0
    while dt > 1e-6:
        s = min(h, dt)
        a = stiff * (target - x) - damp * v
        v += a * s
        x += v * s
        dt -= s
    if abs(target - x) < 0.0015 and abs(v) < 0.015:
        return target, 0.0, False
    return x, v, True


def accent_from(image: QImage) -> QColor:
    """Cor viva predominante da capa; verde do Spotify se a capa for neutra."""
    small = image.scaled(24, 24).convertToFormat(QImage.Format.Format_RGB32)
    buckets: dict[int, list[float]] = {}
    for x in range(24):
        for y in range(24):
            c = small.pixelColor(x, y)
            h, s, v, _ = c.getHsvF()
            if h < 0 or s < .3 or v < .3:
                continue
            item = buckets.setdefault(int(h * 12) % 12, [0, 0, 0, 0])
            weight = s * v
            item[0] += weight
            item[1] += h * weight
            item[2] += s * weight
    if not buckets:
        return QColor(GREEN)
    total, h, s, _ = max(buckets.values(), key=lambda b: b[0])
    return QColor.fromHsvF(min(h / total, .999), min(.85, max(.5, s / total)), .98)


# ---------------- configuração ----------------
def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def startup_link() -> Path:
    return (Path(os.environ.get("APPDATA", str(Path.home()))) /
            "Microsoft/Windows/Start Menu/Programs/Startup" / f"{APP_NAME}.lnk")


def set_autostart(enabled: bool) -> None:
    link = startup_link()
    if not enabled:
        link.unlink(missing_ok=True)
        return
    q = lambda v: "'" + str(v).replace("'", "''") + "'"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(link)});"
              f"$s.TargetPath={q(pythonw)};"
              f"$s.Arguments='\"' + {q(BASE / 'widget.py')} + '\"';"
              f"$s.WorkingDirectory={q(BASE)};$s.IconLocation={q(str(ICON_PATH) + ',0')};$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", script],
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15)


# ---------------- fotos ----------------
PHOTO_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
VIDEO_EXTS = {".mp4", ".webm", ".mov"}
MEDIA_EXTS = PHOTO_EXTS | VIDEO_EXTS
PHOTO_FILTER = "Imagens e GIFs (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;GIF animado (*.gif)"


def is_photo(path: Path) -> bool:
    return path.suffix.lower() in PHOTO_EXTS


def is_media(path: Path) -> bool:
    return path.suffix.lower() in MEDIA_EXTS


def import_photo(src: Path) -> str | None:
    """Copia uma foto para a pasta do GxGet.

    Devolve o nome do arquivo salvo (pode ganhar sufixo se já existir um com o
    mesmo nome), "" se ela já estiver na pasta, ou None se não for uma imagem válida.
    """
    try:
        if not src.is_file() or not is_photo(src):
            return None
        folder = PHOTO_DIR.resolve()
        if src.resolve().parent == folder:
            return ""  # já está na pasta do GxGet
        reader = QImageReader(str(src))
        if not reader.canRead() or not reader.size().isValid():
            return None
        PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        target = folder / src.name
        if target.exists():
            try:
                if target.read_bytes() == src.read_bytes():
                    return ""
            except OSError:
                pass
            n = 1
            while (folder / f"{src.stem}-{n}{src.suffix}").exists():
                n += 1
            target = folder / f"{src.stem}-{n}{src.suffix}"
        shutil.copy2(src, target)
        return target.name
    except OSError:
        return None


class Photos:
    """Lista as fotos (e GIFs animados) da pasta do GxGet e carrega cada uma só quando vai aparecer."""

    MAX_RAW = 4
    MAX_ANIM = 2
    ANIM_PIXEL_BUDGET = 40_000_000  # ~160 MB no pior caso para GIFs animados

    def __init__(self, directory: Path | None = None, include_videos: bool = False):
        self.paths: list[Path] = []
        root = Path(directory) if directory is not None else PHOTO_DIR
        if root.is_dir():
            for f in sorted(root.iterdir()):
                if not f.is_file():
                    continue
                ext = f.suffix.lower()
                if include_videos and ext in VIDEO_EXTS:
                    self.paths.append(f)
                    continue
                if ext not in PHOTO_EXTS:
                    continue
                try:
                    reader = QImageReader(str(f))
                    if reader.canRead() and reader.size().isValid():
                        self.paths.append(f)
                except OSError:
                    continue
        self.names: list[str] = [f.name for f in self.paths]
        self._raw: dict[int, QImage] = {}
        self._cache: dict[tuple, tuple[QPixmap, QPixmap] | QPixmap] = {}
        self._deck: list[int] = []
        self._anim: dict[int, tuple[list[QImage], list[float], float]] = {}
        self._anim_kind: dict[int, bool] = {}
        self.speed = 1.0  # velocidade dos GIFs animados (1.0 = normal)

    @property
    def count(self) -> int:
        return len(self.paths)

    def is_video(self, index: int) -> bool:
        return 0 <= index < len(self.paths) and self.paths[index].suffix.lower() in VIDEO_EXTS

    def _reader(self, path: Path) -> QImageReader:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        return reader

    def image(self, index: int) -> QImage:
        if self.is_video(index):
            return self._placeholder()
        image = self._raw.get(index)
        if image is None:
            image = self._reader(self.paths[index]).read()
            if image.isNull():
                image = self._placeholder()
            if len(self._raw) >= self.MAX_RAW:
                self._raw.pop(next(iter(self._raw)))
            self._raw[index] = image
        return image

    def is_animated(self, index: int) -> bool:
        """True para GIFs com mais de um quadro (só lê os metadados, não decodifica)."""
        if self.is_video(index):
            return False
        if index not in self._anim_kind:
            try:
                reader = QImageReader(str(self.paths[index]))
                self._anim_kind[index] = bool(reader.supportsAnimation() and reader.imageCount() > 1)
            except OSError:
                self._anim_kind[index] = False
        return self._anim_kind[index]

    def _animation(self, index: int):
        if index in self._anim:
            return self._anim[index]
        if not self.is_animated(index):
            return None
        reader = self._reader(self.paths[index])
        frames: list[QImage] = []
        ends: list[float] = []
        total = 0.0
        used_px = 0
        while len(frames) < 400:  # trava de segurança para GIFs enormes
            frame = reader.read()
            if frame.isNull():
                break
            used_px += frame.width() * frame.height()
            if len(frames) >= 2 and used_px > self.ANIM_PIXEL_BUDGET:
                break  # GIF muito grande: toca só o começo em vez de lotar a memória
            delay = reader.nextImageDelay()
            if delay < 20:
                delay = 100  # atraso 0/1 centésimo: navegadores usam 100 ms
            delay = min(int(delay), 5000)
            frames.append(frame)
            total += delay
            ends.append(total)
        if len(frames) < 2:
            self._anim_kind[index] = False
            return None
        if len(self._anim) >= self.MAX_ANIM:
            self._anim.pop(next(iter(self._anim)))
        self._anim[index] = (frames, ends, total)
        return self._anim[index]

    def frame_index(self, index: int, elapsed: float = 0.0) -> int:
        anim = self._animation(index)
        if anim is None or anim[2] <= 0:
            return 0
        _, ends, total = anim
        t = (max(0.0, elapsed) * 1000.0 * self.speed) % total
        for i, end in enumerate(ends):
            if t < end:
                return i
        return 0

    def frame(self, index: int, elapsed: float = 0.0) -> tuple[QImage, int]:
        anim = self._animation(index)
        if anim is None or anim[2] <= 0:
            return self.image(index), 0
        idx = self.frame_index(index, elapsed)
        return anim[0][idx], idx

    @staticmethod
    def _placeholder() -> QImage:
        image = QImage(590, 680, QImage.Format.Format_RGB32)
        p = QPainter(image)
        g = QLinearGradient(0, 0, 590, 680)
        g.setColorAt(0, QColor(45, 40, 80))
        g.setColorAt(1, QColor(12, 14, 24))
        p.fillRect(image.rect(), g)
        p.end()
        return image

    def clear(self) -> None:
        self._cache.clear()

    def get(self, index: int, w: float, h: float, dpr: float,
            elapsed: float = 0.0, free: tuple | None = None) -> tuple[QPixmap, QPixmap]:
        """(nítida com 8% de folga para o movimento, desfocada para o vidro).

        free = (zoom, cx, cy) aplica o ajuste livre (recorte do arquivo original).
        """
        image, frame_no = self.frame(index, elapsed)
        if free is not None:
            zoom, cx, cy = free
            tw, th = max(1, round(w * dpr)), max(1, round(h * dpr))
            key = (index, tw, th, frame_no, "free", round(float(zoom), 3),
                   round(float(cx), 4), round(float(cy), 4))
            if key not in self._cache:
                iw, ih = max(1, image.width()), max(1, image.height())
                src = video_crop_rect(iw, ih, None, tw, th, zoom, cx, cy)
                canvas = QImage(tw, th, QImage.Format.Format_ARGB32_Premultiplied)
                canvas.fill(Qt.GlobalColor.transparent)
                painter = QPainter(canvas)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(QRectF(0, 0, tw, th), image, src)
                painter.end()
                sharp = QPixmap.fromImage(canvas)
                blur = canvas
                smooth = Qt.TransformationMode.SmoothTransformation
                for width in (160, 64, 28):
                    blur = blur.scaledToWidth(width, smooth)
                for width in (56, 120, 260):
                    blur = blur.scaledToWidth(width, smooth)
                if len(self._cache) >= 12:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[key] = (sharp, QPixmap.fromImage(blur))
            return self._cache[key]
        tw, th = int(w * dpr * 1.08), int(h * dpr * 1.08)
        key = (index, tw, th, frame_no)
        if key not in self._cache:
            scaled = image.scaled(
                tw, th, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            sharp = scaled.copy((scaled.width() - tw) // 2, (scaled.height() - th) // 2, tw, th)
            blur = sharp
            smooth = Qt.TransformationMode.SmoothTransformation
            for width in (160, 64, 28):
                blur = blur.scaledToWidth(width, smooth)
            for width in (56, 120, 260):
                blur = blur.scaledToWidth(width, smooth)
            if len(self._cache) >= 12:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (QPixmap.fromImage(sharp), QPixmap.fromImage(blur))
        return self._cache[key]

    def soft(self, index: int, w: float, h: float, dpr: float, elapsed: float = 0.0) -> QPixmap:
        """Foto inteira no tamanho pedido, com laterais e base esfumadas."""
        tw, th = round(w * dpr), round(h * dpr)
        image, frame_no = self.frame(index, elapsed)
        key = (index, tw, th, "soft", frame_no)
        if key not in self._cache:
            canvas = QImage(tw, th, QImage.Format.Format_ARGB32_Premultiplied)
            canvas.fill(Qt.GlobalColor.transparent)
            p = QPainter(canvas)
            p.drawImage(0, 0, image.scaled(
                tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            for horizontal in (True, False):
                g = QLinearGradient(0, 0, tw if horizontal else 0, 0 if horizontal else th)
                g.setColorAt(0, black(0 if horizontal else 255))
                g.setColorAt(.08, black(255))
                g.setColorAt(.9, black(255))
                g.setColorAt(1, black(0))
                p.fillRect(canvas.rect(), g)
            p.end()
            if len(self._cache) >= 12:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = QPixmap.fromImage(canvas)
        return self._cache[key]

    def next_index(self, current: int) -> int:
        if self.count < 2:
            return current
        if not self._deck:
            self._deck = [i for i in range(self.count) if i != current]
            random.shuffle(self._deck)
        return self._deck.pop()


class SearchBox(QLineEdit):
    """Campo de busca: Enter abre a pesquisa no Spotify, Esc só fecha o campo."""

    def __init__(self, parent, on_close):
        super().__init__(parent)
        self.on_close = on_close
        self.setPlaceholderText("Procurar música ou artista…")
        self.setMaxLength(120)
        self.hide()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            e.accept()
            self.on_close()
            return
        if e.key() == Qt.Key.Key_Down and hasattr(self.parent(), "_focus_search_results"):
            if self.parent()._focus_search_results():
                e.accept()
                return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if e.reason() != Qt.FocusReason.PopupFocusReason:
            QTimer.singleShot(0, self._check_close)

    def _check_close(self) -> None:
        if not self.isVisible():
            return
        if not (hasattr(self.parent(), "_keep_search_open") and self.parent()._keep_search_open()):
            self.on_close()


class SearchResultsList(QListWidget):
    """Lista de resultados da pesquisa dentro do widget."""

    def __init__(self, parent, on_close):
        super().__init__(parent)
        self.on_close = on_close

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            e.accept()
            self.on_close()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if e.reason() != Qt.FocusReason.PopupFocusReason:
            QTimer.singleShot(0, self._check_close)

    def _check_close(self) -> None:
        if not self.isVisible():
            return
        if not (hasattr(self.parent(), "_keep_search_open") and self.parent()._keep_search_open()):
            self.on_close()


class MenuPanel(QWidget):
    """Gaveta do menu como janela própria, aberta AO LADO do cartão (fora do app).

    É uma janela Popup (recebe o mouse enquanto aberta; clique fora ou Esc
    fecham) com pintura translúcida própria; quem desenha é o Widget dono,
    reaproveitando cores, fontes e ícones do cartão.
    """

    def __init__(self, owner: "Widget"):
        super().__init__(owner, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.owner = owner
        self.pressed = ""
        self.slide = 1       # +1: painel à esquerda do cartão (padrão); -1: à direita
        self.margin = 12     # folga translúcida ao redor do painel para a sombra suave
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def content_rect(self) -> QRectF:
        """Área útil do painel (sem a margem da sombra), em coordenadas da janela."""
        m = self.margin
        return QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

    def unit(self) -> float:
        """Escala do conteúdo: acompanha o cartão e encolhe se a tela limitar a altura."""
        cr = self.content_rect()
        return max(0.5, min(self.owner.s, cr.height() / MENU_MIN_H))

    def prepare(self) -> None:
        """Redimensiona e posiciona o painel À ESQUERDA do cartão, dentro da tela."""
        o = self.owner
        s = o.s
        m = max(8, round(12 * s))
        self.margin = m
        c = o.card().translated(o.x(), o.y())  # cartão em coordenadas da tela
        screen = (QGuiApplication.screenAt(c.center().toPoint()) or o.screen()
                  or QGuiApplication.primaryScreen())
        area = screen.availableGeometry()
        card_h = max(120, round(o.card().height()))
        cw = max(176, round(MENU_W * s))
        max_ch = max(180, area.height() - 2 * m - 8)
        ch = max(180, min(max(card_h, round(MENU_MIN_H * s)), max_ch))
        self.setFixedSize(cw + 2 * m, ch + 2 * m)
        gap = max(4, round(8 * s))
        left_x = int(c.left()) - gap - self.width()
        right_x = int(c.right()) + gap
        if left_x >= area.left():
            x, self.slide = left_x, 1      # à esquerda (lado padrão)
        elif right_x + self.width() <= area.right() + 1:
            x, self.slide = right_x, -1    # sem espaço à esquerda: abre à direita
        else:
            # sem espaço inteiro de um dos lados: usa o lado mais folgado e encosta na tela
            if (c.left() - area.left()) >= (area.right() - c.right()):
                x, self.slide = max(area.left(), left_x), 1
            else:
                x, self.slide = min(area.right() - self.width() + 1, right_x), -1
        y = max(area.top(), min(int(c.top()) - m, area.bottom() - self.height() + 1))
        self.move(int(x), int(y))

    def _name_at(self, pos: QPointF) -> str:
        cr = self.content_rect()
        if not cr.contains(pos):
            return ""
        local = pos - cr.topLeft()
        return self.owner._menu_hit_local(local, cr.width(), cr.height())

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        self.owner._paint_menu_panel(p, self)
        p.end()

    def mouseMoveEvent(self, e) -> None:
        name = self._name_at(e.position())
        self.owner.hot = name
        self.owner._cursor_for(name)

    def leaveEvent(self, _) -> None:
        if self.owner.hot.startswith("menu"):
            self.owner.hot = ""
        self.owner.menu_pressed = ""

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            name = self._name_at(e.position())
            self.pressed = name
            if name:
                self.owner.menu_pressed = name
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pressed, self.pressed = self.pressed, ""
        self.owner.menu_pressed = ""
        if pressed and self._name_at(e.position()) == pressed and self.owner.menu_open:
            self.owner.click(pressed)

    def wheelEvent(self, e) -> None:
        e.accept()  # com o menu aberto a roda não mexe no volume do cartão

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.owner.close_menu()
            e.accept()
            return
        super().keyPressEvent(e)

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        # fechou por clique fora/ESC do próprio Popup: mantém o estado do app coerente
        if self.owner.menu_open and not self.owner._closing_menu:
            self.owner.close_menu()


class StorageDialog(QDialog):
    """Tela 'Armazenamento e limpeza' no sistema visual do app.

    Sem moldura, em vidro translúcido, e com morph: nasce do item do menu que
    a acionou e volta para o mesmo lugar ao fechar. Preserva os mesmos textos,
    botões e ações do diálogo anterior.
    """

    W = 480
    PAD = 24
    SHADOW = 22
    BTN_H = 36
    BTN_GAP = 8

    BUTTONS = (
        ("tt", "Limpar TikTok", "normal"),
        ("pin", "Limpar Pinterest", "normal"),
        ("clip", "Limpar videoclipes", "normal"),
        ("all", "Limpar todos os downloads", "danger"),
        ("open", "Abrir pasta", "ghost"),
        ("close", "Fechar", "primary"),
    )

    def __init__(self, owner: "Widget", text: str, source_rect: QRectF | None = None):
        super().__init__(owner, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.owner = owner
        self.text = text
        self.action = ""
        self._accent = QColor(owner.accent)
        self._t = 0.0
        self._started = False
        self._closing = False
        self._anim_done = None
        self._hot = self._pressed = ""
        self._focused = "close"
        self.setWindowTitle("Armazenamento e limpeza")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setModal(True)

        self._hover = {k: 0.0 for k in (*[b[0] for b in self.BUTTONS], "window_close")}
        self._press = {k: 0.0 for k in self._hover}

        body_font = self._font(11.5)
        self._body_h = QFontMetricsF(body_font).boundingRect(
            QRectF(0, 0, self.W - 2 * self.PAD, 2000),
            int(Qt.TextFlag.TextWordWrap), text).height()
        self._content_h = round(self.PAD + 48 + 16 + self._body_h + 20
                                + 3 * self.BTN_H + 2 * self.BTN_GAP + self.PAD)

        # alvo: centralizado sobre o cartão, dentro da área útil da tela
        card = owner.card().translated(owner.x(), owner.y())
        screen = (QGuiApplication.screenAt(card.center().toPoint()) or owner.screen()
                  or QGuiApplication.primaryScreen())
        area = screen.availableGeometry() if screen is not None else None
        tx = card.center().x() - self.W / 2
        ty = card.center().y() - self._content_h / 2
        if area is not None:
            tx = max(area.left() + 8, min(tx, area.right() - self.W - 8))
            ty = max(area.top() + 8, min(ty, area.bottom() - self._content_h - 8))
        target = QRectF(round(tx), round(ty), self.W, self._content_h)
        if source_rect is None or source_rect.width() <= 0 or source_rect.height() <= 0:
            source_rect = QRectF(target.center().x() - 14, target.center().y() - 14, 28, 28)
        union = source_rect.united(target).adjusted(-self.SHADOW, -self.SHADOW,
                                                    self.SHADOW, self.SHADOW)
        self.setGeometry(int(union.left()), int(union.top()),
                         int(union.width()), int(union.height()))
        off = union.topLeft()
        self._source_local = source_rect.translated(-off)
        self._target_local = target.translated(-off)

        # geometria dos botões (em coordenadas da janela, na posição final)
        dx, dy = self._target_local.left(), self._target_local.top()
        gx = dx + self.PAD
        gy = dy + self.PAD + 48 + 16 + self._body_h + 20
        col_w = (self.W - 2 * self.PAD - self.BTN_GAP) / 2
        self._rects: dict[str, QRectF] = {}
        for i, (key, _label, _kind) in enumerate(self.BUTTONS):
            col, row = i % 2, i // 2
            self._rects[key] = QRectF(gx + col * (col_w + self.BTN_GAP),
                                      gy + row * (self.BTN_H + self.BTN_GAP),
                                      col_w, self.BTN_H)
        self._close_rect = QRectF(dx + self.W - self.PAD - 28, dy + self.PAD, 28, 28)
        self._body_top = dy + self.PAD + 48 + 16

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_done)
        self._timer = QTimer(self, interval=16, timeout=self._tick)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)

    def _font(self, px: float, weight=QFont.Weight.Normal) -> QFont:
        font = QFont("Segoe UI Variable Display")
        font.setFamilies(["Segoe UI Variable Display", "Segoe UI"])
        font.setPixelSize(max(8, round(px)))
        font.setWeight(weight)
        return font

    # ----- animação / ciclo de vida -----
    def showEvent(self, e) -> None:
        super().showEvent(e)
        if self._started:
            return
        self._started = True
        self._timer.start()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self._animate_to(1.0, int(DUR["screen"] * 1000))

    def _animate_to(self, target: float, ms: int, done=None) -> None:
        self._anim_done = done
        try:
            self._anim.stop()
        except RuntimeError:
            pass
        if reduce_motion_enabled() or ms <= 0:
            self._t = target
            self.update()
            if done is not None:
                self._anim_done = None
                done()
            return
        self._anim.setStartValue(float(self._t))
        self._anim.setEndValue(float(target))
        self._anim.setDuration(max(1, ms))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic if target > self._t
                                  else QEasingCurve.Type.InCubic)
        self._anim.start()

    def _on_anim(self, value) -> None:
        self._t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_anim_done(self) -> None:
        done, self._anim_done = self._anim_done, None
        if done is not None:
            done()

    def _activate(self, key: str) -> None:
        if self._closing:
            return
        if key == "window_close":
            key = "close"
        self._closing = True
        self.action = "" if key == "close" else key
        self._animate_to(0.0, int(0.22 * 1000), self._finish_close)

    def _finish_close(self) -> None:
        self._timer.stop()
        if self.action:
            self.accept()
        else:
            self.reject()

    def closeEvent(self, e) -> None:
        if not self._closing and self.isVisible():
            e.ignore()
            self._activate("close")
        else:
            super().closeEvent(e)

    def _tick(self) -> None:
        changed = False
        for k in self._hover:
            target = 1.0 if (self._hot == k and not self._closing and self._t > .9) else 0.0
            cur = self._hover[k]
            new = cur + (target - cur) * 0.4
            if abs(target - new) < .01:
                new = target
            if new != cur:
                self._hover[k] = new
                changed = True
        for k in self._press:
            target = 1.0 if self._pressed == k else 0.0
            cur = self._press[k]
            new = cur + (target - cur) * 0.45
            if abs(target - new) < .01:
                new = target
            if new != cur:
                self._press[k] = new
                changed = True
        if changed:
            self.update()

    # ----- mouse e teclado -----
    def _name_at(self, pos: QPointF) -> str:
        if self._t < .9 or self._closing:
            return ""
        if self._close_rect.contains(pos):
            return "window_close"
        for key, _label, _kind in self.BUTTONS:
            if self._rects[key].contains(pos):
                return key
        return ""

    def mouseMoveEvent(self, e) -> None:
        self._hot = self._name_at(e.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._hot
                       else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, _) -> None:
        self._hot = ""

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            name = self._name_at(e.position())
            if name:
                self._pressed = name
                e.accept()
                return
        e.ignore()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pressed, self._pressed = self._pressed, ""
        if pressed and self._name_at(e.position()) == pressed:
            self._activate(pressed)

    def keyPressEvent(self, e) -> None:
        key = e.key()
        if key == Qt.Key.Key_Escape:
            self._activate("close")
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._activate(self._focused)
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            keys = [b[0] for b in self.BUTTONS]
            step = -1 if key == Qt.Key.Key_Backtab else 1
            if self._focused in keys:
                self._focused = keys[(keys.index(self._focused) + step) % len(keys)]
            else:
                self._focused = keys[0]
            self.update()
            return
        super().keyPressEvent(e)

    # ----- pintura -----
    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                         | QPainter.RenderHint.SmoothPixmapTransform)
        t = max(0.0, min(1.0, self._t))
        src, dst = self._source_local, self._target_local
        rect = QRectF(src.x() + (dst.x() - src.x()) * t,
                      src.y() + (dst.y() - src.y()) * t,
                      src.width() + (dst.width() - src.width()) * t,
                      src.height() + (dst.height() - src.height()) * t)
        op = min(1.0, max(0.0, t * 1.35))
        radius = RADII["sm"] + (RADII["xl"] - RADII["sm"]) * t
        p.setOpacity(op)

        # sombra em camadas (respeitando a margem da janela)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(8, 0, -1):
            grow = i * self.SHADOW / 8.0
            alpha = int(40 * (1 - i / 9.0) ** 1.8) + 2
            p.setBrush(black(alpha))
            p.drawRoundedRect(rect.adjusted(-grow, -grow + 3, grow, grow + 3),
                              radius + grow, radius + grow)

        # vidro fosco
        accent = self._accent
        ar, ag, ab = accent.red(), accent.green(), accent.blue()
        path = rounded(rect, radius)
        p.save()
        p.setClipPath(path)
        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, SURFACE["hi"])
        bg.setColorAt(0.5, SURFACE["base"])
        bg.setColorAt(1.0, SURFACE["lo"])
        p.fillRect(rect, bg)
        glow = QRadialGradient(QPointF(rect.left() + 36, rect.top() - 12), rect.width() * 0.9)
        glow.setColorAt(0.0, QColor(ar, ag, ab, 58))
        glow.setColorAt(0.55, QColor(ar, ag, ab, 12))
        glow.setColorAt(1.0, QColor(ar, ag, ab, 0))
        p.fillRect(rect, glow)
        sheen = QLinearGradient(0, rect.top(), 0, rect.top() + 96)
        sheen.setColorAt(0.0, white(24))
        sheen.setColorAt(1.0, white(0))
        p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 96), sheen)
        p.restore()

        edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        edge.setColorAt(0.0, white(SURFACE["border"]))
        edge.setColorAt(0.4, white(28))
        edge.setColorAt(1.0, white(18))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(edge), 1.0))
        p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), radius, radius)

        content = max(0.0, min(1.0, (t - .3) / .7))
        if content > 0.01:
            p.setOpacity(op * content)
            p.save()
            p.setClipPath(rounded(rect, radius))
            self._paint_content(p)
            p.restore()
        p.end()

    def _paint_content(self, p: QPainter) -> None:
        dx, dy = self._target_local.left(), self._target_local.top()
        accent = self._accent

        # cabeçalho
        badge = QRectF(dx + self.PAD, dy + self.PAD, 40, 40)
        draw_badge_icon(p, "menu_item_7", badge)
        title = QRectF(dx + self.PAD + 52, dy + self.PAD - 2, self.W - 2 * self.PAD - 52 - 40, 24)
        p.setPen(white(246))
        p.setFont(self._font(17, QFont.Weight.DemiBold))
        p.drawText(title, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "Armazenamento e limpeza")
        sub = QRectF(title.left(), title.bottom() + 1, title.width(), 18)
        p.setPen(white(SURFACE["text_dim"]))
        p.setFont(self._font(11, QFont.Weight.Medium))
        p.drawText(sub, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   "O que o GxGet está guardando no computador")

        # fechar (X) do cabeçalho
        cl = self._close_rect
        hov, pr = self._hover["window_close"], self._press["window_close"]
        p.save()
        c = cl.center()
        sc = 1 - 0.03 * pr
        p.translate(c)
        p.scale(sc, sc)
        p.translate(-c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white(24 + 42 * hov))
        p.drawEllipse(cl)
        draw_icon(p, "close", cl.adjusted(8, 8, -8, -8),
                  "#ffffff" if hov > .1 else "#b8bcc8")
        p.restore()

        # texto do resumo
        body = QRectF(dx + self.PAD, self._body_top, self.W - 2 * self.PAD, self._body_h + 4)
        p.setPen(white(205))
        p.setFont(self._font(11.5))
        p.drawText(body, int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)
                   | int(Qt.AlignmentFlag.AlignTop), self.text)

        # botões
        for key, label, kind in self.BUTTONS:
            rect = self._rects[key]
            hov, pr = self._hover[key], self._press[key]
            p.save()
            c = rect.center()
            p.translate(c.x(), c.y() - 1.0 * hov)
            sc = 1 - 0.03 * pr
            p.scale(sc, sc)
            p.translate(-c.x(), -c.y())
            rr = 10.0
            p.setPen(Qt.PenStyle.NoPen)
            if kind == "primary":
                col = QColor(accent)
                col = col.lighter(int(100 + 14 * hov))
                p.setBrush(col)
                p.drawRoundedRect(rect, rr, rr)
                txt = QColor("#101014")
            elif kind == "danger":
                p.setBrush(QColor(255, 69, 58, int(34 + 26 * hov)))
                p.drawRoundedRect(rect, rr, rr)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(255, 69, 58, int(70 + 55 * hov)), 1.0))
                p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), rr, rr)
                txt = SURFACE["danger"]
            elif kind == "ghost":
                p.setBrush(white(int(8 + 16 * hov)))
                p.drawRoundedRect(rect, rr, rr)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(white(34 + 26 * hov), 1.0))
                p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), rr, rr)
                txt = white(230)
            else:
                p.setBrush(white(int(22 + 18 * hov)))
                p.drawRoundedRect(rect, rr, rr)
                txt = white(238)
            if self.hasFocus() and self._focused == key:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 170), 1.5))
                p.drawRoundedRect(rect.adjusted(-1.5, -1.5, 1.5, 1.5), rr + 1.5, rr + 1.5)
            p.setPen(txt)
            p.setFont(self._font(11.5, QFont.Weight.DemiBold
                                 if kind in ("primary", "danger") else QFont.Weight.Medium))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
            p.restore()


# ---------------- janela ----------------
class Widget(QWidget):
    video_mode_changed = Signal(bool)
    adjust_free_changed = Signal(bool)
    local_player_changed = Signal(bool)
    spotify_cover_loaded = Signal(str, str, bytes)  # título, artista, capa (baixada em segundo plano)
    _search_thumb_ready = Signal(int, int, bytes)
    BUTTONS = ("search", "volume", "mute", "slider", "prev", "play", "next", "repeat",
               "minimize", "close", "add", "add_top", "next_photo", "menu_btn")
    TIPS = {"search": "Procurar música (Ctrl+F)", "volume": "Volume", "mute": "Silenciar", "prev": "Anterior",
            "play": "Tocar / pausar", "next": "Próxima", "repeat": "Repetir música",
            "minimize": "Minimizar (Ctrl+M)", "close": "Fechar",
            "add": "Adicionar fotos (Ctrl+O)", "add_top": "Adicionar fotos (Ctrl+O)",
            "next_photo": "Próxima foto", "adjust_done": "Concluir o ajuste livre",
            "menu_btn": "Menu", "menu_close": "Fechar menu",
            "menu_item_0": "Procurar música (Spotify, YouTube, SoundCloud ou link)",
            "menu_player": "Tocar as músicas no player local do app, separado do Spotify",
            "menu_item_1": "Adicionar fotos", "menu_item_2": "Pesquisar no Pinterest",
            "menu_item_3": "Vídeo do TikTok (link ou pesquisa)",
            "menu_item_4": "Ligar/desligar o videoclipe", "menu_item_5": "Ligar/desligar o ajuste livre (fotos, GIFs e vídeos)",
            "menu_item_7": "Armazenamento e limpeza", "menu_item_8": f"Sobre o {APP_NAME}",
            **{f"menu_fmt_{key}": f"Formato do widget: {name}" for name, key, _ in FORMATS},
            **{speed_key(v): f"Velocidade dos GIFs e vídeos: {speed_label(v)}" for v in PLAY_SPEEDS},
            **{f"menu_fps_{v}": f"Fluidez do vídeo: {v} fps" for v in VIDEO_FPS}}

    def __init__(self, backend: SpotifyBackend):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.backend = backend
        self.config = load_config()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(ICON_PATH)))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self.card_w = int(self.config.get("width", 300))
        self.opacity = float(self.config.get("opacity", 1.0))
        self.topmost = bool(self.config.get("topmost", True))
        self.motion = bool(self.config.get("motion", True))
        fmt = str(self.config.get("format", DEFAULT_FORMAT) or DEFAULT_FORMAT)
        self.format = fmt if fmt in FORMAT_ASPECT else DEFAULT_FORMAT
        try:
            speed = float(self.config.get("play_speed", 1.0) or 1.0)
        except (TypeError, ValueError):
            speed = 1.0
        self.play_speed = min(PLAY_SPEEDS, key=lambda v: abs(v - speed))

        self.photos = Photos()
        self.photos.speed = self.play_speed
        self._photo_snapshot = self._photo_folder_snapshot()
        self.index = 0
        self.next_index_: int | None = None
        self.transition = "fade"
        self.progress = 0.0
        self.paused_show = False
        self.born = [time.monotonic(), time.monotonic()]  # início do movimento (atual, próxima)

        self.state = TrackState()
        self.state_at = time.monotonic()
        self.cover: QPixmap | None = None
        self.cover_image: QImage | None = None
        self.accent = QColor(GREEN)
        self.text_anim = 1.0
        self.reveal = 0.0
        self.hover = {b: 0.0 for b in self.BUTTONS + ("grip", "bar", "adjust_done")}
        # gaveta lateral (menu visual): janela própria ao lado do cartão
        self.menu_open = False
        self.menu_anim = 0.0      # posição da mola (0 fechado .. 1 aberto)
        self.menu_vel = 0.0
        self.menu_pressed = ""
        self._menu_open_t0 = 0.0
        self._menu_item_anim = [0.0] * len(MENU_ITEMS)
        self._menu_press = {name: 0.0 for name in
                            ("menu_close", *MENU_CHIP_KEYS, *(k for k, *_ in MENU_ITEMS))}
        self._menu_switch_anim = {"menu_item_4": 0.0, "menu_item_5": 0.0, "menu_player": 0.0}
        self._menu_chip_anim = {key: 0.0 for key in MENU_CHIP_KEYS}
        self._menu_pill: dict[str, tuple[float, float]] = {}
        self.menu_panel: MenuPanel | None = None
        self._closing_menu = False
        self._menu_card_pos: tuple[int, int] | None = None
        for key in ("menu_close", "menu_item_6"):
            self.hover[key] = 0.0
        for key, *_ in MENU_ITEMS:
            self.hover[key] = 0.0
        for value in VIDEO_FPS:
            self.hover[f"menu_fps_{value}"] = 0.0
        for key in MENU_CHIP_KEYS:
            self.hover[key] = 0.0
        self.pressed = ""
        self.hot = ""
        self.drag = None
        self.toast = ""
        self.toast_until = 0.0
        self._eq_phase = 0.0
        self.boost = Boost()
        self.search: SearchBox | None = None
        self.glow = bool(self.config.get("glow", True))
        # player local: toca as músicas no próprio widget, separado do Spotify
        # força False (padrão: Spotify) — ignora config antigo que podia ter true
        self.local_player = False
        self.config["local_player"] = False
        self.energy, self.peak, self.spin = 0.0, .2, 0.0
        self._meter_silent = 0.0
        self.search_open = False
        self.search_kind = "spotify"   # "spotify" (lupa) ou "pinterest"
        self.boost_at = 0.0
        self._boost_hint = False
        self.vol_open = False
        self.vol_pin = False       # aberta pelo clique (não expira sozinha)
        self.vol_anim = 0.0
        self.vol_until = 0.0
        self._volume_set_at = 0.0  # última vez que o widget mandou o volume ao Spotify
        self.knob, self.knob_v = 0.0, 0.0        # posição (em %) e velocidade
        self.squeeze, self.squeeze_v = 0.0, 0.0        # quanto a bolinha está "agarrada"
        self.over = 0.0                          # elástico além das pontas (px)
        self._mask: QImage | None = None
        self._buffer: QImage | None = None
        self._shadow: QPixmap | None = None
        self._tick_at = time.monotonic()

        # videoclipe (toca no lugar das fotos quando ativado)
        self.video_mode = bool(self.config.get("video", False)) and HAS_VIDEO
        try:
            self.video_offset = float(self.config.get("video_offset", 0.0) or 0.0)
        except (TypeError, ValueError):
            self.video_offset = 0.0
        # ajuste livre do vídeo no fundo (arrastar para mover, roda para zoom)
        self.adjust_free = False
        try:
            fps = int(self.config.get("video_fps", 60) or 60)
        except (TypeError, ValueError):
            fps = 60
        self.video_fps = fps if fps in VIDEO_FPS else 60
        # estados iniciais das animações do menu (sem animar no primeiro abrir)
        for key, active in (("menu_item_4", self.video_mode), ("menu_item_5", self.adjust_free),
                            ("menu_player", self.local_player)):
            self._menu_switch_anim[key] = 1.0 if active else 0.0
        active_blocks = {
            "menu_format": f"menu_fmt_{self.format}",
            "menu_speed": speed_key(self.play_speed),
            "menu_fps": f"menu_fps_{self.video_fps}",
        }
        for block_key, _label, chips in MENU_SEGMENTS:
            idx = 0
            for i, (chip_key, _text) in enumerate(chips):
                if chip_key == active_blocks[block_key]:
                    idx = i
                    self._menu_chip_anim[chip_key] = 1.0
            self._menu_pill[block_key] = (float(idx), 0.0)
        self.video_key = ""
        self.video_clip: dict | None = None
        self.video_status = "idle"      # idle | searching | downloading | loading | playing | error
        self.video_message = ""
        self.video_progress = 0.0
        self._video_req = 0
        self._video_allow_retry = True
        self._last_video_seek = 0.0
        self._last_video_sync = 0.0
        self._video_paused_by_hide = False
        self.video_player: VideoPlayer | None = None
        self.video_resolver: ClipResolver | None = None
        if HAS_VIDEO:
            self.video_player = VideoPlayer(self)
            self.video_player.set_max_fps(self.video_fps)
            self.video_resolver = ClipResolver(VIDEO_CACHE_DIR, self)
            self.video_player.frame_ready.connect(self._on_video_frame)
            self.video_player.loaded.connect(self._on_video_loaded)
            self.video_player.failed.connect(self._on_video_failed)
            self.video_resolver.resolved.connect(self._on_clip_resolved)
            self.video_resolver.failed.connect(self._on_clip_failed)
            self.video_resolver.progress.connect(self._on_clip_progress)

        # Pinterest: fotos, GIFs e vídeos aleatórios de uma pesquisa (em segundo plano, em cache)
        self.pin_mode = False
        self.pin_videos = bool(self.config.get("pinterest_videos", True)) and HAS_VIDEO
        self._pin_video_path = ""
        self._pin_restart_at = 0.0    # último reinício do vídeo único (TikTok/Pinterest)
        self._pin_keepalive_at = 0.0  # último empurrão para o vídeo não ficar parado
        self.pin_query = str(self.config.get("pinterest_query") or "").strip()
        self.pin_dir: Path | None = None
        self.pin_status = "idle"       # idle | searching | downloading | ready | error
        self.pin_message = ""
        self.pin_total = 0
        self.pin_done = 0
        self.pin_req = 0
        self._pin_dirty = False
        self._pin_reload_at = 0.0
        self.pin_feed = PinterestFeed(PINTEREST_DIR, self)
        self.pin_feed.found.connect(self._on_pin_found)
        self.pin_feed.image_ready.connect(self._on_pin_image)
        self.pin_feed.finished.connect(self._on_pin_finished)
        self.pin_feed.failed.connect(self._on_pin_failed)

        self.hold = QTimer(self, singleShot=True, timeout=self.change_photo)
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0)
        self.anim.valueChanged.connect(self._on_progress)
        self.anim.finished.connect(self._on_transition_end)
        self.fade_in = QVariantAnimation(self)
        self.fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.fade_in.valueChanged.connect(lambda v: self.setWindowOpacity(v))
        self.fade_in.finished.connect(self._after_fade)
        self._hiding = False
        self.frame = QTimer(self, interval=16, timeout=self._tick)
        self.frame.setTimerType(Qt.TimerType.PreciseTimer)
        # vigia a pasta de fotos: qualquer foto colocada/tirada lá aparece sozinha
        self.photo_watch = QTimer(self, interval=900, timeout=self._sync_photo_folder)
        self.photo_watch.start()

        self._set_flags()
        self.search = SearchBox(self, self.close_search)
        self.search.returnPressed.connect(self.run_search)
        self.search_results = SearchResultsList(self, self.close_search)
        self.search_results.hide()
        self.search_results.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.search_results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.search_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.search_results.itemClicked.connect(lambda item: self._play_search_result(self.search_results.row(item)))
        self.search_results.itemActivated.connect(lambda item: self._play_search_result(self.search_results.row(item)))
        self._search_req = 0
        self._search_items: list[TrackResult] = []
        self._last_search_query = ""
        self._search_pending_query = ""
        self._local_grace_until = 0.0
        # sincronia com o Spotify: estado otimista ao abrir um link + busca antecipada
        self._spotify_pending: dict | None = None
        self._spotify_boost_until = 0.0
        self._spotify_boost_at = 0.0
        self.spotify_cover_loaded.connect(self._on_spotify_cover)
        self._search_prefetch = QTimer(self, singleShot=True, timeout=self._prefetch_music_search)
        self._search_prefetch.setInterval(380)
        self.search.textChanged.connect(self._on_search_text_changed)
        self.music_searcher = MusicSearcher(self)
        self.music_searcher.results_ready.connect(self._on_music_results)
        self.music_searcher.failed.connect(self._on_music_search_failed)
        self._search_thumb_ready.connect(self._on_search_thumb)
        self.music_player = WidgetMusicPlayer(self)
        self.music_player.state_changed.connect(self._on_local_music_state)
        self.music_player.resolve_failed.connect(self._on_local_music_failed)
        self.tiktok_mode = False
        self._tiktok_items: list[TikTokResult] = []
        self._tiktok_search_req = 0
        self._tiktok_dl_req = 0
        self.tiktok_manager = TikTokManager(TIKTOK_DIR, self)
        self.tiktok_manager.search_ready.connect(self._on_tiktok_results)
        self.tiktok_manager.search_failed.connect(self._on_tiktok_search_failed)
        self.tiktok_manager.downloaded.connect(self._on_tiktok_downloaded)
        self.tiktok_manager.download_failed.connect(self._on_tiktok_download_failed)
        self._trash: set[Path] = set()   # vídeos baixados já exibidos, para apagar do disco
        self._housekeeping()
        self.housekeeping_timer = QTimer(self, interval=60000, timeout=self._housekeeping)
        self.housekeeping_timer.start()
        self._apply_width(self.card_w, save=False)
        self._restore_position()

        backend.state_changed.connect(self.on_state)
        backend.volume_changed.connect(self.on_volume)
        if self.config.get("pinterest_on") and self.pin_query:
            # reabre mostrando as fotos do Pinterest (do cache; atualiza em seguida)
            self.start_pin_search(self.pin_query, notify=False)
        elif self.config.get("tiktok_on") and self._has_tiktok_files():
            self.start_tiktok_mode(notify=False)

        # auto-updater (checa GitHub Releases na inicialização)
        if UPDATER_AVAILABLE:
            self._updater = AutoUpdater(
                repo="akaogx/GxGet",
                current_version=APP_VERSION,
                on_update_ready=self._on_update_ready,
                on_error=lambda msg: self.show_toast(f"Updater: {msg}", 4.0),
            )
            self._updater.check_and_update(force=True)

    # ----- geometria -----
    @property
    def aspect(self) -> float:
        """Razão altura / largura do formato atual."""
        return FORMAT_ASPECT.get(self.format, ASPECT)

    @property
    def s(self) -> float:
        # escala da interface acompanha a largura e a altura do cartão:
        # em formatos largos (paisagem/cinema) os controles não ficam gigantes
        card_h = self.card_w * self.aspect
        return max(0.25, min(self.card_w / 300, card_h / (300 * ASPECT)))

    def card(self) -> QRectF:
        return QRectF(SHADOW, SHADOW, self.card_w, round(self.card_w * self.aspect))

    def _clamp_to_screen(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = max(area.left(), min(self.x(), area.right() - self.width() + 1))
        y = max(area.top(), min(self.y(), area.bottom() - self.height() + 1))
        self.move(x, y)

    def set_format(self, key: str) -> None:
        """Troca o formato retangular do widget mantendo a altura do cartão."""
        if key not in FORMAT_ASPECT:
            return
        name = next(n for n, k, _ in FORMATS if k == key)
        if key == self.format:
            self.show_toast(f"Formato: {name}", 1.5)
            return
        old_h = self.card().height()
        self.format = key
        target = int(round(old_h / self.aspect))
        self._apply_width(target, save=False)
        self._clamp_to_screen()
        self.save()
        self.show_toast(f"Formato: {name}", 1.8)
        self.update()

    def panel(self) -> QRectF:
        c, s = self.card(), self.s
        h = (66 + 52 * self.reveal) * s
        return QRectF(c.left() + 10 * s, c.bottom() - 10 * s - h, c.width() - 20 * s, h)

    def rects(self) -> dict[str, QRectF]:
        c, s, pn = self.card(), self.s, self.panel()

        def circle(x, y, d):
            return QRectF(x - d * s / 2, y - d * s / 2, d * s, d * s)

        cx, cy = pn.center().x(), pn.top() + 90 * s
        rects = {
            "search": circle(cx - 120 * s, cy, 28),
            "prev": circle(cx - 48 * s, cy, 34),
            "play": circle(cx, cy, 42), "next": circle(cx + 48 * s, cy, 34),
            "repeat": circle(cx + 85 * s, cy, 28),
            "volume": circle(cx + 120 * s, cy, 28),
            "mute": circle(pn.left() + 28 * s, cy, 32),
            "slider": QRectF(pn.left() + 52 * s, cy - 12 * s, pn.width() - 104 * s, 24 * s),
            "close": circle(c.right() - 24 * s, c.top() + 24 * s, 28),
            "minimize": circle(c.right() - 58 * s, c.top() + 24 * s, 28),
            "grip": QRectF(c.right() - 20 * s, c.bottom() - 20 * s, 20 * s, 20 * s),
            "bar": QRectF(pn.left() + 12 * s, pn.top() + 52 * s, pn.width() - 24 * s, 14 * s),
            "menu_btn": self._menu_button_rect(),
        }
        if self.photos.count == 0 and not self.pin_mode:
            rects["add"] = self.add_button_rect()
        elif self.photos.count:
            rects["add_top"] = circle(c.right() - 92 * s, c.top() + 24 * s, 28)
        if self.photos.count > 1 and not self._video_active():
            rects["next_photo"] = circle(c.left() + 24 * s, c.top() + 24 * s, 28)
        if self.adjust_free and self._adjust_target():
            bar = self._adjust_bar()
            rects["adjust_done"] = QRectF(bar.right() - 74 * s, bar.top() + 3 * s,
                                          70 * s, bar.height() - 6 * s)
        return rects

    def _adjust_bar(self) -> QRectF:
        """Barra de aviso do ajuste livre (topo do cartão, à direita do botão do menu)."""
        c, s = self.card(), self.s
        left = c.left() + 44 * s  # começa depois do botão do menu (canto superior esquerdo)
        return QRectF(left, c.top() + 12 * s, max(60.0, c.right() - 112 * s - left), 30 * s)

    # ----- gaveta lateral (menu visual) -----
    def _menu_button_rect(self) -> QRectF:
        """Círculo do botão que abre a gaveta (topo esquerdo; desvia do 'próxima foto')."""
        c, s = self.card(), self.s
        has_next = self.photos.count > 1 and not self._video_active()
        x = c.left() + (60 if has_next else 24) * s
        return QRectF(x - 14 * s, c.top() + 10 * s, 28 * s, 28 * s)

    def _menu_local_geom(self, w: float, h: float) -> dict[str, QRectF]:
        """Retângulos do conteúdo do painel do menu, em coordenadas locais (0..w, 0..h)."""
        s = min(self.s, h / MENU_MIN_H)  # encolhe junto se a altura disponível for menor
        left = 10 * s
        iw = max(40.0, w - 20 * s)
        top = 8 * s
        head_h = 46 * s
        foot_h = 26 * s
        g: dict[str, QRectF] = {
            "menu_header": QRectF(left, top, iw, head_h),
            "menu_close": QRectF(left + iw - 30 * s, top + (head_h - 28 * s) / 2, 28 * s, 28 * s),
        }
        body_top = top + head_h + 4 * s
        body_bottom = max(body_top + 60 * s, h - foot_h)
        avail = body_bottom - body_top
        n = len(MENU_ITEMS)
        nb = len(MENU_SEGMENTS)
        item_h0, block_h0, gap0 = 30 * s, 46 * s, 4 * s
        total0 = n * item_h0 + nb * block_h0 + 2 * nb * gap0
        k = min(1.0, avail / max(1.0, total0))
        item_h, block_h, gap = item_h0 * k, block_h0 * k, gap0 * k
        y = body_top + max(0.0, (avail - (n * item_h + nb * block_h + 2 * nb * gap)) / 2)
        for key, *_ in MENU_ITEMS:
            if key == "menu_item_7":
                # blocos segmentados (formato, velocidade e fluidez), antes de "Armazenamento"
                for block_key, _label, chips in MENU_SEGMENTS:
                    y += gap
                    g[block_key] = QRectF(left, y, iw, block_h)
                    gap_c = 4 * s
                    chip_h = max(12 * s, min(24 * s, block_h - 20 * s))
                    count = max(1, len(chips))
                    cw = (iw - (count - 1) * gap_c) / count
                    for i, (chip_key, _text) in enumerate(chips):
                        g[chip_key] = QRectF(left + i * (cw + gap_c), y + block_h - chip_h, cw, chip_h)
                    y += block_h + gap
            g[key] = QRectF(left, y, iw, item_h)
            y += item_h
        g["menu_footer"] = QRectF(left, max(y, h - foot_h), iw, foot_h)
        return g

    def _menu_hit_local(self, pos: QPointF, w: float, h: float) -> str:
        """Item do painel sob o ponto (coordenadas locais do painel)."""
        g = self._menu_local_geom(w, h)
        names = ["menu_close", *MENU_CHIP_KEYS, *(k for k, *_ in MENU_ITEMS)]
        for name in names:
            if g[name].contains(pos):
                return name
        return ""

    def _menu_active_chips(self) -> dict[str, str]:
        return {
            "menu_format": f"menu_fmt_{self.format}",
            "menu_speed": speed_key(self.play_speed),
            "menu_fps": f"menu_fps_{self.video_fps}",
        }

    def _hide_menu_panel(self) -> None:
        if self.menu_panel is None or not self.menu_panel.isVisible():
            return
        self._closing_menu = True
        try:
            self.menu_panel.hide()
        finally:
            self._closing_menu = False

    def _reset_menu_motion(self) -> None:
        self.menu_anim = 0.0
        self.menu_vel = 0.0
        self._menu_item_anim = [0.0] * len(MENU_ITEMS)
        self._menu_press = {k: 0.0 for k in self._menu_press}
        self.menu_pressed = ""

    def open_menu(self) -> None:
        """Abre o menu visual AO LADO do cartão (painel próprio, fora da janela do app)."""
        if self.menu_open:
            return
        self.menu_open = True
        self.drag = None
        self.pressed = ""
        self.hot = ""
        self.menu_pressed = ""
        self._menu_open_t0 = time.monotonic()
        if self.menu_panel is None:
            self.menu_panel = MenuPanel(self)
        self.menu_panel.prepare()
        self._menu_card_pos = (self.x(), self.y())
        if reduce_motion_enabled():
            # reduzir movimento: aparece direto, sem mola nem cascata
            self.menu_anim = 1.0
            self.menu_vel = 0.0
            self._menu_item_anim = [1.0] * len(MENU_ITEMS)
        self.menu_panel.show()
        self.menu_panel.raise_()
        self.menu_panel.update()
        self.update()

    def close_menu(self) -> None:
        if not self.menu_open:
            return
        self.menu_open = False
        self.pressed = ""
        self.menu_pressed = ""
        if self.hot.startswith("menu"):
            self.hot = ""
        visible = self.menu_panel is not None and self.menu_panel.isVisible()
        if not visible or reduce_motion_enabled():
            # fechado por clique fora (o Popup já escondeu) ou sem animações
            self._reset_menu_motion()
            if visible:
                self._hide_menu_panel()
            self.update()
            return
        # fecha com a mola ao contrário; o painel só é escondido no fim
        self.update()

    def _menu_item_global_rect(self, name: str) -> QRectF | None:
        """Retângulo global de um item do menu (ou do botão do menu, como reserva)."""
        panel = self.menu_panel
        if panel is not None and panel.isVisible():
            cr = panel.content_rect()
            g = self._menu_local_geom(cr.width(), cr.height())
            r = g.get(name)
            if r is not None:
                tl = panel.mapToGlobal(QPoint(int(round(cr.left())), int(round(cr.top()))))
                return QRectF(tl.x() + r.x(), tl.y() + r.y(), r.width(), r.height())
        b = self._menu_button_rect()
        tl = self.mapToGlobal(QPoint(int(round(b.left())), int(round(b.top()))))
        return QRectF(tl.x(), tl.y(), b.width(), b.height())

    def toggle_menu(self) -> None:
        if self.menu_open:
            self.close_menu()
        else:
            self.open_menu()

    def add_button_rect(self) -> QRectF:
        c, s = self.card(), self.s
        w, h = 190 * s, 42 * s
        cy = self._empty_block_y() + 62 * s
        return QRectF(c.center().x() - w / 2, cy - h / 2, w, h)

    def _empty_block_y(self) -> float:
        c = self.card()
        return c.top() + c.height() * .38

    def hit(self, pos: QPointF) -> str:
        r = self.rects()
        if self.adjust_free and "adjust_done" in r and r["adjust_done"].contains(pos):
            return "adjust_done"
        for name in ("menu_btn", "grip", "close", "minimize"):
            if r[name].contains(pos):
                return name
        if "add" in r and r["add"].contains(pos):
            return "add"
        if "add_top" in r and r["add_top"].contains(pos):
            return "add_top"
        if "next_photo" in r and r["next_photo"].contains(pos):
            return "next_photo"
        if self.reveal > .5:
            names = (() if self.search_open else ("mute", "slider") if self.vol_open
                     else ("search", "prev", "play", "next", "repeat", "volume"))
            for name in names:
                if r[name].contains(pos):
                    return name
        if r["bar"].contains(pos) and self.state.duration > 0:
            return "bar"
        return ""

    def _max_width(self) -> int:
        screen = self.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        return int(min(MAX_W, area.width() - 2 * SHADOW, (area.height() - 2 * SHADOW) / self.aspect))

    def _apply_width(self, width: int, save=True, toast=False) -> None:
        self.card_w = max(MIN_W, min(int(width), max(MIN_W, self._max_width())))
        self.photos.clear()
        self._mask = self._buffer = self._shadow = None
        c = self.card()
        self.setFixedSize(int(c.width()) + 2 * SHADOW, int(c.height()) + 2 * SHADOW)
        if toast:
            self.show_toast(f"Tamanho {self.card_w} px")
        if save:
            self.save()
        self.update()

    def _restore_position(self) -> None:
        area = QGuiApplication.primaryScreen().availableGeometry()
        x = int(self.config.get("x", area.right() - self.width() - 20))
        y = int(self.config.get("y", area.top() + 20))
        frame = self.rect().translated(x, y)
        if not any(sc.availableGeometry().intersects(frame) for sc in QGuiApplication.screens()):
            x, y = area.right() - self.width() - 20, area.top() + 20
        self.move(x, y)

    def save(self) -> None:
        names = {w: n for n, w in PRESETS}
        self.config.update(x=self.x(), y=self.y(), width=self.card_w, opacity=self.opacity,
                           size=names.get(self.card_w, "personalizado"),
                           topmost=self.topmost, motion=self.motion, glow=self.glow,
                           format=self.format, play_speed=self.play_speed,
                           pinterest_videos=self.pin_videos)
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            temp = CONFIG_PATH.with_suffix(".tmp")
            temp.write_text(json.dumps(self.config, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, CONFIG_PATH)
        except OSError:
            pass

    def _set_flags(self) -> None:
        # "Tool": sem botão na barra de tarefas, o app vive na bandeja
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self.topmost:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    # ----- mostrar / ocultar -----
    def minimize(self) -> None:
        """Vai para segundo plano; o ícone da bandeja traz de volta."""
        self.close_search()
        self.close_menu()
        self.vol_open = False
        self.hot = self.pressed = ""
        self.vanish()

    def appear(self) -> None:
        self._hiding = False
        if not self.isVisible():
            self.setWindowOpacity(0)
            self.show()
        self.raise_()
        self.activateWindow()
        self._fade(self.opacity, 260)
        self.frame.start()
        if self._video_paused_by_hide:
            self._video_paused_by_hide = False
            if self._pin_video_active() and self.video_player is not None:
                self.video_player.play()
            else:
                self._sync_video_playback(force=True)
        if not self.paused_show:
            self._schedule()

    def vanish(self) -> None:
        self._hiding = True
        self._fade(0.0, 180)

    def _fade(self, to: float, ms: int) -> None:
        self.fade_in.stop()
        self.fade_in.setStartValue(float(self.windowOpacity()))
        self.fade_in.setEndValue(float(to))
        self.fade_in.setDuration(ms)
        self.fade_in.start()

    def _after_fade(self) -> None:
        if self._hiding:
            self.hide()
            self.frame.stop()
            self.hold.stop()
            if self.video_player is not None and self.video_player.is_playing():
                self.video_player.pause()
                self._video_paused_by_hide = True

    # ----- slideshow -----
    def _schedule(self) -> None:
        # vídeo (TikTok/Pinterest) toca até o fim; quem decide o próximo é o fim do vídeo
        if self.photos.count > 1 and not self._video_active() and not self._pin_video_active():
            self.hold.start(random.randint(5000, 10000))

    def change_photo(self, kind: str | None = None) -> None:
        if self.next_index_ is not None or self.photos.count < 2 or self._video_active():
            return
        self.hold.stop()
        self.next_index_ = self.photos.next_index(self.index)
        self.transition = kind or random.choice(TRANSITIONS)
        self.born[1] = time.monotonic()
        self.progress = 0.0
        self.anim.setDuration(random.randint(900, 1400))
        self.anim.start()

    def _on_progress(self, value) -> None:
        self.progress = ease(float(value))
        self.update()

    def _on_transition_end(self) -> None:
        if self.next_index_ is None:
            return
        leaving = self.photos.paths[self.index] if self._pin_video_active() else None
        self.index, self.next_index_ = self.next_index_, None
        self.born[0] = self.born[1]
        self.progress = 0.0
        self._sync_pin_video()
        if leaving is not None and not self.tiktok_mode:
            # vídeo do Pinterest já exibido: sai do computador (TikTok fica em loop na fila)
            self._retire_video(leaving)
        if not self.paused_show and self.isVisible():
            self._schedule()
        self.update()

    def toggle_show(self) -> None:
        self.paused_show = not self.paused_show
        if self.paused_show:
            self.hold.stop()
        elif self.next_index_ is None:
            self._schedule()
        self.show_toast("Troca de fotos " + ("pausada" if self.paused_show else "retomada"))

    # ----- Spotify -----
    def on_state(self, state: TrackState) -> None:
        if self.local_player:
            # Player local ligado: ignora completamente o Spotify (sem sync)
            return
        if self.music_player.active:
            if state.playing and time.monotonic() > self._local_grace_until:
                self.music_player.stop()
            else:
                return
        pending = self._spotify_pending
        if pending is not None:
            now = time.monotonic()
            same = (self._norm_text(state.title), self._norm_text(state.artist)) == (
                self._norm_text(pending["title"]), self._norm_text(pending["artist"]))
            if not same:
                if now < pending["until"]:
                    return  # o Spotify ainda está trocando de faixa: segura a escolhida na tela
                self._spotify_pending = None
            else:
                self._spotify_pending = None
                if not state.cover and pending.get("cover"):
                    state = TrackState(**{**state.__dict__, "cover": pending["cover"]})
        if (not state.cover and self.state.cover and state.title == self.state.title
                and state.artist == self.state.artist):
            # leitura nova ainda sem capa: mantém a que já está na tela (sem piscar)
            state = TrackState(**{**state.__dict__, "cover": self.state.cover})
        self._apply_track_state(state)

    def _on_local_music_state(self, state: TrackState) -> None:
        if self.music_player.active:
            self._apply_track_state(state)

    def _on_local_music_failed(self, _req_id: int, message: str) -> None:
        self.show_toast(message, 3.0)

    def _apply_track_state(self, state: TrackState) -> None:
        old = self.state
        now = time.monotonic()
        # enquanto o usuário arrasta a barra (ou logo após mandar o volume ao
        # Spotify), uma leitura atrasada do backend não pode puxar o volume de
        # volta: mantém o valor local até a confirmação chegar
        if (state.volume >= 0 and self.state.volume >= 0
                and ((self.drag and self.drag[0] == "volume") or now - self._volume_set_at < 0.8)):
            state = TrackState(**{**state.__dict__, "volume": self.state.volume, "muted": False})
        self.state, self.state_at = state, now
        # baixaram o volume por fora do widget: desliga o boost
        if self.boost.level and 0 <= state.volume < 100 and self.state_at - self.boost_at > 1.5:
            self.boost.set(0)
        if (state.title, state.artist) != (old.title, old.artist):
            self.text_anim = 0.0
        if state.cover != old.cover:
            same_track = (state.title, state.artist) == (old.title, old.artist)
            if not state.cover and same_track:
                pass  # mesma faixa sem capa nova: mantém a atual (sem piscar o fundo)
            else:
                image = QImage.fromData(state.cover) if state.cover else QImage()
                if image.isNull():
                    self.cover, self.cover_image, self.accent = None, None, QColor(GREEN)
                else:
                    self.cover, self.cover_image = QPixmap.fromImage(image), image
                    self.accent = accent_from(image)
        self._update_video_state(old)
        self.update()

    # ----- videoclipe (toca no lugar das fotos) -----
    def _video_active(self) -> bool:
        # Pinterest/TikTok na tela têm prioridade: o videoclipe volta ao parar
        return bool(self.video_mode and HAS_VIDEO and not self.pin_mode and not self.tiktok_mode
                    and self.state.available and (self.state.title or self.state.artist).strip())

    def _update_video_state(self, old: TrackState) -> None:
        if self.pin_mode or self.tiktok_mode:
            return  # Pinterest/TikTok estão na tela; o videoclipe volta ao parar
        if not self.video_mode or not HAS_VIDEO:
            if self.video_key or self.video_status != "idle":
                self._reset_video()
                self._resume_photo_timer()
            return
        if not self.state.available or not (self.state.title or self.state.artist).strip():
            if self.video_key or self.video_status != "idle":
                self._reset_video()
                self._resume_photo_timer()
            return
        key = self._state_video_key()
        if key != self.video_key or self.video_status == "idle":
            self._start_video(key)
        elif (self.video_clip and self.video_player is not None and
              self.video_player.loaded_ok and old.playing != self.state.playing):
            self._sync_video_playback(force=True)

    def _state_video_key(self) -> str:
        """Chave do clipe da faixa tocando (o vídeo exato quando é link do YouTube)."""
        if self.music_player.active:
            track = self.music_player.current_track
            if track is not None:
                if track.source == "youtube" and track.video_id:
                    return f"yt:{track.video_id}"
                return video_track_key(track.title, track.artist)
        return video_track_key(self.state.title, self.state.artist)

    def _start_video(self, key: str | None = None, allow_retry: bool = True) -> None:
        if (self.pin_mode or self.tiktok_mode
                or not (HAS_VIDEO and self.video_mode and self.state.available) or self.video_resolver is None):
            return
        key = key or self._state_video_key()
        title, artist = self.state.title, self.state.artist
        if self.music_player.active and self.music_player.current_track is not None:
            title, artist = self.music_player.current_track.title, self.music_player.current_track.artist
        exact = key[3:] if key.startswith("yt:") else ""
        self.hold.stop()
        if self.next_index_ is not None:  # descarta transição de foto pela metade
            self.next_index_ = None
            self.anim.stop()
            self.progress = 0.0
        if self.video_player is not None:
            self.video_player.clear()
        self.video_key = key
        self.video_clip = None
        self.video_status = "searching"
        self.video_message = "Procurando videoclipe…"
        self.video_progress = 0.0
        self._video_allow_retry = allow_retry
        self._last_video_seek = 0.0
        self._last_video_sync = 0.0
        self._video_req = self.video_resolver.request(
            key, title, artist, self.state.duration, video_id=exact)
        self.update()

    def _reset_video(self) -> None:
        self._video_req = 0
        if self.video_resolver is not None:
            self.video_resolver.cancel()
        if self.video_player is not None:
            self.video_player.clear()
        self.video_key = ""
        self.video_clip = None
        self.video_status = "idle"
        self.video_message = ""
        self.video_progress = 0.0
        self.update()

    def _resume_photo_timer(self) -> None:
        if (not self._video_active() and not self.paused_show and self.isVisible()
                and self.next_index_ is None):
            self._schedule()

    def _on_clip_progress(self, req: int, percent: float) -> None:
        if req != self._video_req or not self._video_active() or self.video_clip is not None:
            return
        self.video_status = "downloading"
        self.video_progress = percent
        self.video_message = f"Baixando videoclipe… {int(max(0.0, percent))}%"
        self.update()

    def _on_clip_resolved(self, req: int, key: str, clip: dict) -> None:
        if req != self._video_req or key != self.video_key or not self._video_active():
            return
        self.video_clip = clip
        self.video_status = "loading"
        self.video_message = "Carregando videoclipe…"
        if self.video_player is not None:
            # o videoclipe acompanha a música, então toca sempre em velocidade normal
            self.video_player.set_speed(1.0)
            self.video_player.load(clip["path"])
        self.update()

    def _on_clip_failed(self, req: int, key: str, message: str) -> None:
        if req != self._video_req or key != self.video_key or not self._video_active():
            return
        self.video_clip = None
        self.video_status = "error"
        self.video_message = message or "Videoclipe não encontrado"
        self.show_toast(self.video_message, 2.4)
        self.update()

    def _on_video_frame(self) -> None:
        self.update()

    def _on_video_loaded(self) -> None:
        if self._pin_video_active() and self.video_player is not None:
            # vídeo de slide (TikTok/Pinterest): toca sempre até o fim, sem timer
            self.hold.stop()
            self._pin_keepalive_at = time.monotonic()
            self.video_player.play()
            self.update()
            return
        if not self._video_active() or not self.video_clip:
            return
        self.video_status = "playing"
        self.video_message = ""
        self._sync_video_playback(force=True)
        self.update()

    def _on_video_failed(self, message: str) -> None:
        if self._pin_video_active() and self.video_player is not None:
            if self.tiktok_mode:
                # TikTok nunca pausa nem é apagado por erro momentâneo do backend
                path = self._pin_video_path
                self._pin_video_path = ""
                if self.photos.count > 1:
                    self.change_photo()
                elif path and Path(path).is_file():
                    QTimer.singleShot(250, self._sync_pin_video)
                self.update()
                return
            self.video_player.clear()
            self._drop_broken_video()
            self.update()
            return
        if not self._video_active() or not self.video_clip:
            return
        key = self.video_key
        video_id = str(self.video_clip.get("video_id") or "")
        if self._video_allow_retry and self.video_resolver is not None:
            # arquivo em cache pode estar velho/corrompido: apaga e busca de novo
            self._video_allow_retry = False
            if self.video_player is not None:
                self.video_player.clear()
            self.video_resolver.invalidate(key, video_id)
            self._start_video(key, allow_retry=False)
            return
        self.video_status = "error"
        self.video_message = "Não foi possível tocar o videoclipe"
        if self.video_player is not None:
            self.video_player.clear()
        self.show_toast(self.video_message, 2.4)
        self.update()

    def _sync_video_playback(self, force: bool = False) -> None:
        """Mantém o vídeo alinhado com o Spotify: play/pause, seek e correção de deriva."""
        p = self.video_player
        if p is None or not p.loaded_ok or not self.video_clip or not self._video_active():
            return
        st = self.state
        now = time.monotonic()
        self._last_video_sync = now
        target = self.position() + self.video_offset
        dur = p.duration()
        if dur > 0.5:
            if target >= dur:
                target = (target % dur) if st.playing else max(0.0, dur - 0.05)
            target = max(0.0, min(target, max(0.0, dur - 0.05)))
        else:
            target = max(0.0, target)
        if st.playing:
            if not p.is_playing() or p.at_end():
                if p.at_end() or force or now - self._last_video_seek > 1.2:
                    p.seek(target)
                    self._last_video_seek = now
                p.play()
            else:
                drift = p.position() - target
                if (force or abs(drift) > 1.5) and (force or now - self._last_video_seek > 1.2):
                    p.seek(target)
                    self._last_video_seek = now
        else:
            if p.is_playing():
                p.pause()
            drift = p.position() - target
            if (force or abs(drift) > 0.9) and (force or now - self._last_video_seek > 0.8):
                p.seek(target)
                self._last_video_seek = now

    def set_video_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled and not HAS_VIDEO:
            self.video_mode_changed.emit(False)
            self.show_toast("Videoclipe indisponível nesta instalação", 2.4)
            return
        if enabled == self.video_mode:
            self.video_mode_changed.emit(self.video_mode)
            return
        left_pin = enabled and self.pin_mode
        if left_pin:
            # ligar o videoclipe tira o Pinterest da tela
            self._exit_pin_state()
            self._stop_local_show()
        self.video_mode = enabled
        self.config["video"] = enabled
        self.save()
        if left_pin:
            # a coleção volta a ser a das fotos locais (o vídeo, se houver
            # música tocando, cobre a tela; ao desligá-lo as fotos reaparecem)
            self.reload_photos()
        self.video_mode_changed.emit(enabled)
        if enabled:
            if self.state.available and (self.state.title or self.state.artist).strip():
                self._start_video(allow_retry=True)
            else:
                self.show_toast("Toque uma música no Spotify para ver o videoclipe", 2.6)
        else:
            self._reset_video()
            self._resume_photo_timer()
        self.update()

    def sync_video_now(self) -> None:
        if not self._video_active() or not self.video_clip:
            return
        self._sync_video_playback(force=True)
        self.show_toast("Videoclipe sincronizado", 1.5)

    def nudge_video(self, delta: float) -> None:
        self.set_video_offset(self.video_offset + float(delta))

    def set_video_offset(self, value: float) -> None:
        self.video_offset = round(max(-30.0, min(30.0, float(value))), 1)
        self.config["video_offset"] = self.video_offset
        self.save()
        if self._video_active() and self.video_clip:
            self._sync_video_playback(force=True)
        sign = "+" if self.video_offset > 0 else ""
        self.show_toast(f"Sincronia do vídeo: {sign}{self.video_offset:g} s", 1.8)

    # ----- ajuste livre (arrastar/zoom) de vídeos, fotos e GIFs, e fluidez -----
    def _adjust_target(self) -> str:
        """Chave do que está no fundo agora (vídeo, foto ou GIF) para o ajuste livre."""
        if self._video_active():
            return self.video_key or "clip"
        if self._pin_video_active():
            name = self._pin_video_path
            if not name and 0 <= self.index < self.photos.count:
                name = str(self.photos.paths[self.index])
            return "slide:" + Path(name).name if name else "slide"
        if (0 <= self.index < self.photos.count
                and not self.photos.is_video(self.index)):
            return "photo:" + self.photos.names[self.index]
        return ""

    def _photo_framing(self, index: int) -> tuple[float, float, float] | None:
        """Ajuste livre salvo da foto/GIF, ou None quando está no padrão."""
        if not (0 <= index < self.photos.count) or self.photos.is_video(index):
            return None
        zoom, cx, cy = self._video_framing("photo:" + self.photos.names[index])
        if abs(zoom - 1.0) < 1e-3 and abs(cx - 0.5) < 1e-3 and abs(cy - 0.5) < 1e-3:
            return None
        return zoom, cx, cy

    def _video_framing(self, key: str) -> tuple[float, float, float]:
        """(zoom, cx, cy) salvos para `key` (vídeo ou foto); padrão = preencher o cartão."""
        data = self.config.get("video_framing")
        entry = data.get(key) if isinstance(data, dict) else None
        zoom, cx, cy = 1.0, 0.5, 0.5
        if isinstance(entry, dict):
            try:
                zoom = max(ADJUST_ZOOM_MIN, min(ADJUST_ZOOM_MAX, float(entry.get("zoom", 1.0))))
                cx = max(0.0, min(1.0, float(entry.get("cx", 0.5))))
                cy = max(0.0, min(1.0, float(entry.get("cy", 0.5))))
            except (TypeError, ValueError):
                pass
        return zoom, cx, cy

    def _set_video_framing(self, key: str, zoom: float, cx: float, cy: float,
                           save: bool = True) -> None:
        data = self.config.get("video_framing")
        if not isinstance(data, dict):
            data = {}
            self.config["video_framing"] = data
        zoom = max(ADJUST_ZOOM_MIN, min(ADJUST_ZOOM_MAX, float(zoom)))
        cx, cy = max(0.0, min(1.0, float(cx))), max(0.0, min(1.0, float(cy)))
        if abs(zoom - 1.0) < 1e-3 and abs(cx - 0.5) < 1e-3 and abs(cy - 0.5) < 1e-3:
            data.pop(key, None)  # padrão: não ocupa espaço no config
        else:
            data[key] = {"zoom": round(zoom, 3), "cx": round(cx, 4), "cy": round(cy, 4)}
        if save:
            self.save()
        self._video_pix_key = None
        self.update()

    def reset_video_framing(self, key: str = "") -> None:
        key = key or self._adjust_target()
        if not key:
            self.show_toast("Nenhuma foto ou vídeo no fundo para ajustar", 1.8)
            return
        self._set_video_framing(key, 1.0, 0.5, 0.5, save=True)
        self.show_toast("Enquadramento centralizado", 1.8)

    def set_adjust_free(self, enabled: bool | None = None) -> None:
        """Liga/desliga o ajuste livre: arrastar a foto/GIF/vídeo e roda para zoom."""
        enabled = (not self.adjust_free) if enabled is None else bool(enabled)
        if enabled == self.adjust_free:
            self.adjust_free_changed.emit(self.adjust_free)
            return
        self.adjust_free = enabled
        self.drag = None
        self.pressed = ""
        if enabled:
            if self._adjust_target():
                self.show_toast("Ajuste livre: arraste para mover · roda = zoom · duplo clique = centralizar", 3.6)
            else:
                self.show_toast("Ajuste livre ligado: use quando houver foto, GIF ou vídeo no fundo", 3.0)
        else:
            self.show_toast("Ajuste livre desligado", 1.8)
        self._cursor_for(self.hot)
        self.adjust_free_changed.emit(enabled)
        self.update()

    def set_video_fps(self, fps: int) -> None:
        """Fluidez do vídeo no fundo: 30, 60, 120 ou 240 quadros por segundo."""
        try:
            value = int(fps)
        except (TypeError, ValueError):
            value = 60
        value = min(VIDEO_FPS, key=lambda v: abs(v - value))
        self.video_fps = value
        self.config["video_fps"] = value
        self.save()
        if self.video_player is not None:
            self.video_player.set_max_fps(value)
        self.show_toast(f"Fluidez do vídeo: {value} fps", 1.8)
        self.update()

    def set_play_speed(self, value: float) -> None:
        """Velocidade dos GIFs e vídeos: 0,5x, 1x, 1,5x, 2x ou 3x."""
        try:
            speed = float(value)
        except (TypeError, ValueError):
            speed = 1.0
        speed = min(PLAY_SPEEDS, key=lambda v: abs(v - speed))
        self.play_speed = speed
        self.config["play_speed"] = speed
        self.save()
        self.photos.speed = speed
        self._gif_stamp = None
        # vídeos de slide (TikTok/Pinterest) acompanham a velocidade na hora;
        # o videoclipe sincronizado com a música continua em 1x
        if self.video_player is not None and self._pin_video_active():
            self.video_player.set_speed(speed)
        self.show_toast(f"Velocidade: {speed_label(speed)}", 1.8)
        self.update()

    def set_local_player(self, enabled: bool | None = None) -> None:
        """Player local: toca as músicas no próprio app, separado do Spotify."""
        enabled = (not self.local_player) if enabled is None else bool(enabled)
        if enabled and not HAS_VIDEO:
            self.show_toast("Player local indisponível nesta instalação", 2.4)
            self.local_player_changed.emit(False)
            return
        if enabled == self.local_player:
            self.local_player_changed.emit(self.local_player)
            return
        self.local_player = enabled
        self.config["local_player"] = enabled
        self.save()
        if enabled:
            self.show_toast("Player local ligado: toca só no app (sem sync com Spotify)", 2.8)
        else:
            if self.music_player.active:
                self.music_player.stop()
            self._refresh_backend()
            self.show_toast("Player local desligado: sincronizado com o Spotify", 2.6)
        self.local_player_changed.emit(enabled)
        self.update()

    def shutdown_video(self) -> None:
        if self.video_resolver is not None:
            self.video_resolver.close()
        if self.video_player is not None:
            self.video_player.clear()

    def on_volume(self, percent: int, is_spotify: bool) -> None:
        self.show_toast("Volume do sistema")

    def _follow_sound(self, step: float, now: float) -> None:
        target = 0.0
        if self.state.playing and not self.state.muted:
            level = getattr(self.backend, "level", None)
            # medidor mudo (ex.: Spotify saindo num dispositivo desconectado) conta como "sem medidor"
            if level is not None and level > .0005:
                self._meter_silent = 0.0
            else:
                self._meter_silent += step
            if level is None or self._meter_silent > .8:  # sem medidor: pulso suave simulado
                target = .35 + .2 * math.sin(now * 5.1) * math.sin(now * 1.7)
            else:
                # ganho automático, para músicas baixas também reagirem
                self.peak = max(level, self.peak * math.exp(-step * .25), .08)
                target = (level / self.peak) ** 2.2
        else:
            self._meter_silent = 0.0
        speed = 24 if target > self.energy else 6  # sobe rápido, desce devagar
        self.energy += (target - self.energy) * (1 - math.exp(-step * speed))
        self.spin = (self.spin + step * (14 + 46 * self.energy)) % 360

    def _paint_glow(self, out: QPainter, radius: float) -> None:
        """Halo translúcido nas bordas, nas cores da capa, no ritmo do som."""
        e = self.energy
        if not self.glow or e < .01:
            return
        c = self.card()
        h, s_, v, _ = self.accent.getHsvF()
        colors = [QColor.fromHsvF((max(h, 0) + shift) % 1.0, s_, v) for shift in (0, .08, 0, -.07)]
        strength = (1.0, .45, .85, .35)  # intensidade desigual: dá para ver girar

        def brush(alpha: float) -> QConicalGradient:
            g = QConicalGradient(c.center(), self.spin)
            for i in range(5):
                color = QColor(colors[i % 4])
                color.setAlpha(int(max(0.0, min(255.0, alpha * strength[i % 4]))))
                g.setColorAt(i / 4, color)
            return g

        out.setBrush(Qt.BrushStyle.NoBrush)
        reach = 6 + (SHADOW - 7) * e
        for i in range(int(reach)):  # para fora do cartão
            fade = (1 - i / reach) ** 1.8
            out.setPen(QPen(brush((18 + 92 * e) * fade), 1.5))
            d = i + .5
            out.drawPath(rounded(c.adjusted(-d, -d, d, d), radius + d))
        inner = (6 + 12 * e) * self.s
        for i in range(int(inner / 2)):  # um toque para dentro
            d = i * 2 + 1
            fade = (1 - d / (inner + 1)) ** 2
            out.setPen(QPen(brush((8 + 40 * e) * fade), 2))
            out.drawPath(rounded(c.adjusted(d, d, -d, -d), max(2.0, radius - d)))

    def _place_search(self) -> None:
        pn, s = self.panel(), self.s
        box = QRectF(pn.left() + 10 * s, pn.top() + 74 * s, pn.width() - 20 * s, 32 * s)
        self.search.setGeometry(box.toRect())
        if self.search_results.isVisible():
            self._place_search_results()
        # só aparece quando o painel já abriu o suficiente para comportá-lo
        if self.reveal > .7 and not self.search.isVisible():
            self.search.show()
            self.search.setFocus()

    def _place_search_results(self) -> None:
        c, pn, s = self.card(), self.panel(), self.s
        count = self.search_results.count()
        if count <= 0:
            self.search_results.hide()
            return
        row_h = max(32, round(38 * s))
        max_h = max(row_h, int(c.height() * 0.56))
        h = min(count * row_h + round(8 * s), max_h)
        w = int(pn.width() - 20 * s)
        x = int(pn.left() + 10 * s)
        y = max(int(c.top() + 44 * s), int(pn.top() + 68 * s - h))
        self.search_results.setGeometry(x, y, w, h)
        self.search_results.raise_()
        self.search.raise_()

    def _keep_search_open(self) -> bool:
        fw = QApplication.focusWidget()
        return fw in (self.search, self.search_results) or self.search_results.isAncestorOf(fw)

    def _focus_search_results(self) -> bool:
        if self.search_results.isVisible() and self.search_results.count() > 0:
            self.search_results.setCurrentRow(0)
            self.search_results.setFocus()
            return True
        return False

    def open_search(self) -> None:
        """Lupa do cartão / Ctrl+F: procura música e toca no próprio widget."""
        self._open_search("spotify")

    def open_pin_search(self) -> None:
        """Pinterest: campo para digitar o nome que será pesquisado."""
        self._open_search("pinterest")

    def open_tiktok_search(self) -> None:
        """TikTok: campo para colar link ou pesquisar vídeo."""
        self._open_search("tiktok")

    def _open_search(self, kind: str) -> None:
        self.search_kind = kind
        self.vol_open = False
        self.search_open = True
        if kind == "spotify" and not self.local_player:
            # já sobe o navegador da busca do Spotify enquanto o usuário digita
            warm_spotify_search()
        self._search_items = []
        self._tiktok_items = []
        self.search_results.clear()
        self.search_results.hide()
        placeholder = {
            "pinterest": "Pesquisar fotos e GIFs no Pinterest…",
            "tiktok": "Cole um link do TikTok ou pesquise um vídeo…",
        }.get(kind, "Pesquisar música (player local) ou colar link do YouTube/SoundCloud…"
                if self.local_player else
                "Pesquisar no Spotify ou colar link do YouTube/SoundCloud…")
        self.search.setPlaceholderText(placeholder)
        self.search.setStyleSheet(
            f"QLineEdit {{ background: rgba(255,255,255,34); color: white;"
            f" border: 1px solid {self.accent.name()}; border-radius: {round(15 * self.s)}px;"
            f" padding: 0 {round(12 * self.s)}px; font-size: {max(9, round(12.5 * self.s))}px;"
            f" selection-background-color: {self.accent.name()}; }}")
        self.search_results.setStyleSheet(
            f"QListWidget {{ background: rgba(16,16,22,238); color: white;"
            f" border: 1px solid rgba(255,255,255,44); border-radius: {round(14 * self.s)}px;"
            f" padding: {round(4 * self.s)}px; font-size: {max(9, round(11.5 * self.s))}px; outline: none; }}"
            f"QListWidget::item {{ padding: {round(6 * self.s)}px {round(10 * self.s)}px;"
            f" border-radius: {round(9 * self.s)}px; }}"
            f"QListWidget::item:hover {{ background: rgba(255,255,255,24); }}"
            f"QListWidget::item:selected {{ background: {self.accent.name()}; color: #101014; }}")
        self.activateWindow()
        self._place_search()
        self.update()

    def close_search(self) -> None:
        if not self.search_open:
            return
        self.search_open = False
        self.music_searcher.cancel()
        self.tiktok_manager.cancel_search()
        self._search_pending_query = ""
        if hasattr(self, "_search_prefetch"):
            self._search_prefetch.stop()
        self._search_items = []
        self._tiktok_items = []
        self.search_results.clear()
        self.search_results.hide()
        self.search.clear()
        self.search.hide()
        self.setFocus()
        self.update()

    def run_search(self) -> None:
        text = self.search.text().strip()
        if not text:
            return
        if self.search_kind == "pinterest":
            self.close_search()
            self.start_pin_search(text)
            return
        if self.search_kind == "tiktok":
            if (self.search_results.isVisible() and self._tiktok_items
                    and text == self._last_search_query and self.search_results.currentRow() >= 0):
                self._play_search_result(self.search_results.currentRow())
                return
            if is_tiktok_url(text):
                self.close_search()
                self.show_toast("Baixando vídeo do TikTok…", 8.0)
                self._tiktok_dl_req = self.tiktok_manager.download(normalize_tiktok_url(text))
                return
            self._last_search_query = text
            self._tiktok_items = []
            self.search_results.clear()
            self.search_results.hide()
            self.show_toast("Pesquisando vídeos…", 5.0)
            self._tiktok_search_req = self.tiktok_manager.search(text)
            return
        if (self.search_results.isVisible() and self._search_items
                and text == self._last_search_query and self.search_results.currentRow() >= 0):
            self._play_search_result(self.search_results.currentRow())
            return
        if text == self._search_pending_query and self._search_req:
            # a busca deste texto já está em andamento (iniciada enquanto digitava)
            self.show_toast("Pesquisando músicas…", 5.0)
            return
        self._start_music_search(text, announce=True)

    def _start_music_search(self, text: str, announce: bool = True) -> None:
        """Dispara a busca no Spotify (player local desligado) ou YouTube (ligado)."""
        self._last_search_query = text
        self._search_pending_query = text
        self._search_items = []
        self.search_results.clear()
        self.search_results.hide()
        if announce:
            src = "no YouTube" if self.local_player else "no Spotify"
            self.show_toast(f"Pesquisando músicas {src}…", 6.0)
        self._search_req = self.music_searcher.search(text, use_youtube=self.local_player)

    def _on_search_text_changed(self, _text: str) -> None:
        # só faz busca antecipada quando o player local (YouTube) está ligado
        if not self.local_player:
            return
        if hasattr(self, "_search_prefetch"):
            self._search_prefetch.start()

    def _prefetch_music_search(self) -> None:
        if not self.search_open or self.search_kind != "spotify" or not self.local_player:
            return
        text = self.search.text().strip()
        if len(text) < 2 or link_source(text) or "://" in text or text.lower().startswith("www."):
            return  # links só são resolvidos ao confirmar (Enter/clique)
        if text == self._search_pending_query and self._search_req:
            return  # já há uma busca para este texto em andamento
        if text == self._last_search_query and self._search_items:
            return  # os resultados deste texto já estão na lista
        self._start_music_search(text, announce=False)

    def _on_music_results(self, req_id: int, results: list[TrackResult]) -> None:
        if req_id != self._search_req or not self.search_open or self.search_kind != "spotify":
            return
        self._search_pending_query = ""
        self._search_items = results
        self.search_results.clear()
        icon_px = max(28, round(34 * self.s))
        self.search_results.setIconSize(QSize(icon_px, icon_px))
        placeholder = self._make_search_placeholder(icon_px)
        for row, track in enumerate(results):
            label = f"{track.title}\n{track.artist}" if track.artist else track.title
            item = QListWidgetItem(placeholder, label)
            item.setToolTip(f"{track.title} — {track.artist}" if track.artist else track.title)
            self.search_results.addItem(item)
            if track.cover_url:
                self._fetch_search_thumb(req_id, row, track.cover_url)
        self.toast_until = 0.0
        self._place_search_results()
        self.search_results.show()
        self.search_results.setCurrentRow(0)
        self.update()

    def _make_search_placeholder(self, px: int) -> QIcon:
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 28))
        painter.drawRoundedRect(QRectF(0, 0, px, px), px * 0.22, px * 0.22)
        draw_icon(painter, "note", QRectF(px * 0.24, px * 0.24, px * 0.52, px * 0.52), "#c8ccd8")
        painter.end()
        return QIcon(pm)

    def _fetch_search_thumb(self, req_id: int, row: int, url: str) -> None:
        import threading
        import urllib.request

        def _worker() -> None:
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                })
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = resp.read(2 * 1024 * 1024)
                if data:
                    self._search_thumb_ready.emit(req_id, row, data)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_search_thumb(self, req_id: int, row: int, data: bytes) -> None:
        if req_id != self._search_req or not self.search_open:
            return
        if not (0 <= row < self.search_results.count()):
            return
        img = QImage.fromData(data)
        if img.isNull():
            return
        px = max(28, round(34 * self.s))
        scaled = img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        sx = max(0, (scaled.width() - px) // 2)
        sy = max(0, (scaled.height() - px) // 2)
        cropped = scaled.copy(sx, sy, px, px)
        out = QPixmap(px, px)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(rounded(QRectF(0, 0, px, px), px * 0.22))
        painter.drawImage(0, 0, cropped)
        painter.end()
        item = self.search_results.item(row)
        if item is not None:
            item.setIcon(QIcon(out))

    def _on_music_search_failed(self, req_id: int, message: str) -> None:
        if req_id != self._search_req or not self.search_open:
            return
        self._search_pending_query = ""
        self.show_toast(message, 2.5)

    def _play_search_result(self, row: int) -> None:
        if self.search_kind == "tiktok":
            if not (0 <= row < len(self._tiktok_items)):
                return
            item = self._tiktok_items[row]
            self.close_search()
            self.show_toast(f"Baixando: {item.title[:28]}…", 8.0)
            self._tiktok_dl_req = self.tiktok_manager.download(item.url)
            return
        if not (0 <= row < len(self._search_items)):
            return
        track = self._search_items[row]
        items = list(self._search_items)
        self.close_search()
        if track.source == "spotify" and track.url.startswith("spotify:"):
            if self.local_player:
                # opção "Player local": toca no próprio app, separado do Spotify
                local_items = [self._local_track(t) for t in items]
                self._start_local_playback(local_items, row, track, "Tocando no player local")
                return
            # busca por texto (padrão): toca no próprio app do Spotify; o widget acompanha
            if self.music_player.active:
                self.music_player.stop()
            self._play_in_spotify(track)
            return
        # link colado do YouTube/SoundCloud: toca no player interno
        self._start_local_playback(items, row, track, "Tocando")

    def _local_track(self, track: TrackResult) -> TrackResult:
        """Versão tocável no player local: faixa do Spotify vira busca de áudio no YouTube."""
        if track.url.startswith("spotify:"):
            return TrackResult(title=track.title, artist=track.artist, duration=track.duration,
                               cover_url=track.cover_url, source="local", url="")
        return track

    def _start_local_playback(self, items: list[TrackResult], row: int,
                              track: TrackResult, prefix: str = "Tocando") -> None:
        self._local_grace_until = time.monotonic() + 3.5
        if not self.music_player.active and self.state.playing:
            self.backend.pause()  # evita duas músicas ao mesmo tempo
        self.music_player.play_from_results(items, row)
        unlocked = False
        if track.source == "youtube" and HAS_VIDEO:
            # link do YouTube "desbloqueia" o vídeo: mostra na tela o vídeo exato do link,
            # mesmo com o videoclipe desligado (e sai do TikTok/Pinterest se estiverem ativos)
            if self.tiktok_mode:
                self.stop_tiktok()
            if not self.video_mode:
                self.set_video_enabled(True)
                unlocked = True
            self._update_video_state(TrackState())
        if unlocked and self._video_active():
            self.show_toast(f"Vídeo do YouTube na tela: {track.title}", 2.8)
        else:
            self.show_toast(f"{prefix}: {track.title}", 2.5)

    @staticmethod
    def _norm_text(value: str) -> str:
        return " ".join(str(value or "").split()).casefold()

    def _play_in_spotify(self, track) -> None:
        """Abre a faixa no app do Spotify (spotify:track:...), sincronizada com o widget."""
        uri = track.url
        if not uri.startswith("spotify:"):
            return
        self.close_menu()
        try:
            if sys.platform == "win32":
                os.startfile(uri)  # noqa: S606 - abre o protocolo spotify: no app instalado
            else:
                QDesktopServices.openUrl(QUrl(uri))
        except Exception:
            if not QDesktopServices.openUrl(QUrl(uri)):
                self.show_toast("Não consegui abrir o Spotify. Verifique se ele está instalado.", 3.2)
                return
        now = time.monotonic()
        # UI imediata: mostra a música escolhida sem esperar o app do Spotify trocar
        # (enquanto isso o backend é acordado com frequência até o Spotify confirmar)
        self._spotify_pending = {"title": track.title, "artist": track.artist,
                                 "until": now + 5.0, "cover": b""}
        self._spotify_boost_until = now + 5.0
        self._spotify_boost_at = 0.0
        if self.music_player.active:
            self.music_player.stop()
        self._apply_track_state(TrackState(
            available=True, playing=True, title=track.title, artist=track.artist,
            position=0.0, duration=track.duration, cover=b"",
            volume=self.state.volume, muted=self.state.muted,
            repeat_mode=self.state.repeat_mode, can_repeat=self.state.can_repeat))
        cover_url = music_cover_url(track.cover_url)
        if cover_url:
            threading.Thread(target=self._fetch_spotify_cover,
                             args=(track.title, track.artist, cover_url), daemon=True).start()
        self._refresh_backend()
        self.show_toast(f"Tocando no Spotify: {track.title}", 2.5)

    def _refresh_backend(self) -> None:
        refresh = getattr(self.backend, "refresh", None)
        if refresh is not None:
            refresh()

    def _fetch_spotify_cover(self, title: str, artist: str, url: str) -> None:
        """Baixa a capa em alta da faixa escolhida (em segundo plano, sem travar a UI)."""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
        except Exception:
            data = b""
        if data:
            self.spotify_cover_loaded.emit(title, artist, data)

    def _on_spotify_cover(self, title: str, artist: str, data: bytes) -> None:
        if not data:
            return
        if (self._norm_text(title), self._norm_text(artist)) != (
                self._norm_text(self.state.title), self._norm_text(self.state.artist)):
            return  # a faixa já mudou
        if self._spotify_pending is not None:
            self._spotify_pending["cover"] = data
        if data != self.state.cover:
            self._apply_track_state(TrackState(**{**self.state.__dict__, "cover": data}))

    # ----- TikTok -----
    def _has_tiktok_files(self) -> bool:
        if not TIKTOK_DIR.is_dir():
            return False
        return any(f.is_file() and f.suffix.lower() in VIDEO_EXTS for f in TIKTOK_DIR.iterdir())

    def _on_tiktok_results(self, req_id: int, results: list[TikTokResult]) -> None:
        if req_id != self._tiktok_search_req or not self.search_open or self.search_kind != "tiktok":
            return
        self._tiktok_items = results
        self.search_results.clear()
        for item in results:
            label = f"{item.title} — {item.author}" if item.author else item.title
            witem = QListWidgetItem(label)
            witem.setToolTip(label)
            self.search_results.addItem(witem)
        self.toast_until = 0.0
        self._place_search_results()
        self.search_results.show()
        self.search_results.setCurrentRow(0)
        self.update()

    def _on_tiktok_search_failed(self, req_id: int, message: str) -> None:
        if req_id != self._tiktok_search_req or not self.search_open:
            return
        self.show_toast(message, 2.5)

    def _on_tiktok_downloaded(self, req_id: int, file_path: str) -> None:
        if req_id != self._tiktok_dl_req:
            return
        # mantém espaço: os vídeos mais antigos saem (o recém-baixado fica)
        try:
            prune_folder(TIKTOK_DIR, TIKTOK_MAX_FILES, TIKTOK_MAX_BYTES,
                         exts=TIKTOK_EXTS, keep={file_path})
        except OSError:
            pass
        self.start_tiktok_mode(prefer=Path(file_path).name, notify=False)
        self.show_toast("Vídeo do TikTok adicionado!", 2.2)

    def _on_tiktok_download_failed(self, req_id: int, message: str) -> None:
        if req_id != self._tiktok_dl_req:
            return
        self.show_toast(message, 3.0)

    def start_tiktok_mode(self, prefer: str | None = None, notify: bool = True) -> None:
        if not HAS_VIDEO:
            self.show_toast("Player de vídeo indisponível", 2.0)
            return
        self._stop_local_show()
        self._reset_video()
        if self.pin_mode:
            self._exit_pin_state()
            self.config["pinterest_on"] = False
        self.tiktok_mode = True
        self.config["tiktok_on"] = True
        self.save()
        self.photos = Photos(TIKTOK_DIR, include_videos=True)
        if prefer and prefer in self.photos.names:
            self.index = self.photos.names.index(prefer)
        else:
            self.index = random.randrange(self.photos.count) if self.photos.count else 0
        self.born[0] = self.born[1] = time.monotonic()
        self._sync_pin_video()
        self.update()
        if self.photos.count > 1 and not self.paused_show and self.isVisible():
            self._schedule()
        if notify:
            self.show_toast("Mostrando vídeos do TikTok", 2.0)

    def stop_tiktok(self) -> None:
        if not self.tiktok_mode:
            return
        self.tiktok_mode = False
        self.config["tiktok_on"] = False
        self.save()
        self._stop_local_show()
        self._update_video_state(TrackState())
        self.reload_photos()
        self.show_toast("TikTok pausado — voltando às suas fotos", 2.0)

    def clear_tiktok_videos(self, quiet: bool = False) -> int:
        if self.tiktok_mode:
            self.stop_tiktok()
        freed = 0
        if TIKTOK_DIR.is_dir():
            for f in list(TIKTOK_DIR.iterdir()):
                try:
                    if f.is_file():
                        freed += f.stat().st_size
                        f.unlink(missing_ok=True)
                except OSError:
                    pass
        self._trash = {p for p in self._trash if p.is_file()}
        if not quiet:
            self.show_toast("Vídeos do TikTok removidos", 2.0)
        return freed

    # ----- Pinterest: fotos aleatórias de uma pesquisa -----
    def _stop_local_show(self) -> None:
        """Interrompe a transição/espera atuais antes de trocar a fonte das fotos."""
        self.hold.stop()
        self.anim.stop()
        self.next_index_ = None
        self.progress = 0.0

    def start_pin_search(self, query: str, notify: bool = True) -> None:
        """Pesquisa `query` no Pinterest e passa a mostrar as fotos encontradas.

        As fotos já baixadas de uma pesquisa anterior aparecem na hora; as
        novas chegam em segundo plano e entram no sorteio sem interromper o que
        está na tela. O videoclipe (se estiver ligado) fica pausado enquanto o
        Pinterest está ativo e volta quando o Pinterest é parado.
        """
        query = " ".join(str(query or "").split())[:120]
        if not query:
            self.show_toast("Digite o que você quer pesquisar", 2.0)
            return
        self.close_search()
        self._stop_local_show()
        self._reset_video()
        self.tiktok_mode = False
        self.config["tiktok_on"] = False
        self.pin_mode = True
        self.pin_query = query
        self.pin_dir = pinterest_cache_dir(PINTEREST_DIR, query)
        self.pin_status = "searching"
        self.pin_message = ""
        self.pin_total = 0
        self.pin_done = 0
        self._pin_dirty = False
        self._pin_reload_at = 0.0
        self.config["pinterest_query"] = query
        self.config["pinterest_on"] = True
        self.save()
        # o que já estava em cache para este termo aparece imediatamente
        self.photos = Photos(self.pin_dir, include_videos=self.pin_videos)
        self.index = random.randrange(self.photos.count) if self.photos.count else 0
        self.born[0] = self.born[1] = time.monotonic()
        self._sync_pin_video()
        self.pin_req = self.pin_feed.search(query, include_videos=self.pin_videos)
        self.update()
        if self.photos.count and not self.paused_show and self.isVisible():
            self._schedule()
        if notify:
            short = query if len(query) <= 30 else query[:29] + "…"
            self.show_toast(f"Pinterest: {short}", 2.0)

    def set_pin_videos(self, enabled: bool) -> None:
        enabled = bool(enabled) and HAS_VIDEO
        if enabled == self.pin_videos:
            return
        self.pin_videos = enabled
        self.config["pinterest_videos"] = enabled
        self.save()
        if self.pin_mode and self.pin_query:
            self.start_pin_search(self.pin_query, notify=False)
        self.show_toast("Vídeos do Pinterest ativados" if enabled else "Vídeos do Pinterest desativados", 2.0)

    def _pin_video_active(self) -> bool:
        slide_video_mode = (self.pin_mode and self.pin_videos) or self.tiktok_mode
        return bool(slide_video_mode and HAS_VIDEO and self.video_player is not None
                    and 0 <= self.index < self.photos.count and self.photos.is_video(self.index))

    def _sync_pin_video(self) -> None:
        if self.video_player is None:
            return
        if self._pin_video_active():
            # vídeo de slide (TikTok/Pinterest) toca do começo ao fim, sem o
            # temporizador das fotos; quem decide o próximo é o fim do vídeo
            self.hold.stop()
            should_loop = (self.photos.count == 1)
            path = str(self.photos.paths[self.index])
            if path != self._pin_video_path:
                self._pin_video_path = path
                self.video_player.set_speed(self.play_speed)
                self.video_player.load(path, loop=should_loop)
            else:
                self.video_player.set_loop(should_loop)
        elif self._pin_video_path:
            self._pin_video_path = ""
            if not self._video_active():
                self.video_player.clear()

    def _on_slide_video_end(self) -> None:
        """Vídeo do TikTok/Pinterest terminou.

        Se há outro item na fila, passa para ele; se este é o único, toca de novo
        do início sem nunca ficar pausado.
        """
        player = self.video_player
        if player is None:
            return
        now = time.monotonic()
        if self.photos.count > 1:
            self.hold.stop()
            self.change_photo()
            return
        # único vídeo na fila: garante loop infinito nativo e recomeça imediatamente
        player.set_loop(True)
        last = getattr(self, "_pin_restart_at", 0.0)
        stuck = (now - last < 1.8 and player.position() < 0.25 and not player.is_playing())
        if not stuck:
            player.restart()
        else:
            self._pin_video_path = ""
            self._sync_pin_video()
        self._pin_restart_at = now
        self._pin_keepalive_at = now
        self.born[0] = time.monotonic()
        self.update()

    def _is_downloaded_video(self, path: Path, roots: list[Path] | None = None) -> bool:
        """True para vídeos baixados (TikTok/Pinterest), que podem ser apagados do disco."""
        if path.suffix.lower() not in VIDEO_EXTS:
            return False
        try:
            resolved = path.resolve()
        except OSError:
            return False
        if roots is None:
            roots = [TIKTOK_DIR]
            if self.pin_dir is not None:
                roots.append(self.pin_dir)
        for root in roots:
            try:
                if root is not None and root.resolve() in resolved.parents:
                    return True
            except OSError:
                continue
        return False

    def _retire_video(self, path: Path, force: bool = False, root: Path | None = None) -> None:
        """Marca um vídeo já exibido para ser apagado do computador."""
        path = Path(path)
        roots = [TIKTOK_DIR] + ([root] if root is not None else [])
        if self.pin_dir is not None:
            roots.append(self.pin_dir)
        if not self._is_downloaded_video(path, roots):
            return
        if (not force and 0 <= self.index < self.photos.count
                and self.photos.paths[self.index] == path):
            return  # ainda é o que está na tela (ex.: fila com um só): fica para repetir
        self._trash.add(path)
        QTimer.singleShot(900, self._process_trash)

    def _cancel_slide_video(self, retire: bool = True) -> None:
        """Interrompe o vídeo de slide atual (TikTok/Pinterest); se pedido, apaga o arquivo."""
        if self._pin_video_active() and self.video_player is not None:
            if retire:
                self._retire_video(self.photos.paths[self.index], force=True)
            if not self._video_active():
                self.video_player.clear()
        self._pin_video_path = ""

    def _process_trash(self) -> None:
        """Apaga os vídeos já exibidos (tenta de novo se o player ainda estiver usando)."""
        if not self._trash:
            return
        current = ""
        if self._pin_video_active() and self._pin_video_path:
            try:
                current = str(Path(self._pin_video_path).resolve()).casefold()
            except OSError:
                current = str(self._pin_video_path).casefold()
        changed = False
        for path in list(self._trash):
            try:
                here = str(path.resolve()).casefold()
            except OSError:
                here = str(path).casefold()
            if current and here == current:
                continue
            try:
                path.unlink()
                self._trash.discard(path)
                changed = True
            except FileNotFoundError:
                self._trash.discard(path)
            except OSError:
                continue  # ainda em uso: tenta de novo em instantes
        if changed:
            self._reload_after_trash()
        if self._trash:
            QTimer.singleShot(2500, self._process_trash)

    def _reload_after_trash(self) -> None:
        """Tira da fila os vídeos já apagados, sem reiniciar o que está na tela."""
        current = self.photos.names[self.index] if 0 <= self.index < self.photos.count else None
        if self.tiktok_mode:
            self.reload_photos(prefer=current, directory=TIKTOK_DIR, keep_snapshot=True)
        elif self.pin_mode and self.pin_dir is not None:
            self.reload_photos(prefer=current, directory=self.pin_dir, keep_snapshot=True)

    def _drop_broken_video(self) -> None:
        """Vídeo que não abriu (ex.: arquivo apagado pela limpeza): tira da fila e segue."""
        if not (0 <= self.index < self.photos.count):
            return
        path = self.photos.paths[self.index]
        if self.tiktok_mode and path.is_file():
            # no TikTok, nunca apaga o arquivo nem sai do modo sozinho
            self._pin_video_path = ""
            if self.photos.count > 1:
                self.change_photo()
            else:
                QTimer.singleShot(300, self._sync_pin_video)
            return
        if self._is_downloaded_video(path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        directory = TIKTOK_DIR if self.tiktok_mode else (self.pin_dir if self.pin_mode else None)
        if directory is None:
            return
        if self.tiktok_mode and not self._has_tiktok_files():
            self.stop_tiktok()
            return
        self.reload_photos(index=self.index, directory=directory, keep_snapshot=True)

    def _housekeeping(self) -> None:
        """Limpeza automática: mantém os downloads dentro dos limites."""
        for folder in (TIKTOK_DIR, PINTEREST_DIR, VIDEO_CACHE_DIR):
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            cleanup_parts(folder)
        keep = {self._pin_video_path} if (self._pin_video_active() and self._pin_video_path) else set()
        prune_folder(TIKTOK_DIR, TIKTOK_MAX_FILES, TIKTOK_MAX_BYTES, exts=TIKTOK_EXTS, keep=keep)
        self._process_trash()

    def _exit_pin_state(self) -> None:
        """Sai do modo Pinterest (cancela a pesquisa); quem chama decide o que mostrar."""
        self.pin_feed.cancel()
        self.pin_req = 0
        self.pin_mode = False
        self.pin_dir = None
        self.pin_status = "idle"
        self.pin_message = ""
        self.pin_total = 0
        self.pin_done = 0
        self._pin_dirty = False
        if self.config.get("pinterest_on"):
            self.config["pinterest_on"] = False
            self.save()

    def stop_pinterest(self) -> None:
        """Para o Pinterest e volta às fotos locais (ou ao videoclipe, se estiver ligado)."""
        if not self.pin_mode:
            self.show_toast("O Pinterest não está ativo", 1.8)
            return
        self._exit_pin_state()
        self._stop_local_show()
        self._update_video_state(TrackState())
        if not self._video_active():
            self.reload_photos()
        self.show_toast("Pinterest parado · suas fotos de volta", 2.0)
        self.update()

    def _on_pin_found(self, req: int, total: int, cached: int, _query: str) -> None:
        if req != self.pin_req or not self.pin_mode:
            return
        self.pin_status = "downloading"
        self.pin_total = total
        self.pin_done = cached
        self.update()

    def _on_pin_image(self, req: int, _path: str, done: int, total: int) -> None:
        if req != self.pin_req or not self.pin_mode:
            return
        self.pin_status = "downloading"
        self.pin_done = done
        self.pin_total = total
        self._pin_dirty = True
        self.update()

    def _on_pin_finished(self, req: int, ready: int, total: int) -> None:
        if req != self.pin_req or not self.pin_mode:
            return
        if ready <= 0 and self.photos.count == 0:
            self._exit_pin_state()
            self._stop_local_show()
            self._update_video_state(TrackState())
            if not self._video_active():
                self.reload_photos()
            self.show_toast("Nenhuma foto encontrada no Pinterest", 2.4)
            return
        self.pin_status = "ready"
        self.pin_done = ready
        self.pin_total = total
        self._pin_dirty = True
        # sem aviso de "X fotos prontas": o cartão já mostra as fotos chegando
        self.update()

    def _on_pin_failed(self, req: int, message: str) -> None:
        if req != self.pin_req or not self.pin_mode:
            return
        self.pin_message = message or "Não foi possível pesquisar no Pinterest"
        if self.photos.count:
            # ainda dá para mostrar as fotos que já estavam salvas desta pesquisa
            self.pin_status = "ready"
            self.show_toast(f"{self.pin_message} · mostrando as salvas", 2.8)
            self.update()
            return
        message = self.pin_message
        self._exit_pin_state()
        self._stop_local_show()
        self._update_video_state(TrackState())
        if not self._video_active():
            self.reload_photos()
        self.show_toast(message, 2.8)

    def shutdown_pinterest(self) -> None:
        if self.pin_feed is not None:
            self.pin_feed.close()

    def open_volume(self, persist: bool = False) -> None:
        """Abre a barra de volume.

        persist=True (clique no botão, arrasto, mudo): fica aberta enquanto o
        mouse estiver no cartão. persist=False (roda do mouse): some sozinha
        depois de 2,5 s, como antes.
        """
        if not self.vol_open and self.vol_anim < .01:
            self.knob, self.knob_v = float(max(0, self.volume_now())), 0.0
        self.vol_open = True
        self.vol_pin = self.vol_pin or bool(persist)
        self.vol_until = time.monotonic() + 2.5

    def volume_limit(self) -> int:
        return 200 if self.boost.available else 100

    def volume_now(self) -> int:
        """Valor mostrado na barra: volume do Spotify, ou 100 + boost."""
        return 100 + self.boost.level if self.boost.level else self.state.volume

    def set_volume(self, percent: float, persist: bool = True) -> None:
        percent = int(round(max(0, min(self.volume_limit(), percent))))
        spotify = min(100, percent)
        now = time.monotonic()
        self.boost_at = now
        self._volume_set_at = now
        self.boost.set(percent - spotify)
        self.state = TrackState(**{**self.state.__dict__, "volume": spotify, "muted": False,
                                   "position": self.position()})
        self.state_at = now
        if self.music_player.active:
            self.music_player.set_volume(spotify / 100)
        else:
            self.backend.set_volume(spotify / 100)
        self.open_volume(persist)
        self.update()

    def step_volume(self, sign: int) -> None:
        if self.state.volume < 0:
            self.backend.system_volume(sign > 0)
            return
        if sign > 0 and self.volume_now() >= 100 and not self.boost.available:
            self.show_toast(BOOST_HINT)
            return
        self.set_volume(self.volume_now() + 5 * sign, persist=False)

    def volume_icon(self) -> str:
        if self.state.muted or self.state.volume == 0:
            return "vol_mute"
        return "vol_down" if 0 <= self.state.volume < 50 else "vol_up"

    def _slide_volume(self, x: float) -> None:
        bar, limit = self.rects()["slider"], self.volume_limit()
        value = (x - bar.left()) / bar.width() * limit
        if limit > 100 and abs(value - 100) < 4:  # ímã no 100%
            value = 100
        excess = x - bar.right() if x > bar.right() else min(0.0, x - bar.left())
        self.over = math.copysign(7 * self.s * (1 - math.exp(-abs(excess) / 45)), excess)
        if limit == 100 and x > bar.right() + 12 * self.s and not self._boost_hint:
            self._boost_hint = True  # puxou para além dos 100% sem o boost instalado
            self.show_toast(BOOST_HINT)
        self.set_volume(value)

    def _spring_knob(self, step: float) -> bool:
        """Molas da bolinha; devolve True enquanto ainda se move."""
        if not self.vol_open and self.vol_anim < .01:
            return False
        dragging = bool(self.drag and self.drag[0] == "volume")
        target = float(max(0, self.volume_now()))
        hold = 1.0 if dragging else .5 if self.hot == "slider" else 0.0
        stiff, damp = (1100, 58) if dragging else (380, 27)
        n = max(1, math.ceil(step * 240))
        dt = step / n
        for _ in range(n):
            self.knob_v += ((target - self.knob) * stiff - self.knob_v * damp) * dt
            self.knob += self.knob_v * dt
            self.squeeze_v += ((hold - self.squeeze) * 520 - self.squeeze_v * 24) * dt
            self.squeeze += self.squeeze_v * dt
        if not dragging:
            self.over *= math.exp(-step * 16)
        moving = (abs(target - self.knob) > .05 or abs(self.knob_v) > .5 or
                  abs(hold - self.squeeze) > .004 or abs(self.squeeze_v) > .02 or abs(self.over) > .1)
        if not moving:
            self.knob, self.knob_v, self.squeeze, self.squeeze_v, self.over = target, 0.0, hold, 0.0, 0.0
        return moving or dragging

    def position(self) -> float:
        extra = time.monotonic() - self.state_at if self.state.playing else 0
        return min(self.state.duration, self.state.position + extra)

    def show_toast(self, text: str, seconds: float = 1.4) -> None:
        self.toast, self.toast_until = text, time.monotonic() + seconds
        self.update()

    def _on_update_ready(self, installer_path: str) -> None:
        """Chamado quando o novo instalador foi baixado — instala silencioso e reinicia."""
        self.show_toast(f"Atualização baixada — instalando…", 3.0)
        QTimer.singleShot(500, lambda: install_and_restart(installer_path, silent=True))

    # ----- fotos: adicionar, remover e atualização automática da pasta -----
    def _photo_folder_snapshot(self) -> tuple:
        entries = []
        try:
            with os.scandir(PHOTO_DIR) as it:
                for entry in it:
                    try:
                        if entry.is_file() and is_photo(Path(entry.name)):
                            st = entry.stat()
                            entries.append((entry.name, st.st_size, st.st_mtime_ns))
                    except OSError:
                        continue
        except OSError:
            return ()
        return tuple(sorted(entries))

    def _sync_photo_folder(self) -> None:
        """Atualiza sozinho quando fotos são adicionadas, trocadas ou removidas na pasta."""
        if self.pin_mode or self.tiktok_mode:
            return  # Pinterest ou TikTok estão na tela; ao parar, a pasta é relida do zero
        snapshot = self._photo_folder_snapshot()
        if snapshot == self._photo_snapshot:
            return
        old_names = set(self.photos.names)
        old_info = {name: (size, mtime) for name, size, mtime in self._photo_snapshot}
        self.reload_photos()
        new_names = set(self.photos.names)
        added = sorted(new_names - old_names)
        removed = old_names - new_names
        new_info = {name: (size, mtime) for name, size, mtime in snapshot}
        changed = any(old_info.get(n) != new_info.get(n) for n in old_names & new_names)
        if added:
            # mostra na hora a foto recém-chegada; as outras entram no sorteio
            self.index = self.photos.names.index(added[0])
            self.born[0] = self.born[1] = time.monotonic()
            self.hold.stop()
            if not self.paused_show and self.isVisible():
                self._schedule()
            self.update()
        if added and removed:
            self.show_toast("Pasta de fotos atualizada", 2.0)
        elif added:
            n = len(added)
            self.show_toast(f"{n} foto{'s' if n != 1 else ''} nova{'s' if n != 1 else ''} na pasta", 2.0)
        elif removed:
            self.show_toast("Foto removida da pasta" if len(removed) == 1 else "Fotos removidas da pasta", 2.0)
        elif changed:
            self.show_toast("Foto atualizada", 1.8)

    def reload_photos(self, prefer: str | None = None, index: int | None = None,
                      directory: Path | None = None, keep_snapshot: bool = False) -> None:
        """Relê a pasta de fotos (ou a pasta do Pinterest) e mantém a foto atual na tela."""
        if directory is None and self.pin_mode:
            self._exit_pin_state()  # recarregar as fotos locais sai do Pinterest
        if directory is None and self.tiktok_mode:
            self.tiktok_mode = False
        self.hold.stop()
        self.anim.stop()
        self.next_index_ = None
        self.progress = 0.0
        old = self.photos.names[self.index] if 0 <= self.index < self.photos.count else None
        include_vids = bool(directory is not None and ((self.pin_mode and self.pin_videos) or self.tiktok_mode))
        self.photos = Photos(directory, include_videos=include_vids)
        if not keep_snapshot:
            self._photo_snapshot = self._photo_folder_snapshot()
        if self.photos.count == 0:
            self.index = 0
        elif prefer and prefer in self.photos.names:
            self.index = self.photos.names.index(prefer)
        elif index is not None:
            self.index = max(0, min(index, self.photos.count - 1))
        elif old and old in self.photos.names:
            self.index = self.photos.names.index(old)
        else:
            self.index = max(0, min(self.index, self.photos.count - 1))
        self.born[0] = self.born[1] = time.monotonic()
        self._sync_pin_video()
        self.update()
        if not self.paused_show and self.isVisible():
            self._schedule()

    def add_photos(self) -> None:
        self.close_search()
        last = self.config.get("last_dir") or str(Path.home() / "Pictures")
        if not Path(last).is_dir():
            last = str(Path.home())
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Adicionar fotos ao GxGet", last,
            f"{PHOTO_FILTER};;Todos os arquivos (*.*)")
        if paths:
            self._import_photos(paths)

    def _import_photos(self, paths: list[str]) -> int:
        added = dup = skip = 0
        first = ""
        if paths:
            self.config["last_dir"] = str(Path(paths[0]).parent)
        for raw in paths:
            saved = import_photo(Path(raw))
            if saved is None:
                skip += 1
            elif not saved:
                dup += 1
            else:
                added += 1
                if not first:
                    first = saved
        if added:
            self.reload_photos(prefer=first)
            self.save()
            text = f"{added} foto{'s' if added != 1 else ''} adicionada{'s' if added != 1 else ''}"
            if skip or dup:
                text += f" · {skip + dup} ignorada{'s' if skip + dup != 1 else ''}"
            self.show_toast(text, 2.4)
        elif dup and not skip:
            self.show_toast("Essas fotos já estão no GxGet", 2.0)
        else:
            self.show_toast("Nenhuma foto válida para adicionar", 2.2)
        return added

    def remove_current_photo(self) -> None:
        if not self.photos.count:
            self.show_toast("Nenhuma foto para remover")
            return
        index = self.index
        name = self.photos.names[index]
        if self.tiktok_mode:
            # vídeo do TikTok: solta o player, apaga o arquivo e passa ao próximo
            if self.video_player is not None:
                self.video_player.clear()
            self._pin_video_path = ""
            try:
                (TIKTOK_DIR / name).unlink(missing_ok=True)
            except OSError:
                self.show_toast("Não consegui remover o vídeo")
                return
            if not self._has_tiktok_files():
                self.stop_tiktok()
                self.show_toast("Vídeo removido · fila do TikTok vazia", 2.0)
            else:
                self.reload_photos(index=index, directory=TIKTOK_DIR, keep_snapshot=True)
                left = self.photos.count
                self.show_toast(f"Vídeo removido · {left} restante{'s' if left != 1 else ''}", 2.0)
            return
        pin = self.pin_mode and self.pin_dir is not None
        folder = self.pin_dir if pin else PHOTO_DIR
        try:
            (folder / name).unlink(missing_ok=True)
        except OSError:
            self.show_toast("Não consegui remover a foto")
            return
        if pin:
            # foto do Pinterest: some do cache; a pesquisa continua no que sobrou
            self.reload_photos(index=index, directory=folder, keep_snapshot=True)
        else:
            framing = dict(self.config.get("framing", {}))
            if framing.pop(name, None) is not None:
                self.config["framing"] = framing
            self.reload_photos(index=index)
            self.save()
        left = self.photos.count
        self.show_toast("Foto removida" if left == 0 else f"Foto removida · {left} restante{'s' if left != 1 else ''}", 2.0)

    def remove_all_from_queue(self) -> None:
        """Remove todas da fila na hora, sem perguntar nada.

        Nas fotos locais: apaga todas as fotos da pasta do GxGet (os arquivos
        originais que o usuário adicionou de fora continuam intactos). No
        Pinterest: apaga as fotos em cache dessa pesquisa e volta às suas fotos.
        """
        if self.tiktok_mode:
            # fila do TikTok: apaga todos os vídeos baixados e volta às fotos
            self.remove_tiktok_queue()
            return
        if self.pin_mode and self.pin_dir is not None:
            folder = self.pin_dir
            try:
                entries = list(folder.iterdir())
            except OSError:
                entries = []
            errors = 0
            removed = 0
            for entry in entries:
                try:
                    if entry.is_file() and is_media(entry):
                        entry.unlink(missing_ok=True)
                        removed += 1
                except OSError:
                    errors += 1
            self._exit_pin_state()
            self._stop_local_show()
            self._update_video_state(TrackState())
            if not self._video_active():
                self.reload_photos()
            if not removed and not errors:
                self.show_toast("A fila do Pinterest já está vazia", 2.0)
            elif errors:
                self.show_toast("Algumas fotos não puderam ser removidas", 2.2)
            else:
                self.show_toast(
                    f"Pinterest parado · {removed} foto{'s' if removed != 1 else ''} "
                    f"removida{'s' if removed != 1 else ''}", 2.4)
            return
        try:
            entries = list(PHOTO_DIR.iterdir())
        except OSError:
            entries = []
        framing = dict(self.config.get("framing", {}))
        errors = 0
        removed = 0
        for entry in entries:
            try:
                if entry.is_file() and is_photo(entry):
                    entry.unlink(missing_ok=True)
                    framing.pop(entry.name, None)
                    removed += 1
            except OSError:
                errors += 1
        self.reload_photos()
        if not self.photos.count:
            framing = {}
        self.config["framing"] = framing
        self.save()
        if not removed and not errors and not self.photos.count:
            self.show_toast("A fila já está vazia")
        elif errors:
            self.show_toast("Algumas fotos não puderam ser removidas", 2.2)
        else:
            self.show_toast(
                f"Fila esvaziada · {removed} foto{'s' if removed != 1 else ''} "
                f"removida{'s' if removed != 1 else ''}", 2.2)

    def remove_tiktok_queue(self) -> None:
        """Remove todas da fila do TikTok (apaga os vídeos baixados), sem confirmação."""
        try:
            files = [f for f in TIKTOK_DIR.iterdir() if f.is_file() and is_media(f)]
        except OSError:
            files = []
        if self.tiktok_mode:
            self.stop_tiktok()  # solta o player e volta às fotos/videoclipe
        elif self._pin_video_path and self._is_downloaded_video(Path(self._pin_video_path), [TIKTOK_DIR]):
            # player ainda com um vídeo do TikTok aberto: solta antes de apagar
            if self.video_player is not None and not self._video_active():
                self.video_player.clear()
            self._pin_video_path = ""
        errors = 0
        removed = 0
        for entry in files:
            try:
                entry.unlink(missing_ok=True)
                removed += 1
            except OSError:
                errors += 1
        self._trash = {p for p in self._trash if p.is_file()}
        if not removed and not errors:
            self.show_toast("A fila do TikTok já está vazia", 2.0)
        elif errors:
            self.show_toast("Alguns vídeos do TikTok não puderam ser removidos", 2.2)
        else:
            self.show_toast(
                f"Fila do TikTok esvaziada · {removed} vídeo{'s' if removed != 1 else ''} "
                f"removido{'s' if removed != 1 else ''}", 2.4)

    # nome antigo mantido por compatibilidade
    remove_all_photos = remove_all_from_queue

    def open_photos_folder(self) -> None:
        try:
            PHOTO_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(PHOTO_DIR)))

    # ----- armazenamento e limpeza dos downloads -----
    def _downloads_usage(self) -> list[tuple[str, int, int]]:
        """[(rótulo, bytes, arquivos)] das pastas de mídia do app."""
        pin_bytes, pin_files = tree_usage(PINTEREST_DIR)
        tt_bytes, tt_files = folder_usage(TIKTOK_DIR, TIKTOK_EXTS)
        clip_bytes, clip_files = folder_usage(VIDEO_CACHE_DIR, CLIP_EXTS)
        return [
            ("Pinterest (pesquisa atual)", pin_bytes, pin_files),
            ("Vídeos do TikTok", tt_bytes, tt_files),
            ("Videoclipes (cache)", clip_bytes, clip_files),
        ]

    def storage_summary(self) -> tuple[str, int]:
        """Texto com o espaço usado e o total de downloads (bytes)."""
        lines = []
        downloads = 0
        for label, size, count in self._downloads_usage():
            downloads += size
            lines.append(f"{label}: {human_size(size)} ({count} arquivo{'s' if count != 1 else ''})")
        photo_bytes, photo_files = folder_usage(PHOTO_DIR, PHOTO_EXTS)
        text = "\n".join(lines)
        text += f"\n\nDownloads no total: {human_size(downloads)}"
        text += (f"\nSuas fotos: {human_size(photo_bytes)} "
                 f"({photo_files} arquivo{'s' if photo_files != 1 else ''}) — não são apagadas aqui")
        text += ("\n\nLimites automáticos: TikTok 300 MB / 10 vídeos (cada vídeo é apagado "
                 "depois de exibido); Pinterest 450 MB / 60 itens por pesquisa; videoclipes 1 GB.")
        return text, downloads

    def clear_pinterest_cache(self, quiet: bool = False) -> int:
        """Apaga o cache do Pinterest (a pesquisa atual) e volta às fotos locais."""
        if self.pin_mode:
            self.pin_feed.cancel()
            self.pin_req = 0
        freed = clear_folder(PINTEREST_DIR, exts=STORAGE_MEDIA_EXTS + (".part",))
        if self.pin_mode:
            self._exit_pin_state()
            self._stop_local_show()
            self._update_video_state(TrackState())
            self._sync_pin_video()
            if not self._video_active():
                self.reload_photos()
        if not quiet:
            self.show_toast(f"Cache do Pinterest limpo · {human_size(freed)} liberados", 2.4)
        return freed

    def clear_clip_cache(self, quiet: bool = False) -> int:
        """Apaga os videoclipes em cache (mantém o que estiver tocando agora)."""
        keep: set[str] = set()
        if self._video_active() and self.video_clip and self.video_clip.get("path"):
            keep.add(str(self.video_clip["path"]))
        freed = clear_folder(VIDEO_CACHE_DIR, exts=CLIP_EXTS, keep=keep)
        if not quiet:
            self.show_toast(f"Videoclipes limpos · {human_size(freed)} liberados", 2.4)
        return freed

    def clear_all_downloads(self, quiet: bool = False) -> int:
        """Limpa todos os downloads (Pinterest, TikTok e videoclipes); as suas fotos ficam."""
        freed = self.clear_pinterest_cache(quiet=True)
        freed += self.clear_tiktok_videos(quiet=True)
        freed += self.clear_clip_cache(quiet=True)
        if not quiet:
            self.show_toast(f"Downloads limpos · {human_size(freed)} liberados", 2.6)
        return freed

    def open_downloads_folder(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR)))

    def manage_storage(self) -> None:
        """Tela 'Armazenamento e limpeza': mostra o espaço usado e permite limpar."""
        text, _total = self.storage_summary()
        source = self._menu_item_global_rect("menu_item_7")
        dialog = StorageDialog(self, text, source)
        dialog.exec()
        clicked = dialog.action
        if clicked == "tt":
            freed = self.clear_tiktok_videos(quiet=True)
            self.show_toast(f"Vídeos do TikTok limpos · {human_size(freed)} liberados", 2.4)
        elif clicked == "pin":
            self.clear_pinterest_cache()
        elif clicked == "clip":
            self.clear_clip_cache()
        elif clicked == "all":
            self.clear_all_downloads()
        elif clicked == "open":
            self.open_downloads_folder()

    def _fit_dialog(self, box: QMessageBox) -> None:
        """Mantém janelas/pop-ups dentro da área útil da tela."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        if area is None:
            return
        max_w = max(280, int(area.width() * 0.9))
        max_h = max(200, int(area.height() * 0.85))
        box.setMaximumSize(max_w, max_h)
        box.adjustSize()
        box.resize(min(box.width(), max_w), min(box.height(), max_h))
    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        urls = e.mimeData().urls()
        if any(u.isLocalFile() and is_photo(Path(u.toLocalFile())) for u in urls):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile() and is_photo(Path(u.toLocalFile()))]
        if paths:
            e.acceptProposedAction()
            self._import_photos(paths)

    # ----- animação contínua -----
    def _tick(self) -> None:
        now = time.monotonic()
        step, self._tick_at = min(.1, now - self._tick_at), now
        inside = self.card().contains(QPointF(self.mapFromGlobal(QCursor.pos())))
        busy = False

        def approach(value, target, speed=14.0):
            nonlocal busy
            new = value + (target - value) * (1 - math.exp(-step * speed))
            if abs(new - target) < .004:
                return target
            busy = True
            return new

        dragging_volume = bool(self.drag and self.drag[0] == "volume")
        wheel_open = self.vol_open and now < self.vol_until
        if self.vol_open and not dragging_volume:
            if self.vol_pin:
                # aberta pelo clique/arrasto: só fecha quando o mouse sai do cartão
                if not inside:
                    self.vol_open = False
            elif not wheel_open and self.hot not in ("mute", "slider"):
                self.vol_open = False
        if not self.vol_open:
            self.vol_pin = False
        self.vol_anim = approach(self.vol_anim, 1.0 if self.vol_open else 0.0, 16)
        keep_open = self.reveal > .01 and self.vol_open and self.vol_pin
        self.reveal = approach(self.reveal, 1.0 if inside or self.drag or wheel_open or keep_open
                               or self.search_open or self.menu_open else 0.0, 12)
        # ----- animações do menu: mola interrompível, cascata, switches e chips -----
        reduce_motion = reduce_motion_enabled()
        if reduce_motion:
            target_m = 1.0 if self.menu_open else 0.0
            if self.menu_anim != target_m or self.menu_vel:
                self.menu_anim, self.menu_vel = target_m, 0.0
                busy = True
            self._menu_item_anim = [target_m] * len(MENU_ITEMS)
        else:
            self.menu_anim, self.menu_vel, m_busy = spring_step(
                self.menu_anim, self.menu_vel, 1.0 if self.menu_open else 0.0,
                step, *MOTION_SPRING)
            busy = busy or m_busy
            # itens entram em sequência (22 ms entre eles)
            since_open = now - self._menu_open_t0
            for i in range(len(MENU_ITEMS)):
                cur = self._menu_item_anim[i]
                target_i = (1.0 if (self.menu_open and since_open >= i * 0.022) else 0.0)
                if self.menu_open and target_i == 0.0:
                    busy = busy or self.menu_anim < 0.999
                speed_i = 18.0 if target_i > cur else 24.0
                new = cur + (target_i - cur) * (1 - math.exp(-step * speed_i))
                if abs(target_i - new) < .01:
                    new = target_i
                if new != cur:
                    self._menu_item_anim[i] = new
                    busy = True
            # switches (videoclipe, ajuste livre, player local)
            switches = {"menu_item_4": self.video_mode, "menu_item_5": self.adjust_free,
                        "menu_player": self.local_player}
            for key, on in switches.items():
                cur = self._menu_switch_anim[key]
                target_s = 1.0 if on else 0.0
                new = cur + (target_s - cur) * (1 - math.exp(-step * 22))
                if abs(target_s - new) < .01:
                    new = target_s
                if new != cur:
                    self._menu_switch_anim[key] = new
                    busy = True
            # chips segmentados e indicador deslizante
            active_chips = self._menu_active_chips()
            for block_key, _label, chips in MENU_SEGMENTS:
                active_key = active_chips[block_key]
                active_idx = 0
                for idx, (chip_key, _text) in enumerate(chips):
                    if chip_key == active_key:
                        active_idx = idx
                    cur = self._menu_chip_anim[chip_key]
                    target_c = 1.0 if chip_key == active_key else 0.0
                    new = cur + (target_c - cur) * (1 - math.exp(-step * 20))
                    if abs(target_c - new) < .01:
                        new = target_c
                    if new != cur:
                        self._menu_chip_anim[chip_key] = new
                        busy = True
                pos, vel = self._menu_pill.get(block_key, (float(active_idx), 0.0))
                npos, nvel, pill_busy = spring_step(pos, vel, float(active_idx), step,
                                                    *PILL_SPRING)
                if pill_busy or npos != pos or nvel != vel:
                    self._menu_pill[block_key] = (npos, nvel)
                    busy = busy or pill_busy
            # press (escala 0.97) dos itens/botões do menu
            for key in self._menu_press:
                cur = self._menu_press[key]
                target_p = 1.0 if self.menu_pressed == key else 0.0
                speed_p = 34.0 if target_p > cur else 24.0
                new = cur + (target_p - cur) * (1 - math.exp(-step * speed_p))
                if abs(target_p - new) < .01:
                    new = target_p
                if new != cur:
                    self._menu_press[key] = new
                    busy = True
        # link do Spotify recém-aberto: acorda o backend com frequência até a faixa confirmar
        if now < self._spotify_boost_until:
            if now - self._spotify_boost_at >= 0.15:
                self._spotify_boost_at = now
                self._refresh_backend()
            busy = True
        elif self._spotify_pending is not None:
            self._spotify_pending = None
        if self.menu_panel is not None and self.menu_panel.isVisible():
            if self.menu_open:
                if not self.isVisible() or self._hiding:
                    self.close_menu()
                else:
                    pos = (self.x(), self.y())
                    if pos != self._menu_card_pos:
                        # cartão mudou de lugar com o menu aberto: painel acompanha
                        self.menu_panel.prepare()
                        self._menu_card_pos = pos
                    self.menu_panel.update()
            else:
                # fechando com a mola ao contrário: esconde só ao terminar
                if (reduce_motion or (self.menu_anim <= 0.001
                                      and abs(self.menu_vel) < 0.02)):
                    self._reset_menu_motion()
                    self._hide_menu_panel()
                else:
                    self.menu_panel.update()
        if self.search_open:
            self._place_search()
        self.text_anim = approach(self.text_anim, 1.0, 8)
        for name in self.hover:
            self.hover[name] = approach(self.hover[name], 1.0 if self.hot == name else 0.0, 18)
        busy = self._spring_knob(step) or busy
        self._follow_sound(step, now)
        if self.state.playing:
            self._eq_phase += step
        # Pinterest: fotos novas que chegaram do download entram no sorteio entre
        # uma transição e outra (nunca no meio de uma)
        if (self.pin_mode and self._pin_dirty and self.next_index_ is None
                and self.pin_dir is not None and now - self._pin_reload_at >= 0.5):
            self._pin_dirty = False
            self._pin_reload_at = now
            self.reload_photos(directory=self.pin_dir, keep_snapshot=True)
        if self.pin_mode and not self.photos.count and self.pin_status in ("searching", "downloading"):
            busy = True
        # videoclipe: anima o indicador de carregamento e sincroniza com o Spotify
        if self._video_active():
            if self.video_status in ("searching", "downloading", "loading"):
                busy = True
            if (self.video_clip and self.video_player is not None and
                    self.video_player.loaded_ok and now - self._last_video_sync >= 0.5):
                self._sync_video_playback()
        elif self._pin_video_active():
            busy = True
            p = self.video_player
            if p is not None and self.next_index_ is None:
                if p.at_end():
                    self._on_slide_video_end()
                elif (p.loaded_ok and not p.is_playing() and not self._hiding
                      and now - getattr(self, "_pin_keepalive_at", 0.0) >= 0.8):
                    # o vídeo parou no meio/fim sem avisar (ex.: backend engoliu o
                    # EndOfMedia ou o play): retoma ou considera que terminou e repete
                    self._pin_keepalive_at = now
                    dur = p.duration()
                    if dur > 0.1 and dur - p.position() < 0.25:
                        self._on_slide_video_end()
                    else:
                        p.play()
        elif self.photos.count:
            # GIFs animados: só redesenha quando o quadro atual muda
            animated = [i for i in (self.index, self.next_index_)
                        if i is not None and 0 <= i < self.photos.count and self.photos.is_animated(i)]
            if animated:
                stamp = tuple((i, self.photos.frame_index(
                    i, now - (self.born[0] if i == self.index else self.born[1]))) for i in animated)
                if stamp != getattr(self, "_gif_stamp", None):
                    self._gif_stamp = stamp
                    self.update()
            else:
                self._gif_stamp = None
        # parado e sem movimento: redesenha pouco para poupar CPU
        self._idle = getattr(self, "_idle", 0) + 1
        # animações a 60 fps; só movimento/equalizador a 30 fps
        ambient = (self.motion or self.state.playing) and self._idle % 2 == 0
        if busy or ambient or now < self.toast_until + .4 or self._idle % 15 == 0:
            self.update()

    # ----- pintura -----
    def paintEvent(self, _):
        dpr = self.devicePixelRatioF()
        c = self.card()
        w, h, s = c.width(), c.height(), self.s
        radius = 24 * s
        size = (round(w * dpr), round(h * dpr))
        if self._buffer is None or (self._buffer.width(), self._buffer.height()) != size:
            self._buffer = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
            self._buffer.setDevicePixelRatio(dpr)
            self._mask = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
            self._mask.setDevicePixelRatio(dpr)
            self._mask.fill(Qt.GlobalColor.transparent)
            m = QPainter(self._mask)
            m.setRenderHint(QPainter.RenderHint.Antialiasing)
            m.fillPath(rounded(QRectF(0, 0, w, h), radius), Qt.GlobalColor.black)
            m.end()
            self._shadow = None

        self._buffer.fill(Qt.GlobalColor.transparent)
        p = QPainter(self._buffer)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                         | QPainter.RenderHint.TextAntialiasing)
        p.translate(-SHADOW, -SHADOW)
        if self._video_active() or self._pin_video_active():
            self._paint_video(p, dpr)
        else:
            self._paint_photos(p, dpr, blurred=False)
        self._paint_shade(p)
        self._paint_panel(p, dpr)
        self._paint_top(p)
        self._paint_adjust(p)
        self._paint_menu(p)
        p.resetTransform()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.drawImage(QPointF(0, 0), self._mask)
        p.end()

        out = QPainter(self)
        out.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._shadow is None:
            self._shadow = self._make_shadow(dpr, radius)
        out.drawPixmap(QPointF(0, 0), self._shadow)
        out.drawImage(c.topLeft(), self._buffer)
        self._paint_glow(out, radius)
        out.setPen(QPen(white(46), 1))
        out.drawPath(rounded(c.adjusted(.5, .5, -.5, -.5), radius))
        out.end()

    def _make_shadow(self, dpr: float, radius: float) -> QPixmap:
        pm = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.card()
        for i in range(SHADOW - 2, 0, -1):
            p.fillPath(rounded(c.adjusted(-i, -i + 4, i, i + 1), radius + i), black(7))
        # recorta o miolo para a sombra não vazar por baixo do cartão
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.fillPath(rounded(c.adjusted(1, 1, -1, -1), radius), Qt.GlobalColor.black)
        p.end()
        return pm

    def _draw_photo(self, p, index, born, dpr, blurred, zoom=1.0, dx=0.0, dy=0.0, alpha=1.0):
        c = self.card()
        elapsed = max(0.0, time.monotonic() - born)
        free = self._photo_framing(index)
        sharp, blur = self.photos.get(index, c.width(), c.height(), dpr, elapsed, free=free)
        # enquadramento livre substitui os presets de distância enquanto estiver ativo
        fit = 1.0 if free is not None else self.framing(index) / 100
        # movimento lento, sentido alternado; foto afastada fica parada
        t = min(1.0, elapsed / 12) if self.motion and fit == 1 else 0.0
        drift = 1.0 + .04 * (t if index % 2 == 0 else 1 - t) if fit == 1 else 1.0
        view = 1.08 / drift  # a imagem tem 8% de folga: 1.08 é o enquadramento normal

        def part(pm):
            sw, sh = pm.width() / view, pm.height() / view
            return QRectF((pm.width() - sw) / 2, (pm.height() - sh) / 2, sw, sh)

        target = QRectF(c.center().x() - c.width() * zoom / 2 + dx,
                        c.center().y() - c.height() * zoom / 2 + dy,
                        c.width() * zoom, c.height() * zoom)
        p.setOpacity(max(0.0, min(1.0, alpha)))
        if blurred or fit == 1:
            pm = blur if blurred else sharp
            src = QRectF(pm.rect()) if free is not None else part(pm)
            p.drawPixmap(target, pm, src)
        else:
            # foto menor sobre o próprio desfoque, encostada no topo
            p.drawPixmap(target, blur, part(blur))
            p.fillRect(target, black(60))
            inner = QRectF(target.center().x() - target.width() * fit / 2, target.top(),
                           target.width() * fit, target.height() * fit)
            photo = self.photos.soft(index, c.width() * fit, c.height() * fit, dpr, elapsed)
            p.drawPixmap(inner, photo, QRectF(photo.rect()))
        p.setOpacity(1.0)

    def framing(self, index: int) -> int:
        if self.pin_mode or not (0 <= index < self.photos.count):
            return 100  # fotos do Pinterest aparecem sempre inteiras
        name = self.photos.names[index]
        saved = self.config.get("framing", {}).get(name)
        if saved in FRAMINGS:
            return saved
        return 85 if Path(name).stem in FACE_PHOTOS else 100

    def set_framing(self, value: int) -> None:
        if not self.photos.count or self.pin_mode:
            return
        framing = dict(self.config.get("framing", {}))
        framing[self.photos.names[self.index]] = value
        self.config["framing"] = framing
        self.save()
        self.update()

    def _video_pixmap(self) -> QPixmap | None:
        """Quadro do vídeo já recortado e escalado no tamanho do cartão.

        O clipe vem na maior resolução possível (até 4K); reescalar um quadro
        4K a cada pintura seria caro, então o resultado fica em cache até o
        quadro, a tarja ou o tamanho do cartão mudarem.
        """
        player = self.video_player
        if player is None:
            return None
        frame = player.frame
        if frame is None or frame.isNull():
            return None
        c, dpr = self.card(), self.devicePixelRatioF()
        band = player.frame_band
        pw, ph = max(1, round(c.width() * dpr)), max(1, round(c.height() * dpr))
        target = self._adjust_target()
        zoom, cx, cy = self._video_framing(target) if target else (1.0, 0.5, 0.5)
        key = (player.frame_no, id(frame), band, pw, ph, target, zoom, cx, cy)
        if key == getattr(self, "_video_pix_key", None):
            cached = getattr(self, "_video_pix", None)
            if cached is not None:
                return cached
        iw, ih = frame.width(), frame.height()
        if iw <= 0 or ih <= 0:
            return None
        # zoom 1, cx/cy 0,5 = preencher o cartão; o ajuste livre muda o recorte
        src = video_crop_rect(iw, ih, band, c.width(), c.height(), zoom, cx, cy)
        pm = QPixmap(pw, ph)
        pm.setDevicePixelRatio(dpr)
        painter = QPainter(pm)
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        painter.drawImage(QRectF(0, 0, c.width(), c.height()), frame, src)
        painter.end()
        self._video_pix_key, self._video_pix = key, pm
        return pm

    def _paint_video_frame(self, p: QPainter, image: QImage, rect: QRectF,
                           band: tuple[float, float] | None = None) -> None:
        """Desenha um quadro/imagem preenchendo o retângulo (recorta o excesso).

        band = (topo, base) em fração da altura: descarta as tarjas pretas de
        clipes em formato cinema antes de recortar para caber no cartão.
        """
        iw, ih = image.width(), image.height()
        if iw <= 0 or ih <= 0:
            return
        top, bottom = band if band else (0.0, 1.0)
        top, bottom = max(0.0, min(0.45, top)), max(0.55, min(1.0, bottom))
        if bottom - top < 0.3:
            top, bottom = 0.0, 1.0
        y0, vh = ih * top, ih * (bottom - top)
        scale = max(rect.width() / iw, rect.height() / vh)
        sw = min(iw, rect.width() / scale)
        src = QRectF((iw - sw) / 2, y0, sw, vh)
        p.drawImage(rect, image, src)

    def _paint_video(self, p: QPainter, dpr: float) -> None:
        """Videoclipe tocando no lugar das fotos (ou capa + aviso enquanto carrega)."""
        c, s = self.card(), self.s
        pix = self._video_pixmap()
        has_frame = pix is not None and self.video_player.frame is not None
        if has_frame:
            p.drawPixmap(QPointF(c.left(), c.top()), pix)
        else:
            g = QLinearGradient(c.left(), c.top(), c.right(), c.bottom())
            g.setColorAt(0, QColor(38, 22, 36))
            g.setColorAt(.6, QColor(20, 16, 28))
            g.setColorAt(1, QColor(10, 10, 16))
            p.fillRect(c, g)
            if self.cover_image is not None and not self.cover_image.isNull():
                p.setOpacity(.5)
                self._paint_video_frame(p, self.cover_image, c)
                p.setOpacity(1.0)
                p.fillRect(c, QColor(8, 8, 14, 120))
            glow = QRadialGradient(c.center(), c.width() * .62)
            tint = QColor(self.accent)
            tint.setAlpha(46)
            glow.setColorAt(0, tint)
            tint2 = QColor(self.accent)
            tint2.setAlpha(0)
            glow.setColorAt(1, tint2)
            p.fillRect(c, glow)

        if not has_frame:
            loading = self.video_status in ("searching", "downloading", "loading")
            error = self.video_status == "error"
            cx = c.center().x()
            cy = c.top() + c.height() * .36
            radius = 24 * s
            ring = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
            p.setBrush(black(80))
            p.setPen(QPen(white(40), 1.2 * s))
            p.drawEllipse(ring)
            if loading:
                ang = (time.monotonic() * 300) % 360
                inner_ring = ring.adjusted(6 * s, 6 * s, -6 * s, -6 * s)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(white(46), 4 * s))
                p.drawEllipse(inner_ring)
                p.setPen(QPen(QColor(self.accent), 4 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(inner_ring, int(-ang * 16), int(-110 * 16))
            else:
                draw_icon(p, "film", ring.adjusted(14 * s, 14 * s, -14 * s, -14 * s),
                          "#ffb4ba" if error else "#ffffff")
            max_w = c.width() - 60 * s
            msg = self.video_message or ("Procurando videoclipe…" if loading else "Videoclipe")
            font = self._font(13, QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(white(242))
            msg = QFontMetricsF(font).elidedText(msg, Qt.TextElideMode.ElideRight, max_w)
            p.drawText(QRectF(c.left() + 24 * s, cy + radius + 10 * s, c.width() - 48 * s, 24 * s),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, msg)
            if self.video_status == "downloading" and self.video_progress > 0:
                bar_w = min(180 * s, c.width() - 120 * s)
                bar = QRectF(cx - bar_w / 2, cy + radius + 40 * s, bar_w, 4 * s)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(white(48))
                p.drawRoundedRect(bar, 2 * s, 2 * s)
                p.setBrush(QColor(self.accent))
                fill = max(4 * s, bar.width() * min(1.0, self.video_progress / 100.0))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), fill, bar.height()), 2 * s, 2 * s)
            elif error:
                hint = "Botão direito → Videoclipe para voltar às fotos"
                hf = self._font(10.5)
                p.setFont(hf)
                p.setPen(white(150))
                hint = QFontMetricsF(hf).elidedText(hint, Qt.TextElideMode.ElideRight, max_w)
                p.drawText(QRectF(c.left() + 24 * s, cy + radius + 38 * s, c.width() - 48 * s, 20 * s),
                           Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, hint)

        # (sem selo/rótulo sobre o clipe: o próprio vídeo já mostra que está tocando)

    def _paint_empty(self, p: QPainter) -> None:
        """Tela inicial do GxGet: sem fotos, com o botão de adicionar."""
        c, s = self.card(), self.s
        g = QLinearGradient(c.left(), c.top(), c.right(), c.bottom())
        g.setColorAt(0, QColor(52, 26, 38))
        g.setColorAt(.55, QColor(30, 19, 30))
        g.setColorAt(1, QColor(14, 12, 20))
        p.fillRect(c, g)
        cx, block = c.center().x(), self._empty_block_y()
        glow = QRadialGradient(QPointF(cx, block - 40 * s), c.width() * .62)
        glow.setColorAt(0, QColor(226, 58, 72, 60))
        glow.setColorAt(1, QColor(226, 58, 72, 0))
        p.fillRect(c, glow)

        size = 62 * s
        box = QRectF(cx - size / 2, block - 84 * s, size, size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white(28))
        p.drawRoundedRect(box, 18 * s, 18 * s)
        draw_icon(p, "photo", box.adjusted(14 * s, 14 * s, -14 * s, -14 * s), "#ffe1e4")

        p.setPen(white(242))
        p.setFont(self._font(15.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(c.left(), block - 10 * s, c.width(), 24 * s),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, "Nenhuma foto ainda")
        p.setPen(white(150))
        p.setFont(self._font(11.5))
        p.drawText(QRectF(c.left(), block + 17 * s, c.width(), 18 * s),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                   "Adicione fotos ou arraste e solte aqui")

        btn = self.add_button_rect()
        hover = self.hover.get("add", 0.0)
        grow = 1 + .04 * hover - (.05 if self.pressed == "add" else 0)
        shown = QRectF(btn.center().x() - btn.width() * grow / 2,
                       btn.center().y() - btn.height() * grow / 2,
                       btn.width() * grow, btn.height() * grow)
        color = QColor(int(MX_RED.red() + 18 * hover), int(MX_RED.green() + 14 * hover),
                       int(MX_RED.blue() + 14 * hover))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(shown, shown.height() / 2, shown.height() / 2)
        draw_icon(p, "plus", QRectF(shown.left() + 20 * s, shown.center().y() - 8 * s, 16 * s, 16 * s))
        p.setPen(white(255))
        p.setFont(self._font(12.5, QFont.Weight.DemiBold))
        p.drawText(shown.adjusted(22 * s, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, "Adicionar fotos")

    def _paint_pin_wait(self, p: QPainter, blurred: bool) -> None:
        """Cartão de espera do Pinterest (pesquisando/baixando) ou aviso de vazio."""
        c, s = self.card(), self.s
        g = QLinearGradient(c.left(), c.top(), c.right(), c.bottom())
        g.setColorAt(0, QColor(74, 22, 34))
        g.setColorAt(.55, QColor(36, 18, 28))
        g.setColorAt(1, QColor(14, 12, 20))
        p.fillRect(c, g)
        if blurred:
            return
        cx = c.center().x()
        block = self._empty_block_y()
        glow = QRadialGradient(QPointF(cx, block - 40 * s), c.width() * .62)
        glow.setColorAt(0, QColor(226, 58, 72, 70))
        glow.setColorAt(1, QColor(226, 58, 72, 0))
        p.fillRect(c, glow)

        loading = self.pin_status in ("searching", "downloading")
        if loading:
            radius, cy = 26 * s, block - 52 * s
            ring = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
            p.setBrush(black(70))
            p.setPen(QPen(white(42), 1.2 * s))
            p.drawEllipse(ring)
            ang = (time.monotonic() * 300) % 360
            inner = ring.adjusted(6 * s, 6 * s, -6 * s, -6 * s)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(white(44), 4 * s))
            p.drawEllipse(inner)
            p.setPen(QPen(QColor(246, 88, 102), 4 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(inner, int(-ang * 16), int(-110 * 16))
        else:
            size = 62 * s
            box = QRectF(cx - size / 2, block - 96 * s, size, size)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(white(28))
            p.drawRoundedRect(box, 18 * s, 18 * s)
            draw_icon(p, "photo", box.adjusted(14 * s, 14 * s, -14 * s, -14 * s), "#ffe1e4")

        max_w = c.width() - 56 * s
        progress = None
        if self.pin_status == "searching":
            title = "Pesquisando no Pinterest…"
            sub = f"“{self.pin_query}”" if self.pin_query else ""
        elif self.pin_status == "downloading":
            title = "Baixando fotos do Pinterest…"
            sub = f"{self.pin_done} de {self.pin_total}" if self.pin_total else self.pin_query
            progress = (self.pin_done / self.pin_total) if self.pin_total else 0.0
        elif self.pin_status == "error":
            title = self.pin_message or "Não foi possível pesquisar no Pinterest"
            sub = ""
        else:
            title = "Nenhuma foto do Pinterest"
            sub = "Botão direito → Pinterest → Parar Pinterest"
        p.setPen(white(244))
        font = self._font(15.5, QFont.Weight.DemiBold)
        p.setFont(font)
        title = QFontMetricsF(font).elidedText(title, Qt.TextElideMode.ElideRight, max_w)
        p.drawText(QRectF(c.left() + 28 * s, block - 12 * s, c.width() - 56 * s, 24 * s),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, title)
        if sub:
            sub_font = self._font(11.5)
            p.setPen(white(160))
            p.setFont(sub_font)
            sub = QFontMetricsF(sub_font).elidedText(sub, Qt.TextElideMode.ElideRight, max_w)
            p.drawText(QRectF(c.left() + 28 * s, block + 15 * s, c.width() - 56 * s, 18 * s),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, sub)
        if progress is not None:
            bar_w = min(170 * s, c.width() - 110 * s)
            bar = QRectF(cx - bar_w / 2, block + 46 * s, bar_w, 4 * s)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(white(46))
            p.drawRoundedRect(bar, 2 * s, 2 * s)
            if self.pin_done > 0:
                p.setBrush(QColor(MX_RED))
                fill = max(4 * s, bar.width() * max(0.0, min(1.0, progress)))
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), fill, bar.height()), 2 * s, 2 * s)

    def _paint_photos(self, p, dpr, blurred):
        if not self.photos.count:
            if self.pin_mode:
                self._paint_pin_wait(p, blurred)
            else:
                self._paint_empty(p)
            return
        t = self.progress
        a, b = (self.index, self.born[0]), (self.next_index_, self.born[1])
        draw = lambda item, **kw: self._draw_photo(p, *item, dpr, blurred, **kw)
        if self.next_index_ is None:
            return draw(a)
        kind = self.transition
        if kind == "zoom_in":
            # esmaecer com um leve zoom de aproximação
            draw(a, zoom=1 + .07 * t)
            draw(b, zoom=1.07 - .07 * t, alpha=t)
        elif kind == "zoom_out":
            # esmaecer com um leve zoom de afastamento
            draw(a, zoom=1 + .04 * t)
            draw(b, zoom=1.09 - .09 * t, alpha=t)
        else:
            # esmaecer puro (crossfade)
            draw(a)
            draw(b, alpha=t)

    def _paint_shade(self, p):
        c, s = self.card(), self.s
        bottom = QLinearGradient(0, c.bottom() - 190 * s, 0, c.bottom())
        bottom.setColorAt(0, black(0))
        bottom.setColorAt(1, black(150))
        p.fillRect(QRectF(c.left(), c.bottom() - 190 * s, c.width(), 190 * s), bottom)
        top = QLinearGradient(0, c.top(), 0, c.top() + 76 * s)
        top.setColorAt(0, black(95 * self.reveal))
        top.setColorAt(1, black(0))
        p.fillRect(QRectF(c.left(), c.top(), c.width(), 76 * s), top)

    def _font(self, px: float, weight=QFont.Weight.Normal) -> QFont:
        font = QFont("Segoe UI Variable Display")
        font.setFamilies(["Segoe UI Variable Display", "Segoe UI"])
        font.setPixelSize(max(8, round(px * self.s)))
        font.setWeight(weight)
        return font

    def _paint_panel(self, p, dpr):
        s, pn, r, st = self.s, self.panel(), self.rects(), self.state
        glass = rounded(pn, 18 * s)
        p.save()
        p.setClipPath(glass)
        if self._video_active():
            pix = self._video_pixmap()
            if pix is not None:
                p.drawPixmap(QPointF(self.card().left(), self.card().top()), pix)
            else:
                p.fillRect(self.card(), QColor(12, 10, 18))
        else:
            self._paint_photos(p, dpr, blurred=True)
        p.fillRect(pn, QColor(14, 14, 20, 135))
        tint = QColor(self.accent)
        tint.setAlpha(34)
        p.fillRect(pn, tint)

        # capa
        art = QRectF(pn.left() + 10 * s, pn.top() + 10 * s, 40 * s, 40 * s)
        p.save()
        p.setClipPath(rounded(art, 9 * s), Qt.ClipOperation.IntersectClip)
        if self.cover:
            side = min(self.cover.width(), self.cover.height())
            p.setOpacity(self.text_anim)
            p.drawPixmap(art, self.cover, QRectF((self.cover.width() - side) / 2,
                                                 (self.cover.height() - side) / 2, side, side))
            p.setOpacity(1)
        else:
            p.fillRect(art, white(30))
            draw_icon(p, "note", art.adjusted(9 * s, 9 * s, -9 * s, -9 * s))
        p.restore()

        # título e artista
        left = art.right() + 10 * s
        width = pn.right() - left - 36 * s
        slide = (1 - self.text_anim) * 12 * s
        lines = ((st.title or ("Spotify" if not st.available else "—"),
                  self._font(14.5, QFont.Weight.DemiBold), 245, art.top() + 17 * s),
                 (st.artist if st.available else "Nada tocando", self._font(11.5), 180,
                  art.top() + 34 * s))
        for text, font, alpha, y in lines:
            p.setFont(font)
            p.setPen(white(alpha * self.text_anim))
            text = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, width)
            p.drawText(QPointF(left + slide, y), text)

        # equalizador
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent if st.playing else white(90 if st.available else 45))
        base = art.center().y() + 8 * s
        for i, speed in enumerate((7.3, 9.1, 6.2, 8.4)):
            level = (.25 + .75 * abs(math.sin(self._eq_phase * speed + i * 1.7))) if st.playing else .22
            height = 16 * s * level
            p.drawRoundedRect(QRectF(pn.right() - 30 * s + i * 5.2 * s, base - height, 3 * s, height),
                              1.5 * s, 1.5 * s)

        # progresso
        bar, grow = r["bar"], self.hover["bar"]
        thick = (3 + 2 * grow) * s
        track = QRectF(bar.left(), bar.center().y() - thick / 2, bar.width(), thick)
        p.setBrush(white(48))
        p.drawRoundedRect(track, thick / 2, thick / 2)
        fraction = self.position() / st.duration if st.duration > 0 else 0
        if fraction > 0:
            done = QRectF(track.left(), track.top(), max(thick, track.width() * fraction), thick)
            p.setBrush(self.accent)
            p.drawRoundedRect(done, thick / 2, thick / 2)
            if grow > 0:
                p.setBrush(white(255))
                p.drawEllipse(QPointF(done.right(), done.center().y()), 5 * s * grow, 5 * s * grow)

        # controles (aparecem com o mouse); o volume abre uma barra no lugar deles
        if self.reveal > .01:
            shown, v = max(0.0, (self.reveal - .25) / .75), self.vol_anim
            p.setOpacity(shown * (1 - v))
            for name in (() if self.search_open else ("search", "prev", "play", "next", "repeat", "volume")):
                self._paint_button(p, name, r[name])
            if v > .01:
                p.setOpacity(shown * v)
                self._paint_slider(p, r)
            p.setOpacity(1)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(white(38), 1))
        p.drawPath(rounded(pn.adjusted(.5, .5, -.5, -.5), 18 * s))

    def _paint_slider(self, p, r):
        s, st = self.s, self.state
        self._paint_button(p, "mute", r["mute"])
        area = r["slider"]
        grab = self.squeeze
        thick = (5 + 2.5 * grab) * s
        track = QRectF(area.left(), area.center().y() - thick / 2, area.width(), thick)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white(48))
        p.drawRoundedRect(track, thick / 2, thick / 2)
        label = "—"
        if st.volume >= 0:
            value, limit = self.volume_now(), self.volume_limit()
            at = max(0.0, min(1.0, self.knob / limit))
            x = track.left() + track.width() * at + self.over
            y = track.center().y()
            if limit > 100:  # marca dos 100%
                p.setBrush(white(120))
                mid = track.left() + track.width() / 2
                p.drawRoundedRect(QRectF(mid - s, y - 6 * s, 2 * s, 12 * s), s, s)
            # a cor passa suavemente para laranja no boost
            mix = max(0.0, min(1.0, (self.knob - 97) / 12)) if limit > 100 else 0.0
            a_, b_ = self.accent, QColor(255, 140, 50)
            color = QColor(int(a_.red() + (b_.red() - a_.red()) * mix),
                           int(a_.green() + (b_.green() - a_.green()) * mix),
                           int(a_.blue() + (b_.blue() - a_.blue()) * mix))
            p.setBrush(white(90) if st.muted else color)
            p.drawRoundedRect(QRectF(track.left(), track.top(), max(thick, x - track.left()), thick),
                              thick / 2, thick / 2)

            radius = (6.5 + 2.2 * grab) * s
            speed = abs(self.knob_v) / limit * track.width()  # px por segundo
            stretch = min(.38, speed / 1100)
            rx, ry = radius * (1 + stretch), radius * (1 - stretch * .45)
            if grab > .02:  # halo
                halo = QColor(color)
                halo.setAlpha(int(max(0.0, min(1.0, grab)) * 70))
                p.setBrush(halo)
                p.drawEllipse(QPointF(x, y), radius * 2, radius * 2)
            for k in (3, 2, 1):  # sombra suave
                p.setBrush(black(16))
                p.drawEllipse(QPointF(x, y + 1.5 * s), rx + k * .8 * s, ry + k * .8 * s)
            shine = QRadialGradient(QPointF(x - rx * .25, y - ry * .35), radius * 1.8)
            shine.setColorAt(0, white(255))
            shine.setColorAt(1, QColor(222, 224, 232))
            p.setBrush(shine)
            p.drawEllipse(QPointF(x, y), rx, ry)
            label = "mudo" if st.muted else f"{value}%"
        p.setPen(white(235))
        p.setFont(self._font(11.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(area.right() + 6 * s, area.top(), 42 * s, area.height()),
                   Qt.AlignmentFlag.AlignCenter, label)

    def _paint_button(self, p, name, rect):
        hover = self.hover[name]
        scale = 1 + .09 * hover - (.1 if self.pressed == name else 0)
        half = rect.width() * scale / 2
        box = QRectF(rect.center().x() - half, rect.center().y() - half, half * 2, half * 2)
        p.setPen(Qt.PenStyle.NoPen)
        if name == "play":
            glow = QRadialGradient(box.center(), box.width() * .8)
            color = QColor(self.accent)
            color.setAlpha(int(70 + 80 * hover))
            glow.setColorAt(.55, color)
            color = QColor(self.accent)
            color.setAlpha(0)
            glow.setColorAt(1, color)
            p.setBrush(glow)
            p.drawEllipse(box.center(), box.width() * .8, box.width() * .8)
            p.setBrush(white(255))
            p.drawEllipse(box)
            icon = "pause" if self.state.playing else "play"
            m = box.width() * .25
            draw_icon(p, icon, box.adjusted(m, m, -m, -m), "#101014")
        else:
            p.setBrush(white(36 * hover))
            p.drawEllipse(box)
            if name == "repeat":
                mode = self.state.repeat_mode
                icon = "repeat_one" if mode == 1 else "repeat"
                color = self.accent.name() if mode in (1, 2) else "#ffffff"
                m = box.width() * .18
                if mode == 0:
                    p.save()
                    p.setOpacity(p.opacity() * 0.72)
                    draw_icon(p, icon, box.adjusted(m, m, -m, -m), color)
                    p.restore()
                else:
                    draw_icon(p, icon, box.adjusted(m, m, -m, -m), color)
            else:
                icon = self.volume_icon() if name in ("volume", "mute") else name
                m = box.width() * .18
                draw_icon(p, icon, box.adjusted(m, m, -m, -m))

    def _paint_top(self, p):
        s, r = self.s, self.rects()
        if self.reveal > .01:
            hover = self.hover["close"]
            box = r["close"].adjusted(-1.5 * s * hover, -1.5 * s * hover, 1.5 * s * hover, 1.5 * s * hover)
            p.setOpacity(self.reveal)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(int(20 + 206 * hover), int(20 + 42 * hover), int(26 + 44 * hover), 190))
            p.drawEllipse(box)
            draw_icon(p, "close", box.adjusted(7 * s, 7 * s, -7 * s, -7 * s))
            hover = self.hover["minimize"]
            box = r["minimize"].adjusted(-1.5 * s * hover, -1.5 * s * hover, 1.5 * s * hover, 1.5 * s * hover)
            p.setBrush(QColor(int(20 + 70 * hover), int(20 + 70 * hover), int(26 + 76 * hover), 190))
            p.drawEllipse(box)
            draw_icon(p, "minimize", box.adjusted(7 * s, 7 * s, -7 * s, -7 * s))
            if "add_top" in r:
                hover = self.hover["add_top"]
                box = r["add_top"].adjusted(-1.5 * s * hover, -1.5 * s * hover, 1.5 * s * hover, 1.5 * s * hover)
                p.setBrush(QColor(int(20 + 200 * hover), int(20 + 26 * hover), int(26 + 32 * hover), 190))
                p.drawEllipse(box)
                draw_icon(p, "plus", box.adjusted(8 * s, 8 * s, -8 * s, -8 * s))
            if "next_photo" in r:
                hover = self.hover["next_photo"]
                box = r["next_photo"].adjusted(-1.5 * s * hover, -1.5 * s * hover, 1.5 * s * hover, 1.5 * s * hover)
                p.setBrush(QColor(int(20 + 70 * hover), int(20 + 70 * hover), int(26 + 76 * hover), 190))
                p.drawEllipse(box)
                draw_icon(p, "next_photo", box.adjusted(7 * s, 7 * s, -7 * s, -7 * s))
            grip, c = r["grip"], self.card()
            p.setPen(QPen(white(120 + 135 * self.hover["grip"]), 1.6 * s, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap))
            for k in (5, 9):
                p.drawLine(QPointF(c.right() - k * s - s, c.bottom() - 4 * s),
                           QPointF(c.right() - 4 * s, c.bottom() - k * s - s))
            p.setOpacity(1)
        left = self.toast_until - time.monotonic()
        if left > -.25 and self.toast:
            c = self.card()
            font = self._font(12, QFont.Weight.DemiBold)
            fm = QFontMetricsF(font)
            max_w = max(80.0, c.width() - 24 * s)
            pad_x = 26 * s
            text = self.toast
            if fm.horizontalAdvance(text) + pad_x > max_w:
                font = self._font(10.5, QFont.Weight.DemiBold)
                fm = QFontMetricsF(font)
                text = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(20.0, max_w - pad_x))
            width = min(max_w, fm.horizontalAdvance(text) + pad_x)
            box = QRectF(c.center().x() - width / 2, c.top() + 50 * s, width, 28 * s)
            p.setOpacity(max(0.0, min(1.0, (left + .25) / .25)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(14, 14, 20, 210))
            p.drawRoundedRect(box, 14 * s, 14 * s)
            p.setPen(white(255))
            p.setFont(font)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
            p.setOpacity(1)

    def _paint_adjust(self, p: QPainter) -> None:
        """Aviso do ajuste livre (topo do cartão) com o zoom atual e o botão Concluir."""
        if not self.adjust_free or not self._adjust_target():
            return
        s = self.s
        bar = self._adjust_bar()
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 12, 18, 210))
        p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self.accent, 1.2 * s))
        p.drawRoundedRect(bar.adjusted(.6, .6, -.6, -.6), bar.height() / 2, bar.height() / 2)
        target = self._adjust_target()
        zoom = self._video_framing(target)[0] if target else 1.0
        btn = self.rects().get("adjust_done")
        text_rect = QRectF(bar.left() + 12 * s, bar.top(),
                           max(10.0, (btn.left() if btn is not None else bar.right() - 8 * s) - bar.left() - 12 * s),
                           bar.height())
        font = self._font(11, QFont.Weight.DemiBold)
        p.setFont(font)
        p.setPen(white(240))
        label = f"Ajuste livre · arraste p/ mover · roda: zoom {round(zoom * 100)}%"
        label = QFontMetricsF(font).elidedText(label, Qt.TextElideMode.ElideRight, text_rect.width())
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        if btn is not None:
            hover = self.hover.get("adjust_done", 0.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.accent).lighter(int(100 + 22 * hover)))
            p.drawRoundedRect(btn, btn.height() / 2, btn.height() / 2)
            p.setPen(QColor("#101014"))
            p.setFont(self._font(10.5, QFont.Weight.Bold))
            p.drawText(btn, Qt.AlignmentFlag.AlignCenter, "Concluir")
        p.restore()

    def _paint_menu(self, p: QPainter) -> None:
        """Botão de abrir o menu (topo esquerdo do cartão). O painel abre ao lado, em janela própria."""
        s = self.s
        show = max(0.0, self.reveal)
        if show > .01:
            hover = max(self.hover.get("menu_btn", 0.0), 0.6 if self.menu_open else 0.0)
            box = self._menu_button_rect()
            box = box.adjusted(-1.5 * s * hover, -1.5 * s * hover, 1.5 * s * hover, 1.5 * s * hover)
            p.save()
            p.setOpacity(show)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(int(20 + 70 * hover), int(20 + 70 * hover), int(26 + 76 * hover), 190))
            p.drawEllipse(box)
            draw_icon(p, "menu", box.adjusted(7 * s, 7 * s, -7 * s, -7 * s))
            p.restore()

    def _paint_menu_segment(self, p: QPainter, area: QRectF, g: dict[str, QRectF],
                            chips: tuple, active_key: str, enabled: bool, s: float,
                            label: str, pill_pos: float = 0.0) -> None:
        """Bloco segmentado estilo Apple (rótulo + chips com indicador deslizante)."""
        p.setPen(white(128 if enabled else 72))
        lf = self._font(9.5, QFont.Weight.DemiBold)
        lf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7 * s)
        p.setFont(lf)
        label_h = max(11.0, area.height() - 26 * s)
        p.drawText(QRectF(area.left() + 6 * s, area.top(), area.width() - 12 * s, label_h),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        first_chip = g[chips[0][0]]
        last_chip = g[chips[-1][0]]
        seg_track = QRectF(first_chip.left(), first_chip.top(),
                           last_chip.right() - first_chip.left(), first_chip.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(SURFACE["chip"])
        seg_r = min(RADII["sm"] * s, seg_track.height() / 2)
        p.drawRoundedRect(seg_track, seg_r, seg_r)

        # pílula ativa deslizando entre os chips
        n = len(chips)
        pos = max(0.0, min(float(max(0, n - 1)), float(pill_pos)))
        i0 = int(math.floor(pos))
        i1 = min(n - 1, i0 + 1)
        fr = pos - i0
        r0, r1 = g[chips[i0][0]], g[chips[i1][0]]
        pill = QRectF(r0.left() + (r1.left() - r0.left()) * fr,
                      r0.top() + (r1.top() - r0.top()) * fr,
                      r0.width() + (r1.width() - r0.width()) * fr,
                      r0.height() + (r1.height() - r0.height()) * fr)
        inner = pill.adjusted(2 * s, 2 * s, -2 * s, -2 * s)
        cr_ = min(7.5 * s, inner.height() / 2)
        if enabled:
            p.setBrush(black(42))
            p.drawRoundedRect(inner.translated(0, 1 * s), cr_, cr_)
            p.setBrush(SURFACE["chip_on"])
            p.drawRoundedRect(inner, cr_, cr_)

        font_px = 10.5 if n <= 4 else 9.2
        for key, text in chips:
            chip = g[key]
            act = max(0.0, min(1.0, self._menu_chip_anim.get(
                key, 1.0 if key == active_key else 0.0)))
            chov = self.hover.get(key, 0.0) if enabled else 0.0
            cpr = self._menu_press.get(key, 0.0)
            p.save()
            cc = chip.center()
            p.translate(cc.x(), cc.y())
            p.scale(1 - 0.03 * cpr, 1 - 0.03 * cpr)
            p.translate(-cc.x(), -cc.y())
            if enabled and chov > .02 and act < .9:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(white(int(20 * chov * (1 - act))))
                p.drawRoundedRect(chip.adjusted(2 * s, 2 * s, -2 * s, -2 * s), cr_, cr_)
            alpha = 84 if not enabled else min(255, int(172 + 80 * act + 24 * chov))
            p.setPen(white(alpha))
            p.setFont(self._font(font_px, QFont.Weight.DemiBold if act > .5
                                 else QFont.Weight.Medium))
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
            p.restore()

    def _paint_menu_panel(self, p: QPainter, panel: "MenuPanel") -> None:
        """Desenha o menu no padrão visual Apple (macOS/iOS) com vidro fosco e ícones oficiais."""
        W, H = float(panel.width()), float(panel.height())
        cr = panel.content_rect()
        m = cr.left()
        cw, ch = cr.width(), cr.height()
        s = panel.unit()
        raw = max(0.0, min(1.0, self.menu_anim))
        radius = RADII["xl"] * s
        p.save()
        p.setClipRect(QRectF(0, 0, W, H))
        p.setOpacity(max(0.0, min(1.0, raw * 1.35)))
        # mola ancorada no botão que acionou o menu (cresce/some a partir dele)
        btn = self._menu_button_rect()
        btn_global = self.mapToGlobal(QPoint(round(btn.center().x()),
                                             round(btn.center().y())))
        origin = QPointF(panel.mapFromGlobal(btn_global))
        scale = 0.86 + 0.14 * raw
        p.translate(origin.x(), origin.y())
        p.scale(scale, scale)
        p.translate(-origin.x(), -origin.y())
        body = QRectF(cr)

        # Sombra Apple macOS em camadas suaves
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(9, 0, -1):
            grow = i * m / 9.0
            alpha = int(38 * (1 - i / 10.0) ** 1.8) + 2
            p.setBrush(black(alpha))
            p.drawRoundedRect(body.adjusted(-grow, -grow + 3 * s, grow, grow + 3 * s),
                              radius + grow, radius + grow)

        # Vidro fosco escuro estilo macOS Control Center
        accent = self.accent
        ar, ag, ab = accent.red(), accent.green(), accent.blue()
        body_path = rounded(body, radius)
        p.save()
        p.setClipPath(body_path)
        bg = QLinearGradient(body.topLeft(), body.bottomLeft())
        bg.setColorAt(0.0, SURFACE["hi"])
        bg.setColorAt(0.5, SURFACE["base"])
        bg.setColorAt(1.0, SURFACE["lo"])
        p.fillRect(body, bg)
        # Reflexo sutil da cor da capa no topo
        glow = QRadialGradient(QPointF(body.left() + 30 * s, body.top() - 10 * s), cw * 1.05)
        glow.setColorAt(0.0, QColor(ar, ag, ab, 64))
        glow.setColorAt(0.55, QColor(ar, ag, ab, 14))
        glow.setColorAt(1.0, QColor(ar, ag, ab, 0))
        p.fillRect(body, glow)
        # Brilho especular superior típico do glassmorphism Apple
        sheen = QLinearGradient(0, body.top(), 0, body.top() + 90 * s)
        sheen.setColorAt(0.0, white(26))
        sheen.setColorAt(1.0, white(0))
        p.fillRect(QRectF(body.left(), body.top(), cw, 90 * s), sheen)
        p.restore()

        # Borda especular de 1px
        hline = max(1.0, 1.0 * s)
        edge = QLinearGradient(body.topLeft(), body.bottomLeft())
        edge.setColorAt(0.0, white(88))
        edge.setColorAt(0.4, white(28))
        edge.setColorAt(1.0, white(18))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(edge), hline))
        p.drawRoundedRect(body.adjusted(.5, .5, -.5, -.5), radius, radius)

        p.translate(body.left(), body.top())
        g = self._menu_local_geom(cw, ch)
        accent_hex = accent.name()

        # ----- cabeçalho minimalista -----
        head = g["menu_header"]
        logo = QRectF(head.left() + 2 * s, head.center().y() - 16 * s, 32 * s, 32 * s)
        lg = QLinearGradient(logo.topLeft(), logo.bottomRight())
        lg.setColorAt(0.0, accent.lighter(132))
        lg.setColorAt(1.0, accent.darker(118))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(lg)
        p.drawRoundedRect(logo, 9 * s, 9 * s)
        draw_icon(p, "note", logo.adjusted(7.5 * s, 7.5 * s, -7.5 * s, -7.5 * s), "#ffffff")
        tx = logo.right() + 10 * s
        tw = max(10.0, head.right() - tx - 34 * s)
        p.setPen(white(248))
        p.setFont(self._font(14, QFont.Weight.DemiBold))
        p.drawText(QRectF(tx, head.top() + 5 * s, tw, 19 * s),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "GxGet")
        p.setPen(white(128))
        p.setFont(self._font(9.5, QFont.Weight.Medium))
        p.drawText(QRectF(tx, head.top() + 23 * s, tw, 14 * s),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "Ajustes")
        close = g["menu_close"]
        chv = self.hover.get("menu_close", 0.0)
        cpr = self._menu_press.get("menu_close", 0.0)
        p.save()
        cc = close.center()
        p.translate(cc.x(), cc.y())
        p.scale(1 - 0.03 * cpr, 1 - 0.03 * cpr)
        p.translate(-cc.x(), -cc.y())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white(24 + 42 * chv))
        p.drawEllipse(close)
        draw_icon(p, "close", close.adjusted(8 * s, 8 * s, -8 * s, -8 * s),
                  "#ffffff" if chv > .1 else "#b8bcc8")
        p.restore()

        # Linha divisória fina
        p.setPen(QPen(white(20), hline))
        p.drawLine(QPointF(head.left() + 2 * s, head.bottom() + 1 * s),
                   QPointF(head.right() - 2 * s, head.bottom() + 1 * s))

        # ----- itens estilo macOS System Settings -----
        for idx, (key, label, icon, kind) in enumerate(MENU_ITEMS):
            rect = g[key]
            ia = self._menu_item_anim[idx] if idx < len(self._menu_item_anim) else 1.0
            if ia <= 0.001:
                continue
            enabled = HAS_VIDEO if kind in ("video", "localplayer") else True
            hov = self.hover.get(key, 0.0) if enabled else 0.0
            on = False
            if kind in ("video", "adjust", "localplayer"):
                on = bool((self.video_mode if kind == "video" else
                           self.adjust_free if kind == "adjust" else self.local_player) and enabled)
            # cascata + elevação sutil no hover + press 0.97
            p.save()
            p.setOpacity(max(0.0, min(1.0, ia)))
            p.translate(0, (1 - ease_out_cubic(ia)) * 6 * s - hov * 1.2 * s)
            pr = self._menu_press.get(key, 0.0)
            if pr > 0.001:
                rc = rect.center()
                p.translate(rc.x(), rc.y())
                p.scale(1 - 0.03 * pr, 1 - 0.03 * pr)
                p.translate(-rc.x(), -rc.y())
            row = rect.adjusted(1 * s, 1 * s, -1 * s, -1 * s)
            rr = min(10 * s, row.height() * 0.34)
            p.setPen(Qt.PenStyle.NoPen)
            if hov > .01:
                p.setBrush(white(int(24 * hov)))
                p.drawRoundedRect(row, rr, rr)
            elif on:
                p.setBrush(QColor(ar, ag, ab, 18))
                p.drawRoundedRect(row, rr, rr)

            # Badge original do app (squircle colorido estilo Apple)
            ts = max(16.0, min(25 * s, rect.height() - 4 * s))
            badge = QRectF(rect.left() + 6 * s, rect.center().y() - ts / 2, ts, ts)
            if key in MENU_BADGES:
                p.save()
                if not enabled:
                    p.setOpacity(0.45)
                draw_badge_icon(p, key, badge)
                p.restore()
            else:
                p.setBrush(white(18))
                p.drawRoundedRect(badge, ts * 0.25, ts * 0.25)
                draw_icon(p, icon, badge.adjusted(ts * .22, ts * .22, -ts * .22, -ts * .22), "#ffffff")

            text_left = badge.right() + 10 * s
            right_pad = 24 * s
            if kind in ("video", "adjust", "localplayer"):
                # Switch estilo iOS / macOS
                sw_w = 34 * s
                sw_h = max(14 * s, min(20 * s, rect.height() - 8 * s))
                sw = QRectF(rect.right() - 8 * s - sw_w, rect.center().y() - sw_h / 2, sw_w, sw_h)
                right_pad = sw_w + 16 * s
                p.setPen(Qt.PenStyle.NoPen)
                st = max(0.0, min(1.0, self._menu_switch_anim.get(key, 1.0 if on else 0.0)))
                off_col = SURFACE["off_hover"] if hov > .01 and not on else SURFACE["off"]
                track_color = mix_color(off_col, SURFACE["on"], st)
                p.setBrush(track_color)
                p.drawRoundedRect(sw, sw_h / 2, sw_h / 2)
                # Bolinha branca com sombra suave (desliza com a mola da UI)
                pad = 2.0 * s
                kd = max(8.0, sw_h - 2 * pad)
                kx = sw.left() + pad + (sw.width() - 2 * pad - kd) * ease_out_cubic(st)
                knob = QRectF(kx, sw.top() + pad, kd, kd)
                p.setBrush(black(48))
                p.drawEllipse(knob.translated(0, 1.0 * s))
                p.setBrush(white(255))
                p.drawEllipse(knob)
            else:
                chev = QRectF(rect.right() - 18 * s + 1.5 * s * hov, rect.center().y() - 5 * s, 10 * s, 10 * s)
                draw_icon(p, "chevron", chev,
                          "#ffffff" if hov > .3 else ("#7d808c" if enabled else "#454852"))

            text = QRectF(text_left, rect.top(), max(10.0, rect.right() - text_left - right_pad), rect.height())
            p.setPen(white(244 if enabled else 96))
            p.setFont(self._font(12.5, QFont.Weight.DemiBold if hov > .35 else QFont.Weight.Medium))
            p.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       QFontMetricsF(p.font()).elidedText(label, Qt.TextElideMode.ElideRight, text.width()))

            # Separador fino entre linhas adjacentes (recuado ao lado do ícone)
            if idx < len(MENU_ITEMS) - 1 and MENU_ITEMS[idx + 1][0] != "menu_item_7":
                p.setPen(QPen(white(16), hline))
                p.drawLine(QPointF(text_left, rect.bottom()), QPointF(rect.right() - 8 * s, rect.bottom()))
            p.restore()

        # ----- controles segmentados: formato do widget, velocidade e fluidez -----
        active_by_block = self._menu_active_chips()
        for block_key, label, chips in MENU_SEGMENTS:
            enabled = HAS_VIDEO if block_key == "menu_fps" else True
            pill_x = self._menu_pill.get(block_key, (0.0, 0.0))[0]
            self._paint_menu_segment(p, g[block_key], g, chips, active_by_block[block_key],
                                     enabled, s, label, pill_x)

        # ----- rodapé discreto -----
        foot = g["menu_footer"]
        p.setPen(QPen(white(16), hline))
        p.drawLine(QPointF(foot.left() + 6 * s, foot.top() + 1 * s),
                   QPointF(foot.right() - 6 * s, foot.top() + 1 * s))
        p.setPen(white(92))
        p.setFont(self._font(9, QFont.Weight.Medium))
        p.drawText(QRectF(foot.left() + 6 * s, foot.top() + 4 * s, foot.width() * .5, foot.height() - 6 * s),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"v{APP_VERSION}")
        p.setPen(white(74))
        p.setFont(self._font(8.5, QFont.Weight.Medium))
        p.drawText(QRectF(foot.left() + foot.width() * .4, foot.top() + 4 * s,
                          foot.width() * .6 - 6 * s, foot.height() - 6 * s),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "© 2026 Gx")
        p.restore()

    # ----- mouse e teclado -----
    def _cursor_for(self, name: str):
        shape = {"": Qt.CursorShape.OpenHandCursor, "grip": Qt.CursorShape.SizeFDiagCursor,
                 "video_pan": Qt.CursorShape.ClosedHandCursor}
        self.setCursor(shape.get(name, Qt.CursorShape.PointingHandCursor))

    def _video_pan_metrics(self) -> tuple | None:
        """Medidas do quadro do vídeo no fundo para o pan livre (todos os ângulos)."""
        player = self.video_player
        frame = player.frame if player is not None else None
        if frame is None or frame.isNull() or frame.width() <= 0 or frame.height() <= 0:
            return None
        c = self.card()
        iw, ih = frame.width(), frame.height()
        band = getattr(player, "frame_band", (0.0, 1.0))
        top, bottom = band if band else (0.0, 1.0)
        top, bottom = max(0.0, min(0.45, top)), max(0.55, min(1.0, bottom))
        if bottom - top < 0.3:
            top, bottom = 0.0, 1.0
        y0, vh = ih * top, ih * (bottom - top)
        base = max(c.width() / iw, c.height() / vh)
        # recorte em zoom 1 (sem ampliar) na largura e na altura
        return iw, y0, vh, c.width() / base, c.height() / base, c.width(), c.height()

    def _pan_free(self, target: str, setup: tuple, zoom0: float,
                  cx_px: float, cy_px: float, sw0: float, sh0: float,
                  dx: float, dy: float) -> None:
        """Move o recorte em qualquer direção (dx/dy = arrasto do mouse em px).

        Se o vídeo ainda cobre o cartão só num eixo (ex.: quadrado no zoom 100%),
        o zoom acompanha o movimento o mínimo necessário para o vídeo continuar
        preenchendo o cartão sem deixar bordas vazias — dá para puxar para cima,
        para baixo e na diagonal como na horizontal.
        """
        iw, y0, vh, sw1, sh1, cw, ch = setup
        # o vídeo acompanha o mouse: puxar para a direita mostra o lado esquerdo
        req_x = cx_px - dx * (sw0 / max(1.0, cw))
        req_y = cy_px - dy * (sh0 / max(1.0, ch))
        rx = max(0.0, min(iw, req_x))
        ry = max(y0, min(y0 + vh, req_y))
        need_w = 2.0 * min(rx, iw - rx)
        need_h = 2.0 * min(ry - y0, y0 + vh - ry)
        z = max(ADJUST_ZOOM_MIN, float(zoom0))
        if need_w > 1e-6:
            z = max(z, sw1 / need_w)
        if need_h > 1e-6:
            z = max(z, sh1 / need_h)
        z = max(ADJUST_ZOOM_MIN, min(ADJUST_ZOOM_MAX, z))
        sw, sh = min(iw, sw1 / z), min(vh, sh1 / z)
        cx = max(sw / 2, min(iw - sw / 2, req_x)) / iw
        cy = (max(y0 + sh / 2, min(y0 + vh - sh / 2, req_y)) - y0) / vh
        self._set_video_framing(target, z, cx, cy, save=False)

    def _photo_pan_metrics(self) -> tuple | None:
        """Medidas da foto/GIF atual para o pan livre (mesma forma do vídeo)."""
        if not (0 <= self.index < self.photos.count):
            return None
        image = self.photos.frame(self.index, 0.0)[0]
        if image.isNull() or image.width() <= 0 or image.height() <= 0:
            return None
        c = self.card()
        iw, ih = image.width(), image.height()
        base = max(c.width() / iw, c.height() / ih)
        return iw, 0.0, ih, c.width() / base, c.height() / base, c.width(), c.height()

    def _adjust_pan_metrics(self, target: str) -> tuple | None:
        if target.startswith("photo:"):
            return self._photo_pan_metrics()
        return self._video_pan_metrics()

    def _begin_video_pan(self, globe):
        """Começa o arrasto do fundo (vídeo, foto ou GIF) no ajuste livre."""
        target = self._adjust_target()
        zoom, cx, cy = self._video_framing(target)
        pan = None
        setup = self._adjust_pan_metrics(target)
        if setup is not None:
            iw, y0, vh, sw1, sh1, cw, ch = setup
            sw0, sh0 = min(iw, sw1 / zoom), min(vh, sh1 / zoom)
            # centro real do recorte atual (mesma regra de video_crop_rect)
            cx_px = max(sw0 / 2, min(iw - sw0 / 2, cx * iw))
            cy_px = y0 + max(sh0 / 2, min(vh - sh0 / 2, cy * vh))
            pan = (setup, zoom, cx_px, cy_px, sw0, sh0)
        self.drag = ("video_pan", globe, (target, pan))

    def mouseMoveEvent(self, e):
        pos, globe = e.position(), e.globalPosition().toPoint()
        if self.drag:
            mode, start, value = self.drag
            if mode == "move":
                self.move(value + (globe - start))
            elif mode == "grip":
                delta = globe - start
                self._apply_width(value + max(delta.x(), round(delta.y() / ASPECT)), save=False, toast=True)
            elif mode == "volume":
                self._slide_volume(pos.x())
            elif mode == "video_pan":
                target, pan = value
                if pan is not None:
                    setup, zoom0, cx_px, cy_px, sw0, sh0 = pan
                    dx, dy = globe.x() - start.x(), globe.y() - start.y()
                    self._pan_free(target, setup, zoom0, cx_px, cy_px, sw0, sh0, dx, dy)
            else:
                self._seek_to(pos.x(), send=False)
            return
        self.hot = self.hit(pos)
        if self.hot == "repeat":
            tip = {0: "Repetir: desligado", 1: "Repetir: esta música", 2: "Repetir: tudo"}.get(
                self.state.repeat_mode, "Repetir música")
        else:
            tip = self.TIPS.get(self.hot, "")
        self.setToolTip(tip)
        self._cursor_for(self.hot)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.card().contains(e.position()):
            return
        name, globe = self.hit(e.position()), e.globalPosition().toPoint()
        if self.menu_open:
            # o painel do menu é uma janela à parte e captura o mouse enquanto aberto
            return
        if name == "menu_btn":
            self.pressed = name
            return
        if name == "grip":
            self.drag = ("grip", globe, self.card_w)
        elif name == "slider" and self.state.volume >= 0:
            self.drag = ("volume", globe, 0)
            self._boost_hint = False
            self._slide_volume(e.position().x())
        elif name == "bar":
            self.drag = ("seek", globe, 0)
            self._seek_to(e.position().x(), send=False)
        elif name:
            self.pressed = name
        elif self.adjust_free and self._adjust_target():
            # ajuste livre: arrastar o fundo puxa a foto/GIF/vídeo em vez de mover a janela
            self._begin_video_pan(globe)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        else:
            self.drag = ("move", globe, self.pos())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        drag, self.drag = self.drag, None
        pressed, self.pressed = self.pressed, ""
        if drag:
            if drag[0] == "seek":
                self._seek_to(e.position().x(), send=True)
            elif drag[0] != "volume":
                self.save()
        elif pressed and self.hit(e.position()) == pressed:
            self.click(pressed)
        self._cursor_for(self.hit(e.position()))

    def mouseDoubleClickEvent(self, e):
        if (e.button() == Qt.MouseButton.LeftButton and self.adjust_free and not self.menu_open
                and self._adjust_target() and self.card().contains(e.position())
                and self.hit(e.position()) in ("", "video_pan")):
            # duplo clique no vídeo: volta ao enquadramento padrão (preencher)
            self.reset_video_framing()
            return
        super().mouseDoubleClickEvent(e)

    def _seek_to(self, x: float, send: bool) -> None:
        bar = self.rects()["bar"]
        seconds = max(0.0, min(1.0, (x - bar.left()) / bar.width())) * self.state.duration
        self.state = TrackState(**{**self.state.__dict__, "position": seconds})
        self.state_at = time.monotonic()
        if send:
            if self.music_player.active:
                self.music_player.seek(seconds)
            else:
                self.backend.seek(seconds)
            # o videoclipe acompanha o mesmo ponto da música
            if (self._video_active() and self.video_clip is not None
                    and self.video_player is not None and self.video_player.loaded_ok):
                self._last_video_seek = time.monotonic()
                self._last_video_sync = self._last_video_seek
                self.video_player.seek(max(0.0, seconds + self.video_offset))
        self.update()

    def _player(self):
        return self.music_player if self.music_player.active else self.backend

    def toggle_repeat(self) -> None:
        if not self.music_player.active and not self.state.available:
            self.show_toast("Toque uma música no Spotify")
            return
        next_mode = {0: 1, 1: 2, 2: 0}.get(self.state.repeat_mode, 1)
        self._player().set_repeat(next_mode)
        self.state = TrackState(**{**self.state.__dict__, "repeat_mode": next_mode, "position": self.position()})
        self.state_at = time.monotonic()
        self.show_toast({1: "Repetindo esta música", 2: "Repetindo tudo", 0: "Repetição desativada"}[next_mode])
        self.update()

    def click(self, name: str) -> None:
        actions = {"prev": lambda: self._player().previous(),
                   "next": lambda: self._player().next(),
                   "play": lambda: self._player().play_pause(),
                   "repeat": self.toggle_repeat,
                   "close": QApplication.quit, "minimize": self.minimize,
                   "search": self.open_search, "volume": self.show_volume, "mute": self.mute,
                   "slider": self.show_volume, "add": self.add_photos, "add_top": self.add_photos,
                   "next_photo": self.change_photo,
                   "adjust_done": lambda: self.set_adjust_free(False),
                   "menu_btn": self.toggle_menu, "menu_close": self.close_menu}
        if name in actions:
            actions[name]()
            return
        # ----- itens da gaveta lateral -----
        if name.startswith("menu_fmt_"):
            self.close_menu()
            self.set_format(name[len("menu_fmt_"):])
            return
        if name.startswith("menu_speed_"):
            self.close_menu()
            try:
                value = float(name[len("menu_speed_"):])
            except ValueError:
                return
            self.set_play_speed(value)
            return
        if name.startswith("menu_fps_"):
            self.close_menu()
            try:
                value = int(name.rsplit("_", 1)[1])
            except ValueError:
                return
            if HAS_VIDEO:
                self.set_video_fps(value)
            return
        items = {"menu_item_0": self.open_search,
                 "menu_player": lambda: self.set_local_player(not self.local_player),
                 "menu_item_1": self.add_photos,
                 "menu_item_2": self.open_pin_search,
                 "menu_item_3": self.open_tiktok_search,
                 "menu_item_4": lambda: self.set_video_enabled(not self.video_mode),
                 "menu_item_5": lambda: self.set_adjust_free(not self.adjust_free),
                 "menu_item_7": self.manage_storage,
                 "menu_item_8": self.about}
        if name in items:
            self.close_menu()
            if name == "menu_item_4" and not HAS_VIDEO:
                return
            items[name]()

    def show_volume(self) -> None:
        """Clique no botão de volume: abre a barra e ela fica até o mouse sair."""
        self.open_volume(persist=True)

    def mute(self) -> None:
        if self.state.volume < 0:
            self.show_toast("Toque uma música no Spotify")
        else:
            self._player().toggle_mute()
            self.open_volume(persist=True)

    def leaveEvent(self, _):
        self.hot = ""

    def wheelEvent(self, e):
        if self.menu_open:
            return
        delta = e.angleDelta().y()
        if not delta:
            return
        sign = 1 if delta > 0 else -1
        if self.adjust_free and self._adjust_target():
            # ajuste livre: a roda do mouse aproxima/afasta a foto/GIF/vídeo
            target = self._adjust_target()
            zoom, cx, cy = self._video_framing(target)
            zoom = max(ADJUST_ZOOM_MIN, min(ADJUST_ZOOM_MAX, zoom * (1.1 if sign > 0 else 1 / 1.1)))
            self._set_video_framing(target, zoom, cx, cy, save=True)
            return
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._apply_width(self.card_w + sign * STEP, toast=True)
        else:
            self.open_volume()
            self.step_volume(sign)

    def keyPressEvent(self, e):
        key = e.key()
        ctrl = bool(e.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if key == Qt.Key.Key_Escape and self.menu_open:
            self.close_menu()  # Esc fecha a gaveta (não sai do ajuste livre nem fecha o app)
            return
        if key == Qt.Key.Key_Escape and self.adjust_free:
            self.set_adjust_free(False)  # Esc sai do ajuste livre (não fecha o app)
            return
        if (self.adjust_free and not self.menu_open and self._adjust_target() and
                key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)):
            target = self._adjust_target()
            zoom, cx, cy = self._video_framing(target)
            setup = self._adjust_pan_metrics(target)
            if setup is not None:
                iw, y0, vh, sw1, sh1, cw, ch = setup
                sw0, sh0 = min(iw, sw1 / zoom), min(vh, sh1 / zoom)
                cx_px = max(sw0 / 2, min(iw - sw0 / 2, cx * iw))
                cy_px = y0 + max(sh0 / 2, min(vh - sh0 / 2, cy * vh))
                dx = dy = 0.0
                # setas movem a "câmera" 2% do recorte na direção escolhida
                if key == Qt.Key.Key_Right:
                    dx = -0.02 * cw
                elif key == Qt.Key.Key_Left:
                    dx = 0.02 * cw
                elif key == Qt.Key.Key_Down:
                    dy = -0.02 * ch
                else:
                    dy = 0.02 * ch
                self._pan_free(target, setup, zoom, cx_px, cy_px, sw0, sh0, dx, dy)
            else:
                step = 0.01
                if key == Qt.Key.Key_Right:
                    cx += step
                elif key == Qt.Key.Key_Left:
                    cx -= step
                elif key == Qt.Key.Key_Down:
                    cy += step
                else:
                    cy -= step
                self._set_video_framing(target, zoom, cx, cy, save=True)
            self.save()
            return
        if key == Qt.Key.Key_Escape:
            QApplication.quit()
        elif ctrl and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._apply_width(self.card_w + STEP, toast=True)
        elif ctrl and key == Qt.Key.Key_Minus:
            self._apply_width(self.card_w - STEP, toast=True)
        elif ctrl and key == Qt.Key.Key_0:
            self._apply_width(300, toast=True)
        elif ctrl and key == Qt.Key.Key_M:
            self.minimize()
        elif ctrl and key == Qt.Key.Key_F:
            self.open_search()
        elif ctrl and key == Qt.Key.Key_P:
            self.open_pin_search()
        elif ctrl and key == Qt.Key.Key_T:
            self.open_tiktok_search()
        elif ctrl and key == Qt.Key.Key_O:
            self.add_photos()
        elif key == Qt.Key.Key_Space:
            self._player().play_pause()

    # ----- menu -----
    def build_menu(self) -> QMenu:
        menu = QMenu(self)

        def check(parent, text, value, slot):
            action = QAction(text, parent, checkable=True, checked=value)
            action.triggered.connect(slot)
            parent.addAction(action)
            return action

        menu.addAction("Procurar música…", self.open_search)
        local_player_action = check(menu, "Player local (tocar no app, separado do Spotify)",
                                    self.local_player, self.set_local_player)
        local_player_action.setEnabled(HAS_VIDEO)
        check(menu, "Sempre no topo", self.topmost, self.set_topmost)
        size = menu.addMenu("Tamanho")
        for name, width in PRESETS:
            check(size, f"{name} ({width} px)", self.card_w == width,
                  lambda _=False, w=width: self._apply_width(w, toast=True))
        size.addSeparator()
        size.addAction("Aumentar", lambda: self._apply_width(self.card_w + STEP, toast=True))
        size.addAction("Diminuir", lambda: self._apply_width(self.card_w - STEP, toast=True))
        fmt = menu.addMenu("Formato do widget")
        fmt_group = QActionGroup(fmt)
        for name, key, _factor in FORMATS:
            fmt_group.addAction(check(fmt, name, self.format == key,
                                      lambda _=False, k=key: self.set_format(k)))
        speed_menu = menu.addMenu("Velocidade (GIFs e vídeos)")
        speed_group = QActionGroup(speed_menu)
        for value in PLAY_SPEEDS:
            speed_group.addAction(check(speed_menu, speed_label(value),
                                        abs(self.play_speed - value) < 1e-6,
                                        lambda _=False, v=value: self.set_play_speed(v)))
        photos = menu.addMenu("Fotos")
        photos.addAction("Adicionar fotos…   Ctrl+O", self.add_photos)
        action = photos.addAction("Remover esta foto", self.remove_current_photo)
        action.setEnabled(self.photos.count > 0)
        action = photos.addAction("Remover todas da fila", self.remove_all_from_queue)
        action.setEnabled(self.photos.count > 0)
        photos.addAction("Abrir pasta de fotos", self.open_photos_folder)
        photos.addAction("Recarregar fotos da pasta", lambda: self.reload_photos())
        photos.addSeparator()
        action = photos.addAction("Próxima foto agora", self.change_photo)
        action.setEnabled(self.photos.count > 1)
        action = photos.addAction("Retomar troca automática" if self.paused_show
                                  else "Pausar troca automática", self.toggle_show)
        action.setEnabled(self.photos.count > 1)
        check(photos, "Movimento nas fotos", self.motion, self.set_motion)
        check(photos, "Ajuste livre (arrastar e zoom)", self.adjust_free, self.set_adjust_free)
        photos.addAction("Centralizar foto/GIF (enquadramento padrão)", self.reset_video_framing)
        pin = menu.addMenu("Pinterest")
        pin.addAction("Pesquisar fotos e GIFs no Pinterest…   Ctrl+P", self.open_pin_search)
        pin_vid = check(pin, "Incluir vídeos do Pinterest", self.pin_videos, self.set_pin_videos)
        pin_vid.setEnabled(HAS_VIDEO)
        if self.pin_mode:
            pin.addAction("Parar Pinterest (voltar às minhas fotos)", lambda: self.stop_pinterest())
        elif self.pin_query:
            q = self.pin_query
            short = q if len(q) <= 24 else q[:23] + "…"
            pin.addAction(f'Mostrar fotos de "{short}"', lambda: self.start_pin_search(q))
        tt = menu.addMenu("TikTok")
        tt_add = tt.addAction("Adicionar vídeo (link ou pesquisa)…   Ctrl+T", self.open_tiktok_search)
        tt_add.setEnabled(HAS_VIDEO)
        if self.tiktok_mode:
            tt.addAction("Parar TikTok (voltar às minhas fotos)", self.stop_tiktok)
        elif self._has_tiktok_files():
            tt.addAction("Mostrar vídeos do TikTok", self.start_tiktok_mode)
        if self._has_tiktok_files():
            tt.addAction("Remover todas da fila do TikTok", self.remove_tiktok_queue)
        video = menu.addMenu("Videoclipe")
        action = check(video, "Tocar videoclipe no lugar das fotos", self.video_mode,
                       self.set_video_enabled)
        action.setEnabled(HAS_VIDEO)
        adj = check(video, "Ajuste livre (arrastar e zoom)", self.adjust_free,
                    self.set_adjust_free)
        video.addAction("Centralizar vídeo (enquadramento padrão)", self.reset_video_framing)
        fps = video.addMenu("Fluidez do vídeo (FPS)")
        fps.menuAction().setEnabled(HAS_VIDEO)
        fps_group = QActionGroup(fps)
        for value in VIDEO_FPS:
            act = check(fps, f"{value} fps", self.video_fps == value,
                        lambda _=False, v=value: self.set_video_fps(v))
            fps_group.addAction(act)
        video.addSeparator()
        sync = video.addMenu("Sincronia do vídeo")
        sync.menuAction().setEnabled(HAS_VIDEO)
        sync.addAction("Adiantar vídeo 1 s", lambda: self.nudge_video(1.0))
        sync.addAction("Atrasar vídeo 1 s", lambda: self.nudge_video(-1.0))
        sync.addAction("Sincronizar agora", self.sync_video_now)
        sync.addSeparator()
        offset_text = "Zerar ajuste" if abs(self.video_offset) > 0.05 else "Ajuste zerado"
        sync.addAction(offset_text, lambda: self.set_video_offset(0.0))
        framing = photos.addMenu("Enquadramento desta foto")
        framing.menuAction().setEnabled(self.photos.count > 0 and not self.pin_mode)
        for value in FRAMINGS:
            check(framing, "Preencher (100%)" if value == 100 else f"Afastar ({value}%)",
                  self.framing(self.index) == value, lambda _=False, v=value: self.set_framing(v))
        check(menu, "Bordas reagem à música", self.glow, self.set_glow)
        opacity = menu.addMenu("Opacidade")
        group = QActionGroup(opacity)
        for percent in (100, 90, 80, 70, 60, 50):
            group.addAction(check(opacity, f"{percent}%", round(self.opacity * 100) == percent,
                                  lambda _=False, v=percent: self.set_opacity(v / 100)))
        if sys.platform == "win32":
            check(menu, "Iniciar com o Windows", startup_link().exists(), set_autostart)
        menu.addSeparator()
        menu.addAction("Armazenamento e limpeza…", self.manage_storage)
        menu.addAction("Minimizar", self.minimize)
        menu.addAction(f"Sobre o {APP_NAME}", self.about)
        menu.addAction("Sair", QApplication.quit)
        menu.setStyleSheet(MENU_STYLE)
        return menu

    def contextMenuEvent(self, e):
        self.build_menu().exec(e.globalPos())

    def set_topmost(self, value: bool) -> None:
        self.topmost = bool(value)
        pos = self.pos()
        self._set_flags()
        self.move(pos)
        self.show()
        self.save()

    def set_motion(self, value: bool) -> None:
        self.motion = bool(value)
        self.save()

    def set_glow(self, value: bool) -> None:
        self.glow = bool(value)
        self.save()
        self.update()

    def about(self) -> None:
        QMessageBox.about(
            self, f"Sobre o {APP_NAME}",
            f"<h3>{APP_NAME} {APP_VERSION}</h3>"
            "<p>Fotos e GIFs em slideshow, Pinterest (fotos, GIFs e vídeos), vídeos do TikTok, "
            "música do Spotify, YouTube e SoundCloud, videoclipe com ajuste livre e fluidez "
            "configurável.</p>"
            f"<p>{COPYRIGHT}</p>")

    def set_opacity(self, value: float) -> None:
        self.opacity = value
        self.setWindowOpacity(value)
        self.save()


MENU_STYLE = """
QMenu { background:#18181c; color:#f2f2f5; border:1px solid #30303a; padding:8px; }
QMenu::item { padding:8px 24px 8px 16px; border-radius:10px; }
QMenu::item:selected { background:#2a2a36; }
QMenu::item:disabled { color:#6d6d78; }
QMenu::separator { height:1px; background:#30303a; margin:8px 8px; }
QMenu::indicator { width:14px; height:14px; }
"""


def already_running() -> bool:
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE)
    if not socket.waitForConnected(300):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(300)
    return True


def main() -> int:
    if sys.stderr is None:  # pythonw não tem console: erros vão para um arquivo
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        sys.stderr = open(CONFIG_PATH.with_name("erro.log"), "w", encoding="utf-8", buffering=1)
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GxGet")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    if already_running():
        return 0
    QLocalServer.removeServer(INSTANCE)
    server = QLocalServer()
    server.listen(INSTANCE)

    backend = SpotifyBackend()
    widget = Widget(backend)

    def on_connection():
        connection = server.nextPendingConnection()
        if connection:
            connection.disconnected.connect(connection.deleteLater)
        widget.appear()

    server.newConnection.connect(on_connection)

    tray = QSystemTrayIcon(QIcon(str(ICON_PATH)), app)
    tray.setToolTip(f"{APP_NAME} — clique para abrir")
    tray_menu = QMenu()
    tray_menu.setStyleSheet(MENU_STYLE)
    tray_menu.addAction("Adicionar fotos…", widget.add_photos)
    tray_menu.addAction("Remover todas da fila", widget.remove_all_from_queue)
    local_tray = QAction("Player local (separado do Spotify)", tray_menu, checkable=True,
                         checked=widget.local_player)
    local_tray.setEnabled(HAS_VIDEO)
    local_tray.triggered.connect(widget.set_local_player)
    widget.local_player_changed.connect(local_tray.setChecked)
    tray_menu.addAction(local_tray)
    tray_menu.addAction("Pesquisar fotos e GIFs no Pinterest…", widget.open_pin_search)
    pin_vid_tray = QAction("Incluir vídeos do Pinterest", tray_menu, checkable=True, checked=widget.pin_videos)
    pin_vid_tray.setEnabled(HAS_VIDEO)
    pin_vid_tray.triggered.connect(widget.set_pin_videos)
    tray_menu.addAction(pin_vid_tray)
    tt_tray = tray_menu.addAction("Adicionar vídeo do TikTok…", widget.open_tiktok_search)
    tt_tray.setEnabled(HAS_VIDEO)
    tray_menu.addAction("Parar Pinterest (voltar às minhas fotos)", lambda: widget.stop_pinterest())
    video_action = QAction("Videoclipe", tray_menu, checkable=True, checked=widget.video_mode)
    video_action.setEnabled(HAS_VIDEO)
    video_action.triggered.connect(widget.set_video_enabled)
    widget.video_mode_changed.connect(video_action.setChecked)
    tray_menu.addAction(video_action)
    adjust_action = QAction("Ajuste livre (fotos, GIFs e vídeos)", tray_menu, checkable=True,
                            checked=False)
    adjust_action.triggered.connect(widget.set_adjust_free)
    widget.adjust_free_changed.connect(adjust_action.setChecked)
    tray_menu.addAction(adjust_action)
    tray_menu.addSeparator()
    tray_menu.addAction("Mostrar", widget.appear)
    tray_menu.addAction("Ocultar", widget.vanish)
    tray_menu.addSeparator()
    tray_menu.addAction("Armazenamento e limpeza…", widget.manage_storage)
    tray_menu.addAction(f"Sobre o {APP_NAME}", widget.about)
    tray_menu.addAction("Sair", app.quit)
    tray.setContextMenu(tray_menu)
    tray.activated.connect(lambda reason: widget.appear()
                           if reason != QSystemTrayIcon.ActivationReason.Context else None)
    tray.show()

    app.aboutToQuit.connect(widget.save)
    app.aboutToQuit.connect(widget.shutdown_video)
    app.aboutToQuit.connect(widget.shutdown_pinterest)
    app.aboutToQuit.connect(lambda: widget.boost.set(0))
    app.commitDataRequest.connect(lambda _: widget.boost.set(0))
    app.aboutToQuit.connect(backend.stop)
    app.aboutToQuit.connect(tray.hide)
    backend.start()
    widget.appear()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
