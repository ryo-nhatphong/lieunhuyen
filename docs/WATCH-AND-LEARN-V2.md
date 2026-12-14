# CineWeave · Watch & Learn v2

Bản thử tích lũy dựa trên QA15, giữ đủ 15 bản sửa. Không gồm bộ cài Lite hoặc Setup.exe. Không dùng kho thật trong quá trình kiểm thử.

## Sử dụng

1. Trong **Lồng tiếng → Thiết lập dịch → Watch & Learn: Thể loại và cảnh**, chọn **Tự động** hoặc một trong 14 thể loại chính: tiên hiệp/huyền huyễn, võ hiệp, cung đấu/cổ trang, tổng tài, hiện đại, học đường, trinh thám, kinh dị, khoa học viễn tưởng, game/hệ thống, hài/đời thường, hoạt hình, xuyên không, review/thuyết minh. Có thể chọn thêm tối đa 4 nhãn phụ.
2. Để đổi giọng một cảnh, nhập số câu đầu và cuối rồi **Áp dụng giọng cảnh**. Chọn một cue để gán **Người nói** và **Người nghe**. Nhãn phụ định hướng giọng, không tạo kho cho từng tổ hợp.
3. Sửa bản dịch hoặc bấm **Duyệt câu vào kho**. Chỉ dùng lại nguyên câu khi trùng chữ/ngữ cảnh, cùng bộ và cùng hai vai đã ghi rõ; xem gợi ý như tham khảo, không lấy từ bộ khác làm câu hoàn chỉnh. Tên và xưng hô có thể khóa bằng dòng `中文=Việt`. Các tập chỉ chia sẻ thuật ngữ/câu đã duyệt khi dùng cùng **Mã bộ phim**.
4. Khi gộp kho, bản AI không thay bản người đã duyệt. Nếu hai bản duyệt theo ngữ cảnh khác nhau, xem **Xem xung đột**; câu chưa xử lý không tự điền. Duyệt lại đúng câu/cảnh/vai để chọn bản dùng. Kho cũ (không có mã bộ/vai) vẫn giữ, chỉ dùng làm gợi ý nếu phù hợp, không tự giả định bối cảnh.
5. Cài trên Windows như cũ: giải nén thư mục mới, chạy `Cai_Dat_Tat_Ca.bat`. Vẫn cần kho tri thức ban đầu và thông tin dịch của bạn nếu chưa cấu hình. Không chạy đồng thời hai bản dùng chung cổng hoặc ghi vào cùng kho. Sao lưu SQLite trước khi đưa v2 vào kho đang dùng; thử trên **bản sao**. Không tự đồng bộ lên GitHub. Nếu bạn chủ động đồng bộ, pack có thể chứa cả phụ đề đã duyệt, mã bộ và tên vai, vì vậy không tải kho riêng lên repo công khai.

## Các điểm kỹ thuật

- Kho cũ giữ nguyên câu hiện hữu, tách ngày dùng khỏi ngày sửa, giữ bản xung đột lúc đồng bộ. Chỉ mục FTS5 cũ được thay bằng phiên bản dùng ID ổn định; di chuyển chỉ mục một lần, sau đó chỉ cập nhật mục thay đổi nguồn. Không cần dịch vụ vector.
- Gợi ý lọc khác dấu phủ định, số và thuật ngữ đã khóa. GitHub sync nếu người dùng chủ động gọi vẫn dùng SQLite có thể gộp bản cũ; v2 bổ sung bảng bằng migration, không ghi thử vào kho thật.
- Xem các bài test trong `tests/test_watch_learn.py`, `tests/test_tm_storage_v2.py`, `tests/test_tm_context_ui.js`.
- Kết quả kho tổng hợp máy ảo: 10.000 mục, 8 lô 250; ghi trung vị **112,24 → 8,21 ms**. Tra lô 200 theo đường legacy p95 **2,29 → 1,34 ms** trong lượt này. Bộ riêng 200 câu giữ ngoài tập ghi cố tình có 100 câu trùng chữ nhưng đổi vai/bộ: **100 → 0** tự điền sai, **0 → 100** chuyển đi dịch/duyệt lại; tra theo vai p95 **1,86 ms**. Không suy rộng tỷ lệ này ra phụ đề thật hoặc NVIDIA/Windows.
- Chạy lại benchmark kho mẫu bằng `python tools/benchmark_watch_learn.py --baseline-file <checkout-QA15>/backend/knowledge_tm.py`; lệnh chỉ tạo kho tạm và cần tệp baseline đáng tin cậy từ mã QA15 của dự án.

Chưa cài lên AYA, chưa thử dữ liệu phim thật, chưa tải kho hay thay tag GitHub.
