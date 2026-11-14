# ADR-0001: Quy trình Git và Nguyên tắc Giải quyết Xung đột cho Nhánh `lieunhulong`

* **Trạng thái (Status):** Đã chấp thuận (Accepted)  
* **Ngày tạo (Date):** 2026-11-14  
* **Nhánh làm việc (Active Branch):** `lieunhulong`  
* **Kho lưu trữ (Repository):** `ryo-nhatphong/lieunhuyen`  

---

## 1. Bối cảnh (Context)
Dự án được phát triển song song theo mô hình cộng tác trên GitHub. Để đảm bảo tính độc lập, tránh ghi đè mã nguồn của các thành viên khác trong khi vẫn duy trì tính ổn định của mã nguồn, cần thiết lập một quy trình làm việc (Git Workflow) thống nhất giữa nhà phát triển (User) và trợ lý phát triển (AI Assistant).

---

## 2. Quyết định (Decision)

### 2.1. Nhánh làm việc cố định (Dedicated Working Branch)
* Mọi hoạt động phát triển, viết code, sửa lỗi và cập nhật tính năng mới đều được thực hiện trên nhánh **`lieunhulong`**.
* Không làm việc trực tiếp hoặc đẩy code ngoài ý muốn lên các nhánh khác (như `main`).

### 2.2. Quy tắc đẩy mã nguồn (Push Policy)
* **Chỉ đẩy khi có lệnh rõ ràng:** AI Assistant không bao giờ tự động `git push` lên GitHub sau mỗi lần sửa code.
* Chỉ thực hiện lệnh `git push` khi Người dùng (User) ra yêu cầu cụ thể (ví dụ: *"xong rồi, push lên đi"*, *"đẩy code lên github"*).

### 2.3. Quy tắc kiểm tra xung đột trước khi Push (Pre-push Conflict Check)
* Trước mỗi lần thực hiện `push`, AI Assistant có nghĩa vụ:
  1. Kiểm tra trạng thái mới nhất từ xa (`git fetch origin main`).
  2. So sánh và kiểm tra xem có xung đột (merge conflicts) giữa nhánh làm việc `lieunhulong` và nhánh chính `main` (hoặc commit mới từ remote) hay không.

### 2.4. Quy tắc tự động giải quyết xung đột (Autonomous Conflict Resolution)
* **Không cần hỏi người dùng khi gặp xung đột:** Nếu phát hiện conflict, AI Assistant chủ động phân tích ngữ cảnh của các đoạn code bị xung đột và tự động giải quyết (merge & resolve conflict) theo logic tối ưu nhất mà không làm gián đoạn người dùng bằng các câu hỏi xác nhận thủ công.
* Sau khi tự giải quyết xung đột thành công, đảm bảo mã nguồn build/chạy ổn định rồi mới hoàn tất `git push`.

### 2.5. Quy tắc duy trì và bổ sung luật (Living Document & Rule Updates)
* Tài liệu ADR này là **văn bản quy ước cố định** của dự án.
* Mọi luật mới, chỉ thị vận hành, quy chuẩn kỹ thuật hoặc điều chỉnh quy trình từ Người dùng trong tương lai sẽ được **bổ sung trực tiếp vào ADR này**.
* AI Assistant có trách nhiệm tham chiếu và tuân thủ nghiêm ngặt các quy tắc đã ghi nhận trong tài liệu này trong toàn bộ các phiên làm việc tiếp theo.

---

## 3. Hệ quả (Consequences)
* **Tích cực:**
  - Quy trình làm việc tự động hóa cao, tiết kiệm thời gian tối đa cho Người dùng.
  - Nhánh `lieunhulong` luôn ở trạng thái sẵn sàng và sạch xung đột trước khi đẩy lên remote.
  - Kiểm soát chính xác thời điểm cập nhật mã nguồn lên GitHub theo ý muốn của Người dùng.
* **Lưu ý:**
  - AI Assistant chịu trách nhiệm bảo toàn logic nghiệp vụ khi tự động hợp nhất các đoạn code xung đột.
