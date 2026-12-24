# CineWeave Studio v3.4.1 — Release Notes

**Ngày phát hành:** 2026-12-24

## 1. Tách SRT 2 Mode (Hardsub OCR Offline & Audio ASR Chống 429)

### Mode 1 — Hardsub OCR Offline (`backend/hardsub_ocr.py`)
- **Không phụ thuộc mạng, không bao giờ dính lỗi 429 CapCut.**
- **Bước 0 Auto-ROI (`GET /api/projects/{id}/hardsub-roi`):** quét 16 mốc đại diện trong phim bằng `backend/hardsub_detector.py` để gợi ý vùng quét; hỗ trợ ghi đè `roi` thủ công.
- **FFmpeg Grayscale ROI Pipe (5 FPS):** chỉ giải mã và crop đúng vùng ROI trực tiếp qua pipe, chia đoạn song song.
- **Top-Hat Stroke Change Detector:** tách nét chữ bằng White/Black Top-Hat + gradient `Gx`, so IoU (≥ 0.82 cùng câu, khác ≥ 2 frame liên tiếp mới chốt câu mới), chọn best-frame sắc nét gần giữa câu.
- **RapidVideOCR-style Concat-Batch OCR:** gom 10 dải ảnh (`batch_size=10`) kèm `padding_img`, tự upscale khi chữ cao < 24px, gom cùng dòng (`process_same_line` theo tâm Y + poly IoU + loại box lồng nhau).
- **Lọc nhiễu & Checkpoint:** lọc logo/watermark tĩnh (> 40% thời lượng), lọc confidence < 0.55, gộp 2 đoạn kề nhau giống ≥ 90%, lưu checkpoint theo từng đoạn tại `.stt_ocr/<source_id>/`.

### Mode 2 — Audio ASR Chống 429 (`backend/subtitle_engine.py`, `backend/capcut_service.py`)
- **Adaptive Chunk Sizing:** `≤ 30 phút` → 300s (tối đa 2 luồng); `30–120 phút` → 480s (tối đa 2 luồng); `> 120 phút` → 600s và mặc định **1 luồng**.
- **Tiết kiệm băng thông & I/O:** hạ upload audio xuống `-ac 1 -ar 16000 -b:a 32k` và chỉ tách MP3 đúng 1 lần cho mỗi đoạn, tái sử dụng qua mọi lần retry.
- **Always-On Checkpoint + `manifest.json`:** luôn bật `Session` kể cả khi `studio=None`; khóa danh sách chunk khi Resume; cache cả đoạn không có thoại (`verified_empty: true`); bỏ double-call thừa khi đang `recovering`.
- **`SttGate v2` (AIMD):** hạ ngay `active_limit` từ 2 → 1 ở lần 429 đầu tiên; backoff mở rộng `(30, 60, 120, 240, 420)` tôn trọng `Retry-After`; sleep chia bước `0.25s` hỗ trợ Hủy tức thì; lưu cooldown bền vững ra `DATA_DIR/.stt_gate_state.json`; hàng đợi kéo lazy theo `gate.active_limit`.
- **HTTP 429 JSON có cấu trúc (`STT_RATE_LIMIT_PAUSED`):** trả rõ `saved_chunks`, `total_chunks`, `failed_chunk`, `retry_after_sec`, `resume_at_iso`, `resumable=true`.

## 2. Tự động liên kết Hardsub → Blur → Phụ đề (`backend/layout_linker.py`)
- Tự động loại bỏ box ngoại lai (watermark tĩnh > 40% thời lượng và box tiêu đề lạc băng dọc), tính biên `p02–p98` + `pad_x 1.5%`, `pad_y 1.2%`.
- **Dynamic Multi-Segment Blur (mặc định):** phát hiện điểm đổi vị trí dọc 1D trên `y_center` (`|Δ| ≥ 3%`, kéo dài `≥ 5` câu) → tạo nhiều vùng `blur_regions` có `start_ms/end_ms` liền mạch; có tùy chọn **Unified Band** (1 dải gộp).
- **Đồng bộ Phụ đề & Sigma:** căn `posX/posY` đúng tâm vùng blur, kẹp `fontSize` trong `3.2–3.8%` chiều cao khung, tự tính `sigma` trong `18–28`.
- **Mode Audio** cũng hỗ trợ `auto_layout` qua `hardsub_detector` mà không cần chạy OCR.

## 3. Hậu xử lý & Giao diện (`frontend/index.html`, `frontend/app.js`, `frontend/i18n.js`, `frontend/styles.css`)
- Lọc rác (< 250ms, ký tự lặp, chỉ dấu câu), ép mốc thời gian không chồng lấn, xuất QA report (khoảng trống dài nghi rớt lời, câu > 25 ký tự/giây).
- Nút chọn nhanh Mode (`ASR` / `OCR`), checkbox Tự động đặt Blur & Phụ đề, chọn `Dynamic` / `Unified`, thẻ tạm dừng 429 có nút **Tiếp tục tách nốt (1 luồng)** & chuyển nhanh sang **Hardsub OCR**, khóa liên kết **Blur ↔ Phụ đề**, đầy đủ song ngữ VI / EN.
