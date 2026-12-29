# CineWeave Studio — Quy Trình Chuẩn A–Z (Standalone Guideline Cho Người Dùng & Mọi AI Agent)

> **Phiên bản:** `v3.4.3` (tự chứa 100% trong repo — hoạt động trên mọi máy Windows / Linux sau khi clone, không phụ thuộc đường dẫn máy local nào).  
> **Áp dụng cho:** Người vận hành, GPT Codex, Claude Code, Antigravity, Gemini CLI, Cursor và Local AI.

---

## 0. LUẬT BẮT BUỘC CHO MỌI AI AGENT (ĐỌC TRƯỚC KHI CHẠY)

1. **KHÔNG tự suy diễn viết script ngoài:** CineWeave Studio (`http://127.0.0.1:8765`) đã có sẵn toàn bộ hệ thống tải, ghép, tách SRT (Hardsub OCR v4.4 / Audio ASR v2), tự đặt Blur & Phụ đề, lọc tên, dịch AI, lồng tiếng TTS và xuất MP4. **CẤM** AI tự viết script `ffmpeg`, `yt-dlp`, `whisper`, `rapidocr` hay tự gọi API dịch/TTS rời để thay thế các bước của CineWeave.
2. **CHỈ thao tác đúng chuỗi 6 bước bên dưới** qua nút trên giao diện (nút **`📋 Guideline A–Z`**) hoặc gọi đúng REST API của CineWeave.
3. **Cấu hình phần cứng 5 nấc (`hardware_profile`):**
   - **Mặc định luôn giữ `auto` (Mặc định – An toàn):** hệ thống tự quét CPU/RAM/GPU/VRAM và chọn nấc tiệm cận nhanh nhất mà máy gánh an toàn:
     - **`low` (Thấp · Chống đơ):** `≤ GTX 1660S` (`i3-12100F + 1650`, `i5-12400F + 1660S`, iGPU/CPU yếu) — hạ ưu tiên OS `BELOW_NORMAL`, 1 worker render, `2` threads, `fast_long_film`, OCR nhẹ (`batch=4`).
     - **`mid` (Trung · Cân bằng):** `RTX 2060 / 2060S` → `RTX 4060 / 4060 Ti` — 2 worker render, OCR GPU `batch=8`.
     - **`mid_high` (Trung Cao · Nhanh ổn định):** `i5-14600KF + RTX 4070 / 4070S / 4070 Ti` — 3 worker render, OCR GPU `batch=8`.
     - **`high` (Cao · Hiệu năng mạnh):** từ **`RTX 5070 Ti` trở lên** (`5070 Ti / 5080 / 4080 / 4090`, VRAM ≥ 16 GB) — 5 worker render, full CPU threads, OCR GPU `batch=12`.
     - **`ultra` (Siêu Cao · Không giới hạn):** **`RTX 5090`** (VRAM ≥ 28 GB + CPU ≥ 20 luồng) — 8 worker render không giới hạn, full CPU threads, OCR GPU `batch=20` / 6 chunk song song, siêu tốc độ tối đa.
   - **Ép cấu hình:** người dùng có thể chủ động ép cao hơn (có cảnh báo tự chịu trách nhiệm nếu đứng/đơ máy). AI Agent **không tự ý ép cao hơn mức khuyến nghị** trừ khi người dùng yêu cầu rõ.
4. **Cài đặt & Khởi chạy lần đầu (trên máy mới):**
   - Chạy `Cai_Dat_Tat_Ca.bat` (1-click tự tạo `venv`, cài dependencies + GPU DirectML/CUDA nếu có) → chạy `start_cineweave.bat` để bật server tại `http://127.0.0.1:8765`.
   - Thư mục đầu ra mặc định: `./exports/` (trên bản clone độc lập) hoặc `CINEWEAVE_EXPORT_DIR` / `E:\Trash\CineWeave_Exports` nếu máy có cấu hình sẵn.

---

## 1. QUY TRÌNH 6 BƯỚC CHUẨN TỪ A → Z (ĐÃ KIỂM CHỨNG ĐỦ PAYLOAD API)

### Bước 0 — Khởi động, Kiểm tra Phần cứng & Mở khóa Két API Key
- **Giao diện:** Mở `http://127.0.0.1:8765` → xem badge phần cứng trên topbar (mặc định `Auto`) → bấm **API & Cookie** để mở khóa Két API Key (hoặc nhập Gemini/DeepSeek key).
- **API:**
  - `GET /api/health` → kiểm `ok == true` & `version == "3.4.3"`
  - `GET /api/hardware/profile` → kiểm `effective_tier` & `recommended_tier`
  - `POST /api/settings/vault/unlock` với `{"passphrase": "<mật khẩu két do người dùng cung cấp>"}` (nếu dùng két khóa)
- **Điều kiện qua bước (Gate):** `health.ok == true`, đã có API key dịch (Gemini hoặc DeepSeek), `hardware_profile` đúng mức máy.

### Bước 1 — Tải / Nhập & Ghép Video
- **Giao diện:** Bấm **URL** (dán 1 hoặc nhiều link Bilibili / Hongguo, chọn `1080p`, bật ghép tập nếu nhiều tập) hoặc bấm **+ Video** nạp file có sẵn.
- **API (chọn 1 trong 3):**
  - Tải nhiều tập / ghép tập (khuyên dùng): `POST /api/downloader/import`
    ```json
    {"urls": ["<link1>", "<link2>"], "quality": "1080", "merge_episodes": true, "genre": "tien_hiep"}
    ```
  - Tải 1 link Bilibili nhanh: `POST /api/projects/import-bilibili`
    ```json
    {"input": "<link_bilibili>", "qn": 80, "page": 1, "auto_stt": false}
    ```
  - Nạp file có sẵn trên máy: `POST /api/projects/upload-video` (multipart `file`)
  - Theo dõi tiến độ: `GET /api/projects/{project_id}/progress`
- **Điều kiện qua bước (Gate):** `video_file` tồn tại, phát được, đủ độ phân giải yêu cầu (không tụt ngầm `720p`).

### Bước 2 — Tách SRT + Tự động đặt Blur & Phụ đề
- **Giao diện:** Bấm mũi tên cạnh **1. Extract SRT** → chọn **Hardsub OCR (Offline · No 429)** nếu phim có sub cứng (ưu tiên), hoặc **Audio (CapCut ASR)** nếu không có sub cứng → bật **Auto-link Blur & Subtitle (`Dynamic`)** → bấm **Extract SRT now**.
- **API:**
  - (Tùy chọn) Gợi ý vùng ROI trước: `GET /api/projects/{project_id}/hardsub-roi`
  - Chạy tách SRT: `POST /api/projects/{project_id}/capcut-stt`
    ```json
    {"mode": "hardsub", "language": "zh-CN", "auto_layout": true, "layout_mode": "dynamic", "resume": true}
    ```
    *(Để trống `workers` để hệ thống tự áp số luồng tối ưu theo `hardware_profile`. Nếu phim không có sub cứng thì đổi `"mode": "audio"`.)*
- **Điều kiện qua bước (Gate):** `total_cues > 0`, không mất đoạn dài bất thường, vùng Blur khớp sub gốc.

### Bước 3 — Rà Tên Nhân Vật & Series Glossary
- **Giao diện:** Bấm **Review names** → nhập **Series ID** (nếu phim nhiều phần để kế thừa tên từ các phần trước) → quét & chuẩn hóa biến thể tên do OCR.
- **API:**
  - `POST /api/projects/{project_id}/extract-characters` với `{"genre": "tien_hiep"}`
  - `POST /api/projects/{project_id}/name-review`
  - `GET /api/projects/{project_id}/tm-terms` / `PUT /api/projects/{project_id}/tm-terms`
- **Điều kiện qua bước (Gate):** Tên nhân vật chính & thuật ngữ đã đồng nhất trước khi dịch.

### Bước 4 — Dịch AI theo Ngữ Cảnh
- **Giao diện:** Chọn mẫu tham chiếu (**Hà Nhân** / **Hàn Bối Tháp**) → bấm **2. Translate**.
- **API:**
  - `POST /api/projects/{project_id}/translate`
    ```json
    {"mode": "gemini", "genre": "tien_hiep", "condense_for_dubbing": true, "skip_translated": true}
    ```
    *(Có thể đổi `"mode": "deepseek"` nếu dùng DeepSeek.)*
  - Theo dõi: `GET /api/projects/{project_id}/progress`
- **Điều kiện qua bước (Gate):** 100% câu có `translated_text`, không lỗi format.

### Bước 5 — Lồng Tiếng TTS (Bắt buộc 100%)
- **Giao diện:** Chọn giọng đọc (mặc định **SAMI Hybrid**) → bấm **3. Voiceover**.
- **API:**
  - `POST /api/projects/{project_id}/tts-batch`
    ```json
    {"base_speed": 1.08, "allow_edge_fallback": true, "only_needed": true}
    ```
  - Kiểm tra đủ 100%: `GET /api/projects/{project_id}/tts-status`
- **Điều kiện qua bước (Gate):** `voiced == total_cues` (**100% câu có giọng** — hệ thống mặc định chặn bước Xuất nếu thiếu giọng).

### Bước 6 — Kiểm tra & Xuất Thành Phẩm MP4
- **Giao diện:** Xem nhanh trên Timeline Preview 60 FPS → bấm **Xuất Video** (`#btnOpenExportModal`) → để chế độ `auto` (tự theo Hardware Profile) → bấm **Bắt đầu xuất**.
- **API:**
  - Kiểm tra trước khi xuất: `POST /api/projects/{project_id}/render-preflight` với `{"quality_mode": "auto", "use_gpu": true}`
  - Xuất video MP4: `POST /api/projects/{project_id}/render`
    ```json
    {"quality_mode": "auto", "use_gpu": true, "fast_softsub": false, "sample": false, "allow_partial_tts": false}
    ```
  - Theo dõi: `GET /api/projects/{project_id}/progress`
- **Điều kiện qua bước (Gate):** File MP4 đầu ra (`exports_count > 0`) phát được, đủ thời lượng, khớp 3 chiều Hình–Tiếng–Phụ đề.

---

## 2. ĐIỂM VÀO 1 LỆNH CHO MỌI AI AGENT
Khi nhận lệnh xử lý bất kỳ bộ phim nào bằng CineWeave, AI Agent chỉ cần gọi:
```http
GET http://127.0.0.1:8765/api/guideline?project_id=<project_id>
```
Hệ thống trả về `next_step` (đúng bước đang dang dở), `hardware_profile` (mức phần cứng đang áp dụng) và `steps` (danh sách API hợp lệ) để chạy trọn chuỗi tới khi ra file MP4 hoàn chỉnh.
