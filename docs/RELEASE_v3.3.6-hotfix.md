# Ghi chú phát hành — CineWeave Studio v3.3.6-hotfix

- **Phiên bản:** `v3.3.6-hotfix` (dựng từ `v3.3.6`, nhánh & tag độc lập `v3.3.6-hotfix`)
- **Ngày phát hành:** 2026-12-19

## Khắc phục trọng tâm (Hotfix)
1. **Sửa lỗi rate limit `ret=3100` / HTTP `429` khi lồng tiếng CapCut đa luồng (6 luồng):**
   - Bổ sung [backend/capcut_tts_native.py](../backend/capcut_tts_native.py) sử dụng **Multi-Cue SSML Batching** (`20 câu / 1 request`, `need_merge_voice: False`) trên `common_task` v3 — giảm **20 lần** số lượt gọi API tới CapCut (`1 create + 1 query` cho 20 file MP3 riêng biệt).
   - **Xoay `device_id` / `iid` / `tdid` 20 chữ số mới** cho mỗi batch (và khi retry lỗi `3100/429` ở câu đơn trong `CapCutService.generate_tts_file`), tránh bị CapCut khóa theo thiết bị cố định.
   - **Tự chia đôi đệ quy (`20 → 10+10 → 5+5 → 1`)** nếu một batch trả thiếu artifact hoặc gặp lỗi ký tự đặc biệt; tự nghỉ ngắn + xoay `device_id` rồi chạy tiếp khi chạm `3100/429`, không làm sập batch.
   - Tải và chuẩn hóa WAV `24kHz` (`trim_silence=True, normalize=True`) song song **6 luồng cục bộ** kèm deduplication câu trùng và lưu `project.json` sau mỗi batch 20 câu.
   - Giữ 100% tương thích ngược với luồng `TTSWorkerPool` và `Global Pacing Engine` sẵn có.

## Bằng chứng kiểm chứng
- Kiểm chứng thực tế trên phim dài **Huyết Hải Phần 3 (3.835 câu)**: sinh mới **3.361 câu**, **`failed = 0`**, tốc độ trung bình **~85 câu/phút** (hoàn tất trong ~39 phút, 100% giọng CapCut native `BV074_streaming`).
- Kiểm chứng mức L trên nhánh `v3.3.6-hotfix`: `check_env.py` + `tests/test_tts_multicue.py` + toàn bộ bộ `unittest discover -s tests`.
