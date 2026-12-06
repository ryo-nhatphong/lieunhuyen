# CineWeave Studio v3.2

- **Tải và gộp tập** hiển thị một mục trong hàng đợi và tạo một dự án sau khi đủ tập. Mở danh sách tập để xem tiến độ. Khi tác vụ đã dừng, có thể đổi thứ tự hoặc tải riêng tập thiếu. Tùy chọn tự mở đưa bạn tới bước Dịch của dự án gộp.
- **Nối nhanh** dùng FFmpeg để sao chép luồng H.264 và AAC của các MP4 tương thích. Ứng dụng kiểm tra cấu hình codec và thời lượng hai luồng, sau đó chuyển sang chuẩn hóa khi cần. Video gộp có sẵn trước bước dịch.
- **Dừng tải** giữ các tập đã hoàn thành. Khi còn dữ liệu tạm, hàng đợi hiển thị dung lượng và nút **Xóa phần tải dở**. Tác vụ có thể tiếp tục theo khả năng của nguồn tải. Sau khi dọn, tập đang dở sẽ được tải lại.
- **Chế độ dịch** hiển thị bộ chọn model tương ứng với DeepSeek hoặc Gemini. Chế độ Local ẩn cả hai.
- **Tên riêng của bộ phim** lưu cùng cơ sở dữ liệu Knowledge. Chọn cùng mã bộ phim cho các dự án cần dùng chung tên. Hệ thống đối chiếu cặp tên được báo trong từng câu với cả nguyên văn lẫn bản dịch. Ba câu khác nhau cùng hỗ trợ một cách gọi và số dẫn chứng ít nhất gấp đôi phương án kế tiếp sẽ đủ để tự dùng tên. Bạn có thể chọn **Khóa tên** bất cứ lúc nào.
- **Tìm trong kho cũ** nhận chữ Trung, ví dụ 韩贝塔, và liệt kê tên Việt xuất hiện trong các câu chứa chữ đó. Chọn đúng nhân vật rồi khóa tên. **Rà lại cả bộ** liệt kê các câu cần duyệt trong các dự án cùng mã phim của workspace. Có thể giữ đại từ, biệt danh hoặc sửa câu. Khi sửa lời dịch, giọng đọc của câu đó cần tạo lại.
- **Đổi máy** bằng cách đồng bộ Knowledge trên máy cũ, tải lại trên máy mới và dùng cùng mã bộ phim. Gói Knowledge v3.1 có thể nhập trực tiếp. Dùng v3.2 trên cả hai máy khi đồng bộ bảng tên.

## Cài trên Windows

Giải nén trọn bộ vào một thư mục mới, chạy `Cai_Dat_Tat_Ca.bat`, tải Knowledge khi được yêu cầu, rồi mở `CineWeaveStudio.exe`. Bản này dùng lại launcher Windows của v3.1. Mã phiên bản ứng dụng tại `/api/health` là `3.2.0`.

## Cập nhật luật 3.1.1

Đã nhập luật phát hành 3.1.1 từ commit `977c2af` của nhánh `v3.1`, cùng ADR-0002 và thay đổi xác thực của Knowledge Sync. Khi phát hành, làm theo `RELEASE_RULES.md`. Script `release_version.py` cũ tự đẩy Knowledge và chưa thực hiện quy trình 3.1.1.
