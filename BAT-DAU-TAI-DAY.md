# Bắt đầu với CineWeave Studio 3.4.2

## Cài đặt trên Windows

1. Đóng bản cũ, sao lưu dự án đang làm và giải nén toàn bộ gói ZIP vào thư mục mới. Giữ nguyên cấu trúc thư mục bên cạnh `CineWeaveStudio.exe`.
2. Kết nối Internet và chạy `Cai_Dat_Tat_Ca.bat`. Nếu bước cài Python tự động thất bại, cài [Python 3.13 cho Windows](https://www.python.org/downloads/windows/) bản x64 rồi chạy lại bộ cài.
3. Khi cài đặt hoàn tất, mở `CineWeaveStudio.exe` hoặc chạy `start_cineweave.bat`. Nếu ứng dụng chưa mở, dùng tệp BAT để xem thông báo lỗi.

## Thử với một đoạn phim ngắn

1. Chọn một video và nhập tệp SRT. Nếu phụ đề đã nằm trong hình, chọn vùng chứa chữ rồi chạy OCR.
2. Kiểm tra lời thoại và mốc thời gian. Cấu hình khóa API trong ứng dụng nếu dịch vụ dịch yêu cầu.
3. Dịch thử, tạo giọng đọc và nghe lại trước khi xuất video.
4. Bấm **+** để mở dự án khác. Chuyển tab vẫn giữ tác vụ đang chạy. Đóng tab sẽ hủy tác vụ của tab đó.

## Kiểm tra gói tải về

Gói Windows trên [trang phát hành](https://github.com/ryo-nhatphong/lieunhuyen/releases/tag/v3.4.2) có launcher 3.4.2.0 chưa ký số. Để kiểm tra tệp, mở PowerShell trong thư mục đã giải nén và chạy lệnh sau.

```powershell
Get-FileHash .\CineWeaveStudio.exe -Algorithm SHA256
```

Đối chiếu kết quả với `SHA256SUMS.txt` trong cùng thư mục. Nếu khác nhau, dừng cài đặt và tải lại từ trang phát hành.
