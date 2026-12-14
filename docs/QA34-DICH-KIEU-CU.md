# QA34 — Dịch kiểu cũ trên nền QA33

Từ QA33 (`dc5058b`), khôi phục cách gửi yêu cầu dịch đám mây của v3.3.2 (`cb4653d`): prompt chính, cách dùng ngữ cảnh liền trước/liền sau, từ điển tên và cách chia lô. Không thêm yêu cầu rút ngắn lời dịch hoặc đổi model mặc định; lựa chọn Gemini/DeepSeek và cơ chế dự phòng bên trong từng nhà cung cấp giữ nguyên.

- Giữ bản dịch đã có theo mặc định. Nếu chủ động dịch lại, vẫn áp dụng điểm khôi phục và bảo vệ chỉnh sửa đồng thời của QA33.
- Gemini và DeepSeek là hai lựa chọn riêng. Dữ liệu dự án cũ ghi Hybrid đi thẳng đến nhà cung cấp tương ứng; yêu cầu chỉ dùng AI Local bị từ chối, không âm thầm gửi nội dung lên đám mây. Giao diện không dò Ollama. Bối cảnh tự sinh cũ không rõ nguồn không được tái dùng trong đường dịch này.
- Giữ tên/thuật ngữ đã khóa và chỉ dùng lại nguyên câu đã duyệt khi khớp ngữ cảnh. Không lấy ví dụ/hướng dẫn từ kho chưa duyệt và không tự lưu bản dịch mới thành mẫu. Kho là tùy chọn, không chặn khởi động nếu trống. Nhãn cảnh và vai nói/nghe vẫn có thể dùng khi xét duyệt trong kho; không thêm làm chỉ dẫn văn phong vào từng câu gửi đi.
- Giữ nguyên tách lời, Timeline, lồng tiếng, kiểm tên, xuất video, khôi phục và đồng bộ của QA33. Chưa sửa lỗi phản hồi thiếu câu trong lần đổi văn phong này.

## Kiểm chứng

- Đối chiếu 14 lời gọi giả lập trên hai bộ đầu vào thật đã dùng ở A/B (82 + 120 câu, cho mỗi nhà cung cấp): yêu cầu giống từng byte bản gốc khi cố định bối cảnh, kho trống và tắt tự học ở đối chứng. Không đánh đồng prompt giống với đầu ra Gemini/DeepSeek luôn giống nhau.
- 141 test Python đạt, 1 bỏ qua vì yêu cầu Windows; 15 test JavaScript đạt. Ca riêng bao gồm tên khóa, câu đã duyệt, bản dịch đã có, alias Hybrid đúng nhà cung cấp, không truy vấn Ollama cả khi thiếu khóa, và không gửi mẫu chưa duyệt.
- Không dùng lại API thật để kiểm bản vá. Không cài lên AYA, không đẩy GitHub. ZIP không chứa khóa API, cookie, file két hay dữ liệu dự án.
