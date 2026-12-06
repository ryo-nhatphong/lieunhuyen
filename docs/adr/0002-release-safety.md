# ADR-0002: An toàn phát hành — cách ly phiên bản, tag bất biến, không tự xử lý xung đột

* **Trạng thái:** Đã chấp thuận · **Ngày:** 2026-12-06 · **Thay thế một phần:** ADR-0001 §2.1, §2.3
* **Chi tiết vận hành:** `RELEASE_RULES.md` (luật v3.1)

## Bối cảnh
ADR-0001 cho phép bỏ `fetch` trước khi đẩy và để AI **tự giải quyết xung đột không cần hỏi**, đồng thời coi `lieunhulong` là nhánh làm việc duy nhất. Từ 2026-12-05 mỗi phiên bản có nhánh riêng và repo là công khai; tự gộp xung đột có thể ghi đè code người khác, còn token đặt trong URL remote có nguy cơ lộ.

## Quyết định
1. Mỗi phiên bản một nhánh cùng tên (`v2.1`, `v2.1-hotfix`, `v3.0`, `v3.1`…); không đẩy `main`/`lieunhulong` trừ khi người dùng nêu rõ. *(thay §2.1)*
2. Tag đã phát hành bất biến; cấm force-push/xóa tag hoặc nhánh phát hành. Sửa bản cũ = commit mới trên nhánh đó, hoặc tag mới.
3. Trước khi đẩy: `git fetch` và chỉ đẩy fast-forward; bị từ chối → dừng, hỏi người dùng. *(thay §2.3)*
4. Không lưu token trong URL remote, code, commit hay log; dùng Git Credential Manager.
5. Đẩy kho tri thức (`knowledge_pack.zip`) lên Release công khai phải được người dùng xác nhận trong lượt đó.

## Hệ quả
Một lần đẩy tốn thêm một lệnh `fetch`, nhưng không thể ghi đè lịch sử hay dời bản đã phát hành; người tải bản cũ luôn nhận đúng mã đã phát hành.
