# CineWeave Studio v3.4.1-hotfix — Release Notes

**Ngày phát hành:** 2026-12-25 (Hotfix cho `v3.4.1`)

## Các lỗi đã khắc phục & tối ưu từ chạy thực tế phim dài 7h25m (6.699 câu)

1. **Tắt mặc định khung nền đen của phụ đề (`backend/render_service.py`, `backend/hardsub_detector.py`, `backend/layout_linker.py`, `backend/demo_generator.py`):**
   - Đặt mặc định `bg_enabled=False`, `bg_opacity=0.0` ở cả ASS lẫn Pillow renderer để phụ đề xuất ra chỉ có chữ + viền đen sắc nét (chỉ vẽ nền đen khi người dùng chủ động bật).
2. **Sửa lỗi timeout khi xuất phim siêu dài 6–10 tiếng (`backend/render_service.py`):**
   - Tự động tính timeout trộn âm thanh theo độ dài phim (`max(900, int(total_dur_sec * 0.25))`).
   - Nâng timeout giải mã PCM (`900s`), encode chương (`900s`) và mux `+faststart` cuối (`1200s`).
3. **Chặn bản dịch rỗng/dấu câu `"..."` trên câu thoại thật (`backend/gemini_service.py`):**
   - Trong `_parse_gemini_json_output`, tự động loại bỏ các bản dịch chỉ chứa dấu câu (`"..."`, `"…"`, `"---"`) khi câu nguồn có `≥ 2` ký tự thoại để hệ thống tự dịch lại thay vì bỏ sót khi chạy TTS.
4. **Tối ưu chống 429 & sửa import độc lập (`backend/subtitle_engine.py`):**
   - Mở trần `SttGate` interval từ `20s → 45s` để giảm request 429 lặp lại trên phim dài 40+ phân đoạn.
   - Đưa `backend.config` lên trước `capcut_tts_api` để import độc lập `backend.subtitle_engine` không bị `ModuleNotFoundError`.
5. **Chống phình dung lượng khi chuẩn hóa tập lệch độ phân giải (`backend/video_merge.py`):**
   - Điều chỉnh `-crf 18 → 20` (preset `veryfast`) khi đồng bộ tập 480p/720p lên 1080p, giảm ~35% dung lượng tệp trung gian mà vẫn giữ độ nét.
