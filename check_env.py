"""
CineWeave Studio — Script kiểm tra tính toàn vẹn môi trường & các module sau khi cài đặt.
"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

modules = [
    ("FastAPI & Server Host", "backend.main"),
    ("CapCut & Edge TTS Engine", "backend.capcut_service"),
    ("Gemini AI Translation", "backend.gemini_service"),
    ("Local AI Translation (Ollama)", "backend.local_llm_service"),
    ("Knowledge TM (SQLite Watch & Learn)", "backend.knowledge_tm"),
    ("Knowledge Sync (GitHub Releases)", "backend.knowledge_sync"),
    ("FFmpeg Render Engine", "backend.render_service"),
    ("Media Downloader (yt-dlp)", "backend.media_downloader"),
    ("Auto Context & Story Bible", "backend.auto_context_service"),
    ("Từ điển Hán-Việt QuickConverter", "backend.qt_dictionary"),
    ("Bảng điều khiển Control Panel", "control_panel"),
]

all_ok = True
print("--- KẾT QUẢ KIỂM THỬ CÁC ENGINE CỐT LÕI ---")
for name, mod in modules:
    try:
        __import__(mod)
        print(f"  [OK] {name}")
    except Exception as exc:
        print(f"  [LỖI] {name}: {exc}")
        all_ok = False

if all_ok:
    print(f"\n[XÁC NHẬN] Toàn bộ {len(modules)}/{len(modules)} Module đã sẵn sàng và hoạt động hoàn hảo!")
    sys.exit(0)
else:
    print("\n[CẢNH BÁO] Phát hiện module chưa tải được. Vui lòng kiểm tra lại.")
    sys.exit(1)
