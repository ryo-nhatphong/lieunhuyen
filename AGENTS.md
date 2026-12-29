# AGENTS.md — Luật Bắt Buộc Cho Mọi AI Agent Trong Dự Án CineWeave Studio (Standalone v3.4.3)

> **Tài liệu này đi kèm trực tiếp trong repo CineWeave Studio** — tự có hiệu lực trên **mọi máy tính** khi clone từ GitHub, không phụ thuộc cấu hình riêng của máy nào.  
> **Đọc đầy đủ quy trình 6 bước + payload API tại:** [`docs/GUIDELINE_A_TO_Z.md`](docs/GUIDELINE_A_TO_Z.md)

---

## 1. LUẬT SẮT KHI LÀM VIDEO (ÁP DỤNG CHO CODEX · CLAUDE CODE · ANTIGRAVITY · GEMINI CLI · CURSOR · LOCAL AI)

1. **CẤM tự viết script ngoài thay thế CineWeave:**
   - CineWeave Studio (`http://127.0.0.1:8765`) đã có sẵn toàn bộ hệ thống: tải & ghép video (Bilibili/Hongguo/URL/file), tách SRT (Hardsub OCR offline v4.4 & Audio ASR v2 chống 429), tự đặt Blur & Phụ đề, rà tên nhân vật & Series Glossary, dịch AI theo ngữ cảnh, lồng tiếng SAMI Hybrid TTS 100%, và xuất MP4 chống trôi A/V.
   - **KHÔNG** tự gọi `ffmpeg`, `yt-dlp`, `whisper`, `rapidocr` hay tự viết script dịch/TTS rời để làm lại các bước mà CineWeave đã có sẵn nút và REST API.
2. **CHỈ chạy đúng chuỗi 6 bước A → Z:**
   - Gọi `GET http://127.0.0.1:8765/api/guideline?project_id=<id>` (hoặc mở nút **`📋 Guideline A–Z`** trên giao diện) để biết chính xác bước kế tiếp (`next_step`) và API tương ứng.
   - Kiểm tra điều kiện đạt (Gate) của từng bước trước khi sang bước sau; **không nhảy bước**, không xuất video khi chưa đủ 100% giọng TTS (trừ khi người dùng bật cờ bỏ qua).
3. **Cấu hình phần cứng 5 nấc (`hardware_profile`):**
   - **Mặc định luôn giữ `auto` (Mặc định – An toàn):** CineWeave tự quét CPU/RAM/GPU/VRAM và tự chọn nấc tiệm cận nhanh nhất mà máy gánh an toàn:
     - `low` (Thấp · Chống đơ): `≤ GTX 1660S` / iGPU / ≤ 8 luồng
     - `mid` (Trung · Cân bằng): `RTX 2060 / 2060S` → `RTX 4060 / 4060 Ti`
     - `mid_high` (Trung Cao · Nhanh ổn định): `RTX 4070 / 4070S / 4070 Ti`
     - `high` (Cao · Hiệu năng mạnh): từ **`RTX 5070 Ti` trở lên** (`5070 Ti / 5080 / 4080 / 4090`)
     - `ultra` (Siêu Cao · Không giới hạn): **`RTX 5090`** (≥ 28 GB VRAM) — siêu tốc độ tối đa
   - **Không tự ép cấu hình cao hơn mức khuyến nghị của máy** trừ khi người dùng chủ động yêu cầu (ép cao hơn có thể gây nóng/đơ máy và người dùng tự chịu trách nhiệm).
4. **An toàn dữ liệu & bàn giao:**
   - Không ghi, in hoặc commit API key, cookie, token hay dữ liệu đăng nhập.
   - Nếu máy/nhóm có tracker tiến độ riêng (Google Sheet hoặc `CHECKPOINT.md`), cập nhật theo kết quả đã xác minh sau mỗi bước; nếu không có tracker ngoài, kiểm tra tiến độ trực tiếp qua `GET /api/guideline?project_id=<id>`.
