"""
CineWeave Studio — Standalone Native Windows Desktop Application (.EXE)
Runs the FastAPI/Uvicorn backend in an embedded background thread and opens
a native Qt6 Desktop Window (PyQt6 + QWebEngineView) with custom icon and
native file download support — completely independent of any web browser.
"""

from __future__ import annotations

import os
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ["PYTHONUTF8"] = "1"
trash_temp = Path("F:/Trash/Temp")
if trash_temp.exists() or Path("F:/Trash").exists():
    trash_temp.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = str(trash_temp)
    os.environ["TMP"] = str(trash_temp)

HOST = "127.0.0.1"
PORT = 8120
APP_URL = f"http://{HOST}:{PORT}"
ICON_PATH = BASE_DIR / "cineweave.ico"


def _is_server_alive() -> bool:
    # TCP connect only (same as control_panel.is_server_alive): no HTTP request, no access-log spam.
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0):
            return True
    except OSError:
        return False


def _start_backend_server() -> None:
    if _is_server_alive():
        return

    import uvicorn
    from backend.main import app

    config = uvicorn.Config(
        app=app,
        host=HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config=config)
    server.run()


def launch_qt_desktop(on_ready=None) -> int:
    from PyQt6.QtCore import QObject, QUrl, QTimer, pyqtSignal
    from PyQt6.QtGui import QColor, QIcon
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket
    from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEngineProfile, QWebEnginePage, QWebEngineSettings
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("CineWeave Studio")
    if ICON_PATH.exists():
        qt_app.setWindowIcon(QIcon(str(ICON_PATH)))

    # A second invocation forwards intent, then exits before constructing a window.
    instance_name = 'CineWeave-' + __import__('hashlib').sha256((str(BASE_DIR) + APP_URL).encode()).hexdigest()[:16]
    selected = sys.argv[1] if len(sys.argv) > 1 else 'download'
    if selected not in ('download', 'translate', 'editor', 'publish'): selected = 'download'
    peer = QLocalSocket()
    peer.connectToServer(instance_name)
    if peer.waitForConnected(500):
        peer.write(selected.encode())
        peer.waitForBytesWritten(1000)
        peer.disconnectFromServer()
        return 0
    instance = QLocalServer()
    if not instance.listen(instance_name):
        # Do not risk a second UI when another launch won the race.
        return 1

    win = QMainWindow()
    win.setWindowTitle("CineWeave Studio — Dịch & Lồng Tiếng Phim Chuyên Nghiệp (Standalone Desktop)")
    win.resize(1480, 910)
    win.setMinimumSize(1040, 660)
    win.setStyleSheet("background-color: #070a12;")

    windows = [win]

    class LocalPage(QWebEnginePage):
        def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
            if url.scheme() in ('http', 'https') and url.host() not in ('127.0.0.1', 'localhost'):
                if is_main_frame:
                    self.runJavaScript('window.cineShell?.external(' + json.dumps(url.toString()) + ')')
                return False
            return super().acceptNavigationRequest(url, navigation_type, is_main_frame)

    class WorkspaceView(QWebEngineView):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setPage(LocalPage(self))
            self.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)

        def createWindow(self, window_type):
            return None

    view = WorkspaceView(win)
    view.titleChanged.connect(win.setWindowTitle)
    view.page().setBackgroundColor(QColor("#070a12"))

    # Handle .SRT / .MP4 file downloads natively inside the desktop app
    def on_download_requested(download: QWebEngineDownloadRequest) -> None:
        suggested = download.downloadFileName() or "cineweave_export.srt"
        default_dir = str(Path.home() / "Desktop" / suggested)
        save_path, _ = QFileDialog.getSaveFileName(
            win,
            "Chọn nơi lưu file — CineWeave Studio",
            default_dir,
            "Tất cả file (*.*)",
        )
        if save_path:
            p = Path(save_path)
            download.setDownloadDirectory(str(p.parent))
            download.setDownloadFileName(p.name)
            download.accept()
        else:
            download.cancel()

    QWebEngineProfile.defaultProfile().downloadRequested.connect(on_download_requested)

    # Native centered QFileDialog bridge for /api/dialog/save-video (avoids background PowerShell focus issues)
    class _SaveDialogBridge(QObject):
        requested = pyqtSignal(str, str, object, object)

        def __init__(self) -> None:
            super().__init__()
            self.requested.connect(self._on_request)

        def _on_request(self, init_dir: str, filename: str, box: list, ev: threading.Event) -> None:
            try:
                chosen, _ = QFileDialog.getSaveFileName(
                    win,
                    "Chọn nơi lưu Video — CineWeave Studio",
                    str(Path(init_dir) / filename),
                    "Video MP4 (*.mp4);;Tất cả file (*.*)",
                )
                box.append(chosen or None)
            finally:
                ev.set()

        def ask(self, init_dir: str, filename: str) -> str | None:
            box: list = []
            ev = threading.Event()
            self.requested.emit(init_dir, filename, box, ev)
            ev.wait(timeout=120)
            return box[0] if box else None

    dialog_bridge = _SaveDialogBridge()
    try:
        import backend.main as backend_main
        backend_main.NATIVE_SAVE_DIALOG_HANDLER = dialog_bridge.ask
    except Exception:
        pass

    view.setUrl(QUrl(APP_URL + '/tabs.html?view=' + selected))
    sockets = []
    def receive_intent():
        connection = instance.nextPendingConnection()
        sockets.append(connection)
        def read_intent():
            mode = bytes(connection.readAll()).decode('utf-8', errors='replace')
            if mode in ('download', 'translate', 'editor', 'publish'):
                view.page().runJavaScript('window.cineShell?.openView(window.workspaces.activeTabId,' + json.dumps(mode) + ')')
                win.showNormal(); win.raise_(); win.activateWindow()
            connection.disconnectFromServer()
        connection.readyRead.connect(read_intent)
        connection.disconnected.connect(lambda: sockets.remove(connection) if connection in sockets else None)
        if connection.bytesAvailable(): read_intent()
    instance.newConnection.connect(receive_intent)
    win.setCentralWidget(view)
    win.show()
    if on_ready is not None:
        QTimer.singleShot(0, lambda: on_ready(qt_app, win, windows))
    return qt_app.exec()


def main() -> None:
    if not _is_server_alive():
        # Backend lifetime is independent of every window, including the first one.
        python_cli = Path(sys.executable).with_name('python.exe')
        log_path = BASE_DIR / 'data' / 'workspace_server.log'
        with log_path.open('a', encoding='utf-8') as log:
            subprocess.Popen([str(python_cli), '-m', 'uvicorn', 'backend.main:app', '--host', HOST,
                              '--port', str(PORT), '--log-level', 'warning'], cwd=str(BASE_DIR),
                             stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)

        for _ in range(60):
            if _is_server_alive():
                break
            time.sleep(0.15)

    raise SystemExit(launch_qt_desktop())


if __name__ == "__main__":
    main()
