# CineWeave QA33: kiểm lỗi bản QA32

Bản đối chứng: QA32 `707dec4`. Đã giữ nguyên bản QA32 và gói ZIP cũ. Mỗi lỗi dưới đây có ca thử tái hiện trên bản trước khi sửa và chạy lại sau bản vá riêng.

## Đã sửa & xác minh PASS

| Mã | Vị trí | Nguyên nhân gốc & bản vá | Kiểm chứng |
|---|---|---|---|
| QA33-01 | `backend/main.py:2149` | Dịch nền ghi đè bộ câu đã thay đổi trong tab khác. Đối chiếu trạng thái dưới khóa dự án ở điểm lưu và lúc kết thúc; nếu xung đột trả 409, giữ chỉnh sửa của người dùng. Sửa màu phụ đề không cản lưu bản dịch. | `test_qa33_audit.py -k translation` |
| QA33-02 | `backend/main.py:878` | Sau khi kéo/đổi thời điểm câu, lần căn nhịp sau vẫn dùng mốc gốc cũ và kéo câu trở lại. Lưu mốc mới theo thao tác timeline và vô hiệu hóa sơ đồ căn đã lỗi thời. | `test_qa33_audit.py -k dragged`; `test_qa_pacing_drift.py` |
| QA33-03 | `backend/main.py:2457` | Chế độ cập nhật giọng bỏ qua cả việc căn nhịp nếu không có câu cần tổng hợp, nên tắt giảm tốc video không có tác dụng. So sánh tùy chọn đã dùng để tính lại nhịp bằng giọng hiện có. | `test_qa33_audit.py -k slowdown`; `test_batch_tts_regression.py` |
| QA33-04 | `backend/video_merge.py:92`, `backend/workspace_api.py:220` | Tác vụ gộp tiếp tục sau gián đoạn coi một MP4 không rỗng là thành công dù file hỏng. Kiểm header và giải mã đoạn đầu của cả hình và tiếng trước khi công bố. Không xóa tập nguồn hay ghi đè file kết quả nghi hỏng. | `test_video_merge.py`, gồm cả gộp thật bằng FFmpeg và file hỏng giả lập |
| QA33-05 | `backend/main.py:3145` | Tải nhạc nền mới sử dụng cùng tên file, khiến điểm phục hồi cũ mở nhầm nhạc mới. Tách tên file mỗi lần tải, ghi xong rồi gắn vào dự án; bản cũ vẫn được giữ. Không thể lấy lại các byte đã bị ghi đè từ trước bản vá. | `test_qa33_audit.py -k bgm` |

Cách chạy Python: `python -m unittest discover -s tests -p 'test_*.py'`. Riêng từng file, thay mẫu bằng tên trong bảng và có thể nối `-k <từ khóa>`. Chạy JavaScript: `node --test tests/test_*.js`.

- **137 test Python đạt**, 1 bỏ qua (Windows DPAPI); **15 JavaScript đạt**, không có ca thất bại.
- **Giao diện Qt WebEngine:** qua nhãn nguồn bản dịch, cảnh báo thiếu giọng và xuất thử CPU rồi giải mã.
- **Hình/tiếng 1080p:** cắt giữa GOP, không ở keyframe; cả chế độ CPU và copy đều giữ đúng dấu màu đỏ/440 Hz, xanh/880 Hz tại các điểm kiểm, và giải mã hết đoạn được. Đây là video tổng hợp, không phải phim thật.
- Các test kho dùng API GitHub giả lập; các test sinh giọng không gọi nhà cung cấp thật.

## Bỏ qua / Cần người kiểm tra

Không có bản vá nào phải hoàn tác. Chưa kiểm được GPU, DPAPI, giọng CapCut thật hoặc xuất phim nhiều giờ trên AYA. Chưa cài bản này trên AYA và chưa phát hành lên GitHub.

## Tóm tắt git diff --stat (chỉ mã và test)

```
backend/main.py           | 100 ++++++++++++++++++++++++++++------
backend/video_merge.py    |  20 +++++++
backend/workspace_api.py  |   3 +-
tests/test_qa33_audit.py  | 134 ++++++++++++++++++++++++++++++++++++++++++++++
tests/test_video_merge.py | 15 ++++++
5 files changed, 254 insertions(+), 18 deletions(-)
```
