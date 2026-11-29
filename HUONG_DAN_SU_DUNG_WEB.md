# Hướng dẫn sử dụng EcoStream Web

Hướng dẫn này mô tả luồng khảo sát hiện hành. Phạm vi tự động hóa còn giới hạn; người dùng cần kiểm tra mọi dữ liệu trước khi tính và sử dụng kết quả. Xem [README.md](README.md) để biết phạm vi, cài đặt và danh mục tài liệu nguồn.

## 1. Khởi chạy

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m ecostream.app
```

Mở địa chỉ được in ra khi máy chủ khởi động, thông thường `http://127.0.0.1:8000/`. Dùng `Ctrl+C` để dừng. Các trang chính:

- `/` — giao diện tải chứng từ, rà soát biểu và kết quả.
- `/docs` — tài liệu API của luồng khảo sát.

Trang `/monitor` dành cho phát triển/debug pipeline cũ, không cần thiết cho người dùng app.

EcoStream là **ứng dụng web**; không còn bản desktop/offline. Không có gói Pro hay mã bản quyền.

**Đăng nhập:** trên bản triển khai, mở địa chỉ web và nhập **mã truy cập** của doanh nghiệp (quản trị viên cấp qua `ECOSTREAM_ORG_KEYS`). Mỗi doanh nghiệp chỉ thấy các đợt kiểm kê của mình. Phiên đăng nhập kéo dài 12 giờ; bấm "Đăng xuất" ở thanh bên khi dùng máy chung. Trong môi trường phát triển (không đặt khóa nào), ứng dụng không yêu cầu đăng nhập.

## 2. Tạo biểu khảo sát

1. Điền tên doanh nghiệp, cơ sở, năm báo cáo và các thông tin chung nếu có.
2. Chọn/tải một hoặc nhiều chứng từ.
3. (Tùy chọn) Bật **"Dùng AI đọc PDF scan / ảnh hóa đơn"** và tích ô đồng ý gửi chứng từ tới nhà cung cấp AI. Nếu thấy cảnh báo **Free Tier**, chỉ dùng dữ liệu giả lập/kiểm thử.
4. Bấm tạo khảo sát. Nếu bật AI, khung **"Che thông tin trước khi gửi cho AI"** hiện ra với từng ảnh/trang PDF scan: kéo chuột (hoặc kéo tay trên điện thoại) để tô đen tên, mã số thuế, địa chỉ, số điện thoại, số tài khoản. Giữ lại ngày/kỳ hóa đơn và bảng hàng hóa để AI đọc được. Ảnh trong khung chính là ảnh sẽ gửi đi. Bấm **Hủy** để quay lại mà không gửi gì. Chứng từ có chữ được đọc ngay; PDF scan và ảnh được AI đọc ở chế độ nền, thanh tiến độ hiện ở bước 3 ("AI đang đọc chứng từ 2/5…"). Nếu AI lỗi, bấm **Thử lại** hoặc nhập tay.
5. Xem danh sách tệp được dùng/chưa dùng, các cảnh báo và những ô dữ liệu đã nhận dạng.
6. Rà soát biểu: ô **xanh** là AI điền, ô **vàng** là cần kiểm tra hoặc AI không chắc nên để trống. Bảng "Ô do AI đề xuất" ghi dòng chứng từ gốc, vị trí trên chứng từ, độ chắc và phép quy đổi (do Python tính). Đối chiếu rồi bấm **Duyệt**; sửa giá trị và lưu cũng tính là đã duyệt. Bổ sung thủ công nội dung còn thiếu; không xem ô trống là số 0.

API hiện giới hạn tối đa 100 tệp, mỗi tệp tối đa 10 MB; nhận `.xlsx`, `.csv`, `.pdf`, `.docx`, `.png`, `.jpg`, `.jpeg`, `.heic`. Khi tắt AI, ảnh và PDF scan được lưu nhưng bạn nhập số liệu thủ công. Tệp có thể không được trích xuất tự động dù được upload thành công. Kết quả trích xuất (kể cả do AI) luôn cần được đối chiếu với chứng từ gốc.

## 3. Tính toán và tải kết quả

Sau khi rà soát biểu khảo sát:

1. (Tùy chọn) Bấm **Kiểm tra ngay** để chạy kiểm tra dữ liệu bất thường: thiếu tháng, tháng tăng/giảm đột biến so với các tháng khác, lệch khoảng 1000 lần (nhầm kWh/MWh, lít/m³, dấu thập phân), dòng chưa nhận dạng. Bước này cũng tự chạy khi bấm tính.
2. Bấm tính toán từ giao diện, hoặc gửi lại workbook đã sửa nếu giao diện cho phép. Không tính được khi còn ô AI chưa duyệt; nếu có cảnh báo mức cao, cần tích "Tôi đã kiểm tra".
3. Kiểm tra cảnh báo/trạng thái hoàn tất. Nếu lượt này bật AI, mục **Nhận xét & khuyến nghị** (AI soạn, cần rà soát) hiện ở kết quả và ở mục 5 của báo cáo Word; mọi con số trong đó đã được phần mềm đối chiếu với bảng tổng hợp. Có thể bấm **Soạn lại nhận xét AI**.
4. Tải các đầu ra của phiên:
   - `Bang_khao_sat_da_dien.xlsx`
   - `GHGs_inventory_da_tinh.xlsx`
   - `Bao_cao_kiem_ke_KNK.docx`

Ba tệp trên là toàn bộ đầu ra của luồng khảo sát; không có bản HTML/PDF riêng. Đầu ra là bản hỗ trợ/dự thảo.

Nếu biểu khảo sát có sinh khối, chất thải, than bùn, LNG, dầu hỏa hoặc sản phẩm dầu mỏ khác, các dòng này **không được cộng vào tổng** và được ghi "CHƯA TÍNH" trong cảnh báo. Lý do: EcoStream chưa có hệ số phát thải riêng cho chúng (xem README). Hãy đối chiếu các giá trị với chứng từ gốc, công thức workbook, hệ số và hướng dẫn hiện hành. Không dùng làm hồ sơ đã được thẩm định.

## 4. Dữ liệu demo

Dữ liệu trong `data/dataset_01_ecogarment_2026/`, `data/dataset_02_fuel_pdfs_12mo/`, `data/dataset_03_minimal/` và ảnh hóa đơn trong `data/ai_demo_samples/` được gắn nhãn giả lập. Khi máy chủ đặt `AI_DEMO_CACHE=true`, các ảnh mẫu được trả kết quả AI lưu sẵn, không cần mạng. Xem `data/demo_full_2026/README.txt` để biết file nào cần tải, các giá trị dùng để kiểm tra và các nguồn chưa được tính. Đây không phải chứng từ thật, không có giá trị pháp lý và không dùng làm kết quả đã thẩm định.

## 5. Lưu trữ và riêng tư

Mỗi phiên được ghi trên máy chủ trong `runs/<run_id>/` (chứng từ gốc được mã hóa), gồm tệp kết quả, bản nháp AI và nhật ký duyệt. Tải file về ngay sau khi tính: trên gói miễn phí không có ổ đĩa bền vững, dữ liệu có thể mất khi máy chủ khởi động lại. Bấm **"Xóa đợt kiểm kê này khỏi máy chủ"** ở bước 4 để xóa chứng từ gốc, bản nháp AI và kết quả.

Khi bật AI, nội dung PDF scan/ảnh hóa đơn và các dòng hàng hóa được gửi tới nhà cung cấp LLM đã cấu hình để trích xuất nháp. Nhận xét báo cáo chỉ nhận số liệu tổng hợp, không nhận tên hay địa chỉ doanh nghiệp. Tắt AI thì không có dữ liệu nào gửi ra bên thứ ba.

## 6. Giới hạn

- Tự trích xuất chỉ hỗ trợ một số cấu trúc bảng và loại dữ liệu; cần rà soát thủ công.
- Luồng khảo sát tính phần nguồn Scope 1/2 được ánh xạ; không giả định mọi nguồn hoặc mọi sheet đều được hỗ trợ.
- Không tự nội suy tháng bị thiếu hoặc tự suy đoán số liệu giảm nhẹ/hạn ngạch.
- PDF scan và ảnh chỉ đọc được khi bật AI; AI có thể đọc sai, nên mọi ô AI phải được duyệt.
- Chỉ nhiên liệu có hệ số riêng mới được tính; các nhiên liệu khác được giữ trong biểu nhưng ghi "CHƯA TÍNH".
- Tài liệu tham khảo pháp lý không còn nằm trong repository (xem lịch sử git, commit `bc0d9a0`); kiểm tra văn bản đang có hiệu lực và hướng dẫn chính thức trước khi lập hồ sơ.

## API khảo sát chính

- `POST /api/survey/prepare` — nhận chứng từ và thông tin cơ sở.
- `GET /api/survey/runs/{run_id}/survey/preview` — xem trước biểu.
- `GET /api/survey/runs/{run_id}/survey/data` và `POST /api/survey/runs/{run_id}/survey/save` — đọc/lưu dữ liệu biểu.
- `POST /api/survey/runs/{run_id}/calculate` — tính từ biểu khảo sát.
- `GET /api/survey/runs/{run_id}/files/{kind}` — tải `survey`, `inventory` hoặc `report`.
- `DELETE /api/survey/runs/{run_id}` — xóa đợt kiểm kê.
- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/status` — đăng nhập bằng mã truy cập.
- `GET /api/ai/status` — AI có bật không, Free Tier, số lượt còn lại.
- `POST /api/ai/inspect` — ảnh xem trước từng trang cho khung che thông tin (không lưu, không gửi AI). Vùng che gửi kèm `POST /api/survey/prepare` qua trường `ai_masks` dạng `{"tên tệp": {"0": [[x, y, rộng, cao], ...]}}` (tỷ lệ 0–1).
- `GET /api/survey/runs/{run_id}/ai/job`, `POST .../ai/retry` — tiến độ và chạy lại job AI đọc chứng từ.
- `POST /api/survey/runs/{run_id}/ai/approve` — duyệt ô AI (`{"cells": [...]}` hoặc `{"all": true}`).
- `POST /api/survey/runs/{run_id}/audit` — kiểm tra dữ liệu bất thường.
- `POST /api/survey/runs/{run_id}/narrative` — soạn lại nhận xét AI cho báo cáo Word.
- `GET /api/ai/demo/samples`, `POST /api/ai/demo/extract/{tên}` — dùng thử AI trên ảnh mẫu (công khai, không gọi API).
