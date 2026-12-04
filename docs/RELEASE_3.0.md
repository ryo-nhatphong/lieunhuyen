# CineWeave Studio v3.0

Ngày phát hành: 04/12/2026.

## Bốn cửa sổ độc lập

1. Download đa nền tảng qua bộ tải hiện có, gồm Bilibili; lưu video, thumbnail, tiêu đề và mô tả. Chuyển dự án sang cửa sổ dịch/biên tập.
2. Dịch video: giữ quy trình dịch, giọng đọc, phụ đề và xuất video hiện có.
3. Biên tập thumbnail và nội dung: OCR cục bộ, lớp chữ, che chữ, crop, undo/redo; dịch tiêu đề/mô tả qua Ollama, lưu và duyệt phiên bản.
4. Upload: ghép video từ cửa sổ 2 với nội dung đã duyệt từ cửa sổ 3; YouTube và Facebook Page, hàng đợi và lịch sử.

## Đóng gói và bảo vệ dữ liệu

- Launcher .NET có mã nguồn, phiên bản 3.0.0.0 và SHA256SUMS.txt; bỏ mshta và ExecutionPolicy Bypass không cần thiết.
- Bí mật kết nối được mã hóa bằng Windows DPAPI. Cookie, token, video và dữ liệu dự án không nằm trong gói mã nguồn.
- Kho tri thức phát hành riêng tại [knowledge-latest](https://github.com/ryo-nhatphong/lieunhuyen/releases/tag/knowledge-latest); ứng dụng chặn thao tác nếu thiếu hoặc rỗng cơ sở dữ liệu.
- Cài bản đầy đủ bằng Cai_Dat_Tat_Ca.bat; không chạy riêng EXE bên ngoài thư mục ứng dụng. Cài đặt tải các thư viện cần thiết qua Internet.

## Kiểm chứng và giới hạn

- 17 kiểm thử tự động đạt; đã kiểm tra tải clip localhost, OCR, lưu/duyệt nội dung, bốn giao diện và vòng đời cửa sổ độc lập.
- Launcher chưa ký chứng thư. Quét Defender cục bộ không thay thế xác nhận của Chrome; chưa xác nhận cảnh báo tải xuống của Chrome đã hết.
- Chưa kiểm thử đăng thật bằng tài khoản YouTube/Facebook hoặc dịch với Ollama đang chạy. Người dùng cấu hình tài khoản trong cửa sổ Upload; nên kiểm tra bằng video riêng tư trước.
- Facebook hỗ trợ video Page qua Page token; chưa hỗ trợ hồ sơ cá nhân hoặc Reels. Biên tập thumbnail dùng lớp che/chữ, không có AI inpainting.

Hướng dẫn chi tiết: [FOUR_WINDOWS.md](FOUR_WINDOWS.md).
