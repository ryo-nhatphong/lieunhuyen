# CineWeave Studio v3.4.0-beta.3

Bản nâng cấp trực tiếp từ `v3.4.0-beta.2`, bổ sung các bản vá ổn định lồng tiếng, bảo vệ bí mật cục bộ và tải nguồn video:

- **Lồng tiếng CapCut tự động (`capcut_tts_native.py`, `capcut_service.py`, `main.py`):** Nâng giới hạn batch đồng thời tối đa lên `AUTO_BATCH_LIMIT = 6` khi dự án trên 100 câu (cập nhật hiển thị tiến độ `width/6 batch`), giữ cơ chế hạ nhịp khi bị giới hạn tốc độ.
- **Bảo vệ API Key & Cookie cục bộ (`key_vault.py`, `main.py`, `bilibili_service.py`):** Mã hóa DPAPI cho `settings.json` và cookie cục bộ (`save_local_secret`/`read_local_secret`), giới hạn truy cập local-only cho `/api/settings*`, kèm file `data/api_keys.vault` đã mã hóa.
- **Tải video, phụ đề & render (`douyin_service.py`, `media_downloader.py`, `subtitle_engine.py`, `render_service.py`, `workspace_api.py`, `app.js`):** Bổ sung hỗ trợ Douyin (`douyin_service.py`), cải thiện xử lý phụ đề, render và giao diện.

## Cài đặt và kiểm thử

Sao lưu dự án trước khi nâng cấp. Đây là bản mã nguồn, chưa kèm EXE hoặc mô hình AI. Xem [hướng dẫn cài đặt](https://github.com/ryo-nhatphong/lieunhuyen/blob/v3.4.0-beta.3/docs/STUDIO_3_4.md).
