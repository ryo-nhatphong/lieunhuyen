# BÁO CÁO TIẾN ĐỘ & NHẬT KÝ NÂNG CẤP DỰ ÁN CINEWEAVE STUDIO

> **Kho lưu trữ:** `ryo-nhatphong/lieunhuyen`
> **Nhánh phát triển:** `lieunhulong` (`main` đồng bộ)
> **Phiên bản hiện tại:** `v3.4.3`
> **Cập nhật lần cuối:** 2026-12-29
> **Trạng thái v3.3.2 (lưu lịch sử):** Hoàn tất bản v3.3.2 (khôi phục tách SRT v3.2.1, nâng cấp dò vùng Blur v2, Pacing & TTS v2, Render đa card/đa driver + Hardware Decode, Tải DASH song song + Stop tức thì, Dịch đa key song song + tự làm sạch phụ đề, Kho Dự Án bền vững CapCut/Premiere + gộp xong tự xóa tập lẻ, và nâng cấp giao diện UI/UX Pro Max).

---

## 1. TỔNG QUAN TIẾN ĐỘ THỰC HIỆN

| Hạng mục | Trạng thái | Ghi chú |
| :--- | :---: | :--- |
| **Tối ưu Timeline NLE & CapCut Export** | ✅ Đã hoàn tất | Tối ưu hóa vòng lặp sync timeline, tương tác chuột/phím tắt, xử lý track CapCut đa kênh, gom cụm Source-Only (<18MB) |
| **Kiến trúc Source-Only (<100MB)** | ✅ Đã hoàn tất | Đã loại bỏ runtime nặng 825MB, dọn cache mp3, đáp ứng 100% giới hạn GitHub |
| **Kiểm tra toàn vẹn & Cảnh báo (Integrity Check)** | ✅ Đã hoàn tất | Tự động kiểm tra file chạy exe và file host, cảnh báo popup trực quan nếu thiếu |
| **Chống đè giọng (Anti-Collision Narration)** | ✅ Đã hoàn tất | Thuật toán Ripple Scheduling đẩy timeline mượt mà, khử đè giọng 100% |
| **Gộp câu nhân vật thông minh (Smart Utterance Merge)** | ✅ Đã hoàn tất | Gom câu theo ngưỡng điện ảnh (2.0s - 4.5s), phân loại nhân vật F0 Pitch |
| **Master Translation Prompt & Từ điển Hán-Việt** | ✅ Đã hoàn tất | Ép từ điển `Names2.txt`, dịch văn phong tiểu thuyết/phim mượt mà |
| **Tái cấu trúc Giao diện (Frontend UI Refactoring)** | ✅ Đã hoàn tất | Gom cụm quy trình 3 bước, thanh Narrator đồng nhất, dọn các khối vuông vụn vặt |
| **Bảng Điều Khiển (Control Panel & Fast Launch)** | ✅ Đã hoàn tất | Giao diện quản lý trạng thái Server, silent launcher VBS, shortcut Desktop |
| **Quy ước ADR-0001** | ✅ Đã hoàn tất | Quy định nhánh `lieunhulong`, Fast Direct Push và kiểm tra tính toàn vẹn khi tải về |
| **Kiến trúc Tự khởi chạy (Self-Bootstrapping)** | ✅ Đã hoàn tất | Chuỗi ưu tiên Runtime Fallback, tự tạo venv và cài requirements 1-click khi clone về |
| **Quét Hardsub OCR (RapidOCR ONNX)** | ✅ Đã hoàn tất | Trích xuất chữ ăn chết từ video ra .SRT, Keyframe diffing, gộp câu chuẩn mốc thời gian |
| **Xóa Mờ Phụ Đề Gốc (Adaptive Smudge)** | ✅ Đã hoàn tất | FFmpeg Delogo siêu tốc và Inpainting Telea, chỉ xử lý frame có phụ đề |
| **Bộ Cài Đặt 1-Click & Kiểm Định Hệ Thống** | ✅ Đã hoàn tất | `Cai_Dat_Tat_Ca.bat` tự động dò Python, tạo venv, cài packages, test 8 module & tạo shortcut Desktop |

---

## 2. CHI TIẾT CÁC CẬP NHẬT ĐÃ HOÀN THÀNH

- **Phiên bản v3.4.3 (2026-12-29):** Bổ sung **Hệ thống Cấu hình Phần cứng 5 nấc** (`backend/hardware_profile.py`: `low` ≤ GTX 1660S chống đơ · `mid` RTX 2060S–4060 · `mid_high` RTX 4070S · `high` ≥ RTX 5070 Ti · `ultra` RTX 5090 không giới hạn) tự dò cấu hình máy làm Mặc định – An toàn, kèm cảnh báo đỏ xác nhận tự chịu trách nhiệm khi ép cao hơn, nối xuyên suốt Render, Hardsub OCR, FFmpeg Decode và PCM mix; thêm nút **`📋 Guideline A–Z`** (`frontend/hardware_guideline.js`, `GET /api/guideline`) và **bộ luật AI Agent độc lập 100% theo dự án** (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `docs/GUIDELINE_A_TO_Z.md`) để mọi AI (Codex, Claude Code, Antigravity, Gemini CLI, Cursor, Local AI) chạy đúng quy trình Bước 0 → Bước 6 xuất MP4 trên mọi máy khi clone về mà không tự viết script ngoài.

- **Phiên bản v3.4.2-hotfix2 (2026-12-27):** Tối ưu tốc độ **Hardsub OCR** (tự dò GPU `DirectML`/`CUDA` + tự kích hoạt `onnxruntime-directml` ngay trong `Cai_Dat_Tat_Ca.bat`, FFmpeg `-hwaccel d3d11va` có fallback CPU, Pool 2 engine RapidOCR song song trên CPU, fast-path khung tĩnh, mặc định `fps=4.0`, `batch_size=8`, `retry_threshold=0.75`, `target_w=1024`) và **vá chống lỗi `MAX_PATH` 260 ký tự Windows + chống tụt ngầm 720p** khi tải Bilibili (`backend/main.py`, `backend/bilibili_service.py`).
- **Phiên bản v3.4.2-hotfix (2026-12-27):** Vá chống tràn/đè giọng TTS ở các câu kịch trần (`_compute_narration_schedule_with_rates` tự tăng nhẹ `atempo` tới trần `1.55x` + chốt fade-out mượt 15ms khi mix PCM trong `render_service.py`, đồng bộ 0ms với `frontend/timeline_engine.js` & `app.js`), giảm tràn giọng từ `28` → `0/6.308` khi mix PCM và giảm phụ đề tắt sớm 96.4%.
- **Phiên bản v3.4.2 (2026-12-27):** Nâng cấp toàn diện quy trình phim dài 4–8+ giờ: **Hardsub OCR v4.4** (OCR-calibrated Baseline Band Lock, lọc watermark/UI mức box, chống tách vụn khi nền động, cứu nét chữ độ tin cậy thấp, sửa lỗi chính tả chữ gần nét, checkpoint seam-overlap `v4.4`); **Pacing Engine v3.4.3 & Đồng bộ 3 chiều Video ↔ Phụ đề ↔ Giọng thuyết minh** (gom đoạn chậm 2 nhánh với `coalesce_gap_ms=2200`, dự phòng `+65ms` MP3 padding, khóa `start_ms` phụ đề trùng 0ms với giọng đọc); **Chống trôi A/V tích lũy đa chương** (`_compute_chapter_frame_budgets` + `tpad`, bỏ `-shortest` khi có mixed audio, chapter hash v4); **Preview & Timeline Engine v4.4** (`frontend/timeline_engine.js` đồng bộ 0ms với Python qua banker's rounding, vòng lặp 60 FPS `rAF`, virtualize `O(log N + K)` cho 6.000+ câu, kéo/cắt trực tiếp trên đoạn làm chậm có snap nam châm, preload TTS kế tiếp); **Series Glossary** dùng chung nhiều phần + tự gom biến thể tên nhân vật trước khi dịch; **Ghép video thông minh** (`|Δfps| ≤ 1.0` ghép `-c copy`), **Encode CPU song song + `fast_long_film`**, **File-lock chống 409** và **khóa bắt buộc 100% TTS** trước khi Render.
- **Phiên bản v3.4.1 (2026-12-24):** Tách SRT **2 Mode** (`Hardsub OCR` offline 100% không bị 429 dùng FFmpeg pipe 5 FPS + Top-Hat Stroke Change Detector + RapidVideOCR Concat-Batch OCR + checkpoint `.stt_ocr/`, và `Audio CapCut ASR` chống 429 với Adaptive Chunk 300s/480s/600s, audio 32k, always-on Session checkpoint + `manifest.json`, `SttGate v2` AIMD tự hạ về 1 luồng ngay sau 429 đầu tiên, persistent cooldown và nút **Tiếp tục tách nốt (1 luồng)**); **tự động liên kết Hardsub → Blur (Dynamic đa đoạn / Unified 1 dải) → Phụ đề** (`posX/posY`, cỡ chữ 3.2–3.8%, `sigma` 18–28) kèm khóa liên kết Blur ↔ Phụ đề.
- **Phiên bản v3.4.0 chính thức (2026-12-21):** Lồng tiếng **SAMI Hybrid TTS** siêu tốc (~290–300 câu/phút) tự dự phòng CapCut cùng giọng; **Pacing v2 + Visual Split Timeline** hiển thị trực tiếp các đoạn giãn hình và badge nhảy nhanh; tích hợp đầy đủ **SAMI + Gemini + DeepSeek + Bilibili cookie** vào két mã hóa `data/api_keys.vault`; tinh gọn giao diện tối giản (gỡ tab Audio Studio / quét bản quyền, chuẩn hóa 100% EN i18n); bổ sung tự xoay mirror `backupUrl` + retry Bilibili và tự xử lý chứng chỉ SSL `yt-dlp` trên cloud Linux.
- **Phiên bản v3.4.0-beta.3 (2026-12-20):** Nâng giới hạn batch TTS song song lên 6 (`AUTO_BATCH_LIMIT = 6`), bảo vệ DPAPI cho `settings.json` & cookie cục bộ, bổ sung `douyin_service.py`, cập nhật `subtitle_engine.py` / `render_service.py` / `media_downloader.py` và đồng bộ `data/api_keys.vault` đã mã hóa.
- **Phiên bản v3.3.3 (2026-12-14):** Cách dịch cũ cho Gemini/DeepSeek trên nền QA34, giữ bản dịch đã có. Không dùng AI Local, kho đã duyệt là tùy chọn. Giữ các bản vá dữ liệu, TTS, Timeline và xuất video.
- **Phiên bản v3.3.2 (2026-12-14):**
  - **Cơ chế tách SRT chuẩn v3.2.1 (`capcut_service.py`, `main.py`):** Tách audio thô 16kHz 48k, cắt đoạn 10 phút song song 4 luồng (kèm jittered retry backoff), bỏ bộ lọc voice-clean & Hybrid OCR mặc định.
  - **Tự dò vùng Blur/Hardsub v2 (`hardsub_detector.py`):** Cắt ROI ngay trong FFmpeg (`-an -sn -dn -threads 1`), kết hợp Morphological White/Black Top-Hat + Vertical-Stroke `Gx`, lọc logo tĩnh/letterbox, bắt chuẩn phụ đề 2 dòng không liên tục và LRU cache (`~1ms` khi quét lại).
  - **Pacing cục bộ & Tăng tốc giọng đọc v2 (`pacing_engine.py`, `capcut_service.py`, `main.py`):** Dịch mốc tối thiểu 2 lượt, chia tải mượt giọng–video, làm mượt tốc độ 2 chiều có xét khoảng lặng, tìm kiếm nhị phân `O(log S)` cho `map_time_ms`, loại bỏ lỗi double `loudnorm`, cache chống gọi lặp TTS theo `(text, voice)` và giữ nguyên `.wav` 24kHz cho câu `1.0x`.
  - **Render đa card/đa driver + Hardware Decode (`render_service.py`, `system_maintenance.py`):** Hỗ trợ đầy đủ `NVENC (modern/compat/legacy) → QSV → AMF → Media Foundation (h264_mf) → CPU libx264 (veryfast)`, tự hạ luồng khi đụng giới hạn phiên GPU, bật `-hwaccel` tự động có fallback, đọc thẳng `.wav` fast-path 0ms, cắt chương Hybrid Seek chính xác từng frame, bitrate thích ứng chống phình file và tự nhóm thư mục xuất theo ngày `exports/YYYY-MM-DD/`.
  - **Tải, Dịch & Dự án bền vững (`bilibili_service.py`, `gemini_service.py`, `tab_context.py`, `workspace_api.py`):** Tải song song DASH video+audio, dừng tải tức thì `< 0.5s` khi bấm Stop, bỏ chặn trùng link từ tập lẻ mồ côi; dịch song song tối đa 3 lô khi có nhiều API key + tự làm sạch khoảng trắng & cân lại câu `≥ 3` dòng về 2 dòng; chuyển Kho Dự Án về `data/projects/` dùng chung chuẩn CapCut/Premiere (tắt app không mất dự án), tự giải cứu dự án cũ từ `tabs/` và gộp xong tự xóa sạch tập lẻ.
  - **Giao diện UI/UX Pro Max & Bảo trì (`tokens.css`, `tabs.css`, `workspace.*`, `index.html`, `styles.css`, `app.js`, `desktop_app.py`, `system_maintenance.py`):** Gom API Key, Cookie & Vault vào modal tập trung **⚙ API & Cookie** + nút **Dọn tạm** (gồm `preview_proxy.webm`); hiện badge GPU/Driver trong modal Export; virtualize Timeline cho phim 1.500–5.000+ câu; vá icon Taskbar Windows (`AppUserModelID` + Win32 `WM_SETICON`) và bật log backend unbuffered (`-u`).

- **Phiên bản v3.3.1 (2026-12-11):**
  - **Hệ thống thanh tiến độ đầy đủ & đa nhiệm (`workspace.*`, `app.js`, `index.html`, `styles.css`, `main.py`, `workspace_api.py`):** Sửa lỗi CSS `.job` bị `display: none` ẩn hàng đợi Queue, nối `%` tải thực tế từ `import_media_batch` sang Workspace, thêm thanh tiến độ cho Upload local, Probe link, OCR, Dịch bài đăng, Kho Tri Thức (`gate`), BGM, Gộp nhân vật và TTS lẻ; nâng cấp sang **xếp chồng nhiều thanh tiến độ cùng lúc (`#taskProgressStack` + `/api/jobs/active`)** và tự gắn lại khi chuyển tab/dự án.
  - **Bền vững phiên Tab & Dự án (`tab_context.py`, `tabs.js`, `desktop_app.py`):** Thêm `GET/PUT /api/tabs/session` lưu phiên tab xuống `data/workspace/tabs_session.json` + tự quét khôi phục tab cũ và cố định `QWebEngineProfile` storage để tắt mở lại app không bị mất/ẩn dự án.
  - **Đồng bộ Phụ đề & Vùng mờ (`render_service.py`, `app.js`, `index.html`, `desktop_app.py`):** Bật Dark Mode tương phản rõ cho hộp thoại `QColorDialog` chọn màu; đảo chiều kéo **phụ đề tự bám theo vùng mờ (`Sub → Blur`)**; đồng bộ `shadowOffsetX/Y` (`\xshad`/`\yshad`), `shadowBlur`, ngắt dòng theo `Tracking` (`letterSpacing`), giãn dòng `Leading` (`lineHeight`) và fallback `zh → vi` khi xuất ASS.
  - **Chuẩn hóa song ngữ EN/VI & Sửa lỗi bộ cài (`i18n.js`, `workspace.js`, `tabs.*`, `index.html`, `subtitle_style_panel.js`, `film_names.js`, `Cai_Dat_Tat_Ca.bat`, `main.py`, `release_version.py`):** Loại bỏ toàn bộ chuỗi tiếng Việt bị lẫn ở chế độ EN trên Workspace/Tabs/Panel phụ đề/Modal tải; sửa lỗi quên escape `-^>` trong `Cai_Dat_Tat_Ca.bat`, gộp route `/api/health` bị trùng và fallback `TRASH_DIR`.

- **Phiên bản v3.3 — Cập nhật 2026-12-09 (Ổn định hệ thống & Giao diện mới):**
  - **Vá toàn diện 6 trụ cột kỹ thuật (`backend/`, `frontend/`, `desktop_app.py`, `tests/test_regression_v33.py`):** Khóa nguyên tử `project.json` + chặn Path Traversal/XSS, quản lý vòng đời job `run_project_job()`, hỗ trợ `Range 206` cho QtWebEngine & đồng bộ TTS/BGM/Pacing, cách ly hoàn toàn cookie/tab đa phiên, xuất MP4 nguyên tử (`.part.mp4` → `os.replace`) và pass 76/76 `unittest`.
  - **Cửa sổ Frameless Windows 11 & Nâng cấp UI/UX (`desktop_app.py`, `tabs.*`, `tokens.css`, `styles.css`, `workspace.*`):** Hợp nhất Titlebar + Tab Bar 38px với bo góc DWM Windows 11, kéo giãn 8 cạnh (`QWebChannel`), 3 bậc nền tối đồng nhất, bỏ toàn bộ emoji và 4 ô logo màu ở track timeline, gấp cụm cấu hình dịch, nối lại chọn giọng nhanh & bộ đếm TTS.
  - **Đa ngôn ngữ giao diện (`frontend/i18n.js`):** Mặc định Tiếng Anh (`EN`), chuyển tức thì sang Tiếng Việt (`VI`) tại cụm `EN | VI` góc phải thanh công đoạn, đồng bộ toàn bộ 4 màn hình.

- **Phiên bản v3.3 (2026-12-08):**
  - **Tối ưu Render Engine (`render_service.py`, `video_merge.py`):** Dò GPU phần cứng thực tế theo thứ tự `NVENC → Intel QSV → AMD AMF → CPU`, bật `-spatial-aq 1` cho NVENC, đổi `boxblur` → `avgblur` có `enable='between(t,...)'`, bổ sung **Smart Video Cache (Audio-Only Re-mux)** tái sử dụng video khi chỉ chỉnh âm thanh, **Parallel Chapter Render (2–3 worker + Semaphore đa tab)** và **Chapter Cache** theo từng chương cho phim dài.
  - **Global Pacing & Làm chậm cục bộ chuẩn hóa (`pacing_engine.py`, `render_service.py`, `main.py`, `app.js`, `index.html`):** Hỗ trợ cắt xuất theo đoạn `[start_sec, end_sec]` kể cả giữa phim, nâng cấp âm thanh gốc sang FFmpeg `atempo` giữ nguyên cao độ + crossfade 6ms, chốt số frame chính xác từng chương chống trôi A/V, thêm công tắc `Làm chậm cục bộ` trên UI, cảnh báo khi xuất Stream Copy, đồng bộ lịch Preview Timeline và bỏ tính năng xuất preview (xuất thử) không cần thiết.
  - **Chuẩn hóa phát âm TTS tiếng Việt (`capcut_service.py`):** Khắc phục triệt để lỗi CapCut TTS / Edge TTS đọc chữ `Vi` thành số La Mã `"sáu"` (giữ nguyên phụ đề hiển thị `Vi` và giữ nguyên ngữ cảnh `Chương VI` / `Phần VI`).
  - **Bộ cài đặt 1-Click thật sự (`Cai_Dat_Tat_Ca.bat`):** Tự động tải và cài im lặng Python 3.13.3 x64 (không cần quyền Admin) nếu máy chưa có; sửa lỗi phiên bản Python thấp hơn ghi đè Python 3.13.

- **Phiên bản v3.2.1 (2026-12-07):**
  - **Giao diện Adobe Premiere Pro (Spectrum 2 — Darkest):** Đồng bộ toàn bộ 4 công đoạn (`Tải video`, `Dịch video`, `Biên tập`, `Upload`), khung tab và panel kiểu phụ đề qua hệ token chung `frontend/tokens.css` (nền `#0F0F0F`/`#1D1D1D`/`#2A2A2A`, điểm nhấn Spectrum Blue `#1473E6`/`#2680EB`/`#4B9CF5`, tương phản WCAG 2.1 ≥ 4.5:1).
  - **Thanh công cụ không tràn ngang & lược bỏ chữ thừa:** Nhóm lại thanh công cụ màn Dịch video (Dự án · Quy trình `Tách SRT → Dịch phim → Lồng tiếng` · Đóng/mở 2 panel + menu `Thêm` · `Xuất`), xử lý dứt điểm lỗi tràn ngang `406 px` tại `1040×660` về `0 px`, rút gọn nhãn và các đoạn mô tả dài.
  - **Timeline NLE 4 track & Khả năng truy cập:** Gắn mã track `V1 / FX / T / A1` theo bảng màu Spectrum Label Palette dịu mắt, vạch phát CTI xanh `#2680EB`, thay emoji nút bằng SVG đơn sắc kèm `aria-label` và `aria-pressed`, giữ nguyên màu thật của video/thumbnail/phụ đề và toàn bộ phím tắt.

- **Phiên bản v2.1 (2026-12-03):**
  - **Tự Nhận Diện Vùng Hardsub & Căn Đồng Bộ Blur + Phụ Đề (`backend/hardsub_detector.py`):** Thuần FFmpeg + NumPy (0 thư viện mới, 100% offline, ~1.6–2.1s/video), trích song song 20 khung hình mẫu, lọc watermark/logo tĩnh bằng độ biến thiên giữa các frame, hỗ trợ cả video ngang `16:9` lẫn dọc `9:16`, tự đặt khung Blur phủ kín viền chữ và căn tâm Phụ đề mới.
  - **Nút 1-Click `🎯 Tự tìm Hardsub` + API & Undo (`main.py`, `index.html`, `app.js`):** Mở endpoint `POST /api/projects/{project_id}/detect-hardsub`, gắn nút 1-click cạnh `Khớp phụ đề` trong tab Vùng Blur, lưu mốc Undo `Ctrl+Z` hoàn tác đồng thời cả Blur và Phụ đề, đăng ký vào `check_env.py` (12/12 PASS).
  - **Đồng Bộ Kho Tri Thức (`knowledge_pack.zip` → `knowledge-latest`):** Cập nhật thêm kho câu dịch mới học từ phim `dl-d176419` (giờ thấp điểm DeepSeek) theo đúng Rule 17.

- **Phiên bản v2.0 (2026-12-03):**
  - **Hệ thống Dịch Hybrid 3 Tầng & Watch & Learn (`knowledge_tm.py`, `local_llm_service.py`, `gemini_service.py`, `knowledge_sync.py`):** Kho SQLite FTS5 KnowledgeTM (tra cứu 0ms + Safe TM Lookup + phân cấp tin cậy user > cloud > local + lọc CJK Leakage Guard 0% sót chữ Hán), hỗ trợ đồng thời **Gemini 3 Flash**, **DeepSeek (`deepseek-flash` V4.1-Flash tắt tư duy sâu)** và **Local AI Ollama (`qwen3:14b` / `qwen2.5:14b`)**, đồng bộ gói tri thức `knowledge_pack.zip` qua GitHub Releases `knowledge-latest`.
  - **Tự Động Nhận Diện Bối Cảnh & Xưng Hô (`auto_context_service.py`):** Quét phân tầng toàn phim sinh Auto Story Bible 1 lần/dự án, tự động khóa vai vế/nhân vật/đổi ngôi động và phân ngăn TM (`auto:co_trang`, `auto:do_thi`, `auto:mat_the_quy_di`, `auto:thuyet_minh`), gỡ bỏ hoàn toàn chọn Style thủ công.
  - **Bộ Tải Video Siêu Tốc 1080p & Hồng Quả (`hongguo_service.py`, `bilibili_service.py`, `media_downloader.py`):** Hỗ trợ tải trọn bộ phim ngắn Hồng Quả (红果免费短剧) giải mã CENC-AES-CTR + tùy chọn gộp 1 video (`-c copy`), tải Bilibili 1080p DASH bằng cookie & đa luồng 16 luồng HTTP Range, thanh tiến độ trực tiếp trong hộp thoại tải.
  - **Két Mã Hóa API Key & Cookie (`key_vault.py` + `data/api_keys.vault`):** Mã hóa PBKDF2-SHA256 + HMAC an toàn để mang Gemini Keys, DeepSeek Keys và Cookie Bilibili 1080p sang máy khác mà không lộ secret trên GitHub; cắt gọn `requirements.txt` và dọn sạch code thừa OCR/Smudge.
  - **Vá Toàn Diện NLE Timeline, TTS Hàng Loạt, Phụ Đề, Âm Thanh, Blur, Undo/Redo & Xuất GPU NVENC:** Tối ưu pipeline TTS 6 luồng liên tục + tự động `fix-overlaps`, đồng bộ Canvas Preview 100% với FFmpeg ASS/Blur/Auto-Ducking/Per-Clip Speed + `alimiter`, mặc định thông số Blur & Phụ đề chuẩn thuyết minh, hỗ trợ xuất GPU `h264_nvenc` và hủy tiến trình tức thì.

- **Phiên bản v1.2 (2026-11-26):**
  - **Tải Video & Playlist Đa Nền Tảng (`media_downloader.py` + `yt-dlp`):** Hỗ trợ YouTube, Bilibili, Douyin, TikTok, quét danh sách Playlist, tự tối ưu đa luồng HTTP Range (`parallel_range_download` 16 luồng + pooled `requests.Session`) theo từng nền tảng, tùy chọn kèm `.srt` và tải nhanh `.MP4`/`.SRT`.
  - **Subtitle Style Customizer WYSIWYG:** Thay thế bộ chỉnh phụ đề cũ bằng `subtitle_style_store.js`, `subtitle_style_panel.js`, `subtitle_preview_canvas.js` (hỗ trợ kéo thả căn giữa thông minh, hộp nền `roundRect`, per-cue `style_override`, đồng bộ xuất `.ass` với vector `\p1` bo góc).
  - **Dịch Phim Thông Minh & Style Tham Chiếu:** Tích hợp 2 mẫu tham chiếu (**Hà Nhân**, **Hàn Bối Tháp**), quy tắc phiên âm tên nước ngoài sang âm Hán-Việt thuần túy, tích hợp ngầm từ điển Quick Translator chuẩn hóa tên riêng không tốn thêm quota.
  - **Tinh gọn UI & Vá lỗi Xuất Video / Chọn Thư Mục:** Loại bỏ các thành phần thừa/trùng lặp, đấu nối `ducking_ratio` vào `sidechaincompress`, tự dọn `temp_dir`, hỗ trợ video kích thước lẻ, nâng cấp hộp thoại `QFileDialog` nổi giữa cửa sổ `desktop_app.py` và sửa `explorer.exe /select` cho đường dẫn có dấu cách.

### 2.1. Kiểm tra tính toàn vẹn môi trường (Integrity Check & Warnings)
- **Vấn đề giải quyết:** Do kho lưu trữ tuân thủ chuẩn *Source-Only* (loại bỏ thư mục binary `runtime/` nặng >800MB để không vượt quá giới hạn 100MB của GitHub), người dùng khi mới tải repository về sẽ không có sẵn runtime Python nếu chưa cài đặt.
- **Giải pháp triển khai:**
  - Cập nhật [start_cineweave.bat](start_cineweave.bat) và [CineWeave_Panel.bat](CineWeave_Panel.bat): Tự động tìm kiếm runtime (`runtime/python`, `../CineWeaveStudio_v1/runtime/python`, hoặc Python hệ thống).
  - Tự động kiểm tra tính hợp lệ của file host máy chủ (`backend/main.py`) và file giao diện (`frontend/index.html`).
  - **Hộp thoại cảnh báo (Popup Alert):** Khi phát hiện thiếu file chạy exe hoặc file host, hệ thống lập tức hiển thị hộp thoại cảnh báo (Message Box) và thông báo console hướng dẫn tải runtime hoặc cài đặt thư viện qua `requirements.txt`.
  - Tích hợp hàm kiểm tra toàn vẹn trong [control_panel.py](control_panel.py) để cảnh báo trực tiếp trên bảng điều khiển.

### 2.2. Khử đè giọng, Chống trôi Timeline & Tốc độ Thích ứng (Anchor-Leash & Adaptive Speed)
- **Vấn đề giải quyết:** Câu gốc tiếng Trung rất ngắn (~2s) nhưng dịch sang tiếng Việt dài (~4.8s). Nếu chỉ speed-up nhẹ 1.28x thì thừa ra tận 2.5s; khi áp dụng đẩy lùi câu sau (Ripple vô hạn) sẽ tạo hiệu ứng "tuyết lăn" (snowball drift) khiến các câu sau bị trễ 3s - 5s, hoàn toàn lệch khỏi khẩu hình miệng và cảnh phim.
- **Giải pháp triển khai đa tầng:**
  - **Khống chế độ dài chuẩn Thuyết Minh (Strict Dubbing Pacing):** Nâng cấp Master Translation Prompt của Gemini: Với các câu ngắn `<= 2.5s`, bắt buộc dịch siêu cô đọng (6-8 từ), ưu tiên Hán-Việt dứt khoát, triệt tiêu hư từ rườm rà.
  - **Pre-TTS Text Condenser (`condense_vietnamese_text_for_slot`):** Tự động loại bỏ các từ đệm thừa thãi ("thì ra là" -> "hóa ra", "liệu có thể... hay không" -> "liệu... không", "của chúng ta" -> "chúng ta") nếu mật độ từ quá cao (> 3.6 từ/giây).
  - **Tốc độ thích ứng linh hoạt (Adaptive Speed):** Nâng trần speedup từ 1.28x lên 1.42x cho các slot ngắn (<= 2.5s) bằng bộ lọc `atempo` cao cấp, co gọn thời lượng mà vẫn đảm bảo độ nét và cao độ giọng nói tự nhiên.
  - **Thuật toán Dây neo chống trôi lệch (Anchor-Leash Ripple Scheduling):**
    * Áp dụng công thức `sched_start = min(orig_start + 350, cur_playhead_ms + 25)`.
    * Giới hạn độ trôi tối đa tuyệt đối là **350ms** so với mốc bắt đầu gốc của nhân vật trên màn hình.
    * Cho phép hai câu nói dồn dập gối nhẹ âm đuôi 100-200ms rất tự nhiên (như phim thuyết minh VTV/TVB), **triệt tiêu hoàn toàn hiện tượng trôi lệch tích lũy**, giữ khẩu hình và cảnh phim đồng bộ 100%. Đồng bộ thuật toán cả trên Frontend Live Preview và Backend FFmpeg Export.

### 2.3. Dịch thuật Master Prompt & Đồng bộ Từ điển
- Cập nhật [backend/gemini_service.py](backend/gemini_service.py) với Master Translation Prompt chuyên biệt cho phim và truyện.
- Tự động áp dụng từ điển Hán-Việt (`data/qt_dict/`), cập nhật thêm các danh từ riêng mới trong `Names2.txt` (Tôn Phụ, Thiển Nhân, Huyện Kỳ Môn, Kim Liêu).

### 2.4. Tối ưu hóa Giao diện Người dùng (Frontend UI)
- Tái thiết kế [frontend/index.html](frontend/index.html) và [frontend/app.js](frontend/app.js) theo phong cách hiện đại:
  1. **Quy trình 3 bước (3-Step Pipeline):** Bước 1: Nhập video/phụ đề -> Bước 2: Dịch thuật & Đọc giọng -> Bước 3: Xuất video & Xuất phụ đề.
  2. **Thanh Người đọc (Narrator Bar) tập trung:** Gom cụm cấu hình giọng đọc chính, tốc độ và chế độ gộp thành một thanh điều khiển trực quan.
  3. **Loại bỏ các khối hộp vuông rời rạc:** Hợp nhất các thẻ vụn vặt thành các cụm chức năng liền mạch, tăng tối đa không gian xem phụ đề và timeline.
  4. **Ripple Audio-Visual Preview:** Trình nghe thử trực tiếp trên timeline đồng bộ hoàn toàn với thuật toán chống đè giọng.

### 2.5. Bảng Điều Khiển & Công Cụ Khởi Chạy (Control Panel & Desktop Shortcut)
- Phát triển [control_panel.py](control_panel.py): Quản lý toàn diện vòng đời ứng dụng (Khởi chạy, Dừng server, Cập nhật lại, xem log thời gian thực, mở thư mục dự án).
- Hỗ trợ khởi chạy không hiện cửa sổ console đen qua [CineWeave_Panel.vbs](CineWeave_Panel.vbs).
- Script tạo Shortcut ra màn hình Desktop chỉ với 1 click: [Tao_Shortcut_Desktop.bat](Tao_Shortcut_Desktop.bat), [Tao_Shortcut_Desktop.vbs](Tao_Shortcut_Desktop.vbs), [tao_shortcut.ps1](tao_shortcut.ps1).

### 2.6. Kiến trúc Tự khởi chạy Chuẩn hóa khi Clone về (Self-Bootstrapping Architecture)
- Thiết lập cơ chế **Zero-Configuration User Experience** trong [start_cineweave.bat](start_cineweave.bat):
  - Khi người dùng mới clone mã nguồn về máy và nhấp đúp `start_cineweave.bat`, script tự động kích hoạt **Runtime Priority Fallback Chain**:
    1. Kiểm tra `runtime\python\python.exe` (runtime di động nội bộ).
    2. Kiểm tra `venv\Scripts\python.exe` (môi trường ảo đã thiết lập).
    3. Kiểm tra `..\CineWeaveStudio_v1\runtime\python\python.exe` (runtime bản v1 dùng chung).
    4. Kiểm tra Python hệ thống (`PATH`, `py`, `AppData\Programs\Python`, `Program Files\Python`).
  - Nếu thiếu thư viện: Script tự động gọi `python -m venv venv` và tự động cài đặt `pip install -r requirements.txt` một lần duy nhất, sau đó khởi chạy ứng dụng trơn tru.
  - Người dùng không cần kiến thức lập trình hay thao tác dòng lệnh phức tạp.

### 2.7. Module Quét Hardsub OCR & Xóa Mờ Phụ Đề Gốc (HardsubOCREngine & AdaptiveSmudgeEngine)
- Phát triển [backend/ocr_service.py](backend/ocr_service.py):
  - **Quét phụ đề cứng trực tiếp từ khung hình video** bằng mô hình `PP-OCRv4` chuẩn ONNX nhẹ (`RapidOCR`).
  - Thuật toán **Scan ROI Cropping:** Khoanh vùng quét dải đáy video (mặc định 78% - 98% chiều cao) giúp tăng tốc 5–8 lần.
  - **Keyframe Diffing (MSE / Histogram Delta):** Bỏ qua hoàn toàn các frame tĩnh có chữ đứng yên, chỉ nhận diện khi có biến thiên khung hình mới.
  - **Gộp câu thông minh (Clustering & Deduplication):** So sánh chuỗi Levenshtein >= 85%, hợp nhất các frame liên tiếp thành 1 câu thoại `(start_ms, end_ms)` chuẩn mốc thời gian và lưu ra file `.srt`.
  - Hỗ trợ tải nạp trực tiếp đường dẫn file SRT trên ổ cứng qua API `/api/projects/{id}/import-srt-path` (chuẩn bị cho Desktop IPC).
- Phát triển [backend/smudge_service.py](backend/smudge_service.py):
  - Hỗ trợ chế độ siêu tốc **FFmpeg Delogo** nội suy 4 cạnh và chế độ mịn **OpenCV Inpainting Telea**.
  - Tích hợp Time-Range Bypass: Chỉ kích hoạt bộ lọc làm mờ tại các mốc thời gian có phụ đề gốc.

### 2.8. Bộ Cài Đặt Tự Động 1-Click & Kiểm Định Môi Trường (One-Click Installer Suite)
- Phát triển [Cai_Dat_Tat_Ca.bat](Cai_Dat_Tat_Ca.bat):
  - Tự động dò tìm Python (3.10+) từ biến môi trường `PATH`, thư mục `runtime/`, bản `v1` hoặc các thư mục mặc định của Windows.
  - Tự động khởi tạo môi trường ảo `venv` cô lập và nâng cấp `pip`.
  - Tự động cài đặt 100% gói phụ thuộc từ `requirements.txt`.
  - Tự động gọi [check_env.py](check_env.py) để kiểm tra tính toàn vẹn của cả 8 module lõi của hệ thống (FastAPI, CapCut/Edge TTS, Gemini AI, FFmpeg Render, RapidOCR, Adaptive Smudge, Từ điển Hán-Việt, Control Panel GUI).
  - Tự động tạo Shortcut Desktop trực quan qua [Tao_Shortcut_Desktop.vbs](Tao_Shortcut_Desktop.vbs).
- Toàn bộ source code chỉ nặng ~18.3MB (đáp ứng 100% tiêu chí < 40MB).

---

## 3. KẾ HOẠCH BƯỚC TIẾP THEO

1. **Đóng gói bộ cài đặt / Runtime di động tự giải nén:** Tạo script tự động tải gói `runtime-portable.zip` khi người dùng chạy lần đầu trên máy trắng.
2. **Hỗ trợ thêm các model TTS phụ trợ:** Mở rộng kết nối các engine TTS chất lượng cao khác ngoài CapCut và Edge TTS.
3. **Kiểm thử quy trình xuất video toàn diện:** Đảm bảo xuất video MP4 với phụ đề hardsub và thuyết minh đa kênh hoạt động ổn định trên các cấu hình máy khác nhau.

## 2026-12-05 — v3.1

- Một cửa sổ ứng dụng, nhiều workspace tab; state và tác vụ độc lập theo tabId.
- Chuyển tab giữ tác vụ; đóng tab chỉ hủy tác vụ của tab đó.
- Sửa Cancel lồng tiếng và xuất video: dừng worker/FFmpeg đang chạy, bỏ câu chờ, không báo hoàn tất giả.
- Giữ các cải tiến Bilibili/Gemini và ghép video; khóa bộ thư viện Windows/Python 3.13 đã kiểm tra.
- Phát hành nhánh/tag v3.1 độc lập, không thay đổi các bản cũ; đồng bộ kho tri thức cùng lượt.

## 2026-12-06 — v3.2

Gộp nhiều tập thành một dự án, nối nhanh MP4 tương thích, dọn phần tải dở và giữ tên nhân vật theo bộ phim. [Ghi chú sử dụng](docs/RELEASE_3.2.md)

## Cập nhật luật 3.1.1

Đã nhập luật phát hành 3.1.1 từ commit `977c2af` của nhánh `v3.1`, cùng ADR-0002 và thay đổi xác thực của Knowledge Sync. Khi phát hành, làm theo `RELEASE_RULES.md`. Script `release_version.py` cũ tự đẩy Knowledge và chưa thực hiện quy trình 3.1.1.

## v3.4.0-beta

Phát hành thử nghiệm từ eac8d5c trên nền 3.3.6 Hotfix. [Ghi chú và giới hạn](docs/RELEASE_v3.4.0-beta.md).

## v3.4.0-beta.2

Tự điều tiết lồng tiếng, khôi phục câu thiếu, giữ giọng và kiểm thử chạy tiếp. [Ghi chú phát hành](docs/RELEASE_v3.4.0-beta.2.md).
