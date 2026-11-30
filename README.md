# EcoStream

**EcoStream** là ứng dụng web thử nghiệm hỗ trợ thu thập chứng từ, điền biểu khảo sát kiểm kê khí nhà kính cấp cơ sở, tính toán một phần Scope 1/2 và xuất bản nháp đối soát. Dự án được xây dựng dựa trên các biểu mẫu và tài liệu tham khảo về kiểm kê KNK tại Việt Nam trong `data/test_documents/`.

> Đây là công cụ hỗ trợ xử lý dữ liệu, không thay thế chuyên gia kiểm kê, quy trình MRV, thẩm định độc lập hay tư vấn pháp lý. Kết quả phải được cơ sở kiểm tra với chứng từ gốc, hệ số và phương pháp áp dụng cho kỳ báo cáo trước khi sử dụng chính thức.

## Phạm vi hoạt động hiện tại

Luồng khảo sát chính:

1. **Bước 1 — Thông tin cơ sở:** Khai báo tên cơ sở, năm kiểm kê, doanh nghiệp chủ quản và thông tin liên hệ.
2. **Bước 2 — Tư vấn AI (Scoping):** Chọn nhóm ngành và thiết bị phát thải để nhận checklist chứng từ theo phòng ban (có thể bỏ qua).
3. **Bước 3 — Nạp chứng từ:** Đối chiếu danh sách dữ liệu còn thiếu, tải chứng từ lên giao diện web để trích xuất bản nháp.
4. **Bước 4 — Rà soát biểu Excel:** Kiểm tra, bổ sung hoặc sửa trực tiếp các ô trong biểu khảo sát và duyệt các ô do AI đề xuất.
5. **Bước 5 — Kết quả & báo cáo:** Tính phát thải Scope 1/2, xem biểu đồ và tải xuống biểu khảo sát, workbook kiểm kê cùng báo cáo Word dự thảo.

Phạm vi tính hiện thực hiện là **một phần các nguồn Scope 1 và Scope 2 được ánh xạ giữa biểu khảo sát và workbook kiểm kê**. Không coi các ô không có dữ liệu là số 0; ứng dụng không tự suy diễn lượng tiêu thụ, không nội suy tháng thiếu và không tự tính mức giảm nhẹ/hạn ngạch khi thiếu dữ liệu, phương pháp và bằng chứng cần thiết.

EcoStream chạy dưới dạng **một ứng dụng web** (không còn bản desktop/offline). Không có gói Pro, mã bản quyền hay watermark; mỗi doanh nghiệp đăng nhập bằng mã truy cập do quản trị viên cấp. Mọi tệp kết quả đều tải được ngay sau khi tính.

### Nhiên liệu được tính vào tổng phát thải

Chỉ nhiên liệu có **hệ số phát thải riêng** trong EcoStream mới được cộng vào tổng: than (antraxit, bitum, sub-bitum, than trộn), dầu DO, dầu FO, xăng, khí tự nhiên, LPG và điện lưới.

Các nhiên liệu sau vẫn được ghi vào biểu khảo sát nhưng **chưa được cộng vào tổng** và được liệt kê "CHƯA TÍNH" trong cảnh báo và báo cáo:

- Sinh khối (gỗ, than củi, bã mía, trấu, rơm rạ, viên nén, biogas, nhiên liệu sinh học lỏng). Theo IPCC 2006, CO₂ từ sinh khối được báo cáo riêng, còn CH₄/N₂O cần hệ số riêng.
- Chất thải dùng làm nhiên liệu, than bùn, LNG, dầu hỏa và các sản phẩm dầu mỏ khác. EcoStream chưa có hệ số riêng cho các loại này.

Phiên bản trước mượn hệ số than, diesel hoặc LPG cho các nhiên liệu này, khiến kết quả sai. Cách làm đó đã bị bỏ: chuyên gia cần bổ sung hệ số trước khi các nguồn này được tính.

Cột mã vật tư, nhiệt trị, thiết bị và nhà cung cấp trong sheet 1.1 chỉ được điền từ chứng từ hoặc do người dùng nhập; ứng dụng không tự điền giá trị mẫu.

### Cách EcoStream đọc chứng từ

Chứng từ **có lớp chữ** (Excel, Word, CSV, PDF có chữ như hóa đơn điện tử) luôn được đọc bằng quy tắc cố định trên máy chủ:

- **Microsoft MarkItDown** và **pypdf** chuyển Excel, Word, PDF thành văn bản có cấu trúc.
- **Bộ nhận dạng theo quy tắc** xác định loại nhiên liệu, kỳ hóa đơn, lượng, đơn vị và loại bỏ hóa đơn trùng.

**PDF scan và ảnh chụp hóa đơn** (`.png`, `.jpg`, `.heic`) chỉ được đọc khi bật **chế độ AI** cho lượt kiểm kê (xem mục "Tính năng AI"). Khi tắt AI, các tệp này vẫn được nhận và lưu, nhưng ứng dụng cảnh báo để người dùng nhập tay ở bước rà soát.

Phép tính phát thải (lượng × hệ số) luôn là **tất định** bằng Python, không dùng mô hình ngôn ngữ, nên cùng dữ liệu luôn cho cùng kết quả và kiểm tra lại được từng dòng.

**Quyền riêng tư:** chứng từ được tải lên và lưu (đã mã hóa) trên máy chủ EcoStream. Khi người dùng bật chế độ AI, nội dung PDF scan/ảnh hóa đơn và các dòng hàng hóa được gửi qua API của nhà cung cấp LLM đã cấu hình (mặc định Google Gemini, dự phòng Groq) để trích xuất bản nháp; phép tính phát thải vẫn do Python thực hiện. Người dùng có thể tắt AI cho từng đợt kiểm kê, khi đó chứng từ không được gửi tới bên thứ ba. Ở gói miễn phí (Free Tier) của nhà cung cấp, dữ liệu có thể được dùng để cải thiện sản phẩm: chỉ dùng dữ liệu giả lập/kiểm thử ở chế độ này.

### Tính năng AI (tùy chọn)

Nguyên tắc: **AI đề xuất, người dùng duyệt, Python tính.** Mã nằm trong `ecostream/ai/`, mọi lời gọi API đi qua `ecostream/ai/provider.py`.

| # | Tính năng | Cách hoạt động |
| --- | --- | --- |
| 1 | Đọc PDF scan & ảnh hóa đơn | Trước khi gửi, người dùng **tô đen thông tin nhạy cảm** (tên, mã số thuế, địa chỉ, SĐT) trên ảnh xem trước; máy chủ EcoStream xóa các vùng đó rồi mới gửi ảnh cho AI (PDF scan được chuyển thành ảnh từng trang). Job chạy nền, đọc từng tệp (cách nhau `AI_MIN_INTERVAL_SECONDS`). Ô AI điền tô **xanh**; ô độ chắc thấp để trống, tô **vàng**. |
| 2 | Chuẩn hóa nhiên liệu & đơn vị | Python nhận dạng trước; chỉ dòng chưa rõ mới hỏi AI. AI chỉ được chọn `factor_id` có trong `ecostream/factors/database.py` hoặc `unknown`, và chỉ trích quy cách in trên chứng từ (vd. "bình 12kg"); **Python làm phép nhân**. |
| 3 | Nhận xét & khuyến nghị cho báo cáo Word | AI chỉ nhận số liệu Python đã tính (không có tên, địa chỉ doanh nghiệp). Python soát mọi con số trong văn bản; câu có số lạ bị loại. Mục 5 của báo cáo Word gắn nhãn "AI soạn, cần rà soát". |
| 4 | Kiểm tra dữ liệu bất thường | Luật Python (thiếu tháng, giá trị 0 bất thường, tăng/giảm đột biến so với trung vị, lệch ~1000 lần, lệch đơn vị, dòng chưa nhận dạng) **luôn chạy**, kể cả khi tắt AI. AI chỉ viết lại câu cảnh báo, không được thêm/bớt cảnh báo. |
| 5 | Tư vấn định hướng & Checklist đầu vào (Bước 2 — AI Scoping Wizard) | Biểu mẫu rẽ nhánh 3 tầng cho 3 ngành trọng điểm (Dệt may, Nhựa/Cao su, Thực phẩm) qua `POST /api/ai/scoping-wizard`. AI đề xuất nguồn phát thải, checklist chứng từ theo phòng ban (kèm hướng dẫn khi thiếu dữ liệu 2025–2026) và cấu hình rút gọn tab Excel, đồng thời đồng bộ danh mục kiểm tra dữ liệu còn thiếu sang Bước 3; Python hậu kiểm `factor_id` và tự fallback sang bộ quy tắc chuẩn khi tắt AI. |

Ràng buộc trong luồng:

- Còn ô AI chưa duyệt thì không tính được. Sửa giá trị một ô AI rồi lưu cũng tính là đã duyệt ô đó.
- Có cảnh báo mức cao thì giao diện yêu cầu tích "Tôi đã kiểm tra" trước khi tính.
- Vùng che lưu trong `survey_metadata.json` (để chạy lại job dùng đúng vùng che) và số vùng che ghi trong nhật ký AI. Bản gốc vẫn lưu mã hóa trên máy chủ EcoStream; nhà cung cấp AI chỉ nhận bản đã che. PDF có chữ không bao giờ được gửi cho AI.
- Kết quả AI được lưu kèm nhà cung cấp, model, hash đầu vào và thời điểm (`runs/<run_id>/intermediate/ai_extraction.json`, `ai_review.json` ghi người duyệt).
- Tắt AI (`AI_ENABLED=false`), thiếu khóa API, hết lượt hoặc nhà cung cấp lỗi: ứng dụng chạy đầy đủ luồng không AI.
- Chống chạm giới hạn Free Tier: cache theo SHA-256 của tệp, hàng đợi tuần tự, tự thử lại khi gặp lỗi quá tải tạm thời (`503`/`429`), fallback sang `AI_FAST_MODEL` cho tác vụ báo cáo, hạn mức theo doanh nghiệp/ngày và theo IP/giờ, tạm ngắt nhà cung cấp sau 3 lỗi liên tiếp (nghỉ 60 giây).
- `AI_DEMO_CACHE=true`: tệp trùng với ảnh mẫu trong `data/ai_demo_samples/` được trả kết quả lưu sẵn (`data/ai_demo_cache/`), không cần mạng hay khóa API. Tạo lại bằng `python scripts/generate_ai_demo_samples.py`. Endpoint công khai `/api/ai/demo/samples` và `/api/ai/demo/extract/{tên}` dùng cho khung "Dùng thử" mà không gọi API.

**Bật AI:** người dùng web có thể bật/tắt nhanh chế độ AI ngay trên nút trạng thái **AI** ở thanh topbar, trong mục **Cài đặt ⚙️**, hoặc ở bước 2 (lựa chọn được lưu cục bộ) và tích ô đồng ý gửi chứng từ; quản trị viên bật AI một lần trên máy chủ. Trên Render/Railway, đặt `AI_ENABLED=true` và `GEMINI_API_KEY` trong mục Environment của dashboard. Chạy trên máy: sao chép `.env.example` thành `.env` (đã nằm trong `.gitignore`), điền giá trị, rồi chỉ cần `python -m ecostream.app`: server tự đọc `.env` và không ghi đè biến môi trường đã đặt sẵn. `AI_DEFAULT_ON=true` (mặc định) làm ô "Dùng AI" được tích sẵn; người dùng vẫn tắt được và vẫn phải tự tích đồng ý gửi chứng từ.

Tên model đặt qua biến môi trường (`AI_VISION_MODEL`, `AI_FAST_MODEL`, `AI_REPORT_MODEL`…), xem `.env.example`. Kiểm tra tên model và hạn mức Free Tier còn hiệu lực trước khi deploy.

### Đã gỡ: pipeline multi-agent cũ

Pipeline multi-agent cũ (`ecostream/agents/`, `.claude/agents/`, `.claude/workflows/`, `ecostream/extraction/`, `orchestrator/pipeline.py`, `cli.py`, các endpoint `/api/demo`, `/api/upload`, `/api/export/*`, `/api/report/*`) đã được xóa khỏi mã nguồn. Sản phẩm hiện tại chỉ có **luồng khảo sát** mô tả trong tài liệu này. Trang `/monitor` vẫn đọc các run trong `runs/` qua `/api/orchestrator/runs`.

## Truy cập và triển khai

Người dùng cuối dùng EcoStream qua trình duyệt tại địa chỉ web của bản triển khai (Render, Railway hoặc Docker), đăng nhập bằng mã truy cập của doanh nghiệp. Hướng dẫn triển khai: [HUONG_DAN_DEPLOY_FREE.md](HUONG_DAN_DEPLOY_FREE.md).

## Chạy từ mã nguồn (phát triển)

Yêu cầu: Python 3.10 trở lên. Từ thư mục gốc dự án:

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m ecostream.app
```

Ứng dụng in địa chỉ máy chủ khi khởi động (thường là `http://127.0.0.1:8000`). Mở địa chỉ đó trong trình duyệt. Dừng máy chủ bằng `Ctrl+C`.

- `/` — giao diện khảo sát và kết quả.
- `/docs` — tài liệu API của luồng khảo sát.

Trang monitor kỹ thuật `/monitor` vẫn có trong mã nguồn để debug pipeline cũ, nhưng không nằm trong luồng người dùng cuối.

Giao diện dùng stylesheet và phông chữ lưu sẵn trong `ecostream/app/static/vendor/`, không tải gì từ CDN.

### Xác thực

- Không đặt khóa nào: chế độ phát triển cục bộ, mọi request đều được phép (server chỉ nghe `127.0.0.1`).
- `ECOSTREAM_API_KEY`: khóa quản trị, xem được mọi doanh nghiệp. Gửi qua header `X-API-Key`.
- `ECOSTREAM_ORG_KEYS="org_a:khoa_a,org_b:khoa_b"`: mỗi doanh nghiệp (`org_id`) một mã truy cập (≥12 ký tự). Trình duyệt đăng nhập qua `/api/auth/login` và nhận cookie phiên HttpOnly (12 giờ); client API gửi header `X-Org-Key`. Mỗi doanh nghiệp chỉ thấy các đợt kiểm kê của mình. Đổi hoặc xóa khóa trong biến môi trường sẽ làm các phiên cũ hết hiệu lực.

Server từ chối nghe trên địa chỉ mạng nếu thiếu `ECOSTREAM_API_KEY` hoặc `ECOSTREAM_ENCRYPTION_KEY`.

## Chứng từ đầu vào

Endpoint khảo sát hiện nhận tối đa 100 tệp (có thể đổi bằng `ECOSTREAM_MAX_SURVEY_FILES`), mỗi tệp tối đa 10 MB, với đuôi `.xlsx`, `.csv`, `.pdf`, `.docx`, `.png`, `.jpg`, `.jpeg`, `.heic`. Chữ ký tệp được kiểm tra (ảnh giả bị từ chối). PDF scan và ảnh chỉ được đọc khi bật AI (tối đa `AI_MAX_PDF_PAGES` trang mỗi PDF scan); khi tắt AI chúng chỉ sinh cảnh báo nhập thủ công. Luôn xem trạng thái và cảnh báo trong giao diện.

Việc tự điền phụ thuộc định dạng và cách trình bày chứng từ. Một số dòng nhiên liệu và điện có tháng, lượng, đơn vị rõ ràng có thể được nhận dạng; chứng từ bố cục khác, thiếu dữ liệu hoặc không được hỗ trợ cần nhập/rà soát thủ công. Không mặc định dữ liệu trong mọi tệp sẽ được trích xuất chính xác.

Đầu ra của luồng khảo sát được lưu dưới `runs/<run_id>/deliverables/`:

- `Bang_khao_sat_da_dien.xlsx` — bản khảo sát để rà soát.
- `GHGs_inventory_da_tinh.xlsx` — workbook kiểm kê đã điền các trường được hỗ trợ.
- `Bao_cao_kiem_ke_KNK.docx` — báo cáo Word dự thảo.

Thư mục `runs/` (hoặc `ECOSTREAM_RUNS_DIR`) là dữ liệu sinh ra khi chạy, không phải mã nguồn. Trên web, trỏ nó vào ổ đĩa bền vững. Người dùng có thể xóa một đợt kiểm kê (chứng từ gốc, bản nháp AI, kết quả) bằng nút "Xóa đợt kiểm kê này" hoặc `DELETE /api/survey/runs/{run_id}`.

## Chạy thử

Có thể dùng bộ dữ liệu giả lập đã có:

```bash
python -m ecostream.app
```

Mở giao diện, điền thông tin cơ sở rồi tải các tệp trong `data/dataset_01_ecogarment_2026/inputs/` (hoặc `data/dataset_02_fuel_pdfs_12mo/`, `data/dataset_03_minimal/`). Để thử AI không cần khóa API: đặt `AI_ENABLED=true AI_DEMO_CACHE=true`, bật AI ở bước 2 và tải các ảnh trong `data/ai_demo_samples/`. Dữ liệu này chỉ phục vụ thử nghiệm, không phải chứng từ thật hay kết quả đã thẩm định. Để tạo lại một số bộ demo, xem các script `scripts/generate_*.py` tương ứng.

## Kiểm thử

```bash
python -m unittest discover -s tests
```

### Sửa giao diện

Giao diện dùng Tailwind CSS build sẵn (`ecostream/app/static/vendor/app.css`) và phông chữ trong `vendor/fonts/`. Nếu thêm class Tailwind mới vào `index.html`, `monitor.html` hoặc `monitor.js`, hãy build lại. Bước này cần Node.js và mạng một lần:

```bash
bash scripts/build_offline_assets.sh
```

## Mẫu biểu trong `data/templates/`

Ứng dụng **bắt buộc** cần 3 tệp mẫu này để tạo đầu ra (không xóa hoặc đổi tên):

| Tệp | Dùng để |
| --- | --- |
| `06.01.2025.-Bang-khao-sat-SLHD-cap-co-so-VN.xlsx` | Mẫu biểu khảo sát số liệu hoạt động cấp cơ sở (CV 1790/VNL-P16). |
| `_GHGs-inventory.xlsx` | Mẫu workbook kiểm kê KNK. |
| `2.-ND06._GHGs-Report-NS2PC_Final_VN (1).docx` | Lấy khổ giấy/kiểu chữ cho báo cáo Word; nội dung mẫu bị loại bỏ để không lọt dữ liệu ví dụ. |

Các tài liệu tham khảo pháp lý/đào tạo trước đây nằm trong `data/test_documents/` (Thông tư 17/2022/TT-BTNMT, tài liệu Viện Năng lượng 05/2025, báo cáo mẫu NĐ 06…) đã được gỡ khỏi repository; xem lại trong lịch sử git (commit `bc0d9a0`) khi cần đối chiếu. Phần mềm không tự bảo đảm tuân thủ chỉ vì tham chiếu các tài liệu này.

### Bộ dữ liệu giả lập trong `data/`

| Thư mục | Nội dung |
| --- | --- |
| `dataset_01_ecogarment_2026/inputs/` | Bộ đầy đủ 12 tháng của một xưởng may giả lập: hóa đơn điện EVN, nhiên liệu cố định/di động (PDF, Excel, Word, CSV), hồ sơ cơ sở. |
| `dataset_02_fuel_pdfs_12mo/` | 12 hóa đơn xăng dầu PDF có chữ (mỗi tháng một tệp) và bản gộp 12 tháng. |
| `dataset_03_minimal/` | Bộ tối thiểu: `input.xlsx`, hóa đơn EVN, CSV vận chuyển và mua hàng (Scope 3, chỉ được báo "đã đọc"). |
| `ai_demo_samples/`, `ai_demo_cache/` | Ảnh hóa đơn giả lập và kết quả AI lưu sẵn cho chế độ demo. |

## Cấu trúc chính

```text
ecostream/                 Ứng dụng Python: web, khảo sát, tính toán, ingestion, báo cáo
  app/                     FastAPI và giao diện tĩnh (static/vendor/: CSS và phông chữ đóng gói sẵn)
  ai/                      Lớp AI tùy chọn: provider, schemas, 5 tính năng (gồm scoping_wizard), prompts/ tiếng Việt
  ingestion/               Đọc/chuyển đổi chứng từ (MarkItDown, pypdf) và biểu mẫu khảo sát
  orchestrator/            survey_pipeline.py: luồng khảo sát; ai_pipeline.py: nối AI vào luồng; state.py: workspace theo run
  reporting/               Tạo workbook/báo cáo
  factors/                  Cơ sở hệ số trong ứng dụng
data/
  templates/               3 mẫu biểu bắt buộc (khảo sát, workbook kiểm kê, báo cáo Word)
  dataset_01…03/           Bộ dữ liệu giả lập để chạy thử
  ai_demo_samples/, ai_demo_cache/ Ảnh hóa đơn giả lập và kết quả AI lưu sẵn cho demo
runs/                      Kết quả phát sinh (được bỏ qua khỏi Git)
tests/                     Kiểm thử tự động
scripts/                    Tiện ích tạo dữ liệu mẫu và build CSS
```

## Ghi chú về phương pháp và pháp lý

Các tài liệu pháp lý tham khảo (Thông tư 17/2022/TT-BTNMT, tài liệu đào tạo/tổng quan) chỉ là nguồn tham khảo, không phải tư vấn pháp lý hoặc khẳng định về hiệu lực hiện hành. Trước khi lập báo cáo chính thức, cần đối chiếu văn bản pháp luật mới nhất, biểu mẫu có thẩm quyền, ranh giới kiểm kê, hệ số phát thải đúng kỳ và phương pháp áp dụng cho cơ sở.

Các tổng hợp do phần mềm tạo là kết quả xử lý theo dữ liệu đầu vào và logic đang triển khai; không mặc định tương đương kết quả trong workbook tham khảo, không được xem là báo cáo đã thẩm định và không tự động xác nhận điều kiện giảm nhẹ phát thải/hạn ngạch.

## Đóng góp

Chạy test trước khi gửi thay đổi. Không đưa chứng từ, thông tin cá nhân, khóa API, khóa ký hoặc dữ liệu nội bộ của doanh nghiệp vào Git. Đây là phần mềm thương mại, không phải mã nguồn mở. Điều khoản sử dụng xem tại [LICENSE](LICENSE); bản quyền thuộc Vũ Thị Kim Oanh, Phạm Hồng Vân, Phạm Quang Vinh.
