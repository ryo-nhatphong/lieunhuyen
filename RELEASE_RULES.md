# LUẬT PHÁT HÀNH & KHO TRI THỨC — CINEWEAVE STUDIO
**Phiên bản luật:** 3.1 · 2026-12-06 · bắt buộc như MASTER (`MASTER_SYSTEM_RULES.md` v3.1, Điều 12) · ADR-0015 · thay thế bản 2026-12-05.
**Áp dụng cho mọi nhánh phiên bản** (`v2.1`, `v2.1-hotfix`, `v3.0`, `v3.1`, …). Repo `ryo-nhatphong/lieunhuyen` là **công khai**: mọi thứ đẩy lên coi như ai cũng đọc được.

---

## ĐIỀU 12 — PHÁT HÀNH & ĐẨY CODE LÊN GITHUB

### 12.1 Mỗi phiên bản là bản độc lập (giữ nguyên)
Mọi nhánh/tag phát hành phải tự chạy được khi `git clone --branch <tag>` hoặc tải ZIP: đủ backend, frontend, từ điển offline (`data/qt_dict/`), `Cai_Dat_Tat_Ca.bat`, `start_cineweave.bat`. Cấm "bản vá chắp vá" bắt người dùng chép đè lên bản khác.

### 12.2 Cách ly phiên bản & tag bất biến (MỚI — quyết định người dùng 2026-12-05)
- Mỗi phiên bản có **nhánh riêng cùng tên** (`vX.Y`, `vX.Y-hotfix`). Hotfix dựng từ mã gốc của chính phiên bản đó, không lấy code bản mới hơn.
- **Không bao giờ dời, xóa hay ghi đè một tag đã phát hành.** Cấm `git push --force`, `git tag -f`, `git push --delete` với tag/nhánh phát hành.
- Sửa một bản cũ = commit mới lên nhánh của bản đó (tag cũ đứng yên); nếu cần bản tải mới → tag mới (`vX.Y.1`, `vX.Y-hotfix2`).
- **Không đẩy lên `main` / `lieunhulong`** trừ khi người dùng nói rõ tên nhánh đó.

### 12.3 Quy trình phát hành (chỉ chạy khi người dùng ra lệnh, có nêu phiên bản)
1. **Dọn dữ liệu thử:** liệt kê file test/cache trong repo (`data/projects/`, `data/voice_previews/`) → chuyển sang `E:\Trash\AI_Local_Cleanup\<ngày>_release\`. Không đụng dữ liệu người dùng ngoài repo; không xóa thẳng.
2. **Cổng chất lượng (mức L, MASTER Điều 7):** `python check_env.py` đạt toàn bộ + cả bộ test **1 lần** (`venv\Scripts\python.exe -m unittest discover -s tests`). Hỏng → sửa đúng file hỏng, chạy lại file đó; cùng lỗi 2 lần → dừng, báo.
3. **Nhật ký:** cập nhật `tien-do.md` và `docs/RELEASE_<phiên bản>.md`.
4. **Quét bí mật trước khi commit:** `git diff --cached` không được chứa `ghp_`, `github_pat_`, `AIza`, `sk-`, file `.env`, `*.db`, `configs/`.
5. **Kiểm tra remote trước khi đẩy:** `git fetch origin <nhánh>`; chỉ đẩy khi là **fast-forward**. Bị từ chối/xung đột → **dừng và hỏi người dùng**, không tự gộp hay ghi đè (thay ADR-0001 mục 2.3).
6. **Đẩy đúng nhánh & tag của phiên bản đó:** `git push origin <nhánh>` rồi `git push origin <tag_mới>`. Sau đó xác minh bằng `git ls-remote origin` (commit nhánh khớp, tag cũ không đổi).

### 12.4 Bí mật & token (MỚI)
- **Cấm** lưu token trong URL remote (`https://<token>@github.com/...`), trong code, commit, log, báo cáo. Dùng Git Credential Manager hoặc biến môi trường `GITHUB_TOKEN` chỉ trong phiên.
- Token lỡ lộ (dán vào chat, URL, log) → người dùng thu hồi ngay trên GitHub và tạo token mới.

### 12.5 Giới hạn dung lượng (giữ nguyên)
`.gitignore` luôn loại `runtime/`, `venv/`, `data/projects/`, `*.mp4`, `*.webm`, `*.mp3`, `*.db`, `data/knowledge/`, `knowledge_pack.zip`. Mã nguồn theo dõi < 50 MB; không file nào > 100 MB.

## ĐIỀU 13 — KHO TRI THỨC (`translation_memory.db` → `knowledge_pack.zip`)

### 13.1 Tách mã nguồn & tri thức (giữ nguyên)
Kho tri thức không bao giờ vào lịch sử Git. Chỉ lưu dạng **1 file `knowledge_pack.zip`** trên Release tag cố định `knowledge-latest`.

### 13.2 Đồng bộ: Pull → học local → Merge → thay thế
1. Có bản `knowledge_pack.zip` trên `knowledge-latest` → tải về, **merge** vào SQLite local (không ghi đè dữ liệu máy khác).
2. Nén kho đã merge thành `knowledge_pack.zip` mới.
3. **Upload bản mới trước, kiểm hash/kích thước khớp, rồi mới gỡ bản cũ.** Upload lỗi → giữ nguyên bản cũ.

### 13.3 Đẩy kho tri thức cùng phát hành — phải hỏi (SỬA)
Kho chứa câu dịch của người dùng và repo là công khai → **chỉ chạy `knowledge_sync.sync_push()` khi người dùng xác nhận trong lượt phát hành đó** (vd "đẩy cả kho tri thức"). AI nhắc một câu, không tự đẩy.

### 13.4 Chặn khởi chạy khi thiếu `.db` (giữ nguyên hành vi)
Cài đặt/khởi chạy (`Cai_Dat_Tat_Ca.bat`, `start_cineweave.bat`, `check_env.py`) kiểm `translation_memory.db` tồn tại và > 0 câu; thiếu → báo lỗi, hỏi tải `knowledge_pack.zip`, không tải được thì chặn (`exit /b 1`). Trong app: backend trả `HTTP 428 KNOWLEDGE_DB_MISSING` cho `/api/projects*`, `/api/downloader*`; frontend khóa bằng `#knowledgeMissingGateModal` đến khi tải xong.

---
## Nhật ký thay đổi
- **3.1 (2026-12-06):** thêm 12.2 (cách ly phiên bản, tag bất biến, cấm force-push), 12.4 (cấm token trong URL remote); 12.3 bắt buộc fetch + fast-forward, xung đột phải hỏi (bỏ "tự giải quyết không cần hỏi" của ADR-0001 §2.3), quét bí mật; 13.2 upload trước rồi mới gỡ bản cũ; 13.3 đẩy kho tri thức phải được người dùng xác nhận. Đồng bộ MASTER v3.1 (Điều 7 kiểm chứng tương xứng: phát hành = mức L).
- 2026-12-05: chuyển nguyên văn từ MASTER v1 Điều 12–13.
