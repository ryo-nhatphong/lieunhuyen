# CineWeave Studio v2.2.3 · 2026-12-16

Bản phát hành mới nhất dòng `v2.2` (dựng độc lập trên `v2.1-hotfix2` → `v2.2` → `v2.2.1` → `v2.2.2` → `v2.2.3`).

* **Tách riêng 2 thư mục mặc định `Temp` và `Exports`:** `E:\Trash\CineWeave_Temp\<app>` & `E:\Trash\CineWeave_Exports` trên máy có `E:\Trash`, hoặc `<thư_mục_clone>\temp` & `<thư_mục_clone>\exports` khi clone sang máy mới; xuất theo mẫu `<YYYYMMDD_HHMMSS>_<tên_phim>\<tên_phim>.mp4`.
* **Đa luồng 5 luồng song song cho Gemini + Xào bài API key (`shuffled-deck`):**
  * **✨ Gemini Full API (mặc định — ưu tiên #1):** chạy song song tối đa **5 luồng** (`min(5, số key)`).
  * **⚡ Gemini Hybrid Song Song 50/50 (tùy chọn, xếp cuối):** **5 luồng Gemini + 1 luồng Local `qwen3.5:9b`** (mồi API lượt đầu, CPU phân loại Khó/Dễ, khóa cứng JSON, tra động `VietPhrase.txt` + 35 danh xưng `.db`, đẩy nhân vật mới sang API, gộp lô đẩy ngược `escalated_buf`, và Local tự gánh nốt khi API chạm Quota 429).
  * **🐋 DeepSeek (Full & Hybrid):** giữ cứng **1 luồng đơn** làm phương án dự phòng gấp + cảnh báo giờ cao điểm x2 token (`T2–T6: 08:00–11:00 & 13:00–17:00` giờ VN).
* **Kho chính `translation_memory.db` sạch:** Chỉ lưu bản dịch từ DeepSeek và Gemini (không ghi nháp Local).

Kiểm chứng: `py_compile`, stress test thực 1.241 câu Dễ *Linh Hoa* (96.78% pass gate), chạy thực tế trọn tập 4h41p (4.955/4.955 câu, 0 sót chữ Hán), và E2E đa luồng 216 câu xác nhận `gemini max_threads=5`, `hybrid max_api_threads=5`, `deepseek max_threads=1`.
