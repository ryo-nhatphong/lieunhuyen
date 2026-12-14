# CineWeave Studio v3.3.3 · 2026-12-14

Bản độc lập trên nền QA34, dành cho Windows 10/11 x64. Giải nén vào thư mục mới, chạy `Cai_Dat_Tat_Ca.bat`, sau đó mở bằng `start_cineweave.bat`. Không cần Ollama hay tải kho dịch. Tự cấu hình khóa API của nhà cung cấp bạn chọn.

- **Dịch kiểu v3.3.2 gốc với Gemini hoặc DeepSeek:** khôi phục cách dùng hướng dẫn, ngữ cảnh và chia lô. Không ép câu ngắn thêm, không đổi model mặc định. Mặc định chừa nguyên lời dịch đã có và không dùng AI Local.
- **Kho dịch tùy chọn:** giữ tên Hán–Việt, thuật ngữ đã khóa và câu đã duyệt theo đúng ngữ cảnh. Không tự tải hoặc dùng ví dụ chưa duyệt làm mẫu.
- **Timeline và dữ liệu:** bảo vệ bản sửa tay, lưu điểm khôi phục trước khi dịch đè, giữ dự án nguồn khi gộp và bảo vệ khi chuyển tab/dự án.
- **Lồng tiếng và xuất:** mở Rà tên nhanh hơn, chỉ tạo lại giọng chỗ đã đổi; xử lý cách đọc “vi/VI”. Có kiểm trước khi xuất và xuất thử 45 giây; nối nhanh giữ luồng hình nguồn.

Gói phát hành không có két khóa, cookie, cấu hình cá nhân, kho dịch hay dữ liệu dự án. Từ điển Hán–Việt có sẵn. `/api/health` trả phiên bản `3.3.3`.

Kiểm trên Linux cùng `check_env.py`/HTTP và bộ hồi quy Python/JavaScript. Ca dành riêng cho Windows không chạy ở môi trường này. Không kết luận về GPU Windows hay chất lượng đầu ra Gemini/DeepSeek chỉ từ phép thử giả lập. Dịch vụ có thể để trống câu; kiểm số câu thực nhận trước khi lồng tiếng.
