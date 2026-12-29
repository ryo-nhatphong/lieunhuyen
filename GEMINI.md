# GEMINI.md — Hướng Dẫn Bắt Buộc Cho Gemini CLI / Antigravity Trong CineWeave Studio

Đọc và tuân thủ đầy đủ [`AGENTS.md`](AGENTS.md) và [`docs/GUIDELINE_A_TO_Z.md`](docs/GUIDELINE_A_TO_Z.md) trước khi thao tác.

- **Không tự viết script ngoài** (`ffmpeg`, `yt-dlp`, `whisper`, `rapidocr`, dịch/TTS rời) — dùng đúng REST API hoặc nút trên giao diện CineWeave (`http://127.0.0.1:8765`).
- Gọi `GET http://127.0.0.1:8765/api/guideline?project_id=<id>` để lấy bước kế tiếp (`next_step`) và chạy đúng thứ tự Bước 0 → Bước 6.
- Giữ `hardware_profile = "auto"` (Mặc định – An toàn theo phần cứng máy; `RTX 5070 Ti+` tự chạy `high`, `RTX 5090` tự chạy `ultra`).
