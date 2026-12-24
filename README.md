# CineWeave Studio 3.4.1 (Liễu Như Yên)

[Ghi chú phát hành chính thức v3.4.1](docs/RELEASE_v3.4.1.md) · [v3.4.0](docs/RELEASE_v3.4.0.md)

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

## 🛠️ CÁC TÍNH NĂNG NỔI BẬT

1. **Quy trình 3 Bước Chuẩn Hóa:**
   - **Bước 1:** Nhập Video & Phụ đề gốc (hoặc Quét Hardsub OCR tự động).
   - **Bước 2:** Dịch AI chuyên ngữ (Gemini hoặc DeepSeek · Hán-Việt) & Tạo giọng đọc Thuyết minh (CapCut / Edge TTS).
   - **Bước 3:** Xem trước trên Timeline thời gian thực & Xuất bản Video / Audio / Phụ đề.
2. **Khử đè giọng & Chống trôi Timeline:** Thuật toán *Anchor-Leash Ripple Scheduling* độc quyền, tự động co giãn tốc độ thích ứng và chống lệch khẩu hình 100%.
3. **Quét Hardsub OCR Ngoại Tuyến:** Sử dụng RapidOCR (PP-OCRv4 ONNX), lọc biến thiên frame và gộp câu chuẩn mốc thời gian ra `.srt`.
4. **Xóa Mờ Phụ Đề Gốc (Adaptive Smudge):** FFmpeg Delogo & Inpainting mịn, chỉ kích hoạt khi có phụ đề để giữ trọn vẹn chất lượng khung hình gốc.
5. **Gọn nhẹ (< 40MB):** Kiến trúc Source-Only tuân thủ chuẩn GitHub, siêu nhẹ và dễ dàng phân phối.

---

## 📋 YÊU CẦU HỆ THỐNG
- **Hệ điều hành:** Windows 10 / Windows 11 (64-bit).
- **Python:** Khuyên dùng Python 3.13 x64 cho bộ cài 1-click.
- **Phần cứng:** Tối thiểu 4GB RAM (Khuyên dùng 8GB+ RAM để render mượt mà).
