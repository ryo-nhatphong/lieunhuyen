# CineWeave Studio v3.1 — 2026-12-05

- Một cửa sổ duy nhất với thanh workspace tab cố định: thêm, chuyển, đóng tab.
- Dữ liệu, timeline, cấu hình và tác vụ độc lập theo tabId. Chuyển tab giữ tác vụ nền; đóng tab chỉ hủy tác vụ thuộc tab đó.
- Sửa Cancel lồng tiếng: dừng các worker TTS đang chờ mạng, bỏ các câu chưa chạy, giữ câu đã hoàn thành.
- Sửa Cancel xuất video: dừng FFmpeg ngay cả khi luồng tiến độ im lặng, hủy cả bước trộn âm thanh và dọn đầu ra dở dang. Không báo xuất thành công khi đã hủy.
- Bao gồm cải tiến tải Bilibili, Gemini và ghép video từ bản làm việc hiện tại.
- Bộ cài độc lập, constraints Windows x64/Python 3.13 và launcher 3.1.0.0. Kho tri thức phân phối riêng qua `knowledge-latest`.

Kiểm chứng: hồi quy backend, kiểm thử HTTP theo tab và hủy tiến trình thật; UI Qt kiểm tra một QMainWindow, giữ DOM khi chuyển tab, state riêng và tái sử dụng instance. Kiểm thử TTS bị treo dùng tiến trình giả lập, không gọi dịch vụ có tính phí; FFmpeg được chạy thật.

Để cài mới: giải nén toàn bộ gói, chạy `Cai_Dat_Tat_Ca.bat`, tải kho tri thức khi được yêu cầu, rồi chạy `CineWeaveStudio.exe` hoặc `start_cineweave.bat`.
