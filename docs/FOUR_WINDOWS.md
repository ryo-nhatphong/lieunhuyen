# CineWeave: bốn cửa sổ độc lập

Mở `CineWeaveStudio.exe` hoặc `start_cineweave.bat`. Panel có bốn nút đánh số. Web: `/workspace.html?view=download`, `/`, `/workspace.html?view=editor`, `/workspace.html?view=publish` trên server local hiện có.

1. **Download:** dùng bộ tải hiện có, gồm Bilibili; chọn tập/chất lượng/phụ đề, chỉ lấy metadata, nhập cookie, cảnh báo trùng và hàng đợi lưu trên đĩa. File ở `data/projects/<id>`. Tùy chọn mở cửa sổ 2/3 cho mục đầu tiên khi tải xong chỉ hoạt động khi cửa sổ download còn mở; kết quả luôn còn trong thư viện.
2. **Dịch video:** giữ quy trình hiện tại; `?project=<id>` chọn đúng video được chuyển. Nút Download mở cửa sổ 1, nút 3/4 mở đúng dự án. Chuyển cửa sổ không tự dịch, gọi API trả phí hoặc sao chép video.
3. **Biên tập:** giữ ảnh/nội dung gốc; Ollama local (model dưới 6 GB, CPU để tránh tranh VRAM); RapidOCR local; lớp chữ/vùng phủ, crop, resize, kéo vị trí, font/viền/bóng, undo/redo, lưu nháp và duyệt. Vùng phủ không phục hồi nền phức tạp; chưa có AI inpainting.
4. **Upload:** chọn video nguồn hoặc export đã đăng ký, nội dung/thumbnail đã duyệt; tùy chỉnh theo nền tảng, riêng tư/đối tượng/lịch đăng; xem trước, kiểm tra, xác nhận rồi upload. Download và upload dùng hai hàng đợi độc lập. Sau restart, tác vụ dở dang chờ người dùng chọn tiếp tục, không tự đăng.

## Kết nối

- **YouTube:** bật YouTube Data API v3; tạo OAuth client loại Desktop app; nhập JSON vào Tab 4 và đăng nhập trong trình duyệt hệ thống. Callback dùng cổng loopback ngẫu nhiên, state và PKCE. Nếu app ở Testing, thêm tài khoản vào test users. Upload tiếp tục theo offset của server; lỗi thumbnail không tải lại video đã có ID.
- **Facebook:** bản đầu đăng video lên Page bằng Page Access Token nhập trực tiếp vào form local. Tạo/cấp token qua ứng dụng Meta của bạn với quyền Page phù hợp. Chỉ hỗ trợ Page video; chưa có wizard Meta Login, đăng tài khoản cá nhân hoặc Reels. Xét duyệt/quyền ứng dụng là bước bên ngoài.
- Token và URL phiên upload mã hóa Windows DPAPI trong `data/publishing/`, bị loại khỏi Git, gắn với tài khoản Windows. Ngắt kết nối xóa token local; thu hồi quyền toàn cục tại nhà cung cấp.
- Nếu mất kết nối lúc Facebook hoàn tất đăng, kiểm tra video ID trên Page trước khi tiếp tục để tránh đăng trùng.
- Quota hiển thị qua lịch sử lượt upload local; chưa lấy số dư quota trực tiếp từ nhà cung cấp.

## Dữ liệu và vòng đời

`project.json` giữ dữ liệu dịch; `editorial.json` giữ nội dung biên tập. Duyệt tạo thumbnail mới bất biến. Lượt upload chốt metadata/thumbnail và kiểm tra video bằng size/mtime. Bản nháp dùng revision để tránh ghi đè từ hai cửa sổ (HTTP 409). API mới giữ cổng knowledge DB (HTTP 428), kiểm tra local host/cùng origin và custom header.

Đóng cửa sổ hoặc Panel không dừng backend. Nút **Tắt** trên Panel là thao tác dừng rõ ràng. Mở lại Panel để kết nối server đang chạy.

## Đóng gói và cảnh báo Chrome

Launcher có mã nguồn `tools/launcher/Program.cs`. Build bằng `venv/Scripts/python.exe tools/build_launcher.py` sử dụng compiler .NET có sẵn của Windows; kết quả có `SHA256SUMS.txt`. Không packer/payload nhúng, không ngoại lệ antivirus. Đã bỏ `mshta` và `ExecutionPolicy Bypass` không cần thiết; tạo shortcut báo lỗi thực khi PowerShell thất bại. Quality gate phát hành dừng nếu kiểm tra lỗi.

EXE mới đã qua Defender custom scan, **vẫn chưa ký số**. Chưa có nguyên văn cảnh báo Chrome và file/URL bị chặn nên chưa thể xác nhận Google đã gỡ cảnh báo hoặc bản trên mạng giống bản local. Chưa release/tag/push. Bước tiếp: kiểm tra đúng artifact phát hành, ký số hoặc gửi báo nhầm nếu phù hợp. Không tắt bảo vệ trình duyệt/antivirus.

## Kiểm tra

```
venv\Scripts\python.exe -X utf8 tests/test_workspace.py
venv\Scripts\python.exe -X utf8 tests/verify_workspace_ui.py
venv\Scripts\python.exe -X utf8 tests/verify_desktop_windows.py
venv\Scripts\python.exe -X utf8 check_env.py
node --check frontend/workspace.js
```

Tests dùng dữ liệu cách ly và phản hồi provider giả lập, không đăng bài thật. Qt kiểm tra giao diện thực, lưu/duyệt/chuyển nội dung và OCR. Ảnh ở `data/maintenance/ui_verification/`. Upload thật cần tài khoản; dịch Ollama cần dịch vụ đang chạy. Chưa xác minh end-to-end upload online.
