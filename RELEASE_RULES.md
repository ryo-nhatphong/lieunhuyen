# LUẬT PHÁT HÀNH & KHO TRI THỨC — CINEWEAVE STUDIO
**Hiệu lực:** bắt buộc như luật MASTER (MASTER_SYSTEM_RULES.md v2, Điều 12) · ADR-0015
**Nguồn:** chuyển nguyên văn từ MASTER v1 Điều 12 & Điều 13 ngày 2026-12-05 (không đổi nội dung).
Ghi chú v2: "AI Local tự push" ở Bước 5 vẫn phải tuân Điều 7.3 MASTER (hỏi trước thao tác không đảo ngược nếu yêu cầu chưa rõ).

---

## ĐIỀU 12: QUY CHUẨN PHÁT HÀNH & ĐẨY CODE LÊN GITHUB (GITHUB RELEASE & STANDALONE VERSIONING LAW)
1. **Tính Độc Lập Toàn Vẹn Của Mọi Phiên Bản (Standalone Version Completeness - Bắt Buộc)**:
   - Mọi phiên bản được đẩy lên GitHub (dù là nhánh `main`, nhánh tính năng mới, hay bất kỳ Git Tag nào như `v1.0`, `v1.1`, `v1.2-hotfix`) **bắt buộc phải là một bản phân phối độc lập 100% (Self-Bootstrapping Standalone)**.
   - Khi người dùng hoặc bất kỳ ai tải về (qua `git clone --branch <tag>` hoặc tải file `.zip` từ mục Releases trên GitHub), bản tải về phải chứa đầy đủ mã nguồn backend, frontend, bộ từ điển offline (`data/qt_dict/`), script cài đặt 1-click (`Cai_Dat_Tat_Ca.bat`) và file khởi chạy (`start_cineweave.bat`).
   - **Tuyệt đối cấm** phát hành theo kiểu "bản vá chắp vá" (bắt người dùng phải tải `main` trước rồi mới copy đè file của bản mới lên). Mọi version đều phải chạy được độc lập ngay lập tức.
2. **Quy Trình 5 Bước Tự Động Hóa Cho AI Local (Autonomous 5-Step Release Pipeline)**:
   Mỗi khi người dùng yêu cầu AI Local đẩy phiên bản mới lên GitHub, AI Local phải tự giác thực hiện đúng 5 bước mà không cần người dùng nhắc lại:
   - **Bước 1 (Sanitization):** Quét và cách ly toàn bộ video test (`data/projects/`), audio cache (`data/voice_previews/`) sang `E:\Trash\AI_Local_Cleanup`.
   - **Bước 2 (Quality Gate):** Chạy kiểm tra bắt buộc `python check_env.py`. 8/8 module lõi phải đạt chuẩn `[OK]` trước khi commit.
   - **Bước 3 (Changelog):** Tự động cập nhật ngày tháng và nhật ký tính năng vào `tien-do.md`.
   - **Bước 4 (Git Tagging):** Gắn thẻ phiên bản theo chuẩn SemVer:
     - Phiên bản ổn định: `vX.Y` (ví dụ `v1.0`, `v1.1`, `v2.0`).
     - Phiên bản vá lỗi / thử nghiệm: `vX.Y-hotfix` hoặc `vX.Y-beta`.
   - **Bước 5 (Direct Push):** Đẩy đồng thời nhánh chính và Git Tag lên GitHub:
     ```bash
     git push origin <branch>
     git push origin <tag_name>
     ```
   - **Bước 6 (Đồng Bộ Kho Tri Thức Bắt Buộc — Không Cần Hỏi Lại):** Ngay trong cùng lượt phát hành phiên bản mới (vX.Y), **BẮT BUỘC tự động chạy `knowledge_sync.sync_push()`** để Merge → nén `translation_memory.db` thành `knowledge_pack.zip` → đẩy thay thế lên GitHub Releases tag `knowledge-latest`. Tuyệt đối không tách rời hay chờ người dùng nhắc lại.
3. **Giới Hạn Dung Lượng Source-Only (< 100MB)**:
   - File `.gitignore` phải luôn loại trừ: `runtime/`, `venv/`, `data/projects/`, `*.mp4`, `*.webm`, `*.mp3`.
   - Dung lượng mã nguồn theo dõi (tracked repository size) bắt buộc phải duy trì dưới **50 MB** (xa dưới ngưỡng 100MB của GitHub).

## ĐIỀU 13: QUY CHUẨN LƯU TRỮ & ĐỒNG BỘ KHO TRI THỨC (KNOWLEDGE PACK RELEASE LAW)
1. **Tách Biệt Mã Nguồn & Kho Tri Thức (Source vs. Knowledge Separation)**:
   - Mã nguồn ứng dụng (backend, frontend, script, bộ từ điển lõi) được quản lý trên nhánh Git và Tag phiên bản (`v1.x`) với kích thước nhẹ `< 50 MB`.
   - **Kho Tri Thức dịch thuật (`translation_memory.db` / dữ liệu học tích lũy)** tuyệt đối không đẩy trực tiếp vào lịch sử Git (`git commit`): file `.gitignore` phải loại trừ `*.db`, `data/knowledge/`, `knowledge_pack.zip`.
   - Kho Tri Thức được đóng gói thành **1 file `.zip` duy nhất (`knowledge_pack.zip`)** và lưu trữ tại mục **GitHub Releases** trên tag cố định **`knowledge-latest`** (tận dụng giới hạn **2 GB / 1 file asset** của GitHub Releases).
2. **Quy Trình Đồng Bộ Up-to-Date (Pull → Local Learn → Merge → Replace Push)**:
   - **Pull:** Khi cần sử dụng hoặc cài trên máy mới, phần mềm/script tải `knowledge_pack.zip` mới nhất từ Release `knowledge-latest` về giải nén vào thư mục tri thức local (`D:\AI Local\knowledge\`).
   - **Local Learn:** Trong quá trình dịch phim, mọi bản dịch chuẩn mới từ AI và bản chỉnh sửa tay của người dùng được ghi trực tiếp vào SQLite local (`< 0.5 ms` tra cứu).
   - **Merge & Replace Push:** Khi đẩy cập nhật lên kho:
     1. Nếu có bản `knowledge_pack.zip` hiện hành trên `knowledge-latest`, **tải về và Merge (trộn các cặp câu mới)** vào SQLite local để không ghi đè mất dữ liệu giữa nhiều máy.
     2. Nén toàn bộ kho đã trộn thành **1 file `knowledge_pack.zip`** mới nhất.
     3. **Xóa file `.zip` cũ** trên Release `knowledge-latest` và **upload file `.zip` mới** thay thế — đảm bảo kho luôn ở trạng thái *up-to-date* duy nhất, không giữ rác bản cũ.
3. **Bắt Buộc Phát Hành Đồng Thời Với Mọi Phiên Bản (Mandatory Co-Release Law):**
   - Mỗi khi người dùng yêu cầu đẩy/up phiên bản mới (`vX.Y`) lên GitHub, AI **bắt buộc tự động đóng gói và đẩy luôn `knowledge_pack.zip` mới nhất lên Release `knowledge-latest` trong cùng một lượt phát hành** mà không cần hỏi lại. Mọi máy mới tải bản `vX.Y` về chỉ cần bấm Sync 1-click là có ngay kho câu dịch mới nhất đi kèm.
4. **Luật Chặn Khởi Chạy & Chặn Hoàn Toàn Từ Bước 1 Khi Thiếu `.db` (Mandatory Knowledge DB Gate):**
   - **Khi cài đặt (`Cai_Dat_Tat_Ca.bat`) & khởi chạy (`start_cineweave.bat`, `check_env.py`):** Bắt buộc kiểm tra `translation_memory.db` (tồn tại và có `> 0` câu). Nếu không có hoặc trống `0` câu → **báo lỗi nghiêm trọng ngay lúc khởi chạy**, bật hộp thoại hỏi tải gấp `knowledge_pack.zip` từ `knowledge-latest`; nếu người dùng không tải hoặc tải thất bại thì **chặn khởi chạy (`exit /b 1`)**.
   - **Trong ứng dụng (Backend Middleware + Frontend UI):** Nếu `translation_memory.db` trống `0` câu → **chặn hoàn toàn ngay từ Bước 1** (Backend trả `HTTP 428 KNOWLEDGE_DB_MISSING` cho mọi thao tác `/api/projects*`, `/api/downloader*`; Frontend khóa toàn màn hình bằng modal `#knowledgeMissingGateModal` không thể đóng cho đến khi bấm **Tải Gấp Kho Tri Thức Ngay** thành công).
