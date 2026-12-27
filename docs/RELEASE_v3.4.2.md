# CineWeave Studio v3.4.2 — Release Notes & Quy Trình Chuẩn Hóa Phim Dài

**Ngày phát hành:** 2026-12-27  
**Nhánh / Tag:** `v3.4.2`

## Gói Windows x64

[Tải CineWeave Studio 3.4.2](https://raw.githubusercontent.com/ryo-nhatphong/lieunhuyen/refs/heads/release-assets/v3.4.2/CineWeave-Studio-3.4.2-win-x64.zip) · [Mã SHA-256 của gói ZIP](https://raw.githubusercontent.com/ryo-nhatphong/lieunhuyen/refs/heads/release-assets/v3.4.2/CineWeave-Studio-3.4.2-win-x64.zip.sha256)

Giải nén vào thư mục mới và chạy `Cai_Dat_Tat_Ca.bat` khi có Internet. Gói này đã cập nhật hướng dẫn, khôi phục kho khóa đã mã hóa từ tag gốc v3.4.2 và biên dịch lại launcher 3.4.2.0 bằng Mono. Launcher chưa ký số và chưa được chạy thử trên Windows. Mục **Source code** của GitHub vẫn trỏ tới tag gốc với launcher cũ.

**Kiểm tra lại trên Linux** — 11/11 mô-đun và 23/23 kiểm thử JavaScript đạt. Python có 239 ca đạt, 1 bỏ qua và 4 lỗi cũng tái hiện trên bản gốc. Ba ca kiểm tra xuất video khi thiếu giọng đọc và một ca kiểm tra OCR tại ranh giới đoạn sau khi FFmpeg thử lại. Hãy kiểm tra đủ giọng đọc và rà soát phụ đề trước khi xuất phim dài.

---

## 1. Hardsub OCR v4.4 — Chuẩn Xác & Ổn Định Cho Phim Dài (`backend/hardsub_ocr.py`, `backend/hardsub_detector.py`, `backend/srt_refiner.py`)

- **OCR-Calibrated Baseline Band Lock:**
  - Tăng số mẫu quét Auto-ROI lên `24` điểm cho video dài (`>= 15 phút`).
  - Tự động hiệu chuẩn vùng quét bằng chính OCR (`_calibrate_roi_with_ocr`) để khóa dải Y theo đúng baseline thoại tiếng Trung (`9%–14%` cho phụ đề 1 dòng, `10%–18.5%` cho 2 dòng), xử lý được cả trường hợp nhiều tập ghép có lệch nhẹ tọa độ Y và tự loại bỏ bảng trạng thái / khung nhiệm vụ / UI hệ thống phía trên.
- **Chống tách vụn khi nền động & phân biệt rõ câu mọc thêm chữ:**
  - Tái sử dụng `eroded`/`dilated` trong `compute_stroke_features()` (cả nhánh `cv2` và thuần NumPy).
  - Nâng cấp `_mask_similarity()` kết hợp **area-ratio growth guard (`< 0.55`)**, **containment × độ ổn định độ sáng**, và **persistent-core recall × luma** → giảm mạnh event nhiễu `≤ 600ms` (kiểm chứng thực tế trên phim 4h38m: từ `29–66` xuống còn `2–3` event/phút).
  - Lưu sẵn `alt_frames[:2]` theo độ thuần khiết nét chữ cho mỗi event.
- **Cứu nét chữ độ tin cậy thấp & Giới hạn chiều cao canvas:**
  - `_create_rapid_ocr()` tự truyền cấu hình tối ưu cho phụ đề ngang (`use_angle_cls=False`, `det_limit_side_len=1280`, `det_db_box_thresh=0.45`, `det_db_unclip_ratio=1.8`).
  - `ocr_events_concat_batch()` giới hạn `max_canvas_height=1080` (`batch_size=6`, `min_text_height=28`) và tự động thử lại từng event khi confidence thấp (`retry_low_conf=True`, ngưỡng `0.82`) bằng `best_frame` → `alt_frames[:2]` → tăng tương phản (`_enhance_strip_contrast`).
- **Lọc Watermark & UI mức Box (`filter_boxes_and_rebuild_text`):**
  - Pass A: loại bỏ các box watermark tĩnh tồn tại lặp lại ở cùng vị trí (`> 25%` và `>= 6` câu) kể cả khi nằm chung frame với thoại.
  - Pass B: loại box rác thuần số/ASCII, box ngoại lai nhỏ lệch baseline và nhãn góc màn hình; gom lại dòng chuẩn xác.
- **Hậu xử lý & An toàn ghép đoạn:**
  - Vá bộ lỗi chính tả chữ Hán gần nét phổ biến (`己经→已经`, `自已→自己`, `什幺→什么`, `没冇→没有`, `这祥→这样`, `那祥→那样`, `时侯→时候`, `知通→知道`, `户体→尸体`, `允换→兑换`, ...), xóa dấu ngoặc lẻ (`_strip_unmatched_brackets`).
  - Gộp đoạn fade-in/out (chứa nhau `≥ 40%`, `gap ≤ 450ms`) nhưng bảo vệ câu cảm thán ngắn (`len ≤ 2`, `gap > 700ms`).
  - Pipe FFmpeg có luồng đọc `stderr` nền chống deadlock, kiểm mã thoát khi EOF, tự fallback `accurate_seek=True` khi lỗi; chia chunk có `chunk_overlap_sec=1.5` kèm quy tắc sở hữu mốc giữa (deterministic midpoint seam) và đánh dấu `"algo_version": "v4.4"` trong manifest.

---

## 2. Pacing Engine v3.4.3 & Đồng Bộ 3 Chiều: Video ↔ Phụ Đề ↔ Giọng Đọc (`backend/pacing_engine.py`, `backend/render_service.py`)

- **Gom đoạn làm chậm 2 nhánh (`_coalesce_slow_intervals`):**
  - Nâng `coalesce_gap_ms` từ `900ms` → **`2200ms`**, xóa sạch các đoạn `1.0x` ngắn kẹp giữa 2 đoạn chậm (kiểm chứng trên 6.308 câu: số phân đoạn giảm **31%** từ `1.957 → 1.351`, số chương giảm `245 → 169`, khoảng `1.0x < 2s` giảm từ `152 → 1`).
  - **Nhánh 1 (`|spd1 - spd2| ≤ 0.08`):** gộp thành 1 đoạn mượt với trọng số thiên về tốc độ chậm hơn (`0.45 * avg + 0.55 * strictest`), lượng tử hóa bước `0.02`.
  - **Nhánh 2 (`|spd1 - spd2| > 0.08`):** kéo 2 đầu đoạn chậm gặp nhau đúng trung điểm khoảng hở — triệt tiêu giật hình `1.0x` mà không làm loãng mức làm chậm của từng đoạn.
- **Dự phòng `+65ms` MP3 Encoder Padding (`mp3_padding_ms=65`):**
  - Giảm tỷ lệ ripple dây chuyền trên phim thực tế 6.308 câu từ **82.6%** xuống còn **9.5%**, giữ tốc độ đọc tự nhiên (`base_speed=1.08`, `balance_threshold=1.18`, `soft_cap=1.28`, `hard_cap=1.38`).
- **Khóa đồng bộ 3 chiều (`_compute_narration_schedule` + `_sync_render_cues_with_narration`):**
  - Một nguồn chân lý duy nhất cho lịch đọc giọng thuyết minh và phụ đề burn-in: `start_ms` phụ đề khóa trùng tuyệt đối (**0ms lệch**) với thời điểm giọng đọc bắt đầu, `end_ms` kéo đủ bao trọn giọng đọc (kẹp cách câu kế tiếp tối thiểu `20ms`, không chồng lấn).

---

## 3. Chống Trôi A/V Tích Lũy Đa Chương & Tăng Tốc Render Phim Dài (`backend/render_service.py`, `backend/video_merge.py`)

- **Chống trôi A/V tuyệt đối qua hàng trăm chương (`_compute_chapter_frame_budgets`):**
  - Tính ngân sách frame tích lũy theo mốc tuyệt đối (`round(end_sec * fps) - round(start_sec * fps)`) kết hợp `setpts/fps/tpad` và chapter cache hash v4 → loại bỏ hoàn toàn hiện tượng trôi dần `-2.4s` trên phim 4–5 tiếng.
  - Gỡ `-shortest` khi mux kèm audio đã mix (`has_mixed_audio`) tránh mất frame cuối.
- **Tăng tốc Render & Ghép Video:**
  - Hỗ trợ encode song song nhiều phân đoạn CPU (chia `-threads` hợp lý) và tùy chọn `fast_long_film` (`libx264`, `preset=faster`, `crf=18`) rút ngắn đáng kể thời gian xuất phim 4–8 tiếng.
  - **Ghép video thông minh (`video_merge.py`):** cho phép dung sai `|Δfps| ≤ 1.0` để ghép `-c copy` tức thì, chỉ re-encode các phần thực sự khác độ phân giải hoặc tần số lấy mẫu âm thanh.

---

## 4. Preview & Multi-Track Timeline Engine v4.4 (`frontend/timeline_engine.js`, `frontend/app.js`, `frontend/subtitle_preview_canvas.js`)

- **Đồng bộ 0ms tuyệt đối giữa Backend Python & Frontend JS:**
  - Tách lõi toán học thuần vào `frontend/timeline_engine.js` (UMD, không phụ thuộc DOM), sử dụng `_roundHalfToEven` khớp chuẩn `round()` của Python → kiểm chứng chéo trên **6.308 câu / 1.351 đoạn pacing** cho độ lệch tối đa **`0ms`** ở cả 4 mốc `subStart`, `subEnd`, `ttsStart`, `ttsEnd`.
- **Hiệu năng mượt 60 FPS cho phim 6.000+ câu:**
  - Tra cứu nhị phân `O(log S)` / `O(log N)` cho map thời gian, tìm câu đang phát và virtualize thanh timeline (`O(log N + K)` với 1 listener `contextmenu` ủy quyền).
  - Vòng lặp `requestAnimationFrame` (`startPlaybackRaf`) đồng bộ Video, BGM, TTS (có preload audio câu kế tiếp + bảo vệ `loadedmetadata` tránh `InvalidStateError`), phụ đề Canvas (skip vẽ lại khi dirty-key không đổi) và nhiều vùng Blur đồng thời (`.blur-box-overlay-secondary`).
- **Tương tác biên tập chính xác:**
  - Khắc phục hoàn toàn lỗi `seekToMs`, hỗ trợ zoom giữ tâm playhead, kéo/cắt câu 1:1 trực tiếp xuyên qua vùng làm chậm (`computePacedDragUpdate`) có hít nam châm (snap playhead & mép câu kề), và phím mũi tên `←/→` (`±100ms`, giữ `Shift` `±1000ms`).

---

## 5. Series Glossary, An Toàn Tiến Trình & Quy Trình Sản Xuất Chuẩn Hóa (`backend/gemini_service.py`, `backend/main.py`)

- **Series Glossary & Auto-Check Tên trước khi dịch:**
  - Lưu bảng thuật ngữ/tên nhân vật dùng chung theo Series để các phần sau tự kế thừa toàn bộ tên từ các phần trước.
  - Tự quét tên xuất hiện nhiều lần và gom biến thể lệch 1 chữ do OCR để chuẩn hóa Hán-Việt đồng nhất trước khi dịch.
- **Khóa an toàn chống chạy trùng & chống xuất thiếu giọng:**
  - File-lock theo `project_id` chống `409 Conflict` khi có tiến trình nền ghi đồng thời `project.json`.
  - Chặn bước Render mặc định nếu `voiced < total_cues` (bắt buộc 100% TTS trừ khi bật cờ bỏ qua).

### Quy Trình 6 Bước Chuẩn Hóa Cho Phim Dài (v3.4.2)
1. **Tải & Ghép Video:** Tải các tập → ghép `-c copy` thông minh (dung sai `|Δfps| ≤ 1.0`).
2. **Tách SRT:** Chọn **Hardsub OCR v4.4** (ưu tiên phim có phụ đề cứng, 100% offline không 429) hoặc **Audio ASR v2** (có checkpoint & `SttGate v2` chống 429).
3. **Kiểm Lỗi & Đồng Bộ Tên:** Kiểm lỗi lặp đầu/cuối, chuẩn hóa biến thể OCR và nạp **Series Glossary** trước khi dịch.
4. **Dịch AI:** Dịch theo ngữ cảnh Story Bible + Series Glossary (Gemini / DeepSeek).
5. **Lồng Tiếng TTS (100%):** Chạy TTS an toàn với file-lock, kiểm tra đủ 100% câu có giọng trước khi chuyển bước.
6. **Preview & Xuất Thành Phẩm:** Kiểm tra khớp 3 chiều trên Timeline 60 FPS → Render song song chống trôi A/V (`fast_long_film` cho phim dài).

---

## 6. Kết quả kiểm thử được ghi nhận khi phát hành lần đầu
- **Backend Python (`pytest`):** Pass toàn bộ 9 bộ test (`test_hardsub_ocr_v43.py`, `test_v342_upgrades.py`, `test_layout_linker.py`, `test_stt_rate_limit_v43.py`, `test_qa_pacing_drift.py`, `test_qa33_audit.py`, `test_video_merge.py`, `test_qa_chapter_timestamps.py`, `test_qa_cpu_only.py` — **50/50 PASSED**).
- **Frontend JS (`node --test`):** Pass toàn bộ 7 bộ test (`test_timeline_engine.js`, `test_qa_timeline_close.js`, `test_qa_timeline_switch.js`, `test_qa_editor_image.js`, `test_qa_editor_selection.js`, `test_tab_store.js`, `test_tm_context_ui.js` — **23/23 PASSED**).
- **Kiểm chứng chéo Python ↔ JS trên dữ liệu thực tế (6.308 câu):** `Max diff = 0ms` trên tất cả mốc phụ đề và giọng đọc.
