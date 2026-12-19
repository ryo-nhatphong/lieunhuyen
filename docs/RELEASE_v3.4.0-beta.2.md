# CineWeave Studio v3.4.0-beta.2

Chọn giọng và bấm **Lồng tiếng**. Để tiếp tục sau khi dừng, giữ tùy chọn bỏ qua các câu đã có giọng hợp lệ. Ứng dụng hiển thị số câu đã tạo, lỗi, tốc độ và thời gian ước tính.

- Từ 1 đến 5 câu cần tạo, CapCut xử lý từng câu. Từ 6 đến 100 câu, ứng dụng gửi lần lượt từng nhóm tối đa 20 câu theo cấu hình mặc định.
- Trên 100 câu, bắt đầu với một nhóm. Sau mỗi hai lượt thành công liên tiếp, tăng thêm một nhóm đồng thời, tối đa ba. Khi dịch vụ giới hạn, ứng dụng chờ theo Retry-After nếu có và đưa lượt kế tiếp về một nhóm. Số luồng hậu kỳ âm thanh được quản lý riêng.
- Nếu biết chính xác câu nào thiếu âm thanh, chỉ yêu cầu lại câu đó. Khi không xác định được vị trí, ứng dụng chia nhỏ nhóm để tránh ghép nhầm lời. Lỗi tải âm thanh được thử lại một lần bằng cùng liên kết, trừ khi bị giới hạn hoặc hủy.
- Lồng hàng loạt giữ giọng đã chọn, không tự chuyển sang Edge hay tự bật SAMI. Chuẩn hóa theo thể loại có hiệu lực khi dự án đã có thông tin thể loại và chưa lưu tùy chọn tắt. Kiểm tra mục Phát âm tiếng Việt với dự án Beta cũ.
- Giữ chức năng căn nhịp và lưu kết quả từng nhóm. Số câu áp dụng cho từng giọng sau khi lọc câu không cần tạo và gộp nội dung trùng khi bật căn nhịp.

## Cài đặt và kiểm thử

Sao lưu dự án trước khi nâng cấp. Đây là bản mã nguồn, chưa kèm EXE hoặc mô hình AI. Xem [hướng dẫn cài đặt](https://github.com/ryo-nhatphong/lieunhuyen/blob/v3.4.0-beta.2/docs/STUDIO_3_4.md).

Trên Cloud Linux, 168 bài đạt và 1 bài chỉ dành cho Windows được bỏ qua. Các bài kiểm thử điều tiết và khôi phục dùng phản hồi mô phỏng. Chưa đo tốc độ trên phim Huyết Hải hay dịch vụ CapCut thật.
