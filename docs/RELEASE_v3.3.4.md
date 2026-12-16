# CineWeave Studio v3.3.4 · 2026-12-16

Bản cập nhật độc lập dựng trực tiếp trên nền `v3.3.3` (`79186e8`).

* **Tách riêng 2 thư mục mặc định `Temp` và `Exports` (`backend/config.py`, `backend/main.py`):**
  * Trên máy thuộc hệ sinh thái AI Local (có `E:\Trash`): tự động tách `E:\Trash\CineWeave_Temp\<app>` (tạm/làm việc) và `E:\Trash\CineWeave_Exports` (thành phẩm xuất).
  * Trên máy mới clone độc lập từ GitHub (không có `E:\Trash`): tự tạo sẵn 2 thư mục riêng `<thư_mục_clone>\temp\` và `<thư_mục_clone>\exports\` ngay trong thư mục gốc dự án (đã thêm `temp/` vào `.gitignore`).
* **Định dạng thư mục xuất đồng nhất theo ngày giờ:** Mọi bản xuất chính thức lưu theo mẫu `<thư_mục_xuất>\<YYYYMMDD_HHMMSS>_<tên_phim>\<tên_phim>.mp4` (kể cả khi người dùng đổi nơi xuất tùy chọn); bản xuất thử 45 giây giữ trong `Temp`.

Kiểm chứng: `py_compile` + kiểm thử trực tiếp `_dated_export_target` cả mặc định lẫn đường dẫn tùy chọn trên worktree sạch.
