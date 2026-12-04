"""
CineWeave Studio — Bảng Điều Khiển & Khởi Chạy Ứng Dụng
Giao diện điều khiển tinh gọn: Khởi chạy ứng dụng, Cập nhật và Tắt ứng dụng.
"""

from __future__ import annotations

import json
import os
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
CONFIG_FILE = BASE_DIR / "data" / "panel_config.json"

RUNTIME_PYTHON = BASE_DIR / "runtime" / "python" / "python.exe"
RUNTIME_PYTHONW = BASE_DIR / "runtime" / "python" / "pythonw.exe"
VENV_PYTHON = BASE_DIR / "venv" / "Scripts" / "python.exe"
VENV_PYTHONW = BASE_DIR / "venv" / "Scripts" / "pythonw.exe"
V1_RUNTIME_PYTHON = BASE_DIR.parent / "CineWeaveStudio_v1" / "runtime" / "python" / "python.exe"
V1_RUNTIME_PYTHONW = BASE_DIR.parent / "CineWeaveStudio_v1" / "runtime" / "python" / "pythonw.exe"

if RUNTIME_PYTHON.exists():
    PYTHON_EXE = str(RUNTIME_PYTHON)
elif VENV_PYTHON.exists():
    PYTHON_EXE = str(VENV_PYTHON)
elif V1_RUNTIME_PYTHON.exists():
    PYTHON_EXE = str(V1_RUNTIME_PYTHON)
else:
    PYTHON_EXE = sys.executable

if RUNTIME_PYTHONW.exists():
    PYTHONW_EXE = str(RUNTIME_PYTHONW)
elif VENV_PYTHONW.exists():
    PYTHONW_EXE = str(VENV_PYTHONW)
elif V1_RUNTIME_PYTHONW.exists():
    PYTHONW_EXE = str(V1_RUNTIME_PYTHONW)
else:
    PYTHONW_EXE = sys.executable.replace("python.exe", "pythonw.exe")


def check_environment_integrity() -> tuple[bool, list[str]]:
    """Kiểm tra xem file host và môi trường chạy có đầy đủ không."""
    warnings = []
    host_file = BASE_DIR / "backend" / "main.py"
    if not host_file.exists():
        warnings.append("Thiếu file host máy chủ: backend/main.py")

    index_file = BASE_DIR / "frontend" / "index.html"
    if not index_file.exists():
        warnings.append("Thiếu file giao diện: frontend/index.html")

    desktop_file = BASE_DIR / "desktop_app.py"
    if not desktop_file.exists():
        warnings.append("Thiếu file ứng dụng Desktop: desktop_app.py")

    if not Path(PYTHON_EXE).exists():
        warnings.append(f"Không tìm thấy file chạy Python: {PYTHON_EXE}")

    return (len(warnings) == 0, warnings)


def load_panel_config() -> dict:
    defaults = {
        "auto_start_on_launch": True,
    }
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                defaults.update(data)
        except Exception:
            pass
    return defaults


def save_panel_config(cfg: dict) -> None:
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def is_server_alive(port: int = PORT) -> bool:
    # TCP connect only: no HTTP request -> no uvicorn access-log spam, and no
    # client-side abort mid-response (which caused WinError 10054 on Proactor).
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def kill_processes_on_port(port: int = PORT) -> int:
    killed = 0
    try:
        out = subprocess.check_output("netstat -ano -p tcp", shell=True, text=True, errors="ignore")
        pids = set()
        for line in out.splitlines():
            if f":{port}" in line and "LISTENING" in line:
                parts = line.strip().split()
                if parts:
                    pid_str = parts[-1]
                    if pid_str.isdigit() and int(pid_str) > 0:
                        pids.add(int(pid_str))
        for pid in pids:
            try:
                subprocess.run(f"taskkill /F /T /PID {pid}", shell=True, capture_output=True)
                killed += 1
            except Exception:
                pass
    except Exception:
        pass
    return killed


def create_desktop_shortcut() -> tuple[bool, str]:
    ps_script = BASE_DIR / "tao_shortcut.ps1"
    if ps_script.exists():
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-File", str(ps_script)],
                capture_output=True,
                text=True,
                check=True,
            )
            return True, "Đã tạo phím tắt CineWeave Studio trên màn hình Desktop!"
        except Exception as e:
            return False, str(e)
    return False, "Không tìm thấy file tao_shortcut.ps1"


from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QIcon, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class ControlPanelWindow(QMainWindow):
    log_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("CineWeave Studio — Bảng Điều Khiển")
        self.resize(600, 520)
        self.setMinimumSize(540, 460)
        self.server_proc: subprocess.Popen | None = None
        self.is_starting = False
        self.cfg = load_panel_config()

        self.init_ui()
        self.log_signal.connect(self.append_log)

        # Polling Timer for Server Status
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_server_status)
        self.timer.start(3000)

        self.check_server_status()

        # Kiểm tra tính toàn vẹn môi trường (Integrity Check)
        is_intact, missing_items = check_environment_integrity()
        if not is_intact:
            msg = "\n".join(f"• {item}" for item in missing_items)
            self.append_log(f"[{time.strftime('%H:%M:%S')}] ⚠️ CẢNH BÁO TÍNH TOÀN VẸN MÔI TRƯỜNG:\n{msg}")
            QTimer.singleShot(600, lambda: QMessageBox.warning(
                self,
                "Cảnh Báo Thiếu File Chạy",
                f"Phát hiện thiếu thành phần môi trường:\n\n{msg}\n\n"
                "Do repo GitHub là Source-Only (<100MB), vui lòng đảm bảo bạn đã cài Python hoặc copy runtime trước khi khởi chạy."
            ))

        # Auto start server on launch if configured
        if is_intact and self.cfg.get("auto_start_on_launch") and not is_server_alive(PORT):
            QTimer.singleShot(400, self.start_server_background)

    def init_ui(self):
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0b0f19;
            }
            QWidget {
                color: #f1f5f9;
                font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            }
            QFrame.card {
                background-color: #111827;
                border: 1px solid #1f2937;
                border-radius: 10px;
            }
            QPushButton {
                border-radius: 7px;
                padding: 8px 16px;
                font-weight: 600;
                font-size: 13px;
                border: none;
            }
            QPushButton:disabled {
                opacity: 0.5;
                background-color: #334155;
                color: #94a3b8;
            }
            QPushButton.btn-launch {
                background-color: #10b981;
                color: #042f2e;
                font-size: 14px;
                font-weight: 700;
            }
            QPushButton.btn-launch:hover {
                background-color: #059669;
                color: #ffffff;
            }
            QPushButton.btn-update {
                background-color: #6366f1;
                color: #ffffff;
                font-size: 13px;
            }
            QPushButton.btn-update:hover {
                background-color: #4f46e5;
            }
            QPushButton.btn-stop {
                background-color: #f43f5e;
                color: #ffffff;
            }
            QPushButton.btn-stop:hover {
                background-color: #e11d48;
            }
            QPushButton.btn-dark {
                background-color: #1e293b;
                border: 1px solid #334155;
                color: #cbd5e1;
                font-size: 12px;
            }
            QPushButton.btn-dark:hover {
                background-color: #334155;
                color: #ffffff;
            }
            QCheckBox {
                font-size: 12px;
                color: #94a3b8;
                spacing: 8px;
            }
            QCheckBox:hover {
                color: #e2e8f0;
            }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
                border-radius: 4px;
                border: 1px solid #475569;
                background: #1e293b;
            }
            QCheckBox::indicator:checked {
                background: #10b981;
                border-color: #10b981;
            }
            QTextEdit {
                background-color: #030712;
                border: 1px solid #1e293b;
                border-radius: 6px;
                color: #38bdf8;
                font-family: 'Consolas', monospace;
                font-size: 11px;
                padding: 6px;
            }
        """)

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 14, 16, 14)
        main_layout.setSpacing(12)

        # 1. Header
        header = QHBoxLayout()
        header.setSpacing(10)

        logo = QLabel("🎬")
        logo.setFont(QFont("Segoe UI Emoji", 22))
        header.addWidget(logo)

        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        t_lbl = QLabel("CineWeave Studio")
        t_lbl.setFont(QFont("Segoe UI", 15, QFont.Weight.Bold))
        t_lbl.setStyleSheet("color: #ffffff;")

        s_lbl = QLabel("Bảng Điều Khiển & Khởi Chạy Ứng Dụng")
        s_lbl.setFont(QFont("Segoe UI", 10))
        s_lbl.setStyleSheet("color: #94a3b8;")

        title_box.addWidget(t_lbl)
        title_box.addWidget(s_lbl)
        header.addLayout(title_box)
        header.addStretch()

        # Status pill in header
        self.status_badge = QLabel("🔴 ĐANG DỪNG")
        self.status_badge.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.status_badge.setStyleSheet("""
            background-color: #1c1917;
            color: #f43f5e;
            border: 1px solid #44403c;
            border-radius: 12px;
            padding: 4px 12px;
        """)
        header.addWidget(self.status_badge)
        main_layout.addLayout(header)

        # 2. Main Actions Card
        actions_card = QFrame()
        actions_card.setProperty("class", "card")
        actions_layout = QVBoxLayout(actions_card)
        actions_layout.setContentsMargins(14, 14, 14, 14)
        actions_layout.setSpacing(10)

        # Big Button Row: [🚀 Khởi Chạy Ứng Dụng] [🔄 Cập Nhật] [⏹ Tắt]
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_launch = QPushButton("🚀 Khởi Chạy Ứng Dụng")
        self.btn_launch.setProperty("class", "btn-launch")
        self.btn_launch.setMinimumHeight(44)
        self.btn_launch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_launch.clicked.connect(self.launch_application)
        btn_row.addWidget(self.btn_launch, 3)

        self.btn_update = QPushButton("🔄 Cập Nhật")
        self.btn_update.setProperty("class", "btn-update")
        self.btn_update.setMinimumHeight(44)
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(self.update_action)
        btn_row.addWidget(self.btn_update, 2)

        self.btn_stop = QPushButton("⏹ Tắt")
        self.btn_stop.setProperty("class", "btn-stop")
        self.btn_stop.setMinimumHeight(44)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.clicked.connect(self.stop_server)
        btn_row.addWidget(self.btn_stop, 1)

        actions_layout.addLayout(btn_row)

        workspace_row = QHBoxLayout()
        for route, label in [('download', '1 · Download'), ('translate', '2 · Dịch video'), ('editor', '3 · Biên tập'), ('publish', '4 · Upload')]:
            button = QPushButton(label)
            button.setProperty('class', 'btn-dark')
            button.clicked.connect(lambda checked=False, view=route: subprocess.Popen(
                [PYTHONW_EXE, str(BASE_DIR / 'desktop_app.py'), view], cwd=str(BASE_DIR),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
            workspace_row.addWidget(button)
        actions_layout.addLayout(workspace_row)

        # Secondary links: Projects folder & Shortcut
        sec_row = QHBoxLayout()
        sec_row.setContentsMargins(2, 2, 2, 0)

        self.chk_auto_start = QCheckBox("Tự khởi chạy Server khi mở Panel này")
        self.chk_auto_start.setChecked(self.cfg.get("auto_start_on_launch", True))
        self.chk_auto_start.toggled.connect(self.save_settings)
        sec_row.addWidget(self.chk_auto_start)

        sec_row.addStretch()

        btn_data = QPushButton("📂 Thư Mục Dự Án")
        btn_data.setProperty("class", "btn-dark")
        btn_data.setMinimumHeight(28)
        btn_data.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_data.clicked.connect(self.open_projects_folder)
        sec_row.addWidget(btn_data)

        btn_shortcut = QPushButton("📌 Tạo Shortcut Desktop")
        btn_shortcut.setProperty("class", "btn-dark")
        btn_shortcut.setMinimumHeight(28)
        btn_shortcut.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_shortcut.clicked.connect(self.create_shortcut_handler)
        sec_row.addWidget(btn_shortcut)

        actions_layout.addLayout(sec_row)
        main_layout.addWidget(actions_card)

        # 3. Live Server Logs Card
        log_card = QFrame()
        log_card.setProperty("class", "card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(14, 10, 14, 10)
        log_layout.setSpacing(6)

        log_header = QHBoxLayout()
        log_title = QLabel("NHẬT KÝ HOẠT ĐỘNG (LOGS):")
        log_title.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        log_title.setStyleSheet("color: #64748b; letter-spacing: 0.5px;")
        log_header.addWidget(log_title)
        log_header.addStretch()

        btn_clear = QPushButton("🗑 Xoá Log")
        btn_clear.setStyleSheet("background: transparent; color: #94a3b8; font-size: 11px; padding: 2px 6px;")
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        log_header.addWidget(btn_clear)
        log_layout.addLayout(log_header)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Chưa có log phát sinh...")
        log_layout.addWidget(self.log_view)

        main_layout.addWidget(log_card)

        self.append_log(f"[{time.strftime('%H:%M:%S')}] Sẵn sàng! CineWeave Studio Panel đã khởi tạo.")

    def append_log(self, text: str):
        clean = text.rstrip()
        if clean:
            self.log_view.append(clean)
            self.log_view.moveCursor(QTextCursor.MoveOperation.End)

    def save_settings(self):
        self.cfg["auto_start_on_launch"] = self.chk_auto_start.isChecked()
        save_panel_config(self.cfg)

    def check_server_status(self):
        alive = is_server_alive(PORT)
        if self.is_starting:
            if alive:
                self.is_starting = False
                self.update_status_ui(True)
                self.append_log(f"[{time.strftime('%H:%M:%S')}] ✅ Server đã sẵn sàng kết nối.")
            else:
                self.status_badge.setText("⏳ ĐANG KHỞI ĐỘNG...")
                self.status_badge.setStyleSheet("""
                    background-color: #272115;
                    color: #f59e0b;
                    border: 1px solid #78350f;
                    border-radius: 12px;
                    padding: 4px 12px;
                """)
        else:
            self.update_status_ui(alive)

    def update_status_ui(self, alive: bool):
        if alive:
            self.status_badge.setText("🟢 ĐANG HOẠT ĐỘNG")
            self.status_badge.setStyleSheet("""
                background-color: #062419;
                color: #10b981;
                border: 1px solid #065f46;
                border-radius: 12px;
                padding: 4px 12px;
            """)
            self.btn_stop.setEnabled(True)
        else:
            self.status_badge.setText("🔴 ĐANG DỪNG")
            self.status_badge.setStyleSheet("""
                background-color: #261118;
                color: #f43f5e;
                border: 1px solid #881337;
                border-radius: 12px;
                padding: 4px 12px;
            """)
            self.btn_stop.setEnabled(False)

    def start_server_background(self):
        if is_server_alive(PORT):
            self.append_log(f"[{time.strftime('%H:%M:%S')}] Server đã đang chạy.")
            return

        host_main = BASE_DIR / "backend" / "main.py"
        if not host_main.exists():
            self.append_log(f"[{time.strftime('%H:%M:%S')}] ❌ Lỗi: Không tìm thấy file host backend/main.py!")
            self.status_badge.setText("❌ THIẾU FILE HOST")
            QMessageBox.critical(self, "Lỗi File Host", "Không tìm thấy file backend/main.py!\nVui lòng kiểm tra lại mã nguồn.")
            return

        self.append_log(f"[{time.strftime('%H:%M:%S')}] ⏳ Đang khởi chạy Server...")
        self.is_starting = True
        self.status_badge.setText("⏳ ĐANG KHỞI ĐỘNG...")
        self.status_badge.setStyleSheet("""
            background-color: #272115;
            color: #f59e0b;
            border: 1px solid #78350f;
            border-radius: 12px;
            padding: 4px 12px;
        """)

        kill_processes_on_port(PORT)

        cmd = [
            PYTHON_EXE,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            HOST,
            "--port",
            str(PORT),
            "--log-level",
            "info",
        ]

        def _proc():
            try:
                creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                log_path = BASE_DIR / "data" / "workspace_server.log"
                with log_path.open("a", encoding="utf-8") as log:
                    self.server_proc = subprocess.Popen(
                        cmd, cwd=str(BASE_DIR), stdout=log, stderr=log,
                        creationflags=creation_flags,
                    )
                self.log_signal.emit("Server ch?y ??c l?p; log: data/workspace_server.log")
            except Exception as exc:
                self.log_signal.emit(f"L?i ti?n tr?nh server: {exc}")

        threading.Thread(target=_proc, daemon=True).start()

    def _spawn_desktop_app(self, desktop_py: Path):
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.append_log(f"[{time.strftime('%H:%M:%S')}] 🚀 Đang khởi chạy ứng dụng CineWeave Studio...")
        subprocess.Popen([PYTHONW_EXE, str(desktop_py)], cwd=str(BASE_DIR), creationflags=creation_flags)

    def _wait_and_launch_desktop(self, desktop_py: Path, retries_left: int):
        if is_server_alive(PORT) or retries_left <= 0:
            self._spawn_desktop_app(desktop_py)
            return
        QTimer.singleShot(250, lambda: self._wait_and_launch_desktop(desktop_py, retries_left - 1))

    def launch_application(self):
        desktop_py = BASE_DIR / "desktop_app.py"
        if not desktop_py.exists():
            QMessageBox.warning(self, "Lỗi", "Không tìm thấy file desktop_app.py")
            return

        # Nếu server chưa sẵn sàng, khởi chạy và đợi bind xong cổng 8120 trước khi mở desktop_app.py
        if not is_server_alive(PORT):
            if not self.is_starting:
                self.start_server_background()
            self.append_log(f"[{time.strftime('%H:%M:%S')}] ⏳ Đang đợi Server sẵn sàng trước khi mở cửa sổ ứng dụng...")
            QTimer.singleShot(300, lambda: self._wait_and_launch_desktop(desktop_py, 40))
            return

        self._spawn_desktop_app(desktop_py)

    def update_action(self):
        self.append_log(f"[{time.strftime('%H:%M:%S')}] 🔄 Đang cập nhật & làm mới ứng dụng...")
        self.stop_server()
        QTimer.singleShot(600, self.start_server_background)
        self.append_log(f"[{time.strftime('%H:%M:%S')}] ✅ Đã cập nhật & khởi động lại Server.")

    def stop_server(self):
        self.append_log(f"[{time.strftime('%H:%M:%S')}] ⏹ Đang tắt ứng dụng và dừng Server...")
        if self.server_proc:
            try:
                self.server_proc.terminate()
            except Exception:
                pass
            self.server_proc = None

        kill_processes_on_port(PORT)
        self.is_starting = False
        self.update_status_ui(False)
        self.append_log(f"[{time.strftime('%H:%M:%S')}] ✅ Đã tắt ứng dụng thành công.")

    def open_projects_folder(self):
        proj_dir = BASE_DIR / "data" / "projects"
        proj_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(proj_dir))
        self.append_log(f"[{time.strftime('%H:%M:%S')}] 📂 Đã mở thư mục dự án.")

    def create_shortcut_handler(self):
        ok, msg = create_desktop_shortcut()
        if ok:
            QMessageBox.information(self, "Thành Công", f"{msg}\nBạn có thể khởi chạy từ Desktop.")
            self.append_log(f"[{time.strftime('%H:%M:%S')}] 📌 Đã cập nhật Shortcut Desktop.")
        else:
            QMessageBox.warning(self, "Thông Báo", f"Không thể tạo Shortcut: {msg}")

    def closeEvent(self, event):
        # Closing a panel must not terminate downloads/uploads in other windows.
        # The explicit Stop action remains available when the panel is reopened.
        event.accept()


def run_panel():
    app = QApplication(sys.argv)
    app.setApplicationName("CineWeave Studio Panel")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    win = ControlPanelWindow()
    win.show()
    win.raise_()
    win.activateWindow()
    sys.exit(app.exec())


if __name__ == "__main__":
    run_panel()
