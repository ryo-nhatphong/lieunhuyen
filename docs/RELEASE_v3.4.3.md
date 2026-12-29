# CineWeave Studio v3.4.3 — Release Notes

**Ngày phát hành:** 2026-12-29  
**Nhánh / Tag:** `v3.4.3` (xây trên nền `v3.4.2-hotfix2`)

---

## 1. Hệ Thống Cấu Hình Phần Cứng 5 Nấc (`backend/hardware_profile.py`)

Phân tầng toàn bộ thao tác đụng phần cứng (Render/Export, Hardsub OCR, FFmpeg Decode, PCM Mix) thành **5 nấc rõ ràng**, giúp máy yếu **không đơ/treo** và máy mạnh **bung hết tốc độ**:

| Nấc | Nhãn | Cấu hình máy tiêu biểu | Đặc điểm chính |
| :--- | :--- | :--- | :--- |
| **`low`** | 🛡️ Thấp (Chống đơ) | `≤ GTX 1660S` (`i3-12100F + 1650`, `i5-12400F + 1660S`, iGPU / ≤ 8 luồng) | Ưu tiên OS `BELOW_NORMAL`, 1 worker render, `2` threads, `fast_long_film`, OCR nhẹ (`batch=4`, CPU nếu ≤ 4GB VRAM) |
| **`mid`** | ⚖️ Trung (Cân bằng) | `RTX 2060 / 2060S` → `RTX 4060 / 4060 Ti` | 2 worker render, `4` threads, OCR GPU (`batch=8`, `4fps`), `4` luồng PCM |
| **`mid_high`** | 🚀 Trung Cao (Nhanh ổn định) | `i5-14600KF + RTX 4070 / 4070S / 4070 Ti` | 3 worker render, `6` threads, OCR GPU (`batch=8`), `6` luồng PCM (tương đương chuẩn `v3.4.2`) |
| **`high`** | ⚡ Cao (Hiệu năng mạnh) | Từ **`RTX 5070 Ti` trở lên** (`5070 Ti / 5080 / 4080 / 4090`, VRAM ≥ 16 GB) | 5 worker render, full CPU threads, OCR GPU `batch=12`, `10` luồng PCM |
| **`ultra`** | 🔥 Siêu Cao (5090 · Không giới hạn) | **`RTX 5090`** (VRAM ≥ 28 GB + CPU ≥ 20 luồng) | 8 worker render không giới hạn, full CPU threads, OCR GPU `batch=20` / `6` chunk song song, `16` luồng PCM |

### Cơ chế Mặc định – An toàn & Cảnh báo khi ép cao hơn
- Lần đầu mở phần mềm (`hardware_profile = "auto"`): tự quét CPU/RAM/GPU/VRAM và chọn nấc **tiệm cận nhanh nhất mà máy gánh an toàn**.
- Người dùng vẫn được phép ép lên nấc cao hơn nấc khuyến nghị qua nút cấu hình trên thanh công cụ — giao diện hiện **cảnh báo đỏ xác nhận tự chịu trách nhiệm** nếu gây nóng, giật hoặc đơ máy.
- Nối trực tiếp vào `backend/render_service.py`, `backend/hardsub_ocr.py`, và `backend/main.py` (`GET/POST /api/hardware/profile`, `quality_mode="auto"`, `/api/health` trả `version="3.4.3"`).

---

## 2. Bộ Quy Trình Chuẩn A–Z & Bộ Luật AI Agent Độc Lập Theo Dự Án (`docs/GUIDELINE_A_TO_Z.md`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `frontend/hardware_guideline.js`, `GET /api/guideline`)

- Thêm nút **`📋 Guideline A–Z`** ngay trên thanh công cụ chính: hiển thị checklist 6 bước (Bước 0 → Bước 6 xuất MP4) có trạng thái hoàn thành thực tế của dự án và nút **`▶ Chạy Bước kế tiếp`** gọi thẳng nút thao tác sẵn có của CineWeave.
- Đóng gói sẵn bộ luật AI Agent **độc lập 100% ngay trong repo** (`AGENTS.md` cho Codex/Local AI, `CLAUDE.md` cho Claude Code, `GEMINI.md` cho Gemini CLI/Antigravity, `.cursorrules` cho Cursor, và [`docs/GUIDELINE_A_TO_Z.md`](GUIDELINE_A_TO_Z.md) kèm đủ JSON payload từ Bước 0 → Bước 6) — không phụ thuộc đường dẫn máy local nào, tự có hiệu lực ngay khi bất kỳ ai tải repo về máy khác.
- Mở rộng `CapCutSTTPayload.workers` lên tối đa `6` để hỗ trợ chế độ Hardsub OCR song song trên máy `ultra` (RTX 5090).

---

## 3. Kiểm Chứng
- Bộ test mới `tests/test_hardware_profile_v343.py` kiểm chứng đầy đủ cả 7 cấu hình chuẩn (`i3-12100F+1650` → `i9-12900K+5090`), cờ cảnh báo ép cấu hình, API `/api/hardware/profile`, và `/api/guideline`.
- Chạy lại các bộ test hiện có của backend (`pytest`) và frontend (`node --test`).
