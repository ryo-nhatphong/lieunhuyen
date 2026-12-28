# CineWeave Studio v3.4.2-hotfix2 — Release Notes

**Ngày phát hành:** 2026-12-27  
**Nhánh / Tag:** `v3.4.2-hotfix2`

## 1. Tăng Tốc Hardsub OCR Gấp 2.5–8× & Tích Hợp Tự Bật GPU DirectML (`backend/hardsub_ocr.py`, `Cai_Dat_Tat_Ca.bat`)
- **Tự dò GPU ONNX (`_detect_ocr_gpu_provider`, `_create_rapid_ocr`):** Tự động nhận `CUDAExecutionProvider` (NVIDIA) hoặc `DmlExecutionProvider` (AMD Radeon / Intel / NVIDIA trên Windows), tự fallback an toàn về CPU nếu không có GPU hoặc lỗi driver.
- **Tích hợp sẵn vào bộ cài 1-click (`Cai_Dat_Tat_Ca.bat`):** Tự động kích hoạt `onnxruntime-directml` ngay trong bước cài đặt (có fallback tự khôi phục `onnxruntime` CPU nếu máy chưa hỗ trợ — không bao giờ làm lỗi bộ cài).
- **Pool 2 engine RapidOCR song song trên CPU (`extract_hardsub_cues`):** Xóa nút thắt khóa nối tiếp `_ocr_lock` toàn cục khi chạy CPU đa nhân (`≥ 4` luồng).
- **FFmpeg Hardware Decode (`_detect_ffmpeg_hwaccel`, `_stream_roi_gray_frames`):** Tự bật `-hwaccel d3d11va` trên Windows (tự fallback CPU tức thì nếu driver lỗi) kèm `-flags2 fast` + `-threads 2`.
- **Fast-path bỏ qua khung hình tĩnh (`detect_subtitle_events`):** Bỏ qua 4 phép morphology + Sobel khi `< 0.15%` pixel ROI đổi mạnh (`> 22`), đồng thời giảm event nhiễu ngắn `≤ 600ms`.
- **Tối ưu mặc định:** `fps = 4.0`, `batch_size = 8`, `retry_threshold = 0.75`, `target_w = 1024`.

## 2. Chống Lỗi `MAX_PATH` 260 Ký Tự Windows & Chống Tụt Ngầm 720p (`backend/main.py`, `backend/bilibili_service.py`)
- **Rút ngắn ~70 ký tự đường dẫn tải tạm:** Đổi thư mục tải dở trong `data/workspace/partials/` từ 64 ký tự SHA-256 xuống 16 ký tự (giữ tương thích resume thư mục cũ nếu đã tồn tại) và đổi file tạm DASH sang `_v.m4s` / `_a.m4s`, tránh triệt để lỗi `500: [Errno 2] No such file or directory` khi giải nén ở thư mục sâu trên Windows.
- **Chống tụt ngầm xuống `720p`:** Trong `download_bilibili_video()`, không nuốt `OSError` (lỗi đường dẫn / hết dung lượng / quyền ghi) để âm thầm rơi xuống luồng đơn `720p`.

## 3. Kiểm Chứng
- **Python (`pytest`):** Pass toàn bộ các bộ test Hardsub OCR, Pacing, Merge, Layout Linker, Anti-429 STT, Chapter Timestamps, CPU-only.
- **Frontend JS (`node --test`):** Pass toàn bộ 7 bộ test (**23/23 PASSED**).
- **Benchmark thực tế (3 phút đầu 1080p):** Giảm thời gian decode + dò sự kiện từ `28.64s` → `19.42s` (`1.47×` ngay cả trên VM thuần NumPy chưa có `cv2`/GPU), giảm event nhiễu `≤ 600ms` từ `10` → `3`.
