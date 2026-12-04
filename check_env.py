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
    ("Hardsub Region Detector (NumPy)", "backend.hardsub_detector"),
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
    try:
        from check_http import check_http
        check_http()
    except Exception as exc:
        print(f"[ERROR] HTTP runtime check failed: {exc}")
        all_ok = False

if all_ok:
    try:
        from backend.knowledge_tm import knowledge_tm
        tm_stats = knowledge_tm.get_stats()
        tm_entries = int(tm_stats.get("total_entries") or 0)
        if tm_entries > 0:
            print(f"  [OK] Kho Tri Thức (translation_memory.db: {tm_entries} câu, {tm_stats.get('size_mb', 0)} MB)")
        else:
            print("  [LỖI] Thiếu Kho Tri Thức (translation_memory.db trống 0 câu) — Yêu cầu tải gấp knowledge_pack.zip!")
            if "--allow-empty-tm" not in sys.argv:
                all_ok = False
    except Exception as exc:
        print(f"  [LỖI] Không đọc được Kho Tri Thức: {exc}")
        all_ok = False

if all_ok:
    print(f"[OK] {len(modules)}/{len(modules)} imports and HTTP runtime passed. --allow-empty-tm may allow a missing knowledge DB.")
    sys.exit(0)
else:
    print("\n[CẢNH BÁO] Phát hiện module hoặc Kho Tri Thức chưa sẵn sàng. Vui lòng kiểm tra/tải lại.")
    sys.exit(1)
