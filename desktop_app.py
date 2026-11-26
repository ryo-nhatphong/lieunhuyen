"""
CineWeave Studio — Standalone Native Windows Desktop Application (.EXE)
Runs the FastAPI/Uvicorn backend in an embedded background thread and opens
a native Qt6 Desktop Window (PyQt6 + QWebEngineView) with custom icon and
native file download support — completely independent of any web browser.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import urllib.request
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
    try:
        with urllib.request.urlopen(f"{APP_URL}/api/settings", timeout=1.0) as resp:
            return resp.status == 200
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


def launch_qt_desktop() -> None:
    from PyQt6.QtCore import QObject, QUrl, pyqtSignal
    from PyQt6.QtGui import QColor, QIcon
    from PyQt6.QtWebEngineCore import QWebEngineDownloadRequest, QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName("CineWeave Studio")
    if ICON_PATH.exists():
        qt_app.setWindowIcon(QIcon(str(ICON_PATH)))

    win = QMainWindow()
    win.setWindowTitle("CineWeave Studio — Dịch & Lồng Tiếng Phim Chuyên Nghiệp (Standalone Desktop)")
    win.resize(1480, 910)
    win.setMinimumSize(1040, 660)
    win.setStyleSheet("background-color: #070a12;")

    view = QWebEngineView(win)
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

    view.setUrl(QUrl(APP_URL))
    win.setCentralWidget(view)
    win.show()
    sys.exit(qt_app.exec())


def main() -> None:
    if not _is_server_alive():
        server_thread = threading.Thread(target=_start_backend_server, daemon=True)
        server_thread.start()

        for _ in range(60):
            if _is_server_alive():
                break
            time.sleep(0.15)

    launch_qt_desktop()


if __name__ == "__main__":
    main()
