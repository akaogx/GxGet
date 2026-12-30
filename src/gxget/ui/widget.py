"""Widget principal do GxGet - PySide6."""
from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QObject,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QIcon,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)

from gxget.config import AppSettings, get_settings
from gxget.services import (
    get_spotify_backend,
)

# ---------- Constantes ----------

APP_NAME = "GxGet"
APP_VERSION = "1.3.3"
COPYRIGHT = "© 2026 Gx. Todos os direitos reservados."
INSTANCE = "GxGet-single-instance"

SHADOW = 18
ASPECT = 1359 / 1179
MIN_W, MAX_W, STEP = 220, 1100, 30
PRESETS = [("Pequeno", 240), ("Médio", 300), ("Grande", 380),
           ("Extra grande", 500), ("Gigante", 680)]
TRANSITIONS = ("fade", "zoom_in", "zoom_out")
GREEN = QColor(30, 215, 96)
GX_RED = QColor(226, 58, 72)
FRAMINGS = (100, 92, 85, 78, 70)
ADJUST_ZOOM_MIN, ADJUST_ZOOM_MAX = 1.0, 4.0
VIDEO_FPS = (30, 60, 120, 240)

# ---------- Utilitários ----------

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


# ---------- Worker assíncrono ----------

class AsyncWorker(QObject):
    """Executa corrotinas asyncio em thread separada."""
    finished = Signal(object)
    error = Signal(str)

    def __init__(self, coro: Awaitable[Any]) -> None:
        super().__init__()
        self._coro = coro

    def run(self) -> None:
        try:
            result = asyncio.run(self._coro)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


# ---------- Widget Principal ----------

class GxGetWidget(QWidget):
    """Widget flutuante principal do GxGet."""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self._settings = settings
        self.setWindowTitle(APP_NAME)
        icon_path = Path(__file__).parent.parent.parent / "assets" / "icone-app.ico"
        self.setWindowIcon(QIcon(str(icon_path)))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        # Estado
        self._card_w = settings.window_width
        self._opacity = settings.window_opacity
        self._topmost = settings.window_topmost
        self._motion = settings.motion_enabled
        self._local_player = settings.local_player
        self._video_mode = False
        _adjust_free = False

        # Player de áudio
        self._media_player = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._media_player.setAudioOutput(self._audio_output)
        self._audio_output.setVolume(settings.window_opacity)

        # Timers
        self._frame_timer = QTimer(self, interval=16, timeout=self._tick)
        self._frame_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._frame_timer.start()

        # Single instance
        self._setup_single_instance()

        # Inicialização assíncrona
        self._init_async()

        self._apply_width(self._card_w, save=False)
        self.show()

    def _setup_single_instance(self) -> None:
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        if not self._server.listen(INSTANCE):
            # Já existe instância - ativa e sai
            socket = QLocalSocket(self)
            socket.connectToServer(INSTANCE)
            socket.waitForConnected(500)
            QApplication.quit()

    def _on_new_connection(self) -> None:
        socket = self._server.nextPendingConnection()
        if socket:
            socket.readyRead.connect(lambda: self._handle_ipc(socket.readAll().data().decode()))
            socket.disconnectFromServer()

    def _handle_ipc(self, msg: str) -> None:
        if msg == "show":
            self.showNormal()
            self.activateWindow()

    def _init_async(self) -> None:
        """Inicializa serviços assíncronos."""
        def run_async() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self._async_init())
            finally:
                loop.close()

        threading.Thread(target=run_async, daemon=True).start()

    async def _async_init(self) -> None:
        """Inicializa backends assíncronos."""
        try:
            self._spotify = await get_spotify_backend()
        except Exception:
            self._spotify = None

    # ---------- Loop principal ----------

    def _tick(self) -> None:
        """Loop de 60 FPS para animações."""
        self.update()

    # ---------- Eventos ----------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Desenha widget (simplificado)
        self._draw_card(painter)

    def _draw_card(self, painter: QPainter) -> None:
        """Desenha o cartão principal."""
        rect = QRectF(SHADOW, SHADOW, self._card_w, self._card_w * ASPECT)
        path = rounded(rect, 24)

        # Sombra
        shadow_path = QPainterPath()
        shadow_rect = rect.adjusted(-SHADOW, -SHADOW, SHADOW, SHADOW)
        shadow_path.addRoundedRect(shadow_rect, 24 + SHADOW, 24 + SHADOW)
        painter.fillPath(shadow_path, QColor(0, 0, 0, 40))

        # Fundo do cartão
        painter.fillPath(path, QColor(16, 16, 22, int(255 * self._opacity)))

        # Borda superior colorida
        gradient = QLinearGradient(rect.topLeft(), rect.topRight())
        gradient.setColorAt(0, GX_RED)
        gradient.setColorAt(1, GREEN)
        painter.setPen(QPen(gradient, 2))
        painter.drawPath(path)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() == Qt.MouseButton.LeftButton and hasattr(self, '_drag_pos'):
            self.move(event.globalPosition().toPoint() - self._drag_pos)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            # Volume
            vol = self._audio_output.volume()
            vol = max(0.0, min(2.0, vol + (0.05 if delta > 0 else -0.05)))
            self._audio_output.setVolume(vol)
            self.update()

    def closeEvent(self, event: QCloseEvent) -> None:
        # Minimiza para tray em vez de fechar
        event.ignore()
        self.hide()

    # ---------- Métodos públicos ----------

    def _apply_width(self, width: int, save: bool = True) -> None:
        self._card_w = max(MIN_W, min(MAX_W, width))
        if save:
            self._settings.window_width = self._card_w
        self.resize(int(self._card_w + 2 * SHADOW), int(self._card_w * ASPECT + 2 * SHADOW))
        self.update()

    def show(self) -> None:
        super().show()
        self.activateWindow()

    def hide(self) -> None:
        super().hide()


# ---------- Entry Point ----------

def main() -> int:
    """Entry point principal."""
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    # Configurações
    settings = get_settings()

    # Single instance check
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE)
    if socket.waitForConnected(500):
        socket.write(b"show")
        socket.waitForBytesWritten(500)
        return 0

    # Widget
    widget = GxGetWidget(settings)

    # Tray icon
    tray = QSystemTrayIcon(widget)
    tray.setIcon(widget.windowIcon())
    tray.setToolTip(f"{APP_NAME} {APP_VERSION}")

    menu = QMenu()
    show_action = menu.addAction("Mostrar")
    show_action.triggered.connect(widget.show)
    quit_action = menu.addAction("Sair")
    quit_action.triggered.connect(app.quit)
    tray.setContextMenu(menu)
    tray.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
