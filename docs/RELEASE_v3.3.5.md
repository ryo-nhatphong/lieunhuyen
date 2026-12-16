# CineWeave Studio v3.3.5 · 2026-12-16

Bản cập nhật độc lập dựng trên `v3.3.4` (`6c050b6`), bổ sung động cơ dịch Hybrid Song Song 50/50 tùy chọn và chuẩn hóa giao diện chọn Engine dịch.

* **Ưu tiên Engine dịch & mặc định Full Gemini API (`frontend/index.html`, `frontend/app.js`, `backend/main.py`):**
  * Mặc định luôn là **✨ Gemini API (`gemini`)** — ưu tiên #1.
  * Thứ tự lựa chọn: **Gemini API (#1) → DeepSeek API → Hybrid Song Song 50/50 (tùy chọn, xếp cuối)**.
* **Cảnh báo giờ cao điểm DeepSeek x2 token:** Tự kiểm tra giờ UTC/VN khi chọn DeepSeek; hiện cảnh báo đỏ trong khung giờ cao điểm chính thức **T2–T6: `08:00–11:00` & `13:00–17:00` giờ VN** (`01:00–04:00` & `06:00–10:00` UTC), và báo giờ thấp điểm giảm 50% ở các khung còn lại (trưa `11:00–13:00`, tối/đêm `17:00–08:00`, T7–CN).
* **Động cơ Hybrid Song Song 50/50 tùy chọn (`backend/hybrid_router.py`, `backend/local_llm_service.py`, `backend/gemini_service.py`):**
  * Mồi lượt đầu bằng API để chốt văn phong/xưng hô, sau đó CPU phân loại Khó/Dễ (~25ms/3.600 câu), chạy song song Local (`qwen3.5:9b`, khóa cứng JSON theo ID + tra động `VietPhrase.txt` + 35 danh xưng từ `.db` + 1-shot micro-retry) với API + Work-Stealing + tự đẩy nhân vật mới chưa khóa sang API + Local tự gánh nốt khi API chạm Quota 429.
  * Kho chính `translation_memory.db` chỉ lưu bản dịch từ DeepSeek và Gemini (không ghi nháp Local).
* **Xào bài API Key (`_pick_key`):** Xoay vòng ngẫu nhiên không lặp liên tiếp trên toàn bộ danh sách khóa API (`shuffled-deck` có khóa luồng).

Kiểm chứng: `py_compile` + kiểm thử E2E `TranslatePayload().mode == "gemini"` và `GeminiService.translate_cues(mode="hybrid")` đạt 90/90 câu.
