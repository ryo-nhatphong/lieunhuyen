# CineWeave Studio 3.4.0 beta

Bản mã nguồn chạy trên Cloud Linux, phát triển từ hotfix 3.3.6 tại commit 405ef20. Giữ một bản sao dự án trước khi thử các tính năng thay đổi phụ đề hoặc giọng đọc.

## Chạy bản web

Dùng Python 3.12 và cài FFmpeg cùng FFprobe trên PATH. Từ thư mục chứa README, chạy các lệnh sau.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-cloud.txt
PYTHON="$PWD/.venv/bin/python" bash start_cloud.sh
```

Mở http://127.0.0.1:8102 trên máy chạy ứng dụng. Thư mục mặc định là ../cineweave-data, file xuất ở thư mục con exports. Có thể đặt PORT, CINEWEAVE_WORK_DIR và CINEWEAVE_EXPORT_DIR trước khi chạy. Giữ máy chủ trên localhost vì ứng dụng có quyền đọc và ghi dữ liệu cục bộ.

## Thành phần tùy chọn

Cấu hình CPU đã thử trên Linux dùng các gói sau.

```bash
.venv/bin/python -m pip install torch==2.5.1+cpu torchaudio==2.5.1+cpu --index-url https://download.pytorch.org/whl/cpu
.venv/bin/python -m pip install -r requirements-studio.txt
```

Demucs cần tải trọng số htdemucs. Dùng CW_WHISPER_MODEL để trỏ đến thư mục mô hình faster-whisper đã tải. Bản ZIP không kèm trọng số. Khi thiếu mô hình, chọn ngôn ngữ thủ công và dùng chế độ quét nhanh. Bộ kiểm tra check_env.py còn kiểm tra thành phần desktop PyQt6 và PyQt6-WebEngine.

## Quy trình và thay đổi

1. Nhập video vào dự án. C3 xử lý đường dẫn Douyin, tải qua yt-dlp và kiểm tra tệp. Chỉ dùng nội dung bạn được phép xử lý.
2. Mở Studio trên thanh công cụ. Trong Audio Studio, quét nhanh để tìm vùng nghi có nhạc hoặc dùng Demucs để tách giọng và nền. Chọn vùng, giảm âm lượng hoặc lọc rồi nghe lại. Có thể dùng vocals.wav khi tách lời và cleaned_audio.wav khi xuất. Kiểm tra tiếng động nền trước khi giữ kết quả.
3. C6 chia đoạn 60–600 giây theo khoảng lặng FFmpeg, chồng biên và quy đổi thời gian về nguồn. Kiểm tra vùng thiếu thoại và gợi ý OCR, chạy lại đoạn nghi lỗi. Dữ liệu phục hồi nằm trong .stt của dự án, gồm before.json. Tránh dọn cache khi còn cần khôi phục.
4. Dịch phim rồi bật chuẩn hóa giọng đọc C5 và để chế độ số tự động. Thể loại của cảnh được ưu tiên trước thể loại phim. Với cổ trang và tiên hiệp, 10.000 linh thạch được đọc là “một vạn linh thạch”. Phim hiện đại đọc “mười nghìn linh thạch”. Phụ đề giữ nguyên. Kiểm tra tên riêng, từ điển và cách đọc trong bảng xem trước trước khi tạo lại giọng.
5. Lồng tiếng dùng mặc định một batch API tại một thời điểm, có thể nâng lên ba. Khi bị giới hạn, hệ thống chờ và tránh chia nhỏ batch để gửi tiếp. Bật khóa giọng nếu cần giữ giọng đã chọn. Kiểm tra lại file giọng cũ thiếu thông tin khi nội dung chuẩn hóa thay đổi.
6. C4 có 18 kiểu chữ thuộc 7 họ font cùng giấy phép trong assets/font-licenses. Có thể thêm TTF/OTF, đánh dấu yêu thích, tạo lớp chữ hoặc logo, kéo, căn chỉnh, khóa và đổi thứ tự lớp.
7. C1 bổ sung cấu hình chất lượng và bitrate cho bộ xuất. Trong tab Xuất video, mở Studio Clip để tạo highlight, chia tập hoặc ghép trailer từ dự án hiện tại. Không cần xuất cả phim trước. Rà lại thứ tự, mốc cắt và tỷ lệ. File clip nằm trong thư mục studio của dự án.
8. Studio hiển thị CPU, RAM, ổ đĩa và điều phối tác vụ nặng. Tạm dừng có hiệu lực tại lần cập nhật tiến độ tiếp theo.

## Dữ liệu gửi ra ngoài

Chọn phân tích clip cục bộ nếu không muốn gửi nội dung cho dịch vụ AI. DeepSeek nhận lời thoại, Gemini Vision nhận khung hình ứng viên. Shazam và ACRCloud có thể nhận mẫu âm thanh. Các dịch vụ có thể phát sinh phí. Nhận diện bài hát không xác định quyền sử dụng.

Cấu hình ACR_HOST, ACR_KEY và ACR_SECRET trong môi trường nếu dùng ACRCloud. SAMI là bộ kết nối tùy chọn cho gateway HTTPS của người vận hành qua CW_SAMI_URL và CW_SAMI_TOKEN. Gateway nhận POST JSON gồm text, voice, format mp3, sample_rate 24000, xác thực Bearer và trả audio/mpeg. Chưa có tích hợp ký yêu cầu SAMI Direct. Không đưa khóa vào mã nguồn hoặc bản ZIP.

Xem [báo cáo kiểm thử](QA_3_4.md) trước khi dùng cho phim dài.
