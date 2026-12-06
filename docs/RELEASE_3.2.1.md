# CineWeave Studio v3.2.1

Bản cập nhật giao diện và trải nghiệm thao tác dựng phim trên nền `v3.2` (`a1df363`).

## Điểm mới
- **Phong cách Adobe Premiere Pro (Spectrum 2 — Darkest):**
  - Hệ token dùng chung `frontend/tokens.css` áp dụng thống nhất cho khung Tab, 4 công đoạn (`Tải video`, `Dịch video`, `Biên tập`, `Upload`) và panel kiểu phụ đề.
  - Nền trung tính tối (`#0F0F0F` / `#1D1D1D` / `#2A2A2A`), nút chính bo pill Spectrum Blue (`#1473E6` / `#2680EB`), timecode và vạch phát CTI xanh Spectrum (`#4B9CF5` / `#2680EB`), độ tương phản chữ ≥ 4.5:1 (WCAG 2.1 AA).
  - Giữ nguyên màu thật của video, thumbnail và màu phụ đề người dùng chọn trong preview và đầu ra.
- **Thanh công cụ gọn, không tràn ngang ở cửa sổ nhỏ (`1040×660`):**
  - Nhóm lệnh theo Dự án, quy trình `1 Tách SRT → 2 Dịch phim → 3 Lồng tiếng`, nút đóng/mở 2 panel (`[` / `]`), menu `Thêm` (Hoàn tác/Làm lại, bố cục, tải `.SRT`, chuyển công đoạn) và nút `Xuất`.
  - Giảm tràn ngang tại `1040×660` từ `406 px` xuống `0 px`, ưu tiên diện tích Program Monitor.
- **Timeline NLE 4 track rõ ràng (`V1`, `FX`, `T`, `A1`):**
  - Phân biệt 4 track `Video gốc`, `Vùng mờ`, `Phụ đề`, `Giọng CapCut` bằng mã track, bảng màu Spectrum Label Palette dịu mắt, đường biên và họa tiết; clip đang chọn viền trắng nổi bật; cuộn ngang độc lập trong vùng timeline.
- **Lược bỏ chữ thừa & nâng khả năng truy cập:**
  - Rút gọn các nhãn và đoạn giải thích rườm rà; gập hướng dẫn dài vào `<details>` hoặc tooltip.
  - Thay emoji trên nút bằng icon SVG đơn sắc kèm `aria-label` và `aria-pressed`; đảm bảo focus ring rõ và đóng menu `Thêm` bằng `Escape`.

## Cài trên Windows
Dùng lại toàn bộ launcher và thư viện của `v3.2`. Mã phiên bản tại `/api/health` là `3.2.1`.
