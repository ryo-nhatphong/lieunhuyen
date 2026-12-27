# CineWeave Studio 3.4.2 (Liễu Như Yên)

[Ghi chú phát hành chính thức v3.4.2](docs/RELEASE_v3.4.2.md) · [v3.4.1](docs/RELEASE_v3.4.1.md) · [v3.4.0](docs/RELEASE_v3.4.0.md)

[Hướng dẫn Cloud và thay đổi](docs/STUDIO_3_4.md) · [Kiểm thử và giới hạn](docs/QA_3_4.md)

**Một cửa sổ, nhiều workspace tab:** bấm + để tạo tab; mỗi tab có dữ liệu riêng và tiếp tục chạy khi chuyển tab. Cancel dừng worker lồng tiếng và FFmpeg của đúng workspace. Xem [kiến trúc workspace](docs/SINGLE_WINDOW.md).

> **Phần mềm Thuyết Minh & Biên Tập Phụ Đề Video Tự Động Độc Lập**  
> Bản quyền: CineWeave Studio Team (Edit by Liễu Như Yên)

---

## 🚀 HƯỚNG DẪN CÀI ĐẶT & CHẠY 1-CLICK (SIÊU NHANH)

### Cách 1: Tự động hoàn toàn với 1 Click (Khuyên dùng)
1. **Nhấp đúp chuột vào file:**
   ```
   Cai_Dat_Tat_Ca.bat
   ```
2. Bộ cài đặt sẽ tự động:
   - 🔍 Tự động dò tìm Python (3.13 x64, bộ thư viện đã kiểm chứng) trên hệ điều hành / thư mục runtime.
   - 📦 Tự động khởi tạo môi trường ảo (`venv`) độc lập, không ảnh hưởng đến máy.
   - ⚡ Tự động tải và cài đặt trọn bộ thư viện cần thiết từ `requirements.txt`.
   - 🧪 Chạy bộ test kiểm tra toàn vẹn các module lõi của hệ thống (`check_env.py`).
   - 🖥️ Tự động tạo Shortcut **CineWeave Studio** trên màn hình Desktop của bạn.

---

### Cách 2: Khởi chạy ứng dụng
Sau khi cài đặt xong, bạn có thể chạy bằng một trong các cách sau:
- **Từ Desktop:** Nhấp đúp vào biểu tượng shortcut **`CineWeave Studio`** ngoài màn hình.
- **Hoặc chạy file:** `start_cineweave.bat` (Mở cửa sổ ứng dụng duy nhất).
- **Hoặc dùng Bảng điều khiển:** `CineWeave_Panel.bat` / `CineWeave_Panel.vbs` (Mở lại cùng cửa sổ ứng dụng).

---

## 🛠️ CÁC TÍNH NĂNG NỔI BẬT & QUY TRÌNH CHUẨN HÓA (v3.4.2)

1. **Quy trình 6 Bước Phim Dài Chuẩn Hóa (4–8+ giờ):**
   - **Bước 1 — Nhập & Ghép Video thông minh:** Hỗ trợ dung sai `|Δfps| ≤ 1.0` để ghép `-c copy` siêu tốc, chỉ re-encode các phần thực sự khác độ phân giải hoặc sample rate.
   - **Bước 2 — Tách SRT 2 Mode (Hardsub OCR v4.4 & Audio ASR v2):** Hardsub OCR v4.4 dùng OCR-calibrated Baseline Band Lock, chống tách vụn khi nền động, lọc watermark/UI mức box, cứu nét chữ yếu và checkpoint seam-overlap `v4.4`.
   - **Bước 3 — Đồng bộ Tên Series & Dịch AI:** Series Glossary dùng chung giữa các phần + tự quét biến thể tên nhân vật lệch chữ OCR trước khi dịch (Gemini / DeepSeek · Hán-Việt).
   - **Bước 4 — Lồng Tiếng An Toàn & Chống Xung Đột:** File-lock theo `project_id` chống `409 Conflict` và khóa bắt buộc **100% TTS** trước khi Render.
   - **Bước 5 — Preview & Timeline NLE 60 FPS (`timeline_engine.js`):** Đồng bộ tuyệt đối **0ms lệch** giữa Video ↔ Phụ đề ↔ Giọng thuyết minh (khớp 1:1 với backend `render_service.py`), virtualize mượt cho 6.000+ câu, kéo/cắt trực tiếp trên đoạn làm chậm có hít nam châm.
   - **Bước 6 — Pacing 3 Chiều & Xuất Video Song Song:** Thuật toán Pacing 2 nhánh gom đoạn chậm + dự phòng `+65ms` MP3 padding, khung hình tích lũy từng chương chống trôi A/V tuyệt đối (`tpad`), hỗ trợ encode song song CPU/GPU và chế độ `fast_long_film`.
2. **Xóa Mờ Phụ Đề Gốc & Liên Kết Tự Động:** Tự dò Hardsub → tạo vùng Blur (Dynamic đa đoạn / Unified) → khóa liên kết Phụ đề.
3. **Gọn nhẹ (< 50MB):** Kiến trúc Source-Only tuân thủ chuẩn GitHub, siêu nhẹ và dễ dàng phân phối.

---

## 📋 YÊU CẦU HỆ THỐNG
- **Hệ điều hành:** Windows 10 / Windows 11 (64-bit).
- **Python:** Khuyên dùng Python 3.13 x64 cho bộ cài 1-click.
- **Phần cứng:** Tối thiểu 4GB RAM (Khuyên dùng 8GB+ RAM để render mượt mà).
