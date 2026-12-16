# CineWeave Studio v2.2.1 · 2026-12-16

Bản cập nhật dựng trên `v2.2` (`865f4c9`).

* **Nâng tỷ lệ Hybrid Song Song lên 50/50 + Work-Stealing:** API xong phần của mình trước sẽ tự giành phần Dễ chưa chạy của Local.
* **Local tự động cứu hộ khi API chạm Quota 429 (`local_takeover_on_quota=True`):** Tự hốt nốt phần còn lại theo lô 15 câu để tập phim hoàn tất 100% thay vì treo dở.
* **Giữ kho `translation_memory.db` sạch 100%:** Chỉ lưu bản dịch từ DeepSeek và Gemini (không ghi nháp Local).
