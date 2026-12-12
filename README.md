# CINEWEAVE STUDIO 3.3 (Liễu Như Yên)

Phiên bản **v3.3** — xem [ghi chú phát hành](docs/RELEASE_3.3.md).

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
   - 🧪 Chạy bộ test kiểm tra toàn vẹn 8/8 module lõi của hệ thống (`check_env.py`).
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
   - **Bước 2:** Dịch AI chuyên ngữ (Gemini + Hán-Việt) & Tạo giọng đọc Thuyết minh (CapCut / Edge TTS).
   - **Bước 3:** Xem trước trên Timeline thời gian thực & Xuất bản Video / Audio / Phụ đề.
2. **Khử đè giọng & Chống trôi Timeline:** Thuật toán *Anchor-Leash Ripple Scheduling* độc quyền, tự động co giãn tốc độ thích ứng và chống lệch khẩu hình 100%.
3. **Quét Hardsub OCR Ngoại Tuyến:** Sử dụng RapidOCR (PP-OCRv4 ONNX), lọc biến thiên frame và gộp câu chuẩn mốc thời gian ra `.srt`.
4. **Xóa Mờ Phụ Đề Gốc (Adaptive Smudge):** FFmpeg Delogo & Inpainting mịn, chỉ kích hoạt khi có phụ đề để giữ trọn vẹn chất lượng khung hình gốc.
5. **Gọn nhẹ (< 40MB):** Kiến trúc Source-Only tuân thủ chuẩn GitHub, siêu nhẹ và dễ dàng phân phối.

---

## 📋 YÊU CẦU HỆ THỐNG
- **Hệ điều hành:** Windows 10 / Windows 11 (64-bit).
- **Python:** Khuyên dùng Python 3.10 trở lên (bộ cài sẽ báo nếu máy chưa có).
- **Phần cứng:** Tối thiểu 4GB RAM (Khuyên dùng 8GB+ RAM để render mượt mà).

## Tách SRT bằng OCR và Qwen3 trên Windows x64

Dùng Python 3.12 hoặc 3.13. Cài ứng dụng theo hướng dẫn chính trước. Từ thư mục CineWeave, chạy lệnh sau để cài cả Hybrid và trọng số VLM.

```powershell
.\venv\Scripts\python.exe scripts/setup_srt_pipeline.py --hybrid --vlm-models
```

Bỏ hai tùy chọn nếu chỉ cần OCR và căn thời gian. Trình cài tạo môi trường riêng trong `runtime/srt/ocr` và `runtime/srt/align`. GPU dùng CUDA 12 và Torch cu128. Máy CPU dùng ONNX trên CPU và cắt theo VAD. VLM cần thêm bản CUDA của llama.cpp với `runtime/srt/llama/llama-server.exe` và các DLL đi kèm. Thiếu binary hoặc trọng số thì giữ kết quả OCR.

Mở trang chính `/` của máy chủ CineWeave. Chọn **OCR + Qwen3**, **OCR + ASR + Qwen3** hoặc **CapCut ASR** trước bước 1. Vùng che chữ bật đầu tiên xác định dải phụ đề. Vùng đọc được nới ngang để tránh cắt chữ sát mép. Nếu chưa chọn vùng thì hệ thống đọc phần dưới khung hình.

API `POST /api/projects/{project_id}/capcut-stt` giữ mặc định CapCut cho ứng dụng cũ. Ví dụ cho OCR tiếng Trung và track chữ màn hình riêng

```json
{"engine":"ocr","language":"zh","enable_hybrid_asr":false,"separate_signs":true,"vlm_budget":0.08}
```

Kết quả có `srt_content` và `screen_srt`. Các tệp `source.srt`, `screen.srt` khi yêu cầu, WAV, checkpoint và `pipeline.log` nằm trong `.srt/<mã công việc>/` cạnh video. Chạy lại cùng đầu vào để tiếp tục từ pha chưa hoàn tất. WAV mono PCM cần khoảng 115 MB/giờ. Không xuất ảnh rời. SQLite chỉ lưu ảnh nén của cụm cần VLM. Log ghi đỉnh VRAM lấy mẫu toàn GPU, bao gồm ứng dụng khác. Đỉnh Torch được ghi riêng. Bản PyTorch Windows có thể bỏ qua expandable_segments.

Với nhiều video trên GPU 16 GB trở lên, gọi `backend.srt_pipeline.orchestrator.extract_batch(videos, payload, report, cancel, warm_worker=True)`. Mỗi phần tử của videos là cặp đường dẫn Path và metadata dự án. Chỉ dùng chung mô hình căn thời gian trong cùng đợt. Kiểm thử bằng `runtime\srt\ocr\Scripts\python.exe -m pytest tests/test_srt_pipeline.py -q`.
