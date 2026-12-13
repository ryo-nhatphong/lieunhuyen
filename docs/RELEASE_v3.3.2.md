# CineWeave Studio v3.3.2 — 2026-12-14

Bản nâng cấp toàn diện về **hiệu năng Render đa GPU/đa driver**, **thuật toán Pacing & Tự dò Blur**, **độ bền vững Dự án chuẩn CapCut/Premiere**, **tốc độ Tải/Dịch/TTS** và **giao diện Studio Dark UI/UX Pro Max** trên nền `v3.3.1`.

## Điểm mới & Tối ưu chính

### 1. Render đa Card, đa Driver & Hardware Decode (`backend/render_service.py`, `backend/system_maintenance.py`)
- Hỗ trợ chuỗi ưu tiên đầy đủ **5 tầng**: `NVIDIA NVENC (modern / compat / legacy)` → `Intel QSV (standard / compat)` → `AMD AMF (standard / compat)` → `Windows Media Foundation (h264_mf)` → `CPU libx264 (veryfast)`.
- Dò kiểm chứng từng tầng bằng **đúng bộ cờ thực tế**; tự hạ về 1 luồng trên cùng GPU khi đụng giới hạn phiên NVENC/VRAM rồi mới trượt sang GPU kế tiếp.
- Tự động bật giải mã phần cứng `-hwaccel` (`cuda` / `qsv` / `d3d11va`) có fallback an toàn; đọc thẳng `.wav` 24kHz fast-path (`0.15ms`/câu); cắt chương Hybrid Seek chính xác từng frame; bitrate thích ứng chống phình file và tự nhóm thư mục xuất theo ngày `exports/YYYY-MM-DD/`.
- Hiển thị badge trạng thái GPU/Driver thực tế ngay trong modal **Export MP4**.

### 2. Tự dò vùng Blur v2 & Pacing/TTS v2 (`backend/hardsub_detector.py`, `backend/pacing_engine.py`, `backend/capcut_service.py`)
- **Hardsub/Blur v2:** Cắt ROI ngay trong FFmpeg, dùng Morphological White/Black Top-Hat + biên dọc `Gx` loại bỏ letterbox và logo tĩnh, lọc khung hình có thoại (active frames), bắt đủ phụ đề 2 dòng không liên tục và LRU cache (`~1ms`).
- **Pacing & TTS v2:** Dịch mốc tối thiểu 2 lượt, chia tải mượt giọng–video, làm mượt tốc độ 2 chiều theo khoảng lặng, `map_time_ms` `O(log S)`, loại bỏ double `loudnorm`, cache chống gọi lặp TTS theo `(text, voice)` và giữ `.wav` 24kHz cho câu `1.0x`.
- **Tách SRT:** Chuyển về cơ chế ổn định chuẩn `v3.2.1` (audio thô, cắt đoạn 10 phút, jittered retry backoff).

### 3. Tải, Dịch & Dự án bền vững (`backend/bilibili_service.py`, `backend/gemini_service.py`, `backend/tab_context.py`, `backend/workspace_api.py`)
- **Tải video:** Tải song song DASH video + audio cùng lúc; dừng tải tức thì `< 0.5s` khi bấm Stop; bỏ chặn trùng link từ tập lẻ mồ côi bị hủy.
- **Dịch AI:** Dịch song song theo đợt tối đa 3 lô khi có nhiều API key (xoay vòng key riêng); tự động làm sạch khoảng trắng/dấu câu và cân câu `≥ 3` dòng về tối đa 2 dòng cân đối.
- **Kho Dự Án bền vững (CapCut/Premiere model):** Toàn bộ dự án lưu tập trung tại `data/projects/` sắp xếp mới nhất lên đầu (tắt app/đóng tab không mất dự án), tự giải cứu dự án cũ từ `tabs/`, và **gộp xong tự xóa sạch tập lẻ**.

### 4. Giao diện Studio Dark UI/UX Pro Max & Hệ thống (`frontend/`, `desktop_app.py`)
- Nâng cấp hệ thống token màu tối WCAG AA, thanh cuộn mảnh, modal frosted glass, dọn gọn các phần thừa trên cả 4 bước và gom **API Key, Cookie, Vault & Dọn tạm** (gồm `preview_proxy.webm`) về 1 cửa sổ tập trung **⚙ API & Cookie**.
- Virtualize Timeline (`DocumentFragment` + `rAF`) cho phim dài 1.500–5.000+ câu thoại.
- Vá icon Taskbar Windows (`SetCurrentProcessExplicitAppUserModelID` + Win32 `WM_SETICON`) và bật log backend unbuffered (`-u`).

## Cài trên Windows
Chạy 1-click `Cai_Dat_Tat_Ca.bat`. Mã phiên bản tại `/api/health` là `3.3.2`.
