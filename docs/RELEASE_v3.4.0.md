# CineWeave Studio v3.4.0 (Chính thức)

Bản phát hành chính thức **v3.4.0** (nâng cấp hoàn thiện từ chuỗi `v3.4.0-beta`), đã kiểm chứng thực tế trên phim dài nhiều tập (1080p, 1.000–7.400+ câu thoại):

### Điểm nổi bật
- **Lồng tiếng SAMI Hybrid TTS siêu tốc (`sami.py`, `capcut_tts_native.py`, `capcut_service.py`):**
  - Tự động kết hợp **SAMI TTS** (`sami-normal-sg.capcutapi.com`) và **CapCut TTS dự phòng cùng giọng** (`auto_sami`), đạt tốc độ ổn định **~290–300 câu/phút** với tỷ lệ lỗi 0% trên các dự án hàng nghìn câu.
  - Giữ đường dẫn MP3 fast-path, cơ chế circuit-breaker thông minh và dời giãn nhịp tự động khi gặp giới hạn.
- **Pacing v2 & Visual Split trực quan trên Timeline (`pacing_engine.py`, `app.js`, `styles.css`):**
  - Cân bằng tốc độ giọng đọc và giãn hình mượt mà để không phải tua giọng quá nhanh.
  - Tự động chia khối trực quan trên track Video (`1.0x`, `0.80x · +0.5s`, ...), hiển thị thời lượng tổng sau giãn hình và thanh badge bấm nhảy nhanh tới các đoạn bị chậm / quá tải ngay sau khi lồng tiếng xong.
- **Két khóa mã hóa trọn gói (`key_vault.py`, `data/api_keys.vault`, `main.py`):**
  - Tích hợp mã hóa đầy đủ **Gemini API keys, DeepSeek API key, Bilibili cookie và bộ khóa SAMI** trong `data/api_keys.vault` (không lộ khóa trần trong mã nguồn hay API phản hồi).
  - Trên Windows hoặc Cloud Linux, chỉ cần mở khóa két một lần là toàn bộ dịch + tải 1080p + SAMI Hybrid TTS sẵn sàng hoạt động ngay.
- **Tải video Bilibili & Cloud Linux ổn định hơn (`bilibili_service.py`, `media_downloader.py`):**
  - Bổ sung retry tự động cho các API Bilibili (`b23.tv`, `view`, `playurl`), mở rộng timeout và tự xoay qua các mirror `backupUrl` khi CDN chính gặp timeout/403.
  - Tự trỏ CA bundle (`certifi`), chuyển tiếp cookie Bilibili sang `yt-dlp` và tự dự phòng khi gặp lỗi chứng chỉ SSL trên môi trường cloud Linux.
- **Giao diện tối giản & chuẩn 100% đa ngôn ngữ (`index.html`, `tabs.html`, `i18n.js`, `styles.css`):**
  - Gỡ bỏ hoàn toàn tab Audio Studio / quét bản quyền không dùng đến, tinh gọn tên chức năng và hoàn thiện 100% tiếng Anh khi chuyển chế độ `EN`.

## Cài đặt và nâng cấp

- `/api/health` trả phiên bản **`3.4.0`**.
- Sao lưu dự án trước khi nâng cấp. Xem [hướng dẫn cài đặt](https://github.com/ryo-nhatphong/lieunhuyen/blob/v3.4.0/docs/STUDIO_3_4.md).
