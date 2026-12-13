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

HOST = "127.0.0.1"
PORT = 8120
APP_URL = f"http://{HOST}:{PORT}"
ICON_PATH = BASE_DIR / "cineweave.ico"


def _is_server_alive() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"{APP_URL}/api/health", timeout=1.0) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return data.get("app") == "cineweave"
    except Exception:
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


def _apply_windows_dwm(win, maximized: bool = False) -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = int(win.winId())
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_USE_IMMERSIVE_DARK_MODE (20)
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        # DWMWA_WINDOW_CORNER_PREFERENCE (33): 2 = DWMWCP_ROUND, 1 = DWMWCP_DONOTROUND
        corner = ctypes.c_int(1 if maximized else 2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
        # DWMWA_BORDER_COLOR (34): COLORREF BGR for #2E2E34
        border = ctypes.c_uint(0x00342E2E)
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
    except Exception:
        pass


def _set_windows_app_id() -> None:
    """Assign an explicit AppUserModelID before QApplication so Windows taskbar uses cineweave.ico instead of Python's icon."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CineWeave.Studio.Desktop.3")
    except Exception:
        pass


def _apply_win32_window_icon(win, icon_path: Path) -> None:
    """Force native Win32 ICON_SMALL & ICON_BIG on HWND so Windows 11 taskbar & Alt+Tab always show cineweave.ico."""
    if sys.platform != "win32" or not icon_path.is_file():
        return
    try:
        import ctypes
        hwnd = int(win.winId())
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        hicon_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        hicon_small = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if not hicon_big:
            hicon_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if hicon_big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
        if hicon_small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
    except Exception:
        pass


def launch_qt_desktop(on_ready=None) -> int:
    _set_windows_app_id()
    from PyQt6.QtCore import QEvent, QFile, QObject, Qt, QUrl, QTimer, pyqtSlot
    from PyQt6.QtGui import QColor, QIcon
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket
    from PyQt6.QtWebChannel import QWebChannel
    from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEngineProfile, QWebEnginePage, QWebEngineSettings
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("CineWeave Studio")
    qt_app.setStyle("Fusion")
    qt_app.setStyleSheet("""
        QDialog, QColorDialog, QMessageBox {
            background-color: #1B1B1F;
            color: #EAEAEF;
        }
        QDialog QLabel, QColorDialog QLabel, QMessageBox QLabel {
            color: #EAEAEF;
            background: transparent;
        }
        QDialog QPushButton, QColorDialog QPushButton, QMessageBox QPushButton {
            background-color: #2B2B32;
            color: #F2F2F5;
            border: 1px solid #454550;
            border-radius: 4px;
            padding: 5px 12px;
            min-height: 22px;
        }
        QDialog QPushButton:hover, QColorDialog QPushButton:hover, QMessageBox QPushButton:hover {
            background-color: #383842;
            border-color: #5C5C6B;
        }
        QDialog QPushButton:pressed, QColorDialog QPushButton:pressed, QMessageBox QPushButton:pressed {
            background-color: #1473E6;
            border-color: #2680EB;
            color: #FFFFFF;
        }
        QDialog QLineEdit, QColorDialog QLineEdit,
        QDialog QSpinBox, QColorDialog QSpinBox {
            background-color: #111115;
            color: #F2F2F5;
            border: 1px solid #454550;
            border-radius: 3px;
            padding: 2px 5px;
            selection-background-color: #1473E6;
            selection-color: #FFFFFF;
        }
        QMenu {
            background-color: #1E1E22;
            color: #EAEAEF;
            border: 1px solid #3C3C46;
        }
        QMenu::item:selected {
            background-color: #1473E6;
            color: #FFFFFF;
        }
    """)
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

    class FramelessMainWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self._state_callback = None
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.Window
                | Qt.WindowType.WindowSystemMenuHint
                | Qt.WindowType.WindowMinimizeButtonHint
                | Qt.WindowType.WindowMaximizeButtonHint
                | Qt.WindowType.WindowCloseButtonHint
            )

        def changeEvent(self, event):
            super().changeEvent(event)
            if event.type() in (QEvent.Type.WindowStateChange, QEvent.Type.ActivationChange):
                _apply_windows_dwm(self, self.isMaximized())
                if self._state_callback:
                    self._state_callback()

    win = FramelessMainWindow()
    win.setWindowTitle("CineWeave Studio")
    win.resize(1480, 910)
    win.setMinimumSize(1040, 660)
    win.setStyleSheet("QMainWindow { background-color: #0E0E10; }")

    windows = [win]

    class WindowBridge(QObject):
        @pyqtSlot()
        def minimize(self):
            win.showMinimized()

        @pyqtSlot()
        def toggleMaximize(self):
            if win.isMaximized():
                win.showNormal()
            else:
                win.showMaximized()

        @pyqtSlot()
        def closeWindow(self):
            win.close()

        @pyqtSlot()
        def startDrag(self):
            handle = win.windowHandle()
            if handle is not None:
                handle.startSystemMove()

        @pyqtSlot(str)
        def startResize(self, direction: str):
            if win.isMaximized():
                return
            handle = win.windowHandle()
            if handle is None:
                return
            edges = Qt.Edge(0)
            if "n" in direction:
                edges |= Qt.Edge.TopEdge
            if "s" in direction:
                edges |= Qt.Edge.BottomEdge
            if "w" in direction:
                edges |= Qt.Edge.LeftEdge
            if "e" in direction:
                edges |= Qt.Edge.RightEdge
            if edges:
                handle.startSystemResize(edges)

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
    view.page().setBackgroundColor(QColor("#0E0E10"))

    bridge = WindowBridge(win)
    channel = QWebChannel(view.page())
    channel.registerObject("cineWindowBridge", bridge)
    view.page().setWebChannel(channel)

    qwc_js = ""
    qwc_file = QFile(":/qtwebchannel/qwebchannel.js")
    if qwc_file.open(QFile.OpenModeFlag.ReadOnly):
        qwc_js = bytes(qwc_file.readAll()).decode("utf-8", errors="ignore")
        qwc_file.close()

    def push_window_state():
        payload = json.dumps({"maximized": win.isMaximized(), "active": win.isActiveWindow()})
        view.page().runJavaScript(f"window.cineWindowState?.({payload});")

    win._state_callback = push_window_state

    def on_load_finished(ok: bool):
        if not ok or not qwc_js:
            return
        init_js = (
            qwc_js
            + "\n(function(){if(window.qt&&window.qt.webChannelTransport&&!window.cineWindow){"
            + "new QWebChannel(qt.webChannelTransport,function(ch){"
            + "window.cineWindow=ch.objects.cineWindowBridge;"
            + "window.cineWindowReady?.();"
            + "});}})();"
        )
        view.page().runJavaScript(init_js)
        QTimer.singleShot(60, push_window_state)

    view.loadFinished.connect(on_load_finished)

    # Handle .SRT / .MP4 file downloads natively inside the desktop app
    def on_download_requested(download: QWebEngineDownloadRequest) -> None:
        suggested = download.downloadFileName() or "cineweave_export.srt"
        default_dir = str(Path.home() / "Desktop" / suggested)
        save_path, _ = QFileDialog.getSaveFileName(
            win,
            "Lưu file — CineWeave Studio",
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

    profile = QWebEngineProfile.defaultProfile()
    profile_dir = BASE_DIR / "data" / "webengine_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile.setPersistentStoragePath(str(profile_dir / "storage"))
    profile.setCachePath(str(profile_dir / "cache"))
    profile.downloadRequested.connect(on_download_requested)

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
    if ICON_PATH.exists():
        win.setWindowIcon(QIcon(str(ICON_PATH)))
    win.show()
    _apply_win32_window_icon(win, ICON_PATH)
    _apply_windows_dwm(win, win.isMaximized())
    if on_ready is not None:
        QTimer.singleShot(0, lambda: on_ready(qt_app, win, windows))
    return qt_app.exec()


def main() -> None:
    if not _is_server_alive():
        # Backend lifetime is independent of every window, including the first one.
        log_path = BASE_DIR / 'data' / 'workspace_server.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if getattr(sys, 'frozen', False):
            # Running from PyInstaller bundle: run uvicorn in background daemon thread
            threading.Thread(target=_start_backend_server, daemon=True).start()
        else:
            python_cli = Path(sys.executable).with_name('python.exe')
            if not python_cli.exists():
                python_cli = Path(sys.executable)
            with log_path.open('a', encoding='utf-8') as log:
                subprocess.Popen([str(python_cli), '-u', '-m', 'uvicorn', 'backend.main:app', '--host', HOST,
                                  '--port', str(PORT), '--log-level', 'info'], cwd=str(BASE_DIR),
                                 stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)

        for _ in range(60):
            if _is_server_alive():
                break
            time.sleep(0.15)

    raise SystemExit(launch_qt_desktop())


if __name__ == "__main__":
    main()
