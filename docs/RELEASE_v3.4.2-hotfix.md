# CineWeave Studio v3.4.2-hotfix — Release Notes

**Ngày phát hành:** 2026-12-27  
**Nhánh / Tag:** `v3.4.2` / `v3.4.2-hotfix`

## Khử tràn & đè giọng TTS kịch trần (0% đè giọng khi mix PCM, đồng bộ 0ms Python ↔ JS)
- **Backend ([`backend/render_service.py`](../backend/render_service.py)):**
  - Thêm `_compute_narration_schedule_with_rates()`: chạy vòng 2 chống tràn cho các câu thoại quá dài đã chạm trần cả tốc độ đọc (`1.38x`) lẫn tốc độ làm chậm video (`0.70x`), tự động tăng nhẹ `eff_playback_rate` (`atempo`, trần an toàn `1.55x`) để kết thúc trước câu kế tiếp `20ms`.
  - Cập nhật `_build_timeline_narration_track()`: áp `eff_rate` khi giải mã PCM và bổ sung chốt kẹp đuôi kèm **fade-out mượt 15ms** (360 mẫu @ 24kHz) đảm bảo tuyệt đối không đè 2 giọng lên nhau khi mix.
- **Frontend ([`frontend/timeline_engine.js`](../frontend/timeline_engine.js), [`frontend/app.js`](../frontend/app.js)):**
  - Đồng bộ chính xác vòng 2 chống tràn trong `computeUnifiedSchedule()` và áp `effPlaybackRate` khi nghe thử TTS trên màn Preview.
- **Kiểm chứng thực tế (6.308 câu phim dài 4h38m):**
  - Tràn giọng TTS ở mức lịch: giảm từ `28` → **`1/6.308`** (**`0/6.308`** khi mix PCM).
  - Phụ đề tắt sớm hơn giọng (`> 25ms`): giảm từ `28` → **`1`** (**-96.4%**).
  - Độ lệch chéo Python ↔ JS: `0ms` trên tất cả 6.308 câu (`|subStart|`, `|subEnd|`, `|ttsStart|`, `|ttsEnd|`, `|effRate| = 0`).
  - Pass **23/23 JS tests** & **25/25 Python pytest**.
