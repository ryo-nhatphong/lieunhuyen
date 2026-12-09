# CineWeave Studio v3.3

Bản nâng cấp lớn về **tốc độ xuất video**, **đồng bộ làm chậm cục bộ (Global Pacing)**, **chất lượng giọng đọc tiếng Việt** và **bộ cài đặt 1-click không cần tự cài Python** trên nền `v3.2.1`.

## Điểm mới
- **Tối ưu Render Engine đa phần cứng & bộ nhớ đệm (`backend/render_service.py`, `backend/video_merge.py`):**
  - Tự kiểm tra phần cứng encode thực tế (1-frame null test) theo thứ tự ưu tiên: **NVIDIA NVENC → Intel Quick Sync (QSV) → AMD AMF → CPU `libx264`**.
  - Bật `-spatial-aq 1` cho NVENC (phụ đề sắc nét hơn) và chuẩn hóa GOP (`2 × FPS gốc`); sửa Step 2A giữ đúng FPS gốc.
  - Đổi `boxblur` sang `avgblur` và gắn `enable='between(t,...)'` lên cả `avgblur` lẫn `overlay` để giảm tải CPU ở các đoạn không che hardsub.
  - **Smart Video Cache (Audio-Only Re-mux):** Lưu chữ ký video (~300 byte, không nhân đôi file trên ổ cứng). Khi chỉ chỉnh giọng TTS, âm lượng hoặc nhạc nền rồi bấm Xuất lại → ghép âm thanh mới bằng `-c:v copy` trong vài giây.
  - **Parallel Chapter Render + Chapter Cache:** Tự chia chương phim dài (cả phim có pacing và phim `≥ 10 phút` có filter hình ảnh), chạy song song 2–3 worker trên GPU có giới hạn `-threads` & Semaphore toàn cục đa tab, tái sử dụng các chương không thay đổi.
- **Chuẩn hóa Làm chậm cục bộ (`backend/pacing_engine.py`, `backend/render_service.py`, `backend/main.py`, `frontend/app.js`, `frontend/index.html`):**
  - Thêm `slice_pacing_segments()` hỗ trợ xuất cắt đoạn `[Từ phút → Đến phút]` có làm chậm cục bộ chính xác thời lượng.
  - Nâng cấp kéo giãn âm thanh gốc sang FFmpeg `atempo` **giữ nguyên cao độ** + crossfade 6ms ở ranh giới đoạn (hết méo tiếng/ồm và tiếng nổ tách).
  - Chốt chính xác số frame (`-frames:v`) từng chương để loại bỏ lệch hình–tiếng tích lũy ở phim dài.
  - Thêm công tắc **`Làm chậm cục bộ`** trên giao diện; cảnh báo rõ khi chọn chế độ `Nối nhanh (-c:v copy)` lúc làm chậm cục bộ đang bật; đồng bộ lịch Preview Timeline theo tốc độ làm chậm; loại bỏ phần xuất preview (xuất thử) không cần thiết.
- **Sửa lỗi phát âm chữ `Vi` trong TTS (`backend/capcut_service.py`):**
  - Thêm `sanitize_vietnamese_tts_text()` ngăn CapCut TTS / Edge TTS đọc nhầm tên riêng/từ `Vi` thành số La Mã `"sáu"` (vẫn giữ nguyên chữ `Vi` trên phụ đề và giữ nguyên ngữ cảnh `Chương VI`, `Phần VI`, `Tập VI`…).
- **Bộ cài đặt tự động tải Python (`Cai_Dat_Tat_Ca.bat`):**
  - Khi máy chưa có Python 3.13 x64, tự động tải và cài im lặng `Python 3.13.3 x64` (không cần quyền Admin), sau đó chạy tiếp toàn bộ quy trình tạo `venv`, cài thư viện và tải Kho Tri Thức.

## Cập nhật 2026-12-09 (Ổn định hệ thống & Giao diện mới)
- **Vá toàn diện 6 trụ cột kỹ thuật (`backend/`, `frontend/`, `desktop_app.py`, `tests/test_regression_v33.py`):** Khóa nguyên tử `project.json` + chặn Path Traversal/XSS, quản lý vòng đời job `run_project_job()`, hỗ trợ `Range 206` cho QtWebEngine & đồng bộ TTS/BGM/Pacing, cách ly hoàn toàn cookie/tab đa phiên, xuất MP4 nguyên tử (`.part.mp4` → `os.replace`), đạt 76/76 `unittest`.
- **Cửa sổ Frameless Windows 11 & Nâng cấp UI/UX (`desktop_app.py`, `frontend/`):** Hợp nhất Titlebar + Tab Bar 38px với bo góc DWM Windows 11, kéo giãn 8 cạnh qua `QWebChannel`, 3 bậc nền tối đồng nhất, tối giản toàn bộ chữ, bỏ emoji & 4 ô logo màu ở track timeline, gấp cụm cấu hình dịch, nối lại chọn giọng nhanh & bộ đếm TTS.
- **Đa ngôn ngữ giao diện (`frontend/i18n.js`):** Mặc định Tiếng Anh (`EN`), chuyển tức thì sang Tiếng Việt (`VI`) bằng cụm `EN | VI` góc phải thanh công đoạn.

## Cài trên Windows
Chạy 1-click `Cai_Dat_Tat_Ca.bat` (tự cài Python 3.13.3 x64 nếu máy chưa có). Mã phiên bản tại `/api/health` là `3.3`.
