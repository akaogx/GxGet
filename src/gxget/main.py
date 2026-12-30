"""Entry point do GxGet."""
from __future__ import annotations

import sys
from pathlib import Path

# Garante que src/ está no path
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from gxget.config import get_settings
from gxget.ui import GxGetWidget


def main() -> int:
    """Ponto de entrada principal."""
    # Carrega configurações
    settings = get_settings()

    # Single instance via QLocalServer
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("GxGet")
    app.setApplicationVersion("1.3.3")

    # Single instance
    socket = QLocalSocket()
    socket.connectToServer("GxGet-single-instance")
    if socket.waitForConnected(500):
        socket.write(b"show")
        socket.waitForBytesWritten(500)
        return 0

    # Cria server
    server = QLocalServer()
    if not server.listen("GxGet-single-instance"):
        return 1

    def on_new_connection() -> None:
        sock = server.nextPendingConnection()
        if sock:
            sock.readyRead.connect(lambda: sock.readAll())
            sock.disconnectFromServer()

    server.newConnection.connect(on_new_connection)

    # Widget principal
    widget = GxGetWidget(settings)

    # System tray
    from PySide6.QtGui import QAction, QIcon
    from PySide6.QtWidgets import QMenu, QSystemTrayIcon

    tray = QSystemTrayIcon(widget)
    tray.setIcon(QIcon(str(Path(__file__).parent.parent / "assets" / "icone-app.ico")))
    tray.setToolTip("GxGet 1.3.3")

    menu = QMenu()
    show_act = QAction("Mostrar", menu)
    show_act.triggered.connect(widget.show)
    quit_act = QAction("Sair", menu)
    quit_act.triggered.connect(app.quit)
    menu.addAction(show_act)
    menu.addAction(quit_act)
    tray.setContextMenu(menu)
    tray.show()

    widget.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
