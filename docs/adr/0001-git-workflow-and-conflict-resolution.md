# ADR-0001: Quy trình Git và Nguyên tắc Giải quyết Xung đột cho Nhánh `lieunhulong`

* **Trạng thái (Status):** Đã chấp thuận (Accepted)  
* **Ngày tạo (Date):** 2026-11-14  
* **Nhánh làm việc (Active Branch):** `lieunhulong`  
* **Kho lưu trữ (Repository):** `ryo-nhatphong/lieunhuyen`  


> ⚠️ **Đã thay thế một phần (2026-12-06):** §2.1 (chỉ làm trên `lieunhulong`) và §2.3 (bỏ fetch, AI tự giải quyết xung đột không cần hỏi) **không còn hiệu lực** — xem `docs/adr/0002-release-safety.md` và `RELEASE_RULES.md` (luật v3.1).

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

### 2.3. Quy tắc đẩy nhanh trực tiếp (Fast Direct Push - Đã cập nhật)
* **Bỏ bước kiểm tra/fetch tốn thời gian:** Không chạy fetch kiểm tra xung đột rườm rà trước khi push để tránh nghẽn mạng và lãng phí thời gian.
* Khi có lệnh push từ người dùng, thực hiện đẩy thẳng trực tiếp lên remote (`git push origin lieunhulong`).
* Chỉ xử lý xung đột trong trường hợp git từ chối push do non-fast-forward; khi đó AI Assistant tự giải quyết mà không cần hỏi người dùng.

### 2.4. Quy chuẩn chỉ lưu mã nguồn (Source-Only Policy & Giới hạn 100MB)
* Kho lưu trữ chỉ chứa mã nguồn (code, script, tài liệu, template), tuyệt đối không commit thư mục nhị phân runtime (`runtime/`), file tạm (`cache/`, `exports/`, `data/projects/`) hoặc file sinh tự động (`.mp3`, `.mp4`).
* Tuân thủ giới hạn file của GitHub (không chứa bất kỳ file nào vượt quá 100MB).

### 2.5. Quy tắc kiểm tra tính toàn vẹn môi trường khi tải về (Runtime & Host Integrity Check)
* **Bối cảnh:** Do kho lưu trữ tuân thủ quy chuẩn Source-Only (loại bỏ thư mục binary runtime >800MB để đảm bảo giới hạn <100MB của GitHub), khi người dùng clone hoặc tải repository này về máy mới, máy tính có thể chưa có sẵn môi trường Python hoặc file thực thi.
* **Quy chuẩn bắt buộc:**
  1. Mọi entry point khởi chạy (`start_cineweave.bat`, `CineWeave_Panel.bat`, `control_panel.py`) bắt buộc phải tích hợp bước kiểm tra tính toàn vẹn (Integrity Check) trước khi chạy.
  2. **Kiểm tra file chạy exe (Python Runtime):** Phải tìm kiếm lần lượt runtime di động nội bộ (`runtime\python\pythonw.exe`), runtime chia sẻ (`..\CineWeaveStudio_v1\runtime\python\pythonw.exe`) và Python hệ thống (`pythonw` / `python`). Nếu không tìm thấy, **bắt buộc phải hiển thị cảnh báo (Warning Popup / MessageBox)** thông báo cho người dùng biết cần cài Python hoặc copy runtime, tuyệt đối không được tắt âm thầm.
  3. **Kiểm tra file host chạy được:** Phải kiểm tra sự tồn tại của file host máy chủ (`backend/main.py`) và giao diện (`frontend/index.html`). Nếu thiếu file host cốt lõi, phải cảnh báo người dùng kiểm tra lại mã nguồn.

### 2.6. Quy tắc khởi chạy tự động chuẩn hóa khi Clone về (Self-Bootstrapping Execution Architecture)
* **Mục tiêu:** Người dùng bất kỳ khi clone kho lưu trữ về máy chỉ cần thực hiện 1 thao tác duy nhất là nhấp đúp file chạy, hệ thống sẽ tự động phát hiện và thiết lập môi trường dựa trên bộ quy tắc để ứng dụng hoạt động ngay lập tức.
* **Quy tắc chuỗi ưu tiên phát hiện môi trường (Runtime Priority Fallback Chain):**
  1. *Cấp độ 1 (Runtime di động nội bộ):* Kiểm tra `runtime\python\python.exe` (hoặc `pythonw.exe`). Nếu có, khởi chạy ngay lập tức.
  2. *Cấp độ 2 (Môi trường ảo venv):* Kiểm tra `venv\Scripts\python.exe`. Nếu có, khởi chạy ngay lập tức.
  3. *Cấp độ 3 (Runtime chia sẻ cục bộ):* Kiểm tra runtime của bản lân cận `..\CineWeaveStudio_v1\runtime\python\python.exe`. Nếu có, tận dụng để khởi chạy.
  4. *Cấp độ 4 (Tự động thiết lập từ Python máy):* Nếu phát hiện Python trên hệ điều hành (`PATH`, `py`, hoặc các thư mục cài đặt tiêu chuẩn `AppData\Programs\Python`, `Program Files\Python`), script sẽ:
     - Tự động kiểm tra các gói thư viện (`fastapi`, `uvicorn`, `PyQt6`, `pywebview`).
     - Nếu chưa đủ thư viện: Tự động khởi tạo môi trường ảo `venv` và tự động cài đặt `pip install -r requirements.txt` một lần duy nhất trong lần khởi chạy đầu tiên.
     - Sau khi cài đặt hoàn tất, tự động chuyển quyền thực thi sang `venv\Scripts\pythonw.exe`.
  5. *Cấp độ 5 (Cảnh báo thông minh):* Nếu máy tính chưa cài bất kỳ bản Python nào, hiển thị hộp thoại Popup hướng dẫn chi tiết người dùng tải Python 3.10+ (kèm lưu ý tích chọn Add to PATH) hoặc copy runtime di động.
* **Thao tác tối giản của Người dùng (Zero-Configuration User Experience):**
  - **Bước 1:** Clone repo về máy:
    ```bash
    git clone -b lieunhulong https://github.com/ryo-nhatphong/lieunhuyen.git CineWeaveStudio
    ```
  - **Bước 2:** Nhấp đúp vào file `start_cineweave.bat` (hoặc chạy qua phím tắt Desktop tạo từ `Tao_Shortcut_Desktop.bat`).
  - Hệ thống tự động kích hoạt bộ quy tắc và đưa giao diện CineWeave Studio lên sẵn sàng tại cổng `8120`.

### 2.7. Quy tắc duy trì và bổ sung luật (Living Document & Rule Updates)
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
