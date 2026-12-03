# KẾ HOẠCH NÂNG CẤP CINEWEAVE STUDIO v1.3
**Chủ đề:** Kho Tri Thức Dịch Thuật (Translation Memory) · Hybrid Local AI / Gemini Cascade · Đồng bộ `knowledge-latest` trên GitHub Releases · GPU NVENC Export  
**Ngày lập kế hoạch:** 2026-11-26  
**Tuân thủ bắt buộc:** Điều 1, Điều 5, Điều 9 (<10.5 GB VRAM), Điều 12 & Điều 13 (`D:\AI Local\MASTER_SYSTEM_RULES.md`)

---

## 1. Mục tiêu kiến trúc cho video dài 20–30 tiếng (~45,000–51,000 câu)
1. Giảm tối đa phụ thuộc và chi phí quota Gemini API bằng **Kho Tri Thức tự học (Watch & Learn)** kết hợp **Local AI (RTX 4070 Super)**.
2. Đạt tốc độ tra cứu câu đã học **< 0.5 ms/câu**; câu mới chạy mượt theo mô hình **Hybrid Cascade 3 tầng**.
3. Lưu trữ & đồng bộ toàn bộ Kho Tri Thức bằng **1 file `knowledge_pack.zip` duy nhất** trên **GitHub Releases (`knowledge-latest`, giới hạn 2 GB/file)** mà giữ nguyên mã nguồn Git **< 50 MB**.
4. Tăng tốc xuất video dài nhờ **GPU NVENC (`h264_nvenc`)**.

---

## 2. Chi tiết 4 phần cần triển khai ở lần làm việc tiếp theo

### Phần A — Kho Tri Thức SQLite (`backend/knowledge_tm.py` + `D:\AI Local\knowledge\translation_memory.db`)
- **Schema SQLite:**
  - Bảng `tm_entries`: `(id, zh_hash, source_text, translated_text, style_profile, quality_score, source_engine, hit_count, updated_at)` với `UNIQUE(zh_hash, style_profile)` và Index trên `zh_hash`.
  - Bảng `tm_terms`: `(zh_term, vi_term, style_profile, updated_at)` hỗ trợ đồng bộ kèm từ vựng chuẩn đã xác thực.
- **Chức năng cốt lõi:**
  - `lookup_batch(cues, style_profile)`: trả về ngay các câu khớp chính xác (`Exact Match` sau khi chuẩn hóa khoảng trắng/dấu câu) trong `< 0.5 ms`.
  - `save_batch(cues, style_profile, source_engine, quality_score)`: tự động lưu ngược mọi câu đã dịch chuẩn (từ Gemini hoặc người dùng sửa tay trên UI) vào SQLite.
  - `merge_from_sqlite(other_db_path)`: trộn cặp câu mới từ file `.db` khác (chống ghi đè mất dữ liệu khi đồng bộ nhiều máy).

### Phần B — Bộ Điều Phối Hybrid 3 Tầng (`backend/gemini_service.py` + `backend/local_llm_service.py`)
1. **Tầng 1 — Kho Tri Thức (`< 1 ms`, 0 GPU, 0 API):**
   - Trước khi gửi lên AI, lọc qua `knowledge_tm.lookup_batch(...)`. Câu nào đã có trong kho → điền thẳng ngay lập tức.
2. **Tầng 2 — Hybrid Router (`Local AI` + `5–10 Gemini API Keys`):**
   - **Luồng Local AI (Ollama `http://127.0.0.1:11434`, `qwen2.5:14b` hoặc `qwen2.5:7b` < 10.5 GB VRAM):**
     - Dịch các câu mạch thông thường theo `batch_size = 25–30` câu, kèm 3–5 ví dụ mẫu động lấy từ Kho TM đúng `style_profile` (*Hà Nhân* / *Hàn Bối Tháp*).
   - **Luồng Gemini API (xoay vòng 5–10 key):**
     - Chỉ xử lý **những câu khó / nghi ngờ lỗi ASR / câu Local AI trả về bị sót chữ Hán hoặc sai format** (hoặc khi người dùng chọn chế độ ưu tiên Gemini chất lượng cao).
3. **Tầng 3 — Watch & Learn:**
   - Toàn bộ câu dịch thành công từ Gemini và câu người dùng chỉnh sửa trực tiếp trong danh sách đều tự động ghi vào `translation_memory.db`.

### Phần C — Đồng bộ `knowledge_pack.zip` lên GitHub Releases (`backend/knowledge_sync.py` + UI Tab `Cấu Hình & Xuất`)
- Cập nhật `.gitignore` (cả root & `cineweave_studio`): loại trừ `*.db`, `knowledge_pack.zip`, `data/knowledge/`.
- Viết module `knowledge_sync.py` tuân thủ **Điều 13**:
  - **Pull (`⬇️ Tải Kho Tri Thức`):** Tải `knowledge_pack.zip` từ `https://github.com/ryo-nhatphong/lieunhuyen/releases/download/knowledge-latest/knowledge_pack.zip`, giải nén và `merge_from_sqlite` vào máy.
  - **Sync Push (`☁️ Đồng Bộ Lên Kho`):**
    1. Tải bản `knowledge_pack.zip` hiện có trên `knowledge-latest` về giải nén tạm và `merge` vào SQLite local.
    2. Nén lại thành `knowledge_pack.zip` mới nhất.
    3. Dùng GitHub Releases API xóa asset `knowledge_pack.zip` cũ trên tag `knowledge-latest` và upload file mới thay thế.

### Phần D — Tăng tốc Xuất Video 30 tiếng bằng GPU NVENC (`backend/render_service.py`)
- Thêm tùy chọn hoặc tự động phát hiện `h264_nvenc` (RTX 4070 Super) khi render `CRF 16` / `CQ 18` có phụ đề & Blur → tăng tốc gấp 5–8 lần so với CPU `libx264`.

---

## 3. Checklist kiểm thử khi triển khai v1.3
- [ ] Benchmark tốc độ `knowledge_tm.py` với 100,000 câu giả lập (`lookup < 50ms`).
- [ ] Test **Hybrid 3 Tầng** trên đoạn 1 phút + kiểm tra ngưỡng `< 10.5 GB VRAM` với `ollama ps`.
- [ ] Test vòng lặp **Pull → Learn → Merge → Replace Push** lên tag `knowledge-latest` trên GitHub Releases.
- [ ] Test xuất video bằng `h264_nvenc` + kiểm tra `check_env.py` đạt 100%.
- [ ] Phát hành tag `v1.3` theo đúng **Điều 12** (`< 50 MB` source-only).
