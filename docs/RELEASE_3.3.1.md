# CineWeave Studio v3.3.1

Bản cập nhật ổn định và hoàn thiện trải nghiệm trên nền `v3.3`, tập trung vào **thanh tiến độ đa nhiệm**, **giữ bền vững phiên tab/dự án**, **đồng bộ phụ đề ASS–Blur–Bảng chọn màu** và **chuẩn hóa song ngữ EN/VI**.

## Điểm mới & sửa lỗi
- **Thanh tiến độ đầy đủ & đa nhiệm (`frontend/workspace.*`, `frontend/app.js`, `frontend/index.html`, `frontend/styles.css`, `backend/main.py`, `backend/workspace_api.py`):**
  - Sửa lỗi CSS `.job` bị `display: none` làm trống hàng đợi Queue ở màn Tải video.
  - Nối tiến độ tải `%` thực từ `import_media_batch` vào tác vụ Workspace (không còn đứng `0%` khi tải 1 video) và tăng tần suất cập nhật `1 giây` khi có tác vụ chạy.
  - Bổ sung thanh tiến độ cho `+ Import file`, `Scan links`, `OCR`, `Quick translate`, `Translate layer`, hộp thoại tải Kho Tri Thức (`#gate`), `upload-bgm`, `merge-speaker-cues` và `tts-cue`.
  - Nâng cấp sang **cột xếp chồng nhiều thanh tiến độ cùng lúc (`#taskProgressStack`)** kết hợp endpoint `GET /api/jobs/active`, tự động gắn lại khi chuyển tab/dự án.
- **Giữ nguyên dự án khi tắt/mở lại (`backend/tab_context.py`, `frontend/tabs.js`, `desktop_app.py`):**
  - Thêm `GET /api/tabs/session` và `PUT /api/tabs/session` lưu phiên tab xuống `data/workspace/tabs_session.json` (tự quét khôi phục tab cũ có dự án nếu `localStorage` trống).
  - Cố định thư mục lưu trữ `QWebEngineProfile` tại `data/webengine_profile` để không mất trạng thái giữa các lần mở app.
- **Phụ đề, Vùng mờ & Bảng chọn màu (`backend/render_service.py`, `frontend/app.js`, `frontend/index.html`, `desktop_app.py`):**
  - Thêm Dark Theme `Fusion` tương phản rõ cho `QColorDialog`, `QDialog`, `QMessageBox`, `QMenu` (hết lỗi chữ đen trên nền đen).
  - Đảo chiều căn chỉnh sang **phụ đề tự đi theo vùng mờ (`Sub → Blur` / `Subtitle follows blur`)** khi kéo/resize khung Blur hoặc kéo thanh trượt.
  - Đồng bộ xuất `.ass` khớp 100% Preview: hỗ trợ `\xshad`/`\yshad`/`\blur` cho `Offset X/Y` và `Blur`, tính `letterSpacing` (`Tracking`) khi ngắt dòng, đặt vị trí từng dòng theo `lineHeight` (`Leading`) và fallback `zh → vi`.
- **Song ngữ EN/VI & Bộ cài (`frontend/i18n.js`, `frontend/workspace.js`, `frontend/tabs.*`, `frontend/index.html`, `frontend/subtitle_style_panel.js`, `frontend/film_names.js`, `Cai_Dat_Tat_Ca.bat`, `backend/main.py`, `release_version.py`):**
  - Chuyển toàn bộ nhãn/nút/modal bị lẫn tiếng Việt ở chế độ EN sang `i18n.js`.
  - Sửa lỗi quên escape `-^>` trong `Cai_Dat_Tat_Ca.bat` (tránh tạo file rác `Dang` / `[OK]`), gộp route `/api/health` bị trùng và fallback `TRASH_DIR` khi máy không có ổ `E:`.

## Cài trên Windows
Chạy 1-click `Cai_Dat_Tat_Ca.bat`. Mã phiên bản tại `/api/health` là `3.3.1`.
