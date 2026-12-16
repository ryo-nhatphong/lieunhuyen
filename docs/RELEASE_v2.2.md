# CineWeave Studio v2.2 · 2026-12-16

Bản phát hành dựng trên `v2.1-hotfix2` (`5973170`), giới thiệu động cơ **Hybrid Song Song thông minh**.

* **Bộ phân loại Khó/Dễ trên CPU (`backend/hybrid_router.py`):** Phân tách câu Dễ (≤35%) / Khó (≥65%) trong ~25ms cho 3.600 câu; tự đẩy câu có nhân vật mới chưa khóa Glossary hoặc khẩu ngữ/lỗi STT sang API.
* **Local AI khóa cứng JSON (`backend/local_llm_service.py`):** Ưu tiên `qwen3.5:9b`, mồi văn phong từ lượt API đầu tiên, tra động `VietPhrase.txt` + 35 danh xưng xác thực từ `.db`, 1-shot micro-retry và Cổng kiểm định gộp lô đẩy ngược `escalated_buf`.
* **Kiểm chứng:** Stress test 1.241 câu Dễ *Linh Hoa* đạt **96.78%** vượt cổng, 100% đúng Glossary, 0 sót chữ Hán.
