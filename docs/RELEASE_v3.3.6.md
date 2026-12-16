# CineWeave Studio v3.3.6 · 2026-12-16

Bản phát hành mới nhất dòng `v3.3`, dựng trên `v3.3.5` (`ac70c6c`), giữ toàn bộ giao diện mới của `v3.3.3` và gộp luôn bản vá mốc thời gian rà tên (`start_ms`/`end_ms`) từ `Production-345`.

* **Đa luồng 5 luồng song song cho Gemini (bỏ chế độ đơn luồng cũ khi có nhiều key):**
  * **✨ Gemini Full API (mặc định):** chạy song song tối đa **5 luồng** (`min(5, số key)`) kết hợp cơ chế xào bài API key (`shuffled-deck`).
  * **⚡ Gemini Hybrid (tùy chọn):** chạy **5 luồng Gemini + 1 luồng Local `qwen3.5:9b`** (Work-Stealing + Local tự gánh nốt khi API chạm Quota).
* **Giữ cứng đơn luồng (`1` luồng) cho DeepSeek:** Dành riêng làm phương án dự phòng gấp khi cạn quota Gemini, giữ mạch ngữ cảnh liền kề 100% và kèm cảnh báo giờ cao điểm x2 token (`T2–T6: 08:00–11:00 & 13:00–17:00` giờ VN).
* **Đồng bộ bản vá `Production-345` (`backend/main.py`):** Bổ sung `start_ms` và `end_ms` trong danh sách câu cần rà tên (`affected`).

Gói phát hành không chứa két khóa, cookie hay cấu hình cá nhân. Kiểm chứng: `py_compile` + E2E đa luồng 216 câu xác nhận `gemini max_threads=5`, `hybrid max_api_threads=5`, `deepseek max_threads=1`.
