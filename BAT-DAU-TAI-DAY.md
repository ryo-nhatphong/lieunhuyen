# CineWeave Studio v3.3.3 · Dịch kiểu cũ

Giữ nền QA33 và khôi phục cách dịch cũ cho Gemini/DeepSeek; không dùng AI Local, không ép dịch ngắn thêm. Xem `docs/QA34-DICH-KIEU-CU.md` và báo cáo QA33 ở `docs/QA33-KIEM-LOI.md`.

## Mở trên Windows

1. Giải nén vào **thư mục mới**, không chép đè bản đang dùng. Đóng bản cũ trước khi mở bản này.
2. Chạy `Cai_Dat_Tat_Ca.bat` trong thư mục đã giải nén. Tùy chức năng, có thể cần thiết lập lại kho, khóa API hoặc cookie bằng giao diện. ZIP chỉ có mã chương trình và từ điển có sẵn; không chứa dữ liệu dự án, cookie, khóa API hay kho cá nhân.
3. Thử trên bản sao của một dự án ngắn trước. Không chuyển đổi hoặc thay thế kho/ứng dụng đang dùng chỉ để thử giao diện.

## Các nâng cấp được giữ từ QA33

- **An toàn dữ liệu.** Gộp video giữ nguyên các tập nguồn. Khi dịch lại câu đã có bản dịch, app lưu điểm khôi phục; trong Lồng tiếng → **Điểm khôi phục dự án** có thể tạo bản sao, không đè bản hiện tại. Điểm chỉ lưu thông tin và tham chiếu media; khôi phục báo rõ nếu video/giọng đã mất và cần đủ chỗ để chép media. Không khôi phục lịch sử xuất thành phẩm.
- **An toàn khi đồng bộ kho.** Trước khi gộp gói tải về, sao lưu SQLite nhất quán và lưu SHA-256 trong `data/knowledge/snapshots`. Đẩy gói kho chỉ cho repo riêng tư. App tải gói mới dưới tên tạm, tải lại để đối chiếu byte và đổi tên sang phiên bản có thể đọc sau khi xác minh. Không xóa gói cũ, kể cả khi upload lỗi. Máy chạy bản cũ vẫn đọc gói tên cố định nếu có, không thấy các gói mới. Nên tránh đẩy đồng thời từ nhiều máy: kiểm tra trước công bố không phải khóa phân tán. Không tự xóa các bản sao/gói cũ.
- **Chỉ tạo lại giọng khi cần.** Dùng **Kiểm tra giọng** để xem câu mất giọng, nội dung/giọng đã đổi, cần căn thời gian hoặc tạo lỗi. Dùng **Chỉ cập nhật giọng cần thiết** để chạy lại; chỉ thay đổi thời điểm có thể dùng bộ căn nhịp thay vì gọi TTS. Giọng không có dấu xác minh được giữ và đánh dấu riêng; chọn từng câu để tạo lại nếu muốn. Nút nghe thử phát tối đa ba câu đã có giọng từ vị trí chọn, không gọi nhà cung cấp.
- **Kiểm và xuất thử.** Hộp xuất có **Kiểm trước khi xuất**, **Xuất thử 45 giây** từ vị trí đang xem (hoặc tới hết phim) và **Chỉ dùng CPU khi mã hóa**. Kiểm tra báo thiếu video, đường dẫn/dung lượng hoặc các câu có vấn đề. Xuất thử chạy đường xuất thật và giải mã hình/tiếng. Kết quả phân biệt copy luồng, cache hoặc encoder đã dùng. Bản nhanh giữ hình gốc và không áp vùng mờ.
- **Nguồn bản dịch.** Các câu mới xử lý có nhãn nguồn. Bấm nhãn để xem lý do thực tế; những câu từ trước có thể không có nhãn. Sửa riêng ô tiếng Việt không cập nhật kho. Dùng nút **Duyệt câu** nếu muốn lưu bản dịch theo ngữ cảnh.

## Kiểm chứng và giới hạn

- Các ca TTS và GitHub dùng dữ liệu giả lập. Ca 1.000 câu: sửa 3 câu chỉ gọi sinh giọng cho 3 câu; đổi màu chữ không gọi sinh giọng. Kho SQLite đang có WAL được sao lưu đúng; gói tải về không đúng checksum không được công bố.
- Clip có hình, tiếng và phụ đề được tạo và giải mã bằng FFmpeg/libx264. Kiểm giải mã không tự chứng minh độ khớp hình/tiếng của phim thật.
- Chưa cài hoặc chạy GPU trên AYA; chưa dùng API/cookie thật và chưa đồng bộ GitHub thật. Chưa đo tỷ lệ dùng lại nhầm/độ trễ trên tập phim riêng đã duyệt.
- Tên nhãn một số mục nâng cấp mới hiển thị tiếng Việt. Xem ghi chú bản phát hành tại `docs/RELEASE_v3.3.3.md`.

Xem kết quả kiểm thử của phiên bản trong ghi chú phát hành.
